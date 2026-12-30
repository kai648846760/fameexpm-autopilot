#!/usr/bin/env python3
"""产品助理的命令行：网关本身，和 agent 用来说话、查规则、回填需求池的命令。用法：python3 -I -B pm.py --help"""
import argparse
import logging
import logging.handlers
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from pm import clock, data, device, identity, kb, pool, queue, review, settings, update  # noqa: E402
from pm.lark import AuthError, Lark, LarkError, Uncertain  # noqa: E402
from pm.store import Store  # noqa: E402
from pm.talk import Refused, Talk  # noqa: E402


def body(a):
    if a.text_file:
        with open(a.text_file, encoding="utf-8") as f:
            return f.read()
    return " ".join(a.text) if a.text else sys.stdin.read()


def ctx():
    cfg, st = settings.load(), Store()
    lark = Lark(cfg["tools"]["lark"])
    me = identity.ensure(lark, st)
    return cfg, st, lark, me, Talk(cfg, lark, st, me, identity.signature(cfg, me))


def cmd_run(a):
    from pm.gateway import Gateway
    d = settings.REPO / "logs"
    d.mkdir(exist_ok=True)
    h = logging.handlers.RotatingFileHandler(str(d / "gateway.log"), maxBytes=5_000_000, backupCount=3, encoding="utf-8")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", handlers=[h] + ([logging.StreamHandler()] if a.verbose else []))
    import fcntl
    lock = open(os.path.join(Store().root, ".gateway.lock"), "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        sys.exit("网关已经在跑了")
    g = Gateway()
    try:
        g.run(a.seconds)
    finally:
        g.close()


def cmd_status(a):
    cfg, st = settings.load(), Store()
    h, me, q = st.read("health"), st.read("identity"), st.read("queue")
    age = time.time() - h.get("alive", 0)
    print("使用者：%s" % (me.get("name") or "还没认出来（网关没成功跑过）"))
    print("网关：%s" % ("在跑" if age < 120 else "没在跑（最后一次 %s）" % clock.fmt(cfg, h["alive"]) if h.get("alive") else "没跑过"))
    print("版本：%s" % update.version())
    print("长连接：%s" % ("连着" if h.get("connected") and age < 120 else "断着"))
    print("暂停：%s" % ("全部" if st.read("pause").get("all") else "、".join(st.read("pause").get("reqs") or []) or "没有"))
    print("看板：%s，%d 张任务" % ("好了" if st.read("board").get("ready") else "还没建", len(st.read("board").get("tasks") or {})))
    print("对话：%d 段　排队的话：%d 条　等他定：%d 件" % (len(st.read("chats")), sum(m["state"] == "queued" for m in q.values()),
                                             sum(v["state"] == "open" for v in list(st.read("asks").values()) + list(st.read("drafts").values()))))
    return 0 if age < 120 else 1


def cmd_say(a):
    print(ctx()[4].say(a.req, body(a), a.ask, a.option or [], a.title or "", replace=[k.upper() for k in a.replace or []],
                         images=[(x.rpartition("=")[0] or os.path.splitext(os.path.basename(x))[0], x.rpartition("=")[2]) for x in a.image or []], todo=a.todo, tried=a.tried, eta=a.eta, final=a.done))


def cmd_send(a):
    print(ctx()[4].send(a.req, body(a), a.chat, a.user, a.reply_to, a.quote, a.owner_said, a.check, a.comment, [k.upper() for k in a.replace or []], a.new))


def cmd_close(a):
    print(ctx()[4].close(a.req, a.ids, a.why.strip()))


def cmd_refuse(a):
    print(ctx()[4].refuse(a.req, a.kind, a.reply_to, a.at))


def cmd_review(a):
    import json
    from pm.agents import Agents
    if a.action in ("begin", "finish", "undo", "approve") and not a.id:
        raise Refused(5, "写上是哪条，例如 review %s R1" % a.action)
    cfg, st, lark, me, talk = ctx()
    r = review.Review(cfg, st, talk, Agents(cfg), lark)
    rid = (a.id or "").upper()
    if a.action == "facts":
        t, n = r.facts()
        d = os.path.join(cfg["workspace"], "product_task", review.REQ)
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, "facts-%s.md" % clock.now(cfg).strftime("%Y-%m-%d"))
        with open(p, "w", encoding="utf-8") as f:
            f.write(t)
        os.chmod(p, 0o600)                                  # 里面有原话
        return print("材料在 %s（%d 字）\n%s" % (p, len(t), "　".join("%s %d" % x for x in n.items())))
    if a.action == "list":
        return print("\n".join("%s\t%s\t%s\t%s" % (k, v["day"], review.STATE[v["state"]], v["title"]) for k, v in r.all().items()) or "还没有建议")
    if a.action == "submit":
        with open(a.file or "", encoding="utf-8") as f:
            try:
                x = json.load(f)
            except ValueError as e:
                raise Refused(5, "不是合格的 JSON：%s" % e)
        return print(r.submit(x))
    if a.action == "approve":
        return print(r.approve(rid, a.owner_said or ""))
    if a.action == "finish" and not a.what:
        raise Refused(5, "用 --what 写一句改了什么")
    print(r.begin(rid) if a.action == "begin" else r.undo(rid) if a.action == "undo" else r.finish(rid, a.what))


