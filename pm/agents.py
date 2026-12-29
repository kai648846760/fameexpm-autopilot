"""Paseo 里的 agent：建、送话、看时间线。送到 = 在它的时间线里看得到那条的编号。"""
from __future__ import annotations

import datetime
import json
import os
import re
import subprocess
import tempfile
import time

BUSY = {"running", "initializing", "starting", "busy"}
LABEL = "fpm"
# 前台命令满 60 秒自动转后台，新消息不会一直看不到（只对 Claude Code 有用，别的后端会忽略）
ENV = {"TZ": "Asia/Dubai", "CLAUDE_CODE_AUTO_BACKGROUND_TIMEOUT_MS": "60000"}
SCOPE = ("PASEO_AGENT_ID", "PASEO_AGENT_CWD", "PASEO_WORKSPACE_ID")
DOWN_RE = re.compile(r"DAEMON_(?:UNREACHABLE|NOT_RUNNING|CONNECTION_LOST)|cannot connect to daemon|ECONNREFUSED", re.I)


class AgentError(Exception):
    pass


class PaseoDown(AgentError):
    pass


def epoch(s):
    """Paseo 的时间 → 秒；认不出来 = 0"""
    try:
        return datetime.datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0


class Agents:
    def __init__(self, cfg):
        self.cfg, self.bin = cfg, os.path.expanduser(cfg["tools"]["paseo"])

    def _run(self, *args, timeout=60):
        env = {k: v for k, v in os.environ.items() if k not in SCOPE}
        try:
            p = subprocess.run([self.bin] + [str(a).replace("\0", "") for a in args], capture_output=True, text=True, timeout=timeout, env=env)
        except FileNotFoundError:
            raise PaseoDown("找不到 Paseo（%s）" % self.bin)
        except subprocess.TimeoutExpired:
            raise AgentError("paseo %s 超时" % args[0])
        if p.returncode:
            err = (p.stderr or p.stdout).strip()[-300:]
            raise (PaseoDown if DOWN_RE.search(err) else AgentError)("paseo %s：%s" % (args[0], err))
        return p.stdout

    def _json(self, *args, **kw):
        out = self._run(*args, "--json", **kw)
        try:
            return json.loads(out or "null")
        except ValueError:
            raise AgentError("paseo %s 的输出不是 JSON" % args[0])

    def all(self):
        """→ {需求号: {id, status, at 最后有动静的时刻, held 后台还有活或在等授权}}，只算本项目建的。"""
        out = {}
        for a in self._json("ls", "-g") or []:
            req = (a.get("labels") or {}).get(LABEL)
            if req and a.get("archivedAt") in (None, "", "None"):
                out[req] = {"id": a["id"], "status": str(a.get("status") or "").lower(), "at": epoch(a.get("updatedAt")),
                            "held": bool((a.get("backgroundWork") or {}).get("count") or a.get("waitingOn"))}
        return out

    def create(self, req, title, prompt):
        a = self.cfg["agent"]
        args = ["run", "--title", title, "--label", "%s=%s" % (LABEL, req), "--cwd", self.cfg["workspace"],
                "--provider", a["provider"], "--no-wait"]
        if a["mode"]:
            args += ["--mode", a["mode"]]
        if a["model"]:
            args += ["--model", a["model"]]
        for k, v in dict(ENV, FPM_REQ=req, PATH=os.environ.get("PATH", ""), **{k: os.environ[k] for k in ("FPM_STATE", "FPM_LOCAL") if k in os.environ}).items():
            args += ["--env", "%s=%s" % (k, v)]
        d = self._json(*args, prompt, timeout=150)
        aid = d.get("agentId") or d.get("id") or (d.get("agent") or {}).get("id")
        if not aid:
            raise AgentError("建了 agent 但没拿到编号")
        return aid

    def send(self, aid, text):
        with tempfile.NamedTemporaryFile("w", suffix=".txt", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            self._run("send", aid, "--prompt-file", f.name, "--behavior", "steer", "--no-wait", "--json")

    def timeline(self, aid, tail=80):
        d = self._json("logs", aid, "--tail", tail)
        return (d.get("items") if isinstance(d, dict) else d) or []

    def state_of(self, aid, token):
        """这条消息在 agent 那边：missing / pending（在，还没动）/ failed（接口报错）/ ok。"""
        items, at = self.timeline(aid), None
        for i, x in enumerate(items):
            if x.get("type") == "user_message" and token in str(x.get("text") or ""):
                at = i
        if at is None:
            return "missing"
        for x in items[at + 1:]:
            t = str(x.get("type") or "")
            if "error" in t.lower() or (t == "assistant_message" and str(x.get("text") or "").lstrip().startswith("[System Error]")):
                return "failed"
            if t in ("reasoning", "tool_call", "assistant_message", "user_message"):
                return "ok"
        return "pending"

    def confirm(self, aid, token, sec=8):
        end = time.time() + sec
        while True:
            s = self.state_of(aid, token)
            if s in ("ok", "failed") or time.time() > end:
                return s
            time.sleep(1.5)

    def reload(self, aid):
        self._run("agent", "reload", aid, "--json")

    def stop(self, aid):
        self._run("stop", aid, "--json")

    def archive(self, aid):
        """归档会话，侧栏那条（工作区）也一起收；里面还有别的会话就只收这一个。归档了还能 send 叫醒，之前聊的都在。"""
        rows = {a["id"]: a for a in self._json("ls", "-a", "-g") or []}
        self._run("archive", aid)
        ws = (rows.get(aid) or {}).get("workspaceId")
        if ws and not any(a.get("workspaceId") == ws and a.get("archivedAt") in (None, "", "None") for i, a in rows.items() if i != aid):
            try:
                self._run("workspace", "archive", ws)           # 不加 --force：里面有开着的终端之类，它会拒绝，就留着
            except AgentError:
                pass

    def commands(self, aid):
        """最近跑过的命令 [(编号, 命令)]，事后核查用。"""
        return [(x.get("callId"), str((x.get("detail") or {}).get("command") or "")) for x in self.timeline(aid, 150)
                if x.get("type") == "tool_call" and (x.get("detail") or {}).get("command")]
