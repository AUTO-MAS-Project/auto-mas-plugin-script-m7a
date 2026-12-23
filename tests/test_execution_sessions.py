"""用已发布 dev6 SDK 验证非主桌面准入，以及插件启动和安装边界。"""

from __future__ import annotations

import asyncio
from contextlib import ExitStack, contextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from auto_mas_core import encrypted
from auto_mas_core.adapters.script import ExecutionSessionCheckContext
from auto_mas_core.execution_session import ExecutionSessionSpec

from m7a_adapter import PLUGIN
from m7a_adapter.cli.probe import UpstreamStatus
from m7a_adapter.config.script import M7AConfig
from m7a_adapter.config.user import M7AUserConfig
from m7a_adapter.tasks import expander as l3


@pytest.mark.parametrize("ref", ["main", "child_session", "local_user:test-channel"])
@pytest.mark.asyncio
async def test_declaration_uses_native_cli_not_game_binding(tmp_path, monkeypatch, ref):
    monkeypatch.setattr("m7a_adapter.plugin.sys.platform", "win32")
    config = M7AConfig()
    config.info.path = tmp_path
    context = ExecutionSessionCheckContext(ExecutionSessionSpec.resolve(ref))
    expected = None if ref == "main" else "unsupported_config"
    assert await PLUGIN.decl.execution_session_reason(config, context) == expected
    (tmp_path / "m7a.exe").touch()
    assert await PLUGIN.decl.execution_session_reason(config, context) is None
    monkeypatch.setattr("m7a_adapter.plugin.sys.platform", "linux")
    assert await PLUGIN.decl.execution_session_reason(config, context) == expected


def test_session_declaration_reuses_account_schema_and_marks_update_credential():
    # SDK 的加密标记是插件侧契约：不锁定宿主私有的投影实现或假造其消息。
    decl = PLUGIN.decl
    assert decl.script_type is M7AConfig
    assert decl.user_type is M7AUserConfig
    assert {"task", "account"} <= M7AUserConfig.InfoFields.model_fields.keys()
    assert {"last_run_id", "last_status", "last_finished_at"} <= (
        M7AUserConfig.DataFields.model_fields.keys()
    )
    marker = M7AConfig.UpdateFields.model_fields["mirror_chyan_cdk"]
    assert encrypted() in marker.metadata


@pytest.mark.parametrize(
    "elevation,backend,ok",
    [
        ("admin", "local", True),
        ("uac", "local", False),
        ("task", "local", False),
        ("", "local", False),
        ("admin", "adb", False),
        ("admin", None, False),
    ],
)
@pytest.mark.asyncio
async def test_target_checks_direct_local_control_without_changing_upstream(
    monkeypatch, tmp_path, elevation, backend, ok
):
    game = tmp_path / "game.exe"
    game.touch()
    monkeypatch.setattr(
        "m7a_adapter.cli.session._has_game_window", lambda exe: exe == game
    )
    snap = UpstreamStatus(
        elevation=elevation,
        raw={
            "version": "v2026.12.20",
            "control_backend": backend,
            "game_path": str(game),
        },
    )
    monkeypatch.setattr(l3, "is_worker", lambda: True)
    assert (await l3.M7AExpander._blocking_reason(snap) is None) == ok
    monkeypatch.setattr(l3, "is_worker", lambda: False)
    assert await l3.M7AExpander._blocking_reason(snap) is None