def cmd_board(a):
    cfg, st, lark, me, talk = ctx()
    if a.req not in (st.read("board").get("tasks") or {}):
        raise Refused(5, "看板上没有 %s" % a.req)
    if a.owner_said and not talk.owner_said(a.req, a.owner_said):
        raise Refused(7, "12 小时内没找到他说过这句")
    if a.action == "show":
        return print("\n".join("%s：%s" % (k, "、".join(v) if isinstance(v, list) else v or "空") for k, v in talk.board.values(a.req).items()))
    if a.action == "hours":
        if a.mode not in ("all", "work") or not a.owner_said:
            raise Refused(7, "改工作时段要写 --mode all 或 work，和产品的原话 --owner-said")
        return print("改好了" if talk.board.set_hours(a.req, a.mode == "all") else "本来就是这样")
    got = {k: v for k, v in (("研发", a.dev), ("测试", a.test), ("项管", a.pm)) if v}
    if not got or not all(re.match(r"\d{15,22}(,\d{15,22})*$", v) for v in got.values()):
        raise Refused(5, "--dev、--test、--pm 至少给一个，写用户 ID，几个人用逗号隔开")
    done = talk.board.fill_people(a.req, got, bool(a.owner_said))
    print("填好了：%s" % "、".join(done) if done else "都已经有人了，没动。要换人得有产品的话：--owner-said")


def cmd_kb(a):
    cfg, st, lark, me, talk = ctx()
    k = kb.KB(cfg, lark, st)
    if a.action == "search":
        return print(k.show(k.search(" ".join(a.words))))
    if a.action == "where":
        r = k.root()
        return print("规则页：%s，%d 个业务" % (r["nodeToken"], len(k.pages())) if r else "还没建，第一次写规则时自动建在 %s 下面" % (cfg["knowledge"]["wiki_url"] or "（没配）"))
    if not (a.req and a.business and a.owner_said):
        raise Refused(5, "写规则要给 --req、--business，和产品同意的原话 --owner-said")
    if not talk.owner_said(a.req, a.owner_said):
        raise Refused(7, "12 小时内没找到他说过这句：先用 say --ask 把要写的规则原文给他确认")
    row = pool.one(lark, cfg, a.req)
    if not row or not row["doc"]:
        raise Refused(5, "%s 在需求池里没有文档，规则要有来源" % a.req)
    from pm.gateway import today
    print("写好了：%s" % k.add_rule(a.business, a.req, body(argparse.Namespace(text=a.words, text_file=a.text_file)), row["doc"], a.date or today()))


