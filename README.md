# 产品助理（FameexPM）

给 FameEX 产品同学用的需求助理：每个在推进的需求有一个助理，备材料、找缺口、收问题；决定由你做。装在你自己的 Mac 上，用的是你自己的飞书账号。

## 安装

打开「终端」，粘贴这一行：

```bash
git clone https://github.com/kai648846760/fameexpm-autopilot.git ~/FameexPM/project/fameexpm-autopilot && ~/FameexPM/project/fameexpm-autopilot/install.sh
```

它会自己装好要用的工具（user-lark-cli、playwright-cli、agent-device、posthog-cli、Claude Code、Paseo），不要管理员密码。中间只要你做三件事：

1. 用手机飞书扫码。扫完它就认出你是谁、名下有哪些需求。
2. 粘贴知识库链接，或直接回车用默认的。
3. 登录**你自己的** PostHog 账号，用来查使用数据。没有账号就输入 0 跳过。

最后一行写「可以用了」就好了。中途断了，再跑一次，做过的会跳过。电脑要开着、联网，它才能干活。

## 怎么用

**飞书里「自己和自己的聊天」**：助理说的话都是卡片。

- 引用卡片回复，就是对那个需求说话。它给选项时，回一个字母就行。
- 以 `#` 开头，是新开一个话头：`#状态`、`#帮助`、`#PR-01234 精度改成 4 位`、`#想做一个……`。
- 不带 `#`、也没引用卡片的，它都不看。照样能当记事本用。

**每日复盘**：工作日 18:30 发一张卡片，写今天改了什么、哪里能优化。引用卡片回「都做」「R1 做」「R2 不做」，批准了才改。想马上来一次发 `#复盘`。

**任务看板**：飞书任务里的「需求跟进（你的名字）」，一个在推进的需求一张。在评论里直接纠正、下指令，不用带 `#`。评论里第一行是【你的名字 AI】的是它写的。

| 分组 | 里面是什么 |
| --- | --- |
| 等你定 | 有选择题或草稿在等你，不管在哪个阶段都挪到这里，回了自动挪回去 |
| 方案和 PRD | 调研、写 PRD、内审设计、评审 |
| 研发和测试 | 研发、TEST |
| 验收和上线 | PRE 验收、上线，等你给结论 |
| 上线后回看 | 上线满 7 天，到第 30 天看完为止 |
| 先放着、已完成 | 挂起的；看完的和取消的 |

| 字段 | 是什么 |
| --- | --- |
| AI 状态 | 空闲、处理中、暂停、出错 |
| 研发、测试、项管 | 从项目管理表取；表里空着的，助理从评审和需求群里认准了再填。你手动改的不会被冲掉 |
| 状态 | 跟需求池一致 |
| 最新进度 | 助理最近一次汇报的第一句；在等你定时写「等你定：…」 |
| 工作时段 | 工作时间：下班以后不主动找人。全天（加班）：夜里、周末也推进，要你定的随时加急 |

工作时段直接在卡片上改，最多 5 分钟生效；在评论里回「全天」「工作时间」，或发 `#全天 PR-01234`，马上生效。
截止时间是上线日；优先级、风险、PRD 链接在任务描述里。

**以你的名义回同事**：带「（你的名字 AI）」。

- 都先给你看，回「发」才发出去。PRD 写明了的，卡片上附原文。
- 想让 PRD 写明的、你亲口让发的直接发：`python3 pm.py config set outreach.ask_all false`，再 `scripts/service.sh restart`。
- 验收、评审、上线、延期、改需求，永远要你自己定。

**让它停**：发 `#停`。飞书不通时，在终端运行 `python3 pm.py pause`。

## App 验收用哪台设备

每次验收 App 前先看接没接真机：有安卓用安卓，没有安卓用 iPhone，都没接才在后台开官方安卓模拟器，用完自动关。模拟器安装时不下载，第一次真要用到时才下（2 GB 左右）。

- 安卓手机：打开「开发者选项」里的「USB 调试」，插上线，在手机上点允许。
- iPhone：要装 Xcode，还要苹果开发者签名（`app.ios_team_id`、`app.ios_runner_bundle`）。没有就会用模拟器。

不想让它动你的手机，只用后台模拟器：`python3 pm.py config set app.prefer '["emulator"]'`，再 `scripts/service.sh restart`。

## 出问题时

| 情况 | 怎么办 |
| --- | --- |
| 电脑弹通知「飞书登录失效」 | 终端运行 `user-lark-cli auth login` 扫码，扫完自动恢复 |
| 发了没反应 | `python3 pm.py status`；再看 `scripts/service.sh logs` |
| 想查装得对不对 | `./install.sh --check` |
| 换人用这台电脑 | `python3 pm.py reset-identity` |
| 换知识库 | 在飞书里发 `#知识库 链接` |
| 不用了 | `scripts/service.sh uninstall` |

**更新是自动的**：每天 5 点后看一次有没有新版本，更新完在飞书说一声。新版本自检不过、起不来，会自动退回原来的。

| 想做的 | 命令 |
| --- | --- |
| 现在就更新 | `python3 pm.py update` |
| 新版本不好用，退回上一个 | `python3 pm.py update --back` |
| 打包日志发给装程序的人 | `python3 pm.py report`，存在桌面，不含聊天内容、账号、密钥 |
| 不要自动更新 | `python3 pm.py config set update.auto false`，再 `scripts/service.sh restart` |

## 能改的

多数人不用改。在仓库目录里运行：

```bash
python3 pm.py config show                       # 看现在的
python3 pm.py config set web.pre https://…      # 改一项
scripts/service.sh restart                      # 生效
```

常改的（全部可调项在 `pm/settings.py`，改过的存在 `local.json`）：

- `knowledge.wiki_url`：「业务规则现状」建在哪个知识库页面下面。
- `web.test`、`web.pre`、`web.prod`：验收时打开的网址；`web.headed` 设成 `true` 能看着它点。
- `app.prefer`：设备顺序；`app.serial`：接了几台手机时指定一台；`app.headless` 设成 `false` 能看见模拟器窗口。
- `posthog.prod`、`posthog.pre`、`posthog.test`：PostHog 项目编号，一般不用填，按你账号看得到的自动找。
- `outreach.start_hour`、`outreach.end_hour`：几点到几点才主动找同事（迪拜时间）。
- `knowledge.use_gbrain`：本机装了 GBrain 的可以打开，当补充。
- `agent.max_running`：最多几个助理同时干活。
- `agent.archive_min`：自动建的会话闲置几分钟就归档，默认 60；`0` 是不归档。来新消息会叫醒原来那个，接着之前的聊。你自己开的会话不会动。

给改代码的人看：[docs/design.md](docs/design.md)。
