"""L3 执行器：安装目录校验、安装锁、上游环境检查与停止信号。"""

from __future__ import annotations

import asyncio
from contextlib import ExitStack
from datetime import UTC, datetime
from pathlib import Path

from auto_mas_core import DeviceHandle, ScriptSkip, TaskMode, UserExpander
from auto_mas_core.execution_session import is_worker
from auto_mas_core.host.core import Config
from auto_mas_core.host.utils import get_logger
from auto_mas_core.host.utils_common_fluxdown_cli import FluxdownCancelUnconfirmed

from m7a_adapter.cli import probe
from m7a_adapter.cli.errors import (  # noqa: F401
    M7ACliError,
    M7ANotInstalled,
    M7AUnsupported,
)
from m7a_adapter.cli.session import desktop_twin_conflict_reason, target_reason
from m7a_adapter.config.script import M7AConfig
from m7a_adapter.config.user import M7AUserConfig
from m7a_adapter.installation import read_version, recover_pending
from m7a_adapter.installation.access import installation_access
from m7a_adapter.installation.apply import has_pending_journal
from m7a_adapter.installation.paths import require_install
from m7a_adapter.installation.update import install_update
from m7a_adapter.notify import send_task_report

logger = get_logger("三月七调度")

AUTO_UPDATE_TIMEOUT = 3600.0


