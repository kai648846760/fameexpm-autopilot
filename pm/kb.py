"""查规则：业务规则现状（准）→ 产品需求总目录 → 飞书搜索（都是历史资料）→ GBrain（可选）。每条都写明来自哪里、算不算数。"""
from __future__ import annotations

import hashlib
import re
import subprocess
import time

from pm.lark import AuthError, LarkError
from pm.settings import state_dir

WIKI_RE = re.compile(r"^(?:https?://[^/\s]+/wiki/)?([A-Za-z0-9]{20,})(?:[/?#]\S*)?$")
DOCX_RE = re.compile(r"\[\*\*([^\]*]+)\*\*\]\((https?://[^)\s#]+/docx/([A-Za-z0-9]{20,}))\)")


class KB:
    def __init__(self, cfg, lark, st):
        self.cfg, self.k, self.lark, self.st = cfg, cfg["knowledge"], lark, st
        self.dir = state_dir() / "kb"

    def _doc(self, url):
        """读文档，缓存几个小时。"""
        self.dir.mkdir(parents=True, exist_ok=True)
        f = self.dir / (hashlib.sha1(url.encode()).hexdigest()[:16] + ".md")
        if f.exists() and time.time() - f.stat().st_mtime < self.k["cache_hours"] * 3600:
            return f.read_text("utf-8")
        t = self.lark.doc(url)
        f.write_text(t, "utf-8")
        return t

    def forget(self, url):
        f = self.dir / (hashlib.sha1(url.encode()).hexdigest()[:16] + ".md")
        if f.exists():
            f.unlink()

    # ---- 规则页在知识库里的位置
    def inspect(self, url):
        """产品填的地址能不能用 → {title, url, edit}；不能用就说清为什么。"""
        m = WIKI_RE.search(url.strip())
        if not m:
            raise LarkError("要知识库页面的链接，长这样：https://….larksuite.com/wiki/…")
        try:
            n = self.lark.read("wiki", "node-get", m.group(1))
            can = self.lark.read("drive", "perm-me", n["url"]).get("can") or {}
        except AuthError:
            raise
        except LarkError as e:
            raise LarkError("打不开这个页面，请它的主人把你加进知识库：%s" % str(e)[:160])
        return {"title": n["title"], "url": n["url"], "edit": bool(can.get("edit"))}

    def root(self, create=False):
        """「业务规则现状」那一页 → 节点；配置里的页面换了就重新找。"""
        url = self.k["wiki_url"]
        if not url:
            return None
        tok = re.sub(r"[?#].*", "", url).rstrip("/").split("/")[-1]
        c = self.st.read("kb_nodes")
        if c.get("base") == tok and c.get("root"):
            return c["root"]
        base = self.lark.read("wiki", "node-get", tok)
        kids = self._kids(base["spaceId"], tok)
        node = next((n for n in kids if n["title"] == self.k["rules_title"]), None)
        if not node and create:
            node = self.lark.write("wiki", "node-create", "--title", self.k["rules_title"], "--parent-node-token", tok, "--obj-type", "docx")
        if node:
            with self.st.edit("kb_nodes") as d:
                d.clear()
                d.update(base=tok, root={"nodeToken": node["nodeToken"], "spaceId": node["spaceId"]})
            return d["root"]
        return None

    def _kids(self, space, parent):
        return self.lark.read("wiki", "node-list", "--space-id", space, "--parent-node-token", parent).get("nodes") or []

    def pages(self):
        r = self.root()
        return self._kids(r["spaceId"], r["nodeToken"]) if r else []

    def add_rule(self, business, req, rule, source, date):
        """写一条现行规则。被取代的旧规则由 agent 用 docs update 划掉，这里只加。→ 页面链接"""
        r = self.root(create=True)
        if not r:
            raise LarkError("没配 knowledge.wiki_url，不知道写到哪")
        page = next((n for n in self.pages() if n["title"] == business), None)
        if not page:
            page = self.lark.write("wiki", "node-create", "--title", business, "--parent-node-token", r["nodeToken"], "--obj-type", "docx")
        body = "- %s\n  - 来源：[%s](%s)，%s 起生效" % (rule.strip().replace("\n", "\n  "), req, source, date)
        self.lark.write("docs", "append", page["url"], "--markdown", body)
        self.forget(page["url"])
        return page["url"]

    # ---- 查
    @staticmethod
    def grep(text, words, n=6):
        """含全部词的行优先；没有就取含得最多的（至少一半）。"""
        rows = []
        for i, line in enumerate(text.split("\n")):
            low = line.lower()
            hit = sum(w in low for w in words)
            if hit and len(line.strip()) > 3:
                rows.append((hit, -i, re.sub(r"<[^>]+>", " ", line).strip()[:400]))
        rows = [x for x in rows if x[0] * 2 >= len(words)]
        return [x[2] for x in sorted(rows, reverse=True)[:n]]

    def search(self, query):
        """→ [{level, where, url, lines}]。哪个来源读不到就写明读不到，不当成没有。"""
        words = [w.lower() for w in re.split(r"[\s,，、]+", query) if w]
        out = []

        def part(level, f):
            try:
                out.extend(dict(x, level=level) for x in f())
            except (LarkError, OSError, subprocess.SubprocessError) as e:
                out.append({"level": level, "where": "读不到", "url": "", "lines": [str(e)[:200]]})

        if self.k["wiki_url"]:
            part("现行规则", lambda: [{"where": p["title"], "url": p["url"], "lines": x} for p in self.pages()
                                  for x in [self.grep(p["title"] + "\n" + self._doc(p["url"]), words)] if x])
        if self.k["use_catalog"]:
            part("历史资料·产品需求总目录", lambda: self._catalog(words))
        if self.k["use_drive_search"]:
            part("历史资料·飞书搜索", lambda: [
                {"where": x["title"], "url": x["url"], "lines": ["改于 %s" % time.strftime("%Y-%m-%d", time.localtime(x.get("editTime") or 0))]}
                for x in self._drive(query, words)])
        if self.k["use_gbrain"]:
            part("补充·GBrain", lambda: [{"where": "gbrain", "url": "", "lines": self._gbrain(query)}])
        return out

    def _drive(self, query, words):
        """飞书搜索要求每个词都命中，几个词一起常常是空的：空了就拆开搜。"""
        got = self.lark.read("drive", "search", query, "--page-size", "10").get("items") or []
        if not got and len(words) > 1:
            seen = set()
            for w in sorted(words, key=len, reverse=True)[:3]:
                for x in self.lark.read("drive", "search", w, "--page-size", "4").get("items") or []:
                    if x["url"] not in seen:
                        seen.add(x["url"])
                        got.append(x)
        return got

    def warm(self):
        """先把总目录和规则页读进缓存：第一次现读要二十几秒。"""
        if self.k["use_catalog"]:
            self._catalog(["\0"])
        for p in self.pages():
            self._doc(p["url"])

    def _catalog(self, words):
        cat = self._doc(self.cfg["places"]["catalog"])
        subs = {u: n for n, u, _ in DOCX_RE.findall(cat)}
        ranked = sorted(subs, key=lambda u: -sum(w in subs[u].lower() for w in words))
        out = []
        for u in ranked:
            x = self.grep(self._doc(u), words, 3)
            if x:
                out.append({"where": subs[u], "url": u, "lines": x, "_n": sum(w in x[0].lower() for w in words)})
        out.sort(key=lambda x: -x.pop("_n"))
        return out[:6]

    def _gbrain(self, query):
        p = subprocess.run([self.cfg["tools"]["gbrain"], "search", query], capture_output=True, text=True, timeout=40, cwd=self.cfg["workspace"])
        if p.returncode:
            raise OSError((p.stderr or p.stdout)[-200:])
        return p.stdout.strip().split("\n")[:12]

    @staticmethod
    def show(rows):
        if not rows:
            return "都没查到。换个说法再试（同义词、英文名、页面名）；还没有就当「没有记录」，不要自己编规则。"
        out, last = [], None
        for r in rows:
            if r["level"] != last:
                last = r["level"]
                out.append("\n## %s%s" % (last, "" if last == "现行规则" else "（不代表线上现在的规则，用之前要核实）"))
            out.append("- %s %s" % (r["where"], r["url"]))
            out += ["    %s" % x for x in r["lines"]]
        return "\n".join(out).strip()
