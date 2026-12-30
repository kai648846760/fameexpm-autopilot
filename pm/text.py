"""写给人看的字：署名、写法检查、一条消息是谁说的。"""
from __future__ import annotations

import re

AI_TAIL_RE = re.compile(r"[（(]\s*[^（）()\n]{1,24}?\s*AI\s*[）)]\s*$", re.I)      # 别人的助理发的，也长这样
AI_HEAD_RE = re.compile(r"^\s*【[^】\n]{1,24}?\s*AI】", re.I)
AT_RE = re.compile(r'<at\b[^>]*>([^<]*)</at>')
LINK_RE = re.compile(r"\[([^\]]*)\]\([^)\s]+\)")
SIDE_RE = re.compile(r"(?<=[。！？!?；;\n])[ \t]*(另外(?!的|[一两二三四五六七八九十几\d])|此外|顺便|对了(?=[，,]))")
VAGUE_RE = re.compile(r"(?<![没所])有空(?=时|的时候|了|再|就|帮|看|回|处理)|抽空|方便的(?:时候|话)|尽快|(?<!请)稍后|晚点|asap", re.I)
# i-have-adhd 第 8、10 条：开场白、结尾客套、大惊小怪、套话。原文在 skills/FameexPM/reference/i-have-adhd
HEAD_RE = re.compile(r"^(?:\s*(?:【[^】\n]*】|@\S+))*\s*")
# 基本客套保留（问好、打扰一下、关于你问的、有问题随时找我），去掉开头的问好再看后面
HELLO_RE = re.compile(r"(?:[A-Za-z][\w.]{0,15}\s*)?(?:你好|您好|早(?:上好)?|上午好|下午好|哈喽|嗨|hi|hello|打扰(?:一下|了|下))(?:[，,。！!～~\s]+|$)", re.I)
OPEN_RE = re.compile(r"(?:在吗)[^\n，,。！!～~]{0,4}(?:[，,。！!～~\n]|$)"
                     r"|(?:(?:好的|好嘞|当然(?:可以)?|没问题|收到|明白了?)[，,。！!～~\s]*)?(?:让我(?:来|先|们|看)|下面(?:我|是|为)|接下来我(?:来|会|将)|我来(?:帮|给|为|说|解释|看|梳理|总结|回答)|我(?:先)?看(?:了)?一下[，,。])"
                     r"|(?:这是(?:个|一个)|这个问题(?:问得)?|问得)(?:很|非常)?好|(?:首先)?感谢(?:你|您)?的?(?:提问|提醒|反馈)", re.I)
CLOSE_RE = re.compile(r"希望(?:这|以上|对你|对您|能)[^\n。]{0,8}(?:帮助|帮到|有用)"
                      r"|还(?:有|需要)(?:什么|其他|其它|别的)?(?:问题|疑问|需要我|要我|我可以|我能)[^\n。？?]{0,8}[吗么][？?]?|(?:以上)?仅?供(?:你|您)?参考[。！!]?\s*$")
ALARM_RE = re.compile(r"哎呀|糟糕|天哪|不好了|(?:非常|十分|实在|深感)抱歉|(?:似乎|好像|貌似)(?:是)?(?:出|有)了?(?:一?点|些)?(?:小)?问题")
FLUFF_RE = re.compile(r"值得(?:注意|一提)的是|需要(?:说明|指出)的是|总(?:的来说|而言之)|综上所述|众所周知|不难发现|赋能|抓手|颗粒度|组合拳")
ITEM_RE = re.compile(r"^\s*(?:\d{1,2}[.、)）](?!\d)|[-•*]\s)")
# 只有产品本人能下的结论：带了 PRD 原文也不直接发
DECISION_RE = re.compile(r"验收(?:已)?通过|可以上线|同意上线|准予上线|不用验收|评审(?:已)?通过|同意(?:这个|该|本次)?变更|改需求|延期到|接受延期|本期不做|砍掉")
URL_RE = re.compile(r"\[[^\]\n]*\]\([^)\s]+\)|https?://[^\s，。；、）)」*]+")
IMG_RE = re.compile(r"!\[([^\]\n]*)\]\(<?([^)>\n]+)>?\)")
PATH_RE = re.compile(r"/Users/\w+|/private/tmp|file://")


def visible(t):
    return re.sub(r"\*\*|https?://\S+", "", LINK_RE.sub(r"\1", AT_RE.sub(r"@\1", t or "")))


