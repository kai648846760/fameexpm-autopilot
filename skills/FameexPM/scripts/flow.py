#!/usr/bin/env python3
"""把流程描述（JSON）排成 Lucky 样式的飞书画板。

  flow.py 流程.json --out 目录      检查 + 排版，写出 nodes.json（给画板）和 preview.svg（先看图）
  user-lark-cli whiteboard update <画板编号> --source 目录/nodes.json --input-format raw --overwrite

描述的写法见 reference/flowchart.md。检查不通过时不写文件，退出码 1。
"""
import argparse, heapq, html, json, math, pathlib, sys

ROLE = {  # 头色、泳道底、节点底、节点框
    "front": ("#117c72", "#f5f7fa", "#f3f8ff", "#77aaf3"),
    "back": ("#117c72", "#f4fcfa", "#eafaf6", "#15a78f"),
    "admin": ("#763fe6", "#faf7ff", "#f5efff", "#8860e9"),
    "other": ("#667085", "#fafafa", "#ffffff", "#98a2b3"),
}
JUDGE, ERROR = ("#fff8df", "#e1a51b"), ("#fff1f0", "#d96e74")
INK, GREY, LINE, RULE, STAGE = "#263449", "#8f959e", "#344054", "#d8e0e8", "#596579"
KINDS = ("step", "judge", "error", "sub", "start", "end")
WIDTH = {"step": 380, "sub": 380, "judge": 420, "error": 280, "start": 300, "end": 340}
SIDES = {"top": (0.5, 0, 1), "right": (1, 0.5, 2), "bottom": (0.5, 1, 3), "left": (0, 0.5, 4)}
OUT = {"top": (0, -1), "right": (1, 0), "bottom": (0, 1), "left": (-1, 0)}
ROW_GAP, COL_GAP, PAD, STRIP, HEAD = 60, 72, 48, 52, 40


def text_w(s, size):
    return sum(size if ord(c) > 0x2E80 else size * 0.58 for c in s)


def wrap(s, size, width):
    out = []
    for para in s.split("\n"):
        line = ""
        for c in para:
            if line and text_w(line + c, size) > width:
                out.append(line)
                line = ""
            line += c
        out.append(line)
    return out


def lines_of(n):
    inner = n["w"] * 0.62 if n["kind"] == "judge" else n["w"] - (72 if n["kind"] in ("start", "end") else 32)
    out = [(t, 16, INK) for t in wrap(n["text"], 16, inner)]
    if n.get("note"):
        out += [(t, 14, GREY) for t in wrap(n["note"], 14, inner)]
    return out


def size(n):
    n["w"] = n.get("width") or WIDTH[n["kind"]]
    need = sum(s * 1.5 for _, s, _ in lines_of(n))
    if n["kind"] == "judge":
        n["h"] = max(110, math.ceil(need / 0.4))
    else:
        n["h"] = max(58, math.ceil(need + 24))


def check(spec):
    bad, seen = [], {}
    blocks = [spec] + spec.get("subflows", [])
    for b in blocks:
        lanes = {l["id"] for l in b.get("lanes", [])} or {None}
        for st in b["stages"]:
            for row in st["rows"]:
                spots = set()
                for n in row:
                    n.setdefault("kind", "step")
                    n.setdefault("col", 0)
                    if n["id"] in seen:
                        bad.append(f"节点编号重复：{n['id']}")
                    seen[n["id"]] = n
                    if n["kind"] not in KINDS:
                        bad.append(f"{n['id']}：kind 只能是 {'、'.join(KINDS)}")
                    if n.get("lane") not in lanes:
                        bad.append(f"{n['id']}：泳道 {n.get('lane')} 不存在")
                    if (n.get("lane"), n["col"]) in spots:
                        bad.append(f"{n['id']}：同一行同一列已经有节点")
                    spots.add((n.get("lane"), n["col"]))
        for l in b.get("lanes", []):
            if l["role"] not in ROLE:
                bad.append(f"泳道 {l['id']}：role 只能是 {'、'.join(ROLE)}")
    outs, ins = {}, {}
    for e in spec["links"]:
        for k in ("from", "to"):
            if e[k] not in seen:
                bad.append(f"连线指向不存在的节点：{e[k]}")
        outs.setdefault(e["from"], []).append(e)
        ins.setdefault(e["to"], []).append(e)
    for i, n in seen.items():
        o = outs.get(i, [])
        if n["kind"] == "judge":
            if len(o) < 2:
                bad.append(f"{i}：判断至少要有两条线，现在 {len(o)} 条")
            if any(not e.get("text") for e in o):
                bad.append(f"{i}：判断的每条线都要写「是 / 否」或条件")
            if not n["text"].rstrip().endswith(("？", "?")):
                bad.append(f"{i}：判断要写成问句")
        if n["kind"] == "error" and not n.get("note"):
            bad.append(f"{i}：异常要用 note 写清怎么处理、用户接着能做什么")
        if n["kind"] in ("step", "sub", "start") and not o:
            bad.append(f"{i}：走到这里断了，没有下一步")
        if n["kind"] != "start" and i not in ins:
            bad.append(f"{i}：没有线走到这里")
    if not any(n["kind"] == "end" for n in seen.values()):
        bad.append("没有结束节点")
    return bad, seen


