"""安装目录定位、版本比较、事务应用与回滚。

网络相关路径只测纯函数与本地包，不访问外网。
"""

from __future__ import annotations

import json
import os
import zipfile
from pathlib import Path

import pytest

from m7a_adapter.installation import paths, spec
from m7a_adapter.installation.apply import (
    M7AUpdateApplyError,
    apply_package,
    has_pending_journal,
    journal_path,
    rollback,
)
from m7a_adapter.installation.discover import is_newer
from m7a_adapter.installation.paths import (
    M7ANotInstalled,
    load_installs,
    normalized_version,
    read_version,
    require_install,
)
from m7a_adapter.installation.update import coerce_source, find_seven_zip


def _write_version(root: Path, value: str) -> None:
    marker = root / "assets" / "config" / "version.txt"
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(value, encoding="utf-8")


@pytest.fixture(autouse=True)
def _windows(monkeypatch):
    # 安装目录契约按 Windows 实现；测试在 Windows 上跑，显式钉住平台判断。
    monkeypatch.setattr(paths.sys, "platform", "win32")


def test_asset_selection_prefers_7z_then_full_zip() -> None:
    assert spec.select_asset_name(can_extract_7z=True) == ("7z", "update.7z")
    assert spec.select_asset_name(can_extract_7z=False) == (
        "zip",
        "March7thAssistant_full.zip",
    )


def test_find_seven_zip_only_in_install_dir(tmp_path: Path) -> None:
    assert find_seven_zip(tmp_path) is None
    binary = tmp_path / "assets" / "binary" / "7za.exe"
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"7z")
    assert find_seven_zip(tmp_path) == binary


def test_read_version_and_normalize() -> None:
    assert read_version(Path("does-not-exist")) == ""
    assert normalized_version("v2026.12.10") == "2026.12.10"


def test_require_install_dir_allows_empty_folder_for_first_install(
    tmp_path: Path,
) -> None:
    from m7a_adapter.installation.paths import require_install_dir

    empty = tmp_path / "fresh"
    empty.mkdir()
    assert require_install_dir(empty) == empty
    # 运行前仍必须已装有入口。
    with pytest.raises(M7ANotInstalled):
        require_install(empty)


def test_require_install_rejects_missing_or_incomplete(tmp_path: Path) -> None:
    with pytest.raises(M7ANotInstalled):
        require_install(None)
    with pytest.raises(M7ANotInstalled):
        require_install(tmp_path)
    incomplete = tmp_path / "old"
    incomplete.mkdir()
    (incomplete / "March7th Assistant.exe").write_bytes(b"x")
    with pytest.raises(M7ANotInstalled) as error:
        require_install(incomplete)
    assert "m7a.exe" in str(error.value)
    good = tmp_path / "good"
    good.mkdir()
    (good / "m7a.exe").write_bytes(b"x")
    assert require_install(good) == good


