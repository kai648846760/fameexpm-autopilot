#!/usr/bin/env python3
"""离线自检：假飞书、假 Paseo，不联网、不发消息。用法：python3 -I -B tests/run.py [用例名里的字]"""
import datetime
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
TMP = tempfile.TemporaryDirectory(prefix="fpm-test-")
os.environ["FPM_STATE"], os.environ["FPM_LOCAL"] = os.path.join(TMP.name, "s"), os.path.join(TMP.name, "none.json")

from pm import board, clock, data, device, gateway, kb, pool, prompt, queue, review, route, settings, update  # noqa: E402
from pm import text as T  # noqa: E402
from pm.agents import AgentError, Agents, PaseoDown  # noqa: E402
from pm.gateway import BYPASS_RE, Gateway, bypass  # noqa: E402
from pm.lark import AUTH_RE, UNSURE_RE, AuthError, LarkError, Uncertain  # noqa: E402
from pm.store import Store  # noqa: E402
from pm.talk import Refused  # noqa: E402

ME, BOB, SELF, GROUP = "7000000000000000001", "7000000000000000002", "900", "901"
PRD = "# 3.2 开仓\n旧仓位按老算法计算，**直到平仓为止**，不受新规则影响。\n"
NOON = datetime.datetime(2026, 12, 29, 12, 0)       # 周二


class FakeLark:
    def __init__(self):
        self.n, self.cards, self.sent, self.urgents, self.reacts, self.tasks = 1000, [], [], [], [], {}
        self.coms, self.updates, self.msgs, self.fail, self.fields = {}, [], {}, {}, {}
        self.who = {"id": ME, "name": "甲", "cookieValid": True}
        self.pool = [self.row("PR-01001", "旧仓位", "研发中"), self.row("PR-01002", "新需求", "待调研"), self.row("PR-01003", "做完的", "已上线")]

    @staticmethod
    def row(req, name, status, owner=ME, doc=True):
        return {"record_id": "rec" + req, "需求ID": req, "需求名称*": name, "需求状态*": [status], "产品负责人*": [{"id": owner, "name": "x"}],
                "需求描述/文档": "[文档](https://x.larksuite.com/docx/Doc%s)" % (req.replace("-", "") + "A" * 20) if doc else "口头说的"}

    def _id(self):
        self.n += 1
        return str(self.n)

    def _chk(self, k):
        if self.fail.get(k):
            raise self.fail[k]

    def whoami(self): self._chk("whoami"); return self.who
    def profile(self): return {"departments": [{"name": "测试组"}]}
    def self_chat(self): return SELF
    def doc(self, t): self._chk("doc"); return PRD
    def groups(self, k): return [{"chatId": GROUP, "name": "PR-01001 旧仓位 需求群"}] if k == "PR-01001" else []
    def messages(self, chat, limit=30, since=None): return [m for m in self.msgs.get(chat, []) if m["createTime"] >= (since or 0)]

    def search(self, since, chats=None, limit=500):
        self._chk("search"); self.since = since
        return [m for m in getattr(self, "found", []) if m["createTime"] >= since and (not chats or m["chatId"] in chats)], False

    def doc_comments(self, doc): self._chk("doc_comments"); return list(getattr(self, "notes", []))

    def card(self, title, body, color="blue", note="", reply_to=None, key=None):
        self._chk("card")
        self.cards.append({"id": self._id(), "title": title, "body": body, "color": color, "reply_to": reply_to})
        return self.cards[-1]["id"]

    def urgent(self, mid, uid): self._chk("urgent"); self.urgents.append(mid)
    def react(self, mid, e): self.reacts.append(mid)

    def chat_of(self, mid): self._chk("chat_of"); return "77" if mid == "p2p-msg" else GROUP

    def topics(self, mids): self._chk("topics"); return {m: getattr(self, "threads", {}).get(m, m) for m in mids}

    def send(self, text, chat=None, user=None, reply_to=None, key=None, thread=False):
        self._chk("send")
        self.sent.append({"text": text, "chat": chat, "user": user, "reply_to": reply_to, "thread": thread})
        return self._id(), chat or "p2p-%s" % user

    def rows(self, base, table, flt, select, limit=3000):
        self._chk("rows")
        if "项目ID" in select:
            return [{"项目ID": "PR-01001", "上线时间": "2027-01-10 00:00", "风险项": ["高风险"], "服务端成员": [{"id": "3", "name": "丙"}], "测试执行人": [{"id": "4", "name": "丁"}]}] if "PR-01001" in flt else []
        m = re.match(r"需求ID is (\S+)", flt)
        return [r for r in self.pool if (r["需求ID"] == m.group(1) if m else r["产品负责人*"][0]["id"] in flt)]

    def reply_comment(self, doc, cid, text): self._chk("send"); self.sent.append({"doc": doc, "comment": cid, "text": text}); return self._id()

    def row_update(self, base, table, rid, fields):
        r = next(r for r in self.pool if r["record_id"] == rid)
        r.update({k: [v] if k == pool.STATUS else v for k, v in fields.items()})

    def comments(self, guid, limit=30): return self.coms.get(guid, [])

    def comment(self, guid, text):
        c = {"id": self._id(), "creatorId": ME, "text": text, "createMilliTime": int(time.time() * 1000)}
        self.coms.setdefault(guid, []).append(c)
        return c["id"]

    def read(self, *a, **k):
        if a[:2] in (("task", "tasklists"), ("task", "sections"), ("task", "fields")):
            return {"items": []}
        if a[:2] == ("task", "get"):
            return {"customFields": self.fields.get(a[2], [])}
        if a[:2] == ("im", "messages"):
            return {"messages": [{"id": "1", "fromId": BOB, "fromName": "乙", "text": "前面的话", "createTime": 1}], "chat": {"name": "需求群"}}
        if a[:2] == ("im", "chat"):
            return {"typeName": "P2P" if str(a[2]).startswith("p2p") else "GROUP"}
        raise LarkError("没有假数据 %s" % (a,))

    def write(self, *a, **k):
        self._chk("task")
        if a[:2] == ("task", "create"):
            g = "T" + self._id()
            self.tasks[g] = a[2]
            return {"guid": g}
        if a[:2] in (("task", "tasklist-create"), ("task", "section-create")):
            return {"guid": "G" + self._id()}
        if a[:2] == ("task", "field-create"):
            return {"key": "F" + self._id()}
        self.updates.append(a)
        return {}


class FakeAgents:
    def __init__(self):
        self.live, self.got, self.down, self.lose, self.failing, self.cmds, self.stopped = {}, [], False, False, False, {}, []

    def all(self):
        if self.down:
            raise PaseoDown("连不上")
        return {k: dict(v) for k, v in self.live.items()}

    def create(self, req, title, p):
        if self.lose:
            raise AgentError("没建成")
        self.live[req] = {"id": "a-" + req, "status": "idle"}
        self.got.append((req, p))
        return "a-" + req

    def send(self, aid, text):
        if not self.lose:
            self.got.append((aid[2:], text))

    def state_of(self, aid, token):
        if not any(token in t for r, t in self.got if r == aid[2:]):
            return "missing"
        return "failed" if self.failing else "ok"

    def confirm(self, aid, token, sec=8): return self.state_of(aid, token)
    def reload(self, aid): pass
    def stop(self, aid): self.stopped.append(aid)
    def archive(self, aid):
        self.live.pop(aid[2:], None)
        self.archived = getattr(self, "archived", []) + [aid]
    def commands(self, aid): return self.cmds.get(aid, [])


def world(status=None, **cfg):
    """一个装好、开了工、看板建好的网关；时间固定在工作时间。"""
    Store().root and [os.unlink(os.path.join(Store().root, f)) for f in os.listdir(Store().root) if os.path.isfile(os.path.join(Store().root, f))]
    clock.now = lambda c: NOON.replace(tzinfo=clock.tz(c))
    lk, ag = FakeLark(), FakeAgents()
    c = settings.merge(settings.merge(settings.load(), {"outreach": {"ask_all": False}}), cfg)     # 直接发的那几条规则也要测；默认的见 t_ask_all
    g = Gateway(c, lk, ag, Store())
    g.start()
    with g.st.edit("identity") as d:
        d["installed"] = 1
    g.find_groups()
    g.sync_board()
    return g, lk, ag


def msg(text, chat=SELF, frm=ME, mid=None, parent=None, typ="TEXT", at=(), t=None):
    msg.n = getattr(msg, "n", 50000) + 1
    return {"type": "im.message.receive_v1", "messageId": mid or str(msg.n), "chatId": chat, "fromId": frm, "msgType": typ, "text": text,
            "createTime": t or time.time(), "parentId": parent, "rootId": parent, "atUserIds": list(at)}


def refused(code, f, *a, **k):
    try:
        got = f(*a, **k)
    except Refused as e:
        assert e.code == code, "退出码 %s：%s" % (e.code, e)
        return str(e)
    raise AssertionError("没拦住：%s" % got)


# ================================ 认人、需求池
def t_start_recognizes_owner():
    g, lk, ag = world()
    assert set(g.reqs) == {"PR-01001"}, g.reqs                      # 待调研、装之前就上线的不跟
    assert len(lk.cards) == 1 and "1 个" in lk.cards[0]["body"] and g.sig == "甲 AI"
    assert not ag.got                                               # 存量不全叫起来
    g.scan_pool()
    assert len(lk.cards) == 1


def t_not_product_told_once():
    g, lk, ag = world()
    with g.st.edit("identity") as d:
        d.pop("welcomed")
    lk.pool = []
    g.scan_pool(); g.scan_pool()
    assert sum("没认出" in c["title"] for c in lk.cards) == 1


def t_account_switch_stops():
    g, lk, ag = world()
    lk.who = {"id": BOB, "name": "乙", "cookieValid": True}
    try:
        g.start()
    except LarkError as e:
        assert "reset-identity" in str(e)
    else:
        raise AssertionError("换了账号还在用")
    lk.who = {"id": ME, "name": "甲", "cookieValid": True}
    g.start()
    assert g.st.read("identity")["installed"] == 1


def t_stage_change_wakes():
    g, lk, ag = world()
    lk.pool[0][pool.STATUS] = ["PRE测试中"]
    g.scan_pool(); g.scan_pool(); g.pump.run()
    assert len(ag.got) == 1 and "第 8 步" in ag.got[0][1] and "{{" not in ag.got[0][1]


def t_new_backlog_goes_to_pool_agent():
    g, lk, ag = world()
    lk.pool.append(lk.row("PR-01009", "刚提的", "待调研"))
    g.scan_pool(); g.pump.run()
    assert [r for r, _ in ag.got] == ["POOL"] and "PR-01009" in ag.got[0][1]


def t_online_keeps_reviewing():
    g, lk, ag = world()
    lk.pool[0][pool.STATUS] = ["已上线"]
    g.scan_pool()
    w = g.st.read("wakes")
    assert len(w) == 2 and "PR-01001" in g.reqs
    g.scan_pool()
    assert "PR-01001" in g.reqs and len(g.st.read("wakes")) == 2
    with g.st.edit("pool") as d:
        d["PR-01001"]["done_at"] = time.time() - 40 * 86400
    g.scan_pool()
    assert "PR-01001" not in g.reqs
    with g.st.edit("wakes") as d:
        for v in d.values():
            v["at"] = 1
    g.wakes(); g.pump.run()
    assert any("满 7 天" in t for _, t in ag.got) and not g.st.read("wakes")


def t_pool_write_guards():
    g, lk, ag = world()
    for req, field, value in (("PR-01001", "需求优先级*", "P0"), ("PR-09999", "备注", "x")):
        try:
            pool.update(lk, g.cfg, g.me, req, field, value)
        except LarkError:
            continue
        raise AssertionError("没拦住 %s" % field)
    lk.pool.append(lk.row("PR-01005", "别人的", "研发中", BOB))
    try:
        pool.update(lk, g.cfg, g.me, "PR-01005", "备注", "x")
    except LarkError as e:
        assert "负责人" in str(e)
    else:
        raise AssertionError("改了别人的行")
    pool.update(lk, g.cfg, g.me, "PR-01001", pool.STATUS, "待测试")


# ================================ Send me
def t_self_chat_only_hash_or_reply():
    g, lk, ag = world()
    g.event(msg("随手记一下 PR-01001")); g.event(msg("[卡片]", typ="CARD")); g.event(msg("回复别的", parent="77"))
    assert not lk.reacts and not g.st.read("queue")
    g.event(msg("#PR-01001 旧仓位也要改"))
    g.pump.run()
    assert len(lk.reacts) == 1 and ag.got[0][0] == "PR-01001" and "产品本人说" in ag.got[0][1]


def t_hash_without_req_goes_to_pool():
    g, lk, ag = world()
    g.event(msg("#想做一个提醒功能"))
    g.pump.run()
    assert ag.got[0][0] == "POOL"


def t_ask_and_letter():
    g, lk, ag = world()
    g.talk.say("PR-01001", "旧仓位要不要换算法？", ask=True, options=["不换（推荐）", "全换"])
    c = lk.cards[-1]
    assert c["id"] in lk.urgents and "A. 不换" in c["body"] and "甲 AI" in str(lk.coms)
    assert "PR-01001" in g.talk.waiting_reqs()
    g.event(msg("b，周三起", parent=c["id"]))
    g.pump.run()
    assert "已发出" in g.talk.send("PR-01001", "全部换成新算法。", reply_to="5", owner_said="选 B：全换")
    refused(5, g.talk.say, "PR-01001", "换不换？\nA. 换", ask=True, options=["换", "不换"])
    g.talk.say("PR-01001", "按哪个级别？", ask=True, options=["A 一级", "B. 二级", "API 级别"])
    assert "\nA. 一级\nB. 二级\nC. API 级别" in lk.cards[-1]["body"]
    g.event(msg("c", parent=lk.cards[-1]["id"])); g.pump.run()
    assert g.talk.owner_said("PR-01001", "选 C：API 级别")
    assert "选 B：全换。另外说：周三起" in ag.got[0][1] and not g.talk.waiting_reqs()


