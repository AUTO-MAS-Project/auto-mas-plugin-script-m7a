<!-- auto-mas:i18n
{
  "display_name_i18n": {
    "zh_CN": "三月七小助手",
    "en": "March7th Assistant",
    "ja": "三月七アシスタント"
  },
  "description_i18n": {
    "zh_CN": "安装更新三月七、绑定上游账号或流程并调度运行。",
    "en": "Install and update March7th Assistant, bind upstream accounts or workflows, and run them on schedule.",
    "ja": "三月七をインストール・更新し、アカウントやフローを紐付けて実行します。"
  },
  "tags_i18n": {
    "zh_CN": ["星铁", "三月七", "专项"],
    "en": ["HSR", "March7th", "Adapter"],
    "ja": ["スターレイル", "三月七", "専用"]
  }
}
-->

# AUTO-MAS 三月七（M7A）专项

只装三月七、不用 SRA 的星铁玩家，用这个插件完成安装更新、账号/流程绑定与定时调度。
游戏内操作全部由三月七完成；MAS 只负责进程、超时、日志、结果与通知。

## 它做什么

- **托管配置页**：托管名与安装目录同排，「查找安装」紧跟目录选择；已安装版本、检查与安装更新
  放在「更新设置」里，更新走 Mirror 酱或 GitHub，带校验与事务回滚。
- **账号配置页**：顶部「托管」入口可「配置三月七」（打开图形界面）或跳转托管设置；
  再为每个 MAS 账号绑定一个上游内置任务（如 `main` 完整运行、`routine` 日常）
  或一个上游流程（三月七「流程编排」里保存的流程），并可指定上游账号（留空 = 当前登录，
  `all` = 按三月七的轮流设置依次运行）。
- **运行**：通过上游公开命令行 `m7a.exe` 无头执行，实时转发输出，读取退出码与运行记录，
  接入宿主的队列、定时、超时停止、失败重试与通知。

## 它不做什么（本阶段边界）

- 不保存账密、不代管切号；
- 不校验、不启动游戏（游戏由三月七自己启动）；
- 不读写三月七的 `config.yaml`，也不在 MAS 里重写日常/差分/货币战争的玩法参数——
  这些在三月七原生界面配置，用 `main` 或流程承载；
- 不按账号轮流运行流程（三月七不支持；单账号 + 流程可以）。

## 使用前提

1. Windows 桌面，已安装三月七小助手（需要含 `m7a.exe` 的当前版本）。
2. 首次使用需由**本人**打开三月七图形界面，阅读并确认免责声明；未确认时上游以退出码 3 拒绝运行。
3. 游戏路径在三月七里配置，或启用云·星穹铁道。MAS 只读取状态，不做修改。
4. 主桌面无人值守时：三月七运行任务默认会弹 UAC。请在三月七「设置 → 高级」由本人开启「免 UAC 运行」；
   本插件不会代开、不会绕过 UAC。

## 可选：GitHub 更新查询认证（Windows）

默认匿名。若共享网络出口频繁触发 GitHub 限流，可在 Windows 凭据管理器里添加名为
`AUTO-MAS:HSR:GitHub:public-releases` 的通用凭据（沿用原专用条目名），使用仅能读取公开仓库、
有有效期的专用凭据。不要使用个人开发凭据，也不要把凭据内容写进配置、命令行或日志。
只有让插件进程收到环境变量 `AUTO_MAS_M7A_GITHUB_AUTH=1` 才会启用；删除变量或设为 `0`
并重启进程即可恢复匿名。开关只接受 0 或 1，不填写凭据内容。

仅三月七官方仓库的 GitHub 发布信息查询使用该凭据，认证请求不跟随重定向。
不影响 Mirror 酱、安装包下载和校验。凭据不可用时停止本次 GitHub 查询，不改用其他身份。
出现明确限流时按提示等待；普通 HTTP 403 不一定是额度耗尽。

## 执行会话：桌面分身与本地多用户

| 位置 | 可以运行什么 |
|---|---|
| 主桌面 | 原有任务、流程、切号、安装更新，行为不变。 |
| 桌面分身 / 本地多用户通道 | 跟随主桌面逻辑运行任务、流程与切号（允许上游按需自行启动游戏或走云游戏），**仅拦截与三月七自带「桌面分身」的功能冲突**。 |

**怎样使用：** 安装路径与主桌面共用。目标 Windows 用户须能访问同一安装目录、游戏及运行所需文件；插件不改 ACL、不复制凭据。在目标用户下确认三月七首次使用提示，并保证已配置游戏路径或启用云·星穹铁道。不要同时启用或处于三月七自带的「桌面分身」中。

