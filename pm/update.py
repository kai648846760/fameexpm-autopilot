"""更新、退回、打包日志。只跟打了版本号（v1.2.3）的提交走：main 上没打版本号的不会到产品电脑上。"""
from __future__ import annotations

import datetime
import fcntl
import os
import re
import subprocess
import sys
import time

from pm import settings
from pm.lark import LarkError

REPO = settings.REPO
TAG_RE = re.compile(r"^v\d+\.\d+\.\d+$")
WAIT = 180          # 重启后多少秒内要活过来


class Bad(LarkError):
    pass


def git(*a, repo=None, ok=False, timeout=120):
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never")
    try:
        p = subprocess.run(["git", "-C", str(repo or REPO)] + list(a), capture_output=True, text=True, timeout=timeout, env=env, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        raise Bad("git %s 超时，多半是网络" % a[0])
    if p.returncode and not ok:
        raise Bad("git %s 没成：%s" % (a[0], (p.stderr or p.stdout).strip()[-200:]))
    return p.returncode == 0 if ok else p.stdout.strip()


def version(repo=None):
    try:
        return git("describe", "--tags", "--always", "--match", "v*", repo=repo)
    except LarkError:
        return "不知道"


def newest(repo=None):
    """→ 最新的版本号；已经包含在现在的代码里就是空。"""
    git("fetch", "--quiet", "--tags", "origin", repo=repo)
    tags = sorted((t for t in git("tag", "-l", "v*", repo=repo).split() if TAG_RE.match(t)), key=lambda t: [int(x) for x in t[1:].split(".")])
    return "" if not tags or git("merge-base", "--is-ancestor", tags[-1], "HEAD", repo=repo, ok=True) else tags[-1]


def notes(tag, repo=None):
    return git("for-each-ref", "--format=%(contents)", "refs/tags/" + tag, repo=repo).split("-----BEGIN")[0].strip()[:600]


class Updater:
    """run / alive / say 可以换掉，自检时不碰真的常驻任务。"""

    def __init__(self, st, repo=None, run=None, alive=None, say=print):
        self.st, self.repo, self.say = st, str(repo or REPO), say
        self.run = run or (lambda *a: subprocess.run(list(a), capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=900, cwd=self.repo))
        self.alive = alive or self._alive

    def _alive(self, since):
        while time.time() - since < WAIT:
            if self.st.read("health").get("alive", 0) > since + 1:
                return True
            time.sleep(3)
        return False

    def _installed(self):
        return self.run("bash", "scripts/service.sh", "status").returncode == 0

    def _restart(self, how="restart"):
        """→ 起来了没有。没装常驻任务的不用管。"""
        if not self._installed():
            return True
        t = time.time()
        return self.run("bash", "scripts/service.sh", how).returncode == 0 and self.alive(t)

    def _clean(self):
        d = git("status", "--porcelain", "--untracked-files=no", repo=self.repo)
        if d:
            raise Bad("程序文件被改过，不敢更新：\n%s\n不是你改的就把这几行发给给你装程序的人" % d[:300])

    def _lock(self):
        f = open(os.path.join(self.st.root, ".updating.lock"), "w")
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise Bad("正在更新，等它做完")
        return f

    def update(self, auto=False):
        """→ (变了没有, 说明)。新版本自检不过、起不来，就退回原来的。"""
        with self._lock():
            tag = newest(self.repo)
            if not tag:
                return False, "已经是最新的（%s）" % version(self.repo)
            if auto and self.st.read("update").get("skip") == tag:
                return False, "%s 上次没装成，等下一个版本" % tag
            self._clean()
            old, was = git("rev-parse", "HEAD", repo=self.repo), version(self.repo)
            changed = git("diff", "--name-only", "HEAD", tag, repo=self.repo).split("\n")
            if not git("merge", "--ff-only", "--quiet", tag, repo=self.repo, ok=True):
                raise Bad("%s 接不上现在的代码，要重新装一次" % tag)
            why = ""
            if {"install.sh", "scripts/tools.sh"} & set(changed):       # 可能多了要装的工具
                p = self.run("bash", "install.sh", "--no-service")
                why = "" if p.returncode == 0 else "有工具没装成：%s" % " ".join(re.findall(r"\[不行\] (.*)", p.stdout))[:200]
            if not why:
                p = self.run(sys.executable, "-I", "-B", "tests/run.py")
                why = "" if p.returncode == 0 else "自检没过"
            if not why and not self._restart("install" if "scripts/service.sh" in changed else "restart"):
                why = "重启后 %d 秒没起来" % WAIT
            if why:
                git("reset", "--hard", "--quiet", old, repo=self.repo)
                back = self._restart("install")
                with self.st.edit("update") as d:
                    d.update(skip=tag, why=why, at=time.time())
                raise Bad("%s 没装成（%s），已退回 %s%s" % (tag, why, was, "，照常能用" if back else "，但没起来：运行 ./install.sh"))
            with self.st.edit("update") as d:
                d.clear()
                d.update(prev=old, prev_name=was, now=tag, at=time.time())
            return True, "更新到 %s（原来是 %s）\n%s" % (tag, was, notes(tag, self.repo))

    def back(self):
        """退回上一次更新之前的版本。那个版本以后自动更新会跳过。"""
        with self._lock():
            d = self.st.read("update")
            if not d.get("prev"):
                raise Bad("没有可以退回的版本：这台电脑还没更新过")
            self._clean()
            git("reset", "--hard", "--quiet", d["prev"], repo=self.repo)
            up = self._restart("install")
            with self.st.edit("update") as x:
                x.clear()
                x.update(skip=d["now"], why="手动退回", at=time.time())
            if not up:
                raise Bad("退回 %s 了，但没起来：运行 ./install.sh" % d["prev_name"])
            return "退回 %s 了。自动更新会跳过 %s，等下一个版本" % (d["prev_name"], d["now"])


# ================================ 打包日志
HIDE = (
    (re.compile(r"https?://[^\s，。）)\"']+"), "<链接>"),
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "<邮箱>"),
    (re.compile(r"/(?:Users|home)/[^/\s:\"']+"), "~"),
    (re.compile(r"(?i)((?:token|key|secret|passw(?:or)?d|cookie|session|authorization|密码|验证码)\S{0,3}?\s*[=:：]\s*)(?:bearer\s+)?\S+"), r"\1<隐去>"),
    (re.compile(r"(?i)\b(?:phc|phx|sk|ghp|gho|github_pat|xox\w)[_-][\w-]{8,}"), "<密钥>"),
    (re.compile(r"\b(?=\w*\d)(?=\w*[A-Za-z])[A-Za-z0-9_]{20,}\b"), "<编号>"),
    (re.compile(r"(?<!\d)\+?\d{9,}(?!\d)"), "<数字>"),
)
LINE_RE = re.compile(r"^(\d{4}-\d\d-\d\d [\d:,]+ (?:INFO|WARNING|ERROR) )(.*)$")
FRAME_RE = re.compile(r'^\s+File ".*", line \d+, in |^Traceback|^\s+~*\^+|^During handling|^The above exception')
# 日志里我们自己写的固定句式，后面跟的可能是聊天原文，只留到冒号前面
KEEP_RE = re.compile(r"^(?:使用者 |看板改了|长连接断了|补漏：|归档 |设备收回来了|更新|watch \[watch\] )")