class M7AExpander(UserExpander[M7AConfig]):
    """一个三月七安装目录串行执行其账号；不接管游戏与切号。"""

    def __init__(self, script, config, *, device: DeviceHandle | None = None):
        # 宿主 5.10.0b2.dev2 起按 ``expander_class(script, config, device=...)``
        # 构造 L3；本专项不绑游戏，句柄恒为 None，但签名必须接住。
        super().__init__(script, config, device=device)
        self._access = ExitStack()
        self._root: Path | None = None
        self._auto_update_done = False
        self._pending_logs: list[str] = []
        self.begin_time = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S")

    def can_run_user(self, entry) -> bool:
        # 新版 UserEntry 的剩余天数由专项检查，沿用原生直连账号准入规则。
        return super().can_run_user(entry) and (
            self.task_info.mode != TaskMode.AUTO_PROXY
            or not isinstance(entry, M7AUserConfig)
            or entry.info.remained_day != 0
        )

    def stop_requested(self) -> bool:
        """用户已请求停止：宿主 5.10.0b2.dev2 起先标 cancelled 再取消本任务。

        旧的 ``on_stop_requested`` 钩子已从 SDK 移除，停止信号只经过取消传播；
        取消期间以及取消前已置位的标记都要算作停止。
        """

        return self.cancelled or self.task_info.info.status == "cancelled"

    def build_worker(self, user, config, *, device: DeviceHandle | None = None):
        # 契约：L3 以 ``build_worker(user, config, *, device=None)`` 构造 L4。
        # 账号隐藏 game 绑定、沿用托管设备，宿主派发时不另传独立设备句柄；
        # 这里回落到 L2 交给 L3 的托管设备，供 MAS 接管游戏启停。
        from .worker import M7AWorker

        if device is None:
            device = getattr(self, "device", None)
        return M7AWorker(self, user, config, device=device)

    def _game_binding_error(self) -> str | None:
        """托管绑定了客户端游戏时核对目标类型与设备，避免静默退回三月七自启。"""

        game = getattr(self.script_config, "game", None)
        game_id = getattr(game, "game_id", "-")
        if game_id is None or game_id == "-":
            return None
        games = getattr(Config, "GameConfig", None)
        entry = games.get(game_id) if games is not None else None
        if entry is None:
            return "绑定的游戏目标已不存在，请重新选择游戏或取消绑定"
        info = getattr(entry, "info", None)
        if getattr(info, "type", None) != "client":
            return (
                "三月七专项只支持绑定 Windows 进程客户端"
                "（请启用「通用 Windows 进程适配」并添加游戏可执行文件）"
            )
        if getattr(self, "device", None) is None:
            return "已绑定游戏但未取得设备，请在托管设置里选择设备后重试"
        return None

    async def check(self) -> str | ScriptSkip | None:
        """校验安装形态与上游环境；上游忙记良性跳过，环境未就绪记异常。"""

        if reason := self._game_binding_error():
            return reason
        try:
            root = require_install(self.script_config.info.path)
        except M7AUnsupported as error:
            return str(error)
        except M7ANotInstalled as error:
            return str(error)
        if is_worker():
            # 先占用再探测：不能从尚未确认稳定的共享安装树运行 --status。
            self._hold_install(root)
            if has_pending_journal(root):
                return "三月七安装仍有未完成的更新，本次不运行"
            if reason := await asyncio.to_thread(desktop_twin_conflict_reason):
                return reason
        if not is_worker() and not self.script_config.info.installed_version:
            self.script_config.info.installed_version = read_version(root)
        try:
            # 不能用下拉缓存：上一次运行结束后 30 秒内仍会报告 active_run。
            snapshot = await probe.status_fresh(root)
        except (M7ACliError, OSError) as error:
            return f"无法读取三月七运行状态：{error}"
        blocking = await self._blocking_reason(snapshot)
        if blocking:
            return blocking
        hint = snapshot.elevation_hint()
        if hint:
            self._log(hint)
            await self._flush_logs()
        if snapshot.active_run:
            run_id = snapshot.active_run.get("run_id") or "未知编号"
            return ScriptSkip(f"三月七已有任务在运行（{run_id}）")
        return None

    async def prepare(self) -> None:
        if reason := self._game_binding_error():
            raise RuntimeError(reason)
        root = require_install(self.script_config.info.path)
        self._hold_install(root)
        if is_worker():
            if has_pending_journal(root):
                raise RuntimeError("三月七安装仍有未完成的更新，本次不运行")
            if reason := await asyncio.to_thread(desktop_twin_conflict_reason):
                raise RuntimeError(reason)
        else:
            await self._prepare_install(root)

        # 宿主准备和 worker 取得占用之间允许取消、更新或其它运行抢先开始。
        snapshot = await probe.status_fresh(root)
        if reason := await self._blocking_reason(snapshot):
            raise RuntimeError(reason)
        if snapshot.active_run:
            run_id = snapshot.active_run.get("run_id") or "未知编号"
            raise RuntimeError(f"三月七已有任务在运行（{run_id}），本次不执行")

    def _hold_install(self, root: Path) -> None:
        if self._root is None:
            self._access.enter_context(installation_access(root))
            self._root = root
        elif self._root != root:
            raise RuntimeError("运行期间三月七安装目录已变更")

    @staticmethod
    async def _blocking_reason(snapshot: probe.UpstreamStatus) -> str | None:
        if reason := snapshot.blocking_reason():
            return reason
        return await asyncio.to_thread(target_reason, snapshot) if is_worker() else None

    async def _prepare_install(self, root: Path) -> None:
        try:
            await recover_pending(root, send_log=self._log)
        except Exception as error:  # noqa: BLE001 - 安装目录不可确认时宁可拒绝运行
            raise RuntimeError(
                f"三月七上次更新未完成，无法安全运行：{error}"
            ) from error

        await self._auto_update_if_needed(root)
        await self._flush_logs()

        if not self.script_config.info.installed_version:
            self.script_config.info.installed_version = read_version(root)
        await self.script_config.commit()

    async def _auto_update_if_needed(self, root: Path) -> None:
        if self._auto_update_done:
            return
        self._auto_update_done = True
        update = self.script_config.updates
        if update.auto_update_mode != "BeforeRun":
            return
        try:
            outcome = await asyncio.wait_for(
                install_update(
                    root,
                    source=update.source,
                    channel=update.channel,
                    cdk=update.mirror_chyan_cdk,
                    proxy=Config.proxy,
                    download_dir=Path.cwd() / "data" / "m7a_update",
                    send_log=self._log,
                    should_abort=self.stop_requested,
                ),
                timeout=AUTO_UPDATE_TIMEOUT,
            )
        except asyncio.CancelledError:
            raise
        except FluxdownCancelUnconfirmed:
            # 后台写入权还没收敛：不能当成「更新失败照常跑」，安装目录状态未知。
            logger.opt(exception=True).warning("三月七自动更新：下载器状态无法确认")
            raise RuntimeError("三月七更新状态无法确认，不能开始任务") from None
        except TimeoutError:
            logger.warning("三月七自动更新超时，按现有版本继续")
            return
        except Exception as error:  # noqa: BLE001 - 更新失败不阻止本次运行
            logger.opt(exception=True).warning(f"三月七自动更新失败：{error}")
            return
        if outcome.blocking:
            # 目录可能新旧文件混杂：让本轮任务进异常态，别在半坏的安装上驱动游戏。
            raise RuntimeError(outcome.message or "三月七更新未完成")
        if outcome.updated:
            self._log(outcome.message)
        self.script_config.info.installed_version = read_version(root)
        await self.script_config.commit()

    def _log(self, message: str) -> None:
        """更新/检查期间的同步日志：先入队，由协程在等待点写进调度台。"""

        logger.info(message)
        self._pending_logs.append(message)

    async def _flush_logs(self) -> None:
        if not self._pending_logs:
            return
        text = "\n".join(self._pending_logs)
        self._pending_logs.clear()
        try:
            await self.script_info.append_log(text + "\n")
        except Exception as error:  # noqa: BLE001 - 日志失败不改变调度结果
            logger.warning(f"三月七流程日志写入失败：{error}")

    async def finish(self) -> None:
        try:
            await self._flush_logs()
            if self._root is not None:
                probe.invalidate(self._root)
            task_info = getattr(self, "task_info", None)
            script_info = getattr(self, "script_info", None)
            if (
                task_info is not None
                and script_info is not None
                and task_info.mode == TaskMode.AUTO_PROXY
            ):
                await send_task_report(
                    task_info=task_info,
                    script_name=script_info.info.name,
                    users=script_info.users.values(),
                    begin_time=self.begin_time,
                    mode=task_info.mode,
                    fallback_result=getattr(script_info, "result", "") or "",
                )
        finally:
            self._access.close()
            self._root = None


def now_iso() -> str:
    return datetime.now(UTC).astimezone().isoformat(timespec="seconds")


__all__ = ["M7AExpander", "now_iso"]


async def prepare_host_install(script, config) -> None:
    """托管锁内使用宿主配置及下载凭据，绝不把更新/恢复交给目标账户。"""
    if not isinstance(config, M7AConfig):
        raise ValueError("三月七托管类型不匹配")
    root = require_install(config.info.path)
    helper = M7AExpander(script, config)
    with installation_access(root):
        await helper._prepare_install(root)
