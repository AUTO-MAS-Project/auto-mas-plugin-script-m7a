"""生成三份键集完全一致的三月七插件词表。"""

import json
from pathlib import Path

base = "plugins.m7a_adapter"
KEY_LABELS: dict[str, tuple[str, str, str]] = {}


def add(key: str, zh: str, en: str, ja: str) -> None:
    KEY_LABELS[f"{base}.{key}"] = (zh, en, ja)


add("name", "三月七小助手", "March7th Assistant", "三月七アシスタント")
add(
    "description",
    "安装更新三月七、绑定上游账号/流程并调度运行。",
    "Install and update March7th Assistant, bind upstream accounts or workflows, and run them on schedule.",
    "三月七をインストール・更新し、アカウントやフローを紐付けて実行します。",
)
# 托管页
add(
    "script.config.run.failure_replay_enabled.label",
    "失败时保存 OBS 回放",
    "Save OBS replay on failure",
    "失敗時に OBS リプレイを保存",
)
add(
    "script.config.run.close_game_after_run.label",
    "完成后退出游戏",
    "Exit game after running",
    "実行後にゲームを終了",
)
# 分组标题放在 ``plugins.<id>.config.<Group>.label``：与字段键
# ``plugins.<id>.<scope>.config.<Group>.<Field>.label`` 不共享节点，
# 否则加载器展开成树时会把同一个节点同时当作叶子和父节点而报结构冲突。
add("config.info.label", "基本信息", "Basics", "基本情報")
add("config.action.label", "安装与更新", "Install and update", "インストールと更新")
add("config.run.label", "运行设置", "Run settings", "実行設定")
add("config.updates.label", "更新设置", "Update settings", "更新設定")
add("config.game.label", "游戏绑定", "Game binding", "ゲームの紐付け")
add(
    "script.config.game.game_id.label",
    "游戏客户端",
    "Game client",
    "ゲームクライアント",
)
add(
    "script.config.game.game_id.tip",
    "绑定「通用 Windows 进程适配」里的游戏客户端后，由 MAS 负责启动和关闭游戏；不绑定则仍由三月七自己启动。",
    "Bind a game client from the Windows Process Adapter and MAS starts and stops the game; leave unbound to let March7th start it.",
    "Windows プロセスアダプターのゲームクライアントを紐付けると、ゲームの起動と終了を MAS が担当します。未設定なら三月七が起動します。",
)
add(
    "script.config.game.device_id.label",
    "游戏设备",
    "Game device",
    "ゲームデバイス",
)
add(
    "script.config.game.device_id.placeholder",
    "选择设备",
    "Select a device",
    "デバイスを選択",
)
add("script.config.info.name.label", "托管名称", "Managed name", "管理名")
add(
    "script.config.info.path.label",
    "三月七安装目录",
    "March7th install folder",
    "三月七のインストール先",
)
add(
    "script.config.info.path.tip",
    "选择包含 m7a.exe 与三月七启动器的目录。未绑定游戏客户端时由三月七自己启动，MAS 不校验游戏路径。",
    "Pick the folder containing m7a.exe and the launcher. Without a bound game client, March7th starts the game itself; MAS does not validate the game path.",
    "m7a.exe とランチャーを含むフォルダーを選びます。ゲームクライアントを紐付けない場合、ゲームは三月七が起動します。",
)
add(
    "script.config.info.installed_version.label",
    "已安装版本",
    "Installed version",
    "インストール済みバージョン",
)
add(
    "script.config.action.discover.label",
    "查找安装",
    "Find install",
    "インストールを探す",
)
add(
    "script.config.action.discover.tip",
    "读取三月七登记的安装位置并自动填入。",
    "Read the install locations registered by March7th and fill one in.",
    "三月七が登録したインストール先を読み取り、自動入力します。",
)
add(
    "script.config.action.check_update.label", "检查更新", "Check updates", "更新を確認"
)
add(
    "script.config.action.check_update.tip",
    "只查询是否有新版本，不下载。",
    "Only checks for a newer version without downloading.",
    "新しいバージョンがあるかだけ確認します。",
)
add(
    "script.config.action.apply_update.label",
    "更新三月七",
    "Update March7th",
    "三月七を更新",
)
add(
    "script.config.action.apply_update.tip",
    "下载并安装更新；有三月七任务运行时会被拒绝。",
    "Downloads and installs the update; refused while March7th is running.",
    "ダウンロードして更新します。三月七の実行中は拒否されます。",
)
add(
    "script.config.run.run_time_limit.label",
    "单次运行超时（分钟）",
    "Run timeout (minutes)",
    "1 回の実行タイムアウト（分）",
)
add(
    "script.config.run.run_time_limit.tip",
    "单次任务超过该时长会被停止。",
    "A single run is stopped after this time.",
    "1 回の実行がこの時間を超えると停止します。",
)
add(
    "script.config.run.run_times_limit.label",
    "失败重试次数",
    "Retry attempts",
    "再試行回数",
)
add(
    "script.config.run.run_times_limit.tip",
    "含首次运行；只有任务失败、超时或上游忙时重试。",
    "Includes the first run; retries only on failure, timeout, or upstream busy.",
    "初回を含みます。失敗・タイムアウト・上流の実行中のみ再試行します。",
)
add(
    "script.config.run.hard_time_limit.label",
    "单账号总时限（分钟）",
    "Per-account total limit (minutes)",
    "アカウントごとの総時間（分）",
)
add(
    "script.config.run.hard_time_limit.tip",
    "包含全部重试；到时限后不再开始新的尝试。",
    "Covers all retries; no new attempt starts after this limit.",
    "すべての再試行を含みます。超過後は新しい試行を開始しません。",
)
add(
    "script.config.updates.auto_update_mode.label",
    "运行前自动更新",
    "Update before running",
    "実行前の自動更新",
)
add(
    "script.config.updates.auto_update_mode.tip",
    "任务开始前检查并安装三月七更新；关闭后只做手动更新。",
    "Checks and installs March7th updates before a task starts; off means manual updates only.",
    "タスク開始前に三月七の更新を確認・インストールします。オフなら手動更新のみです。",
)
add(
    "script.config.updates.auto_update_mode.options.Off",
    "关闭",
    "Off",
    "オフ",
)
add(
    "script.config.updates.auto_update_mode.options.BeforeRun",
    "运行前",
    "Before run",
    "実行前",
)
add("script.config.updates.source.label", "下载源", "Download source", "ダウンロード元")
add(
    "script.config.updates.source.tip",
    "版本检查恒走 Mirror 酱免 CDK 接口；这里只决定安装包从哪下载，不会自动换源。",
    "Version checks always use MirrorChyan's CDK-free endpoint; this only decides where the package is downloaded from, never silently switched.",
    "バージョン確認は常に Mirror 酱の CDK 不要 API を使います。ここはパッケージの取得元だけを決め、自動で切り替えません。",
)
add("script.config.updates.source.options.GitHub", "GitHub", "GitHub", "GitHub")
add(
    "script.config.updates.source.options.MirrorChyan",
    "Mirror 酱",
    "MirrorChyan",
    "Mirror 酱",
)
add("script.config.updates.channel.label", "更新渠道", "Update channel", "更新チャネル")
add("script.config.updates.channel.options.stable", "正式版", "Stable", "安定版")
add("script.config.updates.channel.options.beta", "公测版", "Beta", "ベータ")
add(
    "script.config.updates.mirror_chyan_cdk.label",
    "Mirror 酱 CDK",
    "MirrorChyan CDK",
    "Mirror 酱 CDK",
)
add(
    "script.config.updates.mirror_chyan_cdk.tip",
    "选择 Mirror 酱作为下载源时必填。",
    "Required when MirrorChyan is the download source.",
    "Mirror 酱を取得元にする場合に必須です。",
)
add("script.config.updates.last_result.label", "最近结果", "Last result", "最新の結果")
# 账号页
# 账号页的 Info 与托管页同名：共用一条 config.info.label，不重复定义。
add("config.data.label", "运行记录", "Run history", "実行履歴")
add("config.target.label", "任务与流程", "Task and workflow", "タスクとフロー")
add("config.manage.label", "托管", "Hosting", "ホスト")
add("config.notify.label", "通知", "Notifications", "通知")
add("user.config.info.name.label", "账号名称", "Account name", "アカウント名")
add("user.config.info.enabled.label", "启用", "Enabled", "有効")
add("user.config.info.remained_day.label", "剩余天数", "Days left", "残り日数")
add("user.config.info.notes.label", "备注", "Notes", "メモ")
add("user.config.info.target_kind.label", "运行方式", "Run type", "実行種別")
add(
    "user.config.info.target_kind.options.Task",
    "运行内置任务",
    "Built-in task",
    "内蔵タスク",
)
add("user.config.info.target_kind.options.Workflow", "运行流程", "Workflow", "フロー")
add("user.config.info.task.label", "上游任务", "Upstream task", "上流タスク")
add(
    "user.config.info.task.tip",
    "从三月七的任务列表选择；main 为完整运行，routine 为日常。",
    "Pick a March7th task; main is a full run and routine is the daily routine.",
    "三月七のタスク一覧から選びます。main は完全実行、routine はデイリーです。",
)
add("user.config.info.workflow.label", "上游流程", "Upstream workflow", "上流フロー")
add(
    "user.config.info.workflow.tip",
    "从三月七「流程编排」中选择；流程不能按账号轮流运行。",
    "Pick one created in March7th's workflow editor; workflows cannot rotate accounts.",
    "三月七の「フロー編成」で作成したものを選びます。フローはアカウントローテーションできません。",
)
add("user.config.info.account.label", "上游账号", "Upstream account", "上流アカウント")
add(
    "user.config.info.account.tip",
    "留空使用当前登录账号；all 让三月七按轮流设置依次运行。MAS 不保存账密、不切号。",
    "Leave empty for the signed-in account; all lets March7th rotate. MAS stores no credentials and never switches accounts.",
    "空欄ならログイン中のアカウント、all は三月七のローテーションに従います。MAS は認証情報を保存せず、切り替えません。",
)
add(
    "user.config.info.install_path.label",
    "所属托管的安装目录",
    "Parent installation folder",
    "所属ホストのインストール先",
)
add(
    "user.config.info.install_path.tip",
    "只读：自动跟随所属托管的安装目录，供任务、流程与账号下拉使用。",
    "Read-only: inherited from the parent script's installation folder and used by the task, workflow, and account dropdowns.",
    "読み取り専用：所属ホストのインストール先を自動で反映し、タスク・フロー・アカウントの選択に使います。",
)
add(
    "user.config.manage.configure_client.label",
    "配置三月七",
    "Configure March7th",
    "三月七を設定",
)
add(
    "user.config.manage.configure_client.tip",
    "打开三月七图形界面，完成账号、流程与游戏路径配置。",
    "Opens the March7th GUI to configure accounts, workflows, and the game path.",
    "三月七の GUI を開き、アカウント・フロー・ゲームパスを設定します。",
)
add(
    "user.config.data.last_run_id.label",
    "最近运行编号",
    "Last run id",
    "最新の実行 ID",
)
add("user.config.data.last_status.label", "最近结果", "Last status", "最新の状態")
add("user.config.data.last_error.label", "最近失败原因", "Last error", "最新のエラー")
add(
    "user.config.data.last_finished_at.label",
    "最近结束时间",
    "Last finished",
    "最新の終了時刻",
)
add(
    "user.config.notify.enabled.label",
    "启用通知",
    "Enable notifications",
    "通知を有効化",
)
add(
    "user.config.notify.if_send_statistic.label",
    "发送统计",
    "Send statistics",
    "統計を送信",
)
add(
    "user.config.notify.if_send_mail.label",
    "邮件通知",
    "Email notification",
    "メール通知",
)
add(
    "user.config.notify.to_address.label", "邮件地址", "Email address", "メールアドレス"
)
add("user.config.notify.if_server_chan.label", "Server 酱", "ServerChan", "Server 酱")
add(
    "user.config.notify.server_chan_key.label",
    "Server 酱密钥",
    "ServerChan key",
    "Server 酱キー",
)
# 插件前端页面文案（panel.* 由宿主按 plugins.<id>.panel.<key> 解析）
add("panel.pickFolder", "选择目录", "Choose folder", "フォルダーを選択")
add(
    "panel.editHostingSettings",
    "编辑托管设置",
    "Edit managed script settings",
    "ホスト設定を編集",
)
add("panel.saveFailed", "保存失败", "Save failed", "保存に失敗しました")
add("panel.actionFailed", "执行失败", "Action failed", "実行に失敗しました")