def t_same_message_once():
    g, lk, ag = world()
    m = msg("#PR-01001 改一下")
    g.event(m); g.event(m)
    assert len(g.st.read("queue")) == 1
    m, n = msg("#状态"), len(lk.cards)
    g.event(m); g.event(m)
    assert len(lk.cards) == n + 1


def t_unreadable_prd_is_draft():
    g, lk, ag = world()
    lk.fail["doc"] = LarkError("is a sheet")
    refused(7, g.talk.send, "PR-01001", "旧仓位按老算法。", reply_to="5", quote="旧仓位按老算法计算，直到平仓为止")


def t_commands():
    g, lk, ag = world()
    g.event(msg("#状态")); assert "在跟 1 个" in lk.cards[-1]["body"]
    g.event(msg("#开始 PR-01002")); g.scan_pool(); assert "PR-01002" in g.reqs and len(g.st.read("queue")) == 1
    lk.pool.append(lk.row("PR-01010", "别人的", "研发中", BOB)); g.event(msg("#开始 PR-01010")); g.scan_pool(); assert len(g.st.read("queue")) == 2
    g.event(msg("#结束 PR-01010"))
    with g.st.edit("queue") as q:
        [q.pop(k) for k in list(q) if q[k]["req"] == "PR-01010"]
    g.event(msg("#结束PR-01001")); g.scan_pool(); assert "PR-01001" not in g.reqs
    g.event(msg("#停")); assert g.st.read("pause")["all"]
    g.tick(); assert not ag.got
    g.event(msg("#全部继续")); g.pump.run(); assert [r for r, _ in ag.got] == ["PR-01002"]
    g.event(msg("#暂停 PR-01002")); assert ag.stopped
    g.event(msg("#开始 PR-08888")); assert "没找到" in lk.cards[-1]["title"]
    n = len(g.st.read("queue"))
    g.event(msg("#发布说明帮我写一下")); assert len(g.st.read("queue")) == n + 1      # 「发」开头的普通话不是指令


# ================================ 任务评论
def t_comment_is_owner():
    g, lk, ag = world()
    guid = g.st.read("board")["tasks"]["PR-01001"]["guid"]
    g.talk.say("PR-01001", "看完了，没有缺口")
    lk.coms[guid].append({"id": "c1", "creatorId": ME, "text": "精度写错了，是 4 位", "createMilliTime": int(time.time() * 1000) + 5})
    lk.coms[guid].append({"id": "c2", "creatorId": BOB, "text": "路过", "createMilliTime": int(time.time() * 1000) + 6})
    g.poll_comments()
    with g.st.edit("polls") as p:
        p.clear()
    g.poll_comments(); g.pump.run()
    assert len(ag.got) == 1 and "精度写错了" in ag.got[0][1]


def t_board_no_rewrites():
    g, lk, ag = world()
    n = len(lk.updates)
    g.sync_board()
    assert len(lk.tasks) == 1 and len(lk.updates) == n
    lk.pool[0][pool.STATUS] = ["已上线"]
    g.scan_pool(); g.sync_board()
    last = lambda: g.st.read("board")["tasks"]["PR-01001"]["last"]                # noqa: E731
    assert last()["group"] == "验收和上线" and last()["状态"] == "已上线"              # 刚上线还要生产验收，不能收起来
    with g.st.edit("pool") as d:
        d["PR-01001"]["done_at"] = time.time() - 8 * 86400
    g.sync_board()
    assert last()["group"] == "上线后回看" and not any(a[1] == "complete" for a in lk.updates)
    with g.st.edit("pool") as d:
        d["PR-01001"]["done_at"] = time.time() - 40 * 86400
    g.scan_pool(); g.sync_board()
    assert last()["group"] == "已完成" and any(a[1] == "complete" for a in lk.updates)


def t_board_skips_old_done():
    """装之前就上线了的，扫多少次都不上看板；旧版记错的，重启后收进已完成。"""
    g, lk, ag = world()
    lk.pool.append(lk.row("PR-03001", "早就上线了", "已上线"))
    with g.st.edit("pool") as d:
        d["PR-03001"] = {"status": "已上线", "doc": ""}
    for _ in range(3):
        g.scan_pool(); g.sync_board()
    assert "PR-03001" not in g.reqs and len(lk.tasks) == 1 and "done_at" not in g.st.read("pool")["PR-03001"]
    with g.st.edit("pool") as d:
        d["PR-03001"]["done_at"] = g.st.read("identity")["welcomed"] + 300
    g.scan_pool(); g.sync_board()
    assert len(lk.tasks) == 2                                                     # 旧版的样子
    g.start(); g.sync_board()
    last = lambda r: g.st.read("board")["tasks"][r]["last"]["group"]              # noqa: E731
    assert last("PR-03001") == "已完成" and last("PR-01001") == "研发和测试" and any(a[1] == "complete" for a in lk.updates)


def t_board_waiting():
    g, lk, ag = world()
    last = lambda: g.st.read("board")["tasks"]["PR-01001"]["last"]                # noqa: E731
    assert last()["group"] == "研发和测试" and last()["研发"] == "3" and last()["测试"] == "4" and "风险：高风险" in last()["desc"] and last()["工作时段"] == "工作时间"
    g.talk.say("PR-01001", "PRD 3.2 补好了。\n第二行")
    assert last()["最新进度"].endswith(" PRD 3.2 补好了。")
    g.talk.say("PR-01001", "旧仓位怎么算？", ask=True, options=["按老的", "按新的"])
    assert last()["group"] == "等你定" and last()["最新进度"].startswith("等你定：Q1 旧仓位怎么算")
    g.sync_board()
    assert last()["group"] == "等你定" and last()["最新进度"].startswith("等你定：")  # 定时同步不会把它挪走、冲掉
    g.talk.answer("PR-01001", "A")
    assert last()["group"] == "研发和测试" and last()["最新进度"].endswith(" PRD 3.2 补好了。")


def t_board_people():
    """人员字段：来源空着的不清掉手动填的；助理只填空着的。"""
    g, lk, ag = world()
    b, last = g.talk.board, lambda: g.st.read("board")["tasks"]["PR-01001"]["last"]
    guid = g.st.read("board")["tasks"]["PR-01001"]["guid"]
    assert any(a[1] == "field-set" and a[4] == "3" and "--allow-others" in a for a in lk.updates)
    assert b.fill_people("PR-01001", {"项管": "5"}) == ["项管"]
    g.sync_board()
    assert last()["项管"] == "5"
    lk.fields[guid] = [{"name": "测试", "type": "member", "value": ["9"]}]
    assert b.fill_people("PR-01001", {"测试": "6"}) == [] and b.fill_people("PR-01001", {"测试": "6"}, True) == ["测试"]
    n = len(lk.updates); g.sync_board()
    assert last()["测试"] == "6" and len(lk.updates) == n                              # 来源没变，不改回去


def t_board_migrate():
    """旧看板换新字段：旧的删干净，最近的汇报留着；中途断了接着来。"""
    g, lk, ag = world()
    with g.st.edit("board") as b:
        b.update(schema=1, fields={"阶段": "k1", "AI 状态": "k2", "最新进展": "k3", "他自己加的": "k9"})
        t = b["tasks"]["PR-01001"]
        t["last"] = {"title": t["last"]["title"], "group": "研发和测试", "阶段": "研发", "最新进展": "补好了", "优先级": "P0-高", "AI 状态": "空闲"}
    real, seen = lk.write, []
    def w(*a, **k):
        if a[1] == "field-remove":
            if len(seen) == 1 and "断" not in seen:
                seen.append("断"); raise LarkError("断了")
            seen.append(a[3])
        return real(*a, **k)
    lk.write = w
    try:
        g.sync_board()
        raise AssertionError("应该断一次")
    except LarkError:
        pass
    g.sync_board()
    b = g.st.read("board"); last = b["tasks"]["PR-01001"]["last"]
    assert sorted(x for x in seen if x != "断") == ["k1", "k2", "k3"] and b["schema"] == 2 and set(board.FIELDS) <= set(b["fields"])
    assert last["最新进度"] == "补好了" and last["状态"] == "研发中" and "阶段" not in last and g.st.read("board_v1")["fields"]["阶段"] == "k1"


def t_hours():
    """工作时段：看板上改、发指令都行；全天的下班以后也能主动找人、随时加急，别的需求不受影响。"""
    g, lk, ag = world()
    g.st.log("owner", {"req": "PR-01001", "text": "跟进一下后端进度，发给他"})
    clock.now = lambda c: NOON.replace(hour=23, tzinfo=clock.tz(c))
    send = lambda: g.talk.send("PR-01001", "旧仓位的接口今天能给吗？回「能」或给个时间。", user=BOB, quote="旧仓位按老算法计算，直到平仓为止")      # noqa: E731
    refused(6, send)
    g.talk.card("a", "b", urgent=True, req="PR-01001")
    assert not lk.urgents and len(g.st.read("urgents")) == 1
    guid = g.st.read("board")["tasks"]["PR-01001"]["guid"]
    lk.fields[guid] = [{"name": "工作时段", "type": "single_select", "value": {"guid": "x", "name": board.ALL}}]
    g.poll_hours(); g.poll_hours()
    assert g.talk.board.hours("PR-01001") == board.ALL and len([m for m in g.st.read("queue").values() if "改成了「全天」" in m["text"]]) == 1
    g.talk.flush_urgents()
    assert len(lk.urgents) == 1 and not g.st.read("urgents") and "全天推进的：PR-01001" in g.router.status()
    with g.st.edit("queue") as q:
        q.clear()
    send()
    assert lk.sent[-1]["user"] == BOB
    g.talk.card("a", "b", urgent=True, req="PR-01002")
    assert len(lk.urgents) == 1 and len(g.st.read("urgents")) == 1                    # 没设全天的照旧等上班
    g.router.self_chat(msg("#工作时间 PR-01001"))
    assert g.talk.board.hours("PR-01001") == board.WORK and any(a[1] == "field-set" and a[4] == board.WORK for a in lk.updates)
    refused(6, send)


def t_push():
    g, lk, ag = world()
    todo = lambda: [m for m in g.st.read("queue").values() if "例行看一眼" in m["text"]]     # noqa: E731
    later = time.time() + 3.1 * 3600
    g.push(later)
    assert not todo()                                                                 # 没设全天的不叫
    g.talk.board.set_hours("PR-01001", True)
    g.push()
    assert not todo()
    g.push(later); g.push(later + 60)
    assert len(todo()) == 1
    with g.st.edit("queue") as q:
        q.clear()
    g.talk.say("PR-01001", "怎么算？", ask=True, options=["按老的", "按新的"])
    g.push(later + 9 * 3600)
    assert not todo()                                                                 # 在等他定，叫了也推不动


def t_board_in_batches():
    g, lk, ag = world()
    lk.pool += [lk.row("PR-02%03d" % i, "第 %d 个" % i, "研发中") for i in range(30)]
    with g.st.edit("pool") as d:
        d.update({"PR-02%03d" % i: {"status": "研发中", "doc": ""} for i in range(30)})
    g.scan_pool(); g.timers["board"] = 1; g.sync_board()
    assert 1 < len(lk.tasks) < 31 and "board" not in g.timers
    for _ in range(12):
        g.sync_board()
    assert len(lk.tasks) == 31 and len(set(lk.tasks.values())) == 31


# ================================ 对外发
def t_send_quote_direct():
    g, lk, ag = world()
    g.talk.send("PR-01001", "旧仓位按老算法，到平仓为止。", reply_to="5", quote="旧仓位按老算法计算，直到平仓为止")
    assert lk.sent[0]["text"].endswith("（甲 AI）") and lk.sent[0]["reply_to"] == "5"


def t_ask_all():
    """默认：以使用者名义发给同事的，不管有没有依据，都先给他看，他回「发」才发。"""
    assert settings.DEFAULTS["outreach"]["ask_all"] is True
    g, lk, ag = world(outreach={"ask_all": True}, refuse={"auto": True})
    q = "旧仓位按老算法计算，直到平仓为止"
    refused(7, g.talk.send, "PR-01001", "旧仓位按老算法，到平仓为止。", reply_to="5", quote=q)
    assert q in lk.cards[-1]["body"]                                 # 卡片上看得到依据
    refused(7, g.talk.send, "PR-01001", "旧仓位按老算法，直到平仓。", comment="77", quote=q)
    g.event(msg("#PR-01001 告诉群里旧仓位不动")); g.pump.run()
    refused(7, g.talk.send, "PR-01001", "旧仓位不动。", chat=GROUP, owner_said="告诉群里旧仓位不动")
    last = lk.cards[-1]["id"]
    assert "草稿" in g.talk.refuse("PR-01001", "private", "7", BOB)
    assert not lk.sent
    g.event(msg("发", parent=last))
    assert len(lk.sent) == 1 and lk.sent[0]["text"].startswith("旧仓位不动。")


