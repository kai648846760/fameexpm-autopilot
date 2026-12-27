# 产品助理（FameexPM）

给 FameEX 产品同学用的需求助理：每个在推进的需求有一个助理，备材料、找缺口、收问题；决定由你做。装在你自己的 Mac 上，用的是你自己的飞书账号。

## 安装

打开「终端」，粘贴这一行：

```bash
git clone https://github.com/kai648846760/fameexpm-autopilot.git ~/FameexPM/project/fameexpm-autopilot && ~/FameexPM/project/fameexpm-autopilot/install.sh
```

它会自己装好要用的工具（user-lark-cli、playwright-cli、Claude Code、Paseo），不要管理员密码。中间只要你做两件事：

1. 用手机飞书扫码。扫完它就认出你是谁、名下有哪些需求。
2. 粘贴知识库链接，或直接回车用默认的。

最后一行写「可以用了」就好了。中途断了，再跑一次，做过的会跳过。电脑要开着、联网，它才能干活。

## 怎么用

**飞书里「自己和自己的聊天」**：助理说的话都是卡片。

- 引用卡片回复，就是对那个需求说话。它给选项时，回一个字母就行。
- 以 `#` 开头，是新开一个话头：`#状态`、`#帮助`、`#PR-01234 精度改成 4 位`、`#想做一个……`。
- 不带 `#`、也没引用卡片的，它都不看。照样能当记事本用。

**任务看板**：飞书任务里的「需求跟进（你的名字）」，一个在推进的需求一张。在评论里直接纠正、下指令，不用带 `#`。评论里第一行是【你的名字 AI】的是它写的。

**以你的名义回同事**：带「（你的名字 AI）」。

- PRD 写明了的，它拿原文核对过，直接回。
- 其他的先给你看，回「发」才发出去。
- 验收、评审、上线、延期、改需求，永远要你自己定。

**让它停**：发 `#停`。飞书不通时，在终端运行 `python3 pm.py pause`。

## 出问题时

| 情况 | 怎么办 |
| --- | --- |
| 电脑弹通知「飞书登录失效」 | 终端运行 `user-lark-cli auth login` 扫码，扫完自动恢复 |
| 发了没反应 | `python3 pm.py status`；再看 `scripts/service.sh logs` |
| 想查装得对不对 | `./install.sh --check` |
| 换人用这台电脑 | `python3 pm.py reset-identity` |
| 换知识库 | 在飞书里发 `#知识库 链接` |
| 不用了 | `scripts/service.sh uninstall` |

更新：`git pull && ./install.sh`。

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
- `outreach.start_hour`、`outreach.end_hour`：几点到几点才主动找同事（迪拜时间）。
- `knowledge.use_gbrain`：本机装了 GBrain 的可以打开，当补充。
- `agent.max_running`：最多几个助理同时干活。

给改代码的人看：[docs/design.md](docs/design.md)。
