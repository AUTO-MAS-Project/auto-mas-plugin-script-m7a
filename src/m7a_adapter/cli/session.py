"""目标执行器只读检测：仅拦截与三月七自带「桌面分身」的运行时冲突。"""

from __future__ import annotations

import ctypes
import os
import sys
from ctypes import wintypes

from m7a_adapter.cli.probe import UpstreamStatus

DESKTOP_TWIN_ENV = "MARCH7TH_DESKTOP_TWIN"
_DESKTOP_TWIN_MUTEX = r"Global\March7thAssistant_DesktopTwin"
_SYNCHRONIZE = 0x00100000
_ERROR_FILE_NOT_FOUND = 2
_ERROR_ACCESS_DENIED = 5
_CONFLICT_MESSAGE = (
    "当前环境正在使用或处于三月七自带「桌面分身」中，"
    "与 AUTO-MAS 执行会话功能冲突，请先退出三月七桌面分身"
)


def _current_session_id() -> int | None:
    if sys.platform != "win32":
        return None
    session_id = wintypes.DWORD()
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.ProcessIdToSessionId.argtypes = (
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    )
    kernel32.ProcessIdToSessionId.restype = wintypes.BOOL
    if kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(session_id)):
        return int(session_id.value)
    return None


def _mutex_reserved(name: str) -> bool:
    """只读探测上游桌面分身全局互斥体；跨权限拒绝访问视为已被其他账户占用。"""
    api = ctypes.WinDLL("kernel32", use_last_error=True)
    api.OpenMutexW.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR)
    api.OpenMutexW.restype = wintypes.HANDLE
    api.CloseHandle.argtypes = (wintypes.HANDLE,)
    api.CloseHandle.restype = wintypes.BOOL
    handle = api.OpenMutexW(_SYNCHRONIZE, False, name)
    if handle:
        try:
            return True
        finally:
            api.CloseHandle(handle)
    error = ctypes.get_last_error()
    if error == _ERROR_FILE_NOT_FOUND:
        return False
    if error == _ERROR_ACCESS_DENIED:
        return True
    raise ctypes.WinError(error)


def desktop_twin_conflict_reason() -> str | None:
    """检测当前进程是否处于三月七桌面分身内，或是否已占用其全局互斥体。"""
    if os.environ.get(DESKTOP_TWIN_ENV):
        return _CONFLICT_MESSAGE
    if sys.platform != "win32":
        return None
    names = [_DESKTOP_TWIN_MUTEX]
    session_id = _current_session_id()
    if session_id is not None:
        names.append(f"{_DESKTOP_TWIN_MUTEX}_{session_id}")
    if any(_mutex_reserved(name) for name in names):
        return _CONFLICT_MESSAGE
    return None


def target_reason(snapshot: UpstreamStatus | None = None) -> str | None:
    """非主桌面执行会话对齐主桌面语义，仅额外拦截三月七自带桌面分身冲突。"""
    del snapshot
    return desktop_twin_conflict_reason()
