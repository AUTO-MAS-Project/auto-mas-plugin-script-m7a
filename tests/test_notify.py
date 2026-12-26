"""结果通知：任务级「自动代理任务报告」的构造与投递。"""

from __future__ import annotations

from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from auto_mas_core import TaskMode

from m7a_adapter import notify
from m7a_adapter.tasks import expander as l3


def _user(name: str, status: str, result: str) -> SimpleNamespace:
    return SimpleNamespace(
        name=name, status=status, result=result, info=SimpleNamespace(name=name)
    )


@pytest.mark.asyncio
async def test_task_report_counts_completed_and_uncompleted(monkeypatch):
    pushed: list[dict] = []

    async def fake_push(**kwargs):
        pushed.append(kwargs)
        return SimpleNamespace(attempted=1, queued=False)

    monkeypatch.setattr(notify.Notify, "push_proxy_result", fake_push)
    task_info = SimpleNamespace(task_id="task-1")
    await notify.send_task_report(
        task_info=task_info,
        script_name="三月七",
        users=[
            _user("甲", "完成", "执行完成"),
            _user("乙", "异常", "首次使用未确认"),
            _user("丙", "跳过", "已有任务运行"),
        ],
        begin_time="2026-12-26 08:00:00",
    )
    assert len(pushed) == 1
    kwargs = pushed[0]
    assert kwargs["task_info"] is task_info
    assert "三月七" in kwargs["title"] and "自动代理" in kwargs["title"]
    report = kwargs["report"]
    assert report.completed_count == 1
    assert report.uncompleted_count == 1
    assert "甲: 执行完成" in report.result
    assert "乙: 首次使用未确认" in report.result


@pytest.mark.asyncio
async def test_task_report_without_users_does_not_push(monkeypatch):
    called = AsyncMock()
    monkeypatch.setattr(notify.Notify, "push_proxy_result", called)
    await notify.send_task_report(
        task_info=SimpleNamespace(task_id="task-1"),
        script_name="三月七",
        users=[],
        begin_time="2026-12-26 08:00:00",
    )
    called.assert_not_awaited()


@pytest.mark.asyncio
async def test_task_report_failure_does_not_raise(monkeypatch):
    called = AsyncMock(side_effect=RuntimeError("渠道不可用"))
    monkeypatch.setattr(notify.Notify, "push_proxy_result", called)
    await notify.send_task_report(
        task_info=SimpleNamespace(task_id="task-1"),
        script_name="三月七",
        users=[_user("甲", "完成", "执行完成")],
        begin_time="2026-12-26 08:00:00",
    )
    called.assert_awaited_once()


@pytest.mark.asyncio
async def test_expander_finish_pushes_auto_proxy_task_report(monkeypatch):
    sent = []

    async def fake_send(**kwargs):
        sent.append(kwargs)

    monkeypatch.setattr(l3, "send_task_report", fake_send)
    state = l3.M7AExpander.__new__(l3.M7AExpander)
    state._access = ExitStack()
    state._root = None
    state._pending_logs = []
    state.begin_time = "2026-12-26 08:00:00"
    state.task_info = SimpleNamespace(mode=TaskMode.AUTO_PROXY, task_id="task-1")
    state.script_info = SimpleNamespace(
        info=SimpleNamespace(name="三月七"),
        result="甲: 执行完成",
        users={"u1": _user("甲", "完成", "执行完成")},
    )
    await state.finish()
    assert len(sent) == 1
    assert sent[0]["task_info"] is state.task_info
    assert sent[0]["script_name"] == "三月七"
    assert [u.name for u in sent[0]["users"]] == ["甲"]


@pytest.mark.asyncio
async def test_expander_finish_skips_report_outside_auto_proxy(monkeypatch):
    sent = AsyncMock()
    monkeypatch.setattr(l3, "send_task_report", sent)
    state = l3.M7AExpander.__new__(l3.M7AExpander)
    state._access = ExitStack()
    state._root = None
    state._pending_logs = []
    state.task_info = SimpleNamespace(mode=TaskMode.SCRIPT_CONFIG)
    state.script_info = SimpleNamespace(info=SimpleNamespace(name="三月七"), users={})
    await state.finish()
    sent.assert_not_awaited()