def layout(block, x0, y0, shapes, blocked, bands):
    """排一块（主图或一个子流程），返回右边和底边。"""
    lanes = block.get("lanes") or [{"id": None, "name": block["title"], "role": block.get("role", "back")}]
    rows = [r for st in block["stages"] for r in st["rows"]]
    x = x0
    for l in lanes:
        cols = {}
        for n in (n for r in rows for n in r if n.get("lane") == l["id"]):
            size(n)
            n["role"] = l["role"]
            cols[n["col"]] = max(cols.get(n["col"], 0), n["w"])
        l["x"], cx = x, x + PAD
        bands["x"].append((x, cx))
        for c in sorted(cols):
            for n in (n for r in rows for n in r if n.get("lane") == l["id"] and n["col"] == c):
                n["x"] = cx + (cols[c] - n["w"]) / 2
            cx += cols[c]
            bands["x"].append((cx, cx + COL_GAP))
            cx += COL_GAP
        if cols:
            cx -= COL_GAP
            bands["x"].pop()
        else:
            cx += 240
        bands["x"].append((cx, cx + PAD))
        l["w"] = max(cx + PAD - x, text_w(l["name"], 18) + 40)
        x += l["w"]
    y, marks = y0 + HEAD, []
    named = any(st.get("name") for st in block["stages"])
    for k, st in enumerate(block["stages"], 1):
        if named:
            marks.append((y, f"{k:02d}　{st['name']}"))
            blocked.append((x0 + 8, y + 10, x0 + 32 + text_w(marks[-1][1], 16), y + 38))
            y += STRIP
        bands["y"].append((y - (12 if named else 0), y + (24 if named else ROW_GAP / 2)))
        y += 24 if named else ROW_GAP / 2
        for r in st["rows"]:
            h = max(n["h"] for n in r)
            for n in r:
                n["y"] = y + (h - n["h"]) / 2
            y += h
            bands["y"].append((y, y + ROW_GAP))
            y += ROW_GAP
    for l in lanes:
        head, floor, _, _ = ROLE[l["role"]]
        shapes.append(dict(kind="rect", x=l["x"], y=y0, w=l["w"], h=y - y0, fill=floor, line=RULE, lw=1))
        shapes.append(dict(kind="rect", x=l["x"], y=y0, w=l["w"], h=HEAD, fill=head, line=head, lw=1, rows=[(l["name"], 18, "#ffffff")]))
    for my, name in marks:
        if my > y0 + HEAD:
            shapes.append(dict(kind="rule", x=x0, y=my, w=x - x0))
        shapes.append(dict(kind="text", x=x0 + 16, y=my + 12, w=text_w(name, 16) + 24, h=26, rows=[(name, 16, STAGE)]))
    return x, y


def port(n, side):
    fx, fy, _ = SIDES[side]
    return round(n["x"] + n["w"] * fx, 2), round(n["y"] + n["h"] * fy, 2)


