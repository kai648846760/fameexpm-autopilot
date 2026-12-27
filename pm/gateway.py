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
from pm.agents import BUSY, AgentError, Agents
from pm.board import BATCH, BY_STATUS
from pm.kb import KB
from pm.lark import AuthError, Lark, LarkError
from pm.prompt import render, rel
from pm.route import HELP, Router
from pm.store import Store
from pm.talk import Talk

log = logging.getLogger("fpm")
EVENTS = "im.message.receive_v1,drive.notice.comment_add_v1,minutes.minute.generated_v1"
# 绕过 pm.py 直接往外写的命令：agent 不该用，发现了告诉使用者
BYPASS_RE = re.compile(r"user-lark-cli\b(?:\s+--?\S+(?:\s+\S+)?)*?\s+(?:im\s+(?:send|reply|card|card-json|urgent|forward|merge-forward|edit|delete|\+messages-\w+)|"
                       r"group\s+(?:post|topic|dissolve|remove-members)|(?:docs|drive)\s+\+?(?:comment-(?:add|reply)|add-(?:comment|reply)|reply-(?:add|update))\b|mail\s+(?:send|reply|reply-all|forward|send-draft)|"
                       r"task\s+comment\b|base\s+(?:update|add|delete-record))\b")
# 需求池状态变到这里，agent 要做什么（对应 SKILL 里的阶段）
STAGE_DO = {
    "待调研": "新需求：按第 1 步查重、找缺口，给产品一页小结和建议。",
    "调研中": "按第 2 步调研：现在的规则、竞品、数据，列方案让产品选。",
    "产品设计中": "按第 3 步写 PRD：先把没定的规则一次问清，再起草、自查。",
    "UI设计中": "按第 4 步跟设计：设计任务建了没有、设计稿和 PRD 对不对得上。",
    "待评审": "按第 5 步备评审：先对 PRD 跑一遍自查清单，缺口列给产品，再备邀请和群里的材料。",
    "待排期": "评审过了：Todo 清完没有、PRD 的评审记录和变更日志补上没有。",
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


class Gateway:
    def __init__(self, cfg=None, lark=None, agents=None, st=None):
        self.cfg = cfg or settings.load()
        self.st = st or Store()
        self.lark = lark or Lark(self.cfg["tools"]["lark"])
        self.ag = agents or Agents(self.cfg)
        self.inbox, self.proc, self.timers, self.reqs = Queue(), None, {}, {}
        self.connected, self.ready = 0.0, False

    # ================================ 开工
    def start(self):
        self.me = identity.ensure(self.lark, self.st, fresh=True)
        self.sig = identity.signature(self.cfg, self.me)
        self.self_id = self.lark.self_chat()
        self.talk = Talk(self.cfg, self.lark, self.st, self.me, self.sig)
        self.router = Router(self.cfg, self.lark, self.st, self.me, self.talk, self.ag, lambda: self.reqs)
        self.pump = queue.Pump(self.cfg, self.st, self.ag, self.prompt_for, self.alert)
        self.scan_pool()
        self.timers["pool"] = time.time()
        self.ready = True
        log.info("使用者 %s，在跟 %d 个需求", self.me["name"], len(self.reqs))

    def alert(self, title, body, color="orange"):
        try:
            self.talk.card(title, body, color)
        except LarkError as e:
            log.warning("提醒没发出去：%s（%s）", title, e)
            notify_mac(title, body[:200])

    def prompt_for(self, req):
        ws = self.cfg["workspace"]
        base = dict(OWNER=self.me["name"], OWNER_ID=self.me["id"], SIG=self.sig, PM="python3 -I -B %s" % rel(settings.REPO / "pm.py", ws),
                    SKILL=rel(settings.REPO / "skills/FameexPM", ws), START=self.cfg["outreach"]["start_hour"], END=self.cfg["outreach"]["end_hour"])
        if req == "POOL":
            return "需求池助理", render("pool_agent.md", **base)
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
                keep = {k: v for k, v in (d.get(r) or {}).items() if k == "done_at"}
                if pool.phase(self.cfg, x["status"]) == "done" and not first:
                    keep.setdefault("done_at", time.time())
                elif pool.phase(self.cfg, x["status"]) != "done":
                    keep = {}
                d[r] = dict(x, **keep)

    def _just_done(self, r, x, old):
        """刚上线的接着跟，跟到最后一次回看。安装前就上线了的不算。"""
        o = old.get(r) or {}
        if pool.phase(self.cfg, x["status"]) != "done" or x["status"] == "已取消" or not o:
            return False
        at = o.get("done_at") or (time.time() if pool.phase(self.cfg, o.get("status", "")) != "done" else 0)
        return time.time() - at < (max(self.cfg["review_days"]) + 3) * 86400

    def stage_change(self, r, x, was):
        s = x["status"]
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
        if not self.cfg["board"]["enabled"] or not self.reqs:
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
                reqs[r] = {"req": r, "name": last.get("title", r).replace(r, "", 1).strip(), "status": x["status"], "doc": x["doc"], "priority": last.get("优先级")}
                proj.setdefault(r, {"online": last.get("due"), "who": last.get("谁在做"), "risk": last.get("风险")})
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
        t = e.get("type", "")
        if t == "im.message.receive_v1":
            self.message(e)
        elif t.startswith(("drive.", "minutes.")):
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
            if len(d) > 5000:
                for k in sorted(d, key=d.get)[:1500]:
                    del d[k]
        return got

    def reconcile(self):
        """补漏：长连接断开、重启期间的消息。"""
        since = self.st.read("health").get("alive") or time.time() - 600
        since = max(since - 1200, time.time() - self.cfg["poll"]["max_age_hours"] * 3600)
        n = 0
        for chat in [self.self_id] + list(self.st.read("chats")):
            try:
                msgs = self.lark.messages(chat, 100, since)
            except AuthError:
                raise
            except LarkError as e:
                log.warning("补漏 %s：%s", chat, e)
                continue
            for h in sorted(msgs, key=lambda x: x["createTime"]):
                if h.get("deleted") or h["createTime"] < (self.st.read("identity").get("installed") or 0):
                    continue
                n += bool(self.message({"messageId": h["id"], "chatId": h["chatId"], "fromId": h["fromId"], "msgType": h["typeName"], "text": h.get("text"),
                                        "createTime": h["createTime"], "rootId": h.get("rootId"), "parentId": h.get("parentId"),
                                        "atUserIds": h.get("atUserIds") or []}))
        if n:
            log.info("补漏：补上 %d 条", n)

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

    def audit(self):
        """agent 有没有绕过 pm.py 直接往外写。只能事后发现，发现了停下它、告诉使用者。"""
        try:
            live = self.ag.all()
        except AgentError:
            return
        seen = self.st.read("audit")
        for r, a in live.items():
            try:
                bad = [(i, c) for i, c in self.ag.commands(a["id"]) if i and i not in seen and (BYPASS_RE.search(c) or data.WRITE_RE.search(c))]
            except AgentError:
                continue
            if bad:
                with self.st.edit("audit") as d:
                    d.update({i: time.time() for i, _ in bad})
                with self.st.edit("pause") as p:
                    p["reqs"] = sorted(set(p.get("reqs") or []) | {r})
                self.router._quiet(self.ag.stop, a["id"])
                self.alert("%s 停下了：绕过检查直接往外写" % r, "**先看看这条命令做了什么**\n%s\n没问题就发 `#继续 %s`。" % (bad[0][1][:300], r), "red")

    def tidy(self):
        """不再跟的（回看做完了、退回积压了），空闲着的 agent 归档。"""
        try:
            live = self.ag.all()
        except AgentError:
            return
        busy = {m["req"] for m in self.st.read("queue").values()} | self.talk.waiting_reqs() | set(self.reqs) | {"POOL"}
        for r, a in live.items():
            if r not in busy and a["status"] not in BUSY:
                self.router._quiet(self.ag.archive, a["id"])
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
        self.every("urgents", 60, self.talk.flush_urgents, now)
        self.every("comments", c["board"]["hot_poll_sec"], self.poll_comments, now)
        self.every("pool", c["poll"]["pool_sec"], self.scan_pool, now)
        self.every("groups", c["poll"]["groups_sec"], self.find_groups, now)
        self.every("board", c["board"]["sync_sec"], self.sync_board, now)
        self.every("reconcile", c["poll"]["reconcile_sec"], self.reconcile, now)
        self.every("audit", 300, self.audit, now)
        self.every("expire", 3600, self.talk.expire, now)
        self.every("update", 600, self.self_update, now)
        self.every("morning", 300, self.morning, now)
        self.every("devices", 300, self.devices, now)
        self.every("tidy", 3600, self.tidy, now)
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
            except AuthError as e:                          # Send me 也发不出去，只能在电脑上弹
                log.error("登录失效：%s", e)
                if time.time() - told > 3600:
                    told = time.time()
                    notify_mac("飞书登录失效，助理停下了", "在终端运行 user-lark-cli auth login 扫码，扫完自动恢复")
                time.sleep(20)
            except LarkError as e:
                log.error("飞书读不到：%s", e)
                time.sleep(20)

    def close(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()


def today():
    return datetime.date.today().isoformat()