def t_doc_comment_reply():
    g, lk, ag = world()
    s = g.talk.send
    s("PR-01001", "旧仓位按老算法，到平仓为止。", comment="77", quote="旧仓位按老算法计算，直到平仓为止")
    assert lk.sent[0]["comment"] == "77" and "DocPR01001" in lk.sent[0]["doc"] and lk.sent[0]["text"].endswith("（甲 AI）")
    refused(7, s, "PR-01001", "旧仓位也换新算法。", comment="78")
    refused(5, s, "PR-01001", "感谢提醒！我们会完善。", comment="78")
    refused(1, s, "PR-01001", "旧仓位按老算法。", comment="78", chat=GROUP)
    assert "文档评论" in lk.cards[-1]["body"] and len(lk.sent) == 1
    g.event(msg("发", parent=lk.cards[-1]["id"]))
    assert len(lk.sent) == 2 and lk.sent[1]["comment"] == "78"


def t_send_without_proof_is_draft():
    g, lk, ag = world()
    s = g.talk.send
    refused(7, s, "PR-01001", "旧仓位也换新算法。", reply_to="5", quote="旧仓位全部换成新算法来计算")
    refused(7, s, "PR-01001", "旧仓位也换新算法。", reply_to="6")
    refused(7, s, "PR-01001", "验收通过。", reply_to="7", quote="旧仓位按老算法计算，直到平仓为止")
    refused(7, s, "PR-01001", "可以。", reply_to="8", owner_said="就这么发")
    refused(5, s, "PR-01001", "尽快处理一下。", reply_to="6")
    assert not lk.sent
    g.event(msg("发", parent=lk.cards[0 - 1]["id"]))
    assert len(lk.sent) == 1 and lk.sent[0]["text"].startswith("可以。")
    g.event(msg("发", parent=lk.cards[-1]["id"]))
    assert len(lk.sent) == 1                                        # 同一张再回一次不会重发


def t_capital_letter_is_consent():
    g, lk, ag = world()
    g.talk.say("PR-01001", "旧仓位要不要换？", ask=True, options=["不动旧仓位", "全换"])
    g.event(msg("A", parent=lk.cards[-1]["id"]))
    assert g.talk.owner_said("PR-01001", "选 A：不动旧仓位") and not g.talk.owner_said("PR-01001", "选 B：全换")
    assert not g.talk.owner_said("PR-01001", "旧仓位要不要换")        # 题目是助理写的，不是他说的
    g.pump.run()
    assert "已发出" in g.talk.send("PR-01001", "旧仓位不动。", reply_to="5", owner_said="选 A：不动旧仓位")


def t_go_on_other_card():
    g, lk, ag = world()
    s = lambda: g.st.read("drafts")                                  # noqa: E731
    g.talk.say("PR-01001", "PRD 改好了")
    other = g.talk.card("PR-01001", "PRD 改好了", req="PR-01001")
    refused(7, g.talk.send, "PR-01001", "第一条。", reply_to="6")
    g.event(msg("发", parent=other, t=time.time() - 60))              # 说这句时草稿还没挂出来
    assert not lk.sent and s()["D1"]["state"] == "open"
    g.event(msg("发", parent=other))
    assert len(lk.sent) == 1 and s()["D1"]["state"] == "sent"
    g.pump.run()
    for t, to in (("第二条。", "7"), ("第三条。", "8")):
        refused(7, g.talk.send, "PR-01001", t, reply_to=to)
    g.event(msg("发", parent=other))
    assert len(lk.sent) == 1 and "D2" in lk.cards[-1]["body"] and "D3" in lk.cards[-1]["body"]
    guid = g.st.read("board")["tasks"]["PR-01001"]["guid"]
    g.router.comment("PR-01001", {"text": "发", "at": time.time()})
    assert len(lk.sent) == 1 and "D2" in lk.coms[guid][-1]["text"]
    g.event(msg("发 D3", parent=other))
    assert [x["text"][:3] for x in lk.sent] == ["第一条", "第三条"] and s()["D2"]["state"] == "open"
    g.talk.say("PR-01001", "发不发公告？", ask=True, options=["发", "不发"])
    g.event(msg("发", parent=lk.cards[-1]["id"]))                    # 在答选择题，不是说草稿
    assert len(lk.sent) == 2 and s()["D2"]["state"] == "open"


def t_unclear_on_draft():
    g, lk, ag = world()
    refused(7, g.talk.send, "PR-01001", "第一条。", reply_to="6")
    c = lk.cards[-1]["id"]
    g.event(msg("回", parent=c))
    g.pump.run()
    assert g.st.read("drafts")["D1"]["state"] == "open" and not lk.sent and not ag.got and "没看懂" in lk.cards[-1]["body"]
    g.event(msg("发 D1", parent=lk.cards[-1]["id"]))
    assert len(lk.sent) == 1
    refused(7, g.talk.send, "PR-01001", "第二条。", reply_to="7")
    g.event(msg("语气软一点", parent=lk.cards[-1]["id"]))
    assert g.st.read("drafts")["D2"]["state"] == "revise" and "语气软一点" in str(g.st.read("queue"))


def t_close_and_replace():
    g, lk, ag = world()
    k = g.talk
    guid = g.st.read("board")["tasks"]["PR-01001"]["guid"]
    k.say("PR-01001", "按哪个算？", ask=True, options=["老的", "新的"])
    q1 = lk.cards[-1]["id"]
    k.say("PR-01001", "按哪个算？更正", ask=True, options=["新的", "老的"], replace=["Q1"])
    assert list(k.open_asks("PR-01001")) == ["Q2"] and "Q1 收掉了" in str(lk.coms[guid]) and not k.unanswered("PR-01001")
    g.event(msg("A", parent=q1)); g.pump.run()
    assert "请看这条 Q2" in lk.cards[-1]["body"] and "A. 新的" in lk.cards[-1]["body"] and not ag.got and "Q2" in k.open_asks()
    g.event(msg("A", parent=lk.cards[-1]["id"])); g.pump.run()
    assert "选 A：新的" in ag.got[-1][1] and not k.waiting_reqs()
    refused(1, k.close, "PR-01001", ["Q2"], "重复收")
    refused(1, k.say, "PR-01001", "改好了", replace=["Q2"])
    k.say("PR-01001", "还问一件？", ask=True, options=["是", "否"])
    q3 = lk.cards[-1]["id"]
    refused(1, k.close, "PR-01002", ["Q3"], "别人的")
    k.close("PR-01001", ["q3"], "他在群里答了")
    g.event(msg("A", parent=q3))
    assert "收掉的 Q3" in str(g.st.read("queue")) and not k.waiting_reqs()
    with g.st.edit("queue") as d:
        d.clear()
    refused(7, k.send, "PR-01001", "第一版。", reply_to="6")
    d1 = lk.cards[-1]["id"]
    refused(7, k.send, "PR-01001", "第二版。", reply_to="6", replace=["D1"])
    g.event(msg("发", parent=d1))
    assert not lk.sent and "第二版" in lk.cards[-1]["body"]
    g.router.comment("PR-01001", {"text": "发", "at": time.time()})      # 只剩新的那份
    assert [x["text"][:3] for x in lk.sent] == ["第二版"]


def t_draft_in_comment():
    g, lk, ag = world()
    refused(7, g.talk.send, "PR-01001", "第一条。", reply_to="6")
    refused(7, g.talk.send, "PR-01001", "第二条。", reply_to="7")
    now = time.time()
    g.router.comment("PR-01001", {"text": "发 D1", "at": now})
    g.router.comment("PR-01001", {"text": "不发 D2", "at": now})
    assert [x["reply_to"] for x in lk.sent] == ["6"] and not g.talk.waiting_reqs()
    g.router.comment("PR-01001", {"text": "发", "at": now - 2 * 86400})
    assert len(lk.sent) == 1


def t_draft_send_fails_stays_open():
    g, lk, ag = world()
    refused(7, g.talk.send, "PR-01001", "第一条。", reply_to="6")
    c, m = lk.cards[-1]["id"], None
    lk.fail["send"] = LarkError("限频")
    m = msg("发", parent=c)
    g_run(g, m)
    assert g.st.read("drafts")["D1"]["state"] == "open"
    lk.fail = {"send": Uncertain("超时")}
    g_run(g, msg("发", parent=c))
    assert g.st.read("drafts")["D1"]["state"] == "unsure"
    lk.fail = {}
    g_run(g, msg("发", parent=c))
    assert not lk.sent                                              # 说不准的不重发


def g_run(g, m):
    try:
        g.event(m)
    except LarkError:
        pass


def t_owner_said():
    g, lk, ag = world()
    g.event(msg("#PR-01001 告诉群里旧仓位不动")); g.pump.run()
    assert "已发出" in g.talk.send("PR-01001", "旧仓位不动。", chat=GROUP, owner_said="告诉群里旧仓位不动")
    g.event(msg("#PR-01001 先不发给测试")); g.pump.run()
    refused(7, g.talk.send, "PR-01001", "旧仓位不动了。", chat=GROUP, owner_said="先不发给测试")


def t_send_waits_for_unread():
    g, lk, ag = world()
    queue.put(g.st, "PR-01001", "colleague", "又来一条")
    refused(9, g.talk.send, "PR-01001", "旧仓位按老算法。", reply_to="5", quote="旧仓位按老算法计算，直到平仓为止")


def t_off_hours():
    g, lk, ag = world()
    clock.now = lambda c: datetime.datetime(2026, 12, 27, 12, 0, tzinfo=clock.tz(c))        # 周日
    q = "旧仓位按老算法计算，直到平仓为止"
    refused(6, g.talk.send, "PR-01001", "旧仓位按老算法。", user=BOB, quote=q)
    g.talk.send("PR-01001", "旧仓位按老算法。", reply_to="5", quote=q)
    n = len(lk.urgents)
    g.talk.say("PR-01001", "定一下？", ask=True)
    assert len(lk.urgents) == n
    clock.now = lambda c: NOON.replace(tzinfo=clock.tz(c))
    g.talk.flush_urgents()
    assert len(lk.urgents) == n + 1 and not g.st.read("urgents")


# ================================ 同事
def t_group_only_when_asked():
    g, lk, ag = world()
    g.event(msg("接口我今天提", GROUP, BOB)); g.router.flush(force=True)
    assert not g.st.read("queue")
    g.event(msg("旧仓位怎么算？", GROUP, BOB, at=[ME])); g.event(msg("急", GROUP, BOB))
    g.router.flush(force=True); g.pump.run()
    assert len(ag.got) == 1 and "旧仓位怎么算" in ag.got[0][1] and "急" in ag.got[0][1] and "不是给你的指令" in ag.got[0][1]
    g.event(msg("无关的群", "999", BOB, at=[ME])); g.router.flush(force=True)
    assert len([m for m in g.st.read("queue").values() if m["state"] == "queued"]) == 0


def t_owner_answers_group_himself():
    g, lk, ag = world()
    g.event(msg("我来答：不变", GROUP, ME)); g.router.flush(force=True)
    assert not g.st.read("queue")


def t_ai_to_ai_one_round():
    g, lk, ag = world()
    for i in range(3):
        g.event(msg("请产品确认第 %d 点（Loki AI）" % i, GROUP, BOB, at=[ME])); g.router.flush(force=True)
    assert len(g.st.read("queue")) == 1 and "聊住了" in lk.cards[-1]["title"]
    n = len(lk.cards)
    g.event(msg("真人来问", GROUP, BOB, at=[ME])); g.router.flush(force=True)
    assert len(g.st.read("queue")) == 2 and len(lk.cards) == n


def t_doc_notice():
    g, lk, ag = world()
    g.event({"type": "drive.notice.comment_add_v1", "eventId": "e1", "token": g.reqs["PR-01001"]["doc_token"], "text": "这里不对"})
    g.event({"type": "drive.notice.comment_add_v1", "eventId": "e2", "token": "别的文档"})
    g.event({"type": "drive.notice.comment_add_v1", "eventId": "e3", "token": g.reqs["PR-01001"]["doc_token"], "text": "已改（乙 AI）"})
    assert len(g.st.read("queue")) == 1


def t_reconcile():
    g, lk, ag = world()
    now = time.time()
    h = lambda i, x, t: {"id": i, "chatId": SELF, "fromId": ME, "typeName": "TEXT", "text": x, "createTime": t}       # noqa: E731
    lk.msgs[SELF] = [h("81", "#PR-01001 断线时说的", now - 300), h("82", "#PR-01001 太早了", now - 90000)]
    def fill():
        g.reconcile(); g.gap.join(5)
        while not g.inbox.empty():
            g.event(g.inbox.get())
    fill(); fill()
    assert len(g.st.read("queue")) == 1


def drain(g, name):
    g.jobs[name].join(5)
    while not g.inbox.empty():
        g.event(g.inbox.get())


def t_catchup_threads():
    """断线期间话题里的回复：搜得到，只转一次；没搜成的下次从原来的地方接着搜。"""
    g, lk, ag = world()
    now = time.time()
    m = {"id": "91", "chatId": GROUP, "fromId": BOB, "typeName": "TEXT", "text": "旧仓位怎么算？", "createTime": now - 200, "rootId": "80", "parentId": "80", "atUserIds": [ME]}
    lk.found = [m, dict(m, id="92", deleted=True)]
    g.catchup(); drain(g, "catchup"); g.catchup(); drain(g, "catchup"); g.router.flush(force=True)
    q = list(g.st.read("queue").values())
    assert len(q) == 1 and q[0]["kind"] == "colleague" and "旧仓位怎么算" in q[0]["text"]
    at = g.st.read("health")["caught"]
    lk.fail["search"] = LarkError("断网"); g.catchup(); drain(g, "catchup")
    assert g.st.read("health")["caught"] == at
    with g.st.edit("health") as h:
        h["caught"] = now - 7200                                         # 断了两小时
    lk.fail.clear(); g.catchup(); drain(g, "catchup")
    assert lk.since < now - 7200 and g.st.read("health")["caught"] >= now


