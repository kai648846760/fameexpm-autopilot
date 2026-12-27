"""App 验收用哪台设备：先真机（安卓优先，再 iPhone），没有真机就开官方安卓模拟器（无头）。一次只给一个需求用。"""
from __future__ import annotations

import json
import os
import subprocess
import time

from pm.settings import REPO
from pm.talk import Refused

BUSY_CODE = 10
PORT = 5580
SERIAL = "emulator-%d" % PORT
AVD = "fameexpm"
OWN_SDK = os.path.expanduser("~/.local/share/fameexpm-android")


def run(*a, timeout=60, env=None):
    try:
        p = subprocess.run([str(x) for x in a], capture_output=True, text=True, timeout=timeout, env=dict(os.environ, **(env or {})))
        return p.returncode, p.stdout, p.stderr
    except FileNotFoundError:
        return 127, "", "找不到 %s，运行 ./install.sh" % a[0]
    except subprocess.TimeoutExpired:
        return 124, "", "%s 超时" % a[0]


def connected():
    """→ (能用的设备, 要告诉使用者的话)"""
    notes, rows = [], []
    code, out, err = run("agent-device", "devices", "--json")
    if code:
        notes.append("agent-device 列不出设备：%s" % (err or out).strip()[-200:])
    else:
        d = json.loads(out)
        rows = (d.get("data") or d).get("devices") or []
    code, out, _ = run("adb", "devices")
    for line in out.splitlines()[1:]:
        if "unauthorized" in line:
            notes.append("有台安卓手机连着但没授权：在手机上点「允许 USB 调试」")
        elif "offline" in line:
            notes.append("有台安卓手机连着但是离线：重新插一下线")
    return rows, notes


def ios_ready(cfg):
    """驱动 iPhone 要 Xcode + 开发者签名，缺一样都不行。→ 缺什么；空 = 可以"""
    code, out, _ = run("xcrun", "--find", "devicectl")
    if code:
        return "这台电脑没装 Xcode"
    if not (cfg["app"]["ios_team_id"] and cfg["app"]["ios_runner_bundle"]):
        return "没配苹果开发者签名（app.ios_team_id、app.ios_runner_bundle）"
    return ""


def choose(rows, app, ios_missing):
    """→ (设备 或 None=开模拟器, 说明)。按 app.prefer 的顺序；app.serial 指定了就只认那台。"""
    real = [r for r in rows if r.get("kind") == "device" and r.get("target", "mobile") == "mobile" and r.get("booted")]
    if app["serial"]:
        real = [r for r in real if r["id"] == app["serial"]]
    notes = []
    for want in app["prefer"]:
        got = [r for r in real if r["platform"] == want]
        if want == "emulator":
            return None, notes
        if got and want == "ios" and ios_missing:
            notes.append("连着 iPhone，但驱动不了：%s" % ios_missing)
        elif got:
            return got[0], notes
    raise Refused(1, "；".join(notes + ["没有能用的设备。接一台打开了 USB 调试的安卓手机"]))


def sdk():
    """装齐了的安卓 SDK；都不齐就用我们自己的目录。"""
    for d in (os.environ.get("ANDROID_HOME"), OWN_SDK, os.path.expanduser("~/Library/Android/sdk"), "/opt/homebrew/share/android-commandlinetools"):
        if d and all(os.path.exists(os.path.join(d, x)) for x in ("emulator/emulator", "platform-tools/adb", "avd-fameexpm/%s.ini" % AVD)):
            return d
    return OWN_SDK


def booted():
    return run("adb", "-s", SERIAL, "shell", "getprop", "sys.boot_completed", timeout=15)[1].strip() == "1"


def start_emulator(cfg, wait=240):
    if booted():
        return
    d, emu = sdk(), os.path.join(sdk(), "emulator/emulator")
    if not os.path.exists(os.path.join(d, "avd-fameexpm/%s.ini" % AVD)):
        print("第一次用模拟器，正在下载（2 GB 左右，几分钟到十几分钟）…", flush=True)
        p = subprocess.run(["bash", str(REPO / "scripts/tools.sh"), "emulator"], env=dict(os.environ, FPM_IMAGE=cfg["app"]["image"]))
        if p.returncode:
            raise Refused(1, "模拟器没装成，多半是网络：开代理再试")
        d, emu = sdk(), os.path.join(sdk(), "emulator/emulator")
    a = [emu, "-avd", AVD, "-port", str(PORT), "-no-audio", "-no-boot-anim", "-no-snapshot", "-memory", str(cfg["app"]["ram_mb"])]
    if cfg["app"]["headless"]:
        a.append("-no-window")
    (REPO / "logs").mkdir(exist_ok=True)
    with open(REPO / "logs/emulator.log", "w") as f:
        p = subprocess.Popen(a, stdin=subprocess.DEVNULL, stdout=f, stderr=f, start_new_session=True,
                             env=dict(os.environ, ANDROID_HOME=d, ANDROID_SDK_ROOT=d, ANDROID_AVD_HOME=os.path.join(d, "avd-fameexpm")))
    end = time.time() + wait
    while time.time() < end:
        if booted():
            return
        if p.poll() is not None:
            raise Refused(1, "模拟器起不来，看 logs/emulator.log")
        time.sleep(2)
    stop_emulator()
    raise Refused(1, "模拟器 %d 秒还没开好，先关掉了。电脑太忙的话晚点再试" % wait)


