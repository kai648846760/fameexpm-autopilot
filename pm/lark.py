"""飞书：只经过 user-lark-cli，以使用者本人的身份。读可以重试；写只做一次，说不准成没成功就报 Uncertain，不重写。"""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import time


class LarkError(Exception):
    pass


class AuthError(LarkError):
    pass


class Uncertain(LarkError):
    """写没写进去不知道：先去看一眼，别直接重来。"""


AUTH_RE = re.compile(r"not logged in|session invalid|IDENTITY_CHANGED|login expired|cookie (?:is )?(?:invalid|expired)|auth login|登录(?:态)?(?:已)?(?:失效|过期)|未登录", re.I)
RETRY_RE = re.compile(r"\b429\b|rate.?limit|too many|timed? ?out|ECONN|ENOTFOUND|socket|network|fetch failed|HTTP 5\d\d", re.I)
UNSURE_RE = re.compile(r"WRITE_UNCERTAIN|outcome unknown|写入结果不确定|timed? ?out|socket|ECONNRESET", re.I)


class Lark:
    def __init__(self, binary="user-lark-cli", timeout=60):
        self.bin, self.timeout = binary, timeout

    def _exec(self, args, stdin=None, timeout=None):
        return subprocess.run([self.bin, "--format", "compact"] + [str(a) for a in args], input=stdin,
                              capture_output=True, text=True, timeout=timeout or self.timeout)

    def _parse(self, p):
        try:
            return json.loads(p.stdout)
        except ValueError:
            return p.stdout

    def read(self, *args, timeout=None):
        err = ""
        for i, wait in enumerate((3, 8, 0)):
            try:
                p = self._exec(args, timeout=timeout)
            except subprocess.TimeoutExpired:
                err = "超时"
            except FileNotFoundError:
                raise LarkError("找不到 %s，先装 user-lark-cli" % self.bin)
            else:
                if p.returncode == 0:
                    return self._parse(p)
                err = (p.stderr or p.stdout).strip()[-400:]
                if AUTH_RE.search(err):
                    raise AuthError(err)
                if not RETRY_RE.search(err):
                    break
            if wait:
                time.sleep(wait)
        raise LarkError("%s：%s" % (" ".join(map(str, args[:2])), err))

    def write(self, *args, stdin=None, timeout=None):
        what = " ".join(map(str, args[:2]))
        try:
            p = self._exec(args, stdin=stdin, timeout=timeout)
        except subprocess.TimeoutExpired:
            raise Uncertain("%s 超时，不知道写进去没有" % what)
        except FileNotFoundError:
            raise LarkError("找不到 %s" % self.bin)
        if p.returncode == 0:
            return self._parse(p)
        err = (p.stderr or p.stdout).strip()[-400:]
        if AUTH_RE.search(err):
            raise AuthError(err)
        raise (Uncertain if UNSURE_RE.search(err) else LarkError)("%s：%s" % (what, err))

    # ---- 身份
    def whoami(self):
        return self.read("auth", "whoami")

    def profile(self):
        return self.read("contact", "get-user", "me")

    # ---- 消息
    def self_chat(self):
        d = self.read("im", "self")
        return str(d.get("chatId") or d.get("id") or (d.get("chat") or {}).get("id"))

    def messages(self, chat, limit=30, since=None):
        a = ["im", "messages", chat, str(limit)]
        if since:
            a += ["--since", str(int(since)), "--order", "desc"]
        return self.read(*a).get("messages") or []

    def search(self, since, chats=None, limit=500):
        """这个时间以后的消息，话题里的回复也有（按会话读历史读不到）。不写 chats = 只找 @ 我的。→ (消息, 是不是没读完)"""
        a = ["im", "search"] + (["--chat", ",".join(chats)] if chats else ["--at-me"])
        d = self.read(*a, "--since", str(int(since)), "--limit", str(limit), "--no-reactions")
        return [r["message"] for r in d.get("results") or [] if r.get("message")], bool(d.get("hasMore"))

    def doc_comments(self, doc):
        """→ [{id, cid, at, fromId, author, text, quote}]，已解决的、删掉的不算。"""
        d = self.read("docs", "comments", doc, "--json")
        return [{"id": str(r["id"]), "cid": str(c["id"]), "at": r["createTimestamp"], "fromId": str(r["userId"]), "author": r.get("author") or "", "text": r.get("text") or "",
                 "quote": (c.get("quote") or "")[:200]} for c in d.get("comments") or [] if not c.get("finished") for r in c.get("commentList") or [] if not r.get("deleted")]

    def card(self, title, body, color="blue", note="", reply_to=None, key=None):
        """发卡片给使用者自己。reply_to = 接在哪条下面。"""
        spec = {"title": title[:120], "template": color, "elements": (body if isinstance(body, list) else [body]) + ([{"tag": "note", "content": note}] if note else [])}
        js = json.dumps(spec, ensure_ascii=False)
        if reply_to:
            a = ["im", "reply", reply_to, "--content", "-", "--msg-type", "interactive"]
            if key:
                a += ["--idempotency-key", key]
        else:
            a = ["im", "card-json", "self", "-"]
        return str(self.write(*a, stdin=js)["messageId"])

    def urgent(self, mid, uid):
        return self.write("im", "urgent", mid, uid, "--yes")

    def react(self, mid, emoji):
        return self.write("im", "react", mid, emoji)

    def unreact(self, mid, emoji):
        return self.write("im", "unreact", mid, emoji)

    def chat_of(self, mid):
        """这条消息在哪个对话里。"""
        got = self.read("im", "msg", "--message-ids", mid, "--no-reactions").get("messages") or [{}]
        return str(got[0].get("chatId") or "")

    def topics(self, mids):
        """{消息: 它所在的话题}；不在话题里的就是它自己。"""
        got = self.read("im", "msg", "--message-ids", ",".join(mids), "--no-reactions").get("messages") or []
        d = {str(m["id"]): str(m.get("threadId") or m["id"]) for m in got}
        return {m: d.get(m, m) for m in mids}

    def send(self, text, chat=None, user=None, reply_to=None, key=None, thread=False):
        """thread：回进那条消息的话题里。不加的话，回话题的第一条会变成主聊天里的引用。"""
        if reply_to:
            a = ["im", "reply", reply_to, "--markdown", "-"] + (["--in-thread"] if thread else [])
        elif user:
            a = ["im", "send", "--user", user, "--markdown", "-"]
        else:
            a = ["im", "send", chat, "--markdown", "-"]
        if key:
            a += ["--idempotency-key", key]
        d = self.write(*a, stdin=text)
        return str(d["messageId"]), str(d.get("chatId") or chat or "")

    def groups(self, keyword):
        return [g for g in self.read("group", "search", keyword).get("groups") or []
                if "joined" in (g.get("sources") or []) and not g.get("dissolved")]

    # ---- 多维表格
    def rows(self, base, table, flt, select, limit=3000):
        """→ [{record_id, 字段名: 值}]。走 ndjson 文件：普通输出里链接只剩显示文字，拿不到需求文档的网址。"""
        with tempfile.TemporaryDirectory(prefix="fpm-") as d:
            out = os.path.join(d, "r.ndjson")
            self.read("base", "records", base, "--table", table, "--limit", str(limit), "--filter", flt,
                      "--select", ",".join(select), "--output", out, "--overwrite", timeout=120)
            with open(out, encoding="utf-8") as f:
                return [json.loads(x) for x in f if x.strip()]

    def row_update(self, base, table, rid, fields):
        return self.write("base", "update", base, "--table", table, "--record", rid, "--fields", json.dumps(fields, ensure_ascii=False))

    # ---- 文档、知识库
    def doc(self, token):
        d = self.read("docs", "read", token, timeout=90)
        return d if isinstance(d, str) else json.dumps(d, ensure_ascii=False)

    def reply_comment(self, doc, cid, text):
        """回文档评论（通知对方）。→ 回复 ID"""
        d = self.write("drive", "reply-add", doc, cid, "--notify", "--content", "-", stdin=json.dumps([{"type": "text", "text": text}], ensure_ascii=False))
        return str(d["replyId"])

    # ---- 任务
    def comments(self, guid, limit=30):
        return self.read("task", "comments", guid, "--limit", str(limit)).get("comments") or []

    def comment(self, guid, text):
        return str(self.write("task", "comment", "--task-id", guid, "--content", text)["id"])
