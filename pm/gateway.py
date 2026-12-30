"""网关：一个常驻进程。一条长连接收消息，一个循环干别的（读评论、看需求池、送话、催、补漏）。"""
from __future__ import annotations

import datetime
import json
import logging
import os
import re
import subprocess
import sys
import threading
import time
from queue import Empty, Queue

from pm import clock, data, device, identity, pool, queue, settings
from pm import text as T
from pm.agents import BUSY, AgentError, Agents
from pm.board import BATCH, BY_STATUS
from pm.kb import KB
from pm.lark import AuthError, Lark, LarkError
from pm.prompt import render, rel
from pm.review import REQ as REVIEW
from pm.route import HELP, Router, review_task
from pm.store import Store
from pm.talk import Talk

log = logging.getLogger("fpm")
EVENTS = "im.message.receive_v1,drive.notice.comment_add_v1,minutes.minute.generated_v1"
# 绕过 pm.py 直接往外写的命令：agent 不该用，发现了告诉使用者。名字像、其实只读的（card-read、+messages-mget）不算
BYPASS_RE = re.compile(r"user-lark-cli\b(?:\s+--?\S+(?:\s+\S+)?)*?\s+(?:im\s+(?:send|reply|card(?!-read\b)|urgent(?!-status\b)|forward|merge-forward|edit|delete|\+messages-(?!(?:mget|search|read-status|resources-download)\b)\w+)|"
                       r"group\s+(?:post|topic|dissolve|remove-members)|(?:docs|drive)\s+\+?(?:comment-(?:add|reply)|add-(?:comment|reply)|reply-(?:add|update))\b|mail\s+(?:send|reply|reply-all|forward|send-draft)|"
                       r"task\s+comment\b|base\s+(?:update|add|delete-record))\b")
# 只是提到、不会执行的文字，查之前先去掉：看帮助、搜索的关键词、写进笔记的内容。拿不准的一律留着照查
HELP_RE = re.compile(BYPASS_RE.pattern + r"\s+(?:--help|-h)(?=\s*(?:$|[\n;|&)]|\d?>))")
HEREDOC_RE = re.compile(r"^(?P<head>[^\n]*?)<<-?[ \t]*(?P<q>['\"]?)(?P<end>\w+)(?P=q)(?P<rest>[^\n]*)\n(?P<body>.*?)\n[ \t]*(?P=end)[ \t]*(?=\n|$)", re.S | re.M)
SEARCH_RE = re.compile(r"(?:^|(?<=[\n;|&(]))\s*(?:[ef]?grep|rg)\b(?:'[^']*'|\"[^\"`$]*\"|[^'\"\n;|&])*")
NOTE_RE = re.compile(r">\s*['\"]?[^\s'\";|&]+\.(?:md|txt|json|csv|html|xml)\b")
RUNS_RE = re.compile(r"subprocess|popen|system|exec|spawn|\bpty\b|__import__|importlib|\.(?:sh|py|js|command)\b", re.I)


def _heredoc(m):
    head, rest, body = re.split(r"[;|&]", m["head"])[-1].strip(), m["rest"], m["body"]
    if "|" in rest or not m["q"] and re.search(r"`|\$\(", body):       # 接着交给别的命令；没加引号的会先执行里面的 $(…)
        return m[0]
    note = re.match(r"cat\b", head) and NOTE_RE.search(head + rest)
    code = re.match(r"(?:\S*/)?python3?\b", head) and not RUNS_RE.search(body)      # 只读写文件的小脚本，跑不了别的命令
    return "%s<<%s\n%s" % (m["head"], rest, m["end"]) if note or code else m[0]


def bypass(cmd):
    """这条命令有没有绕过 pm.py 往外写。只看真会执行的部分。"""
    s = HEREDOC_RE.sub(_heredoc, cmd)
    s = SEARCH_RE.sub(lambda m: re.sub(r"'[^']*'|\"[^\"]*\"", "''", m[0]), s)
    return bool(BYPASS_RE.search(HELP_RE.sub("", s)) or data.WRITE_RE.search(s))


# 哪一步坏了，告诉使用者时怎么说
STEPS = {"pump": "把消息送给助理这一步", "comments": "读任务评论这一步", "pool": "读需求池这一步", "groups": "找需求群这一步", "board": "更新看板这一步",
         "reconcile": "补漏消息这一步", "wakes": "到点叫醒这一步", "urgents": "补发加急这一步", "audit": "检查绕过这一步", "飞书": "连飞书这一步"}
