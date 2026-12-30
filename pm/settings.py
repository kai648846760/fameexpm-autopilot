"""所有配置项和默认值。本机要改的写进 local.json 同名段（不进 Git），只写要改的键。
身份不在这里：使用者是谁，由 user-lark-cli 的登录信息决定（identity.py）。"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

DEFAULTS = {
    # ---- 用什么跑
    "tools": {
        "lark": "user-lark-cli",
        "paseo": "/Applications/Paseo.app/Contents/Resources/bin/paseo",
        "gbrain": "gbrain",
        "posthog": "posthog-cli",
    },
    # provider = Paseo 里的后端名；model 空 = 后端自己的默认；mode 空 = 按 MODES 取
    "agent": {"provider": "claude", "model": "", "mode": "", "max_running": 3,
              "archive_min": 60},     # 自动建的会话闲置几分钟就归档，来新消息自动叫醒；0 = 不归档
    "workspace": "",            # agent 的工作目录；空 = 仓库往上两级
    "signature": "",            # 空 = 「<名字> AI」

    # ---- 飞书里的位置（换了地方就在 local.json 改）
    "places": {
        "base": "XhvBbIeHBa2DPAsSFO6l9GjZgDe",              # FameEx项目管理
        "pool_table": "tblkduGVsB2BFXGt",                   # 需求池
        "project_table": "tblCwGnfVQCMDsC8",                # 项目管理表
        "design_base": "S6TobxGTsa7iOUsdrnRlKXZagYc",       # 需求池总表（设计）
        "design_table": "tblhQnjqsKTP6sKd",                 # 设计任务总表
        "prd_template": "GM9gdIjb3otIOCxFKnllZSf7gvg",
        "prd_rules": "PtG7dSf8JooZqXxDTLYlX29jgqe",         # 需求文档基础规范
        "acceptance_doc": "Jub9wQvyYivA01kPItglRzJ3gTg",    # 产品验收流程与规范
        "catalog": "BMfUdkjafoTsTcxPjnglQdGJgbb",           # 产品需求文档总目录
    },
    # ---- 知识：以 Lark 知识库为主，GBrain 可选
    "knowledge": {
        # 「业务规则现状」建在哪个知识库页面下面：填页面链接或编号；空 = 不用规则页
        "wiki_url": "https://qfglxo2m3dc.sg.larksuite.com/wiki/OZNMwfZBJiKONGkyzVblrc6Ygrg",
        "rules_title": "业务规则现状",
        "use_catalog": True,
        "use_drive_search": True,
        "use_gbrain": False,    # 本机装了 gbrain 的可以打开，当补充来源
        "cache_hours": 12,
    },
    # ---- 看网页、Web 验收：只用 playwright-cli
    "web": {
        "test": "https://www.dvmkgi.vip",
        "pre": "https://www.azmgb.com/zh-CN",
        "prod": "https://www.fameex.com",
        "pre_cms": "",          # PRE 现货后台网址；仓库是公开的，网址和账号只写在 local.json
        "pre_cms_note": "",     # 在后台建账号、收验证码的注意事项，也只写在 local.json
        "pre_cms_account": "",  # 助理自己的后台登录名；密码在钥匙串 fameex-pre-cms，谷歌验证密钥在 fameex-pre-cms-ga
        "headed": False,        # True = 打开看得见的浏览器窗口
        "viewport": [1440, 900],
    },
    # ---- App 验收：只用 agent-device
    "app": {
        "package": "com.tencent.ex",
        "ios_bundle": "",
        "prefer": ["android", "ios", "emulator"],       # 先真机后模拟器；只想用模拟器就只留 emulator
        "serial": "",           # 接了好几台手机时，指定用哪台
        "image": "system-images;android-35;google_apis;{abi}",
        "headless": True,       # False = 看得见模拟器窗口
        "ram_mb": 2048,
        "idle_min": 30,         # 助理停下多久还占着设备，就收回来
        "ios_team_id": "",      # 驱动 iPhone 要 Xcode 和苹果开发者签名
        "ios_runner_bundle": "",
    },
    # ---- 数据：用使用者自己的 PostHog 账号（posthog-cli login）。项目编号 0 = 按他账号看得到的组织名自动找
    "posthog": {"enabled": True, "prod": 0, "pre": 0, "test": 0, "org_prod": "FameEX", "org_pre": "FameEX(PRE)", "org_test": "FameEX(TEST)"},
    # ---- 任务看板
    "board": {
        "enabled": True,
        "name": "需求跟进（{name}）",
        "sync_sec": 600,
        "hot_poll_sec": 20,     # 在等使用者回答、刚说过话的任务，多久读一次评论（自己写的评论飞书不推送，只能读）
        "sweep_per_round": 5,   # 其余的每轮轮流读几个
        "hot_minutes": 120,
        "push_hours": 3,        # 设成全天的需求，几小时没动静就叫助理看一眼；0 = 不叫
    },
    # ---- 需求池里的状态怎么归
    "status": {
        "backlog": ["待调研", "已挂起", ""],
        "done": ["已上线", "APP已发版", "已交付", "已取消"],
    },
    "poll": {"pool_sec": 300, "reconcile_sec": 900, "catchup_sec": 60, "doc_comments_sec": 300, "groups_sec": 3600, "max_age_hours": 24},
    # ---- 消息安静多久再转给 agent
    "quiet": {"self_sec": 2, "direct_sec": 5, "group_sec": 30, "max_hold_sec": 120},
    "deliver": {"backoff_sec": [30, 60, 120, 300, 600], "give_up_hours": 6, "nudge_min": 3, "alert_min": 20},
    # ---- 对外说话
    "outreach": {
        "start_hour": 10, "end_hour": 19, "workdays": [0, 1, 2, 3, 4], "tz": "Asia/Dubai", "tz_offset": 4,
        "dm_max": 300, "group_max": 600, "draft_expire_hours": 48, "ai_rounds": 1,
        "repeat_days": 7,       # 同一个话题几天内发过，再发要写明新增了什么（send --new）
        "ask_all": True,        # 以使用者名义发给同事的，一律先挂草稿等他回「发」；False = PRD 写明的、他亲口让发的直接发
    },
    "say": {"max_per_hour": 10, "urgent": True, "stuck_min": 5, "max_images": 5, "mid_min": 10, "late_min": 5},     # max_per_hour：一个需求一小时最多说几条，要他定的、要他马上动手的不受限；stuck_min：同一步连着失败几分钟就加急提醒；max_images：一张卡片下面最多贴几张图；mid_min：答应的事超过几分钟，中途要报一次；late_min：到点催了几分钟还没动静，就先跟他说一声
    # ---- 自动更新：只装打了版本号的；没装成会自动退回
    "update": {"auto": True, "hour": 5},
    # ---- 每天复盘：工作日几点发；sop_doc = SOP 的飞书文档，批准的改动也同步过去，空 = 没有
    "review": {"enabled": True, "at": "18:30", "sop_doc": ""},
    # ---- 跟产品无关的问题，固定这样拒绝（{owner} 换成产品的名字）。auto = 不用先给产品看，直接发（outreach.ask_all 开着时不生效）
    "refuse": {
        "auto": False,
        "internals": "助理内部怎么搭的不对外说明。产品需求、规则、PRD 的问题直接问，我来答。",
        "offtopic": "这个跟产品需求无关，我不处理。需求、规则、PRD 的问题可以直接问。",
        "private": "账号、密码、用户数据和内部资料不在这里给。确实要用，请直接找 {owner} 本人，说明用途。",
    },
    "review_days": [7, 30],     # 上线后第几天回看数据
}

MODES = {"claude": "bypassPermissions", "codex": "full-access", "omp": "full", "antigravity": "full-access"}


def merge(base, over):
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if str(k).startswith("_"):
            continue
        out[k] = merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def unknown(over, base=None, path=""):
    """local.json 里认不出的键 → 写错的提示。"""
    base, out = DEFAULTS if base is None else base, []
    for k, v in (over or {}).items():
        if str(k).startswith("_"):
            continue
        if k not in base:
            out.append("认不出的键 %s%s" % (path, k))
        elif isinstance(base[k], dict):
            out += unknown(v, base[k], path + k + ".") if isinstance(v, dict) else ["%s%s 应该是一组键值" % (path, k)]
        elif not isinstance(v, type(base[k])) and not (isinstance(v, (int, float)) and isinstance(base[k], (int, float))):
            out.append("%s%s 的类型不对，应该像 %r" % (path, k, base[k]))
    return out


def local_path():
    return Path(os.environ.get("FPM_LOCAL") or REPO / "local.json")


def read_local():
    p = local_path()
    return json.loads(p.read_text("utf-8")) if p.exists() else {}


def get(path):
    """按「knowledge.wiki_url」这样的写法取生效的值。"""
    v = load()
    for k in path.split("."):
        if not isinstance(v, dict) or k not in v:
            raise KeyError("没有这一项：%s" % path)
        v = v[k]
    return v


def put(path, value):
    """改一项，写进 local.json。value 是文字的按默认值的类型转。→ 写进去的值"""
    base, keys = DEFAULTS, path.split(".")
    for k in keys:
        if not isinstance(base, dict) or k not in base:
            raise KeyError("没有这一项：%s" % path)
        base = base[k]
    if isinstance(base, dict):
        raise ValueError("%s 是一组，写到具体哪一项" % path)
    if isinstance(value, str) and not isinstance(base, str):
        value = {"true": True, "false": False}.get(value.lower()) if isinstance(base, bool) else json.loads(value)
    d = read_local()
    at = d
    for k in keys[:-1]:
        at = at.setdefault(k, {})
    at[keys[-1]] = value
    bad = unknown(d)
    if bad or value is None:
        raise ValueError("；".join(bad) or "只能写 true 或 false")
    p = local_path()
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=2) + "\n", "utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, p)
    return value


def load():
    c = merge(DEFAULTS, read_local())
    c["workspace"] = os.path.expanduser(c["workspace"]) or str(REPO.parent.parent)
    c["agent"]["mode"] = c["agent"]["mode"] or MODES.get(c["agent"]["provider"], "")
    return c


def state_dir():
    return Path(os.environ.get("FPM_STATE") or REPO / "state")