def cmd_pool(a):
    cfg, st, lark, me, talk = ctx()
    if a.action == "show":
        r = pool.one(lark, cfg, a.req)
        if not r:
            sys.exit("需求池里没有 %s" % a.req)
        r["mine"] = "是" if me["id"] in r["owners"] else "不是，只提建议不改"
        return print("\n".join("%s：%s" % (k, r[k]) for k in ("req", "name", "mine", "status", "priority", "source", "doc", "reviewed", "created", "desc")))
    if a.action == "list":
        rows = pool.owned(lark, cfg, me["id"]).values()
        for r in sorted(rows, key=lambda r: r["created"], reverse=True):
            if a.all or pool.phase(cfg, r["status"]) == "active" or (a.backlog and pool.phase(cfg, r["status"]) == "backlog"):
                print("%s\t%s\t%s\t%s\t%s" % (r["req"], r["status"] or "没填", r["priority"], r["created"][:10], r["name"]))
        return
    if a.field == pool.STATUS and not (a.owner_said and talk.owner_said(a.req, a.owner_said)):
        raise Refused(7, "改状态要有产品的原话：--owner-said。没有就先 say --ask")
    pool.update(lark, cfg, me, a.req, a.field, a.value)
    print("已写：%s 的「%s」= %s" % (a.req, a.field, a.value))


def cmd_device(a):
    cfg, st = settings.load(), Store()
    if a.action == "list":
        rows, notes = device.connected()
        for r in rows:
            print("%s\t%s\t%s\t%s" % (r["platform"], r["kind"], r["name"], r["id"]))
        d = st.read("device")
        return print("\n".join(notes + ["%s 在用" % d["req"] if d.get("req") else "现在没人用"]))
    if a.action == "release":
        return print("还回去了" if device.release(st, a.req) else "本来就没占着")
    print(device.show(cfg, device.take(cfg, st, a.req)))


def cmd_data(a):
    cfg = settings.load()
    st = Store()
    if a.project:
        return print(data.project(cfg, a.env, st))
    if a.whoami:
        return print(data.whoami(cfg))
    if a.check:
        rows = data.check(cfg, st)
        print("\n".join("%s：%s" % (e, "能查，" + m if ok else "查不了，" + m) for e, ok, m in rows))
        return 0 if any(ok for _, ok, _ in rows) else 1
    print(data.sql(cfg, a.env, body(a), st))


def cmd_wake(a):
    cfg, st = settings.load(), Store()
    ts = clock.parse(cfg, a.at)
    if ts < time.time():
        raise Refused(5, "这个时间已经过了")
    with st.edit("wakes") as w:
        w["%s-%d" % (a.req, ts)] = {"req": a.req, "at": ts, "why": " ".join(a.why)}
    print("到 %s 叫醒" % clock.fmt(cfg, ts))


def cmd_relay(a):
    """需求池助理把话转给某个需求的 agent。"""
    st = Store()
    queue.put(st, a.req, "stage", "需求池助理转来的：%s" % body(a))
    print("转给 %s 了" % a.req)


def cmd_pause(a):
    with Store().edit("pause") as p:
        p["all"] = a.cmd == "pause"
    print("全部暂停了：不再处理、不再发消息" if a.cmd == "pause" else "恢复了")


