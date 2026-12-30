"""托管与账号配置模型：默认值、显隐和隐藏安装路径。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from m7a_adapter.config import M7AConfig, M7AUserConfig


@pytest.fixture(autouse=True)
def _related_config():
    from app.core import Config

    refs = {"PlanConfig": Config.PlanConfig, "games": Config.GameConfig}
    M7AConfig.related_config = refs
    M7AUserConfig.related_config = refs
    yield


def test_script_defaults_match_thin_glue_contract() -> None:
    config = M7AConfig.model_validate({})
    assert config.info.name
    assert config.info.path is None
    assert config.info.installed_version == ""
    assert (config.run.run_time_limit, config.run.run_times_limit) == (60, 2)
    assert config.run.hard_time_limit == 120
    assert config.run.close_game_after_run is True
    assert config.updates.auto_update_mode == "BeforeRun"
    assert config.updates.source == "GitHub"
    assert config.updates.channel == "stable"
    assert config.updates.mirror_chyan_cdk == ""
    # 托管页只保留三个声明式动作；「配置三月七」移到账号页的托管入口。
    assert set(config.action.model_fields) == {
        "discover",
        "check_update",
        "apply_update",
    }


def test_script_does_not_expose_game_or_credential_fields() -> None:
    groups = set(M7AConfig.model_fields)
    assert "Game" not in groups
    assert "GameBinding" not in groups
    assert "users" in groups
    text = str(M7AConfig.model_json_schema())
    for forbidden in ("Password", "SRAPath", "GamePath"):
        assert forbidden not in text


def test_user_defaults_bind_a_task_not_credentials() -> None:
    user = M7AUserConfig.model_validate({})
    assert user.info.target_kind == "Task"
    assert user.info.task == "main"
    assert user.info.workflow == ""
    assert user.info.account == ""
    assert user.info.install_path == ""
    assert user.info.enabled is True
    assert user.info.remained_day == -1
    for forbidden in ("Password", "PasswordHash", "Id"):
        assert forbidden not in user.info.model_fields


def test_user_ui_hides_fields_by_target_kind() -> None:
    task_user = M7AUserConfig.model_validate({})
    visible = {hint["field"] for hint in task_user.ui.hints["info"]}
    assert {"task", "account"} <= visible
    assert "workflow" not in visible

    workflow_user = M7AUserConfig.model_validate(
        {"info": {"target_kind": "Workflow", "workflow": "每日"}}
    )
    visible = {hint["field"] for hint in workflow_user.ui.hints["info"]}
    assert "workflow" in visible
    # 上游流程不支持 --account，因此隐藏账号选择。
    assert "task" not in visible
    assert "account" not in visible


def test_user_tags_reflect_last_result_and_target() -> None:
    user = M7AUserConfig.model_validate(
        {"info": {"name": "A", "task": "routine"}, "data": {"last_status": "异常"}}
    )
    tags = user.compute_tags()
    assert isinstance(tags, list)
    texts = [item.text for item in tags]
    assert any("上次" in text for text in texts)
    assert any("任务" in text for text in texts)


@pytest.mark.parametrize(
    ("remained_day", "expected_text", "expected_color"),
    [
        (-1, "剩余天数：无期限", "default"),
        (0, "剩余天数：0天", "red"),
        (3, "剩余天数：3天", "orange"),
        (7, "剩余天数：7天", "yellow"),
        (30, "剩余天数：30天", "blue"),
        (31, "剩余天数：31天", "green"),
    ],
)
def test_user_tags_show_remained_day(
    remained_day: int, expected_text: str, expected_color: str
) -> None:
    user = M7AUserConfig.model_validate({"info": {"remained_day": remained_day}})
    tags = [tag for tag in user.compute_tags() if tag.text.startswith("剩余天数")]
    assert len(tags) == 1
    assert tags[0].text == expected_text
    assert tags[0].color == expected_color


def test_user_tags_show_notes_and_truncate_long_text() -> None:
    short = M7AUserConfig.model_validate({"info": {"notes": "月卡账号"}})
    short_tags = [tag for tag in short.compute_tags() if tag.text.startswith("备注")]
    assert [(tag.text, tag.color) for tag in short_tags] == [
        ("备注：月卡账号", "default")
    ]

    long_notes = "很长的备注" * 10
    long = M7AUserConfig.model_validate({"info": {"notes": long_notes}})
    long_tags = [tag for tag in long.compute_tags() if tag.text.startswith("备注")]
    assert len(long_tags) == 1
    assert long_tags[0].text == f"备注：{long_notes[:20]}..."
    assert long_tags[0].color == "default"


def test_target_payload_only_carries_selection() -> None:
    user = M7AUserConfig.model_validate(
        {
            "info": {
                "target_kind": "Workflow",
                "workflow": "每日",
                "account": "all",
            }
        }
    )
    payload = user.to_target_payload()
    assert payload == {
        "kind": "Workflow",
        "task": "main",
        "workflow": "每日",
        "account": "all",
        # 冷态（未激活）没有父托管可查，安装目录为空。
        "root": "",
    }
    assert user.display_target() == "流程「每日」"


def test_action_triggers_are_bound_on_the_entry_class() -> None:
    """宿主按配置条目类扫描触发器；挂在插件类上不会被发现。"""

    specs = M7AConfig._cfg_trigger_specs
    # 宿主基类会带原生配置动作（action.*）；这里只校验本插件的三个触发器。
    assert {
        ("action", "discover"),
        ("action", "check_update"),
        ("action", "apply_update"),
    } <= set(specs)
    assert all(hasattr(M7AConfig, handler) for handler in specs.values())
    config = M7AConfig.model_validate({})
    components = {
        hint["field"]: hint["component"] for hint in config.ui.hints["action"]
    }
    assert components == {
        "discover": "button",
        "check_update": "button",
        "apply_update": "button",
    }
    # 账号页的托管入口同样挂在账号条目上。
    assert ("manage", "configure_client") in M7AUserConfig._cfg_trigger_specs


def test_trigger_fields_never_retain_a_value() -> None:
    """触发器只表达一次动作；配置里不保留任何用户写入的值。"""

    payload = M7AConfig.model_validate({}).model_dump(
        mode="json", context={"audience": "api"}
    )
    assert "action" in payload
    assert set(payload["action"]) == {
        "discover",
        "check_update",
        "apply_update",
    }
    assert all(value is None for value in payload["action"].values())


def test_pages_are_declared_by_plugin_frontend_not_ui_blocks() -> None:
    """托管/账号页由 ``ui/*.js`` 排版；旧版 ui_blocks 不再声明。"""

    assert M7AConfig.ui_blocks is None
    assert M7AUserConfig.ui_blocks is None
    manifest = json.loads(
        (
            Path(__file__).resolve().parents[1] / "src/m7a_adapter/ui/manifest.json"
        ).read_text(encoding="utf-8")
    )
    assert set(manifest["pages"]) == {"script", "user"}
    assert {
        (binding["surface"], binding["page"]) for binding in manifest["bindings"]
    } == {("script", "script"), ("user", "user")}
    ui_root = Path(__file__).resolve().parents[1] / "src/m7a_adapter/ui"
    for page in manifest["pages"].values():
        artifact = page["web"]
        assert artifact["panelApi"] == 2
        assert (ui_root / artifact["entry"]).is_file()
        for style in artifact["styles"]:
            assert (ui_root / style).is_file()
