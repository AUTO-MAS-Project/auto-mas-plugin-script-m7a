"""账号配置：只绑定上游账号与上游任务/流程，不保存账密、不代管切号。"""

from __future__ import annotations

from typing import Annotated, Any, ClassVar, Literal

from auto_mas_core import (
    ConfigGroup,
    PluginError,
    TagItem,
    Trigger,
    UiVisibility,
    UserEntry,
    Virtual,
    select,
    trigger,
    trigger_field,
    ui,
    ui_visibility,
    virtual_field,
)
from pydantic import Field


def _tag(text: str, color: str) -> TagItem:
    return TagItem(text=text, color=color)


NOTES_TAG_MAX_LENGTH = 20


def _remained_day_tag(remained_day: int) -> TagItem:
    """剩余天数标签；颜色按剩余天数分级，-1 表示无期限。"""

    if remained_day == -1:
        color = "default"
    elif remained_day == 0:
        color = "red"
    elif remained_day <= 3:
        color = "orange"
    elif remained_day <= 7:
        color = "yellow"
    elif remained_day <= 30:
        color = "blue"
    else:
        color = "green"
    text = (
        f"剩余天数：{remained_day}天" if remained_day >= 0 else "剩余天数：无期限"
    )
    return _tag(text, color)


def _notes_tag(notes: str) -> TagItem:
    """备注标签；超过上限时截断并加省略号。"""

    text = (
        f"备注：{notes}"
        if len(notes) <= NOTES_TAG_MAX_LENGTH
        else f"备注：{notes[:NOTES_TAG_MAX_LENGTH]}..."
    )
    return _tag(text, "default")