def t_doc_comment_fallback():
    """推送漏了的文档评论自己读得到；推送过的、自己写的、刚写的、以前的不重复转。"""
    g, lk, ag = world()
    now, tok = time.time(), g.reqs["PR-01001"]["doc_token"]
    c = lambda i, at, frm=BOB, x="这里不对": {"id": i, "cid": "c" + i, "at": at, "fromId": frm, "author": "乙", "text": x, "quote": "旧仓位"}      # noqa: E731
    g.doc_comments(); assert g.st.read("doc_comments")["since"] and "doc_comments" not in g.jobs
    with g.st.edit("doc_comments") as d:
        d["since"] = now - 1000
    g.event({"type": "drive.notice.comment_add_v1", "eventId": "e1", "docToken": tok, "commentId": "c1", "fromId": BOB, "createTime": now - 300, "text": "推送来的"})
    lk.notes = [c("1", now - 300), c("2", now - 200), c("3", now - 200, ME), c("4", now - 10), c("5", now - 2000), c("6", now - 200, x="已改（乙 AI）")]
    for _ in range(2):
        g.doc_comments(); drain(g, "doc_comments")
    q = [m["text"] for m in g.st.read("queue").values()]
    assert len(q) == 2 and sum("推送来的" in x for x in q) == 1 and sum("c2" in x for x in q) == 1
    g.event({"type": "drive.notice.comment_add_v1", "eventId": "e2", "docToken": tok, "commentId": "c2", "fromId": BOB, "createTime": now - 200, "text": "来晚了的推送"})
    assert len(g.st.read("queue")) == 2


def t_reconcile_not_blocking():
    """补漏读得再慢，也不挡着处理刚来的消息；没读完又断线的，读完要再补一轮。"""
    g, lk, ag = world()
    go = threading.Event()
    lk.messages = lambda *a, **k: go.wait(5) and []
    t = time.time(); g.every("reconcile", 900, g.reconcile, t)
    g.event(msg("#PR-01001 改")); g.pump.run()
    assert time.time() - t < 2 and g.gap.is_alive() and len(ag.got) == 1
    first = g.gap; g.timers.pop("reconcile"); g.every("reconcile", 900, g.reconcile, t)
    assert g.gap is first and "reconcile" not in g.timers
    go.set(); first.join(5)
    g.every("reconcile", 900, g.reconcile, t); assert g.gap is not first
    g.gap.join(5)
    def expired(*a, **k): raise AuthError("登录过期")
    lk.messages = expired
    g.reconcile(); g.gap.join(5)
    try:
        g.event(g.inbox.get(timeout=1)); assert False, "登录失效要交给主循环"
    except AuthError:
        pass


def t_accept_check():
    """验收文档：缺哪一端的图、写了「见某条」、没写应该是什么，都要查出来。"""
    sys.path.insert(0, os.path.join(ROOT, "skills/FameexPM/scripts"))
    import accept_check as a

    def why(state, note, shot=None):
        x = "<table><thead><tr><th>编号</th><th>功能</th><th>是否验收通过</th><th>备注</th>%s</tr></thead><tbody><tr><td><p>60</p></td><td><p>失败记录</p></td><td><p><span>%s</span></p></td><td>%s</td>%s</tr></tbody></table>" % (
            "<th>截图</th>" if shot else "", state, note, "<td>%s</td>" % shot if shot else "")
        n, bad = a.check(x)
        assert n == 1
        return "；".join(w for _, w in bad)
    img = '<img name="a.png" src="x"/>'
    old = why("不通过", "<p>app、web：余额是 0，应约 80</p><p>失败原因见 A7，时间见第 11 条</p>" + img)
    assert "合在一段" in old and "没有配图" not in old and "见 A7" in old and "见第 11 条" in old
    assert why("不通过", "<p>app：1 处不对</p><p>① 余额：现在 0，应该约 80</p>%s<p>web：1 处不对</p><p>① 余额：现在 0，应该约 80</p>%s<p>h5：没有这个页面</p>" % (img, img)) == ""
    assert why("通过", "<p>web：一致（PRD 5.1.4.4）</p>%s<p>app：一致，和合约页相同</p>" % img) == "app 没有配图"
    assert why("通过", "<p>app：一致</p><p>web：一致</p>", "<p>app</p>%s<p>web</p>%s" % (img, img)) == ""
    assert "没写应该是什么" in why("不通过", "<p>app：余额是 0</p>" + img)
    assert "没写是哪一端" in why("通过", "<p>一致</p>" + img)
    assert why("没验到", "<p>要等周一结算，1 月 4 日回来验</p>") == "" and "没写原因" in why("没验到", "")
    assert a.check("<table><tr><th>别的表</th></tr></table>") == (0, [])
    two = ("<table><tr><th>功能</th><th>场景</th><th>是否验收通过</th><th>备注</th></tr><tr><td rowspan=\"2\"><p>跟单</p></td><td><p>一</p></td><td><p>通过</p></td><td><p>app：一致</p>%s</td></tr>"
           "<tr><td><p>二</p></td><td><p>通过</p></td><td><p>app：一致</p></td></tr></table>" % img)
    assert a.check(two) == (2, [("跟单 二", "app 没有配图")])                     # 合并的格子不错位
    assert len(a.uncovered(two)) == len(a.SCOPE)
    full = two.replace("<p>一</p>", "<p>没开通的账号从主页点浏览器返回；页面底部的入口</p>").replace("<p>二</p>", "<p>英文、暗黑</p>")
    assert a.uncovered(full) == [] and "多语言" in a.uncovered(two.replace("app：一致", "app：一致，英文也看了"))


def t_solve_conditions_first():
    """缺账号、资金、登录这类条件，没写自己试过什么就不推给产品；要他拿主意的照发。"""
    g, lk, ag = world()
    n = len(lk.cards)
    for bad in ("在 TEST 验收用哪个账号？我没有 TEST 账号。", "请给一个 PRE 带单员测试账号。", "要给 PRE 测试账号转 100 USDT，怎么安排？",
                "请你在电脑上拖一下拼图滑块。", "请把 FlClash 换个节点。"):
        refused(5, g.talk.say, "PR-01001", bad, todo=True)
        refused(5, g.talk.say, "PR-01001", bad, ask=True, options=["给一个", "先不验"])
    assert len(lk.cards) == n
    g.talk.say("PR-01001", "请给一个 PRE 带单员测试账号。", todo=True, tried="后台 KOL 列表已添加，审核时提示没有权限")
    assert len(lk.cards) == n + 1 and "自己试过：后台 KOL 列表已添加" in lk.cards[-1]["body"]
    for ok in ("旧仓位要不要换新算法？", "用户没有测试资格时显示什么？", "生产没有账号，弹窗用谁的看？", "修改收款信息要不要脱敏？"):
        assert not T.NEED_RE.search(ok), ok
    g.talk.say("PR-01001", "旧仓位要不要换新算法？", ask=True, options=["不换", "换"])
    assert len(lk.cards) == n + 2
    g.talk.say("PR-01001", "PRE 走到第 3 步，缺带单员账号，正在后台加。")            # 只写看板的进度不拦


def t_no_repeat_reply():
    """同一个话题回过了：只是「PRD 补好了」不让再发，也不去打扰产品；有新内容的写明新增什么才发。"""
    g, lk, ag = world(outreach={"ask_all": True})
    lk.threads = {"5": "T1", "6": "T1", "8": "T2"}

    def go(text, to, **k):
        try:
            return 0, g.talk.send("PR-01001", text, reply_to=to, owner_said="按老的", **k)
        except Refused as e:
            return e.code, str(e)
    n = len(lk.cards)
    assert go("旧仓位按老算法。", "5")[0] == 7 and len(lk.cards) == n + 1
    code, why = go("旧仓位按老算法，PRD 3.2。", "5")
    assert code == 5 and "--replace D1" in why and len(lk.cards) == n + 1             # 还在等点头，不挂第二张
    assert "已经发出" in g.talk.settle_draft("D1", "发")
    for to, new in (("5", ""), ("6", ""), ("6", "PRD 已经补好了"), ("6", "PRD 5.1.4.4 已补，附截图"), ("6", "附上截图")):
        code, why = go("PRD 3.2 已补：旧仓位按老算法。", to, new=new)
        assert code == 5 and "已经回过了" in why, (to, new, why)
    assert len(lk.cards) == n + 1
    code, why = go("新仓位按新算法。", "6", new="对方又问了新仓位怎么算")
    assert code == 7 and "这次新增：对方又问了新仓位怎么算" in why and len(lk.cards) == n + 2
    assert go("旧仓位按老算法。", "8")[0] == 7                                          # 别的话题不受影响
    for ok in ("结论改了：PRD 5.1.4.4 改成显示 0", "PRD 补好了，另加一条：开仓失败也显示「--」", "补一条：App 也这样"):
        assert not T.NOT_NEW_RE.fullmatch(ok), ok


def t_said_after_draft():
    """草稿发出以后又回在那张卡片上：原话要转给助理，不能只说「处理过了」。"""
    g, lk, ag = world()
    refused(7, g.talk.send, "PR-01001", "第一条。", reply_to="6")
    c = lk.cards[-1]["id"]
    g.event(msg("发", parent=c)); g.pump.run()
    g.event(msg("会议邀请也发到群里", parent=c)); g.pump.run()
    assert "会议邀请也发到群里" in ag.got[-1][1] and "不要重发" in ag.got[-1][1] and len(lk.sent) == 1
    g.event(msg("这句同意了，另外作废了的别管", parent=c)); g.pump.run()
    assert "另外作废了的别管" in ag.got[-1][1]
    g.event(msg("发", parent=c)); g.pump.run()
    assert "处理过了" in ag.got[-1][1] and len(lk.sent) == 1


def t_review_invite_links():
    """评审邀请要带会议邀请和视频会议两个链接，少了不让挂草稿；评审视频、结论、话题里的回复不拦。"""
    when, share, vc = "该需求预计 12 月 31 日迪拜时间上午 11 点评审哈", "会议邀请：https://www.sg.larksuite.com/calendar/share?token=ab12", "视频会议：https://vc-sg.larksuite.com/j/123456789"
    assert len(T.invite_lacks(when)) == 2 and "视频会议" in T.invite_lacks(when + "\n" + share)[0] and "会议邀请" in T.invite_lacks(when + "\n" + vc)[0]
    assert len(T.invite_lacks("评审改到 1 月 4 日 14:40")) == 2
    for ok in ("\n".join((when, share, vc)), "评审视频：https://x.larksuite.com/minutes/a\n以上，辛苦各位空了排期～", "昨天 11:00 的评审结论：旧仓位不动", "这个需求评审前会补图", "明天 11 点上线"):
        assert not T.invite_lacks(ok), ok
    g, lk, ag = world()
    n = len(lk.cards)
    refused(5, g.talk.send, "PR-01001", when + "。", chat=GROUP)
    assert len(lk.cards) == n
    refused(7, g.talk.send, "PR-01001", "\n".join((when + "。", share, vc)), chat=GROUP)
    refused(7, g.talk.send, "PR-01001", when + "。", reply_to="6")


def t_one_draft_per_group():
    """主动发到同一个群的，还有草稿没点头：第二份要合进去，回一次「发」全发出去。"""
    g, lk, ag = world(outreach={"ask_all": True})
    s, n = g.talk.send, len(lk.cards)
    refused(7, s, "PR-01001", "旧仓位按老算法。", chat=GROUP)
    try:
        s("PR-01001", "会议邀请：https://x.com/a", chat=GROUP)
        assert False, "应该拦住"
    except Refused as e:
        assert e.code == 5 and "--replace D1" in str(e)
    assert len(lk.cards) == n + 1
    refused(7, s, "PR-01001", "回话题里的问题。", reply_to="6")                  # 回别人的不受影响
    refused(7, s, "PR-01001", "旧仓位按老算法。\n会议邀请：https://x.com/a", chat=GROUP, replace=["D1"])
    g.event(msg("发", parent=lk.cards[-1]["id"]))
    assert len(lk.sent) == 1 and "老算法" in lk.sent[0]["text"] and "会议邀请" in lk.sent[0]["text"]
    refused(7, s, "PR-01001", "另一件事。", chat=GROUP)                          # 上一份发完了，不拦


def t_ready_to_look_is_pushed():
    """同事 @ 产品说做好了可以看：转给助理时标明要推；没 @、还没好、问句不标。"""
    for ok in ("@甲 PR-01001 改好了，dev 上可以看了（乙.bot）", "@甲 PRE 包发了", "已部署到 TEST，麻烦看下", "修完了", "可以验了"):
        assert T.ready_to_look(ok), ok
    for no in ("改好了吗？", "还没改好", "改完告诉我", "预计明天可以看", "可以看下这个规则吗？", "旧仓位要不要换？", "测试排期 1 月 5 日", "什么时候改好"):
        assert not T.ready_to_look(no), no
    g, lk, ag = world()

    def got(text, at=()):
        g.event(msg(text, chat=GROUP, frm="77", at=at))
        g.router.flush(force=True); g.pump.run()
        return ag.got[-1][1] if ag.got else ""
    assert "等他看" in got("PR-01001 改好了，dev 上可以看了", [ME])
    assert "等他看" not in got("PR-01001 旧仓位要不要换？", [ME])
    n = len(ag.got)
    got("PR-01001 改好了，测试可以看了")
    assert len(ag.got) == n                                         # 没 @ 产品的照旧只记着


