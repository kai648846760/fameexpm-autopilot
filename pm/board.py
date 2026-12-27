"""任务看板：一个在推进的需求一张任务，全部用使用者自己的账号建。
自己写的任务评论飞书不推送（2026-12-27 实测），所以评论靠读：在等回答的、刚说过话的读得勤，其余轮流读。"""
from __future__ import annotations

import time

from pm import pool
from pm.lark import LarkError, Uncertain

GROUPS = ["待处理", "进行中", "待查看", "已完成"]
STAGES = ["收需求", "调研", "写 PRD", "内审和设计", "评审", "研发中", "TEST", "PRE 验收", "上线", "回看", "已取消"]
AI_STATES = ["空闲", "处理中", "等你定", "暂停", "出错"]
BY_STATUS = {"待调研": "收需求", "调研中": "调研", "产品设计中": "写 PRD", "UI设计中": "内审和设计", "待评审": "评审", "待排期": "研发中",
             "技术设计": "研发中", "待研发": "研发中", "研发中": "研发中", "联调中": "研发中", "待测试": "TEST", "TEST测试中": "TEST",
             "PRE测试中": "PRE 验收", "验收中": "PRE 验收", "待上线": "上线", "APP待发版": "上线", "已上线": "回看", "APP已发版": "回看",
             "已交付": "回看", "已取消": "已取消", "已挂起": "收需求"}
MAX = 2800
BATCH = 12


def group_of(cfg, r, waiting):
    if waiting:
        return "待查看"
    ph = pool.phase(cfg, r["status"])
    return "已完成" if ph == "done" else "待处理" if ph == "backlog" or r["status"] in ("待排期", "待评审") else "进行中"