def bold(line):
    """整行加粗，但避开链接：星号会粘进网址，点开就是坏的。"""
    out, at = [], 0
    for m in list(URL_RE.finditer(line)) + [None]:
        s = line[at:m.start() if m else len(line)]
        k = s.replace("**", "").strip()
        out.append(s.replace("**", "").replace(k, "**%s**" % k, 1) if re.search(r"\w", k) else s.replace("**", ""))
        if m:
            out.append(m[0])
            at = m.end()
    return "".join(out)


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
    body = HEAD_RE.sub("", quoted, count=1)
    while HELLO_RE.match(body):
        body = body[HELLO_RE.match(body).end():]
    for rx, s, why in ((OPEN_RE, body, "开场白（「%s」）：删掉，第一行直接写答案或要对方做什么"),
                       (CLOSE_RE, quoted, "结尾客套（「%s」）：删掉，写完就停；还有事没完就写下一步"),
                       (ALARM_RE, quoted, "语气（「%s」）：平铺直叙，写什么不对、为什么、怎么办"),
                       (FLUFF_RE, quoted, "套话（「%s」）：删掉，直接说事")):
        m = rx.match(s) if rx is OPEN_RE else rx.search(s)
        if m:
            out.append(why % m.group(0).strip()[:16])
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


# 「PRD 已补好，附截图」：对方早就拿到结论了，这不算新内容
NOT_NEW_RE = re.compile(r"\s*(?:(?:PRD|文档|截图|附图|图)[^，,。；;]{0,24}(?:补|更新|改好|改完|写好|写进|附|贴|标黄)[^，,。；;]{0,12}|(?:已)?(?:附|补)[^，,。；;]{0,6}(?:截图|图|链接)[^，,。；;]{0,6})(?:[，,。；;]\s*(?:已)?(?:附|补|带)[^，,。；;]{0,6}(?:截图|图|链接)[^，,。；;]{0,6})?[。.]?\s*", re.I)


# 向产品要的是「条件」不是「决定」：测试账号、测试资金、替他登录拖滑块、换节点。这些先自己解决
_ACC = r"(?:测试|带单员|带单|跟单者?|TEST|PRE)(?:[ \u4e00-\u9fff]{0,4})账号"
NEED_RE = re.compile(r"(?:没有|缺|需要|要用|(?<!不)要|给(?:一个|个|我)?|用哪个|借)[^\n。；;，,「」]{0,10}" + _ACC +
                     r"|(?:给|往)[^\n。；;]{0,12}账号[^\n。；;]{0,6}(?:转|充|空投|发)[^\n。；;]{0,8}(?:USDT|体验金|资金)"
                     r"|(?:请|麻烦)[^\n。；;]{0,24}(?:登录一次|拖一下|滑块|换个?节点|换到[^\n。；;]{0,10}节点|OpenVPN|连上[^\n。；;]{0,6}VPN)", re.I)


def invite_lacks(t):
    """发到群里的评审邀请（写了几点评审）缺哪个会议链接；不是邀请、都有的是空的。"""
    call = any("评审" in x and re.search(r"\d{1,2}\s*(?:[:：]\s*\d{2}|点)", x) and not re.search(r"评审(?:视频|结论|完|过)|纪要|取消|不评审", x)
               for x in visible(t).splitlines())
    if not call:
        return []
    return [name for name, rx in (("会议邀请（calendar share 的 link）", r"larksuite\.com/calendar/share\?|feishu\.cn/calendar/share\?"),
                                  ("视频会议（calendar meeting 的 vc.url）", r"//vc[\w-]*\.(?:larksuite\.com|feishu\.cn)/j/\d+")) if not re.search(rx, t)]


# 他在问进度
ASK_PROGRESS_RE = re.compile(r"(?:处理|验收?|做|改|写|弄|跑|查|进行)[^，,。；;\n]{0,6}(?:如何|怎么样|怎样)(?:了|[?？]|\s*$)|(?:怎么样|如何)了|还?没(?!有?问题)[^，,。；;\n]{0,8}(?:好|完|结论)|(?:好|完)了?(?:没|吗|么)|(?:结论|结果)[^，,。；;\n]{0,4}没(?:有)?(?:给|发|出)|进度|(?:还要|要)多久|几点(?:能|可以)?(?:好|完)", re.I)
# 话里还欠着：正在做、做完再说
PROMISE_RE = re.compile(r"正在(?:重新?)?(?:验|跑|看|查|改|处理|补|写|做|传)|(?:验|跑|改|写|查|做|补|传|走|弄)完了?[^。；;\n]{0,14}(?:告诉|发给|给你|再说|汇报)|还?在(?:补跑|重跑|跑着|传)"
                        r"|我(?:先|再|这就|现在)[^。；;\n]{0,20}(?:看|查|改|补|验)|\d+\s*分钟(?:后|内)|(?:大约|大概)\s*\d+\s*分钟|\d{1,2}[:：]\d{2}\s*前(?:写|给|补|验|做|改|发)")
# 自己加了规则再请他认
OWN_RULE_RE = re.compile(r"是我(?:自己)?(?:补|加|推)的|我(?:自己)?(?:补|加)的规则|是我(?:按|照)[^。；;\n]{0,24}推(?:的|出)")
FINAL_OPT_RE = re.compile(r"^\s*(?:可以)?定稿")
_LEFT_RE = re.compile(r"没(?:有)?(?:验到|走查|核对|核实|看过|实测)|还没(?:有)?(?:验|走查|查|看|补|做|写|定)|待补|【待定】")