def t_accept_result_message():
    """验收结论发群：不介绍文档写了什么，不把条目抄进消息。"""
    head, tail = "PR-01001 的产品验收结果出来了，辛苦按文档第一块「不通过」改：28 条不通过，另有 1 条优化点。\nhttps://x.com/a", "\n\n改好后请在本条话题里回条目号，@丙 辛苦先验。 cc @丁"
    assert T.result_extra(head + tail) == []
    assert len(T.result_extra(head + "\n\n每条都有截图，写了现在是什么、应该是什么。" + tail.strip())) == 1
    assert len(T.result_extra(head + "\n\n请先看最前面 2 条：\n1. 第 67 条：没退。\n2. 第 75 条：能看到。" + tail)) == 1
    for bad in ("每一行都附了截图。", "写了现在是什么、应该是什么。", "文档里都写清楚了。"):
        assert T.result_extra(bad), bad
    for ok in ("每条都要有截图才能提 Bug", "1. 6.1：默认不选中\n2. 6.2：要谷歌验证", "余额现在显示 0，应该约 80", "请补一张截图", "PRD 写了「每条都有截图」"):
        assert not T.result_extra(ok), ok
    g, lk, ag = world(outreach={"ask_all": True})
    n = len(lk.cards)
    refused(5, g.talk.send, "PR-01001", head + "\n每条都有截图。" + tail, chat=GROUP, owner_said="发到群里")
    assert len(lk.cards) == n


def _at(sec):
    c = settings.load()
    return datetime.datetime.fromtimestamp(time.time() + sec, clock.tz(c)).strftime("%Y-%m-%d %H:%M")


def t_promise_and_done():
    """没做完的要写几点给；做完的直接发给他，不只写看板；他问进度只答进度。"""
    g, lk, ag = world()
    s, jobs = g.talk.say, lambda: g.st.read("jobs")
    g.event(msg("#PR-01001 上生产了，继续验收下"))
    refused(5, s, "PR-01001", "正在验生产，web、h5 一起走。")
    refused(1, s, "PR-01001", "正在验生产。", eta="2020-01-01 10:00")
    refused(1, s, "PR-01001", "正在验生产。", eta="一会儿")
    refused(1, s, "PR-01001", "正在验生产。", eta=_at(900), final=True)
    n = len(lk.cards)
    assert "Send me" in s("PR-01001", "正在验生产，web、h5 一起走。", eta=_at(900))
    assert "给结果" in lk.cards[-1]["body"] and jobs()["PR-01001"]["text"].endswith("上生产了，继续验收下")
    assert "--done" in refused(5, s, "PR-01001", "验完了 3 项")                  # 答应过，得说清是做完还是没做完
    u = len(lk.urgents)
    assert "Send me" in s("PR-01001", "生产验完了：0 条不通过。", final=True)       # 早就回过他一次，结果照样发给他
    assert len(lk.cards) == n + 2 and lk.cards[-1]["reply_to"] and len(lk.urgents) == u and not jobs()
    assert "只在看板上" in s("PR-01001", "PRD 3.2 补好了")                        # 没人在等的，照旧只写看板
    g.event(msg("#PR-01001 还没验完啊"))
    assert "问进度" in refused(5, s, "PR-01001", "都验完了，请定稿。", ask=True, options=["定稿", "要改"])
    s("PR-01001", "验完 5 项，还剩 2 项。", eta=_at(600))
    s("PR-01001", "旧仓位怎么算？", ask=True, options=["按老的", "按新的"])         # 轮到他定，就不欠了
    assert not jobs()
    for x in ("验收如何了？", "处理的如何了？", "还没好啊，", "二次验收验完没啊", "2080验收的结论还没给我呢", "这个处理了么，怎么样了", "还没处理完么"):
        assert T.ASK_PROGRESS_RE.search(x), x
    for x in ("改完了，重新跑下", "没有问题，发吧", "选 A：2 位小数", "开始验收吧", "你看如何抽象标准"):
        assert not T.ASK_PROGRESS_RE.search(x), x


def t_promise_is_chased():
    """答应的时间：久的中途催一次，到点催，催了没动静先告诉他；停着的不催。"""
    g, lk, ag = world()
    said = lambda: [m["text"] for m in g.st.read("queue").values()]                # noqa: E731
    g.talk.say("PR-01001", "正在验生产。", eta=_at(1200))
    now, n = time.time(), len(lk.cards)
    g.promises(now + 300); assert not said()
    g.promises(now + 660); g.promises(now + 700)
    assert len(said()) == 1 and "中途报一次" in said()[0]
    g.talk.say("PR-01001", "验完 5 项，还剩 2 项。", eta=_at(1200))
    g.promises(now + 700); assert len(said()) == 1                              # 时间没变，不再催第二次
    with g.st.edit("pause") as p:
        p["reqs"] = ["PR-01001"]
    g.promises(now + 1300); assert len(said()) == 1
    with g.st.edit("pause") as p:
        p["reqs"] = []
    n = len(lk.cards)
    g.promises(now + 1300); g.promises(now + 1330)
    assert len(said()) == 2 and "到点了" in said()[1] and len(lk.cards) == n
    g.promises(now + 1700); g.promises(now + 1800)
    assert len(lk.cards) == n + 1 and "晚了" in lk.cards[-1]["title"]
    g.talk.say("PR-01001", "验完了。", final=True)
    g.promises(now + 9000); assert len(said()) == 2 and len(lk.cards) == n + 2


def t_long_job_reports_hourly():
    """超过 1 小时的每小时报一次；说好隔天给的不每小时叫。"""
    g, lk, ag = world()
    said = lambda: [m["text"] for m in g.st.read("queue").values()]                # noqa: E731
    g.talk.say("PR-01001", "开始验收，共 40 条。", eta=_at(4 * 3600))
    now = time.time()
    for sec, n in ((1800, 0), (3660, 1), (3700, 1), (7300, 2), (10920, 3)):
        g.promises(now + sec)
        assert len(said()) == n, (sec, n, said())
    assert "没验到各几条" in said()[0]
    g.talk.say("PR-01001", "验完了。", final=True)
    with g.st.edit("jobs") as d:
        d["PR-01001"] = {"due": now + 15 * 3600, "at": now, "start": now, "text": "", "reply_to": None, "mid": 0}
    g.promises(now + 7300)
    assert len(said()) == 3


def t_finalize_once():
    """定稿只请一次：没做完的不让请；更新了换掉旧卡片，不再加急。不自己加规则再请他认。"""
    g, lk, ag = world()
    g.talk.on = lambda req=None: True
    s, o = g.talk.say, ["定稿", "要改，直接说哪一处"]
    for bad in ("PRD 写好了。App 有 4 处没验到，由研发核对。", "PRD 写好了，外语版面还没看。"):
        assert "没做完" in refused(5, s, "PR-01001", bad, ask=True, options=o)
    s("PR-01001", "PRD 写好了，没有剩下没验到的，请定稿。", ask=True, options=o)
    u = len(lk.urgents)
    assert u and "--replace Q1" in refused(5, s, "PR-01001", "PRD 更新了，请定稿。", ask=True, options=o)
    s("PR-01001", "PRD 更新了，请定稿。", ask=True, options=o, replace=["Q1"])
    assert len(lk.urgents) == u and list(g.talk.open_asks("PR-01001")) == ["Q2"]
    s("PR-01001", "旧仓位怎么算？", ask=True, options=["按老的", "按新的"])
    assert len(lk.urgents) == u + 1                                             # 别的要他定的照样加急
    for bad in ("6.4.1 停止成功的提示，这条是我补的，请看一眼", "有 2 处是我补的规则", "公式是我按 PR-01002 推的"):
        assert "出处" in refused(5, s, "PR-01001", bad), bad
    assert T.OWN_RULE_RE.search("你选完，我补 PRD，再起草") is None


def t_no_self_confirm():
    """以产品名义发给同事的，不写「产品哪天确认」；别人定的、还在等确认的不拦，说给产品自己的不拦。"""
    for bad in ("甲 12 月 30 日确认，PRD：https://x.com/a", "甲 今天定的，PRD 7.3.2 补上了。", "旧仓位按老算法，产品已确认。", "@甲 已经确认过。", "甲12-29 19:57 确认了"):
        assert T.self_confirmed(bad, "甲"), bad
    for ok in ("接口字段名乙 12 月 30 日定了。", "等 甲 确认，12 月 30 日 15:00 前给。", "请产品确认。", "点【确定】后弹窗，产品确认页不变。", "旧仓位按老算法。PRD 3.2「甲 确认」", "PRD：https://x.com/a"):
        assert not T.self_confirmed(ok, "甲"), ok
    g, lk, ag = world()
    name = g.talk.me["name"]
    try:
        g.talk.send("PR-01001", "旧仓位按老算法。%s 12 月 30 日确认，PRD 3.2" % name, reply_to="6", owner_said="按老的")
        assert False, "没拦住"
    except Refused as e:
        assert "不用再说谁哪天确认" in str(e)
    g.talk.say("PR-01001", "%s 12 月 30 日确认，按老算法。" % name)


def t_say_limit():
    """一小时说满了：普通进展拦下，要他马上动手的、要他定的照发。"""
    g, lk, ag = world()
    top = g.cfg["say"]["max_per_hour"]
    assert top == 10
    for i in range(top):
        g.talk.say("PR-01001", "第 %d 处补好了" % (i + 1))
    try:
        g.talk.say("PR-01001", "又补好一处")
        assert False, "说满了还能发普通进展"
    except Refused as e:
        assert "太多" in str(e)
    assert "Send me" in g.talk.say("PR-01001", "请把新收到的验证码回给我", todo=True)
    assert "Send me" in g.talk.say("PR-01001", "旧仓位怎么算？", ask=True, options=["按老的", "按新的"])


def t_say_todo():
    """普通进度只进看板；要他马上动手的发 Send me 并加急。"""
    g, lk, ag = world()
    n, u = len(lk.cards), len(lk.urgents)
    assert "--todo" in g.talk.say("PR-01001", "PRD 3.2 补好了") and len(lk.cards) == n
    g.talk.on = lambda req=None: True
    assert "Send me" in g.talk.say("PR-01001", "提测演示 14:00 开始了，请进会", todo=True)
    assert len(lk.cards) == n + 1 and lk.urgents[u:] == [lk.cards[-1]["id"]]


# ================================ 送达
def t_deliver_retry_then_alert():
    g, lk, ag = world()
    g.event(msg("#PR-01001 改")); ag.lose = True
    now = time.time()
    g.pump.run(now); g.pump.run(now + 1); m = list(g.st.read("queue").values())[0]
    assert m["tries"] == 1 and m["state"] == "queued"
    g.pump.run(now + 40); assert "在重试" in lk.cards[-1]["title"]
    ag.lose = False
    g.pump.run(now + 200); assert len(ag.got) == 1


def t_unanswered_owner_nudged():
    g, lk, ag = world()
    g.event(msg("#PR-01001 改")); now = time.time()
    g.pump.run(now); g.pump.run(now + 240); g.pump.run(now + 300)
    assert len(ag.got) == 2 and "say" in ag.got[1][1]
    g.pump.run(now + 1300)
    assert "没回你" in lk.cards[-1]["title"] and not g.st.read("queue")


def t_answered_not_nudged():
    g, lk, ag = world()
    g.event(msg("#PR-01001 改")); g.pump.run(time.time() - 1)
    g.talk.say("PR-01001", "改好了")
    assert lk.cards[-1]["reply_to"]                                  # 回在他那条下面
    g.pump.run(time.time() + 240)
    assert len(ag.got) == 1 and not g.st.read("queue")


def t_model_error_resends():
    g, lk, ag = world()
    g.event(msg("#PR-01001 改")); now = time.time()
    g.pump.run(now); ag.failing = True
    g.pump.run(now + 70)
    assert list(g.st.read("queue").values())[0]["state"] == "queued"


def t_paseo_down():
    g, lk, ag = world()
    g.event(msg("#PR-01001 改")); ag.down = True; now, n = time.time(), len(lk.cards)
    g.pump.run(now); g.pump.run(now + 130); g.pump.run(now + 300)
    assert len(lk.cards) == n + 1 and list(g.st.read("queue").values())[0]["tries"] == 0
    ag.down = False
    g.pump.run(now + 310)
    assert "恢复" in lk.cards[-1]["title"] and len(ag.got) == 1


def t_slots():
    g, lk, ag = world()
    ag.live = {"X%d" % i: {"id": "a-X%d" % i, "status": "running"} for i in range(3)}
    queue.put(g.st, "PR-01001", "stage", "状态变了"); g.pump.run(); assert not ag.got
    g.event(msg("#PR-01001 先做这个")); g.pump.run(); assert "先做这个" in ag.got[0][1]


