"""时段：什么时候能主动找同事、什么时候加急。"""
from __future__ import annotations

import datetime as D


def tz(cfg):
    return D.timezone(D.timedelta(hours=cfg["outreach"]["tz_offset"]))


def now(cfg):
    return D.datetime.now(tz(cfg))


def in_hours(cfg, at=None):
    o, at = cfg["outreach"], at or now(cfg)
    return at.weekday() in o["workdays"] and o["start_hour"] <= at.hour < o["end_hour"]


def parse(cfg, s):
    """「2026-12-29 10:00」「2026-12-29」（当 10 点）「10:00」（今天，过了就明天）→ epoch"""
    s, n = s.strip(), now(cfg)
    for f in ("%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            d = D.datetime.strptime(s, f).replace(tzinfo=tz(cfg))
            return (d if "%H" in f else d.replace(hour=cfg["outreach"]["start_hour"])).timestamp()
        except ValueError:
            pass
    d = D.datetime.strptime(s, "%H:%M")
    d = n.replace(hour=d.hour, minute=d.minute, second=0, microsecond=0)
    return (d if d > n else d + D.timedelta(days=1)).timestamp()


def fmt(cfg, ts):
    return D.datetime.fromtimestamp(ts, tz(cfg)).strftime("%m-%d %H:%M")