def test_load_installs_orders_and_skips_invalid(tmp_path: Path, monkeypatch) -> None:
    registry = tmp_path / "installs.json"
    registry.write_text(
        json.dumps(
            {
                "schema": 1,
                "installs": [
                    {"path": "D:/M7A", "version": "v1", "data_dir": "D:/M7A"},
                    {"version": "no-path"},
                    {"path": ""},
                ],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(paths, "registry_path", lambda: registry)
    entries = load_installs()
    assert [entry.path for entry in entries] == [Path("D:/M7A")]
    assert entries[0].label.startswith("D:")


def test_load_installs_survives_corruption(tmp_path: Path, monkeypatch) -> None:
    registry = tmp_path / "installs.json"
    registry.write_text("{not json", encoding="utf-8")
    monkeypatch.setattr(paths, "registry_path", lambda: registry)
    assert load_installs() == []


def test_version_comparison_is_conservative() -> None:
    assert is_newer("2026.12.10", "2026.12.9") is True
    assert is_newer("v2026.12.10", "2026.12.10") is False
    assert is_newer("2026.12.10", None) is True
    assert is_newer("not-a-version", "2026.12.10") is False


def test_source_coercion_defaults_to_github() -> None:
    assert coerce_source("MirrorChyan") == "MirrorChyan"
    assert coerce_source("weird") == "GitHub"
    assert coerce_source("") == "GitHub"


def _make_zip(target: Path, files: dict[str, bytes], *, root: str = "") -> None:
    with zipfile.ZipFile(target, "w") as archive:
        for name, data in files.items():
            archive.writestr(f"{root}/{name}" if root else name, data)


def _install_tree(root: Path, version: str = "v2026.12.9") -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / "m7a.exe").write_bytes(b"old-cli")
    (root / "March7th Assistant.exe").write_bytes(b"old-game")
    (root / "keep.txt").write_bytes(b"user-owned")
    _write_version(root, version)


def test_apply_package_replaces_changed_files_and_keeps_user_files(
    tmp_path: Path,
) -> None:
    install = tmp_path / "m7a"
    _install_tree(install)
    package = tmp_path / "update.zip"
    _make_zip(
        package,
        {
            "m7a.exe": b"new-cli",
            "March7th Assistant.exe": b"new-game",
            "assets/config/version.txt": b"v2026.12.10",
        },
        root="March7thAssistant_full",
    )

    result = apply_package(
        package,
        install,
        from_version="v2026.12.9",
        to_version="v2026.12.10",
        seven_zip=None,
    )
    assert result.to_version == "v2026.12.10"
    assert (install / "m7a.exe").read_bytes() == b"new-cli"
    assert (install / "assets/config/version.txt").read_text() == "v2026.12.10"
    # 更新包未包含的文件保持原样。
    assert (install / "keep.txt").read_bytes() == b"user-owned"
    assert not has_pending_journal(install)
    assert journal_path(install).parent.name == ".automas_update"


def test_apply_package_rejects_zip_without_agent_cli(tmp_path: Path) -> None:
    install = tmp_path / "m7a"
    _install_tree(install)
    package = tmp_path / "bad.zip"
    _make_zip(
        package,
        {
            "March7th Assistant.exe": b"x",
            "assets/config/version.txt": b"v2026.12.10",
        },
    )
    with pytest.raises(Exception) as error:
        apply_package(
            package,
            install,
            from_version="v2026.12.9",
            to_version="v2026.12.10",
            seven_zip=None,
        )
    assert "m7a.exe" in str(error.value)
    assert (install / "m7a.exe").read_bytes() == b"old-cli"


def test_apply_package_rejects_version_mismatch(tmp_path: Path) -> None:
    install = tmp_path / "m7a"
    _install_tree(install)
    package = tmp_path / "wrong.zip"
    _make_zip(
        package,
        {
            "m7a.exe": b"x",
            "March7th Assistant.exe": b"x",
            "assets/config/version.txt": b"v2026.1.1",
        },
    )
    with pytest.raises(Exception) as error:
        apply_package(
            package,
            install,
            from_version="v2026.12.9",
            to_version="v2026.12.10",
            seven_zip=None,
        )
    assert "版本标记不匹配" in str(error.value)


def test_apply_package_failure_rolls_back(tmp_path: Path, monkeypatch) -> None:
    install = tmp_path / "m7a"
    _install_tree(install)
    package = tmp_path / "update.zip"
    _make_zip(
        package,
        {
            "m7a.exe": b"new-cli",
            "March7th Assistant.exe": b"new-game",
            "assets/config/version.txt": b"v2026.12.10",
        },
    )

    from m7a_adapter.installation import apply as apply_module

    real_read = apply_module.read_version

    def only_install_dir(root: Path) -> str:
        # 包内预检通过，安装后的回读报告旧版本，触发回滚。
        if root == install:
            return "v2026.12.9"
        return real_read(root)

    monkeypatch.setattr(apply_module, "read_version", only_install_dir)
    with pytest.raises(M7AUpdateApplyError) as error:
        apply_module.apply_package(
            package,
            install,
            from_version="v2026.12.9",
            to_version="v2026.12.10",
            seven_zip=None,
        )
    assert error.value.rolled_back is True
    assert (install / "m7a.exe").read_bytes() == b"old-cli"
    assert not has_pending_journal(install)


def test_rollback_without_journal_is_noop(tmp_path: Path) -> None:
    assert rollback(tmp_path) is False


def test_zip_slip_entry_is_rejected(tmp_path: Path) -> None:
    install = tmp_path / "m7a"
    _install_tree(install)
    package = tmp_path / "evil.zip"
    with zipfile.ZipFile(package, "w") as archive:
        archive.writestr("../escape.txt", "x")
    with pytest.raises(Exception) as error:
        apply_package(
            package,
            install,
            from_version="v2026.12.9",
            to_version="v2026.12.10",
            seven_zip=None,
        )
    assert "越界路径" in str(error.value)
    assert not (tmp_path / "escape.txt").exists()


def test_update_outcome_installable_semantics() -> None:
    from m7a_adapter.installation.update import UpdateOutcome

    assert UpdateOutcome(checked=True, updated=False).installable is True
    assert (
        UpdateOutcome(checked=True, updated=False, blocking=True).installable is False
    )


@pytest.mark.skipif(os.name != "nt", reason="Windows-only process scan")
def test_guard_writable_probe_cleans_up(tmp_path: Path) -> None:
    from m7a_adapter.installation.guards import check_writable

    assert check_writable(tmp_path) is None
    assert not list(tmp_path.glob(".automas-write-probe-*"))


@pytest.mark.asyncio
async def test_install_fresh_refuses_unrelated_non_empty_folder(tmp_path: Path) -> None:
    """首次安装只允许空目录或三月七目录，避免往用户选错的文件夹里写包。"""

    from m7a_adapter.installation.update import install_fresh

    unrelated = tmp_path / "some-other-app"
    unrelated.mkdir()
    (unrelated / "main.py").write_text("print('other')", encoding="utf-8")
    outcome = await install_fresh(
        unrelated, source="GitHub", download_dir=tmp_path / "dl"
    )
    assert outcome.updated is False
    assert "不是空目录" in outcome.message
    # 目录原样保留。
    assert (unrelated / "main.py").read_text(encoding="utf-8") == "print('other')"


def test_load_installs_sorts_by_last_seen(tmp_path: Path, monkeypatch) -> None:
    """多个安装时按登记时间倒序，不依赖文件里的书写顺序。"""

    registry = tmp_path / "installs.json"
    registry.write_text(
        json.dumps(
            {
                "schema": 1,
                "installs": [
                    {"path": "D:/old", "last_seen": "2025-01-01T00:00:00+08:00"},
                    {"path": "D:/new", "last_seen": "2026-12-10T00:00:00+08:00"},
                ],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(paths, "registry_path", lambda: registry)
    assert [entry.path.name for entry in load_installs()] == ["new", "old"]


def test_rollback_removes_directories_created_by_update(tmp_path: Path) -> None:
    """回滚只删本次新建的文件和目录，不碰用户原有内容。"""

    install = tmp_path / "m7a"
    _install_tree(install)
    package = tmp_path / "update.zip"
    _make_zip(
        package,
        {
            "m7a.exe": b"new-cli",
            "March7th Assistant.exe": b"new-game",
            "assets/config/version.txt": b"v2026.12.10",
            "newdir/sub/new.txt": b"new",
        },
    )

    from m7a_adapter.installation import apply as apply_module

    real_read = apply_module.read_version

    def stale(root: Path) -> str:
        # 预检通过、安装后回读旧版本 → 触发回滚。
        return "v2026.12.9" if root == install else real_read(root)

    original = apply_module.read_version
    apply_module.read_version = stale
    try:
        with pytest.raises(M7AUpdateApplyError):
            apply_module.apply_package(
                package,
                install,
                from_version="v2026.12.9",
                to_version="v2026.12.10",
                seven_zip=None,
            )
    finally:
        apply_module.read_version = original
    assert not (install / "newdir").exists()
    assert (install / "m7a.exe").read_bytes() == b"old-cli"
    assert (install / "keep.txt").read_bytes() == b"user-owned"


# ── 下载编排：成功校验、失败清理、崩溃后首次安装可重试 ──────────────


def _candidate(sha256: str = "", kind: str = "zip"):
    from m7a_adapter.installation.discover import UpdateCandidate

    return UpdateCandidate(
        current_version="v2026.12.9",
        latest_version="v2026.12.10",
        source="GitHub",
        asset_kind=kind,
        download_url="https://example.invalid/update.zip",
        sha256=sha256,
    )


async def _fake_fetch(payload: bytes):
    async def fetch(url, destination, *, source, proxy, progress, should_abort=None):
        destination.write_bytes(payload)
        if progress:
            progress(len(payload), len(payload))

    return fetch


@pytest.mark.asyncio
async def test_download_package_verifies_and_publishes(
    tmp_path: Path, monkeypatch
) -> None:
    """下载 → sha256 校验 → 发布。校验走安装 worker，不能在此路径上 ImportError。"""

    import hashlib

    from m7a_adapter.installation import download as download_module

    payload = b"zip-payload"
    digest = hashlib.sha256(payload).hexdigest()
    monkeypatch.setattr(download_module, "_fetch", await _fake_fetch(payload))
    target = tmp_path / "dl" / "package.zip"
    result = await download_module.download_package(_candidate(digest), target)
    assert result == target
    assert target.read_bytes() == payload
    assert not target.with_suffix(".zip.part").exists()


@pytest.mark.asyncio
async def test_download_package_rejects_bad_hash_and_cleans_partial(
    tmp_path: Path, monkeypatch
) -> None:
    from m7a_adapter.installation import download as download_module
    from m7a_adapter.installation.discover import UpdateDiscoveryError

    monkeypatch.setattr(download_module, "_fetch", await _fake_fetch(b"tampered"))
    target = tmp_path / "dl" / "package.zip"
    with pytest.raises(UpdateDiscoveryError, match="校验失败"):
        await download_module.download_package(_candidate("0" * 64), target)
    assert not target.exists()
    assert not target.with_suffix(".zip.part").exists()


@pytest.mark.asyncio
async def test_download_package_cleans_partial_after_retries(
    tmp_path: Path, monkeypatch
) -> None:
    from m7a_adapter.installation import download as download_module
    from m7a_adapter.installation.discover import UpdateDiscoveryError

    calls: list[int] = []

    async def broken(*args, **kwargs):
        calls.append(1)
        raise ConnectionError("network down")

    monkeypatch.setattr(download_module, "_fetch", broken)
    monkeypatch.setattr(download_module, "_RETRY_DELAY", 0.0)
    target = tmp_path / "dl" / "package.zip"
    with pytest.raises(UpdateDiscoveryError, match="下载失败"):
        await download_module.download_package(_candidate(), target)
    assert len(calls) == download_module._RETRIES
    assert not target.with_suffix(".zip.part").exists()


@pytest.mark.asyncio
async def test_install_fresh_recovers_crashed_first_install(
    tmp_path: Path, monkeypatch
) -> None:
    """首次安装崩在中途后，残留的 journal 必须先回滚，目录才能重新安装。"""

    from types import SimpleNamespace

    from m7a_adapter.installation import update as update_module

    root = tmp_path / "fresh"
    work = root / ".automas_update"
    work.mkdir(parents=True)
    (root / "residue.txt").write_text("half-written", encoding="utf-8")
    (work / "journal.json").write_text(
        json.dumps(
            {
                "schema": 1,
                "from_version": None,
                "to_version": "v2026.12.10",
                "entries": [{"rel": "residue.txt", "action": "create"}],
            }
        ),
        encoding="utf-8",
    )

    async def no_version(*args, **kwargs):
        return SimpleNamespace(latest_version=None, blocked_reason="测试未联网")

    monkeypatch.setattr(update_module, "check_update", no_version)
    outcome = await update_module.install_fresh(
        root, source="GitHub", download_dir=tmp_path / "dl"
    )
    # 不再是「既不是空目录，也不像三月七安装目录」的永久拒绝。
    assert "不是空目录" not in outcome.message
    assert "测试未联网" in outcome.message
    assert not work.exists()
    assert not (root / "residue.txt").exists()


@pytest.mark.asyncio
async def test_install_update_reports_blocking_when_rollback_fails(
    tmp_path: Path, monkeypatch
) -> None:
    """回滚失败（rolled_back=False）必须收敛为 blocking=True，调用方据此停任务。"""

    from m7a_adapter.installation import update as update_module
    from m7a_adapter.installation.apply import M7AUpdateApplyError
    from m7a_adapter.installation.discover import (
        DiscoveryResult,
        UpdateCandidate,
    )

    root = tmp_path / "m7a"
    root.mkdir()
    candidate = UpdateCandidate(
        current_version="v2026.12.9",
        latest_version="v2026.12.10",
        source="GitHub",
        asset_kind="7z",
        download_url="https://example.invalid/update.7z",
    )

    async def fake_check(*args, **kwargs):
        return DiscoveryResult(
            current_version="v2026.12.9",
            latest_version="v2026.12.10",
            update_available=True,
            candidate=candidate,
        )

    async def fake_download(*args, **kwargs):
        package = tmp_path / "dl" / "pkg.7z"
        package.parent.mkdir(parents=True, exist_ok=True)
        package.write_bytes(b"pkg")
        return package

    def failing_apply(*args, **kwargs):
        raise M7AUpdateApplyError("回滚未完成", rolled_back=False)

    monkeypatch.setattr(update_module, "check_update", fake_check)
    monkeypatch.setattr(update_module, "_download_with_space_check", fake_download)
    monkeypatch.setattr(update_module, "check_no_process_running", lambda _: None)
    monkeypatch.setattr(update_module, "check_writable", lambda _: None)
    monkeypatch.setattr(update_module, "read_version", lambda _: "2026.12.9")
    monkeypatch.setattr(update_module, "apply_package", failing_apply)

    outcome = await update_module.install_update(
        root, source="GitHub", download_dir=tmp_path / "dl"
    )
    assert outcome.updated is False
    assert outcome.blocking is True
    assert outcome.installable is False
    assert "回滚未完成" in outcome.message


@pytest.mark.asyncio
async def test_install_fresh_ignores_own_staging_leftovers(
    tmp_path: Path, monkeypatch
) -> None:
    """崩在写 journal 之前只剩 .automas_update/ 时，不应永久判为「不是三月七目录」。"""

    from types import SimpleNamespace

    from m7a_adapter.installation import update as update_module

    root = tmp_path / "fresh"
    stage = root / ".automas_update" / "stage"
    stage.mkdir(parents=True)
    (stage / "half-extracted.bin").write_bytes(b"x")

    async def no_version(*args, **kwargs):
        return SimpleNamespace(latest_version=None, blocked_reason="测试未联网")

    monkeypatch.setattr(update_module, "check_update", no_version)
    outcome = await update_module.install_fresh(
        root, source="GitHub", download_dir=tmp_path / "dl"
    )
    assert "不是空目录" not in outcome.message
    assert "测试未联网" in outcome.message


@pytest.mark.asyncio
async def test_install_fresh_keeps_scene_when_process_still_running(
    tmp_path: Path, monkeypatch
) -> None:
    """回滚 pending journal 前必须查进程占用：有进程跑在目录里就保留现场。"""

    from m7a_adapter.installation import update as update_module
    from m7a_adapter.installation.guards import GuardFailure

    root = tmp_path / "fresh"
    work = root / ".automas_update"
    work.mkdir(parents=True)
    (root / "residue.txt").write_text("half-written", encoding="utf-8")
    journal = work / "journal.json"
    journal.write_text(
        json.dumps(
            {
                "schema": 1,
                "from_version": None,
                "to_version": "v2026.12.10",
                "entries": [{"rel": "residue.txt", "action": "create"}],
            }
        ),
        encoding="utf-8",
    )

    monkeypatch.setattr(
        update_module,
        "check_no_process_running",
        lambda _root: GuardFailure("March7th Assistant.exe（PID 42）正在使用该目录"),
    )
    outcome = await update_module.install_fresh(
        root, source="GitHub", download_dir=tmp_path / "dl"
    )
    assert "正在使用该目录" in outcome.message
    # 现场必须保留：journal 与残留文件都还在，等用户关掉三月七后重试。
    assert journal.is_file()
    assert (root / "residue.txt").is_file()


# ── Mirror 酱单次检查与增量更新 ───────────────────────────────────────


def _incremental_zip(
    target: Path,
    *,
    version: str = "2026.12.10",
    root: str = "March7thAssistant_full",
    changes: dict | None = None,
    files: dict[str, bytes] | None = None,
) -> None:
    prefix = f"{root}/" if root else ""
    payload = files
    if payload is None:
        payload = {
            "assets/config/version.txt": f"v{version}".encode(),
            "a/1.txt": b"content_a1_v2",
            "c/5.txt": b"content_c5",
        }
        changes = changes or {
            "modified": ["a/1.txt", "assets/config/version.txt"],
            "added": ["c/5.txt"],
            "deleted": ["b/3.txt", "b/sub/4.txt"],
            "added_dir": ["c"],
            "deleted_dir": ["b", "b/sub"],
        }
    with zipfile.ZipFile(target, "w") as archive:
        archive.writestr("changes.json", json.dumps(changes or {}))
        for name, data in payload.items():
            archive.writestr(f"{prefix}{name}" if prefix else name, data)


def _live_tree(root: Path, version: str = "v2026.12.9") -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / "m7a.exe").write_bytes(b"old-cli")
    (root / "March7th Assistant.exe").write_bytes(b"old-game")
    (root / "a").mkdir()
    (root / "a" / "1.txt").write_bytes(b"content_a1_v1")
    (root / "a" / "2.txt").write_bytes(b"content_a2")
    (root / "b").mkdir()
    (root / "b" / "3.txt").write_bytes(b"content_b3")
    (root / "b" / "sub").mkdir()
    (root / "b" / "sub" / "4.txt").write_bytes(b"content_b_sub_4")
    (root / "keep.txt").write_bytes(b"user-owned")
    _write_version(root, version)


def test_apply_incremental_package_deletes_and_writes(tmp_path: Path) -> None:
    install = tmp_path / "m7a"
    _live_tree(install)
    package = tmp_path / "patch.zip"
    _incremental_zip(package)

    result = apply_package(
        package,
        install,
        from_version="v2026.12.9",
        to_version="v2026.12.10",
        seven_zip=None,
        update_type="incremental",
    )
    assert result.to_version == "v2026.12.10"
    assert (install / "a" / "1.txt").read_bytes() == b"content_a1_v2"
    assert (install / "a" / "2.txt").read_bytes() == b"content_a2"
    assert (install / "c" / "5.txt").read_bytes() == b"content_c5"
    assert not (install / "b" / "3.txt").exists()
    assert not (install / "b" / "sub" / "4.txt").exists()
    assert (install / "keep.txt").read_bytes() == b"user-owned"
    assert read_version(install) == "2026.12.10"
    assert not has_pending_journal(install)


def test_apply_incremental_keeps_non_empty_deleted_dir(tmp_path: Path) -> None:
    install = tmp_path / "m7a"
    _live_tree(install)
    (install / "b" / "user.txt").write_bytes(b"user-owned")
    package = tmp_path / "patch.zip"
    _incremental_zip(package)

    apply_package(
        package,
        install,
        from_version="v2026.12.9",
        to_version="v2026.12.10",
        seven_zip=None,
        update_type="incremental",
    )
    assert not (install / "b" / "3.txt").exists()
    assert (install / "b" / "user.txt").read_bytes() == b"user-owned"
    assert (install / "b").is_dir()


def test_apply_incremental_failure_rolls_back_deleted_files(
    tmp_path: Path, monkeypatch
) -> None:
    install = tmp_path / "m7a"
    _live_tree(install)
    package = tmp_path / "patch.zip"
    _incremental_zip(package)
    from m7a_adapter.installation import apply as apply_module

    real_read = apply_module.read_version

    def stale_final(root: Path) -> str:
        if root == install:
            return "v2026.12.9"
        return real_read(root)

    monkeypatch.setattr(apply_module, "read_version", stale_final)
    with pytest.raises(M7AUpdateApplyError) as error:
        apply_module.apply_package(
            package,
            install,
            from_version="v2026.12.9",
            to_version="v2026.12.10",
            seven_zip=None,
            update_type="incremental",
        )
    assert error.value.rolled_back is True
    assert (install / "a" / "1.txt").read_bytes() == b"content_a1_v1"
    assert (install / "b" / "3.txt").read_bytes() == b"content_b3"
    assert (install / "b" / "sub" / "4.txt").read_bytes() == b"content_b_sub_4"
    assert not (install / "c").exists()
    assert not has_pending_journal(install)


def test_apply_incremental_rejects_missing_or_bad_changes(tmp_path: Path) -> None:
    install = tmp_path / "m7a"
    _live_tree(install)
    missing = tmp_path / "missing.zip"
    _make_zip(
        missing,
        {"assets/config/version.txt": b"v2026.12.10"},
        root="March7thAssistant_full",
    )
    with pytest.raises(Exception, match="changes.json"):
        apply_package(
            missing,
            install,
            from_version="v2026.12.9",
            to_version="v2026.12.10",
            seven_zip=None,
            update_type="incremental",
        )

    escape = tmp_path / "escape.zip"
    _incremental_zip(
        escape,
        changes={
            "modified": ["a/1.txt", "../escape.txt"],
            "added": [],
            "deleted": [],
        },
    )
    with pytest.raises(Exception, match="不安全路径"):
        apply_package(
            escape,
            install,
            from_version="v2026.12.9",
            to_version="v2026.12.10",
            seven_zip=None,
            update_type="incremental",
        )


@pytest.mark.asyncio
async def test_discover_mirror_single_request_with_incremental(
    monkeypatch,
) -> None:
    from m7a_adapter.installation import discover as discover_module

    calls: list[dict] = []

    async def fake_request(rid, *, params, proxy=None, timeout=None):
        calls.append(dict(params))
        return {
            "data": {
                "version_name": "2026.12.10",
                "release_note": "notes",
                "url": "https://example.invalid/patch.zip",
                "sha256": "a" * 64,
                "update_type": "incremental",
                "filesize": 123,
            }
        }

    monkeypatch.setattr(discover_module, "request_mirror_resource", fake_request)
    result = await discover_module.discover(
        current_version="2026.12.9",
        source="MirrorChyan",
        channel="stable",
        cdk="CDK",
        incremental_eligible=True,
    )
    assert len(calls) == 1
    assert calls[0]["cdk"] == "CDK"
    assert calls[0]["current_version"] == "2026.12.9"
    assert calls[0]["channel"] == "stable"
    assert result.candidate is not None
    assert result.candidate.update_type == "incremental"
    assert result.candidate.filesize == 123


@pytest.mark.asyncio
async def test_discover_mirror_without_cdk_pends_download_authorization(
    monkeypatch,
) -> None:
    from m7a_adapter.installation import discover as discover_module

    calls: list[dict] = []

    async def fake_request(rid, *, params, proxy=None, timeout=None):
        calls.append(dict(params))
        return {"data": {"version_name": "2026.12.10", "release_note": "notes"}}

    monkeypatch.setattr(discover_module, "request_mirror_resource", fake_request)
    result = await discover_module.discover(
        current_version="2026.12.9",
        source="MirrorChyan",
        cdk="",
        incremental_eligible=False,
    )
    assert len(calls) == 1
    assert calls[0]["cdk"] == ""
    assert "current_version" not in calls[0]
    assert result.update_available is True
    assert result.download_authorization_pending is True
    assert result.blocked_reason is None


@pytest.mark.asyncio
async def test_install_update_falls_back_to_full_after_incremental_failure(
    tmp_path: Path, monkeypatch
) -> None:
    from m7a_adapter.installation import update as update_module
    from m7a_adapter.installation.apply import ApplyResult, M7AUpdateApplyError
    from m7a_adapter.installation.discover import (
        DiscoveryResult,
        UpdateCandidate,
    )

    root = tmp_path / "m7a"
    root.mkdir()
    (root / "m7a.exe").write_bytes(b"m7a")
    _write_version(root, "v2026.12.9")
    incremental = UpdateCandidate(
        current_version="v2026.12.9",
        latest_version="v2026.12.10",
        source="MirrorChyan",
        asset_kind="zip",
        download_url="https://example.invalid/patch.zip",
        sha256="a" * 64,
        update_type="incremental",
    )
    full = UpdateCandidate(
        current_version="v2026.12.9",
        latest_version="v2026.12.10",
        source="MirrorChyan",
        asset_kind="zip",
        download_url="https://example.invalid/full.zip",
        sha256="b" * 64,
        update_type="full",
    )

    async def fake_check(*args, **kwargs):
        return DiscoveryResult(
            current_version="v2026.12.9",
            latest_version="v2026.12.10",
            update_available=True,
            candidate=incremental,
            incremental_requested=True,
        )

    async def fake_full(*args, **kwargs):
        return full

    async def fake_download(candidate, package, **kwargs):
        package.parent.mkdir(parents=True, exist_ok=True)
        package.write_bytes(b"pkg")
        return package

    applied_types: list[str] = []

    def fake_apply(package, install_root, *, update_type="full", **kwargs):
        applied_types.append(update_type)
        if update_type == "incremental":
            raise M7AUpdateApplyError("增量失败", rolled_back=True)
        _write_version(install_root, "v2026.12.10")
        return ApplyResult("v2026.12.9", "v2026.12.10", 2)

    monkeypatch.setattr(update_module, "check_update", fake_check)
    monkeypatch.setattr(update_module, "request_full_candidate", fake_full)
    monkeypatch.setattr(update_module, "_download_with_space_check", fake_download)
    monkeypatch.setattr(update_module, "check_no_process_running", lambda _: None)
    monkeypatch.setattr(update_module, "check_writable", lambda _: None)
    monkeypatch.setattr(update_module, "apply_package", fake_apply)
    monkeypatch.setattr(update_module, "read_version", lambda _: "v2026.12.9")

    outcome = await update_module.install_update(
        root,
        source="MirrorChyan",
        cdk="CDK",
        download_dir=tmp_path / "dl",
    )
    assert applied_types == ["incremental", "full"]
    assert outcome.updated is True
    assert outcome.current_version == "v2026.12.10"
    assert outcome.blocking is False


def test_apply_incremental_with_prefixed_manifest_paths(tmp_path: Path) -> None:
    """清单路径带全量包顶层前缀时同样正确剥离并安装。"""

    install = tmp_path / "m7a"
    _live_tree(install)
    package = tmp_path / "prefixed.zip"
    with zipfile.ZipFile(package, "w") as archive:
        archive.writestr(
            "changes.json",
            json.dumps(
                {
                    "modified": [
                        "March7thAssistant_full/a/1.txt",
                        "March7thAssistant_full/assets/config/version.txt",
                    ],
                    "added": ["March7thAssistant_full/c/5.txt"],
                    "deleted": ["March7thAssistant_full/b/3.txt"],
                    "added_dir": ["March7thAssistant_full/c"],
                    "deleted_dir": ["March7thAssistant_full/b"],
                }
            ),
        )
        archive.writestr("March7thAssistant_full/a/1.txt", b"content_a1_v2")
        archive.writestr(
            "March7thAssistant_full/assets/config/version.txt", b"v2026.12.10"
        )
        archive.writestr("March7thAssistant_full/c/5.txt", b"content_c5")
    apply_package(
        package,
        install,
        from_version="v2026.12.9",
        to_version="v2026.12.10",
        seven_zip=None,
        update_type="incremental",
    )
    assert (install / "a" / "1.txt").read_bytes() == b"content_a1_v2"
    assert (install / "c" / "5.txt").read_bytes() == b"content_c5"
    assert not (install / "b" / "3.txt").exists()
    assert read_version(install) == "2026.12.10"


@pytest.mark.asyncio
async def test_install_update_skips_fallback_when_local_state_changed(
    tmp_path: Path, monkeypatch
) -> None:
    """增量失败前本地版本已变化（用户自行升级）时，不得用旧候选回退全量。"""

    from m7a_adapter.installation import update as update_module
    from m7a_adapter.installation.apply import M7AUpdateApplyError
    from m7a_adapter.installation.discover import DiscoveryResult, UpdateCandidate

    root = tmp_path / "m7a"
    root.mkdir()
    (root / "m7a.exe").write_bytes(b"m7a")
    _write_version(root, "v2026.12.9")
    incremental = UpdateCandidate(
        current_version="v2026.12.9",
        latest_version="v2026.12.10",
        source="MirrorChyan",
        asset_kind="zip",
        download_url="https://example.invalid/patch.zip",
        sha256="a" * 64,
        update_type="incremental",
    )
    full_requests: list[object] = []

    async def fake_check(*args, **kwargs):
        return DiscoveryResult(
            current_version="v2026.12.9",
            latest_version="v2026.12.10",
            update_available=True,
            candidate=incremental,
            incremental_requested=True,
        )

    async def fake_full(*args, **kwargs):
        full_requests.append(kwargs)
        raise AssertionError("本地状态已变化时不应申请全量回退")

    async def fake_download(candidate, package, **kwargs):
        package.parent.mkdir(parents=True, exist_ok=True)
        package.write_bytes(b"pkg")
        return package

    def fake_apply(package, install_root, *, update_type="full", **kwargs):
        # 应用失败时本地版本已被用户升级。
        _write_version(install_root, "v2026.12.11")
        raise M7AUpdateApplyError("增量失败", rolled_back=True)

    monkeypatch.setattr(update_module, "check_update", fake_check)
    monkeypatch.setattr(update_module, "request_full_candidate", fake_full)
    monkeypatch.setattr(update_module, "_download_with_space_check", fake_download)
    monkeypatch.setattr(update_module, "check_no_process_running", lambda _: None)
    monkeypatch.setattr(update_module, "check_writable", lambda _: None)
    monkeypatch.setattr(update_module, "apply_package", fake_apply)
    monkeypatch.setattr(update_module, "read_version", lambda _: read_version(root))

    outcome = await update_module.install_update(
        root,
        source="MirrorChyan",
        cdk="CDK",
        download_dir=tmp_path / "dl",
    )
    assert full_requests == []
    assert outcome.updated is False
    assert outcome.blocking is False
    assert read_version(root) == "2026.12.11"


@pytest.mark.asyncio
async def test_fallback_full_rechecks_process_and_version_before_apply(
    tmp_path: Path, monkeypatch
) -> None:
    """回退全量包下载完成后若程序已启动或版本变化，不再应用。"""

    from m7a_adapter.installation import update as update_module
    from m7a_adapter.installation.apply import ApplyResult, M7AUpdateApplyError
    from m7a_adapter.installation.discover import DiscoveryResult, UpdateCandidate

    root = tmp_path / "m7a"
    root.mkdir()
    (root / "m7a.exe").write_bytes(b"m7a")
    _write_version(root, "v2026.12.9")
    incremental = UpdateCandidate(
        current_version="v2026.12.9",
        latest_version="v2026.12.10",
        source="MirrorChyan",
        asset_kind="zip",
        download_url="https://example.invalid/patch.zip",
        sha256="a" * 64,
        update_type="incremental",
    )
    full = UpdateCandidate(
        current_version="v2026.12.9",
        latest_version="v2026.12.10",
        source="MirrorChyan",
        asset_kind="zip",
        download_url="https://example.invalid/full.zip",
        sha256="b" * 64,
        update_type="full",
    )
    full_applied = False

    async def fake_check(*args, **kwargs):
        return DiscoveryResult(
            current_version="v2026.12.9",
            latest_version="v2026.12.10",
            update_available=True,
            candidate=incremental,
            incremental_requested=True,
        )

    async def fake_full(*args, **kwargs):
        return full

    async def fake_download(candidate, package, **kwargs):
        package.parent.mkdir(parents=True, exist_ok=True)
        package.write_bytes(b"pkg")
        return package

    def fake_apply(package, install_root, *, update_type="full", **kwargs):
        nonlocal full_applied
        if update_type == "incremental":
            raise M7AUpdateApplyError("增量失败", rolled_back=True)
        full_applied = True
        _write_version(install_root, "v2026.12.10")
        return ApplyResult("v2026.12.9", "v2026.12.10", 2)

    process_started = {"value": False}

    def fake_running(root_arg):
        from m7a_adapter.installation.guards import GuardFailure

        return (
            GuardFailure("March7th Assistant.exe（PID 1）正在使用该目录")
            if process_started["value"]
            else None
        )

    monkeypatch.setattr(update_module, "check_update", fake_check)
    monkeypatch.setattr(update_module, "request_full_candidate", fake_full)
    monkeypatch.setattr(update_module, "_download_with_space_check", fake_download)
    monkeypatch.setattr(update_module, "check_no_process_running", fake_running)
    monkeypatch.setattr(update_module, "check_writable", lambda _: None)
    monkeypatch.setattr(update_module, "apply_package", fake_apply)
    monkeypatch.setattr(update_module, "read_version", lambda _: "v2026.12.9")

    original_full = fake_download

    async def start_process_during_fallback(candidate, package, **kwargs):
        if candidate.update_type == "full":
            process_started["value"] = True
        return await original_full(candidate, package, **kwargs)

    monkeypatch.setattr(
        update_module, "_download_with_space_check", start_process_during_fallback
    )
    outcome = await update_module.install_update(
        root,
        source="MirrorChyan",
        cdk="CDK",
        download_dir=tmp_path / "dl",
    )
    assert full_applied is False
    assert outcome.updated is False
    assert "正在使用该目录" in outcome.message