def cmd_setup(a):
    """安装时问的那一步。定过的不再问，--again 重新问。"""
    cfg = settings.load()
    k = kb.KB(cfg, Lark(cfg["tools"]["lark"]), Store())
    chosen, now = "wiki_url" in (settings.read_local().get("knowledge") or {}), cfg["knowledge"]["wiki_url"]

    def use(url, save=True):
        n = k.inspect(url)
        if save:
            settings.put("knowledge.wiki_url", n["url"])
        print("知识库：%s %s%s" % (n["title"], n["url"], "" if n["edit"] else "\n你只能看不能改，写不进新规则：请它的主人给你编辑权限"))

    if a.wiki or a.check or (chosen and not a.again):
        if not a.wiki and chosen and not now:
            return print("没用知识库（要用：python3 pm.py setup --again）")
        return use(a.wiki or now, save=bool(a.wiki))
    if not sys.stdin.isatty():
        raise LarkError("这里不能提问，用 --wiki 链接 直接给")
    print("业务规则存在哪个飞书知识库？粘贴页面链接后回车。")
    print("直接回车 = 用默认的 %s\n输入 0 = 先不用知识库" % now)
    while True:
        s = input("知识库链接：").strip()
        if s == "0":
            settings.put("knowledge.wiki_url", "")
            return print("先不用。以后要用，在飞书里发 #知识库 链接")
        try:
            return use(s or now)
        except AuthError:
            raise
        except LarkError as e:
            print("%s\n再粘一次，或输入 0 跳过。" % e)


def cmd_config(a):
    import json
    try:
        if a.action == "get":
            v = settings.get(a.key or "")
            return print(v if isinstance(v, str) else json.dumps(v, ensure_ascii=False))
        if a.action == "set":
            print("%s = %s\n重启后生效：scripts/service.sh restart" % (a.key, settings.put(a.key or "", a.value or "")))
            return
    except (KeyError, ValueError) as e:
        print("没改成：%s" % (e.args[0] if e.args else e))
        return 1
    bad = settings.unknown(settings.read_local())
    if a.action == "show":
        print(json.dumps(settings.load(), ensure_ascii=False, indent=1))
    print("\n".join("要改：" + x for x in bad) or "local.json 没有问题")
    return 1 if bad else 0


def cmd_update(a):
    cfg, st = settings.load(), Store()
    u = update.Updater(st)
    if a.check:
        t = update.newest()
        return print("有新版本 %s，现在是 %s" % (t, update.version()) if t else "已经是最新的（%s）" % update.version())
    try:
        did, msg = (True, u.back()) if a.back else u.update(auto=a.auto)
    except LarkError as e:
        did, msg = None, str(e)
    print(msg)
    if a.auto and (did or (did is None and "没装成" in msg)):          # 半夜自己更新的，在 Send me 里说一声
        head, _, rest = msg.partition("\n")
        ctx()[4].card("更新好了" if did else "更新没装成", "**%s**\n%s" % (head, rest or "不用你做什么。"), "green" if did else "orange")
    return 1 if did is None else 0


def cmd_report(a):
    out = os.path.expanduser(a.out or "~/Desktop/产品助理诊断_%s.txt" % time.strftime("%Y%m%d_%H%M"))
    print("在这里：%s\n先打开看一眼，再发给给你装程序的人。" % update.report(settings.load(), Store(), out))


def cmd_whoami(a):
    cfg = settings.load()
    lark = Lark(cfg["tools"]["lark"])
    me = identity.detect(lark)
    rows = pool.owned(lark, cfg, me["id"])
    n = {p: sum(pool.phase(cfg, r["status"]) == p for r in rows.values()) for p in ("active", "backlog", "done")}
    print("%s（%s），部门 %s\n名下需求：在推进 %d，待调研和挂起 %d，已做完 %d\n%s" % (
        me["name"], me["id"], "、".join(me["departments"]) or "没查到", n["active"], n["backlog"], n["done"],
        "认得出是产品" if identity.is_product(me, rows) else "没认出是产品：需求池里没有负责人是你的需求"))


def cmd_reset(a):
    root = Store().root
    if not Store().read("identity"):
        sys.exit("本来就没有记着谁")
    to = "%s.%s" % (root, time.strftime("%Y%m%d-%H%M%S"))
    os.rename(root, to)
    print("原来的状态收到 %s 了，下次启动重新认人" % to)


