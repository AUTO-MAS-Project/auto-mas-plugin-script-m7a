"""经宿主标准设备句柄接管已绑定的 Windows 进程客户端启停。"""

from __future__ import annotations

import asyncio
from contextlib import suppress

from auto_mas_core import DeviceHandle
from auto_mas_core.host.utils import get_logger

logger = get_logger("三月七游戏")

#: 关闭游戏的最长等待；宿主在任务收尾取消后仍要等本协程结束，
#: 无上限的窗口关闭请求会把停止拖过宿主宽限。
STOP_TIMEOUT_SECONDS = 60.0


def managed_game_device(device: DeviceHandle | None) -> DeviceHandle | None:
    """返回由 MAS 接管启停的客户端设备；未绑定客户端游戏时返回 ``None``。"""

    if device is None:
        return None
    info = getattr(getattr(device.control, "config", None), "info", None)
    if getattr(info, "type", None) != "client":
        return None
    return device


async def start_game(device: DeviceHandle) -> None:
    """按设备配置启动客户端；已在运行时由控制器直接返回。"""

    await device.open()


async def stop_game(
    device: DeviceHandle, *, timeout: float = STOP_TIMEOUT_SECONDS
) -> None:
    """按设备配置关闭客户端；已离线且非强制关闭时由控制器直接返回。"""

    try:
        async with asyncio.timeout(timeout):
            await device.close()
    except TimeoutError:
        with suppress(Exception):
            await device.control.refresh()
        logger.warning(f"关闭游戏超过 {timeout:.0f} 秒仍未确认，继续收尾")
