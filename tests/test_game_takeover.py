"""由 MAS 接管 Windows 进程客户端启停：目标参数、启动/关闭编排与绑定校验。"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from auto_mas_core.host.core import Config
from test_runtime import (
    _collections,
    _expander,
    _install_root,
    _user_node,
)

from m7a_adapter.cli.runner import RunResult, RunTarget
from m7a_adapter.tasks.game import managed_game_device


def _device(*, game_type: str = "client") -> SimpleNamespace:
    """宿主设备句柄的最小替身：只带 worker 读取的类型与 open/close。"""

    control = SimpleNamespace(
        config=SimpleNamespace(info=SimpleNamespace(type=game_type)),
        refresh=AsyncMock(),
    )
    return SimpleNamespace(
        control=control,
        device_uid="device",
        open=AsyncMock(),
        close=AsyncMock(),
    )


def test_managed_game_device_requires_bound_client() -> None:
    assert managed_game_device(None) is None
    emulator = _device(game_type="emulator")
    assert managed_game_device(emulator) is None
    client = _device()
    assert managed_game_device(client) is client


def test_run_target_mas_managed_game_never_passes_exit() -> None:
    args = RunTarget(
        kind="Task",
        task="routine",
        close_game_after_run=True,
        mas_manages_game=True,
    ).cli_args()
    assert args[args.index("--after-finish") + 1] == "None"
    workflow = RunTarget(
        kind="Workflow",
        workflow="每日",
        close_game_after_run=True,
        mas_manages_game=True,
    ).cli_args()
    assert workflow[workflow.index("--after-finish") + 1] == "None"


@pytest.fixture(autouse=True)
def _windows(monkeypatch):
    monkeypatch.setattr("m7a_adapter.installation.paths.sys.platform", "win32")


async def _worker(monkeypatch, tmp_path: Path, *, device, close_after: bool = True):
    root = _install_root(tmp_path)
    scripts, sid, user_id = await _collections(monkeypatch, root)
    scripts[sid].run.close_game_after_run = close_after
    await scripts[sid].commit()
    expander, script_info, task_info = _expander(monkeypatch, scripts, sid, root)
    user_entry = scripts[sid].users[user_id]
    node = _user_node(user_entry)
    from m7a_adapter.tasks.worker import M7AWorker

    worker = M7AWorker(expander, node, user_entry, device=device)
    worker.user_info = node
    worker.script_info = script_info
    worker.task_info = task_info
    return worker, node, scripts[sid]


@pytest.mark.asyncio
async def test_bound_game_starts_before_run_and_closes_after_success(
    isolated_app_paths, monkeypatch, tmp_path
):
    device = _device()
    worker, node, script = await _worker(monkeypatch, tmp_path, device=device)
    seen: list = []

    async def fake_run_target(root, target, **kwargs):
        seen.append((target, device.open.await_count))
        return RunResult(success=True, returncode=0, run_id="r", status="success")

    monkeypatch.setattr("m7a_adapter.tasks.worker.run_target", fake_run_target)
    monkeypatch.setattr(
        "m7a_adapter.tasks.worker.send_result", AsyncMock(return_value=None)
    )
    await worker.main_logic()
    assert len(seen) == 1
    target = seen[0][0]
    assert seen[0][1] == 1  # 启动先于上游运行
    assert target.mas_manages_game is True
    args = target.cli_args()
    assert args[args.index("--after-finish") + 1] == "None"
    assert device.close.await_count == 1
    assert node.status == "完成"


@pytest.mark.asyncio
async def test_close_switch_off_keeps_game_running(
    isolated_app_paths, monkeypatch, tmp_path
):
    device = _device()
    worker, node, _ = await _worker(
        monkeypatch, tmp_path, device=device, close_after=False
    )

    async def fake_run_target(root, target, **kwargs):
        return RunResult(success=True, returncode=0, run_id="r", status="success")

    monkeypatch.setattr("m7a_adapter.tasks.worker.run_target", fake_run_target)
    monkeypatch.setattr(
        "m7a_adapter.tasks.worker.send_result", AsyncMock(return_value=None)
    )
    await worker.main_logic()
    assert device.open.await_count == 1
    assert device.close.await_count == 0
    assert node.status == "完成"


@pytest.mark.asyncio
async def test_unbound_device_keeps_upstream_game_lifecycle(
    isolated_app_paths, monkeypatch, tmp_path
):
    worker, node, _ = await _worker(monkeypatch, tmp_path, device=None)
    seen: list = []

    async def fake_run_target(root, target, **kwargs):
        seen.append(target)
        return RunResult(success=True, returncode=0, run_id="r", status="success")

    monkeypatch.setattr("m7a_adapter.tasks.worker.run_target", fake_run_target)
    monkeypatch.setattr(
        "m7a_adapter.tasks.worker.send_result", AsyncMock(return_value=None)
    )
    await worker.main_logic()
    assert seen[0].mas_manages_game is False
    args = seen[0].cli_args()
    assert args[args.index("--after-finish") + 1] == "Exit"
    assert node.status == "完成"


@pytest.mark.asyncio
async def test_game_start_failure_is_reported_without_running_upstream(
    isolated_app_paths, monkeypatch, tmp_path
):
    from auto_mas_core.host.config_errors import ReportableError

    device = _device()
    device.open.side_effect = ReportableError(
        "启动游戏（StarRail.exe）超过 60 秒未响应"
    )
    worker, node, script = await _worker(monkeypatch, tmp_path, device=device)
    run_target = AsyncMock(side_effect=AssertionError("must not run upstream"))
    monkeypatch.setattr("m7a_adapter.tasks.worker.run_target", run_target)
    monkeypatch.setattr(
        "m7a_adapter.tasks.worker.send_result", AsyncMock(return_value=None)
    )
    worker._sleep_or_stop = AsyncMock(return_value=False)
    await worker.main_logic()
    run_target.assert_not_awaited()
    assert node.status == "异常"
    assert "由 MAS 启动游戏失败" in worker.account().data.last_error
    assert "60 秒未响应" in worker.account().data.last_error
    assert device.close.await_count == 1


@pytest.mark.asyncio
async def test_cancellation_still_closes_game_started_by_mas(
    isolated_app_paths, monkeypatch, tmp_path
):
    import asyncio

    device = _device()
    worker, node, _ = await _worker(monkeypatch, tmp_path, device=device)

    async def cancelled_run(root, target, **kwargs):
        raise asyncio.CancelledError

    monkeypatch.setattr("m7a_adapter.tasks.worker.run_target", cancelled_run)
    monkeypatch.setattr(
        "m7a_adapter.tasks.worker.send_result", AsyncMock(return_value=None)
    )
    with pytest.raises(asyncio.CancelledError):
        await worker.main_logic()
    assert device.close.await_count == 1


@pytest.mark.asyncio
async def test_unexpected_error_still_closes_game_started_by_mas(
    isolated_app_paths, monkeypatch, tmp_path
):
    device = _device()
    worker, node, _ = await _worker(monkeypatch, tmp_path, device=device)

    async def broken_run(root, target, **kwargs):
        raise RuntimeError("上游进程炸了")

    monkeypatch.setattr("m7a_adapter.tasks.worker.run_target", broken_run)
    monkeypatch.setattr(
        "m7a_adapter.tasks.worker.send_result", AsyncMock(return_value=None)
    )
    with pytest.raises(RuntimeError, match="上游进程炸了"):
        await worker.main_logic()
    assert device.open.await_count == 1
    assert device.close.await_count == 1


@pytest.mark.asyncio
async def test_failed_task_with_close_switch_still_closes_game(
    isolated_app_paths, monkeypatch, tmp_path
):
    device = _device()
    worker, node, _ = await _worker(monkeypatch, tmp_path, device=device)

    async def failing_run(root, target, **kwargs):
        return RunResult(success=False, returncode=1, message="任务失败")

    monkeypatch.setattr("m7a_adapter.tasks.worker.run_target", failing_run)
    monkeypatch.setattr(
        "m7a_adapter.tasks.worker.send_result", AsyncMock(return_value=None)
    )
    worker._sleep_or_stop = AsyncMock(return_value=False)
    worker.expander.script_config.run.run_times_limit = 1
    await worker.main_logic()
    assert node.status == "异常"
    assert device.close.await_count == 1


@pytest.mark.asyncio
async def test_retry_restarts_game_only_when_upstream_leaves_it_closed(
    isolated_app_paths, monkeypatch, tmp_path
):
    device = _device()
    worker, node, _ = await _worker(monkeypatch, tmp_path, device=device)
    results = [
        RunResult(success=False, returncode=1, message="任务失败"),
        RunResult(success=True, returncode=0, run_id="r", status="success"),
    ]
    seen: list = []

    async def fake_run_target(root, target, **kwargs):
        seen.append(device.open.await_count)
        return results.pop(0)

    monkeypatch.setattr("m7a_adapter.tasks.worker.run_target", fake_run_target)
    monkeypatch.setattr(
        "m7a_adapter.tasks.worker.send_result", AsyncMock(return_value=None)
    )
    worker._sleep_or_stop = AsyncMock(return_value=False)
    await worker.main_logic()
    # 每次尝试前都确认游戏已启动；控制器在已运行时直接返回，不重复拉起。
    assert seen == [1, 2]
    assert device.close.await_count == 1


@pytest.mark.asyncio
async def test_expander_rejects_non_client_game_binding(
    isolated_app_paths, monkeypatch, tmp_path
):
    from app.models.config.plugin_emulator import EmulatorEntry

    root = _install_root(tmp_path)
    scripts, sid, _ = await _collections(monkeypatch, root)
    games = Config.GameConfig
    emulator_uid = games.add(EmulatorEntry, payload={"info": {"name": "模拟器"}})
    await games.commit()
    expander, _, _ = _expander(monkeypatch, scripts, sid, root)
    script = scripts[sid]
    script.game.game_id = emulator_uid
    await script.commit()
    message = expander._game_binding_error() or ""
    assert "只支持绑定 Windows 进程客户端" in message


def test_expander_rejects_missing_game_target(monkeypatch) -> None:
    from m7a_adapter.tasks.expander import M7AExpander

    expander = M7AExpander.__new__(M7AExpander)
    expander.script_config = SimpleNamespace(game=SimpleNamespace(game_id=str(uuid4())))
    expander.device = _device()
    monkeypatch.setattr(
        "m7a_adapter.tasks.expander.Config",
        SimpleNamespace(GameConfig=SimpleNamespace(get=lambda _uid: None)),
    )
    assert "不存在" in (expander._game_binding_error() or "")


def test_build_worker_falls_back_to_managed_script_device() -> None:
    """账号隐藏 game 绑定时宿主不另传设备，L4 必须拿到 L2 交给 L3 的托管设备。"""

    from auto_mas_core import UserExpander

    from m7a_adapter.tasks.expander import M7AExpander
    from m7a_adapter.tasks.worker import M7AWorker

    device = _device()
    expander = M7AExpander.__new__(M7AExpander)
    expander.device = device
    expander.task_info = SimpleNamespace()
    expander.script_info = SimpleNamespace()
    expander.context = SimpleNamespace(with_params=lambda params: params)
    user = SimpleNamespace(info=SimpleNamespace(params={}))
    worker = M7AExpander.build_worker(expander, user, None, device=None)
    assert isinstance(worker, M7AWorker)
    assert worker.device is device
    assert worker._game is device
    assert issubclass(M7AExpander, UserExpander)
