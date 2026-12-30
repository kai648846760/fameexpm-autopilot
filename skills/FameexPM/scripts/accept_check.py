#!/usr/bin/env python3
"""检查验收文档：每一端有没有配图、有没有写「见某条」、不通过的有没有写应该是什么。只读，不改文档。

  accept_check.py <验收文档链接或编号>
  accept_check.py 本地.xml

写法见 reference/accept-doc.md。有没过的，退出码 1。
"""
import json, os, re, subprocess, sys
from html.parser import HTMLParser

END = r"(?:app|web|h5)"
LABEL = re.compile(r"\s*(%s(?:\s*[、,，/和]\s*%s)*)\s*(?:[：:（(]|$)" % (END, END), re.I)
REFER = re.compile(r"(?:(?<![不共相合])同|参?见|参考)\s*(?:上一?[条行]|第\s*\d+\s*[条行]|[A-Z]?\d{1,3}\s*[条行]?(?=[，,。；;：:、）)\s]|$))")
SKIP = re.compile(r"没验到|没有这个|没有该|不涉及")


class Tables(HTMLParser):
    """→ rows：每张表的每一行，一格是 [("p", 文字) 或 ("img", 名字)…]。合并的格子补到后面几行。"""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables, self.cell, self.text = [], None, None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "table":
            self.tables.append([])
            self.span = {}
        elif tag == "tr" and self.tables:
            self.row = {}
        elif tag in ("td", "th") and self.tables:
            c = 0
            while c in self.row or self.span.get(c, (0,))[0] > 0:
                if c not in self.row:
                    n, old = self.span[c]
                    self.row[c], self.span[c] = old, (n - 1, old)
                c += 1
            self.cell = self.row[c] = []
            if int(a.get("rowspan") or 1) > 1:
                self.span[c] = (int(a["rowspan"]) - 1, self.cell)
        elif self.cell is not None:
            if tag == "img":
                self.flush()
                self.cell.append(("img", a.get("name") or a.get("path") or ""))
            elif tag in ("p", "li", "br") or re.fullmatch(r"h[1-9]", tag):
                self.flush()

    handle_startendtag = handle_starttag

    def flush(self):
        if self.cell is not None and (self.text or "").strip():
            self.cell.append(("p", self.text.strip()))
        self.text = ""

    def handle_data(self, d):
        if self.cell is not None:
            self.text = (self.text or "") + d

    def handle_endtag(self, tag):
        if tag in ("p", "li"):
            self.flush()
        elif tag in ("td", "th"):
            self.flush()
            self.cell = None
        elif tag == "tr" and self.tables:
            for c, (n, old) in list(self.span.items()):
                if n > 0 and c not in self.row:
                    self.row[c], self.span[c] = old, (n - 1, old)
            self.tables[-1].append([self.row[c] for c in sorted(self.row)])


def words(cell):
    return "\n".join(t for k, t in cell if k == "p")


def check(xml):
    """→ (看了几行, [(行名, 问题)…])"""
    p, seen, bad = Tables(), 0, []
    p.feed(xml)
    for t in p.tables:
        head = [re.sub(r"\s", "", words(c)) for c in t[0]] if t else []
        if "是否验收通过" not in head:
            continue
        verdict, notes = head.index("是否验收通过"), [i for i, h in enumerate(head) if h in ("备注", "截图")]
        for r in t[1:]:
            if len(r) <= max([verdict] + notes):
                continue
            seen += 1
            name = " ".join(filter(None, (words(c).replace("\n", " ") for c in r[:2])))[:30]
            state, blocks = words(r[verdict]).strip(), [b for i in notes for b in r[i]]
            text = "\n".join(x for k, x in blocks if k == "p")
            say = lambda why: bad.append((name, why))                          # noqa: E731
            if not state:
                say("「是否验收通过」是空的")
            for m in REFER.finditer(text):
                say("写了「%s」：把内容直接写在这一行" % m.group(0).strip())
            if state == "没验到":
                if not text.strip():
                    say("没验到，没写原因")
                continue
            ends, shots, now = {}, {}, []
            for k, x in blocks:
                m = LABEL.match(x) if k == "p" else None
                if m:
                    now = [e.lower() for e in re.findall(END, m.group(1), re.I)]
                    for e in now:
                        ends[e] = ends.get(e, "") + x
                    if len(now) > 1:
                        say("「%s」合在一段：一端一段，图跟在各自下面" % m.group(1))
                elif k == "img":
                    for e in now:                       # 合写的已经提示拆开，不再重复说缺图
                        shots[e] = shots.get(e, 0) + 1
                elif k == "p":
                    for e in now:
                        ends[e] += x
            if not ends and state:
                say("没写是哪一端：开头写 app：、web：、h5：")
            for e, x in ends.items():
                if not shots.get(e) and not SKIP.search(x):
                    say("%s 没有配图" % e)
            if state == "不通过" and not re.search(r"应|PRD", text):
                say("没写应该是什么")
    return seen, bad


SCOPE = (("怎么进到这一页（浏览器返回、面包屑、刷新、直接打开网址）", r"返回|面包屑|刷新|直接打开"),
         ("同一个操作的其他入口（横幅、卡片、页面底部）", r"入口|底部|横幅|位置\s*\d"),
         ("不同的人（没登录、没开通、没有这个身份）", r"没登录|未登录|没开通|未开通|没有.{0,6}身份|非.{0,4}员"),
         ("多语言", r"多语言|英文|外语"), ("白天和暗黑", r"暗黑|深色|白天|浅色"))


def uncovered(xml):
    """整份文档没有一行提到的方面。只提醒：纯后端的需求本来就用不上。"""
    p = Tables()
    p.feed(xml)
    rows = []
    for t in p.tables:
        head = [re.sub(r"\s", "", words(c)) for c in t[0]] if t else []
        if "是否验收通过" in head:                          # 只看操作和预期，备注里顺口提到的不算
            rows += ["\n".join(words(c) for c in r[:head.index("是否验收通过")]) for r in t[1:]]
    return [name for name, rx in SCOPE if not re.search(rx, "\n".join(rows))]


def main():
    if len(sys.argv) != 2 or sys.argv[1] in ("-h", "--help"):
        print(__doc__)
        return 0 if len(sys.argv) == 2 else 2
    at = sys.argv[1]
    if os.path.isfile(at):
        xml = open(at, encoding="utf-8").read()
    else:
        r = subprocess.run(["user-lark-cli", "docs", "read", at, "--doc-format", "xml", "--detail", "full"], capture_output=True, text=True, timeout=120)
        if r.returncode:
            print("文档没读到：%s" % (r.stderr or r.stdout)[:300], file=sys.stderr)
            return 2
        xml = json.loads(r.stdout)["document"]["content"]
    seen, bad = check(xml)
    if not seen:
        print("没找到带「是否验收通过」的表格，什么都没查", file=sys.stderr)
        return 2
    for name, why in bad:
        print("- %s：%s" % (name, why))
    print("看了 %d 行，%s" % (seen, "%d 行有问题，共 %d 处" % (len({n for n, _ in bad}), len(bad)) if bad else "都过了。红框和文字对不对得上，还要自己逐行看"))
    left = uncovered(xml)
    if left:
        print("提醒，没有一行验到：%s。用得上的补行，见 reference/accept-scope.md" % "；".join(left))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