**本地多用户需要什么：** 插件继续使用公开 SDK `5.10.0b2.dev6`。该契约可以表示 `local_user:<通道 ID>`；真正派发需要提供本地多用户通道的宿主（已合入 [#2511](https://github.com/AUTO-MAS-Project/AUTO-MAS/pull/2511)），只有桌面分身提供者的旧宿主不会因此新增通道。宿主在控制端已提权且通道用户属于本地管理员组时请求以最高权限启动目标执行器；普通通道用户不会因此提权。插件不再按 `elevation`、`control_backend`、版本号或预开游戏窗口硬拦截，而是保留主桌面同款的 `snapshot.blocking_reason()` 校验、`snapshot.active_run` 跳过逻辑与 `snapshot.elevation_hint()` 日志提示。

**冲突拦截（唯一额外拦截）：** 在非主桌面执行器（`check` / `prepare` / `run_target`）中，仅检测三月七自带「桌面分身」的运行时信号：
- 环境变量 `MARCH7TH_DESKTOP_TWIN`（`base_env()` 原样透传，不剥离）；
- 全局互斥体 `Global\March7thAssistant_DesktopTwin` 与当前会话对应的 `Global\March7thAssistant_DesktopTwin_<session_id>`（`OpenMutexW(SYNCHRONIZE, ...)` 返回有效句柄或 `ERROR_ACCESS_DENIED` 视为占用，`ERROR_FILE_NOT_FOUND` 视为未占用）。

检测到任一信号时直接拒绝运行，并提示用户先退出三月七桌面分身。

**数据和更新：** 上游安装恢复和运行前更新都在主机用原有入口，执行器不接收更新凭据、不安装/恢复、不申请新设备。三种位置共用原来的托管、账号、结果和通知；按同一安装路径跨会话串行，不放宽文件访问权限。停止仍凭本轮运行编号或本次子进程 PID 与创建时间，不借用其他运行的身份。

**实机验收：** 请在桌面分身和一个管理员通道分别运行日常或测试任务，核对账号结果、历史与停止；同时验证开启或处于三月七自带「桌面分身」时会被拦截并提示退出，且主桌面原行为不变。SDK 契约测试不是 Windows 真机验收。

## 状态与失败

| 上游退出码 | 含义 | 插件表现 |
|---|---|---|
| 0 | 成功 | 账号记「完成」，发送结果通知 |
| 1 | 任务失败 | 记「异常」，附最后输出；按重试次数重试 |
| 2 | 参数/账号错误 | 记「异常」，不重试，提示检查账号或目标 |
| 3 | 首次使用未确认 | 记「异常」，提示本人打开三月七确认 |
| 4 | 上游已有任务 | 记「异常」，短暂等待后重试 |
| 5 | 未获得管理员权限 | 记「异常」，提示 UAC/免 UAC 运行 |
| 6 | 任务被停止 | 记「已取消」 |

只有「任务失败 / 超时 / 上游忙」会重试。任何解析失败都不会被当作成功。

## 开发与验证

```powershell
$env:AUTO_MAS_HOST_SOURCE = "D:/AUTO-MAS"
& "$env:AUTO_MAS_HOST_SOURCE/.venv/Scripts/python.exe" -m pytest tests -q
```

真实机验收（异机、脱敏）：未安装 SRA 的环境里完成一轮日常、一次流程、一次超时停止、
一次失败重试，并核对账号状态与通知。真实账号、UID 与日志原文不要提交到仓库。

上游命令行契约以 March7thAssistant `m7a.exe --help` 与 `assets/agent/skills/march7th-assistant/SKILL.md` 为准；
本插件固定使用 `--after-finish None --non-interactive --json`，并把 `--account` 交给上游。

## 许可与归属

适配器代码按 [AGPL-3.0-or-later](LICENSE) 发布。发行包声明 `AGPL-3.0-or-later AND GPL-3.0`。

包内 `m7a_adapter/auto_mas_icon.png` 直接取自三月七小助手 v2026.11.30
[默认启动图标](https://github.com/moesnow/March7thAssistant/blob/acf4d34de8bb88e5204d14491868ead9e7ab51d1/assets/logo/March7th.ico) 中的 256×256 PNG 图层。
[上游项目的 GPLv3 原文](https://github.com/moesnow/March7thAssistant/blob/acf4d34de8bb88e5204d14491868ead9e7ab51d1/LICENSE) 随包保存在
`src/m7a_adapter/licenses/March7thAssistant-GPL-3.0.txt`。
角色及原美术的权利归相应权利人所有，上游项目许可不能单独证明这些美术权利的授权范围。
详见[图标来源声明](src/m7a_adapter/licenses/ICON-NOTICE.txt)和[上游图标说明](https://github.com/moesnow/March7thAssistant/blob/acf4d34de8bb88e5204d14491868ead9e7ab51d1/assets/logo/README.md)。


## 从旧 HSR 托管升级

支持拆分迁移的宿主按原任务分工生成 SRA 或三月七托管，并同步调整队列。没有账号或未选择任何任务时，两份托管都会保留。迁移账号初始停用。请在上游确认账号和玩法，再回到托管选择任务或流程及对应账号后启用。原件保存在宿主的 `config/legacy-hsr-plugin/`，旧登录凭据不会写入上游。

## 失败回放

安装并启用 OBS 回放工具后，可在托管设置中开启失败回放。新托管默认关闭。桌面分身和本地多用户都不会录制主桌面。
