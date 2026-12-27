"""agent 的开工说明：模板在 prompts/，每个需求渲染一份。"""
from __future__ import annotations

import re

from pm.settings import REPO

VAR_RE = re.compile(r"\{\{([A-Z_]+)\}\}")


def render(name, **kv):
    t = (REPO / "prompts" / name).read_text("utf-8")
    left = set(VAR_RE.findall(t)) - set(kv)
    if left:
        raise KeyError("模板里没给值：%s" % "、".join(sorted(left)))
    return VAR_RE.sub(lambda m: str(kv[m.group(1)]), t)


def rel(path, workspace):
    p, w = str(path), workspace.rstrip("/") + "/"
    return p[len(w):] if p.startswith(w) else p
