#!/usr/bin/env python3
"""PRE 现货后台：用助理自己的账号查东西。只查不改，写操作的接口会被拦下。

  pre_cms.py check                       登录还有没有效；失效了自动重新登录
  pre_cms.py get /menus                  调一个查询接口，印出返回
  pre_cms.py get /coin-gift/list --body '{"pageNum":1,"pageSize":5}' [--method GET]
  pre_cms.py state PR-01234              要截图时：写一份给 playwright-cli state-load 用的登录状态，印出路径

账号写在配置 web.pre_cms_account；密码和谷歌验证密钥在这台电脑的钥匙串（fameex-pre-cms、fameex-pre-cms-ga），不印出来。
登录连错 2 次就停：先查原因，查清了再加 --reset。
"""
import argparse, base64, hashlib, hmac, json, os, pathlib, re, struct, subprocess, sys, time
import urllib.error, urllib.request

REPO = pathlib.Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO))
from pm import settings  # noqa: E402

MAX_FAIL, EXPIRED = 2, "106102"
WRITE = set("""add insert create save update modify edit change set reset delete del remove clear cancel close open enable disable switch lock unlock
freeze unfreeze submit pass reject refuse handle deal confirm bind unbind send resend push publish import upload grant assign transfer adjust revoke
retry execute run sync start stop login logout register password""".split())
NOUN = set("apply approve approval audit review process recharge withdraw back".split())       # 也常是名词：coin_donation_review_list 是查询
READ = set("list page query get detail details info search view count total export log logs record records history statistics menus".split())


def is_write(path):
    """路径里有写操作的词就拦；审核、申请、提币这类也可能是名词，以 list、detail 这类查询词结尾才放行。"""
    words = re.findall(r"[a-z]+", re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", path.split("?")[0]).lower())
    return not words or bool(WRITE & set(words)) or bool(NOUN & set(words)) and words[-1] not in READ


def totp(key, now=None):
    k = base64.b32decode(key.upper() + "=" * (-len(key) % 8))
    h = hmac.new(k, struct.pack(">Q", int(now if now is not None else time.time()) // 30), hashlib.sha1).digest()
    o = h[19] & 15
    return "%06d" % ((struct.unpack(">I", h[o:o + 4])[0] & 0x7FFFFFFF) % 10 ** 6)


class Cms:
    def __init__(self):
        c = settings.load()
        self.base, self.account = c["web"]["pre_cms"].rstrip("/"), c["web"]["pre_cms_account"]
        if not self.base or not self.account:
            sys.exit("还没有后台网址或账号：配置 web.pre_cms、web.pre_cms_account 是空的，告诉产品")
        self.auth = pathlib.Path(c["workspace"]) / "product_task/.auth"
        self.auth.mkdir(mode=0o700, parents=True, exist_ok=True)

    def read(self, name):
        try:
            return json.loads((self.auth / name).read_text("utf-8"))
        except (FileNotFoundError, ValueError):
            return {}

    def write(self, name, d):
        p = self.auth / name
        with os.fdopen(os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            json.dump(d, f)
        os.chmod(p, 0o600)
        return p

    def secret(self, service):
        p = subprocess.run(["security", "find-generic-password", "-s", service, "-a", self.account, "-w"], capture_output=True, text=True)
        if p.returncode or not p.stdout.strip():
            sys.exit("钥匙串里没有 %s，登录不了，告诉产品" % service)
        return p.stdout.strip()

    def call(self, path, body=None, method="POST", token="", uid=""):
        h = {"Content-Type": "application/json;charset=UTF-8", "User-Agent": "Mozilla/5.0", "exchange-language": "zh_CN", "X-UID": str(uid)}
        if token:
            h.update({"CSRFToken": token, "Cookie": "admin_token=" + token})
        r = urllib.request.Request(self.base + "/operate-api" + path, data=json.dumps(body or {}).encode() if method == "POST" else None, headers=h, method=method)
        try:
            with urllib.request.urlopen(r, timeout=20) as f:
                return json.loads(f.read())
        except urllib.error.HTTPError as e:
            return {"code": "http%d" % e.code, "msg": e.read()[:200].decode("utf-8", "replace")}

    def login(self):
        n = self.read("pre-cms-fails.json").get("n", 0)
        if n >= MAX_FAIL:
            sys.exit("登录已经连错 %d 次，停下了（错多了会锁 24 小时）。先查原因，查清了加 --reset 再试" % n)
        pw, ga = self.secret("fameex-pre-cms"), self.secret("fameex-pre-cms-ga")
        time.sleep(31 - time.time() % 30)                   # 换一个没用过的验证码
        self.write("pre-cms-fails.json", {"n": n + 1, "at": time.time()})      # 先记上，中途断了也算一次
        r = self.call("/ga_login_in", {"mobileNumber": self.account, "loginPword": pw, "googleAuthCode": totp(ga)})
        d = r.get("data") or {}
        if not d.get("token"):
            sys.exit("登录没成：%s %s（第 %d 次，连错 %d 次就停）" % (r.get("code"), r.get("msg"), n + 1, MAX_FAIL))
        self.write("pre-cms-fails.json", {"n": 0})
        self.write("pre-cms-agent.json", {"token": d["token"], "uid": d["id"]})
        return d["token"], d["id"]

    def token(self):
        d = self.read("pre-cms-agent.json")
        if d.get("token") and str(self.call("/menus", token=d["token"], uid=d["uid"]).get("code")) not in (EXPIRED, "http401"):
            return d["token"], d["uid"]
        return self.login()


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("action", choices=["check", "get", "state"])
    p.add_argument("path", nargs="?", help="get：接口路径；state：需求号")
    p.add_argument("--body", default="{}")
    p.add_argument("--method", default="POST", choices=["GET", "POST"])
    p.add_argument("--reset", action="store_true", help="查清了登录失败的原因，重新计数")
    a = p.parse_args()
    if a.action != "check" and not a.path:
        p.error("%s 后面要写%s" % (a.action, "接口路径" if a.action == "get" else "需求号"))
    if a.action == "get" and is_write(a.path):
        sys.exit("没调：%s 像是写操作，这个账号只查不改。确实是查询的，告诉产品" % a.path)
    c = Cms()
    if a.reset:
        c.write("pre-cms-fails.json", {"n": 0})
    token, uid = c.token()
    if a.action == "check":
        print("登录有效，账号 ID %s" % uid)
    elif a.action == "get":
        print(json.dumps(c.call(a.path, json.loads(a.body), a.method, token, uid), ensure_ascii=False, indent=1))
    else:
        host = re.sub(r"^https?://", "", c.base)
        ck = [{"name": k, "value": str(v), "domain": host, "path": "/", "expires": -1, "httpOnly": False, "secure": True, "sameSite": "Lax"}
              for k, v in (("admin_token", token), ("uid", uid))]
        print(c.write("pre-cms-%s.json" % re.sub(r"[^\w-]", "", a.path), {"cookies": ck, "origins": []}))


if __name__ == "__main__":
    main()
