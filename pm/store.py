"""状态文件：一个主题一个 JSON，写之前加锁，先写临时文件再改名。网关和 agent 跑的命令是不同进程，都经过这里。"""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
import time

from pm import settings


class Store:
    def __init__(self, root=None):
        self.root = str(root or settings.state_dir())
        os.makedirs(self.root, mode=0o700, exist_ok=True)

    def path(self, name):
        return os.path.join(self.root, name + ".json")

    def read(self, name, default=None):
        try:
            with open(self.path(name), encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return {} if default is None else default
        except ValueError:                      # 坏文件留一份再重来，不让网关一直起不来
            os.replace(self.path(name), self.path(name) + ".bad-%d" % time.time())
            return {} if default is None else default

    def _write(self, name, data):
        tmp = "%s.%d.tmp" % (self.path(name), os.getpid())
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path(name))

    @contextlib.contextmanager
    def edit(self, name, default=None):
        with open(os.path.join(self.root, ".%s.lock" % name), "w") as lk:
            fcntl.flock(lk, fcntl.LOCK_EX)
            d = self.read(name, default)
            yield d
            self._write(name, d)

    def log(self, name, row):
        """只追加的流水（对外发了什么、使用者说了什么）。"""
        row = dict(row, ts=time.time())
        with open(os.path.join(self.root, name + ".jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    def tail(self, name, since):
        out = []
        try:
            with open(os.path.join(self.root, name + ".jsonl"), encoding="utf-8") as f:
                for line in f:
                    try:
                        r = json.loads(line)
                    except ValueError:
                        continue
                    if r.get("ts", 0) >= since:
                        out.append(r)
        except FileNotFoundError:
            pass
        return out

    # ---- 哪些消息、评论是我们自己写的：和使用者同一个账号，只能靠这本账分
    def mine(self, mid, **meta):
        with self.edit("ledger") as d:
            d[str(mid)] = dict(meta, ts=time.time())
            if len(d) > 6000:
                for k in sorted(d, key=lambda k: d[k]["ts"])[:1500]:
                    del d[k]

    def is_mine(self, mid):
        return self.read("ledger").get(str(mid)) if mid else None