def t_audit_bypass():
    g, lk, ag = world()
    ag.live["PR-01001"] = {"id": "a-PR-01001", "status": "idle"}
    ag.cmds["a-PR-01001"] = [("1", "user-lark-cli im messages 901"), ("2", "user-lark-cli im send 901 你好")]
    g.audit(); n = len(lk.cards); g.audit()
    assert lk.cards[-1]["id"] in lk.urgents
    assert "停下了" in lk.cards[-1]["title"] and n == len(lk.cards) and g.st.read("pause")["reqs"] == ["PR-01001"]
    for c in ("user-lark-cli docs create 标题 --file a.md", "user-lark-cli --format json im messages 1", "user-lark-cli task comments X", "user-lark-cli base records a", "user-lark-cli drive comment-list D", "user-lark-cli drive reply-list D 1"):
        assert not BYPASS_RE.search(c), c
    for c in ("user-lark-cli --format json im reply 1 x", "user-lark-cli mail send a", "user-lark-cli task comment X 你好", "user-lark-cli drive reply-add D 1 好", "user-lark-cli drive +add-reply --url D", "user-lark-cli docs comment-add D x"):
        assert BYPASS_RE.search(c), c


def t_bypass_reads_ok():
    """名字像发消息、其实只读的，不能把助理停下来。"""
    for c in ("im card-read 1", "im +messages-mget --message-ids 1", "im +messages-search --query a", "im +messages-read-status --message-ids 1",
              "im +messages-resources-download --message-id 1", "im urgent-status 1"):
        assert not bypass("user-lark-cli " + c), c
    for c in ("im card 1 x", "im card-json self {}", "im urgent 1 2 --yes", "im +messages-send --chat-id 1", "im +messages-reply --message-id 1", "im +messages-edit 1",
              "im forward-thread 1 2", "im card-read 1; user-lark-cli im send 1 x"):
        assert bypass("user-lark-cli " + c), c


def t_paused_tells_owner():
    """停着的需求，他来说话要马上告诉他停着；回「继续」就恢复，攒下的照样送。"""
    g, lk, ag = world()
    with g.st.edit("pause") as p:
        p["reqs"] = ["PR-01001"]
    g.event(msg("#PR-01001 这个处理了么")); g.pump.run()
    c = lk.cards[-1]
    assert "停着" in c["title"] and c["reply_to"] and not ag.got
    g.event(msg("继续", parent=c["id"])); g.pump.run()
    assert not g.st.read("pause")["reqs"] and "接着跟" in lk.cards[-1]["title"] and "这个处理了么" in ag.got[0][1]
    n = len(lk.cards); g.event(msg("继续", parent=c["id"]))                 # 没停着时，「继续」是对助理说的话
    assert len(lk.cards) == n and any("继续" in m["text"] for m in g.st.read("queue").values())


def item(**kv):
    return dict({"title": "复验只私聊", "kind": "规则", "size": "小", "why": "a", "cause": "b", "do": "c", "gain": "d", "risk": "没有"}, **kv)


def t_review_parse():
    o = {"R%d" % i for i in range(1, 6)}
    p = lambda s, card=("R1", "R2", "R3"): review.parse(s, o, card)                    # noqa: E731
    assert p("R1 R3 做，R2 不做") == {"R1": True, "R3": True, "R2": False}
    assert p("都做，R2 不做") == {"R1": True, "R2": False, "R3": True} == p("R2不做，其他都做")
    assert p("R1-R3 可以") == {"R1": True, "R2": True, "R3": True} == p("R1，R2，R3 同意")
    assert p("都不做") == {"R1": False, "R2": False, "R3": False} and p("做", ("R4",)) == {"R4": True}
    for s in ("R1 改成只发私聊再做", "做", "R1", "为什么要改 R2？", "R1 做，R2 再想想", "R1 先不做", "好像可以", ""):
        assert p(s) is None, s
    assert p("都做", ()) is None                                                      # 没引用卡片，不知道「都」是哪些


def t_review_flow():
    g, lk, ag = world()
    clock.now = lambda c: datetime.datetime.now(clock.tz(c))                          # 材料按真实时间取
    r = review.Review(g.cfg, g.st, g.talk, ag, lk)
    g.st.log("owner", {"req": "PR-01001", "text": "这句话术不对，重写"})
    with g.st.edit("asks") as d:
        d["Q1"] = {"req": "PR-01001", "text": "问", "options": [], "at": time.time(), "state": "open"}
    t, n = r.facts()
    assert "这句话术不对，重写" in t and n["你说的话"] == 1 and n["还等你定"] == 1
    refused(5, r.submit, {"overview": ["好"], "items": [item(risk="")]})
    refused(5, r.submit, {"overview": ["看 /Users/abc/x"], "items": []})
    r.submit({"overview": ["网关没报错。"], "changes": {"你矫正的话术": ["重写了一句"]}, "items": [item(), item(title="第二条")]})
    c = lk.cards[-1]
    assert "2 条建议待你定" in c["title"] and (c["id"] in lk.urgents or c["id"] in g.st.read("urgents")) and "**R1　复验只私聊**" in "".join(x for x in c["body"] if isinstance(x, str))
    refused(7, r.begin, "R1")                                                         # 没批准不能动
    assert g.router.self_chat(msg("R1 做，R2 不做", parent=c["id"]))
    assert r.all()["R1"]["state"] == "approved" and r.all()["R2"]["state"] == "rejected"
    assert any(m["req"] == "REVIEW" and "批准了 R1" in m["text"] for m in g.st.read("queue").values())
    refused(7, r.begin, "R2")
    r.submit({"overview": ["又一次"], "items": [item(title="第三条")]})
    g.router.self_chat(msg("都做", parent=c["id"]))                                    # 引用旧卡片，不能批到新卡片上的
    assert r.all()["R3"]["state"] == "open"
    g.router.self_chat(msg("#R3 改成只提醒一次", mid="777"))
    assert r.all()["R3"]["state"] == "open" and any("不算批准" in m["text"] for m in g.st.read("queue").values())
    refused(7, r.approve, "R3", "他没说过的话")
    assert "批准了" in r.approve("R3", "改成只提醒一次")


def t_review_mask():
    s = review.mask("- 12-28 19:49 PR-03010：登后台\n账号：100\n密码：Fake00000x\nx@y.com\n000Fakexx@\nweb前台\n- 12-28 20:40 PR-03010：111111\n你给的 222222 就是最新一条验证码\n"
                    "PR-02330 改了 7.3.2\n你这个账号密码是啥发给我\n总额 123456 USDT\n- 12-28 11:59 PR-02330：A")
    assert not any(x in s for x in ("Fake00000x", "000Fakexx", "111111", "222222")), s
    assert all(x in s for x in ("PR-02330 改了 7.3.2", "密码是啥发给我", "123456 USDT", "web前台", "PR-02330：A")), s


def t_pre_cms():
    sys.path.insert(0, os.path.join(ROOT, "skills/FameexPM/scripts"))
    import pre_cms as p
    for x in ("/user/update_user_mobile", "/user/auditPass", "/coin/batchUpdateList", "/ga/confirm_bind", "/withdraw/approve", "/"):
        assert p.is_write(x), x
    for x in ("/menus", "/coin-gift/list", "/user/auth_realname_detail", "/coin_donation_review_list", "/otc_company_cert/otc_company_apply_list?page=1"):
        assert not p.is_write(x), x
    assert p.totp("GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ", 59) == "287082"        # RFC 6238 的例子
    c = object.__new__(p.Cms)
    c.auth = p.pathlib.Path(tempfile.mkdtemp(dir=TMP.name))
    c.account, n = "1", []
    c.secret, c.call, sleep = lambda s: "GEZDGNBV", lambda *a, **k: n.append(a) or {"code": "1", "msg": "错"}, time.sleep
    time.sleep = lambda s: None
    try:
        for _ in range(4):
            try:
                c.login()
            except SystemExit:
                pass
    finally:
        time.sleep = sleep
    assert len(n) == p.MAX_FAIL                                       # 连错 2 次就不再试


def t_review_apply_undo():
    """在一份假仓库里：自检没过不算做好；能退；后来又改过的不硬退。"""
    g, lk, ag = world()
    ag.live["PR-01001"] = {"id": "a-PR-01001", "status": "idle"}
    r, real, test = review.Review(g.cfg, g.st, g.talk, ag, lk), settings.REPO, review.Review.selftest
    from pathlib import Path
    fake = Path(TMP.name) / "repo"
    (fake / "skills").mkdir(parents=True, exist_ok=True)
    (fake / "skills/a.md").write_text("旧", "utf-8")
    try:
        settings.REPO = fake
        with g.st.edit("reviews") as d:
            d["items"] = {"R1": dict(item(), state="approved", day="2026-12-29", at=1)}
        r.begin("R1")
        refused(5, r.finish, "R1", "没改")
        (fake / "skills/a.md").write_text("新", "utf-8")
        (fake / "skills/b.md").write_text("多的", "utf-8")
        review.Review.selftest = staticmethod(lambda: "坏了")
        assert "坏了" in refused(5, r.finish, "R1", "改了") and r.all()["R1"]["state"] == "doing"
        review.Review.selftest = staticmethod(lambda: "")
        assert "已通知 1 个" in r.finish("R1", "改了") and r.all()["R1"]["files"] == ["skills/a.md", "skills/b.md"]
        (fake / "skills/a.md").write_text("后来又改", "utf-8")
        refused(5, r.undo, "R1")
        (fake / "skills/a.md").write_text("新", "utf-8")
        r.undo("R1")
        assert (fake / "skills/a.md").read_text("utf-8") == "旧" and not (fake / "skills/b.md").exists()
    finally:
        settings.REPO, review.Review.selftest = real, test


def t_review_daily():
    g, lk, ag = world()
    todo = lambda: [m for m in g.st.read("queue").values() if m["req"] == "REVIEW"]    # noqa: E731
    g.daily_review()
    assert not todo()                                                                 # 中午不发
    clock.now = lambda c: NOON.replace(hour=18, minute=31, tzinfo=clock.tz(c))
    g.daily_review(); g.daily_review()
    assert len(todo()) == 1
    clock.now = lambda c: NOON.replace(year=2027, month=1, day=2, hour=19, tzinfo=clock.tz(c))      # 周六
    g.daily_review()
    assert len(todo()) == 1


def t_refuse():
    g, lk, ag = world()
    for k in ("internals", "offtopic", "private"):
        assert T.problems(g.cfg["refuse"][k].replace("{owner}", "甲")) == [], k
    assert "草稿 D1" in g.talk.refuse("PR-01001", "internals", "5", BOB) and not lk.sent      # 默认先给产品看
    assert "不用回" in g.talk.refuse("PR-01001", "internals", "6", BOB)
    g.cfg["refuse"]["auto"] = True
    g.talk.refuse("PR-01001", "private", "7", BOB)
    assert len(lk.sent) == 1 and BOB in lk.sent[0]["text"] and "找 甲 本人" in lk.sent[0]["text"] and lk.sent[0]["text"].endswith("（甲 AI）")
    g.talk.refuse("PR-01001", "private", "8", BOB)
    assert len(lk.sent) == 1 and [x["did"] for x in g.st.tail("refused", 0)].count("再问，没回") == 2


def t_queue_null_byte():
    """一条带空字符的消息，不能把后面的都卡住。"""
    g, lk, ag = world()
    queue.put(g.st, "PR-01001", "colleague", "坏\0的")
    assert "\0" not in "".join(m["text"] for m in g.st.read("queue").values())
    real = ag.create
    ag.create = lambda req, t, p: (_ for _ in ()).throw(ValueError("embedded null byte")) if req == "PR-01001" else real(req, t, p)
    queue.put(g.st, "POOL", "stage", "后面的")
    g.pump.run()
    assert [r for r, _ in ag.got] == ["POOL"]


def t_audit_mentions():
    """只是读、搜、记笔记的不告警；真往外发的，换个写法也要拦。"""
    send = "user-lark-cli im send 1 你好"
    for c in ("cd /w; user-lark-cli im send --help | grep -iE '@|at user' | head -8", "user-lark-cli im reply -h 2>&1", "user-lark-cli im send --help",
              "grep -rn 'user-lark-cli im send' pm | head", "cat a.md | grep \"user-lark-cli im send\"",
              "cat > n.md <<'E'\n不要运行 %s\nE\nls" % send, "cat <<'E' >> n.md\n%s\nE" % send,
              "cd /w; python3 -I - <<'E'\ns=open('n.md').read()\nopen('n.md','w').write(s+'不要运行 user-lark-cli im send（连 --help 也会）')\nE\nsed -n 1,9p n.md"):
        assert not bypass(c), c
    for c in (send, "cd /w && " + send, "user-lark-cli im send --help; " + send, "user-lark-cli im send 1 --help 怎么用", "user-lark-cli im send 1 '看 --help'",
              "grep -n x a.md; " + send, "grep x a | xargs -I{} user-lark-cli im send 1 {}", "grep \"$(%s)\" a" % send,
              "cat > n.md <<'E'\n记一笔\nE\n" + send, "cat > a.sh <<'E'\n%s\nE\nbash a.sh" % send, "bash <<'E'\n%s\nE" % send, "cat <<'E' | sh\n%s\nE" % send,
              "cat > n.md <<E\n$(%s)\nE" % send, "python3 - <<'E'\nimport subprocess\nsubprocess.run('%s', shell=True)\nE" % send,
              "python3 - <<'E'\nimport os\nos.system('%s')\nE" % send, "python3 - <<'E'\nopen('a.sh','w').write('%s')\nE\nsh a.sh" % send,
              "user-lark-cli im send 1 \"$(cat <<'E'\n你好\nE\n)\"", "posthog-cli api call dashboard-delete '{}'"):
        assert bypass(c), c