def route(links, nodes, blocked, bands):
    """在列间和行间的空白里走直角线：不穿节点，少拐弯，不和去别处的线重叠。"""
    boxes = [(n["x"] - 8, n["y"] - 8, n["x"] + n["w"] + 8, n["y"] + n["h"] + 8) for n in nodes.values()] + blocked
    xs = {round(a + (b - a) * t, 2) for a, b in bands["x"] for t in (.3, .5, .7)}
    ys = {round(a + (b - a) * t, 2) for a, b in bands["y"] for t in (.3, .5, .7)}
    for n in nodes.values():
        for s in SIDES:
            px, py = port(n, s)
            (xs if s in ("top", "bottom") else ys).add(px if s in ("top", "bottom") else py)
    xs, ys = sorted(xs), sorted(ys)
    ix, iy = {v: i for i, v in enumerate(xs)}, {v: i for i, v in enumerate(ys)}
    mid = {round((a + b) / 2, 2) for band in bands.values() for a, b in band}
    used, ports = [], {}
    fan_in = {i: sum(e["to"] == i for e in links) for i in nodes}

    def clear(a, b):
        x1, x2, y1, y2 = min(a[0], b[0]), max(a[0], b[0]), min(a[1], b[1]), max(a[1], b[1])
        return not any(x2 > l and x1 < r and y2 > t and y1 < d for l, t, r, d in boxes)

    def clash(a, b, e):
        """同一个起点或同一个终点的线可以共用一段（分开、汇合），别的不行。"""
        cost = 0
        for c, d, f in used:
            if e["to"] == f["to"]:
                continue
            flat, flat2 = a[1] == b[1], c[1] == d[1]
            if flat == flat2:
                k, m = (1, 0) if flat else (0, 1)
                if e["from"] != f["from"] and abs(a[k] - c[k]) < 6 and min(max(a[m], b[m]), max(c[m], d[m])) - max(min(a[m], b[m]), min(c[m], d[m])) > 1:
                    cost += 3000
            else:
                cost += 260 * cross(a, b, c, d)
        return cost

    def step_out(p, side):
        """从边框走到节点外第一条能走的线。"""
        dx, dy = OUT[side]
        line = ys if dy else xs
        at = p[1] if dy else p[0]
        sign = dy or dx
        for v in (line if sign > 0 else reversed(line)):
            if (v - at) * sign > 8.01:
                return (p[0], v) if dy else (v, p[1])
        return None

    def find(e):
        a, b = nodes[e["from"]], nodes[e["to"]]
        heap, best, goals, back = [], {}, {}, {}
        for s in [e["out"]] if e.get("out") else ["top", "left", "right"] if b["y"] + b["h"] < a["y"] else ["bottom", "left", "right"]:
            p = port(a, s)
            q = step_out(p, s)
            if q:
                c = ((400 if s == "bottom" else 900) if e.get("text") else 0) * ports.get((e["from"], s, "out"), 0) + 2500 * ports.get((e["from"], s, "in"), 0) + (0 if s in ("top", "bottom") else 25 if a["kind"] == "judge" else 300)
                c += abs(p[0] - q[0]) + abs(p[1] - q[1]) + clash(p, q, e)
                st = (q, 0 if OUT[s][0] else 1)
                if c < best.get(st, 1e18):
                    best[st], back[st] = c, ("P", p)
                    heapq.heappush(heap, (c, st))
        for s in [e["in"]] if e.get("in") else ["top", "left", "right"]:
            p = port(b, s)
            q = step_out(p, s)
            if q:
                goals.setdefault(q, []).append((p, 0 if OUT[s][0] else 1, 2500 * ports.get((e["to"], s, "out"), 0) + (0 if s == "top" else 100 if fan_in[e["to"]] > 1 else 300)))
        # 上下或左右正对着的，直接一条线
        for so, si in (("bottom", "top"), ("right", "left"), ("left", "right")):
            p, q = port(a, so), port(b, si)
            if e.get("out", so) != so or e.get("in", si) != si:
                continue
            k = 0 if so == "bottom" else 1
            d = (q[1] - p[1]) if so == "bottom" else (q[0] - p[0]) * (1 if so == "right" else -1)
            if abs(p[k] - q[k]) < 1 and d > 0 and not ports.get((e["from"], so, "out")):
                dx, dy = OUT[so]
                if clear((p[0] + dx * 9, p[1] + dy * 9), (q[0] - dx * 9, q[1] - dy * 9)) and clash(p, q, e) < 3000:
                    return [p, q]
        done, end, top = set(), None, 1e18
        while heap:
            c, st = heapq.heappop(heap)
            if st in done or c >= top:
                continue
            done.add(st)
            q, d = st
            for p, gd, extra in goals.get(q, []):
                t = c + extra + abs(p[0] - q[0]) + abs(p[1] - q[1]) + (0 if gd == d else 120) + clash(q, p, e)
                if t < top:
                    top, end = t, (st, p)
            i, j = ix[q[0]], iy[q[1]]
            for di, dj in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                if not (0 <= i + di < len(xs) and 0 <= j + dj < len(ys)):
                    continue
                r = (xs[i + di], ys[j + dj])
                if not clear(q, r):
                    continue
                nd = 0 if di else 1
                nc = c + abs(r[0] - q[0]) + abs(r[1] - q[1]) + (0 if nd == d else 120 if (q[1] if nd == 0 else q[0]) in mid else 132) + clash(q, r, e)
                ns = (r, nd)
                if nc < best.get(ns, 1e18):
                    best[ns], back[ns] = nc, st
                    heapq.heappush(heap, (nc, ns))
        if not end:
            return None
        st, pts = end[0], [end[1]]
        while st[0] != "P":
            pts.append(st[0])
            st = back[st]
        pts.append(st[1])
        pts.reverse()
        out = [pts[0]]
        for k in range(1, len(pts) - 1):
            a, b, c = out[-1], pts[k], pts[k + 1]
            if not (a[0] == b[0] == c[0] or a[1] == b[1] == c[1]):
                out.append(b)
        return out + [pts[-1]]

    for e in links:
        if e.get("dashed"):  # 去子流程的虚线从右边出去
            e.setdefault("out", "right")

    def aligned(e):
        a, b = nodes[e["from"]], nodes[e["to"]]
        dx, dy = abs(port(a, "top")[0] - port(b, "top")[0]), abs(port(a, "left")[1] - port(b, "left")[1])
        return (0 if dx < 1 and b["y"] > a["y"] or dy < 1 else 1, dx + dy)

    bad = []
    for e in sorted(links, key=aligned):
        pts = find(e)
        if not pts:
            bad.append(f"{e['from']} → {e['to']}：排不出不穿过节点的线，换一下列（col）或行")
            continue
        e["pts"] = pts
        for who, p, way in ((e["from"], pts[0], "out"), (e["to"], pts[-1], "in")):
            side = next(s for s in SIDES if port(nodes[who], s) == p)
            e[way + "_side"] = side
            ports[(who, side, way)] = ports.get((who, side, way), 0) + 1
        for a, b in zip(pts, pts[1:]):
            if clash(a, b, e) >= 3000:
                bad.append(f"{e['from']} → {e['to']}：和别的线重叠，换一下列，或指定 out / in")
            used.append((a, b, e))
    crossed = []
    for k, e in enumerate(links):
        e["shared"] = ports.get((e["from"], e.get("out_side"), "out"), 0) > 1
        for f in links[k + 1:]:
            if e.get("pts") and f.get("pts") and e["to"] != f["to"] and e["from"] != f["from"] and any(
                    cross(a, b, c, d) for a, b in zip(e["pts"], e["pts"][1:]) for c, d in zip(f["pts"], f["pts"][1:])):
                crossed.append(f"{e['from']} → {e['to']} 和 {f['from']} → {f['to']} 交叉")
    return bad, crossed