@pytest.mark.asyncio
async def test_worker_rechecks_under_one_lock_without_update_recovery_or_commit(
    tmp_path, monkeypatch
):
    root = tmp_path
    calls = []

    @contextmanager
    def access(_):
        calls.append("acquire")
        try:
            yield
        finally:
            calls.append("release")

    config = SimpleNamespace(
        info=SimpleNamespace(path=root, installed_version=""), commit=AsyncMock()
    )
    state = l3.M7AExpander.__new__(l3.M7AExpander)
    state.script_config = config
    state._access = ExitStack()
    state._root = None
    state._pending_logs = []
    monkeypatch.setattr(l3, "installation_access", access)
    monkeypatch.setattr(l3, "is_worker", lambda: True)
    monkeypatch.setattr(l3, "require_install", lambda path: path)
    monkeypatch.setattr(l3, "has_pending_journal", lambda _: False)
    uncalled = AsyncMock(
        side_effect=AssertionError("worker must not alter the install")
    )
    monkeypatch.setattr(l3, "recover_pending", uncalled)
    monkeypatch.setattr(l3, "install_update", uncalled)
    game = tmp_path / "game.exe"
    game.touch()
    monkeypatch.setattr(
        "m7a_adapter.cli.session._has_game_window", lambda exe: exe == game
    )
    status = AsyncMock(
        side_effect=[
            UpstreamStatus(
                elevation="admin",
                raw={
                    "version": "v2026.12.20",
                    "control_backend": "local",
                    "game_path": str(game),
                },
            ),
            UpstreamStatus(
                elevation="task",
                raw={
                    "version": "v2026.12.20",
                    "control_backend": "local",
                    "game_path": str(game),
                },
            ),
        ]
    )
    monkeypatch.setattr(l3.probe, "status_fresh", status)
    assert await state.check() is None
    with pytest.raises(RuntimeError, match="目标会话无法直接运行"):
        await state.prepare()
    await state.finish()
    assert calls == ["acquire", "release"]
    assert status.await_count == 2
    uncalled.assert_not_awaited()
    config.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_host_hook_releases_on_cancellation_before_remote_dispatch(
    tmp_path, monkeypatch
):
    config = M7AConfig()
    config.info.path = tmp_path
    seen = []

    @contextmanager
    def access(root):
        seen.append(("hold", root))
        try:
            yield
        finally:
            seen.append(("free", root))

    prep = AsyncMock(side_effect=asyncio.CancelledError)
    monkeypatch.setattr(l3, "installation_access", access)
    monkeypatch.setattr(l3, "require_install", lambda p: p)
    monkeypatch.setattr(
        l3, "M7AExpander", lambda script, cfg: SimpleNamespace(_prepare_install=prep)
    )
    with pytest.raises(asyncio.CancelledError):
        await PLUGIN.decl.execution_session_prepare(object(), config)
    prep.assert_awaited_once_with(tmp_path)
    assert seen == [("hold", tmp_path), ("free", tmp_path)]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "task,workflow,account",
    [
        ("main", "", ""),
        ("daily", "", ""),
        ("screen_test", "组合流程", ""),
        ("screen_test", "", "all"),
        ("character_export", "", "另外一个账号"),
    ],
)
async def test_worker_allows_regular_tasks_workflows_and_accounts_after_checks(
    tmp_path, monkeypatch, task, workflow, account
):
    from m7a_adapter.cli import runner
    from m7a_adapter.cli.process import RawProcessResult

    cli = tmp_path / "m7a.exe"
    cli.touch()
    game = tmp_path / "game.exe"
    game.touch()
    monkeypatch.setattr(runner, "is_worker", lambda: True)
    monkeypatch.setattr(
        "m7a_adapter.cli.session._has_game_window", lambda exe: exe.samefile(game)
    )
    snap = UpstreamStatus(
        elevation="admin",
        raw={
            "control_backend": "local",
            "version": "v2026.12.23",
            "game_path": str(game),
        },
    )
    status = AsyncMock(return_value=snap)
    monkeypatch.setattr(runner.probe, "status_fresh", status)
    raw = AsyncMock(
        return_value=RawProcessResult(0, '{"run_id":"example","status":"success"}', "")
    )
    monkeypatch.setattr(runner, "run_raw", raw)
    target = runner.RunTarget(
        "Workflow" if workflow else "Task", task, workflow, account
    )
    result = await runner.run_target(tmp_path, target, timeout_seconds=1)
    status.assert_awaited_once_with(tmp_path)
    raw.assert_awaited_once()
    assert result.success and result.run_id == "example"
    assert (
        raw.await_args.args == (cli, target.cli_args())
        and raw.await_args.kwargs["cwd"] == tmp_path
    )


def test_unknown_upstream_version_warns_without_blocking(monkeypatch, tmp_path):
    from m7a_adapter.cli.session import target_reason

    game = tmp_path / "game.exe"
    game.touch()
    monkeypatch.setattr(
        "m7a_adapter.cli.session._has_game_window", lambda exe: exe == game
    )
    assert (
        target_reason(
            UpstreamStatus(
                elevation="admin",
                raw={
                    "control_backend": "local",
                    "version": "v2099.1.1",
                    "game_path": str(game),
                },
            )
        )
        is None
    )


