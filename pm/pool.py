"""需求池：找出使用者名下的需求、认状态变化、回填他自己的行。"""
from __future__ import annotations

import re

from pm.lark import LarkError

REQ_RE = re.compile(r"(?<![A-Za-z0-9])(PR|TR|PM|XBUG)\s*[-－–—_]?\s*(\d{3,5})(?!\d)", re.I)
URL_RE = re.compile(r"https?://[^\s)\]>]+/(?:docx|wiki|docs)/([A-Za-z0-9]{20,})[^\s)\]>]*")
OWNER, STATUS = "产品负责人*", "需求状态*"
FIELDS = ["需求ID", "需求名称*", STATUS, "需求描述/文档", OWNER, "需求优先级*", "需求来源*", "反馈描述", "需求评审时间", "创建时间"]
# 直接能写的；状态要有使用者的原话（cli.py 核对）。需求 ID、负责人、优先级不给写
WRITABLE = {"需求描述/文档", "需求处理开始时间", "需求处理结束时间", "需求评审时间", "备注", STATUS}


def req_ids(text):
    out = []
    for a, n in REQ_RE.findall(text or ""):
        r = "%s-%s" % (a.upper(), n.zfill(5) if a.upper() in ("PR", "TR") else n)
        if r not in out:
            out.append(r)
    return out


def _one(v):
    v = v[0] if isinstance(v, list) and v else v
    return v if isinstance(v, str) else ""


def parse(r):
    doc = r.get("需求描述/文档") or ""
    m = URL_RE.search(doc)
    return {"rid": r["record_id"], "req": r.get("需求ID") or "", "name": re.sub(r"\s+", " ", r.get("需求名称*") or "").strip(),
            "status": _one(r.get(STATUS)), "doc": m.group(0) if m else "", "doc_token": m.group(1) if m else "",
            "priority": _one(r.get("需求优先级*")), "source": _one(r.get("需求来源*")), "desc": (r.get("反馈描述") or doc)[:1500],
            "reviewed": r.get("需求评审时间") or "", "created": r.get("创建时间") or "",
            "owners": [p["id"] for p in r.get(OWNER) or []]}


def owned(lark, cfg, uid):
    p = cfg["places"]
    rows = lark.rows(p["base"], p["pool_table"], "%s contains %s" % (OWNER, uid), FIELDS)
    return {x["req"]: x for x in map(parse, rows) if x["req"]}


def one(lark, cfg, req):
    p = cfg["places"]
    rows = lark.rows(p["base"], p["pool_table"], "需求ID is %s" % req, FIELDS)
    return parse(rows[0]) if rows else None


# 看板字段 ← 项目管理表的列，前一组空着才看后一组
WHO = {"研发": (("服务端成员", "web端成员", "APP端成员"), ("各端Owner",)), "测试": (("测试执行人",),), "项管": (("项目经理",),)}


def projects(lark, cfg, reqs):
    """项目管理表里的上线时间、风险、谁在做。"""
    if not reqs:
        return {}
    p = cfg["places"]
    rows = lark.rows(p["base"], p["project_table"], " || ".join("项目ID is %s" % r for r in sorted(reqs)),
                     ["项目ID", "上线时间", "风险项"] + [c for gs in WHO.values() for g in gs for c in g])
    ids = lambda r, gs: next((x for x in (",".join(dict.fromkeys(str(p["id"]) for c in g for p in r.get(c) or [])) for g in gs) if x), "")      # noqa: E731
    return {r["项目ID"]: {"online": (r.get("上线时间") or "")[:10], "risk": _one(r.get("风险项")), **{k: ids(r, gs) for k, gs in WHO.items()}} for r in rows}


def phase(cfg, status):
    s = cfg["status"]
    return "backlog" if status in s["backlog"] else "done" if status in s["done"] else "active"


def update(lark, cfg, me, req, field, value):
    if field not in WRITABLE:
        raise LarkError("「%s」不能由助理改，能改的：%s" % (field, "、".join(sorted(WRITABLE))))
    row = one(lark, cfg, req)
    if not row:
        raise LarkError("需求池里没有 %s" % req)
    if me["id"] not in row["owners"]:
        raise LarkError("%s 的产品负责人不是%s，不改别人的行" % (req, me["name"]))
    p = cfg["places"]
    lark.row_update(p["base"], p["pool_table"], row["rid"], {field: value})
    if field == STATUS:
        now = one(lark, cfg, req)["status"]
        if now != value:
            raise LarkError("写了以后读回来是「%s」，不是「%s」" % (now, value))
