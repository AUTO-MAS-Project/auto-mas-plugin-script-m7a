"""M7A 安装占用：宿主原锁 + 同一路径跨 Windows 会话的运行/写入互斥。"""

from __future__ import annotations

import ctypes
import hashlib
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from auto_mas_core.host.services import script_install


@contextmanager
def installation_access(root: Path) -> Iterator[None]:
    # SDK 的字节锁位于 TEMP；不同 Windows 会话下临时目录可能不同。
    # 只把规范根路径的摘要用作名字，不共享凭据、不放宽对象 ACL，也不写安装文件。
    with script_install.installation_access(root):
        if os.name != "nt":
            yield
            return
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        create = kernel.CreateMutexW
        create.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)
        create.restype = wintypes.HANDLE
        close = kernel.CloseHandle
        close.argtypes = (wintypes.HANDLE,)
        close.restype = wintypes.BOOL
        key = hashlib.sha256(os.fsencode(os.path.normcase(root.resolve()))).hexdigest()
        # 以对象“存在”作为占用，不等待或持有线程级 mutex；关闭最后一个句柄后即释放。
        ctypes.set_last_error(0)
        handle = create(None, False, "Global\\AUTO-MAS-M7A-" + key)
        error = ctypes.get_last_error()
        if not handle:
            raise RuntimeError(
                f"无法确认三月七安装目录占用（Windows {error}），请稍后重试"
            )
        try:
            if error == 183:  # ERROR_ALREADY_EXISTS
                raise RuntimeError("三月七安装目录正被其他会话使用，请稍后重试")
            yield
        finally:
            close(handle)
