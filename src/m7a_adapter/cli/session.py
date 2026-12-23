"""目标执行器只读检测。当前桌面的 HWND + 实际可执行文件识别已启动本地游戏。"""

from __future__ import annotations

import os
from pathlib import Path

from auto_mas_core.host.utils import get_logger

from m7a_adapter.cli.probe import UpstreamStatus

logger = get_logger("三月七会话")
VERIFIED_UPSTREAM_VERSION = "v2026.12.20"


def _has_game_window(executable: Path) -> bool:
    import psutil
    import win32gui
    import win32process
    import win32ts

    session_id = win32ts.ProcessIdToSessionId(os.getpid())
    found = False

    def inspect(hwnd, _):
        nonlocal found
        try:
            if (
                found
                or not win32gui.IsWindowVisible(hwnd)
                or win32gui.GetClassName(hwnd) != "UnityWndClass"
            ):
                return True
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            if win32ts.ProcessIdToSessionId(pid) == session_id:
                found = os.path.samefile(psutil.Process(pid).exe(), executable)
        except Exception:
            # 枚举期间 HWND 可以消失；打不开进程或核不准文件时不能据此判定可用。
            pass
        return True

    win32gui.EnumWindows(inspect, None)
    return found


def target_reason(snapshot: UpstreamStatus) -> str | None:
    if snapshot.elevation != "admin":
        return "目标会话无法直接运行三月七；不会提权、切换用户或转到主桌面"
    version = str(snapshot.raw.get("version") or snapshot.version or "").strip()
    if version != VERIFIED_UPSTREAM_VERSION:
        logger.warning(
            f"当前三月七版本（{version or '未知'}）未经非主桌面任务边界验证，"
            f"已跳过版本阻断并按当前契约继续运行（已核验基线：{VERIFIED_UPSTREAM_VERSION}）"
        )
    if snapshot.raw.get("control_backend") != "local":
        return "目标会话仅支持三月七本机 Windows 控制后端，请检查目标账户配置与上游版本"
    game = snapshot.raw.get("game_path")
    try:
        if isinstance(game, str):
            exe = Path(game)
            if (
                exe.is_absolute()
                and exe.suffix.lower() == ".exe"
                and exe.is_file()
                and _has_game_window(exe)
            ):
                return None
    except Exception:
        # 平台 API 或窗口/路径无法确认：不启动 CLI 任务，不尝试渠道启动器。
        pass
    return (
        "请先在目标 Windows 会话中打开已配置的本地游戏；未确认对应游戏窗口，本次不运行"
    )
