#!/bin/bash
# 装核心工具：全部装在自己的用户目录，不要管理员密码，已经有的不动。被 install.sh source。
# 也能单独跑一个：scripts/tools.sh node | playwright-cli | user-lark-cli | agent-device | adb | emulator | posthog-cli | claude | paseo
BIN="$HOME/.local/bin"; mkdir -p "$BIN"; export PATH="$BIN:/opt/homebrew/bin:/usr/local/bin:$PATH"
APPS="${FPM_APPS:-/Applications}"; PASEO="$APPS/Paseo.app/Contents/Resources/bin/paseo"
ULC_MIN=1.6.3; NODE_MIN=22.12.0
SDK="$HOME/.local/share/fameexpm-android"; JRE="$HOME/.local/share/fameexpm-jre"
get() { curl -fL --connect-timeout 20 --retry 3 --retry-delay 2 --speed-limit 1 --speed-time 60 "$@"; }
sha_ok() { [ "$(shasum -a 256 "$1" | cut -d' ' -f1)" = "$2" ]; }
older() { [ "$1" != "$2" ] && [ "$(printf '%s\n%s\n' "$1" "$2" | sort -V | head -1)" = "$1" ]; }       # $1 比 $2 旧
nodev() { node -v 2>/dev/null | sed 's/^v//'; }
ulcv() { user-lark-cli --version 2>/dev/null | awk '{print $NF}'; }
arch() { [ "$(sysctl -n hw.optional.arm64 2>/dev/null)" = 1 ] && echo arm64 || echo x64; }

has_node() { local v; v="$(nodev)"; [ -n "$v" ] && ! older "$v" "$NODE_MIN" && command -v npm >/dev/null 2>&1; }
has_playwright_cli() { playwright-cli --version >/dev/null 2>&1; }
has_user_lark_cli() { local v; v="$(ulcv)"; [ -n "$v" ] && ! older "$v" "$ULC_MIN"; }
has_claude() { claude --version >/dev/null 2>&1; }
has_codex() { codex --version >/dev/null 2>&1; }
has_agent_device() { agent-device --version >/dev/null 2>&1; }
has_posthog_cli() { posthog-cli --version >/dev/null 2>&1; }
has_adb() { adb version >/dev/null 2>&1; }
has_emulator() { [ -x "$SDK/emulator/emulator" ] && [ -f "$SDK/avd-fameexpm/fameexpm.ini" ]; }
has_paseo() { [ -x "$PASEO" ]; }