# 配置页面读取的字段说明；字段路径和选项值保持原样。
add(
    "script.config.info.installed_version.tip",
    "从所选安装目录读取的三月七版本。",
    "March7th version read from the selected installation folder.",
    "選択したインストール先から取得した March7th のバージョンです。",
)
add(
    "script.config.updates.channel.tip",
    "选择要检查更新的三月七发布渠道。",
    "Choose which March7th release channel to check for updates.",
    "更新を確認する March7th のリリースチャンネルを選択します。",
)
add(
    "script.config.updates.last_result.tip",
    "最近一次检查或安装更新的结果。",
    "Result of the most recent update check or installation.",
    "直近の更新確認またはインストールの結果です。",
)
add(
    "script.config.run.failure_replay_enabled.tip",
    "任务失败时保存 OBS 回放。",
    "Save an OBS replay if the task fails.",
    "タスクが失敗した場合に OBS のリプレイを保存します。",
)
add(
    "script.config.run.close_game_after_run.tip",
    "绑定游戏客户端时，任务结束（含失败和停止）后由 MAS 关闭游戏；未绑定时只向三月七传「退出游戏」，不会使用上游配置的关机、睡眠或循环等完成后操作。",
    "With a bound game client, MAS closes the game after the run (including failures and stops); otherwise only Exit is passed to March7th and upstream shutdown, sleep, loop, or other post-run actions are never used.",
    "ゲームクライアントを紐付けた場合、実行終了（失敗・停止を含む）後に MAS がゲームを終了します。未設定なら三月七へ「ゲーム終了」だけを渡し、上流設定のシャットダウン・スリープ・ループなどは使用しません。",
)
add(
    "user.config.info.target_kind.tip",
    "选择上游内置任务，或三月七「流程编排」中保存的流程。",
    "Choose a built-in task or a workflow saved in the March7th workflow editor.",
    "組み込みタスク、または March7th のワークフローエディターで保存したフローを選択します。",
)
add(
    "user.config.info.remained_day.tip",
    "剩余天数；-1 表示不限制。",
    "Remaining days; -1 means unlimited.",
    "残り日数です。-1 は無制限です。",
)
add(
    "user.config.info.notes.tip",
    "此账号的备注。",
    "Notes for this account.",
    "このアカウントのメモです。",
)
add(
    "user.config.data.last_run_id.tip",
    "最近一次上游运行的编号。",
    "ID of the most recent upstream run.",
    "直近の March7th 実行の ID です。",
)
add(
    "user.config.data.last_status.tip",
    "最近一次上游运行的结果。",
    "Result of the most recent upstream run.",
    "直近の March7th 実行の結果です。",
)
add(
    "user.config.data.last_error.tip",
    "最近一次上游运行失败的原因。",
    "Reason for the most recent upstream failure.",
    "直近の March7th 実行が失敗した理由です。",
)
add(
    "user.config.data.last_finished_at.tip",
    "最近一次上游运行的结束时间（本地时间）。",
    "Local time when the most recent upstream run finished.",
    "直近の March7th 実行が終了したローカル時刻です。",
)
add(
    "user.config.notify.if_send_statistic.tip",
    "在通知中发送运行统计。",
    "Include run statistics in notifications.",
    "通知に実行統計を含めます。",
)


def render(index: int) -> str:
    """按语言列渲染整份词表。测试直接比对这里的输出，防止生成器与词表脱节。"""

    payload = {key: values[index] for key, values in KEY_LABELS.items()}
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def main() -> None:
    for filename, index in (("zh-CN", 0), ("en-US", 1), ("ja-JP", 2)):
        path = Path(f"src/m7a_adapter/i18n/{filename}.json")
        path.write_text(render(index), encoding="utf-8")
    print("keys:", len(KEY_LABELS))


if __name__ == "__main__":
    main()