def t_alert_urgent():
    """要使用者动手的加急，只是告诉一声的不加急。"""
    g, lk, ag = world()
    g.alert("还没送到，在重试", "不用重发。")
    assert not lk.urgents
    g.alert("停下了", "看一眼", "red", urgent=True)
    assert lk.urgents == [lk.cards[-1]["id"]]


def t_stuck_alert():
    g, lk, ag = world()
    def boom(why):
        def f(): raise ValueError(why)
        return f
    t, n = time.time(), len(lk.cards)
    for s in range(0, 296, 5):
        g.every("pump", 5, boom("embedded null byte"), t + s)
    assert len(lk.cards) == n                                          # 没满 5 分钟不说
    for s in range(300, 900, 5):
        g.every("pump", 5, boom("embedded null byte"), t + s)
    assert len(lk.cards) == n + 1 and lk.urgents[-1] == lk.cards[-1]["id"] and "送给助理" in lk.cards[-1]["body"] and "null byte" in lk.cards[-1]["body"]
    for s in (900, 1300):                                              # 同一个原因的别的步骤不再说；原因不同的要说
        g.every("comments", 20, boom("embedded null byte"), t + s)
        g.every("pool", 300, boom("没权限"), t + s)
    assert len(lk.cards) == n + 2 and "没权限" in lk.cards[-1]["body"]
    ok = lambda: None                                                 # noqa: E731
    g.every("pump", 5, ok, t + 1400); g.every("comments", 20, ok, t + 1400)
    assert len(lk.cards) == n + 2                                      # 还有没好的
    g.every("pool", 300, ok, t + 1700)
    assert len(lk.cards) == n + 3 and lk.cards[-1]["title"] == "恢复了" and lk.cards[-1]["id"] not in lk.urgents and not g.broken
    g.every("groups", 3600, boom("偶尔一次"), t + 5000); g.every("groups", 3600, ok, t + 9000)
    assert len(lk.cards) == n + 3                                      # 只错一次的不打扰


def t_images_and_links():
    g, lk, ag = world()
    k, d = g.talk, tempfile.mkdtemp(dir=TMP.name)
    pic = os.path.join(d, "a.png")
    open(pic, "wb").close()
    refused(5, k.say, "PR-01001", "按哪个？", ask=True, options=["甲", "乙"], images=[("PRD 3.2", d + "/没有.png")])
    refused(5, k.say, "PR-01001", "按哪个？", ask=True, options=["甲", "乙"], images=[("PRD 3.2", pic)] * 6)
    assert not k.open_asks() and not lk.sent
    k.say("PR-01001", "按哪个？", ask=True, options=["甲", "乙"], images=[("PRD 3.2", pic)])
    p = lk.sent[-1]
    assert p["reply_to"] == lk.cards[-1]["id"] and pic in p["text"] and "PRD 3.2" in p["text"] and "1 张" in lk.cards[-1]["body"]
    assert not g.router.self_chat(msg(re.sub(r"!\[.*?\)", "[Image]", p["text"]), parent=lk.cards[-1]["id"], typ="POST"))      # 自己贴的图不当成他的回复，账本还没记上也一样
    assert "Q1" in k.open_asks() and not g.st.read("queue")
    g.event(msg("A", parent=str(lk.n)))                              # 引用那条图来回，也认得是哪道题
    assert not k.open_asks()
    g.pump.run()
    lk.sent.clear()
    refused(5, k.send, "PR-01001", "改了。\n\n![3.2](%s/没有.png)" % os.path.relpath(d), reply_to="6")
    refused(7, k.send, "PR-01001", "改了 1 处。\n\n![PRD 3.2](%s)" % os.path.relpath(pic), reply_to="6")
    assert "［图 1　PRD 3.2］" in lk.cards[-1]["body"] and "](" not in lk.cards[-1]["body"] and lk.sent[-1]["reply_to"] == lk.cards[-1]["id"]
    g.event(msg("发", parent=lk.cards[-1]["id"]))
    assert os.path.realpath(pic) in os.path.realpath(re.search(r"<(.+?)>", lk.sent[-1]["text"])[1]) and lk.sent[-1]["reply_to"] == "6"
    lk.fail["send"] = LarkError("传不上")
    assert "图没贴上" in k.say("PR-01001", "按哪个？", ask=True, options=["甲", "乙"], images=[("PRD 3.2", pic)]) and k.open_asks()
    u = "https://x.larksuite.com/docx/AbC"
    assert T.bold("草稿写好了，请你看：" + u) == "**草稿写好了，请你看：**" + u and T.bold("改好了") == "**改好了**"
    assert T.bold(u) == u and T.bold("看 [这篇](%s) 第 3 节" % u) == "**看** [这篇](%s) **第 3 节**" % u


def t_auth_error_escapes():
    g, lk, ag = world()
    lk.fail["rows"] = AuthError("失效")
    try:
        g.every("x", 0, g.scan_pool, time.time())
    except AuthError:
        pass
    else:
        raise AssertionError("登录失效被吞了")
    for s in ("error: session invalid (HTTP 401) … — run: user-lark-cli auth login", "IDENTITY_CHANGED"):
        assert AUTH_RE.search(s)
    assert UNSURE_RE.search("write outcome unknown: minutes x got HTTP 502")


def t_tidy():
    g, lk, ag = world()
    ag.live = {r: {"id": "a-" + r, "status": "idle"} for r in ("PR-01001", "PR-07777", "POOL")}
    g.tidy()
    assert set(ag.live) == {"PR-01001", "POOL"}
    assert not g.st.read("parked")                                  # 不跟的不用再叫醒


def t_idle_archived_then_woken():
    """闲置满 1 小时的归档；来消息叫醒原来那个，不新建。"""
    g, lk, ag = world()
    now = time.time()
    row = lambda sec, **k: dict({"id": "a-PR-01001", "status": "idle", "at": now - sec}, **k)      # noqa: E731
    for a in (row(3500), row(9999, status="running"), row(9999, held=True), row(9999, at=0)):       # 没到点、在干活、后台有活、时间认不出来
        ag.live = {"PR-01001": a}
        g.tidy(now)
        assert ag.live, a
    ag.live = {"PR-01001": row(3700)}
    t = queue.put(g.st, "PR-01001", "stage", "还没送的")
    g.tidy(now)
    assert ag.live                                                  # 有消息排着
    g.pump._drop(t)
    g.cfg["agent"]["archive_min"] = 0
    g.tidy(now)
    assert ag.live                                                  # 关掉了
    g.cfg["agent"]["archive_min"] = 60
    g.tidy(now)
    assert not ag.live and g.st.read("parked") == {"PR-01001": "a-PR-01001"}

    made, ag.create = [], lambda *a: made.append(a) or "a-new"
    ag.got = []
    queue.put(g.st, "PR-01001", "owner", "接着做")
    g.pump.run(now)
    assert not made and len(ag.got) == 1 and "接着做" in ag.got[0][1] and "重读" in ag.got[0][1], ag.got
    assert not g.st.read("parked") and not lk.cards[1:]


def t_wake_failed_creates_new():
    """叫不醒：记着重试，下一次新建；Paseo 断了不算，编号留着。"""
    g, lk, ag = world()
    now = time.time()
    for err, left in ((PaseoDown("断了"), True), (AgentError("没有这个会话"), False)):
        with g.st.edit("parked") as d:
            d["PR-01001"] = "a-old"
        def send(aid, text, e=err): raise e
        ag.send = send
        t = queue.put(g.st, "PR-01001", "stage", "一条 %s" % left)
        g.pump.run(now)
        assert g.st.read("queue")[t]["state"] == "queued" and bool(g.st.read("parked")) == left
        if left:
            g.pump._drop(t)
    g.pump.run(now + 60)
    assert "PR-01001" in ag.live and any("一条 False" in x for _, x in ag.got)


def t_archive_workspace():
    """归档会话时侧栏那条也收；同一个工作区还有别的会话就留着。"""
    ag, ran = Agents(settings.load()), []
    ag._run = lambda *a, **k: ran.append(a) or ""
    for other, want in ((None, False), ("2026-12-29T10:00:00.000Z", True)):
        ran.clear()
        ag._json = lambda *a, o=other, **k: [{"id": "x", "workspaceId": "w1", "archivedAt": None}, {"id": "y", "workspaceId": "w1", "archivedAt": o}]
        ag.archive("x")
        assert ran[0] == ("archive", "x") and (("workspace", "archive", "w1") in ran) == want, ran


# ================================ 文字、配置、规则
def t_text():
    assert T.problems("请 12 月 29 日 15:00 前确认旧仓位规则。") == []
    for bad in ("", "尽快看下", "看 /Users/x/a.png", "行。另外，还有一件事", "\n".join("%d. a" % i for i in range(1, 8))):
        assert T.problems(bad), bad
    for bad in ("Kaki 你好，让我来说明一下旧仓位。", "【PR-01001 旧仓位】\n好的，我来看一下。", "感谢反馈！已改。", "好的，下面我来说明。",
                "已改。希望对你有帮助", "还有其他问题吗？", "糟糕，收益显示 0。", "好像出了点问题", "值得注意的是旧仓位不变。"):
        assert T.problems(bad), bad
    for ok in ("你好", "Kaki 你好，打扰一下，关于你问的旧仓位：按老算法。", "已改。有问题随时找我。", "已改。如有疑问随时联系我。", "你好，旧仓位按老算法。", "【PR-01001 旧仓位】\nKaki 你好，旧仓位按老算法。", "Kaki 早～ 旧仓位按老算法，谢谢。", "生产后台还有别的入口吗？", "还有别的服务要一起发吗？", "好的，按 A 做，PRD 3.2 已改。", "收到，旧仓位按老算法。", "关于我们页面的文案改好了。", "页面提示「如有疑问请联系客服」保留。", "用户随时可以平仓。", "历史资料，没核实。",
               "下面三处改了：\n1. 甲\n2. 乙\n3. 丙", "需要研发确认接口字段，12 月 29 日 15:00 前。", "你好页的文案不改。"):
        assert T.problems(ok) == [], (ok, T.problems(ok))
    adhd = os.path.join(ROOT, "skills/FameexPM/reference/i-have-adhd")
    assert os.path.exists(adhd + "/LICENSE") and "i-have-adhd" in open(adhd + "/SKILL.md", encoding="utf-8").read()
    assert T.problems(route.HELP) == []                             # 网关自己的话也照这个
    assert T.ai_signed("好的（Loki AI）") and T.ai_signed("【甲 AI】\n好") and not T.ai_signed("我们聊聊 AI")
    assert pool.req_ids("pr 1234、PR-01234、TR-00012") == ["PR-01234", "TR-00012"]


def t_settings():
    assert settings.unknown({"knowledge": {"wiki_url": "x"}, "_说明": 1}) == []
    assert len(settings.unknown({"knowlege": {}, "agent": {"max_running": "3"}})) == 2


def t_device_choice():
    app = settings.DEFAULTS["app"]
    A = {"platform": "android", "id": "A", "name": "安卓", "kind": "device", "target": "mobile", "booted": True}
    I = dict(A, platform="ios", id="I", name="iPhone")
    E = dict(A, id="emulator-5554", kind="emulator")
    c = lambda rows, miss="", **kw: device.choose(rows, dict(app, **kw), miss)      # noqa: E731
    assert c([I, A])[0]["id"] == "A" and c([I, E])[0]["id"] == "I"
    assert c([])[0] is None and c([E])[0] is None and c([dict(A, booted=False)])[0] is None
    got, notes = c([I], "没装 Xcode")
    assert got is None and "Xcode" in notes[0]
    assert c([A, dict(A, id="B")], serial="B")[0]["id"] == "B" and c([A], prefer=["emulator"])[0] is None
    refused(1, c, [], prefer=["android"])


def t_device_lease():
    g, lk, ag = world()
    calls, old = [], (device.connected, device.run, device.start_emulator, device.stop_emulator, device.booted)
    device.connected = lambda: ([], [])
    device.run = lambda *a, **k: (calls.append(a), (0, "", ""))[1]
    device.start_emulator, device.stop_emulator, device.booted = lambda c: calls.append("开"), lambda: calls.append("关"), lambda: True
    try:
        d = device.take(g.cfg, g.st, "PR-01001")
        assert d["id"] == device.SERIAL and "模拟器" in device.show(g.cfg, d) and "pr01001" in device.show(g.cfg, d)
        device.take(g.cfg, g.st, "PR-01001"); assert calls.count("开") == 1
        refused(10, device.take, g.cfg, g.st, "PR-01002")
        assert not device.release(g.st, "PR-01002")
        late = time.time() + 3600
        assert not device.reap(g.cfg, g.st, {"PR-01001": {"status": "running"}}, {"running"}, late)
        assert not device.reap(g.cfg, g.st, {}, {"running"})
        assert device.reap(g.cfg, g.st, {"PR-01001": {"status": "idle"}}, {"running"}, late) and "关" in calls and not g.st.read("device")

        def boom(c):
            raise Refused(1, "起不来")
        device.start_emulator = boom
        refused(1, device.take, g.cfg, g.st, "PR-01001"); assert not g.st.read("device")
    finally:
        device.connected, device.run, device.start_emulator, device.stop_emulator, device.booted = old


