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
    },
    # provider = Paseo 里的后端名；model 空 = 后端自己的默认；mode 空 = 按 MODES 取
    "agent": {"provider": "claude", "model": "", "mode": "", "max_running": 3},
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
    # ---- 任务看板
    "board": {
        "enabled": True,
        "name": "需求跟进（{name}）",
        "sync_sec": 600,
        "hot_poll_sec": 20,     # 在等使用者回答、刚说过话的任务，多久读一次评论（自己写的评论飞书不推送，只能读）
        "sweep_per_round": 5,   # 其余的每轮轮流读几个
        "hot_minutes": 120,
    },
    # ---- 需求池里的状态怎么归
    "status": {
        "backlog": ["待调研", "已挂起", ""],
        "done": ["已上线", "APP已发版", "已交付", "已取消"],
    },
    "poll": {"pool_sec": 300, "reconcile_sec": 900, "groups_sec": 3600, "max_age_hours": 24},
    # ---- 消息安静多久再转给 agent
    "quiet": {"self_sec": 2, "direct_sec": 5, "group_sec": 30, "max_hold_sec": 120},
    "deliver": {"backoff_sec": [30, 60, 120, 300, 600], "give_up_hours": 6, "nudge_min": 3, "alert_min": 20},
    # ---- 对外说话
    "outreach": {
        "start_hour": 10, "end_hour": 19, "workdays": [0, 1, 2, 3, 4], "tz": "Asia/Dubai", "tz_offset": 4,
        "dm_max": 300, "group_max": 600, "draft_expire_hours": 48, "ai_rounds": 1,
    },
    "say": {"max_per_hour": 8, "urgent": True},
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


def load():
    c = merge(DEFAULTS, read_local())
    c["workspace"] = os.path.expanduser(c["workspace"]) or str(REPO.parent.parent)
    c["agent"]["mode"] = c["agent"]["mode"] or MODES.get(c["agent"]["provider"], "")
    return c


def state_dir():
    return Path(os.environ.get("FPM_STATE") or REPO / "state")