def main(argv=None):
    p = argparse.ArgumentParser(prog="pm.py", description=__doc__)
    s = p.add_subparsers(dest="cmd", required=True)

    def add(name, f, help_, req=False, text=False):
        x = s.add_parser(name, help=help_)
        x.set_defaults(f=f)
        if req:
            x.add_argument("--req", required=req == 1, default=os.environ.get("FPM_REQ"), help="需求号；需求池助理写 POOL")
        if text:
            x.add_argument("--text-file", help="正文放文件里（多行的都用这个）")
            x.add_argument("text", nargs="*")
        return x

    x = add("run", cmd_run, "跑网关（常驻任务用）")
    x.add_argument("--seconds", type=int, default=0)
    x.add_argument("--verbose", action="store_true")
    add("status", cmd_status, "网关、长连接、看板的情况")
    add("whoami", cmd_whoami, "认出来的使用者和名下需求")
    x = add("say", cmd_say, "说给产品本人", 2, True)
    x.add_argument("--ask", action="store_true", help="要他拍板")
    x.add_argument("--tried", default="", help="向他要账号、资金、登录这类条件时必填：自己试过什么、卡在哪一步")
    x.add_argument("--todo", action="store_true", help="不用选，但要他马上动手：发 Send me 卡片并加急")
    x.add_argument("--eta", default="", metavar="21:50", help="还在做：几点给结果。直接发给他，到点没给会来催你；时间变了再说一次，写新的时间")
    x.add_argument("--done", action="store_true", help="他交代的、答应过他的做完了：结果直接发给他")
    x.add_argument("--option", action="append", help="选项，推荐的放第一个")
    x.add_argument("--title")
    x.add_argument("--image", action="append", metavar="PRD 7.3.2=product_task/PR-01234/evidence/q1.png", help="「说明=路径」，贴在卡片下面，可以写几个，最多 5 张")
    x.add_argument("--replace", action="append", metavar="Q8", help="这一条代替哪条旧的，旧的自动收掉；可以写几个")
    x = add("send", cmd_send, "以产品的名义发给同事", 2, True)
    x.add_argument("--chat")
    x.add_argument("--user")
    x.add_argument("--reply-to", help="引用回复哪条消息")
    x.add_argument("--comment", help="回需求文档里的哪条评论（评论 ID）")
    x.add_argument("--quote", help="PRD 原文（至少 8 个字）：答案在里面写明了，核对得上就直接发")
    x.add_argument("--owner-said", help="产品让发的那句原话")
    x.add_argument("--check", action="store_true", help="只检查不发")
    x.add_argument("--replace", action="append", metavar="D4", help="这一版代替哪份旧草稿，旧的自动收掉")
    x.add_argument("--new", default="", help="这个话题已经回过时必填：这次新增了什么（对方的新问题、变了的结论）")
    x = add("close", cmd_close, "收掉过时的选择题、草稿", 2)
    x.add_argument("ids", nargs="+", help="编号，例如 Q8 D4")
    x.add_argument("--why", required=True, help="为什么不用他定了，依据是什么")
    x = add("refuse", cmd_refuse, "跟产品无关的问题：用固定的话拒绝", 2)
    x.add_argument("--kind", required=True, choices=["internals", "offtopic", "private"], help="internals 问助理怎么搭的；offtopic 跟产品无关；private 要账号、数据、内部资料")
    x.add_argument("--reply-to", required=True, help="回哪条消息")
    x.add_argument("--at", required=True, help="问的人的用户 ID")
    x = add("review", cmd_review, "每日复盘（复盘助理用）")
    x.add_argument("action", choices=["facts", "submit", "list", "approve", "begin", "finish", "undo"])
    x.add_argument("id", nargs="?", help="建议编号，例如 R1")
    x.add_argument("--file", help="submit 的 JSON")
    x.add_argument("--what", help="finish：改了什么，一句")
    x.add_argument("--owner-said", help="approve：他同意的原话")
    x = add("board", cmd_board, "看板：看这张卡片、填研发测试项管、改工作时段", 2)
    x.add_argument("action", choices=["show", "people", "hours"])
    x.add_argument("--dev", help="研发的用户 ID，逗号隔开")
    x.add_argument("--test")
    x.add_argument("--pm", help="项管")
    x.add_argument("--mode", choices=["all", "work"], help="all 全天；work 工作时间")
    x.add_argument("--owner-said", help="产品的原话")
    x = add("kb", cmd_kb, "查业务规则；写现行规则")
    x.add_argument("action", choices=["search", "where", "add-rule"])
    x.add_argument("words", nargs="*")
    x.add_argument("--req", default=os.environ.get("FPM_REQ"))
    x.add_argument("--business", help="写到哪个业务的页面，例如 合约")
    x.add_argument("--date", help="生效日期")
    x.add_argument("--owner-said")
    x.add_argument("--text-file")
    x = add("pool", cmd_pool, "需求池：看、列、回填自己的行", 2)
    x.add_argument("action", choices=["show", "list", "set"])
    x.add_argument("--field")
    x.add_argument("--value")
    x.add_argument("--owner-said")
    x.add_argument("--all", action="store_true")
    x.add_argument("--backlog", action="store_true")
    x = add("wake", cmd_wake, "约个时间叫醒自己", 2)
    x.add_argument("--at", required=True, help="2026-12-29 10:00 / 2026-12-29 / 10:00（迪拜）")
    x.add_argument("why", nargs="+")
    x = add("device", cmd_device, "App 验收用的设备：占、还、看", 2)
    x.add_argument("action", choices=["take", "release", "list"])
    x = add("data", cmd_data, "查 PostHog（只查不改）", 0, True)
    x.add_argument("--env", choices=data.ENVS, default="prod")
    x.add_argument("--check", action="store_true", help="看三个环境能不能查")
    x.add_argument("--whoami", action="store_true", help="登录的是谁的 PostHog 账号")
    x.add_argument("--project", action="store_true", help="这个环境的项目编号")
    add("relay", cmd_relay, "把话转给另一个需求的 agent", 1, True)
    add("pause", cmd_pause, "全部停下（飞书不通时也能用）")
    add("resume", cmd_pause, "恢复")
    x = add("config", cmd_config, "看、改、检查配置：config set web.pre https://…")
    x.add_argument("action", nargs="?", choices=["check", "show", "get", "set"], default="check")
    x.add_argument("key", nargs="?")
    x.add_argument("value", nargs="?")
    x = add("update", cmd_update, "更新到最新版本；没装成会自动退回")
    x.add_argument("--check", action="store_true", help="只看有没有新的")
    x.add_argument("--back", action="store_true", help="退回上一次更新之前的版本")
    x.add_argument("--auto", action="store_true", help="网关每天自己跑的，不用手动加")
    x = add("report", cmd_report, "打包日志发给别人看（去掉聊天内容、账号、密钥）")
    x.add_argument("--out", help="存到哪，默认在桌面")
    x = add("setup", cmd_setup, "填知识库地址（安装时会问）")
    x.add_argument("--wiki")
    x.add_argument("--again", action="store_true")
    x.add_argument("--check", action="store_true")
    add("reset-identity", cmd_reset, "换人用：收起旧状态，重新认人")
    a = p.parse_args(argv)
    if getattr(a, "req", "x") is None and a.cmd not in ("kb",) and not (a.cmd in ("pool", "device") and a.action == "list"):
        p.error("要给 --req")
    try:
        return a.f(a) or 0
    except Refused as e:
        print(e)
        return e.code
    except AuthError as e:
        print("飞书登录失效：%s\n在终端运行 user-lark-cli auth login 扫码" % e)
        return 4
    except Uncertain as e:
        print("说不准写进去没有：%s\n先去看一眼，确认没有再重来" % e)
        return 8
    except LarkError as e:
        print("没做成：%s" % e)
        return 1


if __name__ == "__main__":
    sys.exit(main())