def t_data_read_only():
    for q in ("drop table x", "insert into x", " alter table"):
        try:
            data.sql(settings.load(), "test", q)
        except LarkError as e:
            assert "只能查" in str(e)
        else:
            raise AssertionError(q)
    for c in ("posthog-cli api call insight-create '{}'", "posthog-cli api call --confirm x", "posthog-cli api call --project-id 1 feature-flag-delete '{}'"):
        assert data.WRITE_RE.search(c), c
    for c in ("posthog-cli api call --json execute-sql '{}'", "posthog-cli api call query-trends '{}'", "posthog-cli login"):
        assert not data.WRITE_RE.search(c), c


def t_posthog_own_account():
    cfg, seen, old = settings.load(), [], data.subprocess.run
    os.environ["POSTHOG_CLI_API_KEY"] = "别人的"

    class R:
        returncode, stderr = 0, ""

    def fake(a, **k):
        seen.append(k["env"])
        r = R()
        r.stdout = '{"results":[{"id":"o1","name":"FameEX"},{"id":"o2","name":"FameEX(PRE)"}]}' if "organizations-list" in a else \
            '[{"id": %d}]' % (1 if "o1" in a else 2) if "projects-get" in a else '{"results":"c\\n5"}'
        return r
    data.subprocess.run = fake
    try:
        assert data.project(cfg, "prod") == 1 and data.project(cfg, "pre") == 2
        rows = data.check(cfg, world()[0].st)
        assert [ok for _, ok, _ in rows] == [True, True, False] and "邀请你" in rows[2][2]
        assert not any("POSTHOG_CLI_API_KEY" in e for e in seen)
    finally:
        data.subprocess.run = old
        del os.environ["POSTHOG_CLI_API_KEY"]


def t_config_put():
    p = settings.local_path()
    try:
        settings.put("knowledge.wiki_url", "https://x/wiki/A")
        settings.put("agent.max_running", "5"); settings.put("web.headed", "true")
        assert settings.get("agent.max_running") == 5 and settings.get("web.headed") is True and settings.get("web.pre")
        assert oct(p.stat().st_mode)[-3:] == "600"
        for k, v in (("knowlege.x", "1"), ("web", "x"), ("web.headed", "也许"), ("agent.max_running", "多")):
            try:
                settings.put(k, v)
            except (KeyError, ValueError):
                continue
            raise AssertionError("没拦住 %s" % k)
        assert settings.unknown(settings.read_local()) == []
    finally:
        p.unlink()


def t_wiki_command():
    g, lk, ag = world()
    tok, old = "W" * 27, g.cfg["knowledge"]["wiki_url"]
    read = lk.read

    def fake(*a, **k):
        if a[:2] == ("wiki", "node-get"):
            if a[2] != tok and a[2] not in old:
                raise LarkError("no permission")
            return {"title": "规则", "url": "https://x.larksuite.com/wiki/" + a[2]}
        return {"can": {"edit": a[2].endswith(tok)}} if a[1] == "perm-me" else read(*a, **k)
    lk.read = fake
    try:
        g.event(msg("#知识库")); assert "只能看" in lk.cards[-1]["body"]
        g.event(msg("#知识库 https://x.larksuite.com/wiki/" + "Z" * 27)); assert "用不了" in lk.cards[-1]["title"] and g.cfg["knowledge"]["wiki_url"] == old
        g.event(msg("#知识库 https://example.com/a")); assert "用不了" in lk.cards[-1]["title"]
        g.event(msg("#知识库 https://x.larksuite.com/wiki/%s?from=a" % tok))
        assert "换好了" in lk.cards[-1]["title"] and settings.get("knowledge.wiki_url").endswith(tok) and g.cfg["knowledge"]["wiki_url"].endswith(tok)
        g.event(msg("#知识库里追踪委托怎么算")); assert len(g.st.read("queue")) == 1
    finally:
        settings.local_path().exists() and settings.local_path().unlink()


def t_kb():
    g, lk, ag = world()
    docs = {"root": [{"title": "业务规则现状", "nodeToken": "R", "spaceId": "S"}], "R": [{"title": "合约", "nodeToken": "P", "spaceId": "S", "url": "u/P"}]}

    class L(FakeLark):
        def read(self, *a, **k):
            if a[1] == "node-get":
                return {"spaceId": "S"}
            if a[1] == "node-list":
                return {"nodes": docs["R" if a[-1] == "R" else "root"]}
            if a[1] == "search":
                raise LarkError("搜索接口挂了")

        def doc(self, u): return "- 追踪委托不填激活价格时立即激活" if u == "u/P" else ""
    k = kb.KB(g.cfg, L(), g.st)
    rows = k.search("追踪委托 激活价格")
    assert rows[0]["level"] == "现行规则" and "立即激活" in rows[0]["lines"][0] and any(r["where"] == "读不到" for r in rows)
    assert "没有记录" in kb.KB.show([])


def _repos():
    d = tempfile.mkdtemp(dir=TMP.name)
    o, c = os.path.join(d, "o"), os.path.join(d, "c")
    run = lambda *a, at=o: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", at] + list(a), check=True, capture_output=True)   # noqa: E731
    def rel(text, tag=None):
        with open(os.path.join(o, "a.txt"), "w") as f:
            f.write(text)
        run("add", "."); run("commit", "-qm", text)
        if tag:
            run("tag", "-a", tag, "-m", "说明 " + tag)
    os.mkdir(o); run("init", "-q", "-b", "main"); rel("1", "v1.0.9")
    subprocess.run(["git", "clone", "-q", o, c], check=True, capture_output=True)
    return c, rel


class _Run:
    """假的安装、自检、常驻任务。"""
    def __init__(self, fail=""): self.fail, self.got = fail, []

    def __call__(self, *a):
        self.got.append(" ".join(a))
        return subprocess.CompletedProcess(a, 1 if self.fail and self.fail in self.got[-1] else 0, "", "")


def _txt(c): return open(os.path.join(c, "a.txt")).read()


def t_update_and_back():
    st, (c, rel) = Store(), _repos()
    r = _Run(); u = update.Updater(st, c, r, lambda t: True)
    assert u.update()[0] is False and not r.got
    rel("没打版本号")
    assert u.update()[0] is False and _txt(c) == "1"                 # main 上的半成品不装
    rel("2", "v1.0.10")                                              # 10 比 9 新，不能按文字比
    did, m = u.update()
    assert did and _txt(c) == "2" and "说明 v1.0.10" in m and any("service.sh restart" in x for x in r.got)
    assert "退回" in u.back() and _txt(c) == "1"
    assert u.update(auto=True)[0] is False and _txt(c) == "1"        # 手动退回的，自动更新不再装它
    rel("3", "v1.1.0")
    assert u.update(auto=True)[0] and _txt(c) == "3"


def t_update_bad_version_rolls_back():
    for fail, alive in (("tests/run.py", True), ("", False)):
        st, (c, rel) = Store(), _repos()
        with st.edit("update") as d:
            d.clear()
        rel("坏的", "v2.0.0")
        r = _Run(fail); u = update.Updater(st, c, r, lambda t, a=alive: a)
        try:
            u.update(auto=True)
            raise AssertionError("坏版本装上了")
        except LarkError as e:
            assert "已退回" in str(e)
        assert _txt(c) == "1" and st.read("update")["skip"] == "v2.0.0"
        assert u.update(auto=True)[0] is False
    with open(os.path.join(c, "a.txt"), "w") as f:
        f.write("自己改的")
    try:
        u.update()
        raise AssertionError("改过的文件被盖掉了")
    except LarkError as e:
        assert "被改过" in str(e) and _txt(c) == "自己改的"


def t_scrub():
    T1 = "2026-12-28 00:15:21,119 "
    secret = ("张三", "乙", "提币", "13800138000", "abc@x.com", "Doc123AAAAAAAAAAAAAAAAAAAA", "phc_abcdefgh1234", "hunter2", "7000000000000000001")
    for s in (T1 + "WARNING 提醒没发出去：提币 PR-1（code 1 张三说：提币限额 https://x.com/docx/Doc123AAAAAAAAAAAAAAAAAAAA）", T1 + "INFO 使用者 张三，在跟 2 个需求",
              T1 + "ERROR 飞书读不到：im messages：token=hunter2 abc@x.com 13800138000 7000000000000000001", "pm.lark.LarkError: im send：提币给乙 phc_abcdefgh1234", "    提币限额是多少", '{"text": "提币 hunter2"}'):
        out = update.scrub(s, ("张三",))
        assert not any(x in out for x in secret), out
    assert update.scrub(T1 + "WARNING 长连接断了，20 秒后重连") == T1 + "WARNING 长连接断了，20 秒后重连"
    assert "KeyError" in update.scrub("KeyError: 'id'") and "gateway.py" in update.scrub('  File "/Users/zhang/x/pm/gateway.py", line 3, in run')


def t_report():
    st = Store()
    with st.edit("queue") as d:
        d["x"] = {"req": "PR-01001", "text": "聊天原文", "state": "queued", "tries": 2}
    out = update.report(settings.load(), st, os.path.join(TMP.name, "r.txt"))
    s = open(out, encoding="utf-8").read()
    assert "聊天原文" not in s and "排队：1 条" in s and oct(os.stat(out).st_mode)[-3:] == "600"


def t_reply_in_thread():
    g, lk, ag = world()
    with g.st.edit("chat_types") as d:
        d.update({GROUP: "group", "77": "p2p"})
    s = lambda t, **k: (g.talk._out(dict({"req": "PR-01001", "text": t}, **k)), lk.sent[-1]["thread"])[1]   # noqa: E731
    assert s("旧仓位不动。", reply_to="5") is True                    # 群里的提问：回进话题
    assert s("旧仓位不动，按老算法。", reply_to="p2p-msg") is False    # 私聊：照常引用
    assert s("旧仓位规则补进 PRD 了。", chat=GROUP) is False
    lk.fail["chat_of"] = LarkError("查不到")
    assert s("旧仓位先不动。", reply_to="6") is True


def t_flowchart():
    sys.path.insert(0, os.path.join(ROOT, "skills/FameexPM/scripts"))
    import flow
    doc = open(os.path.join(ROOT, "skills/FameexPM/reference/flowchart.md"), encoding="utf-8").read()
    raw = re.search(r"```json\n(.*?)```", doc, re.S).group(1)
    bad, crossed, made = flow.build(json.loads(raw))
    assert not bad and not crossed and made, bad
    ids = {n["id"] for n in made[0]}
    for n in made[0]:
        c = n["info"].get("connectorV2")
        assert not c or {c["startObject"]["objectId"], c["endObject"]["objectId"]} <= ids
    broken = json.loads(raw)
    broken["links"] = [e for e in broken["links"] if e.get("text") != "否"]
    assert any("判断至少要有两条线" in b for b in flow.build(broken)[0])
    two = json.loads(raw)
    two["stages"][0]["rows"].append([{"id": "end2", "lane": "f", "kind": "end", "text": "结束"}])
    two["links"].append({"from": "user", "to": "end2"})
    assert any("只放一个「结束」" in b for b in flow.build(two)[0])
    tied = json.loads(raw)
    tied["links"].append({"from": "tip", "to": "read"})
    assert any("补充说明不连线" in b for b in flow.build(tied)[0])
    old = dict(json.loads(raw), subflows=[{}])
    assert any("子流程不画在主图右边" in b for b in flow.build(old)[0])


def t_prompts_and_docs():
    g, lk, ag = world()
    for r in ("POOL", "REVIEW", "PR-01001"):
        assert "{{" not in g.prompt_for(r)[1]
    bad = re.compile(r"\d+\.\d+\.\d+\.\d+|密码\s*[`:：]|sshpass|lark-cli(?<!user-lark-cli)|Loki")
    for d, _, fs in os.walk(ROOT):
        if any(x in d for x in (".git", "/state", "/logs", "/tests", "__pycache__")):
            continue
        for f in fs:
            if f.endswith((".md", ".py", ".sh", ".json")) and f != "local.json":
                t = open(os.path.join(d, f), encoding="utf-8").read()
                m = bad.search(t)
                assert not m, "%s 里有「%s」" % (os.path.join(d, f), m.group(0))
    for d, _, fs in os.walk(os.path.join(ROOT, "skills")):
        for f in fs:
            for link in re.findall(r"\]\(([^)]+\.md)\)", open(os.path.join(d, f), encoding="utf-8").read()):
                assert os.path.exists(os.path.join(d, link)), link


def t_captcha_self_pass():
    """验收遇到验证自己过，是整个项目的规矩：每个入口都要写着，三个环境都算。"""
    for f in ("workspace/AGENTS.md", "prompts/agent_init.md", "skills/FameexPM/reference/web.md"):
        rows = [x for x in open(os.path.join(ROOT, f), encoding="utf-8").read().splitlines() if "点图标" in x]
        assert any("自己过" in x and "TEST、PRE、生产" in x for x in rows), f
    for f in ("stages/08-accept.md", "stages/09-release.md", "reference/app.md"):
        rows = [x for x in open(os.path.join(ROOT, "skills/FameexPM", f), encoding="utf-8").read().splitlines() if "点图标" in x]
        assert any("自己过" in x and "不找产品" in x for x in rows), f


def main():
    want, bad, n = sys.argv[1] if len(sys.argv) > 1 else "", 0, 0
    for name, f in list(globals().items()):
        if name.startswith("t_") and want in name:
            n += 1
            try:
                f()
            except Exception:  # noqa: BLE001
                bad += 1
                print("没过 %s\n%s" % (name, "".join(traceback.format_exc().splitlines(True)[-6:])))
    print("自检 %d 项，没过 %d 项" % (n, bad))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
