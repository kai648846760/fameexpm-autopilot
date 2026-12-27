#!/bin/bash
# 装核心工具：全部装在自己的用户目录，不要管理员密码，已经有的不动。被 install.sh source。
# 也能单独跑一个：scripts/tools.sh node | playwright-cli | user-lark-cli | claude | paseo
BIN="$HOME/.local/bin"; mkdir -p "$BIN"; export PATH="$BIN:/opt/homebrew/bin:/usr/local/bin:$PATH"
APPS="${FPM_APPS:-/Applications}"; PASEO="$APPS/Paseo.app/Contents/Resources/bin/paseo"
ULC_MIN=1.6.3; NODE_MIN=20
get() { curl -fL --connect-timeout 20 --retry 3 --retry-delay 2 --speed-limit 1 --speed-time 60 "$@"; }
sha_ok() { [ "$(shasum -a 256 "$1" | cut -d' ' -f1)" = "$2" ]; }
older() { [ "$1" != "$2" ] && [ "$(printf '%s\n%s\n' "$1" "$2" | sort -V | head -1)" = "$1" ]; }       # $1 比 $2 旧
nodev() { node -v 2>/dev/null | sed 's/^v//'; }
ulcv() { user-lark-cli --version 2>/dev/null | awk '{print $NF}'; }
arch() { [ "$(sysctl -n hw.optional.arm64 2>/dev/null)" = 1 ] && echo arm64 || echo x64; }

has_node() { local v; v="$(nodev)"; [ -n "$v" ] && [ "${v%%.*}" -ge "$NODE_MIN" ] && command -v npm >/dev/null 2>&1; }
has_playwright_cli() { playwright-cli --version >/dev/null 2>&1; }
has_user_lark_cli() { local v; v="$(ulcv)"; [ -n "$v" ] && ! older "$v" "$ULC_MIN"; }
has_claude() { claude --version >/dev/null 2>&1; }
has_codex() { codex --version >/dev/null 2>&1; }
has_paseo() { [ -x "$PASEO" ]; }

# 网页驱动 playwright-cli 要用它
add_node() {
  local t a line sum name d; t="$(mktemp -d)" || return 1; a="$(arch)"
  get -sS https://nodejs.org/dist/latest-v24.x/SHASUMS256.txt -o "$t/sums" || { rm -rf "$t"; return 1; }
  line="$(grep -E "node-v[0-9.]+-darwin-$a\.tar\.gz$" "$t/sums")"; sum="${line%% *}"; name="${line##* }"
  get --progress-bar "https://nodejs.org/dist/latest-v24.x/$name" -o "$t/node.tgz" && sha_ok "$t/node.tgz" "$sum" || { rm -rf "$t"; return 1; }
  d="$HOME/.local/share/fameexpm-node"; rm -rf "$d.new"; mkdir -p "$d.new"
  tar -xzf "$t/node.tgz" -C "$d.new" --strip-components 1 && rm -rf "$d" && mv "$d.new" "$d" && ln -sf "$d/bin/node" "$d/bin/npm" "$d/bin/npx" "$BIN/"
  local rc=$?; rm -rf "$t"; hash -r; return $rc
}
add_playwright_cli() { npm install -g --prefix "$HOME/.local" --no-fund --no-audit --loglevel error @playwright/cli@latest; hash -r; }
# 登录留给 install.sh 做，这里只装
add_user_lark_cli() {
  if [ -n "$(ulcv)" ]; then user-lark-cli update; else get -sS https://raw.githubusercontent.com/kai648846760/user-lark-cli/main/install.sh | bash -s -- --no-login; fi; hash -r
}
add_claude() { get -sS https://claude.ai/install.sh | bash; hash -r; }
add_codex() { npm install -g --prefix "$HOME/.local" --no-fund --no-audit --loglevel error @openai/codex@latest; hash -r; }
add_paseo() {
  local t v sum m rc=1; t="$(mktemp -d)" || return 1; m="$t/mnt"; mkdir "$m"
  get -sS https://api.github.com/repos/getpaseo/paseo/releases/latest -o "$t/r.json" || { rm -rf "$t"; return 1; }
  read -r v sum <<< "$(/usr/bin/python3 -I - "$t/r.json" "$(arch)" <<'P'
import json, sys
a = [x for x in json.load(open(sys.argv[1]))["assets"] if x["name"].endswith("-%s.dmg" % sys.argv[2])][0]
print(a["browser_download_url"], (a.get("digest") or "").replace("sha256:", ""))
P
)"
  if [ -n "$sum" ] && get --progress-bar "$v" -o "$t/p.dmg" && sha_ok "$t/p.dmg" "$sum" && hdiutil attach -quiet -nobrowse -readonly -mountpoint "$m" "$t/p.dmg"; then
    codesign --verify --deep "$m/Paseo.app" 2>/dev/null && mkdir -p "$APPS" && ditto "$m/Paseo.app" "$APPS/Paseo.app"; rc=$?
    hdiutil detach -quiet "$m"
  fi
  rm -rf "$t"; return $rc
}

# 真的打开一次浏览器：装上了不等于能用
web_ok() {
  local s="fpm-check-$$" d rc; d="$(mktemp -d)"
  (cd "$d" && playwright-cli -s="$s" open about:blank >/dev/null 2>&1); rc=$?
  (cd "$d" && playwright-cli -s="$s" close >/dev/null 2>&1); rm -rf "$d"; return $rc
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then
  f="$(echo "${1:-}" | tr - _)"
  type "add_$f" >/dev/null 2>&1 || { sed -n '3p' "$0"; exit 2; }
  "has_$f" && { echo "$1 已经有了"; exit 0; }
  "add_$f" && "has_$f" && echo "$1 装好了" || { echo "$1 没装成"; exit 1; }
fi
