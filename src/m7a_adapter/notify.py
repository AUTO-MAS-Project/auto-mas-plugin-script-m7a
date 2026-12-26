"""结果通知：构造账号级与任务级内容，投递复用宿主 Notify。"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime

from auto_mas_core import TaskMode, TaskUserItem, UserEntry
from auto_mas_core.host.core_notify_report import render_user_result_text
from auto_mas_core.host.models_notification_report import (
    TaskResultReport,
    UserReportText,
)
from auto_mas_core.host.models_task import TaskItem
from auto_mas_core.host.utils import TASK_MODE_ZH, get_logger
from auto_mas_core.notify import Notify, NotifyPayload

from m7a_adapter.cli.runner import RunResult

logger = get_logger("三月七通知")

_TAIL_LINES = 20


def build_result_payload(
    *, account_name: str, target: str, result: RunResult
) -> NotifyPayload:
    outcome = (
        "完成"
        if result.success
        else "已取消"
        if result.stopped
        else "未确认停止"
        if result.stop_unconfirmed
        else "失败"
    )
    title = f"三月七 · {account_name} · {outcome}"
    lines = [
        f"账号：{account_name}",
        f"目标：{target}",
        f"结果：{result.message or '未知'}",
    ]
    if result.run_id:
        lines.append(f"运行编号：{result.run_id}")
    if result.record.get("started_at"):
        lines.append(f"开始：{result.record['started_at']}")
    if result.record.get("ended_at"):
        lines.append(f"结束：{result.record['ended_at']}")
    error = (result.error or "").strip()
    if error:
        lines.append(f"原因：{error}")
    if not result.success and result.tail:
        tail = result.tail[-_TAIL_LINES:]
        lines.append("最近输出：")
        lines.extend(f"  {line}" for line in tail)
    return NotifyPayload(title=title, text="\n".join(lines))


async def send_result(
    *,
    user_config: UserEntry,
    task_info: TaskItem,
    account_name: str,
    target: str,
    result: RunResult,
) -> None:
    """按账号通知设置投递；失败只记日志，不改变任务结果。"""

    payload = build_result_payload(
        account_name=account_name, target=target, result=result
    )
    try:
        delivery = await Notify.push_statistics_report(
            payload=payload, user_config=user_config, task_info=task_info
        )
        if delivery.attempted == 0:
            logger.debug("三月七结果通知没有可投递的目标")
    except Exception as error:  # noqa: BLE001 - 通知失败不影响任务结论
        logger.warning(f"三月七结果通知发送失败：{error}")


async def send_task_report(
    *,
    task_info: TaskItem,
    script_name: str,
    users: Iterable[TaskUserItem],
    begin_time: str,
    mode: TaskMode = TaskMode.AUTO_PROXY,
    fallback_result: str = "",
) -> None:
    """投递一轮代理结束后的任务级「自动代理任务报告」；失败只记日志，不改变任务结果。"""

    user_list = tuple(users)
    if not user_list:
        return
    completed = sum(user.status == "完成" for user in user_list)
    # 与宿主 UserRunSummary 同口径：「跳过」不算未完成，其余（异常/等待/已取消）算。
    uncompleted = sum(user.status in {"异常", "等待", "已取消"} for user in user_list)
    rows = [UserReportText(name=user.name, result=user.result) for user in user_list]
    content = render_user_result_text(rows) or fallback_result
    mode_zh = TASK_MODE_ZH.get(mode, str(mode))
    script = script_name or "空白"
    title = f"{datetime.now().strftime('%m-%d')} | {script}的{mode_zh}任务报告"
    report = TaskResultReport.from_message(
        {
            "title": f"{mode_zh}任务报告",
            "script_name": script,
            "start_time": begin_time,
            "end_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "completed_count": completed,
            "uncompleted_count": uncompleted,
            "result": content,
        }
    )
    try:
        delivery = await Notify.push_proxy_result(
            title=title, report=report, task_info=task_info
        )
        if delivery.attempted == 0 and not delivery.queued:
            logger.debug("三月七任务报告没有可投递的目标")
    except Exception as error:  # noqa: BLE001 - 通知失败不影响任务结论
        logger.warning(f"三月七任务报告发送失败：{error}")