def scrub(line, names=()):
    """一行日志 → 能发给别人看的。认不出是什么的内容宁可去掉。"""
    s = line.rstrip("\n")
    for n in names:
        if n:
            s = s.replace(n, "<名字>")
    m = LINE_RE.match(s)
    head, rest = m.groups() if m else ("", s)
    for rx, to in HIDE:
        rest = rx.sub(to, rest)
    if m:
        if not KEEP_RE.match(rest):
            a, colon, b = rest.partition("：")
            rest = a + (colon + _err(b) if colon else "")
    elif not FRAME_RE.match(s):
        rest = _err(rest) if re.match(r"^[\w.]+(?:Error|Exception|Down|Refused|Uncertain|Interrupt|Exit)\b", rest) else "  …" if s.strip() else ""
    return (head + rest)[:300]


def _err(s):
    """报错说明：只留英文、数字和标点（聊天、文档内容几乎都带中文）。"""
    s = re.sub(r"[\"“「'].*", "<原文>", s)
    return re.sub(r"[^\x00-\x7f]+", "…", s)[:200]


def report(cfg, st, out, lines=400):
    """打包成一个文本文件，打开就能看清里面有什么。聊天、文档、草稿、状态文件都不放。"""
    me, h = st.read("identity"), st.read("health")
    names = (me.get("name"), str(me.get("id") or ""), os.environ.get("USER"))
    def v(*a):
        try:
            p = subprocess.run(list(a), capture_output=True, text=True, timeout=15, stdin=subprocess.DEVNULL)
            return (p.stdout or p.stderr).strip().split("\n")[0][:80] or "没输出"
        except (OSError, subprocess.TimeoutExpired):
            return "跑不了"
    q, u = st.read("queue"), st.read("update")
    keys = []
    def walk(d, p=""):
        for k, x in (d or {}).items():
            walk(x, p + k + ".") if isinstance(x, dict) else keys.append(p + k)
    try:
        walk(settings.read_local())
    except ValueError:
        keys.append("（local.json 格式坏了）")
    age = time.time() - h.get("alive", 0)
    rows = ["产品助理诊断 %s" % datetime.datetime.now().strftime("%Y-%m-%d %H:%M"), "里面没有聊天、文档内容、账号和密钥。",
            "", "版本：%s" % version(), "上次更新：%s" % (u.get("why") and "%s 没装上：%s" % (u.get("skip"), u["why"]) or u.get("now") or "没更新过"),
            "系统：macOS %s，Python %s" % (v("sw_vers", "-productVersion"), sys.version.split()[0]),
            "后端：%s %s" % (cfg["agent"]["provider"], cfg["agent"]["model"] or "默认模型"),
            "网关：%s" % ("在跑" if age < 120 else "没在跑，%s" % ("停了 %d 分钟" % (age / 60) if h.get("alive") else "没跑过")),
            "长连接：%s" % ("连着" if h.get("connected") and age < 120 else "断着"),
            "暂停：%s" % ("全部" if st.read("pause").get("all") else "%d 个需求" % len(st.read("pause").get("reqs") or [])),
            "排队：%d 条，最多试过 %d 次" % (len(q), max([m.get("tries", 0) for m in q.values()] or [0])),
            "改过的配置（只列名字）：%s" % ("、".join(keys) or "没有"), "", "== 工具"]
    rows += ["%s：%s" % (n, v(*c)) for n, c in (("user-lark-cli", (cfg["tools"]["lark"], "--version")), ("paseo", (os.path.expanduser(cfg["tools"]["paseo"]), "--version")),
                                              ("playwright-cli", ("playwright-cli", "--version")), ("agent-device", ("agent-device", "--version")),
                                              ("node", ("node", "--version")), (cfg["agent"]["provider"], (cfg["agent"]["provider"].split("/")[0], "--version")))]
    for f in ("gateway.log", "crash.log"):
        p = REPO / "logs" / f
        rows += ["", "== %s 最后 %d 行" % (f, lines)]
        if p.exists():
            with open(p, encoding="utf-8", errors="replace") as fh:
                tail = fh.readlines()[-lines:]
            rows += [x for x in (scrub(t, names) for t in tail) if x]
        else:
            rows.append("没有")
    with open(out, "w", encoding="utf-8") as f:
        f.write("\n".join(rows) + "\n")
    os.chmod(out, 0o600)
    return out
