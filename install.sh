#!/bin/bash
# 产品助理的安装和自查（只支持 macOS）。
#   ./install.sh                装：查工具 → 飞书登录 → 认出你是谁 → 建工作区 → 启动。可以重复跑。
#   ./install.sh --check        只查，不改任何东西
#   ./install.sh --no-service   装，但不启动常驻任务
# 仓库要放在 <工作区>/project/fameexpm-autopilot。
set -u
REPO="$(cd "$(dirname "$0")" && pwd -P)"; WS="$(cd "$REPO/../.." && pwd -P)"
MODE=install; SERVICE=1
for a in "$@"; do case "$a" in
  --check) MODE=check ;; --no-service) SERVICE=0 ;;
  -h|--help) sed -n '2,6p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
  *) echo "不认识的参数：$a" >&2; exit 2 ;; esac; done
[ "$(uname -s)" = Darwin ] || { echo "只支持 macOS" >&2; exit 2; }
PY=/usr/bin/python3; pm() { "$PY" -I -B "$REPO/pm.py" "$@"; }
FAILS=0; ok() { echo "  [好]   $*"; }; warn() { echo "  [注意] $*"; }; bad() { echo "  [不行] $*"; FAILS=$((FAILS+1)); }

echo "== 工具"
"$PY" -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2>/dev/null && ok "python3" || bad "缺 python3：终端运行 xcode-select --install"
SP="$(bash "$REPO/scripts/service.sh" path)"
run_clean() { env -i HOME="$HOME" PATH="$SP" LANG=en_US.UTF-8 "$@" >/dev/null 2>&1; }      # 按常驻任务的环境试
run_clean user-lark-cli --version && ok "user-lark-cli $(user-lark-cli --version | awk '{print $NF}')" || bad "缺 user-lark-cli，先装它（见 README）"
PASEO=/Applications/Paseo.app/Contents/Resources/bin/paseo
if [ ! -x "$PASEO" ]; then bad "缺 Paseo：从 paseo.sh 下载，放进「应用程序」"
elif run_clean "$PASEO" ls --json; then ok "Paseo 在运行"; else bad "Paseo 没在运行：打开一次 Paseo"; fi
CONF="$(pm config --show 2>&1)" && ok "配置没有问题" || bad "local.json 要改：$(echo "$CONF" | grep -E '要改|Error' | head -3)"
BACK="$(echo "$CONF" | "$PY" -I -c 'import json,sys; t=sys.stdin.read(); print(json.loads(t[:t.rindex("}")+1])["agent"]["provider"].split("/")[0])' 2>/dev/null || echo claude)"
case "$BACK" in claude|codex) run_clean "$BACK" --version && ok "后端 $BACK" || bad "缺 $BACK 命令行，装好并登录" ;; *) warn "后端是 ${BACK}，请自己确认在 Paseo 里能用" ;; esac
command -v playwright-cli >/dev/null 2>&1 && ok "playwright-cli" || warn "没有 playwright-cli：看不了网页，验收那步用不上"

echo "== 飞书登录"
if command -v user-lark-cli >/dev/null 2>&1; then
  if ! WHO="$(pm whoami 2>&1)" && [ "$MODE" = install ]; then echo "  用手机飞书扫码："; user-lark-cli auth login; WHO="$(pm whoami 2>&1)"; fi
  if pm whoami >/dev/null 2>&1; then echo "$WHO" | sed 's/^/  /'; case "$WHO" in *没认出*) warn "名下没有需求也能装，状态在 Send me 里会说" ;; *) ok "认出来了" ;; esac
  else bad "没登录成：$(echo "$WHO" | head -2)"; fi
fi

echo "== 工作区 $WS"
[ "$REPO" = "$WS/project/fameexpm-autopilot" ] && ok "仓库位置" || bad "仓库要在 <工作区>/project/fameexpm-autopilot"
# link <位置> <相对目标>：缺了就建；已经有别的东西就不动，只提示
link() {
  if [ "$1" -ef "$(dirname "$1")/$2" ]; then ok "${1#"$WS"/}"
  elif [ -e "$1" ] || [ -L "$1" ]; then bad "${1#"$WS"/} 已经有了，不是这个项目的：换一个空文件夹当工作区"
  elif [ "$MODE" = check ]; then bad "缺 ${1#"$WS"/}（运行 ./install.sh）"
  else mkdir -p "$(dirname "$1")" && ln -s "$2" "$1" && ok "已建 ${1#"$WS"/}"; fi
}
link "$WS/AGENTS.md" project/fameexpm-autopilot/workspace/AGENTS.md
link "$WS/skills/FameexPM" ../project/fameexpm-autopilot/skills/FameexPM
[ "$MODE" = check ] || mkdir -p "$WS/product_task"
[ -d "$WS/product_task" ] && ok "product_task/" || bad "缺 product_task/（运行 ./install.sh）"

echo "== 自检"
OUT="$("$PY" -I -B "$REPO/tests/run.py" 2>&1)" && ok "$(echo "$OUT" | tail -1)" || bad "$(echo "$OUT" | tail -5)"

echo "== 常驻任务"
if [ "$SERVICE" = 0 ]; then warn "按要求没管常驻任务"
else
  if [ "$MODE" = install ]; then [ "$FAILS" = 0 ] && bash "$REPO/scripts/service.sh" install || warn "上面还有不行的，先不启动"; fi
  bash "$REPO/scripts/service.sh" status >/dev/null && ok "在跑" || bad "没在跑"
fi
echo
[ "$FAILS" = 0 ] && { echo "结果：可以用了。去飞书看自己和自己的聊天"; exit 0; } || { echo "结果：有 $FAILS 项不行，处理完再跑一次"; exit 1; }
