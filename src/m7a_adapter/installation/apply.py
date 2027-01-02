"""就地更新的事务应用与回滚。

**为什么不复制备份**：更新包解压后 400–570MB，复制一份做备份既占盘又把
「提交窗口」拉长到几百 MB 的 IO。改成把 stage 目录放在安装目录内（同卷），
备份和就位都用改名完成——改名只动元数据，提交窗口缩到几百次原子操作。

**为什么 journal 只写一次**：回滚规则完全由 backup 目录的现状决定，不需要
知道崩在第几个文件——

* ``replace`` 条目：``backup/<rel>`` 存在就把它移回去。崩在改名前（backup 无
  此项）、崩在两次改名之间（install 缺、backup 有）、崩在改名后（install 是
  新的、backup 有旧的），这一条规则三种情况都正确。
* ``create`` 条目：原本就没有该文件，``install/<rel>`` 存在就删掉；崩在创建前
  时删除是空操作。

所以计划写一次即可，逐文件刷盘反而会拖慢提交。

**从不删除包外的文件**：与三月七自己的更新器行为一致。用户放在安装目录里、
更新包未包含的文件（如自定义流程与模板）因此得以保留。
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from auto_mas_core.host.utils import get_logger
from auto_mas_core.host.utils_common_process_runner import run_process_sync

from .discover import UpdateDiscoveryError
from .paths import read_version, read_version_from_text, same_version
from .spec import AGENT_CLI, EXECUTABLE

logger = get_logger("三月七更新应用")

_WORK_DIRNAME = ".automas_update"
_JOURNAL_NAME = "journal.json"
_JOURNAL_SCHEMA = 1
_HASH_CHUNK = 256 * 1024

#: zip 展开上限，防炸弹包。M7A 全量包解压 565MB，留足余量。
_MAX_EXPANDED_BYTES = 8 * 1024**3
_MAX_ENTRIES = 100_000


@dataclass(frozen=True)
class ApplyResult:
    from_version: str | None
    to_version: str
    changed_files: int


class M7AUpdateApplyError(UpdateDiscoveryError):
    """应用阶段失败。``rolled_back`` 为假表示目录可能处于中间状态。"""

    def __init__(self, message: str, *, rolled_back: bool) -> None:
        super().__init__(message)
        self.rolled_back = rolled_back


def work_dir(install_root: Path) -> Path:
    return install_root / _WORK_DIRNAME


def journal_path(install_root: Path) -> Path:
    return work_dir(install_root) / _JOURNAL_NAME


def apply_package(
    package: Path,
    install_root: Path,
    *,
    from_version: str | None,
    to_version: str,
    seven_zip: Path | None,
    update_type: str = "full",
) -> ApplyResult:
    """解包并就地更新。抛 :class:`M7AUpdateApplyError` 时已尽力回滚。

    ``update_type="incremental"`` 时按包根 ``changes.json`` 先删后写，
    只含变动文件；其余值按全量包处理。
    """

    work = work_dir(install_root)
    stage = work / "stage"
    backup = work / "backup"

    # 上一轮崩在中途时，backup 里存着唯一一份旧文件。下面的 _reset_dir 会把它
    # 清掉，所以**必须**先回滚——否则「崩溃后用户点一次手动更新」就会永久丢掉
    # 那些文件。调用方各自记得先回滚是靠不住的（API 入口就没有），把它做成这里
    # 的前置不变量。回滚没做成就拒绝继续：宁可不更新，也不能把旧文件冲掉。
    # rollback() 对损坏或不认识的 journal 是返回 False 而不是抛，所以返回值也要查。
    if has_pending_journal(install_root):
        logger.warning(f"三月七更新：{install_root} 存在未完成的更新，先回滚再继续")
        if not rollback(install_root):
            raise UpdateDiscoveryError(
                f"{install_root} 有无法识别的未完成更新记录，为保住备份已拒绝继续；"
                f"请检查 {journal_path(install_root)}"
            )

    try:
        _reset_dir(stage)
        _reset_dir(backup)
    except OSError as exc:
        _cleanup(work)
        raise UpdateDiscoveryError(f"准备更新工作目录失败：{exc}") from exc

    try:
        _extract(package, stage, seven_zip=seven_zip)
        added_dirs: list[str] = []
        staged_files: dict[str, Path] | None = None
        if update_type == "incremental":
            source_root, plan, added_dirs, staged_files = _build_incremental_plan(
                stage,
                install_root,
                to_version=to_version,
            )
        else:
            source_root = _strip_single_root(stage, EXECUTABLE)
            # 发布包必须有可识别的安装根。单层目录之外混入附加文件时，
            # 旧算法会把整个同名文件夹复制进安装目录——先拒绝不明确的布局。
            if not (source_root / EXECUTABLE).is_file():
                raise UpdateDiscoveryError(
                    "三月七更新包的安装根目录不明确（未找到顶层可执行文件），"
                    "已拒绝将嵌套目录写入现有安装位置"
                )
            # 完整 ZIP 应具备 CLI 与桌面入口。update.7z 为增量发布，
            # 不要求增量包列出完整安装所需的全部文件。
            if (
                package.suffix.casefold() == ".zip"
                and not (source_root / AGENT_CLI).is_file()
            ):
                raise UpdateDiscoveryError(
                    "三月七完整 ZIP 缺少必要程序文件 m7a.exe，已拒绝安装可能不完整的更新包"
                )
            # 预检来源包的版本标记，避免错误目录层级或缺失文件被当作成功。
            packaged_version = read_version(source_root)
            if not same_version(packaged_version, to_version):
                raise UpdateDiscoveryError(
                    f"三月七更新包版本标记不匹配：期望 {to_version}，"
                    f"实际 {packaged_version or '缺失'}"
                )
            plan = _build_plan(source_root, install_root)
    except UpdateDiscoveryError:
        _cleanup(work)
        raise
    except Exception as exc:  # noqa: BLE001 - 解包失败形态多，统一成可预期错误
        _cleanup(work)
        raise UpdateDiscoveryError(f"解包失败：{exc}") from exc

    if not plan:
        if update_type == "incremental":
            # 空目录声明也要真正建出来，即使没有文件写在其中。
            for rel in added_dirs:
                try:
                    (install_root / rel).mkdir(parents=True, exist_ok=True)
                except OSError as exc:
                    _cleanup(work)
                    raise UpdateDiscoveryError(f"创建增量更新目录失败：{exc}") from exc
        installed_version = read_version(install_root)
        if not same_version(installed_version, to_version):
            _cleanup(work)
            raise UpdateDiscoveryError(
                f"更新包未产生文件变更，但安装版本仍是 "
                f"{installed_version or '未知'}（期望 {to_version}）"
            )
        _cleanup(work)
        return ApplyResult(from_version, to_version, 0)

    journal = {
        "schema": _JOURNAL_SCHEMA,
        "from_version": from_version,
        "to_version": to_version,
        "entries": [{"rel": rel, "action": action} for rel, action in plan],
    }
    try:
        _write_journal(install_root, journal)
    except OSError as exc:
        # 还没动安装目录，直接清掉 stage 走人，别把几百 MB 留在人家目录里。
        _cleanup(work)
        raise UpdateDiscoveryError(f"写入更新记录失败：{exc}") from exc

    try:
        _commit(plan, source_root, install_root, backup, staged_files, added_dirs)
        # 在删除备份前回读真实安装版本，失败可使用 journal 事务回滚。
        installed_version = read_version(install_root)
        if not same_version(installed_version, to_version):
            raise RuntimeError(
                f"版本校验失败：期望 {to_version}，"
                f"安装目录实际 {installed_version or '未知'}"
            )
    except Exception as exc:  # noqa: BLE001 - 任何失败都要尝试回滚
        logger.opt(exception=True).error("三月七更新：应用更新失败，开始回滚")
        try:
            if not rollback(install_root):
                raise UpdateDiscoveryError("安装回滚未完成")
        except Exception as rollback_exc:  # noqa: BLE001
            logger.opt(exception=True).error(
                f"三月七更新：回滚同样失败：{rollback_exc}"
            )
            raise M7AUpdateApplyError(
                f"更新失败且回滚未完成，{install_root} 可能处于中间状态："
                f"{exc}；回滚错误：{rollback_exc}",
                rolled_back=False,
            ) from exc
        raise M7AUpdateApplyError(
            f"更新失败，已回滚到原版本：{exc}", rolled_back=True
        ) from exc

    _cleanup(work)
    return ApplyResult(from_version, to_version, len(plan))


def rollback(install_root: Path) -> bool:
    """按 journal 回滚。返回是否真的做了事（无 journal 时返回 ``False``）。"""

    journal_file = journal_path(install_root)
    work = work_dir(install_root)
    backup = work / "backup"
    if work.is_symlink() or backup.is_symlink() or journal_file.is_symlink():
        logger.warning("三月七更新：回滚目录或 journal 是符号链接，保留现场")
        return False
    try:
        journal = json.loads(journal_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(journal, dict) or journal.get("schema") != _JOURNAL_SCHEMA:
        logger.warning(f"三月七更新：无法识别的 journal 版本，跳过回滚：{journal_file}")
        return False

    work = work_dir(install_root)
    backup = work / "backup"
    entries = journal.get("entries")
    if not isinstance(entries, list) or not 0 < len(entries) <= _MAX_ENTRIES:
        logger.warning("三月七更新：恢复记录条目格式或数量无效，已保留现场")
        return False

    # 一次性核对整份事务记录，防止先移动正常文件，再遇到恶意路径。
    checked: list[tuple[Path, Path, str]] = []
    seen: set[str] = set()
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("action") not in (
            "create",
            "replace",
            "delete",
            "rmdir",
        ):
            return False
        rel = entry.get("rel")
        if not isinstance(rel, str) or not rel:
            return False
        parts = rel.split("/")
        if (
            any(
                part in ("", ".", "..") or ":" in part or "\\" in part for part in parts
            )
            or rel.startswith("/")
            or rel.casefold() in seen
        ):
            logger.warning("三月七更新：恢复记录含不安全路径，已保留现场")
            return False
        seen.add(rel.casefold())
        for base in (install_root, backup):
            cursor = base
            for part in parts:
                cursor = cursor / part
                if cursor.is_symlink():
                    logger.warning("三月七更新：恢复记录路径经过符号链接，已保留现场")
                    return False
        checked.append(
            (install_root.joinpath(*parts), backup.joinpath(*parts), entry["action"])
        )

    failures: list[str] = []
    created_dirs: set[Path] = set()
    for target, saved, action in checked:
        rel = str(target.relative_to(install_root))
        try:
            if action == "rmdir":
                # 目录不备份内容：提交前它必须是空的。只有本次确实删掉了、
                # 且回滚时仍不存在时才补建；未改动过的目录保持原样。
                if not target.exists():
                    target.mkdir(parents=True, exist_ok=True)
                continue
            if saved.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                os.replace(saved, target)
            elif action == "create" and target.exists():
                target.unlink()
                created_dirs.add(target.parent)
        except OSError as exc:
            failures.append(f"{rel}: {exc}")

    # 回滚也要撤掉本次更新新建的空目录，否则安装目录会留下半套目录结构。
    for directory in sorted(
        created_dirs, key=lambda path: len(path.parts), reverse=True
    ):
        cursor = directory
        while cursor != install_root and cursor.is_relative_to(install_root):
            try:
                cursor.rmdir()
            except OSError:
                break  # 非空或已存在内容：保留
            cursor = cursor.parent
    if failures:
        preview = "；".join(failures[:5])
        raise UpdateDiscoveryError(f"回滚未能完成（{len(failures)} 项失败）：{preview}")

    logger.info(f"三月七更新：已回滚 {install_root} 的未完成更新")
    _cleanup(work)
    return True


def has_pending_journal(install_root: Path) -> bool:
    return journal_path(install_root).is_file()


# ── 内部实现 ──────────────────────────────────────────────────────────


def _commit(
    plan: list[tuple[str, str]],
    source_root: Path,
    install_root: Path,
    backup: Path,
    staged_files: dict[str, Path] | None = None,
    added_dirs: list[str] | None = None,
) -> None:
    # 先处理删除：增量包可能把旧文件换成同目录的新文件或目录，先删后写才
    # 不会出现目录/文件类型冲突。目录删除按从深到浅，且只删空目录。
    for rel, action in plan:
        if action != "delete":
            continue
        target = install_root / rel
        if not target.is_file():
            continue
        saved = backup / rel
        saved.parent.mkdir(parents=True, exist_ok=True)
        os.replace(target, saved)
    for rel, action in plan:
        if action != "rmdir":
            continue
        directory = install_root / rel
        try:
            directory.rmdir()
        except OSError:
            # 非空（用户文件或本次新写入的内容）：保留。
            continue
    for rel in added_dirs or []:
        (install_root / rel).mkdir(parents=True, exist_ok=True)
    for rel, action in plan:
        if action not in ("create", "replace"):
            continue
        target = install_root / rel
        staged = staged_files[rel] if staged_files is not None else source_root / rel
        if action == "replace":
            saved = backup / rel
            saved.parent.mkdir(parents=True, exist_ok=True)
            os.replace(target, saved)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
        os.replace(staged, target)


_CHANGES_NAME = "changes.json"
_MAX_CHANGES_BYTES = 8 * 1024 * 1024
_CHANGE_KEYS = ("added", "modified", "deleted", "added_dir", "deleted_dir")


def _build_incremental_plan(
    stage: Path,
    install_root: Path,
    *,
    to_version: str,
) -> tuple[Path, list[tuple[str, str]], list[str], dict[str, Path]]:
    """校验增量包的 ``changes.json`` 并生成先删后写的计划。

    增量包只含新增与修改的文件；所有写入路径必须落在清单列出的范围内，
    删除只动清单列出的文件，目录删除只删空目录，绝不碰用户文件。
    """

    changes_file = stage / _CHANGES_NAME
    if not changes_file.is_file() or changes_file.is_symlink():
        raise UpdateDiscoveryError("增量更新包缺少 changes.json，无法确认变更范围")
    try:
        raw = changes_file.read_bytes()
    except OSError as exc:
        raise UpdateDiscoveryError(f"无法读取增量清单 changes.json：{exc}") from exc
    if len(raw) > _MAX_CHANGES_BYTES:
        raise UpdateDiscoveryError("增量清单 changes.json 过大，拒绝安装")
    try:
        changes = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise UpdateDiscoveryError(f"增量清单 changes.json 无法解析：{exc}") from exc
    if not isinstance(changes, dict):
        raise UpdateDiscoveryError("增量清单 changes.json 格式无效")

    lists: dict[str, list[str]] = {}
    for key in _CHANGE_KEYS:
        value = changes.get(key, [])
        if not isinstance(value, list) or len(value) > _MAX_ENTRIES:
            raise UpdateDiscoveryError(f"增量清单 changes.json 的 {key} 格式无效")
        paths: list[str] = []
        for item in value:
            if not isinstance(item, str) or not item:
                raise UpdateDiscoveryError(
                    f"增量清单 changes.json 的 {key} 含非路径条目"
                )
            paths.append(item)
        lists[key] = paths

    for key in _CHANGE_KEYS:
        for rel in lists[key]:
            _validate_rel(rel, f"changes.json 的 {key}")

    # Mirror 酱按全量包解压后的目录做 diff；三月七完整 zip 带
    # March7thAssistant_full/ 前缀。增量包可能保留该前缀，也可能平铺。
    payload_root, prefix = _incremental_payload_root(stage, lists)
    lists = {
        key: [_strip_prefix(rel, prefix) for rel in values]
        for key, values in lists.items()
    }

    payload: dict[str, Path] = {}
    for staged in payload_root.rglob("*"):
        if not staged.is_file():
            continue
        rel = _strip_prefix(staged.relative_to(payload_root).as_posix(), prefix)
        if rel == _CHANGES_NAME:
            continue
        payload[rel.casefold()] = staged

    declared: dict[str, dict[str, str]] = {"added": {}, "modified": {}}
    for key in ("added", "modified"):
        for rel in lists[key]:
            declared[key].setdefault(rel.casefold(), rel)
    for key in ("added", "modified"):
        for folded, rel in declared[key].items():
            if folded not in payload:
                raise UpdateDiscoveryError(f"增量更新包缺少清单声明的文件：{rel}")
    declared_all = set(declared["added"]) | set(declared["modified"])
    for folded, staged in payload.items():
        if folded not in declared_all:
            raise UpdateDiscoveryError(
                f"增量更新包含清单未列出的文件：{staged.relative_to(payload_root).as_posix()}"
            )
    for rel in lists["deleted"]:
        if rel.casefold() in declared_all:
            raise UpdateDiscoveryError(f"增量清单同时要求删除和写入同一路径：{rel}")

    # 版本标记必须随增量更新到目标版本，否则装完也过不了回读校验。
    version_key = "assets/config/version.txt"
    if version_key not in payload:
        raise UpdateDiscoveryError("增量更新包缺少版本标记 assets/config/version.txt")
    # 直接读载荷里的 version.txt，不按包根猜目录层级（前缀可能是平铺或嵌套）。
    try:
        packaged_version = payload[version_key].read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise UpdateDiscoveryError(f"无法读取增量包版本标记：{exc}") from exc
    packaged_version = read_version_from_text(packaged_version)
    if not same_version(packaged_version, to_version):
        raise UpdateDiscoveryError(
            f"三月七增量包版本标记不匹配：期望 {to_version}，"
            f"实际 {packaged_version or '缺失'}"
        )

    anchor = install_root.resolve()
    plan: list[tuple[str, str]] = []
    for key in ("added", "modified"):
        for rel in sorted(declared[key].values()):
            _safe_target(install_root, anchor, rel)
            target = install_root.joinpath(*rel.split("/"))
            if target.exists() and not target.is_file():
                # 文件/目录互换需要事务能同时恢复两个方向的结构，当前不支持；
                # 写 journal 前拒绝，由上层改用全量包安装。
                raise UpdateDiscoveryError(
                    f"增量更新包包含不支持的文件与目录类型互换：{rel}"
                )
            plan.append((rel, "replace" if target.exists() else "create"))
    for rel in sorted(set(lists["deleted"]), reverse=True):
        _safe_target(install_root, anchor, rel)
        target = install_root.joinpath(*rel.split("/"))
        if target.is_file() and not target.is_symlink():
            plan.append((rel, "delete"))
    dirs = sorted(
        set(lists["deleted_dir"]),
        key=lambda value: len(value.split("/")),
        reverse=True,
    )
    for rel in dirs:
        _safe_target(install_root, anchor, rel)
        target = install_root.joinpath(*rel.split("/"))
        if target.is_dir() and not target.is_symlink():
            plan.append((rel, "rmdir"))
    added_dirs: list[str] = []
    for rel in lists["added_dir"]:
        _safe_target(install_root, anchor, rel)
        target = install_root.joinpath(*rel.split("/"))
        if target.exists() and not target.is_dir():
            raise UpdateDiscoveryError(
                f"增量更新包包含不支持的文件与目录类型互换：{rel}"
            )
        added_dirs.append(rel)
    staged_files = {
        rel: payload[rel.casefold()]
        for key in ("added", "modified")
        for rel in declared[key].values()
    }
    return payload_root, plan, added_dirs, staged_files


def _validate_rel(rel: str, label: str) -> None:
    if rel.startswith("/") or "\\" in rel or ":" in rel:
        raise UpdateDiscoveryError(f"{label} 含不安全路径：{rel}")
    parts = rel.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise UpdateDiscoveryError(f"{label} 含不安全路径：{rel}")


def _safe_target(install_root: Path, anchor: Path, rel: str) -> Path:
    parts = rel.split("/")
    cursor = install_root
    for part in parts:
        cursor = cursor / part
        if cursor.is_symlink():
            raise UpdateDiscoveryError(f"增量更新路径经过符号链接：{rel}")
    resolved = cursor.resolve()
    if anchor not in resolved.parents and resolved != anchor:
        raise UpdateDiscoveryError(f"增量更新路径越出安装目录：{rel}")
    return install_root.joinpath(*parts)


def _incremental_payload_root(
    stage: Path, lists: dict[str, list[str]]
) -> tuple[Path, str]:
    """根据清单声明的文件定位载荷根与需剥离的全量包顶层前缀。"""

    declared = lists["added"] + lists["modified"]
    dirs = [entry for entry in stage.iterdir() if entry.is_dir()]
    candidates: list[tuple[Path, str]] = []
    for directory in dirs:
        candidates.append((directory, ""))
        candidates.append((stage, directory.name + "/"))
        candidates.append((directory, directory.name + "/"))
    candidates.append((stage, ""))
    for root, prefix in candidates:
        stripped = [_strip_prefix(rel, prefix) for rel in declared]
        if not stripped:
            continue
        if all((root.joinpath(*rel.split("/"))).is_file() for rel in stripped):
            # 仍可能有额外声明文件缺失；完整校验交给后面的清单检查。
            return root, prefix
    if declared:
        # 没有候选能容纳全部文件时沿用原根，让后续缺文件校验给出准确原因。
        for directory in dirs:
            if (directory / EXECUTABLE).is_file():
                return directory, ""
        return stage, ""
    # 只有删除的增量包：按目录结构判断是否带全量包根。
    if len(dirs) == 1 and dirs[0].is_dir():
        return dirs[0], dirs[0].name + "/"
    return stage, ""


def _strip_prefix(rel: str, prefix: str) -> str:
    if prefix and rel.casefold().startswith(prefix.casefold()):
        return rel[len(prefix) :]
    return rel


def _build_plan(source_root: Path, install_root: Path) -> list[tuple[str, str]]:
    """比出需要写入的文件。只看包内文件，包外的一律不动。"""

    plan: list[tuple[str, str]] = []
    for staged in source_root.rglob("*"):
        if not staged.is_file():
            continue
        rel = staged.relative_to(source_root).as_posix()
        target = install_root / rel
        if not target.exists():
            plan.append((rel, "create"))
        elif _differs(staged, target):
            plan.append((rel, "replace"))
    return plan


def _differs(staged: Path, target: Path) -> bool:
    try:
        staged_size = staged.stat().st_size
        target_size = target.stat().st_size
    except OSError:
        return True
    if staged_size != target_size:
        return True
    return _sha256(staged) != _sha256(target)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(_HASH_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def _extract(package: Path, stage: Path, *, seven_zip: Path | None) -> None:
    if package.suffix.casefold() == ".7z":
        if seven_zip is None:
            raise UpdateDiscoveryError("需要 7z 解包器但未找到，请改用完整包更新")
        _extract_7z(package, stage, seven_zip)
        return
    _extract_zip(package, stage)


def _extract_7z(package: Path, stage: Path, seven_zip: Path) -> None:
    # 解包前先列一遍：和 zip 路径同一套上限，外加拒绝符号链接。7za 只读头部，
    # 170MB 的包实测 0.03 秒。
    _inspect_7z(package, seven_zip)
    completed = run_process_sync(
        [str(seven_zip), "x", "-aoa", f"-o{stage}", str(package)],
        capture_output=True,
        text=True,
        timeout=1800,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if completed.returncode != 0:
        tail = (completed.stdout or completed.stderr or "").strip()[-500:]
        raise UpdateDiscoveryError(
            f"7z 解包失败（退出码 {completed.returncode}）：{tail}"
        )
    _reject_symlinks(stage)


def _inspect_7z(package: Path, seven_zip: Path) -> None:
    """按 ``7za l -slt`` 的技术列表做解包前检查。

    正式版后端是提权跑的，7za 遇到符号链接条目**会真的建出链接**（未提权时
    只会报"privilege not held"），随后被 ``os.replace`` 搬进安装目录——所以
    符号链接必须在解包前就拒掉，不能指望之后再清。
    """

    completed = run_process_sync(
        [str(seven_zip), "l", "-slt", "-sccUTF-8", str(package)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if completed.returncode != 0:
        tail = (completed.stdout or completed.stderr or "").strip()[-500:]
        raise UpdateDiscoveryError(
            f"7z 包无法读取（退出码 {completed.returncode}）：{tail}"
        )

    # 输出格式：档案头 → "----------" → 每个条目一块，块间空行，块内 "键 = 值"。
    _, _, listing = completed.stdout.partition("----------")
    entries = 0
    total = 0
    for block in listing.split("\n\n"):
        fields: dict[str, str] = {}
        for line in block.splitlines():
            key, sep, value = line.partition(" = ")
            if sep:
                fields[key.strip()] = value.strip()
        name = fields.get("Path")
        if not name:
            continue
        entries += 1
        if entries > _MAX_ENTRIES:
            raise UpdateDiscoveryError(
                f"更新包条目过多（超过 {_MAX_ENTRIES}），拒绝解包"
            )
        total += int(fields.get("Size") or 0)
        if total > _MAX_EXPANDED_BYTES:
            raise UpdateDiscoveryError(
                f"更新包展开体积异常（超过 {total} 字节），拒绝解包"
            )
        if fields.get("Symbolic Link"):
            raise UpdateDiscoveryError(f"更新包中存在符号链接，拒绝解包：{name}")
        if _escapes_stage(name):
            raise UpdateDiscoveryError(f"更新包中存在越界路径：{name}")


def _escapes_stage(name: str) -> bool:
    """包内路径是否可能逃出 stage：绝对路径、盘符、或任一段是 ``..``。"""

    normalized = name.replace("\\", "/")
    if normalized.startswith("/") or (len(normalized) > 1 and normalized[1] == ":"):
        return True
    return ".." in normalized.split("/")


def _reject_symlinks(stage: Path) -> None:
    """解包后的兜底：stage 里不允许有任何符号链接，不管是谁解出来的。"""

    for path in stage.rglob("*"):
        if path.is_symlink():
            raise UpdateDiscoveryError(
                f"解包结果中存在符号链接，拒绝继续：{path.relative_to(stage)}"
            )


def _extract_zip(package: Path, stage: Path) -> None:
    with zipfile.ZipFile(package) as archive:
        infos = archive.infolist()
        if len(infos) > _MAX_ENTRIES:
            raise UpdateDiscoveryError(f"更新包条目过多（{len(infos)}），拒绝解包")
        total = sum(item.file_size for item in infos)
        if total > _MAX_EXPANDED_BYTES:
            raise UpdateDiscoveryError(f"更新包展开体积异常（{total} 字节），拒绝解包")
        anchor = stage.resolve()
        for item in infos:
            destination = (stage / item.filename).resolve()
            # zip-slip：包内路径不得逃出 stage 目录。
            if destination != anchor and anchor not in destination.parents:
                raise UpdateDiscoveryError(f"更新包中存在越界路径：{item.filename}")
        archive.extractall(stage)
    _reject_symlinks(stage)


def _strip_single_root(stage: Path, executable: str) -> Path:
    """Resolve the release's single installation root, not its archive name.

    GitHub update.7z uses update/, while MirrorChyan and full.zip may use
    March7thAssistant_full/. Keep flat archives unchanged. A directory that
    cannot be uniquely identified must never be copied into the install root.
    """
    if (stage / executable).is_file():
        return stage

    entries = list(stage.iterdir())
    if len(entries) == 1 and entries[0].is_dir():
        return entries[0]

    # Some distributors include release notes alongside the complete build.
    # Only ignore a tightly bounded set of harmless top-level metadata;
    # never silently discard an unknown payload or select between two builds.
    ignored = {"readme.md", "license", "license.txt", "sha256sums.txt"}
    directories = [entry for entry in entries if entry.is_dir()]
    extra = [
        entry
        for entry in entries
        if not entry.is_dir() and entry.name.casefold() not in ignored
    ]
    candidates = [
        directory
        for directory in directories
        if directory.name.casefold() in {"update", "march7thassistant_full"}
        and (directory / executable).is_file()
    ]
    if len(candidates) == 1 and len(directories) == 1 and not extra:
        logger.info(
            f"三月七更新：识别完整包目录 {candidates[0].name}，仅安装该目录下的程序文件"
        )
        return candidates[0]
    raise UpdateDiscoveryError(
        "三月七更新包存在无法确定的安装根目录或未知顶层文件，拒绝安装"
    )


def _write_journal(install_root: Path, journal: dict[str, Any]) -> None:
    path = journal_path(install_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(journal, ensure_ascii=False), encoding="utf-8")
    os.replace(temp, path)


def _reset_dir(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)
    path.mkdir(parents=True, exist_ok=True)


def _cleanup(work: Path) -> None:
    shutil.rmtree(work, ignore_errors=True)


__all__ = [
    "ApplyResult",
    "M7AUpdateApplyError",
    "apply_package",
    "has_pending_journal",
    "journal_path",
    "rollback",
    "work_dir",
]
