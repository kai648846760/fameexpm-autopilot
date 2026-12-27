"""写给人看的字：署名、写法检查、一条消息是谁说的。"""
from __future__ import annotations

import re

AI_TAIL_RE = re.compile(r"[（(]\s*[^（）()\n]{1,24}?\s*AI\s*[）)]\s*$", re.I)      # 别人的助理发的，也长这样
AI_HEAD_RE = re.compile(r"^\s*【[^】\n]{1,24}?\s*AI】", re.I)
AT_RE = re.compile(r'<at\b[^>]*>([^<]*)</at>')
LINK_RE = re.compile(r"\[([^\]]*)\]\([^)\s]+\)")
SIDE_RE = re.compile(r"(?<=[。！？!?；;\n])[ \t]*(另外(?!的|[一两二三四五六七八九十几\d])|此外|顺便|对了(?=[，,]))")
VAGUE_RE = re.compile(r"(?<![没所])有空(?=时|的时候|了|再|就|帮|看|回|处理)|抽空|方便的(?:时候|话)|尽快|(?<!请)稍后|晚点|asap", re.I)
ITEM_RE = re.compile(r"^\s*(?:\d{1,2}[.、)）](?!\d)|[-•*]\s)")
# 只有产品本人能下的结论：带了 PRD 原文也不直接发
DECISION_RE = re.compile(r"验收(?:已)?通过|可以上线|同意上线|准予上线|不用验收|评审(?:已)?通过|同意(?:这个|该|本次)?变更|改需求|延期到|接受延期|本期不做|砍掉")
PATH_RE = re.compile(r"/Users/\w+|/private/tmp|file://")


def visible(t):
    return re.sub(r"\*\*|https?://\S+", "", LINK_RE.sub(r"\1", AT_RE.sub(r"@\1", t or "")))


def ai_signed(t):
    t = (t or "").strip()
    return bool(AI_TAIL_RE.search(t) or AI_HEAD_RE.match(t))


def problems(t, limit=None):
    """→ 要改了再发的地方；没有就是空的。"""
    v, out = visible(t).strip(), []
    if not v:
        return ["是空的"]
    if limit and len(v) > limit:
        out.append("%d 字，超过 %d 字：只留结论和要对方做的，其余放文档" % (len(v), limit))
    if "\ufffd" in t:
        out.append("有乱码")
    if PATH_RE.search(t):
        out.append("有本机路径，对方打不开")
    quoted = re.sub(r"「[^」]*」|“[^”]*”", "", v)
    if SIDE_RE.search(quoted):
        out.append("夹带了别的事（另外 / 顺便）：有关的编进编号，无关的另发一条")
    m = VAGUE_RE.search(quoted)
    if m:
        out.append("时间说不准（「%s」）：写清几号几点前，没有硬时间就写「不急」" % m.group(0))
    long_ = [p for p in v.split("\n") if len(p) > 120]
    if long_:
        out.append("一段超过 120 字（「%s…」）：拆成编号，一条一件事" % long_[0][:14])
    n = best = 0
    for line in v.split("\n"):
        n = n + 1 if ITEM_RE.match(line) else 0 if line.strip() and not line.startswith("  ") else n
        best = max(best, n)
    if best > 5:
        out.append("一组列了 %d 条，最多 5 条" % best)
    if "使用者" in v:
        out.append("「使用者」是内部叫法，写名字")
    return out


def norm(t):
    """比对原文用：去掉空白、标点和格式记号，只留字。"""
    return re.sub(r"[\W_]+", "", re.sub(r"<[^>]+>", "", LINK_RE.sub(r"\1", t or ""))).lower()


def quoted_in(quote, doc):
    q = norm(quote)
    return len(q) >= 8 and q in norm(doc)
