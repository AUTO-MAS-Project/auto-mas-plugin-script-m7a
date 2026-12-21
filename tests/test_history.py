"""账号历史与可选回放。"""

import asyncio
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from auto_mas_core.host.models_schema import HistoryWrite

from m7a_adapter import history


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "outcome", ["success", "cancelled", "missing", "failure", "copy", "move"]
)
async def test_history_includes_only_available_failure_replay(
    monkeypatch, tmp_path, outcome
):
    replay = AsyncMock(
        return_value=SimpleNamespace(path=tmp_path / "test.mp4", archive_mode=outcome)
    )
    if outcome == "failure":
        replay.side_effect = RuntimeError("OBS offline")
    monkeypatch.setattr(
        history.Plugin.services,
        "get",
        lambda key: None if outcome == "missing" else replay,
    )
    save = AsyncMock()
    monkeypatch.setattr(history.History, "record", save)
    record = HistoryWrite(
        time=datetime.now().astimezone(),
        username="test",
        script_name="test",
        status=outcome if outcome in ("success", "cancelled") else "error",
        message="result",
        logs="logs",
    )
    await history.save_history(record, replay=True)
    save.assert_awaited_once_with(record)
    if outcome in ("copy", "move"):
        [video] = record.attachments
        assert video.path == tmp_path / "test.mp4"
        assert video.archive_mode == outcome
    else:
        assert not record.attachments
    if outcome in ("success", "cancelled"):
        replay.assert_not_awaited()


@pytest.mark.asyncio
async def test_cancel_during_capture_propagates(monkeypatch):
    replay = AsyncMock(side_effect=asyncio.CancelledError)
    monkeypatch.setattr(history.Plugin.services, "get", lambda key: replay)
    with pytest.raises(asyncio.CancelledError):
        await history.attach_replay(
            HistoryWrite(
                time=datetime.now().astimezone(),
                username="test",
                script_name="test",
                status="error",
                message="result",
                logs="logs",
            )
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("worker,enabled", [(False, False), (True, True)])
async def test_replay_requires_desktop_and_opt_in(monkeypatch, worker, enabled):
    replay = AsyncMock()
    monkeypatch.setattr(history.Plugin.services, "get", lambda key: replay)
    monkeypatch.setattr(history, "is_worker", lambda: worker)
    save = AsyncMock()
    monkeypatch.setattr(history.History, "record", save)
    record = HistoryWrite(
        time=datetime.now().astimezone(),
        username="test",
        script_name="test",
        status="error",
        message="error",
        logs="",
    )
    await history.save_history(record, replay=enabled)
    save.assert_awaited_once_with(record)
    replay.assert_not_awaited()
