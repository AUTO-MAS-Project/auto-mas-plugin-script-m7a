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


@pytest.mark.parametrize("elevation", ["admin", "uac", "task", "user", ""])
@pytest.mark.parametrize("backend", ["local", "cloud", "adb", "playcover", None])
@pytest.mark.asyncio
async def test_worker_aligns_with_main_desktop_without_extra_hard_blocks(
    monkeypatch, elevation, backend
):
    snap = UpstreamStatus(
        elevation=elevation,
        first_run_completed=True,
        game_path_exists=False,
        cloud_game_enable=True,
        raw={"control_backend": backend, "version": "v2099.1.1"},
    )
    monkeypatch.setattr(
        "m7a_adapter.cli.session.desktop_twin_conflict_reason", lambda: None
    )
    monkeypatch.setattr(l3, "is_worker", lambda: True)
    assert await l3.M7AExpander._blocking_reason(snap) is None
    monkeypatch.setattr(l3, "is_worker", lambda: False)
    assert await l3.M7AExpander._blocking_reason(snap) is None


@pytest.mark.asyncio
async def test_worker_still_enforces_main_desktop_blocking_reason(monkeypatch):
    monkeypatch.setattr(
        "m7a_adapter.cli.session.desktop_twin_conflict_reason", lambda: None
    )
    monkeypatch.setattr(l3, "is_worker", lambda: True)
    first_run = UpstreamStatus(first_run_completed=False)
    assert "首次使用" in await l3.M7AExpander._blocking_reason(first_run)
    no_game = UpstreamStatus(game_path_exists=False, cloud_game_enable=False)
    assert "游戏路径" in await l3.M7AExpander._blocking_reason(no_game)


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
    conflict = iter([None, "当前环境正在使用或处于三月七自带「桌面分身」中"])
    monkeypatch.setattr(l3, "desktop_twin_conflict_reason", lambda: next(conflict))
    monkeypatch.setattr(
        "m7a_adapter.cli.session.desktop_twin_conflict_reason", lambda: None
    )
    status = AsyncMock(
        return_value=UpstreamStatus(
            elevation="uac",
            raw={"version": "v2026.12.23", "control_backend": "cloud"},
        )
    )
    monkeypatch.setattr(l3.probe, "status_fresh", status)
    assert await state.check() is None
    with pytest.raises(RuntimeError, match="桌面分身"):
        await state.prepare()
    await state.finish()
    assert calls == ["acquire", "release"]
    assert status.await_count == 1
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
    monkeypatch.setattr(runner, "is_worker", lambda: True)
    monkeypatch.setattr(runner, "desktop_twin_conflict_reason", lambda: None)
    monkeypatch.setattr(
        "m7a_adapter.cli.session.desktop_twin_conflict_reason", lambda: None
    )
    snap = UpstreamStatus(
        elevation="user",
        raw={
            "control_backend": "cloud",
            "version": "v2026.12.23",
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


def test_desktop_twin_env_blocks_and_base_env_preserves_it(monkeypatch):
    from m7a_adapter.cli.process import base_env
    from m7a_adapter.cli.session import DESKTOP_TWIN_ENV, desktop_twin_conflict_reason

    monkeypatch.setenv(DESKTOP_TWIN_ENV, "1")
    assert base_env()[DESKTOP_TWIN_ENV] == "1"
    reason = desktop_twin_conflict_reason()
    assert reason is not None and "桌面分身" in reason


@pytest.mark.parametrize(
    "occupied_mutex,error_code,blocked",
    [
        (None, 2, False),  # ERROR_FILE_NOT_FOUND
        (r"Global\March7thAssistant_DesktopTwin", 0, True),
        (r"Global\March7thAssistant_DesktopTwin_42", 0, True),
        (r"Global\March7thAssistant_DesktopTwin", 5, True),  # ERROR_ACCESS_DENIED
        (r"Global\March7thAssistant_DesktopTwin_42", 5, True),  # ERROR_ACCESS_DENIED
    ],
)
def test_desktop_twin_mutex_detection_and_handle_cleanup(
    monkeypatch, occupied_mutex, error_code, blocked
):
    from m7a_adapter.cli import session

    monkeypatch.delenv(session.DESKTOP_TWIN_ENV, raising=False)
    monkeypatch.setattr(session.sys, "platform", "win32")
    monkeypatch.setattr(session, "_current_session_id", lambda: 42)
    closed = []
    last_error = {"code": 0}
    checked = []

    def fake_open_mutex(_access, _inherit, name):
        checked.append(name)
        if name == occupied_mutex:
            if error_code == 0:
                last_error["code"] = 0
                return 1234
            last_error["code"] = error_code
            return 0
        last_error["code"] = 2
        return 0

    def fake_close_handle(handle):
        closed.append(handle)
        return True

    kernel = SimpleNamespace(
        OpenMutexW=fake_open_mutex,
        CloseHandle=fake_close_handle,
    )
    monkeypatch.setattr(session.ctypes, "WinDLL", lambda *_a, **_kw: kernel)
    monkeypatch.setattr(session.ctypes, "get_last_error", lambda: last_error["code"])

    reason = session.desktop_twin_conflict_reason()
    if blocked:
        assert reason is not None and "桌面分身" in reason
        if error_code == 0:
            assert closed == [1234]
        else:
            assert closed == []
    else:
        assert reason is None
        assert checked == [
            r"Global\March7thAssistant_DesktopTwin",
            r"Global\March7thAssistant_DesktopTwin_42",
        ]
        assert closed == []


@pytest.mark.parametrize("ref", ["child_session", "local_user:test-channel"])
@pytest.mark.parametrize("elevation", ["admin", "user", "uac", "task", ""])
@pytest.mark.asyncio
async def test_worker_launches_without_elevation_or_window_block(
    tmp_path, monkeypatch, ref, elevation
):
    from m7a_adapter.cli import runner
    from m7a_adapter.cli.process import RawProcessResult

    cli = tmp_path / "m7a.exe"
    cli.touch()
    cfg = M7AConfig()
    cfg.info.path = tmp_path
    ctx = ExecutionSessionCheckContext(ExecutionSessionSpec.resolve(ref))
    with monkeypatch.context() as admission:
        admission.setattr("m7a_adapter.plugin.sys.platform", "win32")
        assert await PLUGIN.decl.execution_session_reason(cfg, ctx) is None
    monkeypatch.setattr(runner, "is_worker", lambda: True)
    monkeypatch.setattr(runner, "desktop_twin_conflict_reason", lambda: None)
    monkeypatch.setattr(
        "m7a_adapter.cli.session.desktop_twin_conflict_reason", lambda: None
    )
    snap = UpstreamStatus(
        elevation=elevation,
        raw={"control_backend": "local", "version": "v2026.12.23"},
    )
    status = AsyncMock(return_value=snap)
    monkeypatch.setattr(runner.probe, "status_fresh", status)
    raw = AsyncMock(
        return_value=RawProcessResult(0, '{"run_id":"example","status":"success"}', "")
    )
    monkeypatch.setattr(runner, "run_raw", raw)
    target = runner.RunTarget(task="routine")
    result = await runner.run_target(tmp_path, target, timeout_seconds=1)
    status.assert_awaited_once_with(tmp_path)
    raw.assert_awaited_once()
    assert result.success and result.run_id == "example"
    assert (
        raw.await_args.args == (cli, target.cli_args())
        and raw.await_args.kwargs["cwd"] == tmp_path
    )


@pytest.mark.asyncio
async def test_worker_run_target_aborts_before_probe_on_desktop_twin_conflict(
    tmp_path, monkeypatch
):
    from m7a_adapter.cli import runner

    (tmp_path / "m7a.exe").touch()
    monkeypatch.setattr(runner, "is_worker", lambda: True)
    monkeypatch.setattr(
        runner,
        "desktop_twin_conflict_reason",
        lambda: "当前环境正在使用或处于三月七自带「桌面分身」中",
    )
    unexpected = AsyncMock(side_effect=AssertionError("must not probe or launch"))
    monkeypatch.setattr(runner.probe, "status_fresh", unexpected)
    monkeypatch.setattr(runner, "run_raw", unexpected)
    result = await runner.run_target(
        tmp_path, runner.RunTarget(task="routine"), timeout_seconds=1
    )
    assert not result.success and result.returncode == runner.EXIT_USAGE
    assert "桌面分身" in result.message
    unexpected.assert_not_awaited()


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


@pytest.mark.asyncio
@pytest.mark.parametrize("version_b", ["2026.12.20", None])
async def test_host_prepare_refreshes_saved_install_version_without_update(
    isolated_app_paths, monkeypatch, tmp_path, version_b
):
    import yaml
    from app.config import ConfigCollection, config_manager
    from app.models.task import TaskItem, TaskScriptItem

    store = tmp_path / "m7a-scripts.yaml"
    scripts = ConfigCollection.build([M7AConfig], file=store)
    await scripts.activate()
    version_a = "2026.12.10"
    root_a, root_b = tmp_path / "A", tmp_path / "B"
    for root, version in ((root_a, version_a), (root_b, version_b)):
        (root / "assets" / "config").mkdir(parents=True)
        (root / "m7a.exe").write_bytes(b"fixture")
        if version is not None:
            (root / "assets" / "config" / "version.txt").write_text(
                "v" + version, encoding="utf-8"
            )
    uid = scripts.add(
        M7AConfig,
        payload={
            "info": {"path": str(root_a), "installed_version": version_a},
            "updates": {"auto_update_mode": "Off"},
        },
    )
    await scripts.commit()
    config = scripts[uid]
    # Exactly the path-only config save used by the registered-install picker.
    config.info.path = root_b
    await config.commit()
    assert config.info.installed_version == version_a
    assert config.updates.auto_update_mode == "Off"

    task = TaskItem.build()
    await task.activate()
    item_uid = task.scripts.add(
        TaskScriptItem, payload={"info": {"script_id": str(uid)}}
    )
    await task.scripts.commit()
    item = task.scripts[item_uid]
    install_update = AsyncMock(side_effect=AssertionError("disabled update called"))
    monkeypatch.setattr(l3, "install_update", install_update)
    ticket = await config.lock_x(cascade=False)
    try:
        await PLUGIN.decl.execution_session_prepare(item, config)
    finally:
        await config.unlock(ticket)
    install_update.assert_not_awaited()
    await config_manager.flush()
    assert config.info.path == root_b
    assert config.info.installed_version == (version_b or "")
    saved = yaml.safe_load(store.read_text(encoding="utf-8"))["data"][str(uid)]
    assert saved["info"]["installed_version"] == (version_b or "")
    assert saved["updates"]["auto_update_mode"] == "Off"
    assert (root_a / "assets/config/version.txt").read_text() == "v" + version_a
    version_file_b = root_b / "assets/config/version.txt"
    if version_b is None:
        assert not version_file_b.exists()
    else:
        assert version_file_b.read_text() == "v" + version_b
