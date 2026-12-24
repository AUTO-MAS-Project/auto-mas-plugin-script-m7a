"""三月七专项：声明脚本类型与声明式路由。"""

from __future__ import annotations

import sys
from collections.abc import Callable
from typing import Literal

from auto_mas_core import (
    Config,
    ScriptAdapterPlugin,
    ScriptEntry,
    ScriptTypeDecl,
    TaskMode,
)
from auto_mas_core.adapters.script import ExecutionSessionCheckContext
from auto_mas_core.host.utils import get_logger

from m7a_adapter.api import router
from m7a_adapter.config.script import M7AConfig
from m7a_adapter.config.user import M7AUserConfig
from m7a_adapter.installation.paths import agent_cli
from m7a_adapter.tasks.expander import M7AExpander, prepare_host_install

logger = get_logger("三月七插件")


def execution_session_check(
    config: ScriptEntry, context: ExecutionSessionCheckContext
) -> Literal["unsupported_config"] | Callable[[], Literal["unsupported_config"] | None]:
    if (
        sys.platform != "win32"
        or context.session.kind not in {"child_session", "local_user"}
        or not isinstance(config, M7AConfig)
        or config.info.path is None
        or not config.info.path.is_absolute()
    ):
        return "unsupported_config"
    executable = agent_cli(config.info.path)

    def probe_install() -> Literal["unsupported_config"] | None:
        try:
            return None if executable.is_file() else "unsupported_config"
        except OSError:
            return "unsupported_config"

    return probe_install


class Plugin(ScriptAdapterPlugin):
    """一个安装目录、一组账号，运行交给上游 m7a.exe。"""

    wants = ("obs.save_replay",)
    script_type_key = "M7A"
    api_router = router
    decl = ScriptTypeDecl(
        activity_game="starrail",
        script_type=M7AConfig,
        user_type=M7AUserConfig,
        plan_type=None,
        expander_class=M7AExpander,
        supported_modes=(TaskMode.AUTO_PROXY,),
        execution_session_check=execution_session_check,
        execution_session_prepare=prepare_host_install,
        first_account_mode="direct",
    )

    async def pre_enable(self) -> None:
        """配置激活前绑定账号/托管共享的关联集合，保持引用可恢复。"""

        refs = {"PlanConfig": Config.PlanConfig, "games": Config.GameConfig}
        M7AConfig.related_config = refs
        M7AUserConfig.related_config = refs


PLUGIN = Plugin