def cross(a, b, c, d):
    if (a[1] == b[1]) == (c[1] == d[1]):
        return False
    h, v = ((a, b), (c, d)) if a[1] == b[1] else ((c, d), (a, b))
    return (min(h[0][0], h[1][0]) < v[0][0] < max(h[0][0], h[1][0])
            and min(v[0][1], v[1][1]) < h[0][1] < max(v[0][1], v[1][1]))


def label_at(e):
    """连线文字放在第一段；几条线共用第一段时放到靠近终点的那段，免得叠在一起。"""
    pts = e["pts"][::-1] if e.get("shared") else e["pts"]
    seg = [math.dist(a, b) for a, b in zip(pts, pts[1:])]
    k = 1 if e.get("shared") and seg[0] < 50 and len(seg) > 1 else 0  # 最后一段太短，文字会盖住箭头
    d = min(seg[k] / 2, 46)
    (x1, y1), (x2, y2) = pts[k:k + 2]
    t = (sum(seg[:k]) + d) / sum(seg)
    return 1 - t if e.get("shared") else t, x1 + (x2 - x1) * d / seg[k], y1 + (y2 - y1) * d / seg[k]


def rgb(c):
    return int(c[1:], 16)


def fill(c):
    return {"fillStyleList": {"data": [{"fillType": 0, "color": rgb(c), "active": True, "opacity": 100, "uuid": 0}]}}