class Board:
    def __init__(self, cfg, lark, st, me, sig):
        self.cfg, self.lark, self.st, self.me, self.sig = cfg, lark, st, me, sig

    def ensure(self):
        """清单、分组、字段，缺什么补什么。每建成一样就记下来，中途断了接着建，不会建出两份。"""
        b = self.st.read("board")
        if b.get("ready"):
            return b
        name = self.cfg["board"]["name"].format(name=self.me["name"])
        with self.st.edit("board") as b:
            if not b.get("list"):
                have = self.lark.read("task", "tasklists", name)
                lists = have if isinstance(have, list) else next((v for v in have.values() if isinstance(v, list)), [])
                old = [x for x in lists if x.get("name") == name and x.get("isOwner", True)]
                b["list"] = old[0]["guid"] if old else self.lark.write("task", "tasklist-create", name)["guid"]
        with self.st.edit("board") as b:
            got = self.lark.read("task", "sections", b["list"])
            secs = got if isinstance(got, list) else next((v for v in got.values() if isinstance(v, list)), [])
            b["sections"] = {x["name"]: x["guid"] for x in secs if x.get("name") in GROUPS}
        for g in GROUPS:
            with self.st.edit("board") as b:
                if g not in b["sections"]:
                    b["sections"][g] = self.lark.write("task", "section-create", b["list"], g)["guid"]
        with self.st.edit("board") as b:
            got = self.lark.read("task", "fields", b["list"])
            fs = got if isinstance(got, list) else next((v for v in got.values() if isinstance(v, list)), [])
            b["fields"] = {x["name"]: x["key"] for x in fs}
        for n, extra in (("阶段", ["--type", "single_select", "--options", ",".join(STAGES)]),
                         ("AI 状态", ["--type", "single_select", "--options", ",".join(AI_STATES)]),
                         ("最新进展", ["--type", "text"])):
            with self.st.edit("board") as b:
                if n not in b["fields"]:
                    b["fields"][n] = self.lark.write("task", "field-create", b["list"], n, *extra)["key"]
        with self.st.edit("board") as b:
            b.setdefault("tasks", {})
            b["ready"] = True
            return dict(b)

    def sync(self, reqs, projects, waiting, ai):
        """reqs = 要上看板的需求。值没变就不写；使用者手动改过的日期、分组，来源没变就不动。→ 改了几处"""
        b, n = self.ensure(), 0
        for req, r in reqs.items():
            if n >= BATCH:                          # 剩下的下一轮接着写：一次写完几十张，期间没人听消息
                break
            t = b["tasks"].get(req) or {}
            title = ("%s %s" % (req, r["name"])).strip()[:200]
            due = (projects.get(req) or {}).get("online") or ""
            want = {"title": title, "due": due, "group": group_of(self.cfg, r, req in waiting), "阶段": BY_STATUS.get(r["status"], "收需求"),
                    "AI 状态": ai.get(req, "空闲")}
            if not t:
                if want["group"] == "已完成":
                    continue
                desc = "需求池状态：%s\n需求文档：%s\n\n在评论里直接说话：纠正、补充、让它做事都行。" % (r["status"] or "空", r["doc"] or "还没有")
                a = ["task", "create", title, "--description", desc, "--tasklist", b["list"], "--section", b["sections"][want["group"]]]
                t = {"guid": self.lark.write(*(a + (["--due", due, "--all-day"] if due else [])))["guid"], "seen": 0,
                     "last": {k: want[k] for k in ("title", "due", "group")}}
                self._save(req, t)
                n += 1
            n += self._apply(b, req, t, want)
        return n

    def _apply(self, b, req, t, want):
        last, n = t.setdefault("last", {}), 0
        for k, v in want.items():
            if last.get(k) == v:
                continue
            try:
                if k == "title":
                    self.lark.write("task", "update", t["guid"], "--summary", v)
                elif k == "due":
                    self.lark.write("task", "update", t["guid"], "--due", v or "none", *(["--all-day"] if v else []))
                elif k == "group":
                    self.lark.write("task", "tasklist-add", b["list"], t["guid"], "--section", b["sections"][v])
                    if v == "已完成":
                        self.lark.write("task", "complete", t["guid"])
                    elif last.get("group") == "已完成":
                        self.lark.write("task", "uncomplete", t["guid"])
                elif v:
                    self.lark.write("task", "field-set", t["guid"], b["fields"][k], v)
            except (LarkError, Uncertain):      # 没写成的下一轮再写：写的都是「改成某个值」，重写不会多出东西
                continue
            last[k] = v
            n += 1
        if n:
            self._save(req, t)
        return n

    def _save(self, req, t):
        with self.st.edit("board") as d:
            cur = d.setdefault("tasks", {}).setdefault(req, {})
            seen = max(cur.get("seen", 0), t.get("seen", 0))
            cur.update(t, seen=seen)

    def set(self, req, **kv):
        b = self.st.read("board")
        t = (b.get("tasks") or {}).get(req)
        return self._apply(b, req, t, kv) if t and b.get("ready") else 0

    def say(self, req, text):
        """写一条评论，第一行固定是「【XXX AI】」。太长的切开。→ 有没有写"""
        t = (self.st.read("board").get("tasks") or {}).get(req)
        if not t:
            return False
        while text:
            cut = len(text) if len(text) <= MAX else (text.rfind("\n", 0, MAX) if text.rfind("\n", 0, MAX) > 500 else MAX)
            part, text = text[:cut], text[cut:].lstrip("\n")
            self.st.mine(self.lark.comment(t["guid"], "【%s】\n%s" % (self.sig, part)), kind="comment", req=req)
        return True

    def new_comments(self, req):
        """→ (使用者新写的评论 [{id, text, at, reply_to}]，读到哪了)。处理完再 mark_seen。"""
        t = self.st.read("board")["tasks"][req]
        out, top, head = [], t.get("seen", 0), "【%s】" % self.sig
        for c in self.lark.comments(t["guid"]):
            ms = c["createMilliTime"]
            if ms <= t.get("seen", 0):
                continue
            top = max(top, ms)
            if str(c["creatorId"]) != self.me["id"] or self.st.is_mine(c["id"]) or c["text"].startswith(head):
                continue
            out.append({"id": str(c["id"]), "text": c["text"], "at": ms / 1000.0, "reply_to": c.get("replyTo")})
        return out, top

    def mark_seen(self, req, top):
        with self.st.edit("board") as d:
            t = d["tasks"][req]
            t["seen"] = max(t.get("seen", 0), top)

    def due_polls(self, hot, now=None):
        """这一轮读哪几个任务的评论。"""
        now, c = now or time.time(), self.cfg["board"]
        with self.st.edit("polls") as p:
            names = [r for r, t in (self.st.read("board").get("tasks") or {}).items() if (t.get("last") or {}).get("group") != "已完成" or r in hot]
            first = [r for r in names if r in hot and now - p.get(r, 0) >= c["hot_poll_sec"]]
            rest = sorted((r for r in names if r not in hot), key=lambda r: p.get(r, 0))[:c["sweep_per_round"]]
            for r in first + rest:
                p[r] = now
            return first + rest
