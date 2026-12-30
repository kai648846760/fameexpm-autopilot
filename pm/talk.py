"""说给使用者（Send me 卡片 + 任务评论），发给同事（以使用者的名义）。"""
from __future__ import annotations

import hashlib
import os
import re
import time

from pm import clock, pool, settings
from pm import text as T
from pm.board import Board
from pm.lark import AuthError, LarkError, Uncertain

OK, FAIL, PAUSED, REWRITE, HOURS, DRAFTED, NEWMSG = 0, 1, 3, 5, 6, 7, 9
YES_RE = re.compile(r"^(?:发|发吧|发送|可以|可以发|好|好的|行|同意|ok|yes)[。.!！]?$", re.I)
NO_RE = re.compile(r"^(?:不发|不用发|别发|取消|不用了|不行|no)[。.!！]?$", re.I)
NEG_RE = re.compile(r"不要|不用|(?<![特级类区性分个])别(?![的人])|先不|不发|等我|如果")
NAMES = {"POOL": "", "REVIEW": "复盘"}      # 不是某个需求的助理，卡片标题怎么写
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
            self.urgent(mid, meta.get("req"))
        return mid

    # ---- 卡片里放不了图：接在卡片下面另回一条
    def find(self, path):
        """截图的位置：按现在的目录、助理程序的目录、工作区依次找。找不到返回空。"""
        for d in (os.getcwd(), str(settings.REPO), self.cfg["workspace"]):
            p = os.path.normpath(os.path.join(d, os.path.expanduser(path.strip())))
            if os.path.isfile(p):
                return p
        return ""

    def images(self, items):
        """[(说明, 路径)] → 本机的图都找到了才往下走。网上的图、已经传过的不管。"""
        out = [(a.strip(), self.find(p)) for a, p in items if not re.match(r"https?://|img_", p.strip())]
        lost = [p for (a, p), (_, f) in zip([x for x in items if not re.match(r"https?://|img_", x[1].strip())], out) if not f]
        if lost:
            raise Refused(REWRITE, "没发，先改：\n- 找不到图 %s，核对路径" % "、".join(os.path.basename(p) for p in lost))
        return out

    def pics(self, mid, images, **meta):
        """把图接在卡片下面。带署名，网关一看就知道是助理发的，不会当成他的回复。→ 没贴成的原因"""
        images = images[:self.cfg["say"]["max_images"]]
        if not images:
            return ""
        md = "\n\n".join("图 %d　%s\n\n![图 %d](<%s>)" % (i, a, i, p) for i, (a, p) in enumerate(images, 1))
        try:
            pid, _ = self.lark.send("%s\n\n（%s）" % (md, self.sig), reply_to=mid)
        except AuthError:
            raise
        except LarkError as e:                              # 问题已经发出去了，图没贴成不算没问
            return str(e)[:120]
        self.st.mine(pid, kind="card", **meta)
        return ""

    def on(self, req=None):
        """现在能不能主动找人：工作时间，或者这个需求设成了全天。"""
        return clock.in_hours(self.cfg) or bool(req and self.st.read("hours").get(req))

    def urgent(self, mid, req=None):
        """自己发给自己手机不响，要他拍板的靠加急。不在工作时间的等上班；全天推进的需求随时加急。"""
        if not self.cfg["say"]["urgent"]:
            return
        if self.on(req):
            try:
                self.lark.urgent(mid, self.me["id"])
                return
            except LarkError:
                pass
        with self.st.edit("urgents", {}) as d:
            d[mid] = time.time()

    def flush_urgents(self):
        if not any(self.on((self.st.is_mine(m) or {}).get("req")) for m in self.st.read("urgents")):
            return
        with self.st.edit("urgents") as d:
            for mid in list(d):
                k = self.st.is_mine(mid) or {}
                if not self.on(k.get("req")):
                    continue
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

    def say(self, req, text, ask=False, options=(), title="", color=None, replace=(), images=(), todo=False, tried="", eta="", final=False):
        """→ 说明写到了哪。eta = 还在做，几点给结果（记下来，到点没给会催）；final = 答应的做完了。这两种都直接发给他。ask = 要使用者拍板；todo = 不用选，但要他马上动手（进会、别点确认），也发 Send me 并加急。都不是的只写看板。images = [(说明, 路径)]"""
        text, options = text.strip(), [OPT_RE.sub("", o).strip() for o in options]
        if options and re.search(r"^[ \t]*A[.、:：)）]", text, re.M):
            raise Refused(REWRITE, "没发，先改：\n- 正文里又写了一遍选项。选项只写在 --option 里，字母会自动加；每个选项把后果也写上")
        full = text + "".join("\n%s. %s" % ("ABCDEFG"[i], o) for i, o in enumerate(options))
        bad = T.problems(full, 2000)
        if bad:
            raise Refused(REWRITE, "没发，先改：\n- " + "\n- ".join(bad))
        need = T.NEED_RE.search(T.visible(full)) if ask or todo else None
        if need and len(T.norm(tried)) < 8:
            raise Refused(REWRITE, "没发：「%s」是缺条件，不是要他拿主意。TEST、PRE 上自己备：找现成账号、自己注册、后台给自己的测试账号加身份或空投、用两个账号造数据，照 skills/FameexPM/reference/unblock.md。都试过还不行，加 --tried \"试过什么、卡在哪一步\"" % need.group(0)[:30])
        if tried.strip():
            text = "%s\n\n自己试过：%s" % (text, tried.strip())
            full = text + "".join("\n%s. %s" % ("ABCDEFG"[i], o) for i, o in enumerate(options))
        own = T.OWN_RULE_RE.search(T.visible(full))
        if own:
            raise Refused(REWRITE, "没发：「%s」。规则不自己加再请他认。PRD、现行规则、同类页面有依据的，直接写并注明出处；没依据又必须定的，攒成一次用 --ask 给选项；不是必须的，从 PRD 里拿掉" % own.group(0))
        settle = ask and any(T.FINAL_OPT_RE.match(o) for o in options)
        again = settle and [k for k, v in self.st.read("asks").items() if v["req"] == req and any(T.FINAL_OPT_RE.match(o) for o in v.get("options") or [])]
        if settle and T.unfinished(text):
            raise Refused(REWRITE, "没发：还有没做完的（「%s」），先做完再请他定稿。定稿只请一次" % T.unfinished(text))
        still = [k for k in again or [] if k in self.open_asks(req) and k not in replace]
        if still:
            raise Refused(REWRITE, "没发：请他定稿的 %s 还开着。内容更新了就加 --replace %s 换掉旧的，不另发一张" % (still[0], still[0]))
        due = self.due(eta)
        if options and not 2 <= len(options) <= 5:
            raise Refused(REWRITE, "选项给 2 到 5 个，推荐的放第一个")
        if replace and not ask:
            raise Refused(FAIL, "--replace 要和 --ask 一起用；只收掉旧的，用 pm.py close Q8 --why 原因")
        self.closable(req, replace)
        if len(images) > self.cfg["say"]["max_images"]:
            raise Refused(REWRITE, "一张卡片最多带 %d 张图，只留要他看的那几处" % self.cfg["say"]["max_images"])
        images = self.images(images)
        waiting, job = self.unanswered(req), self.st.read("jobs").get(req)
        self.keep_word(full, waiting, job, ask or todo, due, final)
        if due and clock.fmt(self.cfg, due)[-5:] not in full:
            line = "\n\n%s 给结果。" % clock.fmt(self.cfg, due)
            text, full = text + line, full + line
        if not (waiting or ask or todo or due or final) and sum(x["req"] == req for x in self.st.tail("said", time.time() - 3600)) >= self.cfg["say"]["max_per_hour"]:
            raise Refused(FAIL, "一小时里说得太多了，攒成一条再说")
        aid, meta = "", {"req": req}
        if ask:
            with self.st.edit("asks") as d:
                aid = "Q%d" % (max([int(k[1:]) for k in d] or [0]) + 1)
                d[aid] = {"req": req, "text": text, "options": list(options), "at": time.time(), "state": "open", "images": images}
            meta["ask"] = aid
        first, _, rest = full.partition("\n")
        head = title or ("%s %s" % (NAMES.get(req, req), "要你定" if ask else "")).strip() or "需求池"
        foot = "\n\n回字母，或直接说你的想法。" if options else "\n\n引用这张卡片回。" if ask else ""
        done = []
        if req != "POOL" and self.board.say(req, full + foot):
            done.append("任务评论")
        if ask or todo or waiting or due or final or images or req == "POOL" or not done:
            body = "%s%s%s%s" % (T.bold(first), "\n" + rest if rest else "", "\n\n截图在这张卡片下面，%d 张。" % len(images) if images else "", foot)
            mid = self.card(head, body, color or ("orange" if ask or todo else "green" if final else "blue"), reply_to=(waiting or job or {}).get("reply_to"), urgent=(ask or todo) and not again, **meta)
            done.append("Send me")
            lost = self.pics(mid, images, **meta)
            if lost:
                done[-1] += "（图没贴上：%s。把图传到任务附件，不要重发这条）" % lost
        self.st.log("said", {"req": req, "text": full[:500], "ask": aid})
        if due or job and (final or ask or todo):
            self.owe(req, due, waiting or job or {}, job)
        if replace:
            self.close(req, replace, "换成了 %s" % aid, aid)
        if ask:
            self.board.wait(req, self.wait_text(req))
        elif req != "POOL":
            self.board.progress(req, T.visible(first), self.wait_text(req))
        return "已写到%s%s" % ("、".join(done), "，编号 %s" % aid if aid else "" if "任务评论" != "、".join(done) else "。只在看板上，他不会收到提醒；这条要他马上动手的话，加 --todo 再说一次")

    # ---- 答应了几点给结果：记着，不用他来问
    def due(self, eta):
        eta = (eta or "").strip()
        if not eta:
            return 0
        try:
            ts = clock.parse(self.cfg, eta)
        except ValueError:
            raise Refused(FAIL, "--eta 写成 21:50 或 2026-12-31 10:00")
        if ts <= time.time() or len(eta) <= 5 and ts - time.time() > 20 * 3600:     # 只写钟点、已经过了的会算成明天
            raise Refused(FAIL, "--eta %s 已经过了，写还能做到的时间；真是明天就把日期写上" % eta)
        return ts

    def keep_word(self, text, waiting, job, wants, due, final):
        """他交代的事没完，就得说几点给；他问进度，只答进度。"""
        if due and final:
            raise Refused(FAIL, "--eta 是还没做完，--done 是做完了，只写一个")
        if waiting and wants and len(waiting["text"]) < 60 and T.ASK_PROGRESS_RE.search(waiting["text"]):
            raise Refused(REWRITE, "没发：他在问进度（「%s」），先只答进度：做完了什么、还剩什么、几点好（--eta），做完了就 --done。要他定的，答完再单独问" % waiting["text"][:30])
        if wants or due or final:
            return
        if job:
            raise Refused(REWRITE, "没发：你答应过 %s 给他结果。做完了加 --done；没做完加 --eta 新的时间，写清做完几项、还剩几项、为什么变" % clock.fmt(self.cfg, job["due"]))
        m = waiting and T.PROMISE_RE.search(T.visible(text))
        if m:
            raise Refused(REWRITE, "没发：「%s」说明还没做完，加 --eta 写几点给结果，例如 --eta 21:50。你这边已经没有要做的了，加 --done" % m.group(0)[:24])

    def owe(self, req, due, src, job):
        """记下答应的时间；due = 0 就是还清了。"""
        with self.st.edit("jobs") as d:
            d.pop(req, None)
            if due:
                same = job and due <= job["due"] + 600      # 时间没怎么变：中途已经报过的不再催
                d[req] = {"due": due, "at": time.time(), "start": (job or {}).get("start") or time.time(), "text": (src.get("text") or "")[:200], "reply_to": src.get("reply_to"), "mid": same and job.get("mid") or 0}

    # ---- 收掉过时的选择题、草稿
    @staticmethod
    def box(k):
        return "drafts" if k[:1] == "D" else "asks"

    def closable(self, req, ids):
        """这几条能不能收：得是自己这个需求的，还在等的。"""
        for k in ids:
            v = self.st.read(self.box(k)).get(k)
            if not v or v["req"] != req:
                raise Refused(FAIL, "%s 不是 %s 的，不能收" % (k, req))
            if v["state"] != "open":
                raise Refused(FAIL, "%s 已经不在等了（%s），不用收" % (k, v["state"]))

    def close(self, req, ids, why, by=""):
        """收掉过时的，任务评论里留一行。by = 新的是哪条。→ 说明"""
        ids = [k.upper() for k in ids]
        self.closable(req, ids)
        done = []
        for k in ids:
            with self.st.edit(self.box(k)) as d:
                if d[k]["state"] == "open":                 # 他刚好点了头的不动
                    d[k].update(state="void", void=why, by=by, done=time.time())
                    done.append(k)
        if done:
            if req != "POOL":
                self.board.say(req, "%s 收掉了，不用再回：%s" % ("、".join(done), why))
            self.board.wait(req, self.wait_text(req))
        return "收掉了 %s" % "、".join(done) if done else "没有收：他刚刚回过了"

    def newer(self, k):
        """作废的那条，现在该看哪条；没有就是空的。"""
        seen = set()
        while k and k not in seen:
            seen.add(k)
            v = self.st.read(self.box(k)).get(k) or {}
            if v.get("state") != "void":
                return k if v.get("state") == "open" and len(seen) > 1 else ""
            k = v.get("by") or ""
        return ""

    def point_to(self, old, new, reply_to=None):
        """他回在作废的卡片上：把新的那条完整给他，直接回这张就行。"""
        v = self.st.read(self.box(new))[new]
        opts = "".join("\n%s. %s" % ("ABCDEFG"[i], o) for i, o in enumerate(v.get("options") or []))
        foot = "回「发」发出去，不发回「不发」。" if new[0] == "D" else "回字母，或直接说你的想法。"
        meta = {"req": v["req"], "draft" if new[0] == "D" else "ask": new}
        mid = self.card("%s %s 换成了 %s" % (v["req"], old, new), "**%s 作废了，请看这条 %s**\n%s%s\n\n%s" % (old, new, self.no_pics(v["text"]), opts, foot),
                        "orange", reply_to=reply_to, **meta)
        self.pics(mid, [tuple(x) for x in v.get("images") or []], **meta)
        return mid

    @staticmethod
    def no_pics(text):
        """卡片上放不了图，写成「图 1」，图在下面那条里。"""
        n = iter(range(1, 1000))
        return T.IMG_RE.sub(lambda m: "［图 %d　%s］" % (next(n), m[1]), text)

    def unanswered(self, req):
        """使用者最近说的、还没回的那条。"""
        said = self.st.tail("owner", time.time() - 24 * 3600)
        last = [x for x in said if x["req"] == req]
        if not last:
            return None
        return None if any(x["req"] == req for x in self.st.tail("said", last[-1]["ts"])) else last[-1]

    def open_asks(self, req=None):
        return {k: v for k, v in self.st.read("asks").items() if v["state"] == "open" and req in (None, v["req"])}

    def open_drafts(self, req, before=None):
        return [k for k, v in self.st.read("drafts").items() if v["state"] == "open" and v["req"] == req and (before is None or v["at"] <= before)]

    def wait_text(self, req):
        """看板上「等你定什么」：每件一句。"""
        ds = ["%s 要发出去的草稿：%s" % (k, T.visible(v["text"]).split("\n")[0][:40]) for k, v in self.st.read("drafts").items() if v["state"] == "open" and v["req"] == req]
        return "；".join(["%s %s" % (k, T.visible(v["text"]).split("\n")[0][:60]) for k, v in self.open_asks(req).items()] + ds)

    def waiting_reqs(self):
        d = {v["req"] for v in self.open_asks().values()}
        return d | {v["req"] for v in self.st.read("drafts").values() if v["state"] == "open"}

    def answer(self, req, text, ask=None):
        """使用者回了 → (给 agent 看的话, 他说的话)；只回字母的换成选项原文。"""
        asks = self.open_asks(req)
        aid = ask if ask in asks else (max(asks, key=lambda k: asks[k]["at"]) if asks and not ask else None)
        if not aid:
            return text, text
        a, m = asks[aid], re.match(r"^\s*([A-Ga-g]|[1-7])\s*(?:[,，。.、:：\s]+(.*))?$", text, re.S)
        got = text
        if m and a["options"]:
            i = "ABCDEFG".find(m.group(1).upper()) if m.group(1).isalpha() else int(m.group(1)) - 1
            if 0 <= i < len(a["options"]):
                got = "选 %s：%s%s" % ("ABCDEFG"[i], a["options"][i], "。另外说：" + m.group(2).strip() if m.group(2) else "")
        elif not ask and not a["options"]:
            pass
        elif not ask and not m:
            return text, text                           # 任务评论里随口一句，不当成答了那道选择题
        with self.st.edit("asks") as d:
            d[aid].update(state="done", answer=got, done=time.time())
        self.board.wait(req, self.wait_text(req))
        return "（回你的问题 %s「%s」）%s" % (aid, a["text"].split("\n")[0][:80], got), got

    # ================================ 发给同事
    def owner_said(self, req, quote):
        q = T.norm(quote)
        for x in self.st.tail("owner", time.time() - 12 * 3600):
            if x["req"] in (req, "POOL") and len(q) >= 4 and q in T.norm(x["text"]) and not NEG_RE.search(quote):
                return True
        return False

    def send(self, req, text, chat=None, user=None, reply_to=None, quote=None, owner_said=None, check=False, comment=None, replace=(), new=""):
        """先给使用者看（草稿），他回「发」才发。outreach.ask_all 关掉以后，有两种直接发：
        答案在本需求 PRD 里写明了（给出原文，这里去文档里核对）；使用者亲口让发的。"""
        text = T.AI_TAIL_RE.sub("", text.strip()).strip()
        if not (chat or user or reply_to or comment):
            raise Refused(FAIL, "没说发给谁：--chat 群、--user 人、--reply-to 哪条消息，或 --comment 哪条文档评论")
        if comment and (chat or user or reply_to):
            raise Refused(FAIL, "--comment 只回文档评论，不和 --chat、--user、--reply-to 一起用")
        if self.st.read("pause").get("all") or req in (self.st.read("pause").get("reqs") or []):
            raise Refused(PAUSED, "暂停着，没发")
        bad = T.problems(text, self.cfg["outreach"]["dm_max" if user else "group_max"])
        own = T.self_confirmed(text, self.me.get("name"))
        if own:
            bad.append("「%s」删掉：这条就是以他的名义发的，不用再说谁哪天确认。只留结论和 PRD 第几节、链接" % own)
        bad += T.result_extra(text)
        lacks = T.invite_lacks(text) if chat and not reply_to else []
        if lacks:
            bad.append("评审邀请少了%s。日程没建就先建（带 --vc），链接和时间放在同一条里，照 skills/FameexPM/stages/05-review.md「评审邀请」" % "、".join(lacks))
        if bad:
            raise Refused(REWRITE, "没发，先改：\n- " + "\n- ".join(bad))
        if any(k[:1] != "D" for k in replace):
            raise Refused(FAIL, "send 的 --replace 只写草稿编号，例如 D4")
        self.closable(req, replace)
        if not comment:
            self.images(T.IMG_RE.findall(text))
        if chat and not reply_to:
            self.one_go(req, chat, replace)
        before = self.repeated(req, reply_to, comment, replace, new)
        why = self._must_ask(req, text, quote, owner_said)
        if not why and not (reply_to or comment) and not owner_said and not self.on(req):
            raise Refused(HOURS, "现在不是工作时间，这个需求也没设成全天，主动找人等到上班。用 pm.py wake 约到那时再发；回复别人的不受限")
        if not why and self.cfg["outreach"]["ask_all"]:
            why = "以你名义发给同事的，都先给你看。" + ("依据：你说过「%s」" % owner_said[:80] if owner_said else "PRD 原文核对过：「%s」" % quote[:80])
        if why and before:
            why = "%s\n%s" % (before, why)
        if [m for m in self.st.read("queue").values() if m["req"] == req and m["state"] == "queued" and m["kind"] in ("owner", "colleague")]:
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
            did = self.draft(d, why)
            if replace:
                self.close(req, replace, "换成了 %s" % did, did)
            raise Refused(DRAFTED, "已经挂成草稿 %s 等产品点头（%s）。不用再发，他回了会告诉你%s" % (did, why, "。卡片下面的图没贴上，把图传到任务附件" if self.st.read("drafts")[did].get("lost") else ""))
        mid = self._out(d)
        if replace:
            self.close(req, replace, "新的一版已经直接发出")
        return "已发出（%s）" % mid

    def refuse(self, req, kind, reply_to, at):
        """跟产品无关的问题：用固定的话拒绝。同一个人同一类一天只回一次，再问就不接话。"""
        c, key = self.cfg["refuse"], "%s|%s" % (at, kind)
        auto = c["auto"] and not self.cfg["outreach"]["ask_all"]
        if self.st.read("pause").get("all") or req in (self.st.read("pause").get("reqs") or []):
            raise Refused(PAUSED, "暂停着，没发")
        if any(x["key"] == key and x["did"] != "再问，没回" for x in self.st.tail("refused", time.time() - 86400)):
            self.st.log("refused", {"req": req, "kind": kind, "key": key, "did": "再问，没回"})
            return "今天已经这样回过他一次，这次不用回，也不用告诉产品"
        d = {"req": req, "text": '<at user_id="%s"></at> %s' % (at, c[kind].replace("{owner}", self.me["name"])), "chat": None, "user": None, "reply_to": reply_to}
        if auto:
            self._out(d)
        else:
            did = self.draft(d, "以你名义发给同事的，都先给你看" if self.cfg["outreach"]["ask_all"] else "拒绝的话还没设成自动发")
        self.st.log("refused", {"req": req, "kind": kind, "key": key, "did": "直接回了" if auto else "挂成草稿 " + did})
        return "已拒绝，不用再说什么" if auto else "已经挂成草稿 %s 等产品点头，不用再发" % did

    def one_go(self, req, chat, replace):
        """主动发到同一个群的，还有一份在等点头：合成一份，不让他点两次。"""
        same = [k for k, v in self.st.read("drafts").items() if v["state"] == "open" and v["req"] == req and v.get("chat") == chat and not v.get("reply_to") and k not in replace]
        if same:
            raise Refused(REWRITE, "没发：发到同一个群的草稿 %s 还在等他点头。两份的内容合成一份，加 --replace %s，让他只回一次「发」" % ("、".join(same), " ".join(same)))

    def repeated(self, req, reply_to, comment, replace, new):
        """同一件事不让使用者点两次头：这个话题发过了，再发要说清新增了什么。→ 写在草稿卡片上的一句；没发过是空的。"""
        if not (reply_to or comment):
            return ""
        same = [k for k, v in self.st.read("drafts").items() if v["state"] == "open" and v["req"] == req and k not in replace
                and (v.get("comment") == comment if comment else v.get("reply_to") == reply_to)]
        if same:
            raise Refused(REWRITE, "没发：回同一条的草稿 %s 还在等他点头。要换一版加 --replace %s，内容没变就别再挂" % (same[0], same[0]))
        past = [x for x in self.st.tail("outbox", time.time() - self.cfg["outreach"]["repeat_days"] * 86400) if x.get("comment" if comment else "reply_to")]
        if comment:
            hit = [x for x in past if x["comment"] == comment]
        elif past:
            mids = list(dict.fromkeys([reply_to] + [x["reply_to"] for x in past]))
            try:
                where = self.lark.topics(mids)
            except AuthError:
                raise
            except LarkError:                               # 查不到话题，至少比对是不是同一条
                where = {m: m for m in mids}
            hit = [x for x in past if where[x["reply_to"]] == where[reply_to]]
        else:
            hit = []
        if not hit:
            return ""
        at = clock.fmt(self.cfg, hit[-1]["ts"])
        new = (new or "").strip()
        if len(T.norm(new)) < 4 or T.NOT_NEW_RE.fullmatch(new):
            raise Refused(REWRITE, "没发：这个话题 %s 已经回过了（「%s」）。结论没变就不用再发，「PRD 补好了」「附上截图」不算新内容，记进笔记就行。对方又问了新问题、或者结论变了，加 --new \"新增了什么\"" % (
                at, T.visible(T.IMG_RE.sub("", hit[-1]["text"])).strip().split("\n")[0][:40]))
        return "这个话题 %s 已经回过一条，这次新增：%s" % (at, new[:80])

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
            shots = [] if d.get("comment") else self.images(T.IMG_RE.findall(d["text"]))
            box[did] = dict(d, state="open", at=time.time(), why=why, images=shots)
        body = "**要发给%s的，回「发」就发出去**\n%s\n\n为什么先问你：%s\n不发回「不发」，要改就直接说怎么改。" % (
            "同事" if d["user"] else "文档评论" if d.get("comment") else "群里", self.no_pics(d["text"]), why)
        mid = self.card("%s 待你确认 %s" % (d["req"], did), body, "orange", urgent=True, req=d["req"], draft=did)
        lost = self.pics(mid, shots, req=d["req"], draft=did)
        self.board.say(d["req"], "待你确认 %s：\n%s\n\n回「发 %s」发出去，回「不发 %s」作废。" % (did, self.no_pics(d["text"]), did, did))
        with self.st.edit("drafts") as box:
            box[did].update(card=mid, lost=lost)
        self.board.wait(d["req"], self.wait_text(d["req"]))
        return did

    def unclear(self, did, text):
        """在草稿上只回了一个看不懂的字：不是发、不是不发，也说不上要改什么。"""
        t = text.strip()
        return (self.st.read("drafts").get(did) or {}).get("state") == "open" and not YES_RE.match(t) and not NO_RE.match(t) and (len(T.norm(t)) <= 1 or t.upper() == did)

    def said_after(self, did, text):
        """草稿已经有结果了，他又在那张卡片上说了别的 → 给 agent 的一句前言；只是再回一次发 / 不发的是空的。"""
        d, t = self.st.read("drafts").get(did) or {}, text.strip()
        if not d or d["state"] == "open" or YES_RE.match(t) or NO_RE.match(t):
            return ""
        now = {"sent": "已经发出，不要重发", "sending": "正在发，不要重发", "unsure": "说不准发出去没有，先去看", "cancelled": "他说过不发", "expired": "过期没发", "revise": "正在改"}.get(d["state"], "已经收掉")
        return "（回在草稿 %s 上，那份%s。这句是新说的，照它办，要发的另挂一份）" % (did, now)

    def settle_draft(self, did, text):
        """使用者对草稿说的话 → 给 agent 的一句；None = 不是发 / 不发，当修改意见转。"""
        d = self.st.read("drafts").get(did)
        if not d or d["state"] != "open":
            return "草稿 %s 已经处理过了（%s），这次没有发" % (did, (d or {}).get("void") or (d or {}).get("state", "没有这条"))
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

    def chat_type(self, chat):
        t = (self.st.read("chats").get(chat) or {}).get("type") or self.st.read("chat_types").get(chat)
        if not t:
            try:
                t = "p2p" if str(self.lark.read("im", "chat", chat).get("typeName") or "").upper() == "P2P" else "group"
            except LarkError:
                return "group"
            with self.st.edit("chat_types") as d:
                d[chat] = t
        return t

    def in_group(self, mid):
        """回的是群里的消息，就要回进话题；私聊照常引用。查不到当成群。"""
        if not mid:
            return False
        try:
            return self.chat_type(self.lark.chat_of(mid)) != "p2p"
        except AuthError:
            raise
        except LarkError:
            return True

    def _out(self, d):
        key = hashlib.sha1(("%s|%s|%s|%s" % (d["req"], d.get("chat") or d.get("user"), d.get("reply_to") or d.get("comment"), d["text"])).encode()).hexdigest()[:24]
        if d.get("comment"):
            rid = self.lark.reply_comment(d["doc"], d["comment"], "%s\n（%s）" % (d["text"], self.sig))
            self.st.log("outbox", dict(d, mid=rid))
            return rid
        text = T.IMG_RE.sub(lambda m: "![%s](<%s>)" % (m[1], self.find(m[2]) or m[2]), d["text"])      # 草稿由网关代发，目录和写的时候不一样
        mid, chat = self.lark.send("%s\n（%s）" % (text, self.sig), d.get("chat"), d.get("user"), d.get("reply_to"), key, thread=self.in_group(d.get("reply_to")))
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