# 网页驱动、App 驱动都要用它
add_node() {
  local t a line sum name d; t="$(mktemp -d)" || return 1; a="$(arch)"
  get -sS https://nodejs.org/dist/latest-v24.x/SHASUMS256.txt -o "$t/sums" || { rm -rf "$t"; return 1; }
  line="$(grep -E "node-v[0-9.]+-darwin-$a\.tar\.gz$" "$t/sums")"; sum="${line%% *}"; name="${line##* }"
  get --progress-bar "https://nodejs.org/dist/latest-v24.x/$name" -o "$t/node.tgz" && sha_ok "$t/node.tgz" "$sum" || { rm -rf "$t"; return 1; }
  d="$HOME/.local/share/fameexpm-node"; rm -rf "$d.new"; mkdir -p "$d.new"
  tar -xzf "$t/node.tgz" -C "$d.new" --strip-components 1 && rm -rf "$d" && mv "$d.new" "$d" && ln -sf "$d/bin/node" "$d/bin/npm" "$d/bin/npx" "$BIN/"
  local rc=$?; rm -rf "$t"; hash -r; return $rc
}
npmi() { npm install -g --prefix "$HOME/.local" --no-fund --no-audit --loglevel error "$1"; hash -r; }
add_playwright_cli() { npmi @playwright/cli@latest; }
add_agent_device() { npmi agent-device@latest; }
add_posthog_cli() { npmi @posthog/cli@latest; }
add_adb() {
  local t rc; t="$(mktemp -d)" || return 1
  get --progress-bar https://dl.google.com/android/repository/platform-tools-latest-darwin.zip -o "$t/p.zip" && unzip -q "$t/p.zip" -d "$t" \
    && mkdir -p "$SDK" && rm -rf "$SDK/platform-tools" && mv "$t/platform-tools" "$SDK/" && ln -sf "$SDK/platform-tools/adb" "$BIN/adb"; rc=$?
  rm -rf "$t"; hash -r; return $rc
}
# sdkmanager 要 Java 17 以上：放自己目录里，不动系统的
add_jre() {
  local t u sum rc a; [ -x "$JRE/Contents/Home/bin/java" ] && return 0
  t="$(mktemp -d)" || return 1; a="$(arch)"; [ "$a" = arm64 ] && a=aarch64
  get -sS "https://api.adoptium.net/v3/assets/latest/21/hotspot?os=mac&architecture=$a&image_type=jre" -o "$t/j.json" || { rm -rf "$t"; return 1; }
  read -r u sum <<< "$(/usr/bin/python3 -I -c 'import json,sys; p=json.load(open(sys.argv[1]))[0]["binary"]["package"]; print(p["link"], p["checksum"])' "$t/j.json")"
  get --progress-bar "$u" -o "$t/j.tgz" && sha_ok "$t/j.tgz" "$sum" && rm -rf "$JRE" && mkdir -p "$JRE" && tar -xzf "$t/j.tgz" -C "$JRE" --strip-components 1; rc=$?
  rm -rf "$t"; return $rc
}
# 谷歌官方模拟器：sdkmanager 装镜像，avdmanager 建一台。目录都是自己的，不碰 Android Studio 的
add_emulator() {
  local t name sum url a abi img sm am ini; a="$(arch)"; [ "$a" = arm64 ] && abi=arm64-v8a || abi=x86_64
  img="${FPM_IMAGE:-}"; [ -n "$img" ] || img='system-images;android-35;google_apis;{abi}'
  img="$(echo "$img" | sed "s/{abi}/$abi/")"
  add_jre || { echo "Java 没下载成"; return 1; }
  export JAVA_HOME="$JRE/Contents/Home" ANDROID_HOME="$SDK" ANDROID_SDK_ROOT="$SDK" ANDROID_AVD_HOME="$SDK/avd-fameexpm"
  sm="$SDK/cmdline-tools/latest/bin/sdkmanager"; am="$SDK/cmdline-tools/latest/bin/avdmanager"
  if [ ! -x "$sm" ]; then
    t="$(mktemp -d)" || return 1
    get -sS https://dl.google.com/android/repository/repository2-3.xml -o "$t/r.xml" || { rm -rf "$t"; return 1; }
    read -r name sum <<< "$(/usr/bin/python3 -I - "$t/r.xml" "$([ "$a" = arm64 ] && echo aarch64 || echo x64)" <<'P'
import sys, xml.etree.ElementTree as E
for p in E.parse(sys.argv[1]).getroot().iter("remotePackage"):
    if p.get("path") == "cmdline-tools;latest":
        for x in p.iter("archive"):
            if x.findtext("host-os") == "macosx" and x.findtext("host-arch") in (None, sys.argv[2]):
                print(x.findtext("complete/url"), x.findtext("complete/checksum"))
                sys.exit()
P
)"
    get --progress-bar "https://dl.google.com/android/repository/$name" -o "$t/c.zip" && [ "$(shasum "$t/c.zip" | cut -d' ' -f1)" = "$sum" ] \
      && unzip -q "$t/c.zip" -d "$t" && mkdir -p "$SDK/cmdline-tools" && rm -rf "$SDK/cmdline-tools/latest" && mv "$t/cmdline-tools" "$SDK/cmdline-tools/latest" || { rm -rf "$t"; return 1; }
    rm -rf "$t"
  fi
  yes 2>/dev/null | "$sm" --sdk_root="$SDK" --licenses >/dev/null 2>&1
  echo "  正在下载模拟器和系统镜像（2 GB 左右）…"
  "$sm" --sdk_root="$SDK" emulator platform-tools "$img" >"$SDK/install.log" 2>&1 || { tail -5 "$SDK/install.log"; return 1; }
  mkdir -p "$ANDROID_AVD_HOME"
  echo no | "$am" create avd --force -n fameexpm -k "$img" -d pixel_7 >>"$SDK/install.log" 2>&1 || { tail -5 "$SDK/install.log"; return 1; }
  has_adb || ln -sf "$SDK/platform-tools/adb" "$BIN/adb"; hash -r
}
# 登录留给 install.sh 做，这里只装
add_user_lark_cli() {
  if [ -n "$(ulcv)" ]; then user-lark-cli update; else get -sS https://raw.githubusercontent.com/kai648846760/user-lark-cli/main/install.sh | bash -s -- --no-login; fi; hash -r
}
add_claude() { get -sS https://claude.ai/install.sh | bash; hash -r; }
add_codex() { npmi @openai/codex@latest; }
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
