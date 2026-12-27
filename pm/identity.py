"""使用者是谁：全部从 user-lark-cli 的登录信息和需求池里认，不用填。"""
from __future__ import annotations

import time

from pm.lark import AuthError, LarkError


def detect(lark):
    me = lark.whoami()
    if not me.get("cookieValid", me.get("ok")):
        raise AuthError("登录失效：在终端运行 user-lark-cli auth login 扫码")
    deps = []
    try:
        deps = [d.get("name", "") for d in lark.profile().get("departments") or []]
    except LarkError:
        pass                                    # 部门只用来提示，读不到不影响
    return {"id": str(me["id"]), "name": me["name"], "host": me.get("host", ""), "departments": deps, "at": time.time()}


def ensure(lark, st, fresh=False):
    """→ 使用者。换了账号就停下：看板、对话都是上一个人的，不能接着用。"""
    old = st.read("identity")
    if old and not fresh and time.time() - old.get("at", 0) < 3600:
        return old
    me = detect(lark)
    if old and old["id"] != me["id"]:
        raise LarkError("登录的是 %s，这里原来是 %s 在用。确定换人就运行 python3 pm.py reset-identity" % (me["name"], old["name"]))
    with st.edit("identity") as d:
        d.update(me)                            # 只更新，安装时间要留着
    return me


def is_product(me, owned):
    return bool(owned) or any("产品" in x or "product" in x.lower() for x in me.get("departments") or [])


def signature(cfg, me):
    return cfg["signature"] or "%s AI" % me["name"]
