"""说给使用者（Send me 卡片 + 任务评论），发给同事（以使用者的名义）。"""
from __future__ import annotations

import hashlib
import re
import time

from pm import clock, pool
from pm import text as T
from pm.board import Board
from pm.lark import AuthError, LarkError, Uncertain

OK, FAIL, PAUSED, REWRITE, HOURS, DRAFTED, NEWMSG = 0, 1, 3, 5, 6, 7, 9
YES_RE = re.compile(r"^(?:发|发吧|发送|可以|可以发|好|好的|行|同意|ok|yes)[。.!！]?$", re.I)
NO_RE = re.compile(r"^(?:不发|不用发|别发|取消|不用了|不行|no)[。.!！]?$", re.I)
NEG_RE = re.compile(r"不要|不用|(?<![特级类区性分个])别(?![的人])|先不|不发|等我|如果")
OPT_RE = re.compile(r"^\s*[A-Ga-g]\s*[.、:：)）]?\s+|^\s*[A-Ga-g][.、:：)）]\s*")


class Refused(Exception):
    def __init__(self, code, msg):
        super().__init__(msg)
        self.code = code


class Talk:
    def __init__(self, cfg, lark, st, me, sig):
        self.cfg, self.lark, self.st, self.me, self.sig = cfg, lark, st, me, sig
        self.board = Board(cfg, lark, st, me, sig)

    # ================================ 说给使用者
    def card(self, title, body, color="blue", reply_to=None, urgent=False, **meta):
        """给使用者的话在 Send me 里一律是卡片：使用者自己发不出卡片，所以卡片就是助理说的。"""
        try:
            mid = self.lark.card(title, body, color, self.sig, reply_to)
        except Uncertain:
            raise
        except LarkError:
            if not reply_to:
                raise
            mid = self.lark.card(title, body, color, self.sig)      # 原消息撤回了：单独发
        self.st.mine(mid, kind="card", **meta)
        if urgent:
            self.urgent(mid)
        return mid

    def urgent(self, mid):
        """自己发给自己手机不响，要他拍板的靠加急。不在工作时间的等上班。"""
        if not self.cfg["say"]["urgent"]:
            return
        if clock.in_hours(self.cfg):
            try:
                self.lark.urgent(mid, self.me["id"])
                return
            except LarkError:
                pass
        with self.st.edit("urgents", {}) as d:
            d[mid] = time.time()

    def flush_urgents(self):
        if not self.st.read("urgents") or not clock.in_hours(self.cfg):
            return
        with self.st.edit("urgents") as d:
            for mid in list(d):
                k = self.st.is_mine(mid) or {}
                try:
                    if self.still_open(k):
                        self.lark.urgent(mid, self.me["id"])
                    d.pop(mid)
                except LarkError:
                    break

    def still_open(self, meta):
        for box, key in (("asks", "ask"), ("drafts", "draft")):
            if meta.get(key):
                return (self.st.read(box).get(meta[key]) or {}).get("state") == "open"
        return True

    def say(self, req, text, ask=False, options=(), title="", color=None):
        """→ 说明写到了哪。ask = 要使用者拍板。"""
        text, options = text.strip(), [OPT_RE.sub("", o).strip() for o in options]
        if options and re.search(r"^[ \t]*A[.、:：)）]", text, re.M):
            raise Refused(REWRITE, "没发，先改：\n- 正文里又写了一遍选项。选项只写在 --option 里，字母会自动加；每个选项把后果也写上")
        full = text + "".join("\n%s. %s" % ("ABCDEFG"[i], o) for i, o in enumerate(options))
        bad = T.problems(full, 2000)
        if bad:
            raise Refused(REWRITE, "没发，先改：\n- " + "\n- ".join(bad))
        if options and not 2 <= len(options) <= 5:
            raise Refused(REWRITE, "选项给 2 到 5 个，推荐的放第一个")
        waiting = self.unanswered(req)
        if not waiting and not ask and sum(x["req"] == req for x in self.st.tail("said", time.time() - 3600)) >= self.cfg["say"]["max_per_hour"]:
            raise Refused(FAIL, "一小时里说得太多了，攒成一条再说")
        aid, meta = "", {"req": req}
        if ask:
            with self.st.edit("asks") as d:
                aid = "Q%d" % (max([int(k[1:]) for k in d] or [0]) + 1)
                d[aid] = {"req": req, "text": text, "options": list(options), "at": time.time(), "state": "open"}
            meta["ask"] = aid
        first, _, rest = full.partition("\n")
        head = title or ("%s %s" % ("" if req == "POOL" else req, "要你定" if ask else "")).strip() or "需求池"
        foot = "\n\n回字母，或直接说你的想法。" if options else "\n\n引用这张卡片回。" if ask else ""
        done = []
        if req != "POOL" and self.board.say(req, full + foot):
            done.append("任务评论")
        if ask or waiting or req == "POOL" or not done:
            body = "**%s**%s%s" % (first, "\n" + rest if rest else "", foot)
            self.card(head, body, color or ("orange" if ask else "blue"), reply_to=(waiting or {}).get("reply_to"), urgent=ask, **meta)
            done.append("Send me")
        self.st.log("said", {"req": req, "text": full[:500], "ask": aid})
        if ask:
            self.board.wait(req, self.wait_text(req))
        elif req != "POOL":
            self.board.set(req, **{"最新进展": T.visible(first)[:200]})
        return "已写到%s%s" % ("、".join(done), "，编号 %s" % aid if aid else "")

    def unanswered(self, req):
        """使用者最近说的、还没回的那条。"""
        said = self.st.tail("owner", time.time() - 24 * 3600)
        last = [x for x in said if x["req"] == req]
        if not last:
            return None
        return None if any(x["req"] == req for x in self.st.tail("said", last[-1]["ts"])) else last[-1]

    def open_asks(self, req=None):
        return {k: v for k, v in self.st.read("asks").items() if v["state"] == "open" and req in (None, v["req"])}

    def wait_text(self, req):
        """看板上「等你定什么」：每件一句。"""
        ds = ["%s 要发出去的草稿：%s" % (k, T.visible(v["text"]).split("\n")[0][:40]) for k, v in self.st.read("drafts").items() if v["state"] == "open" and v["req"] == req]
        return "；".join(["%s %s" % (k, T.visible(v["text"]).split("\n")[0][:60]) for k, v in self.open_asks(req).items()] + ds)

    def waiting_reqs(self):
        d = {v["req"] for v in self.open_asks().values()}
        return d | {v["req"] for v in self.st.read("drafts").values() if v["state"] == "open"}

    def answer(self, req, text, ask=None):
        """使用者回了 → 给 agent 看的话；只回字母的换成选项原文。"""
        asks = self.open_asks(req)
        aid = ask if ask in asks else (max(asks, key=lambda k: asks[k]["at"]) if asks and not ask else None)
        if not aid:
            return text
        a, m = asks[aid], re.match(r"^\s*([A-Ga-g]|[1-7])\s*(?:[,，。.、:：\s]+(.*))?$", text, re.S)
        got = text
        if m and a["options"]:
            i = "ABCDEFG".find(m.group(1).upper()) if m.group(1).isalpha() else int(m.group(1)) - 1
            if 0 <= i < len(a["options"]):
                got = "选 %s：%s%s" % ("ABCDEFG"[i], a["options"][i], "。另外说：" + m.group(2).strip() if m.group(2) else "")
        elif not ask and not a["options"]:
            pass
        elif not ask and not m:
            return text                                 # 任务评论里随口一句，不当成答了那道选择题
        with self.st.edit("asks") as d:
            d[aid].update(state="done", answer=got, done=time.time())
        self.board.wait(req, self.wait_text(req))
        return "（回你的问题 %s「%s」）%s" % (aid, a["text"].split("\n")[0][:80], got)

    # ================================ 发给同事
    def owner_said(self, req, quote):
        q = T.norm(quote)
        for x in self.st.tail("owner", time.time() - 12 * 3600):
            if x["req"] in (req, "POOL") and len(q) >= 4 and q in T.norm(x["text"]) and not NEG_RE.search(quote):
                return True
        return False

    def send(self, req, text, chat=None, user=None, reply_to=None, quote=None, owner_said=None, check=False, comment=None):
        """默认先给使用者看（草稿）。直接发的只有两种：答案在本需求 PRD 里写明了（给出原文，这里去文档里核对）；使用者亲口让发的。"""
        text = T.AI_TAIL_RE.sub("", text.strip()).strip()
        if not (chat or user or reply_to or comment):
            raise Refused(FAIL, "没说发给谁：--chat 群、--user 人、--reply-to 哪条消息，或 --comment 哪条文档评论")
        if comment and (chat or user or reply_to):
            raise Refused(FAIL, "--comment 只回文档评论，不和 --chat、--user、--reply-to 一起用")
        if self.st.read("pause").get("all") or req in (self.st.read("pause").get("reqs") or []):
            raise Refused(PAUSED, "暂停着，没发")
        bad = T.problems(text, self.cfg["outreach"]["dm_max" if user else "group_max"])
        if bad:
            raise Refused(REWRITE, "没发，先改：\n- " + "\n- ".join(bad))
        why = self._must_ask(req, text, quote, owner_said)
        if not why and not (reply_to or comment) and not owner_said and not clock.in_hours(self.cfg):
            raise Refused(HOURS, "现在不是工作时间，主动找人等到上班。用 pm.py wake 约到那时再发；回复别人的不受限")
        new = [m for m in self.st.read("queue").values() if m["req"] == req and m["state"] == "queued" and m["kind"] in ("owner", "colleague")]
        if new:
            raise Refused(NEWMSG, "还有没给你看过的新消息，马上就转过来，看完再决定发不发")
        if check:
            return "检查通过，%s" % ("会先给产品看：" + why if why else "会直接发")
        d = {"req": req, "text": text, "chat": chat, "user": user, "reply_to": reply_to}
        if comment:                                         # 只回本需求 PRD 里的评论
            row = pool.one(self.lark, self.cfg, req)
            if not row or not row["doc_token"]:
                raise Refused(FAIL, "需求池里没有这个需求的文档，不知道回哪篇的评论")
            d.update(comment=comment, doc=row["doc"])
        if why:
            raise Refused(DRAFTED, "已经挂成草稿 %s 等产品点头（%s）。不用再发，他回了会告诉你" % (self.draft(d, why), why))
        return "已发出（%s）" % self._out(d)

    def _must_ask(self, req, text, quote, owner_said):
        if owner_said:
            return "" if self.owner_said(req, owner_said) else "12 小时内没找到他说过这句，或者那句带着条件"
        if T.DECISION_RE.search(T.visible(text)):
            return "里面有结论，只能他自己下"
        if not quote:
            return "PRD 里没有写明的依据"
        row = pool.one(self.lark, self.cfg, req)
        if not row or not row["doc_token"]:
            return "需求池里没有这个需求的文档，核对不了"
        try:
            doc = self.lark.doc(row["doc"])
        except AuthError:
            raise
        except LarkError as e:                              # 链接是表格、没权限
            return "PRD 读不到，核对不了（%s）" % str(e)[:80]
        return "" if T.quoted_in(quote, doc) else "给的原文在 PRD 里没找到"

    def draft(self, d, why):
        with self.st.edit("drafts") as box:
            did = "D%d" % (max([int(k[1:]) for k in box] or [0]) + 1)
            box[did] = dict(d, state="open", at=time.time(), why=why)
        body = "**要发给%s的，回「发」就发出去**\n%s\n\n为什么先问你：%s\n不发回「不发」，要改就直接说怎么改。" % (
            "同事" if d["user"] else "文档评论" if d.get("comment") else "群里", d["text"], why)
        mid = self.card("%s 待你确认 %s" % (d["req"], did), body, "orange", urgent=True, req=d["req"], draft=did)
        self.board.say(d["req"], "待你确认 %s：\n%s\n\n回「发 %s」发出去，回「不发 %s」作废。" % (did, d["text"], did, did))
        with self.st.edit("drafts") as box:
            box[did]["card"] = mid
        self.board.wait(d["req"], self.wait_text(d["req"]))
        return did

    def settle_draft(self, did, text):
        """使用者对草稿说的话 → 给 agent 的一句；None = 不是发 / 不发，当修改意见转。"""
        d = self.st.read("drafts").get(did)
        if not d or d["state"] != "open":
            return "草稿 %s 已经处理过了（%s）" % (did, (d or {}).get("state", "没有这条"))
        yes, no = YES_RE.match(text.strip()), NO_RE.match(text.strip())
        state = "sending" if yes else "cancelled" if no else "revise"
        with self.st.edit("drafts") as box:
            if box[did]["state"] != "open":
                return None
            box[did]["state"] = state
        self.board.wait(d["req"], self.wait_text(d["req"]))
        if yes:
            try:
                self._out(d)
            except Uncertain as e:
                with self.st.edit("drafts") as box:
                    box[did]["state"] = "unsure"
                return "草稿 %s 说不准发出去没有（%s）。先去那段对话里看一眼，没有再重新 send" % (did, e)
            except LarkError as e:
                with self.st.edit("drafts") as box:
                    box[did]["state"] = "open"
                raise e
            with self.st.edit("drafts") as box:
                box[did]["state"] = "sent"
            return "草稿 %s 产品同意了，已经发出" % did
        return "草稿 %s 产品说不发，作废了" % did if no else None

    def _out(self, d):
        key = hashlib.sha1(("%s|%s|%s|%s" % (d["req"], d.get("chat") or d.get("user"), d.get("reply_to") or d.get("comment"), d["text"])).encode()).hexdigest()[:24]
        if d.get("comment"):
            rid = self.lark.reply_comment(d["doc"], d["comment"], "%s\n（%s）" % (d["text"], self.sig))
            self.st.log("outbox", dict(d, mid=rid))
            return rid
        mid, chat = self.lark.send("%s\n（%s）" % (d["text"], self.sig), d.get("chat"), d.get("user"), d.get("reply_to"), key)
        self.st.mine(mid, kind="out", req=d["req"], chat=chat)
        self.st.log("outbox", dict(d, mid=mid, chat=chat))
        if chat:
            with self.st.edit("chats") as c:
                e = c.setdefault(chat, {"reqs": [], "type": "p2p" if d.get("user") else "", "since": time.time()})
                if d["req"] not in e["reqs"]:
                    e["reqs"].insert(0, d["req"])
        return mid

    def expire(self, now=None):
        now = now or time.time()
        old = [k for k, v in self.st.read("drafts").items() if v["state"] == "open" and now - v["at"] > self.cfg["outreach"]["draft_expire_hours"] * 3600]
        if old:
            with self.st.edit("drafts") as d:
                for k in old:
                    d[k]["state"] = "expired"
        return old
