#!/bin/bash
# 产品助理的安装和自查（只支持 macOS）。
#   ./install.sh                装：补齐工具 → 飞书扫码 → 认出你是谁 → 填知识库地址 → 启动。可以重复跑，做过的会跳过。
#   ./install.sh --check        只查，不改任何东西
#   ./install.sh --wiki 链接    知识库地址直接给，不问
#   ./install.sh --no-service   装，但不启动常驻任务
# 仓库要放在 <工作区>/project/fameexpm-autopilot。工具都装在自己的用户目录，不要管理员密码。
set -u
REPO="$(cd "$(dirname "$0")" && pwd -P)"; WS="$(cd "$REPO/../.." && pwd -P)"
MODE=install; SERVICE=1; WIKI=""
while [ $# -gt 0 ]; do case "$1" in
  --check) MODE=check ;; --no-service) SERVICE=0 ;; --wiki) WIKI="${2:-}"; shift ;;
  -h|--help) sed -n '2,7p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
  *) echo "不认识的参数：$1" >&2; exit 2 ;; esac; shift; done
[ "$(uname -s)" = Darwin ] || { echo "只支持 macOS" >&2; exit 2; }
PY=/usr/bin/python3; pm() { "$PY" -I -B "$REPO/pm.py" "$@"; }
FAILS=0; ok() { echo "  [好]   $*"; }; warn() { echo "  [注意] $*"; }; bad() { echo "  [不行] $*"; FAILS=$((FAILS+1)); }
finish() {
  echo; [ "$FAILS" = 0 ] && { echo "结果：可以用了。$1"; exit 0; }
  echo "结果：有 $FAILS 项不行。处理完再跑一次 ./install.sh，做过的会跳过"; exit 1
}
. "$REPO/scripts/tools.sh"

echo "== 1/5 工具"
if ! "$PY" -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2>/dev/null; then
  [ "$MODE" = install ] && xcode-select --install 2>/dev/null
  bad "缺 python3：在弹出的窗口里点「安装」，装完再跑一次"; finish
fi
ok "python3"
BACK="$(pm config get agent.provider 2>/dev/null | cut -d/ -f1)"; BACK="${BACK:-claude}"
# need <命令> <干什么用>：没有就装
need() {
  local f; f="$(echo "$1" | tr - _)"
  if "has_$f"; then ok "$1（$2）"
  elif [ "$MODE" = check ]; then bad "缺 $1（$2），或者太旧：运行 ./install.sh"
  else echo "  正在装 $1（$2）…"; "add_$f" && "has_$f" && ok "$1 装好了" || bad "$1 没装成：多半是网络，开代理再跑一次"; fi
}
need node "网页和 App 驱动要用"
need playwright-cli "看网页、Web 验收"
need user-lark-cli "用你的账号操作飞书"
need agent-device "App 验收"
need adb "连安卓手机"
need posthog-cli "查使用数据"
case "$BACK" in claude|codex) need "$BACK" "助理用的模型" ;; *) warn "后端是 ${BACK}，请自己确认在 Paseo 里能用" ;; esac
need paseo "助理在里面跑"
if has_playwright_cli; then
  if web_ok; then ok "浏览器能打开"
  elif [ "$MODE" = install ] && echo "  正在装浏览器…" && playwright-cli install-browser && web_ok; then ok "浏览器装好了"
  else bad "浏览器打不开：装一个 Google Chrome 再跑一次"; fi
fi
if has_paseo; then
  if ! "$PASEO" ls --json >/dev/null 2>&1 && [ "$MODE" = install ]; then
    echo "  正在打开 Paseo…"; env -i HOME="$HOME" USER="$USER" PATH=/usr/bin:/bin:/usr/sbin:/sbin open -a "$APPS/Paseo.app"
    for _ in $(seq 30); do "$PASEO" ls --json >/dev/null 2>&1 && break; sleep 2; done
  fi
  "$PASEO" ls --json >/dev/null 2>&1 && ok "Paseo 在运行" || bad "Paseo 没在运行：打开它，按提示走完第一次设置"
fi
[ "$FAILS" = 0 ] || finish

echo "== 2/5 飞书登录"
if ! WHO="$(pm whoami 2>&1)" && [ "$MODE" = install ]; then
  echo "  用手机飞书扫下面的码（没带手机就按回车，用浏览器登录）："; user-lark-cli auth login; WHO="$(pm whoami 2>&1)"
fi
if ! pm whoami >/dev/null 2>&1; then bad "没登录成：$(echo "$WHO" | head -2)"; finish; fi
echo "$WHO" | sed 's/^/  /'
case "$WHO" in *没认出*) warn "也能装。在需求池「产品负责人」填上自己，5 分钟内会认到" ;; *) ok "认出来了" ;; esac

echo "== 3/5 知识库和数据"
if [ "$MODE" = check ]; then OUT="$(pm setup --check 2>&1)" && ok "$OUT" || bad "$OUT"
elif [ -n "$WIKI" ]; then pm setup --wiki "$WIKI" && ok "知识库定了" || bad "这个知识库地址用不了"
else pm setup && ok "知识库定了" || bad "知识库还没定"; fi
OUT="$(pm config check 2>&1)" && ok "配置没有问题" || bad "$OUT"

if [ "$(pm config get posthog.enabled)" = true ]; then       # 用他自己的 PostHog 账号：登着谁要让他看见，不对就换
  if [ "$MODE" = install ] && [ -t 0 ]; then
    if PH="$(pm data --whoami 2>/dev/null)"; then printf '  PostHog 登录着：%s\n  是你自己的账号就回车，不是就输入 n 换一个：' "$PH"; read -r a; [ "$a" = n ] || [ "$a" = N ] && posthog-cli login
    else printf '  用你自己的 PostHog 账号登录，查使用数据用。回车 = 现在登录，输入 0 = 先不登：'; read -r a; [ "$a" = 0 ] || posthog-cli login; fi
  fi
  if PH="$(pm data --whoami 2>/dev/null)"; then ok "PostHog 账号：$PH"; pm data --check 2>&1 | cut -c1-120 | sed 's/^/    /'
  else warn "PostHog 没登录，查不了使用数据，不影响别的。以后要用：posthog-cli login"; fi
fi

echo "== 4/5 工作区 $WS"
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
OUT="$("$PY" -I -B "$REPO/tests/run.py" 2>&1)" && ok "$(echo "$OUT" | tail -1)" || bad "$(echo "$OUT" | tail -5)"

echo "== 5/5 启动"
if [ "$SERVICE" = 0 ]; then warn "按要求没管常驻任务"; finish "启动：scripts/service.sh install"; fi
SP="$(bash "$REPO/scripts/service.sh" path)"           # 常驻任务看不到终端的设置，按它的环境试一遍
for t in user-lark-cli playwright-cli agent-device adb; do
  env -i HOME="$HOME" PATH="$SP" LANG=en_US.UTF-8 "$t" --version >/dev/null 2>&1 && ok "常驻任务里能用 $t" || bad "常驻任务里用不了 $t"
done
if [ "$MODE" = install ]; then [ "$FAILS" = 0 ] && bash "$REPO/scripts/service.sh" install || warn "上面还有不行的，先不启动"; fi
bash "$REPO/scripts/service.sh" status >/dev/null && ok "在跑" || bad "没在跑"
finish "去飞书看自己和自己的聊天，它会说认出了谁"