# 需求池状态变到这里，agent 要做什么（对应 SKILL 里的阶段）
STAGE_DO = {
    "待调研": "新需求：按第 1 步查重、找缺口，给产品一页小结和建议。",
    "调研中": "按第 2 步调研：现在的规则、竞品、数据，列方案让产品选。",
    "产品设计中": "按第 3 步写 PRD：先把没定的规则一次问清，再起草、自查。",
    "UI设计中": "按第 4 步跟设计：设计任务建了没有、设计稿和 PRD 对不对得上。",
    "待评审": "按第 5 步备评审：先对 PRD 跑一遍自查清单，缺口列给产品，再备邀请和群里的材料。",
    "待排期": "评审过了，按第 5 步「会后」：先看需求群里发过「评审完成」没有，没发就现在起草（评审视频、prd、请排期、@ 参会的人）；再看 Todo 清完没有、PRD 的评审记录和变更日志补上没有。",
    "研发中": "按第 6 步：盯需求群里问产品的问题。",
    "待测试": "按第 7 步：准备演示要看的重点，收测试的待确认项。",
    "TEST测试中": "按第 7 步：收测试的待确认项和遗留 Bug，一次给产品定。",
    "PRE测试中": "按第 8 步：从 PRD 生成验收文档，先走一遍，截图，标出不一致的。",
    "验收中": "按第 8 步：从 PRD 生成验收文档，先走一遍，截图，标出不一致的。",
    "待上线": "按第 9 步：核对上线范围有没有夹带、有没有漏，起草上线通知。",
    "APP待发版": "按第 9 步：另外核对 App 的下载、更新和更新内容。",
    "已上线": "按第 9 步做生产检查；产品验收后，按第 10 步起草「这次改了哪几条规则」给他确认。",
    "APP已发版": "按第 9 步做生产检查（App 的下载、更新）；产品验收后，按第 10 步起草规则变更给他确认。",
}


def notify_mac(title, body):
    """飞书不通时唯一能说话的地方。"""
    subprocess.run(["osascript", "-e", "on run a", "-e", "display notification (item 2 of a) with title (item 1 of a) sound name \"Basso\"",
                    "-e", "end run", title, body], capture_output=True)


def as_event(h):
    """读历史、搜索拿到的一条 → 和长连接推来的一样的格式。"""
    return {"type": "im.message.receive_v1", "gap": True, "messageId": h["id"], "chatId": h["chatId"], "fromId": h["fromId"], "msgType": h["typeName"], "text": h.get("text"),
            "createTime": h["createTime"], "rootId": h.get("rootId"), "parentId": h.get("parentId"), "atUserIds": h.get("atUserIds") or []}