def stop_emulator():
    run("adb", "-s", SERIAL, "emu", "kill", timeout=20)


def params(dev):
    """尺寸这些先量好：坐标、截图都要用。"""
    if dev["platform"] != "android":
        return "系统 %s" % dev.get("osVersion", "没读到")
    sh = lambda *a: run("adb", "-s", dev["id"], "shell", *a, timeout=15)[1].strip().replace("\n", "，")     # noqa: E731
    return "安卓 %s，%s，%s" % (sh("getprop", "ro.build.version.release"), sh("wm", "size"), sh("wm", "density"))


def session(req):
    return req.lower().replace("-", "")


def take(cfg, st, req):
    """占一台设备 → 设备。别的需求在用就报忙。"""
    now = time.time()
    with st.edit("device") as d:
        if d.get("req") not in (None, req):
            raise Refused(BUSY_CODE, "设备正在给 %s 用，用 pm.py wake 约 15 分钟后再来" % d["req"])
        again = dict(d) if d.get("id") else None
        d.update(req=req, at=now)
    try:
        rows, notes = connected()
        if again and (again["kind"] == "emulator" and booted() or any(r["id"] == again["id"] and r.get("booted") for r in rows)):
            return dict(again, notes=[])
        dev, more = choose(rows, cfg["app"], ios_ready(cfg) if any(r["platform"] == "ios" and r.get("kind") == "device" for r in rows) else "")
        if dev is None:
            start_emulator(cfg)
            dev = {"platform": "android", "id": SERIAL, "name": "官方安卓模拟器", "kind": "emulator"}
        got = {"platform": dev["platform"], "id": dev["id"], "name": dev.get("name") or dev.get("model") or "", "kind": dev["kind"], "osVersion": dev.get("osVersion", "")}
        got["params"] = params(got)
    except BaseException:
        with st.edit("device") as d:
            d.clear()
        raise
    with st.edit("device") as d:
        d.update(got)
    return dict(got, req=req, notes=notes + more)


def release(st, req=None):
    """用完还回去：关会话；模拟器一起关掉，不占内存。"""
    d = st.read("device")
    if not d or (req and d.get("req") != req):
        return False
    if d.get("id"):
        run("agent-device", "close", "--session", session(d["req"]), timeout=40)
        if d["kind"] == "emulator":
            stop_emulator()
    with st.edit("device") as x:
        x.clear()
    return True


def reap(cfg, st, live, busy, now=None):
    """占着设备、但助理已经停下很久的：收回来。"""
    d = st.read("device")
    if not d or (now or time.time()) - d.get("at", 0) < cfg["app"]["idle_min"] * 60:
        return False
    if (live.get(d["req"]) or {}).get("status") in busy:
        return False
    return release(st)


def show(cfg, d):
    flag = "--serial" if d["platform"] == "android" else "--udid"
    s = session(d["req"])
    out = ["用这台：%s（%s，%s）" % (d["name"], "模拟器" if d["kind"] == "emulator" else "真机", d["params"])]
    out += ["注意：%s" % x for x in d["notes"]]
    out += ["打开：agent-device open %s --foreground --session %s --platform %s %s %s" % (
        cfg["app"]["package"] if d["platform"] == "android" else cfg["app"]["ios_bundle"] or "<用 agent-device apps 查>", s, d["platform"], flag, d["id"]),
        "用完：pm.py device release"]
    if d["platform"] == "ios":
        out.insert(1, "先设：export AGENT_DEVICE_IOS_TEAM_ID=%s AGENT_DEVICE_IOS_BUNDLE_ID=%s" % (cfg["app"]["ios_team_id"], cfg["app"]["ios_runner_bundle"]))
    return "\n".join(out)