def rich(paras, align=1):
    """paras: [(文字, 字号, 颜色)]，一项一行；行已经折好，不靠飞书自己折。"""
    text, marks, table = "", [], {}
    for k, (t, s, c) in enumerate(paras):
        t = t if k == len(paras) - 1 else t + "\n"
        text += t
        marks += [1000 + k] * (len(t.encode("utf-16-le")) // 2)
        table[str(1000 + k)] = {"fontSize": s, "fontWeight": "Regular", "fill": fill(c), "lineThrough": False, "italic": False, "underline": False}
    return {"text": text, "fontFamily": "Noto Sans SC", "fontSize": paras[0][1], "fontWeight": "Regular", "sizeMode": 2,
            "horizontalAlign": align, "verticalAlign": 1, "paragraphSpacing": 0, "textCase": 0, "fill": fill(paras[0][2]),
            "overrideInfo": {"characterStyleOverrides": {"data": marks}, "styleOverrideTable": {"data": table}},
            "lineThrough": False, "padding": 0, "italic": False, "underline": False,
            "paragraphStyles": {"data": [{"indent": 0, "listType": 0, "listBeginIndex": 0, "quote": False} for _ in text.split("\n")]}}


def shape_node(i, x, y, w, h, form, bg, line, lw, paras, align=1):
    base = {"x": x, "y": y, "angle": 0, "width": w, "height": h, "isUniform": False, "hFlip": False, "vFlip": False, "skewX": 0}
    code = 0x64000000  # 自定义颜色在 theme 里的写法：0x64 + 颜色
    info = {"baseV2": base, "compositeShape": {"shapeType": form}, "zIndexCapabilityV2": {}, "flip": {"hFlip": False, "vFlip": False},
            "fillV2": fill(bg) if bg else {"fillStyleList": {}},
            "borderV2": {"borderStyleItem": {"lineWidth": lw or 1, "position": 0}, "colorFillStyleList": fill(line)["fillStyleList"] if line else {}},
            "theme": {"fillColorCode": code + rgb(bg) if bg else 0, "textColorCode": -1, "textBackgroundColorCode": -1, "borderStyleCode": 1,
                      "borderWidthCode": lw or 1, "borderColorCode": code + rgb(line) if line else 0, "fillCodeType": 1, "borderColorCodeType": 1,
                      "textColorCodeType": 0, "textBgColorCodeType": 0}}
    if paras:
        info["textV2"] = rich(paras, align)
        info["theme"].update(textColorCode=code + rgb(paras[0][2]), textColorCodeType=1)
    return {"id": i, "info": info}


def link_node(i, e, ids):
    (x1, y1), pts = e["pts"][0], e["pts"]
    x0, y0 = min(p[0] for p in pts), min(p[1] for p in pts)
    rel = [{"x": round(p[0] - x0, 2), "y": round(p[1] - y0, 2), "edited": True} for p in pts]

    def end(who, side):
        fx, fy, snap = SIDES[side]
        return {"objectId": who, "position": {"x": fx, "y": fy}, "snapTo": snap, "attachType": 1}
    conn = {"startObject": end(ids[e["from"]], e["out_side"]), "endObject": end(ids[e["to"]], e["in_side"]), "shape": 1,
            "startPoint": {**rel[0], "edited": False}, "endPoint": {**rel[-1], "edited": False},
            "turningPoints": {"data": rel[1:-1]} if len(rel) > 2 else {}, "captions": {}, "crossLine": False}
    if e.get("text"):
        style = rich([(e["text"], 14, INK)])
        style.update(sizeMode=0, overrideInfo={"characterStyleOverrides": {}, "styleOverrideTable": {}}, paragraphStyles={})
        conn["captions"] = {"data": [{"textStyle": style, "t": label_at(e)[0], "autoDirection": False, "positionType": 0, "textBoxWidth": -1}]}
    dash = {"dashes": {"data": [6, 6]}} if e.get("dashed") else {}
    return {"id": i, "info": {
        "baseV2": {"x": x0, "y": y0, "angle": 0, "width": max(p[0] for p in pts) - x0, "height": max(p[1] for p in pts) - y0, "isUniform": False},
        "borderV2": {"borderStyleItem": {"lineWidth": 2, "advanceSettings": {"start": 0, "end": 1, **dash}}}, "connectorV2": conn,
        "theme": {"fillColorCode": -1, "textColorCode": -1, "textBackgroundColorCode": -1, "borderStyleCode": -1, "borderWidthCode": -1,
                  "borderColorCode": -1, "connectTypeCode": 1, "connectStyleCode": 2 if dash else 1, "connectWidthCode": 2,
                  "connectColor": 0x64000000 + rgb(LINE), "iconBorderColor": -1, "iconFillColor": -1, "fillCodeType": 1, "borderColorCodeType": 1},
        "zIndexCapabilityV2": {}, "opacity": {"fillOpacity": 100, "borderOpacity": 100}}}


def look(n):
    if n["kind"] == "judge":
        return 10, *JUDGE, 2
    if n["kind"] == "error":
        return 8, *ERROR, 1
    _, _, bg, line = ROLE[n["role"]]
    return {"sub": 21, "start": 1, "end": 1}.get(n["kind"], 8), bg, line, 1


def to_nodes(shapes, nodes, links):
    # 编号要用飞书自己的样子（o1:1、c1:1），写入时工具会换成新的
    out, ids = [], {i: f"o1:{k}" for k, i in enumerate(nodes, len(shapes) + 1)}
    for k, s in enumerate(shapes, 1):
        i = f"o1:{k}"
        if s["kind"] == "text":
            node = shape_node(i, s["x"], s["y"], s["w"], s["h"], 0, None, None, 0, s["rows"], 0)
            del node["info"]["compositeShape"], node["info"]["fillV2"]
        elif s["kind"] == "rule":
            node = shape_node(i, s["x"], s["y"], s["w"], 1, 11, RULE, RULE, 1, None)
        else:
            node = shape_node(i, s["x"], s["y"], s["w"], s["h"], 11, s["fill"], s.get("line"), s.get("lw", 0), s.get("rows"))
        out.append(node)
    for i, n in nodes.items():
        out.append(shape_node(ids[i], n["x"], n["y"], n["w"], n["h"], *look(n), lines_of(n)))
    return out + [link_node(f"c1:{k}", e, ids) for k, e in enumerate(links, 1)]


def to_svg(shapes, nodes, links, w, h):
    side = max(w, h)  # 画布留成正方形，qlmanage 出图才不会裁掉右边或下边
    o = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {side} {side}" width="{side}" height="{side}" font-family="PingFang SC,Noto Sans SC,sans-serif">',
         f'<defs><marker id="a" markerWidth="9" markerHeight="8" refX="8" refY="4" orient="auto" markerUnits="userSpaceOnUse"><path d="M0 0L9 4L0 8z" fill="{LINE}"/></marker></defs>',
         f'<rect width="{side}" height="{side}" fill="#fff"/>']

    def words(rows, cx, cy, anchor="middle"):
        y = cy - sum(s * 1.5 for _, s, _ in rows) / 2
        for t, s, c in rows:
            y += s * 1.5
            o.append(f'<text x="{cx}" y="{y - s * .42}" font-size="{s}" fill="{c}" text-anchor="{anchor}">{html.escape(t)}</text>')
    for s in shapes:
        if s["kind"] != "text":
            o.append(f'<rect x="{s["x"]}" y="{s["y"]}" width="{s["w"]}" height="{s.get("h", 1)}" fill="{s.get("fill", RULE)}" stroke="{s.get("line", "none")}"/>')
        if s.get("rows"):
            left = s["kind"] == "text"
            words(s["rows"], s["x"] if left else s["x"] + s["w"] / 2, s["y"] + s["h"] / 2, "start" if left else "middle")
    for e in links:
        p = " ".join(f"{x},{y}" for x, y in e["pts"])
        dash = 'stroke-dasharray="6 6"' if e.get("dashed") else ""
        o.append(f'<polyline points="{p}" fill="none" stroke="{LINE}" stroke-width="2" marker-end="url(#a)" {dash}/>')
    for n in nodes.values():
        form, bg, line, lw = look(n)
        x, y, a, b = n["x"], n["y"], n["w"], n["h"]
        if form == 10:
            o.append(f'<polygon points="{x + a / 2},{y} {x + a},{y + b / 2} {x + a / 2},{y + b} {x},{y + b / 2}" fill="{bg}" stroke="{line}" stroke-width="{lw}"/>')
        else:
            o.append(f'<rect x="{x}" y="{y}" width="{a}" height="{b}" rx="{b / 2 if form == 1 else 0 if form == 21 else 8}" fill="{bg}" stroke="{line}" stroke-width="{lw}"/>')
            if form == 21:
                o.append(f'<path d="M{x + 12} {y}v{b}M{x + a - 12} {y}v{b}" stroke="{line}"/>')
        words(lines_of(n), x + a / 2, y + b / 2)
    for e in links:
        if e.get("text"):
            _, x, y = label_at(e)
            tw = text_w(e["text"], 14) + 8
            o.append(f'<rect x="{x - tw / 2}" y="{y - 11}" width="{tw}" height="22" fill="#fff"/>')
            words([(e["text"], 14, INK)], x, y)
    return "\n".join(o + ["</svg>"])


