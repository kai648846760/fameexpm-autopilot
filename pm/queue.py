"""给 agent 的话：先落盘再送，没送到就退避重试，送到以后看它有没有断、有没有回使用者。"""
from __future__ import annotations

import hashlib
import time

from pm.agents import AgentError, BUSY, PaseoDown


def token(*parts):
    return hashlib.sha1("|".join(map(str, parts)).encode()).hexdigest()[:10]


def put(st, req, kind, text, key=None, reply_to=None):
    """kind：owner（使用者说的，必须回）/ colleague / stage / wake。同一个 key 只进一次。"""
    text = text.replace("\0", "")                          # 带空字符的命令行跑不起来
    t = token(req, kind, key or text, "" if key else time.time())
    with st.edit("queue") as q:
        if t not in q:
            q[t] = {"req": req, "kind": kind, "text": text, "at": time.time(), "tries": 0, "next": 0, "state": "queued", "reply_to": reply_to}
    return t


WOKEN = "（你闲置后被自动归档，现在叫回来接着做。这期间规则可能改过：先重读工作区的 AGENTS.md、FameexPM 的 SKILL.md 和当前阶段那一份，再看自己的笔记。）\n\n"


class Pump:
    def __init__(self, cfg, st, agents, prompt_for, alert):
        self.cfg, self.st, self.ag, self.prompt_for, self.alert = cfg, st, agents, prompt_for, alert

    def run(self, now=None):
        now = now or time.time()
        q = self.st.read("queue")
        if not q or self.st.read("pause").get("all"):
            return
        try:
            live = self.ag.all()
        except PaseoDown as e:                              # 不算失败：消息留着，通了接着送
            self.st_down(str(e), now)
            return
        self.st_down("", now)
        running = {r for r, a in live.items() if a["status"] in BUSY}
        paused = set(self.st.read("pause").get("reqs") or [])
        for t, m in sorted(q.items(), key=lambda x: (x[1]["kind"] != "owner", x[1]["at"])):
            r = m["req"]
            if m["state"] == "queued":
                if r in paused or m["next"] > now:
                    continue
                if r not in running and len(running) >= self.cfg["agent"]["max_running"] and m["kind"] != "owner":
                    continue                                # 名额满了排队；使用者说的话不排
                if self._send(t, m, live, now):
                    running.add(r)
            elif m["state"] == "sent":
                self._follow(t, m, live.get(r), now)

    def st_down(self, why, now):
        with self.st.edit("health") as h:
            if why and not h.get("paseo_down"):
                h["paseo_down"] = now
            elif why and now - h["paseo_down"] > 120 and not h.get("paseo_told"):
                h["paseo_told"] = True
                self.alert("连不上 Paseo", "消息都留着，恢复以后自动接着做。\n几分钟还没好，请重启一下 Paseo。\n原因：%s" % why, urgent=True)
            elif not why and h.get("paseo_down"):
                if h.pop("paseo_told", None):
                    self.alert("Paseo 恢复了", "攒下的消息正在接着处理，不用管。", "green")
                h.pop("paseo_down", None)

    def _set(self, t, **kv):
        with self.st.edit("queue") as q:
            if t in q:
                q[t].update(kv)

    def _unpark(self, r):
        with self.st.edit("parked") as d:
            d.pop(r, None)

    def _drop(self, t):
        with self.st.edit("queue") as q:
            q.pop(t, None)

    def _send(self, t, m, live, now):
        r, d = m["req"], self.cfg["deliver"]
        body = "%s\n\n（网关消息编号 %s：处理过同一编号的就忽略。）" % (m["text"].replace("\0", ""), t)
        try:
            a, old = live.get(r), self.st.read("parked").get(r)
            if not a and old:                               # 闲置归档的：叫醒原来那个，之前聊的都在
                try:
                    self.ag.send(old, WOKEN + body)
                except PaseoDown:
                    raise
                except AgentError:
                    self._unpark(r)                         # 叫不醒，下次重试就新建
                    raise
                self._unpark(r)
                aid = old
                if self.ag.confirm(aid, t) in ("missing", "failed"):
                    raise AgentError("叫醒了，但没在它的时间线里看到")
                live[r] = {"id": aid, "status": "running"}
            elif not a:
                title, prompt = self.prompt_for(r)
                aid = self.ag.create(r, title, prompt + "\n\n---\n\n# 第一件事\n\n" + body)
                live[r] = {"id": aid, "status": "running"}
            else:
                aid = a["id"]
                if self.ag.state_of(aid, t) not in ("ok", "pending"):
                    if a["status"] in ("error", "failed"):
                        self.ag.reload(aid)
                    self.ag.send(aid, body)
                    if self.ag.confirm(aid, t) in ("missing", "failed"):
                        self.ag.reload(aid)
                        self.ag.send(aid, body)
                        if self.ag.confirm(aid, t) in ("missing", "failed"):
                            raise AgentError("发了两次都没在它的时间线里看到")
            self._set(t, state="sent", sent=now, aid=aid)
            return True
        except (AgentError, ValueError, OSError) as e:      # 一条送不出去只算它自己的，不能把后面的都卡住
            n = m["tries"] + 1
            back = d["backoff_sec"][min(n - 1, len(d["backoff_sec"]) - 1)]
            self._set(t, tries=n, next=now + back, err=str(e)[:300])
            if now - m["at"] > d["give_up_hours"] * 3600:
                self._drop(t)
                self.alert("%s 有一条没送到" % r, "试了 %d 次，不再试了。\n原因：%s\n原文：%s" % (n, str(e)[:200], m["text"][:200]), "red", urgent=True)
            elif n == 2 and m["kind"] == "owner":
                self.alert("%s 还没送到，在重试" % r, "不用重发。\n原因：%s" % str(e)[:200], "orange")
            return False

    def _follow(self, t, m, a, now):
        """送到以后：断了重发；使用者的话没回就先催它，再告诉使用者。"""
        d, idle = self.cfg["deliver"], now - m["sent"]
        if idle < 60:
            return
        if not a:
            return self._drop(t)                            # 归档了
        if a["status"] in BUSY:
            return
        try:
            s = self.ag.state_of(a["id"], t)
        except AgentError:
            return
        if s == "failed":
            n = m.get("retries", 0) + 1
            if n > 3:
                self._drop(t)
                return self.alert("%s 处理中断" % m["req"], "模型接口一直报错，重发 3 次还不行。\n原文：%s" % m["text"][:200], "red", urgent=True)
            return self._set(t, state="queued", retries=n, next=now + (120, 300, 600)[n - 1])
        if m["kind"] != "owner" or self.answered(m["req"], m["sent"]):
            return self._drop(t)
        if idle > d["alert_min"] * 60:
            self._drop(t)
            return self.alert("%s 处理完了但没回你" % m["req"], "你说的：%s\n引用这张卡片再说一次就行。" % m["text"][-300:], "orange", urgent=True)
        if idle > d["nudge_min"] * 60 and not m.get("nudged"):
            try:
                self.ag.send(a["id"], "上面编号 %s 那条是产品本人说的，还没看到你用 `pm.py say` 回。现在回一句：做了什么、结果是什么。" % t)
                self._set(t, nudged=True)
            except AgentError:
                pass

    def answered(self, req, since):
        return any(x["req"] == req for x in self.st.tail("said", since))
