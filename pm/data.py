"""PostHog：只查不改。用本机 posthog-cli 登录的账号。"""
from __future__ import annotations

import json
import os
import re
import subprocess

from pm.lark import LarkError

ENVS = ("prod", "pre", "test")
# 会改 PostHog 里东西的调用：agent 不该用
WRITE_RE = re.compile(r"posthog-cli\b.*?\bcall\b.*?\s[a-z0-9-]*-(?:create|update|delete|destroy|execute(?!-sql)|enable|publish|migrate|partial-update|set-state|run-now)\b|posthog-cli\b.*--confirm")


def _run(cfg, args, timeout=90):
    """只认使用者本人 posthog-cli login 的账号：环境里别人留下的密钥不用。"""
    env = {k: v for k, v in os.environ.items() if not k.startswith("POSTHOG_")}
    try:
        p = subprocess.run([cfg["tools"]["posthog"], "api", "call", "--json"] + args, capture_output=True, text=True, timeout=timeout, env=env)
    except FileNotFoundError:
        raise LarkError("没装 posthog-cli：运行 ./install.sh")
    except subprocess.TimeoutExpired:
        raise LarkError("PostHog 查询超时：缩短时间范围再查")
    if p.returncode:
        raise LarkError("PostHog：%s" % (p.stderr or p.stdout).strip()[-400:])
    return p.stdout


def _json(cfg, args):
    try:
        d = json.loads(_run(cfg, args))
    except ValueError:
        raise LarkError("PostHog 的回答看不懂")
    return d.get("results", d) if isinstance(d, dict) else d


def whoami(cfg):
    u = _json(cfg, ["user-get", "{}"])
    return " ".join(x for x in (u.get("first_name"), u.get("last_name"), u.get("email")) if x)


def project(cfg, env, st=None, fresh=False):
    """这个环境的项目编号：配置里写了用配置的，没写按组织名找，找到记下来。"""
    c = cfg["posthog"]
    if not c["enabled"]:
        raise LarkError("PostHog 关着：pm.py config set posthog.enabled true")
    if c[env]:
        return c[env]
    got = (st.read("posthog") if st else {}).get(env)
    if got and not fresh:
        return got
    want = c["org_" + env].strip().lower()
    org = next((o for o in _json(cfg, ["organizations-list", "{}"]) if o["name"].strip().lower() == want), None)
    if not org:
        raise LarkError("你的 PostHog 账号看不到「%s」，请管理员邀请你" % c["org_" + env])
    ps = _json(cfg, ["--organization-id", org["id"], "projects-get", "{}"])
    if len(ps) != 1:
        raise LarkError("「%s」下有 %d 个项目，指定一个：pm.py config set posthog.%s 编号" % (org["name"], len(ps), env))
    if st:
        with st.edit("posthog") as d:
            d[env] = ps[0]["id"]
    return ps[0]["id"]


def sql(cfg, env, q, st=None, fresh=False):
    if not re.match(r"\s*(?:select|with)\b", q, re.I):
        raise LarkError("只能查（select / with 开头）")
    out = _run(cfg, ["--project-id", str(project(cfg, env, st, fresh)), "execute-sql", json.dumps({"query": q}, ensure_ascii=False)])
    try:
        r = json.loads(out).get("results")
    except ValueError:
        return out
    return r if isinstance(r, str) else json.dumps(r, ensure_ascii=False)


def check(cfg, st=None):
    """→ [(环境, 能不能查, 说明)]"""
    out = []
    for e in ENVS:
        try:
            r = sql(cfg, e, "select count() from events where timestamp > now() - interval 1 day", st, fresh=True)
            out.append((e, True, "最近一天 %s 条事件" % re.sub(r"\D", "", r.split("\n")[-1])))
        except LarkError as x:
            out.append((e, False, str(x)[:160]))
    return out