class Gateway:
    def __init__(self, cfg=None, lark=None, agents=None, st=None):
        self.cfg = cfg or settings.load()
        self.st = st or Store()
        self.lark = lark or Lark(self.cfg["tools"]["lark"])
        self.ag = agents or Agents(self.cfg)
        self.inbox, self.proc, self.timers, self.reqs = Queue(), None, {}, {}
        self.connected, self.ready, self.gap = 0.0, False, None      # gap：正在后台补漏的线程
        self.jobs = {}                  # 其他在后台读的：名字 → 线程
        self.broken = {}                # 哪一步连着失败 → {"since", "n", "why", "told"}

    # ================================ 开工
    def start(self):
        self.me = identity.ensure(self.lark, self.st, fresh=True)
        self.sig = identity.signature(self.cfg, self.me)
        self.self_id = self.lark.self_chat()
        self.talk = Talk(self.cfg, self.lark, self.st, self.me, self.sig)
        self.router = Router(self.cfg, self.lark, self.st, self.me, self.talk, self.ag, lambda: self.reqs)
        self.pump = queue.Pump(self.cfg, self.st, self.ag, self.prompt_for, self.alert)
        self.fix_done_at()
        self.scan_pool()
        self.timers["pool"] = time.time()
        self.ready = True
        log.info("使用者 %s，在跟 %d 个需求", self.me["name"], len(self.reqs))

    def alert(self, title, body, color="orange", urgent=False):
        """urgent = 要使用者动手才能往下走的；只是告诉一声的不加急。"""
        try:
            self.talk.card(title, body, color, urgent=urgent)
        except LarkError as e:
            log.warning("提醒没发出去：%s（%s）", title, e)
            notify_mac(title, body[:200])

    def step(self, name, err=None, now=None):
        """一步做成了 / 没做成。连着没做成满 say.stuck_min 分钟就加急告诉使用者，同一次故障只说一次，好了再说一声。"""
        now, mins = now or time.time(), self.cfg["say"]["stuck_min"]
        if err is None:
            b = self.broken.pop(name, None)
            if b and b["told"] and not any(x["told"] for x in self.broken.values()):
                self.alert("恢复了", "**%s又正常了**\n坏了大约 %d 分钟，攒下的会接着处理，你不用做什么。" % (STEPS.get(name, "后台任务 %s " % name), (now - b["since"]) / 60), "green")
            return
        b = self.broken.setdefault(name, {"since": now, "n": 0, "why": "", "told": False})
        b.update(n=b["n"] + 1, why=re.sub(r"\s+", " ", T.PATH_RE.sub("", str(err)))[:160] or type(err).__name__)
        if b["told"] or b["n"] < 2 or now - b["since"] < mins * 60:
            return
        key = lambda x: re.sub(r"\d+", "", x["why"])[-60:]       # noqa: E731
        same = any(x["told"] and key(x) == key(b) for x in self.broken.values())      # 同一个原因的已经说过了，比如断网
        b["told"] = True
        if same:
            return
        q = sum(m["state"] == "queued" for m in self.st.read("queue").values())
        self.alert("助理卡住了", "**%s从 %s 起一直失败**\n已经试了 %d 次，还在自动重试。\n排队没送到的消息 %d 条，都留着，没有丢。\n原因：%s\n下一步：先看网络和 Paseo 是不是开着；都正常就在电脑上让 Claude 查网关日志。" % (
            STEPS.get(name, "后台任务 %s " % name), clock.fmt(self.cfg, b["since"]), b["n"], q, b["why"]), "red", urgent=True)

    def prompt_for(self, req):
        ws = self.cfg["workspace"]
        base = dict(OWNER=self.me["name"], OWNER_ID=self.me["id"], SIG=self.sig, PM="python3 -I -B %s" % rel(settings.REPO / "pm.py", ws),
                    SKILL=rel(settings.REPO / "skills/FameexPM", ws), START=self.cfg["outreach"]["start_hour"], END=self.cfg["outreach"]["end_hour"])
        if req == "POOL":
            return "需求池助理", render("pool_agent.md", **base)
        if req == REVIEW:
            return "每日复盘", render("review_agent.md", SOP_DOC=self.cfg["review"]["sop_doc"] or "没有配，不用同步", REPO=rel(settings.REPO, ws), **base)
        r = self.reqs.get(req) or pool.one(self.lark, self.cfg, req) or {"name": "", "status": "", "doc": ""}
        chats = [c for c, v in self.st.read("chats").items() if req in v.get("reqs", []) and v.get("type") == "group"]
        return "%s %s" % (req, r["name"][:40]), render(
            "agent_init.md", REQ=req, NAME=r["name"], STATUS=r["status"] or "没填", DOC=r["doc"] or "需求池里还没填",
            STAGE=BY_STATUS.get(r["status"], "收需求"), CHATS="、".join(chats) or "还没找到需求群", **base)

    # ================================ 需求池
    def scan_pool(self):
        """名下的需求、状态变化。第一次只登记，不把存量全叫起来。"""
        rows = pool.owned(self.lark, self.cfg, self.me["id"])
        tr = self.st.read("tracking")
        ended = tr.get("ended") or {}
        for r in tr.get("extra") or []:
            if r not in rows:
                x = pool.one(self.lark, self.cfg, r)
                if x:
                    rows[r] = x
        old, first = self.st.read("pool"), not self.st.read("identity").get("welcomed")
        now = {r: {"status": x["status"], "doc": x["doc"]} for r, x in rows.items()}
        extra = set(tr.get("extra") or [])
        live = {r: x for r, x in rows.items() if r not in ended and (
            r in extra or pool.phase(self.cfg, x["status"]) == "active" or self._just_done(r, x, old))}
        self.reqs = live
        if first:
            self.welcome(rows)
            with self.st.edit("identity") as d:
                d["welcomed"] = int(time.time())
        else:
            for r, x in rows.items():
                was = (old.get(r) or {}).get("status")
                if r in ended or was == x["status"] or (r in extra and r not in old):      # 刚让跟的，开工那条已经说过了
                    continue
                self.stage_change(r, x, was)
        with self.st.edit("pool") as d:
            for r, x in now.items():
                was = d.get(r) or {}
                keep = {k: v for k, v in was.items() if k == "done_at"}
                if pool.phase(self.cfg, x["status"]) == "done" and was and pool.phase(self.cfg, was["status"]) != "done":
                    keep.setdefault("done_at", time.time())         # 亲眼看到它上线才记；第一次见就已经上线的是老需求
                elif pool.phase(self.cfg, x["status"]) != "done":
                    keep = {}
                d[r] = dict(x, **keep)

    def fix_done_at(self):
        """旧版在装好后的第二次扫描，把早就上线的都记成刚上线，看板被老需求占满。去掉那一批的时间，看板会自己收进已完成。"""
        t0 = self.st.read("identity").get("welcomed")
        bad = [r for r, x in self.st.read("pool").items() if t0 and 0 <= x.get("done_at", 0) - t0 < 2 * self.cfg["poll"]["pool_sec"]]
        if bad:
            with self.st.edit("pool") as d:
                for r in bad:
                    d[r].pop("done_at", None)
            log.info("去掉 %d 个老需求记错的上线时间", len(bad))

    def _just_done(self, r, x, old):
        """刚上线的接着跟，跟到最后一次回看。安装前就上线了的不算。"""
        o = old.get(r) or {}
        if pool.phase(self.cfg, x["status"]) != "done" or x["status"] == "已取消" or not o:
            return False
        at = o.get("done_at") or (time.time() if pool.phase(self.cfg, o.get("status", "")) != "done" else 0)
        return time.time() - at < (max(self.cfg["review_days"]) + 3) * 86400

    def stage_change(self, r, x, was):
        s = x["status"]
        self.st.log("stages", {"req": r, "was": was, "now": s})
        if was is None and pool.phase(self.cfg, s) == "backlog":        # 新进池子的先由需求池助理看，不单独开 agent
            return queue.put(self.st, "POOL", "stage", "需求池新来一条，负责人是产品本人：%s %s\n来源：%s　优先级：%s\n描述：%s\n%s" % (
                r, x["name"], x["source"] or "没填", x["priority"] or "没填", x["desc"] or "没写", STAGE_DO["待调研"]), key="%s|new" % r)
        do = STAGE_DO.get(s)
        if do and pool.phase(self.cfg, s) != "backlog":
            queue.put(self.st, r, "stage", "需求池状态从「%s」变成「%s」。%s\n需求文档：%s" % (was or "没填", s, do, x["doc"] or "还没填"), key="%s|%s|%s" % (r, was, s))
        if s in ("已上线", "APP已发版"):
            for d in self.cfg["review_days"]:
                self.wake_at(r, time.time() + d * 86400, "上线满 %d 天：按第 10 步拉数据，对照当初的目标，给产品结论和建议。" % d)

    def wake_at(self, req, ts, why):
        with self.st.edit("wakes") as w:
            w["%s-%d" % (req, ts)] = {"req": req, "at": ts, "why": why}

    def welcome(self, rows):
        if not identity.is_product(self.me, rows):
            self.talk.card("装好了，但没认出你名下的需求", "**你是 %s（%s），需求池里没有负责人是你的需求**\n是产品同学：在需求池「产品负责人」填上自己，5 分钟内会认到。\n"
                           "要跟某个需求，发 `#开始 PR-01234`。" % (self.me["name"], "、".join(self.me["departments"]) or "没查到部门"), "orange")
            return
        n = len(self.reqs)
        back = sum(pool.phase(self.cfg, x["status"]) == "backlog" for x in rows.values())
        self.talk.card("%s 开工了" % self.sig, "**%s，你名下在推进的有 %d 个，都上了任务看板**\n待调研和挂起的 %d 个没放上去，要跟哪个发 `#开始 PR-01234`。\n"
                       "群里有人问到你，PRD 写明的我直接回；没写明的先来问你。\n\n%s" % (self.me["name"], n, back, HELP), "green")

    # ================================ 看板、群
    def sync_board(self):
        if not self.cfg["board"]["enabled"] or not (self.reqs or self.st.read("board").get("tasks")):    # 最后一个跟完了也要收进已完成
            return
        try:
            proj = pool.projects(self.lark, self.cfg, self.reqs)
        except LarkError as e:                      # 查不到上线日就别动看板上的日期
            log.warning("项目管理表读不到：%s", e)
            return
        old = self.st.read("board").get("tasks") or {}
        reqs = dict(self.reqs)
        seen, ended = self.st.read("pool"), set()
        for r, x in list(reqs.items()):
            reqs[r] = dict(x, done_at=(seen.get(r) or {}).get("done_at"))
        for r in old:                               # 看板上有、不跟了的：回看完、取消的收进已完成，挂起的放一边
            last, x = old[r].get("last") or {}, seen.get(r)
            if r not in reqs and last.get("group") != "已完成" and x and (pool.phase(self.cfg, x["status"]) == "done" or x["status"] == "已挂起"):
                reqs[r] = {"req": r, "name": last.get("title", r).replace(r, "", 1).strip(), "status": x["status"], "doc": x["doc"], "priority": old[r].get("prio")}
                proj.setdefault(r, {"online": last.get("due"), "risk": old[r].get("risk")})
                if x["status"] != "已挂起":
                    ended.add(r)
        n = self.talk.board.sync(reqs, proj, {r: self.talk.wait_text(r) for r in self.talk.waiting_reqs()}, self.ai_states(), ended)
        if n:
            log.info("看板改了 %d 处", n)
        if n >= BATCH:
            self.timers.pop("board", None)

    def ai_states(self):
        try:
            live = self.ag.all()
        except AgentError:
            return {}
        paused = set(self.st.read("pause").get("reqs") or [])
        return {r: "暂停" if r in paused else
                {"running": "处理中", "error": "出错"}.get((live.get(r) or {}).get("status"), "空闲") for r in self.reqs}

    def poll_comments(self):
        b = self.st.read("board")
        if not b.get("ready"):
            return
        since = time.time() - self.cfg["board"]["hot_minutes"] * 60
        hot = self.talk.waiting_reqs() | {x["req"] for x in self.st.tail("owner", since) + self.st.tail("said", since)}
        for r in self.talk.board.due_polls(hot):
            new, top = self.talk.board.new_comments(r)
            for c in new:
                self.router.comment(r, c)
            if top:
                self.talk.board.mark_seen(r, top)

    def poll_hours(self):
        """他在看板上改了工作时段。"""
        for r, all_day in self.talk.board.hours_changed():
            log.info("%s 工作时段改成%s", r, "全天" if all_day else "工作时间")
            self.router.hours_changed(r, all_day)

    def push(self, now=None):
        """设成全天的需求，隔几小时没动静就叫醒它的助理看一眼。在等产品定的、停着的、已经上线的不叫。"""
        now, gap = now or time.time(), self.cfg["board"]["push_hours"] * 3600
        full = [r for r in self.st.read("hours") if r in self.reqs and pool.phase(self.cfg, self.reqs[r]["status"]) == "active"]
        if not full or not gap:
            return
        off = self.talk.waiting_reqs() | set(self.st.read("pause").get("reqs") or []) | {m["req"] for m in self.st.read("queue").values()}
        last = dict(self.st.read("hours"))
        for n in ("owner", "said", "outbox"):
            for x in self.st.tail(n, now - gap):
                last[x["req"]] = max(last.get(x["req"], 0), x["ts"])
        for r in full:
            if r not in off and now - max(last[r], self.st.read("pushes").get(r, 0)) >= gap:
                with self.st.edit("pushes") as d:
                    d[r] = now
                queue.put(self.st, r, "wake", "全天推进，例行看一眼：笔记里的下一步、需求群、没回的人，有没有能往下推的。有就推一步；没有就停下，不用汇报。")

    def find_groups(self):
        """按需求号搜使用者在的群。一个群可以对应几个需求（群名里写了几个号）。"""
        known = {r for v in self.st.read("chats").values() if v.get("type") == "group" for r in v["reqs"]}
        for r in [x for x in self.reqs if x not in known]:
            try:
                gs = self.lark.groups(r)
            except LarkError as e:
                log.warning("搜群 %s：%s", r, e)
                continue
            with self.st.edit("chats") as c:
                for g in gs:
                    ids = [x for x in pool.req_ids(g["name"]) if x in self.reqs]
                    if r in ids:
                        e = c.setdefault(str(g["chatId"]), {"reqs": [], "since": time.time()})
                        e.update(type="group", name=g["name"], reqs=ids + [x for x in e["reqs"] if x not in ids and x in self.reqs])

    # ================================ 收消息
    def listen(self):
        """看着 user-lark-cli watch；断了重连。"""
        back = 5
        while True:
            try:
                self.proc = subprocess.Popen([self.cfg["tools"]["lark"], "watch", "--events", EVENTS, "--timeout", "0", "--exit-with-parent"],
                                             stdin=subprocess.PIPE,         # 它靠这根管子断没断来判断我们还在不在；launchd 给的是空的，会马上退出
                                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1)
                threading.Thread(target=self._stderr, args=(self.proc,), daemon=True).start()
                for line in self.proc.stdout:
                    back = 5
                    try:
                        self.inbox.put(json.loads(line))
                    except ValueError:
                        pass
                self.proc.wait()
            except OSError as e:
                log.error("长连接起不来：%s", e)
            self.connected = 0.0
            log.warning("长连接断了，%d 秒后重连", back)
            time.sleep(back)
            back = min(back * 2, 120)

    def _stderr(self, p):
        for line in p.stderr:
            if "ready" in line:
                self.connected = time.time()
                self.timers.pop("reconcile", None)          # 断开期间的马上补
            log.info("watch %s", line.strip()[:200])

    def event(self, e):
        if isinstance(e, Exception):                        # 后台线程交过来的
            raise e
        t = e.get("type", "")
        if t == "im.message.receive_v1":
            if self.message(e) and e.get("gap"):
                log.info("补漏：补上 1 条 %s", e["messageId"])
        elif t == "catchup.done":
            with self.st.edit("health") as h:
                h["caught"] = e["at"]
        elif t.startswith("drive."):
            self.doc_comment(e)
        elif t.startswith("minutes."):
            self.router.notice(e)

    def message(self, m):
        """每条只处理一次：长连接和补漏都会看到它。处理成了才记，出错的下次补漏再来。"""
        mid = str(m["messageId"])
        if mid in self.st.read("seen"):
            return False
        if time.time() - float(m.get("createTime") or time.time()) > self.cfg["poll"]["max_age_hours"] * 3600:
            return False
        if str(m["chatId"]) == self.self_id:
            got = self.router.self_chat(m)
        else:
            got = self.router.incoming(m)
        with self.st.edit("seen") as d:
            d[mid] = time.time()
            if len(d) > 20000:                              # 大约一天的量：补漏会往回看，删早了会重复处理
                for k in sorted(d, key=d.get)[:5000]:
                    del d[k]
        return got

    def reconcile(self):
        """补漏：长连接断开、重启期间的消息。上百个对话读一遍要一两分钟，放后台读，读到的交给主循环，不挡着收消息。"""
        if self.gap and self.gap.is_alive():
            self.timers.pop("reconcile", None)              # 上一轮还没读完：读完马上再来一轮，刚断开的那段不能漏
            return
        since = self.st.read("health").get("alive") or time.time() - 600
        since = max(since - 1200, time.time() - self.cfg["poll"]["max_age_hours"] * 3600)
        self.gap = threading.Thread(target=self._fill, args=(since, [self.self_id] + list(self.st.read("chats"))), daemon=True)
        self.gap.start()

    def _fill(self, since, chats):
        """后台线程：只读，不处理。处理都在主循环里，免得两边同时改。"""
        t = time.time()
        try:
            for chat in chats:
                try:
                    msgs = self.lark.messages(chat, 100, since)
                except AuthError as e:
                    self.inbox.put(e)                       # 登录失效由主循环提醒
                    return
                except LarkError as e:
                    log.warning("补漏 %s：%s", chat, e)
                    continue
                seen, installed = self.st.read("seen"), self.st.read("identity").get("installed") or 0
                for h in sorted(msgs, key=lambda x: x["createTime"]):
                    if h.get("deleted") or h["createTime"] < installed or str(h["id"]) in seen:
                        continue
                    self.inbox.put(as_event(h))
        except Exception as e:  # noqa: BLE001  下一轮再补
            log.exception("补漏出错：%s", e)
        if time.time() - t > 15:
            log.info("补漏在后台读了 %.0f 秒", time.time() - t)

    # ---- 长连接断开时，话题里的回复、文档评论它不会补，网不稳就会漏：另外主动查
    def job(self, name, f, *a):
        """放后台读，上一次没读完就不重复开。读到的都经 inbox 交给主循环。"""
        if name in self.jobs and self.jobs[name].is_alive():
            return
        def go():
            try:
                f(*a)
            except AuthError as e:
                self.inbox.put(e)
            except Exception as e:  # noqa: BLE001  网断了之类，下一次接着补
                log.warning("%s 没读成：%s", name, str(e)[:200])
        self.jobs[name] = threading.Thread(target=go, daemon=True)
        self.jobs[name].start()

    def catchup(self):
        """每分钟搜一次各个群和 @ 我的。从上次搜成的时候往前多搜几分钟：刚发的要过十几秒才搜得到。"""
        now = time.time()
        since = max((self.st.read("health").get("caught") or now - 1200) - 180, now - self.cfg["poll"]["max_age_hours"] * 3600)
        self.job("catchup", self._catchup, now, since, [self.self_id] + list(self.st.read("chats")))

    def _catchup(self, now, since, chats):
        got = {}
        for part in [chats[i:i + 100] for i in range(0, len(chats), 100)] + [None]:
            msgs, more = self.lark.search(since, part)
            if more:
                log.warning("搜漏掉的消息：太多没搜完，剩下的靠按会话补漏")
            got.update({str(m["id"]): m for m in msgs})
        seen, installed = self.st.read("seen"), self.st.read("identity").get("installed") or 0
        for i, m in sorted(got.items(), key=lambda x: x[1]["createTime"]):
            if not m.get("deleted") and m["createTime"] >= installed and i not in seen:
                self.inbox.put(as_event(m))
        self.inbox.put({"type": "catchup.done", "at": now})             # 排在消息后面：都处理了才算搜到这里

    def doc_comments(self):
        """每几分钟读一遍在跟的需求文档的评论。第一次只记时间，以前的不翻出来。"""
        now, d = time.time(), self.st.read("doc_comments")
        if not d.get("since"):
            with self.st.edit("doc_comments") as x:
                x["since"] = now
            return
        docs = {r: x["doc"] for r, x in self.reqs.items() if x.get("doc") and pool.phase(self.cfg, x["status"]) == "active"}
        self.job("doc_comments", self._doc_comments, now, max(d["since"], now - self.cfg["poll"]["max_age_hours"] * 3600), docs, set(d.get("done") or {}))

    def _doc_comments(self, now, since, docs, done):
        for r, doc in docs.items():
            try:
                cs = self.lark.doc_comments(doc)
            except AuthError:
                raise
            except LarkError as e:
                log.warning("读 %s 的文档评论：%s", r, e)
                continue
            for c in cs:                                    # 刚写的先等推送，过一分半还没来才算漏
                if since < c["at"] < now - 90 and c["id"] not in done and c["fromId"] != self.me["id"]:
                    self.inbox.put({"type": "drive.notice.comment_add_v1", "gap": True, "eventId": "doc|" + c["id"], "replyId": c["id"], "commentId": c["cid"], "createTime": c["at"],
                                    "url": doc, "docToken": self.reqs[r]["doc_token"] if r in self.reqs else "", "fromId": c["fromId"], "fromName": c["author"], "text": c["text"], "quote": c["quote"]})

    def doc_comment(self, e):
        """推送来的和自己读到的是同一条时，只转一次：推送里没有回复的编号，按哪条评论、谁、什么时候认。"""
        rid, at = e.get("replyId"), float(e.get("createTime") or time.time())
        d = self.st.read("doc_comments")
        dup = any(p[0] == str(e.get("commentId")) and p[1] == str(e.get("fromId")) and abs(p[2] - at) < 5 for p in d.get("pushed") or [])
        if rid and rid in (d.get("done") or {}):
            return
        with self.st.edit("doc_comments") as x:
            old = time.time() - 2 * self.cfg["poll"]["max_age_hours"] * 3600
            if rid:
                x["done"] = dict({k: v for k, v in (x.get("done") or {}).items() if v > old}, **{rid: time.time()})
            x["pushed"] = [p for p in x.get("pushed") or [] if p[2] > old] + ([] if dup else [[str(e.get("commentId")), str(e.get("fromId")), at]])
        if dup:
            return
        if self.router.notice({k: v for k, v in e.items() if k not in ("gap", "replyId")}) and e.get("gap"):
            log.info("补漏：补上 1 条文档评论 %s", rid)

    # ================================ 定时的
    def wakes(self):
        now, due = time.time(), {}
        w = self.st.read("wakes")
        if not any(v["at"] <= now for v in w.values()):
            return
        with self.st.edit("wakes") as w:
            due = {k: w.pop(k) for k in list(w) if w[k]["at"] <= now}
        for k, v in due.items():
            queue.put(self.st, v["req"], "wake", "你约的时间到了：%s" % v["why"], key=k)

    def promises(self, now=None):
        """助理答应了几点给结果：久的中途叫它报一次；到点没给就催；催了还没动静，先跟使用者说一声，不让他来问。"""
        now, jobs, p, c = now or time.time(), self.st.read("jobs"), self.st.read("pause"), self.cfg["say"]
        if not jobs or p.get("all"):
            return
        for r, j in jobs.items():
            if r in (p.get("reqs") or []):
                continue
            at, long_, mark = clock.fmt(self.cfg, j["due"]), j["due"] - j["at"], {}
            hourly = 3600 < j["due"] - j.get("start", j["at"]) <= 10 * 3600         # 说好隔天给的，不每小时叫
            mid = now - max(j["at"], j.get("mid") or 0) >= 3600 if hourly else not j.get("mid") and long_ <= 3600 and now >= j["at"] + max(c["mid_min"] * 60, long_ / 2)
            if j.get("nag") and not j.get("told") and now - j["nag"] >= c["late_min"] * 60:
                mark = {"told": now}
                self.talk.card("%s 比说好的晚了" % r, "**说好 %s 给结果，还没给。已经催过助理，不用你做什么**\n%s。它一报就直接发给你。" % (at, self.doing(r)), "orange", reply_to=j.get("reply_to"), req=r)
            elif now >= j["due"] and now - j.get("nag", 0) >= 1800:
                mark = {"nag": now}
                queue.put(self.st, r, "wake", "你答应产品 %s 给结果，到点了，他还没收到。现在就说：做完了用 say --done 给结果；没做完用 say --eta 写新的时间，说清做完几项、还剩几项、为什么晚了。已经不用做的，也用 --done 一句话说明。手上的活不用停。" % at)
            elif mid and now < j["due"] - 120:
                mark = {"mid": now}
                queue.put(self.st, r, "wake", "你答应产品 %s 给结果，中途报一次：用 say --eta 说做完几项、还剩几项、几点好；在验收的写通过、不通过、没验到各几条。时间没变就写原来的，会晚就现在写新的。手上的活不用停。" % at)
            if mark:
                with self.st.edit("jobs") as d:
                    if r in d and d[r]["at"] == j["at"]:    # 刚好报了新的时间，不动
                        d[r].update(mark)

    def doing(self, r):
        try:
            a = self.ag.all().get(r)
        except AgentError:
            return "现在看不到助理在不在跑"
        return "助理还在跑" if a and a["status"] in BUSY else "助理现在停着"

    def audit(self):
        """agent 有没有绕过 pm.py 直接往外写。只能事后发现，发现了停下它、告诉使用者。"""
        try:
            live = self.ag.all()
        except AgentError:
            return
        seen = self.st.read("audit")
        for r, a in live.items():
            try:
                bad = [(i, c) for i, c in self.ag.commands(a["id"]) if i and i not in seen and bypass(c)]
            except AgentError:
                continue
            if bad:
                with self.st.edit("audit") as d:
                    d.update({i: time.time() for i, _ in bad})
                with self.st.edit("pause") as p:
                    p["reqs"] = sorted(set(p.get("reqs") or []) | {r})
                self.router._quiet(self.ag.stop, a["id"])
                self.alert("%s 停下了：绕过检查直接往外写" % r, "**先看看这条命令做了什么**\n%s\n没问题就发 `#继续 %s`。" % (bad[0][1][:300], r), "red", urgent=True)

    def tidy(self, now=None):
        """自动建的会话收一收：不再跟的，空了就归档；还在跟的，闲置久了也归档，记下编号，来消息时叫醒同一个。产品自己开的会话不碰。"""
        now, limit = now or time.time(), self.cfg["agent"]["archive_min"] * 60
        try:
            live = self.ag.all()
        except AgentError:
            return
        queued = {m["req"] for m in self.st.read("queue").values()}
        keep = self.talk.waiting_reqs() | set(self.reqs) | {"POOL", REVIEW}
        for r, a in live.items():
            if r in queued or a["status"] in BUSY or a.get("held"):
                continue
            if r in keep and not (limit and a.get("at") and now - a["at"] >= limit):
                continue
            try:
                self.ag.archive(a["id"])
            except AgentError as e:
                log.warning("归档 %s 没成：%s", r, e)
                continue
            if r in keep:
                with self.st.edit("parked") as d:
                    d[r] = a["id"]
            log.info("归档 %s", r)

    def devices(self):
        """占着手机、模拟器忘了还的收回来。"""
        try:
            if self.st.read("device") and device.reap(self.cfg, self.st, self.ag.all(), BUSY):
                log.info("设备收回来了")
        except AgentError:
            pass

    def warm(self):
        def go():
            try:
                KB(self.cfg, self.lark, self.st).warm()
            except Exception as e:  # noqa: BLE001  只是预读，读不到就等用的时候再读
                log.info("规则预读没读全：%s", e)
        threading.Thread(target=go, daemon=True).start()

    def morning(self):
        """工作日上班时汇总一次等他定的，没有就不发。"""
        n = clock.now(self.cfg)
        day = n.strftime("%Y-%m-%d")
        if not clock.in_hours(self.cfg, n) or self.st.read("health").get("morning") == day:
            return
        with self.st.edit("health") as h:
            h["morning"] = day
        if self.talk.waiting_reqs():
            self.talk.card("今天等你定的", self.router.status(), "orange")

    def daily_review(self):
        """工作日下班前复盘一次。那会儿没开机的，当天晚点补；隔天的并进下一次。"""
        n, c = clock.now(self.cfg), self.cfg["review"]
        day = n.strftime("%Y-%m-%d")
        if not c["enabled"] or n.weekday() not in self.cfg["outreach"]["workdays"] or n.strftime("%H:%M") < c["at"] or self.st.read("health").get("review") == day:
            return
        with self.st.edit("health") as h:
            h["review"] = day
        if day not in (self.st.read("reviews").get("days") or {}):      # 今天已经手动复盘过的不再来一次
            queue.put(self.st, REVIEW, "stage", review_task(), key="review|" + day)

    def self_update(self):
        """每天到点后看一次有没有新版本。另起一个进程做：更新要重启这里。"""
        n, day = clock.now(self.cfg), clock.now(self.cfg).strftime("%Y-%m-%d")
        if os.environ.get("FPM_STATE") or not self.cfg["update"]["auto"] or n.hour < self.cfg["update"]["hour"] or self.st.read("health").get("updated") == day:
            return
        if any(m["state"] == "queued" for m in self.st.read("queue").values()):
            return                                          # 还有话没送出去，等一会儿
        with self.st.edit("health") as h:
            h["updated"] = day
        with open(settings.REPO / "logs/update.log", "a") as f:
            subprocess.Popen([sys.executable, "-I", "-B", str(settings.REPO / "pm.py"), "update", "--auto"], stdin=subprocess.DEVNULL, stdout=f, stderr=f, start_new_session=True)
        log.info("更新：去看有没有新版本")

    def beat(self):
        with self.st.edit("health") as h:
            h.update(alive=time.time(), connected=self.connected, pid=os.getpid())

    # ================================ 主循环
    def every(self, name, sec, f, now):
        """到点跑一次。一样出错只记日志，不挡别的；登录失效的往外抛。"""
        if now - self.timers.get(name, 0) < sec:
            return
        self.timers[name] = now
        t = time.time()
        try:
            f()
        except AuthError:
            raise
        except Exception as e:  # noqa: BLE001
            log.exception("%s 出错：%s", name, e)
            self.step(name, e, now)
        else:
            if name in self.broken:
                self.step(name, None, now)
        if time.time() - t > 15:
            log.info("%s 用了 %.0f 秒", name, time.time() - t)

    def tick(self, now=None):
        now, c = now or time.time(), self.cfg
        if self.st.read("pause").get("all"):                # 只留着听「全部继续」
            self.every("beat", 30, self.beat, now)
            return
        self.router.flush()
        self.every("pump", 5, self.pump.run, now)
        self.every("beat", 30, self.beat, now)
        self.every("wakes", 20, self.wakes, now)
        self.every("promises", 30, self.promises, now)
        self.every("urgents", 60, self.talk.flush_urgents, now)
        self.every("comments", c["board"]["hot_poll_sec"], self.poll_comments, now)
        self.every("hours", 60, self.poll_hours, now)
        self.every("push", 600, self.push, now)
        self.every("pool", c["poll"]["pool_sec"], self.scan_pool, now)
        self.every("groups", c["poll"]["groups_sec"], self.find_groups, now)
        self.every("board", c["board"]["sync_sec"], self.sync_board, now)
        self.every("reconcile", c["poll"]["reconcile_sec"], self.reconcile, now)
        self.every("catchup", c["poll"]["catchup_sec"], self.catchup, now)
        self.every("doc_comments", c["poll"]["doc_comments_sec"], self.doc_comments, now)
        self.every("audit", 300, self.audit, now)
        self.every("expire", 3600, self.talk.expire, now)
        self.every("update", 600, self.self_update, now)
        self.every("morning", 300, self.morning, now)
        self.every("review", 60, self.daily_review, now)
        self.every("devices", 300, self.devices, now)
        self.every("tidy", 600, self.tidy, now)
        self.every("warm", c["knowledge"]["cache_hours"] * 3600, self.warm, now)

    def run(self, seconds=0):
        end, told = time.time() + seconds if seconds else None, 0.0
        threading.Thread(target=self.listen, daemon=True).start()
        while not end or time.time() < end:
            try:
                if not self.ready:
                    self.start()
                    with self.st.edit("identity") as d:
                        d.setdefault("installed", int(time.time()))
                try:
                    e = self.inbox.get(timeout=1)
                    while True:
                        try:
                            self.event(e)
                        except AuthError:
                            raise
                        except Exception as x:  # noqa: BLE001
                            log.exception("处理消息出错：%s", x)
                        e = self.inbox.get_nowait()
                except Empty:
                    pass
                self.tick()
                if "飞书" in self.broken:
                    self.step("飞书")
            except AuthError as e:                          # Send me 也发不出去，只能在电脑上弹
                log.error("登录失效：%s", e)
                if time.time() - told > 3600:
                    told = time.time()
                    notify_mac("飞书登录失效，助理停下了", "在终端运行 user-lark-cli auth login 扫码，扫完自动恢复")
                time.sleep(20)
            except LarkError as e:
                log.error("飞书读不到：%s", e)
                if self.ready:
                    self.step("飞书", e)
                else:                                       # 还没开工，发不了卡片
                    b = self.broken.setdefault("飞书", {"since": time.time(), "n": 0, "why": "", "told": False})
                    if not b["told"] and time.time() - b["since"] >= self.cfg["say"]["stuck_min"] * 60:
                        b["told"] = True
                        notify_mac("助理一直连不上飞书", "还没开工，在自动重试。先看网络。原因：%s" % str(e)[:120])
                time.sleep(20)

    def close(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()


def today():
    return datetime.date.today().isoformat()