def test_native_window_check_rejects_other_session_image_and_hidden_windows(
    tmp_path, monkeypatch
):
    import os
    import sys

    import psutil

    from m7a_adapter.cli.session import _has_game_window

    game = tmp_path / "game.exe"
    impostor = tmp_path / "other.exe"
    game.touch()
    impostor.touch()
    handles = [1, 2, 3, 4]
    monkeypatch.setitem(
        sys.modules,
        "win32gui",
        SimpleNamespace(
            IsWindowVisible=lambda hwnd: hwnd != 3,
            GetClassName=lambda hwnd: "Other" if hwnd == 4 else "UnityWndClass",
            EnumWindows=lambda fn, _: [fn(i, None) for i in handles],
        ),
    )
    monkeypatch.setitem(
        sys.modules,
        "win32process",
        SimpleNamespace(GetWindowThreadProcessId=lambda hwnd: (0, hwnd)),
    )
    monkeypatch.setitem(
        sys.modules,
        "win32ts",
        SimpleNamespace(
            ProcessIdToSessionId=lambda pid: (
                99 if pid == 1 and pid != os.getpid() else 22
            )
        ),
    )
    monkeypatch.setattr(
        psutil,
        "Process",
        lambda pid: SimpleNamespace(exe=lambda: str(impostor if pid == 2 else game)),
    )
    assert not _has_game_window(game)
    handles.append(5)
    assert _has_game_window(game)


@pytest.mark.parametrize("ref", ["child_session", "local_user:test-channel"])
@pytest.mark.parametrize(
    "task,elevation,allowed",
    [
        ("screen_test", "admin", True),
        ("character_export", "admin", True),
        ("screen_test", "user", False),
        ("screen_test", "uac", False),
        ("screen_test", "task", False),
        ("screen_test", "", False),
    ],
)
@pytest.mark.asyncio
async def test_worker_launches_audited_target_in_place_only_after_fresh_checks(
    tmp_path, monkeypatch, ref, task, elevation, allowed
):
    from m7a_adapter.cli import runner
    from m7a_adapter.cli.process import RawProcessResult

    cli = tmp_path / "m7a.exe"
    cli.touch()
    # 走公开 SDK 的真实声明入口。能选择通道只代表候选，实际权限在目标端复核。
    cfg = M7AConfig()
    cfg.info.path = tmp_path
    ctx = ExecutionSessionCheckContext(ExecutionSessionSpec.resolve(ref))
    with monkeypatch.context() as admission:
        admission.setattr("m7a_adapter.plugin.sys.platform", "win32")
        assert await PLUGIN.decl.execution_session_reason(cfg, ctx) is None
    game = tmp_path / "game.exe"
    game.touch()
    monkeypatch.setattr(runner, "is_worker", lambda: True)
    monkeypatch.setattr(
        "m7a_adapter.cli.session._has_game_window", lambda exe: exe.samefile(game)
    )
    snap = UpstreamStatus(
        elevation=elevation,
        raw={
            "control_backend": "local",
            "version": "v2026.12.20",
            "game_path": str(game),
        },
    )
    status = AsyncMock(return_value=snap)
    monkeypatch.setattr(runner.probe, "status_fresh", status)
    raw = AsyncMock(
        return_value=RawProcessResult(0, '{"run_id":"example","status":"success"}', "")
    )
    monkeypatch.setattr(runner, "run_raw", raw)
    target = runner.RunTarget(task=task)
    result = await runner.run_target(tmp_path, target, timeout_seconds=1)
    status.assert_awaited_once_with(tmp_path)
    if not allowed:
        assert not result.success and result.returncode == runner.EXIT_USAGE
        assert "不会提权" in result.message
        raw.assert_not_awaited()
        return
    raw.assert_awaited_once()
    assert result.success and result.run_id == "example"
    assert (
        raw.await_args.args == (cli, target.cli_args())
        and raw.await_args.kwargs["cwd"] == tmp_path
    )


@pytest.mark.skipif(
    __import__("os").name != "nt", reason="requires Windows kernel named objects"
)
def test_native_install_gate_fails_closed_and_releases(tmp_path, monkeypatch):
    from contextlib import nullcontext

    from m7a_adapter.installation import access

    # Treat each caller as using its own TEMP. The global gate still excludes a second handle.
    monkeypatch.setattr(
        access.script_install, "installation_access", lambda _: nullcontext()
    )
    with access.installation_access(tmp_path):
        with pytest.raises(RuntimeError, match="正被其他会话"):
            with access.installation_access(tmp_path):
                pass
    with access.installation_access(tmp_path):
        pass