def build(spec):
    bad, nodes = check(spec)
    if bad:
        return bad, [], None
    shapes, blocked, bands = [], [], {"x": [], "y": []}
    title = spec["title"]
    shapes.append(dict(kind="text", x=40, y=24, w=text_w(title, 28) + 40, h=42, rows=[(title, 28, INK)]))
    right, bottom = layout(spec, 40, 90, shapes, blocked, bands)
    for sub in spec.get("subflows", []):
        first = next((e for e in spec["links"] if e.get("dashed") and e["to"] in {n["id"] for st in sub["stages"] for r in st["rows"] for n in r}), None)
        top = 90
        if first and "y" in nodes[first["from"]]:  # 子流程第一步和主图里的入口对齐，虚线才是直的
            for n in sub["stages"][0]["rows"][0]:
                size(n)
            a, lead = nodes[first["from"]], max(n["h"] for n in sub["stages"][0]["rows"][0])
            top = a["y"] + a["h"] / 2 - lead / 2 - HEAD - (STRIP + 24 if sub["stages"][0].get("name") else ROW_GAP / 2)
        bands["x"].append((right, right + 100))
        right, low = layout(sub, right + 100, max(90, top), shapes, blocked, bands)
        bottom = max(bottom, low)
    bad, crossed = route(spec["links"], nodes, blocked, bands)
    if bad:
        return bad, crossed, None
    return [], crossed, (to_nodes(shapes, nodes, spec["links"]), to_svg(shapes, nodes, spec["links"], right + 40, bottom + 40))


def main():
    ap = argparse.ArgumentParser(description="把流程描述排成 Lucky 样式的飞书画板")
    ap.add_argument("spec")
    ap.add_argument("--out", required=True, help="输出目录")
    a = ap.parse_args()
    bad, crossed, made = build(json.loads(pathlib.Path(a.spec).read_text("utf-8")))
    if bad:
        print("没有生成，先改这些：\n- " + "\n- ".join(bad), file=sys.stderr)
        return 1
    out = pathlib.Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "nodes.json").write_text(json.dumps(made[0], ensure_ascii=False), "utf-8")
    (out / "preview.svg").write_text(made[1], "utf-8")
    for c in crossed:
        print(f"提醒：{c}。能换列、换行，或让一支就地结束，就别交叉")
    print(f"已生成 {out}/nodes.json、{out}/preview.svg，先看 preview.svg 再写画板")
    return 0


if __name__ == "__main__":
    sys.exit(main())