def unfinished(t):
    """请他定稿的话里，哪一句说明还没做完；没有就是空的。「没有剩下没验到的」不算。"""
    for x in re.split(r"[，,。；;！!\n]", visible(t or "")):
        if _LEFT_RE.search(x) and not re.search(r"没有(?:剩|还|任何)|不再有|不剩|0\s*(?:处|条|个)", x):
            return x.strip()[:30]
    return ""


# 介绍文档、附件里有什么：点开就看得到，不用说
ABOUT_DOC_RE = re.compile(r"(?:每[一]?[条行处个项]|各条|逐条|条条)(?:(?!要|请|得|需|没|缺)[^，,。；;\n]){0,6}(?:有|附|配|带|标)了?[^，,。；;\n]{0,6}(?:截图|配图|红框|说明|图)"
                          r"|(?:写|标|注明|列)(?:清楚?|明)?了?[^。；;\n]{0,8}现在(?:是|显示)?(?:什么|怎样|怎么样)[^。；;\n]{0,8}应该(?:是|显示)?(?:什么|怎样|怎么样)"
                          r"|(?:文档|表格)(?:里|中)?[^，,。；;\n]{0,4}(?:都|已经?)(?:写|标|列)(?:得很?)?(?:清楚|明白|全)了?")
RESULT_RE = re.compile(r"验收(?:结果|结论)")


def result_extra(t):
    """发给同事的话里多余的：介绍文档写了什么；验收结论里又把条目抄了一遍。→ 要改的地方"""
    v, out = re.sub(r"「[^」]*」|“[^”]*”", "", visible(t)), []
    m = ABOUT_DOC_RE.search(v)
    if m:
        out.append("「%s」删掉：文档里有什么，点开就看得到。只写结论、链接、要对方做什么" % m.group(0))
    if RESULT_RE.search(v) and re.search(r"\d+\s*条不通过", v) and any(ITEM_RE.match(x) for x in v.split("\n")):
        out.append("验收结论不把条目抄进消息：只写条数和链接，先后顺序排在文档第一块里，照 stages/08-accept.md「验收结论，发需求群」")
    return out


# 「做好了，来看」：说的人在等产品看效果
READY_RE = re.compile(r"(?:改|修|做|开发|处理|部署|更新|发|弄)(?:好|完)了?|(?:已经?|都)(?:部署|更新|发布|发到|上到|提测)|包(?:已经?)?(?:发|好|出)了|可以(?:去|来|开始)?(?:看|验|测|体验|试)|(?:帮忙|麻烦|辛苦)(?:看|验收|体验)(?:一)?下", re.I)
NOT_READY_RE = re.compile(r"(?:还没|没有|没|未|不)(?:改|修|做|开发|处理|部署|更新|发|弄)(?:好|完)?|(?:好|完)了?[吗么嘛没]|(?:好|完)了?(?:以后|之后|后|再|告诉|跟我|叫我|喊我)|(?:什么时候|几点|多久|预计|明天|后天|下周)[^，,。；;\n]{0,12}(?:好|完|可以)|可以(?:看|验|测|体验|试)[^，,。；;\n]{0,6}[吗么?？]", re.I)


def ready_to_look(t):
    """有没有哪一句是说做好了、可以看了。问句、还没好的不算。"""
    return any(READY_RE.search(x) and not NOT_READY_RE.search(x) for x in re.split(r"[，,。；;！!\n]", visible(t or "")))


def self_confirmed(t, name):
    """发给同事的话里写了「产品本人哪天确认的」→ 那几个字；没有就是空的。消息本来就是以他的名义发的，不用再说。"""
    who = "|".join(re.escape(x) for x in (name, "产品") if x)
    day = r"(?:\d{4}\s*[-/年.]\s*)?\d{1,2}\s*[-/月.]\s*\d{1,2}\s*[日号]?(?:\s*\d{1,2}[:：]\d{2})?|今天|昨天|刚才|刚刚|刚"
    rx = re.compile(r"(?<![等请找由让])(?<![等请找由让][ @])@?(?:%s)\s*(?:(?:在|于)?\s*(?:%s))?\s*(?:已经|已)?\s*(?:确认|拍板|同意|定)(?:过|了|的|好)*(?=[，,。；;：:！!）)\s]|$)" % (who, day), re.I)
    m = rx.search(re.sub(r"「[^」]*」|“[^”]*”", "", visible(t)))
    return m.group(0).strip() if m else ""


def norm(t):
    """比对原文用：去掉空白、标点和格式记号，只留字。"""
    return re.sub(r"[\W_]+", "", re.sub(r"<[^>]+>", "", LINK_RE.sub(r"\1", t or ""))).lower()


def quoted_in(quote, doc):
    q = norm(quote)
    return len(q) >= 8 and q in norm(doc)