class M7AUserConfig(UserEntry):
    """三月七账号：绑定上游账号名/UID 与一个上游任务或流程。"""

    ui_auto_save: ClassVar[bool] = True
    related_config: ClassVar = {}
    # 账号页由插件前端 ``ui/user.js`` 排版（顶部托管入口）；
    # 不使用原生配置会话，也不提供游戏绑定。

    class InfoFields(UserEntry.Info):
        remained_day: Annotated[int, Field(ge=-1, le=9999)] = Field(
            default=-1, description="剩余天数，-1 表示不限制"
        )

        notes: str = Field(default="无", description="备注")

        target_kind: Literal["Task", "Workflow"] = Field(
            default="Task",
            description="运行上游内置任务，或运行在三月七「流程编排」里保存的流程",
        )

        task: Annotated[
            str,
            select(
                option_source="tasks",
                depends_on={"path": "info.install_path"},
            ),
        ] = Field(
            default="main",
            description="上游任务 ID；main 为完整运行，routine 为日常。请先保存所属托管的安装目录",
        )

        workflow: Annotated[
            str,
            select(
                option_source="workflows",
                depends_on={"path": "info.install_path"},
            ),
        ] = Field(
            default="",
            description="上游流程名称（三月七「流程编排」中保存），流程不能按账号轮流",
        )

        account: Annotated[
            str,
            select(
                option_source="accounts",
                depends_on={"path": "info.install_path"},
            ),
        ] = Field(
            default="",
            description="上游账号：留空使用当前登录账号；all 让上游按轮流设置依次运行；也可填上游账号 UID 或名称",
        )

        # 由所属托管实时计算（不落盘、不可写）。任务/流程/账号三个下拉
        # 把它作为 depends_on 参数，所以必须是可随配置下发的虚拟字段。
        install_path: Virtual[str | None] = Field(
            default=None,
            description="所属托管的安装目录（只读，供下拉选项使用）",
        )

    info: InfoFields = Field(default_factory=InfoFields)  # pyright: ignore[reportIncompatibleVariableOverride]

    @virtual_field("info.install_path")
    def compute_install_path(self) -> str:
        """沿账号 → 账号集合 → 托管读取安装目录；未激活或已删除时为空。"""

        users = self.parent
        script = users.parent if users is not None else None
        if script is None:
            return ""
        path = getattr(getattr(script, "info", None), "path", None)
        return str(path or "").strip()

    class DataFields(ConfigGroup):
        last_run_id: Annotated[str, ui(visibility=UiVisibility.DISABLE)] = Field(
            default="", description="最近一次上游运行编号"
        )

        last_status: Annotated[str, ui(visibility=UiVisibility.DISABLE)] = Field(
            default="", description="最近一次运行结果"
        )

        last_error: Annotated[str, ui(visibility=UiVisibility.DISABLE)] = Field(
            default="", description="最近一次失败原因"
        )

        last_finished_at: Annotated[str, ui(visibility=UiVisibility.DISABLE)] = Field(
            default="", description="最近一次结束时间（本地时间）"
        )

    data: DataFields = Field(default_factory=DataFields)

    class ManageFields(ConfigGroup):
        """账号页的托管入口动作；由插件前端按钮调用，不在表单里单独渲染。"""

        configure_client: Trigger = trigger(
            timeout=60, description="打开三月七图形界面，完成账号、流程与游戏路径配置"
        )

    manage: ManageFields = Field(default_factory=ManageFields)

    class NotifyFields(UserEntry.Notify):
        if_send_statistic: bool = Field(default=False, description="是否发送统计信息")

    notify: NotifyFields = Field(default_factory=NotifyFields)

    def _result_tags(self) -> list[TagItem]:
        """账号列表展示标签；不读取上游，只用已保存的账号信息与运行结果。"""

        tags: list[TagItem] = []
        status = (self.data.last_status or "").strip()
        if status:
            color = (
                "green" if status == "完成" else "red" if status == "异常" else "gray"
            )
            tags.append(_tag(f"上次：{status}", color))
        else:
            tags.append(_tag("尚未运行", "gray"))
        kind = "流程" if self.info.target_kind == "Workflow" else "任务"
        target = self.info.workflow if kind == "流程" else self.info.task
        if target:
            tags.append(_tag(f"{kind}：{target}", "blue"))
        tags.append(_remained_day_tag(self.info.remained_day))
        tags.append(_notes_tag((self.info.notes or "").strip() or "无"))
        return tags

    @ui_visibility("game.game_id")
    def _game_visibility(self) -> UiVisibility:
        """游戏由三月七自己启动；MAS 不为账号绑定或覆写游戏目标。"""

        return UiVisibility.HIDE

    @ui_visibility("info.task")
    def _task_visible(self) -> UiVisibility:
        return (
            UiVisibility.SHOW if self.info.target_kind == "Task" else UiVisibility.HIDE
        )

    @ui_visibility("info.workflow")
    def _workflow_visible(self) -> UiVisibility:
        return (
            UiVisibility.SHOW
            if self.info.target_kind == "Workflow"
            else UiVisibility.HIDE
        )

    @ui_visibility("info.account")
    def _account_visible(self) -> UiVisibility:
        # 上游流程不支持 --account；流程模式隐藏账号选择，避免误导。
        return (
            UiVisibility.SHOW if self.info.target_kind == "Task" else UiVisibility.HIDE
        )

    @trigger_field("manage.configure_client")
    async def _configure_client(self) -> None:
        """账号页「配置三月七」：沿用所属托管的安装目录打开图形界面。"""

        from m7a_adapter import actions

        users = self.parent
        script = users.parent if users is not None else None
        if script is None or not getattr(script, "info", None):
            raise PluginError("找不到所属托管，无法打开三月七")
        await actions.open_client(script)

    @virtual_field("info.tags")
    def compute_tags(self) -> list[TagItem]:
        try:
            return self._result_tags()
        except Exception as error:  # noqa: BLE001 - 标签失败不能拖垮账号列表
            return [_tag(str(error), "red")]

    def display_target(self) -> str:
        """当前绑定的上游目标，用于日志和通知。"""

        if self.info.target_kind == "Workflow":
            return f"流程「{self.info.workflow}」"
        return f"任务「{self.info.task}」"

    def upstream_account(self) -> str:
        return str(self.info.account or "").strip()

    def to_target_payload(self) -> dict[str, Any]:
        """给运行器的最小参数集合，避免运行器依赖配置对象的内部结构。"""

        return {
            "kind": self.info.target_kind,
            "task": str(self.info.task or "").strip(),
            "workflow": str(self.info.workflow or "").strip(),
            "account": self.upstream_account(),
            "root": str(self.info.install_path or "").strip(),
        }
