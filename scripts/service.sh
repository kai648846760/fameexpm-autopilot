#!/bin/bash
# 常驻任务（launchd）：scripts/service.sh install | uninstall | restart | status | logs [行数]
# 登录后自动启动，退出后 30 秒内拉起。install 会按当前终端里找到的工具位置重写 PATH：换了工具位置要重新 install。
set -uo pipefail
DIR="$(cd "$(dirname "$0")/.." && pwd -P)"
LABEL=com.fameexpm.gateway; DOMAIN="gui/$(id -u)"; PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"

PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
service_path() {
  local fixed="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:/Applications/Paseo.app/Contents/Resources/bin" extra="" t p d
  for t in user-lark-cli playwright-cli agent-device adb posthog-cli node claude codex gbrain; do
    p="$(command -v "$t" 2>/dev/null)" || continue
    case "$p" in /*) ;; *) continue ;; esac
    d="$(dirname "$p")"
    case ":$fixed:$extra:" in *":$d:"*) ;; *) extra="$extra:$d" ;; esac
  done
  echo "${extra#:}${extra:+:}$fixed"
}
unload() {
  launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
  for _ in $(seq 40); do launchctl print "$DOMAIN/$LABEL" >/dev/null 2>&1 || return 0; sleep 0.5; done
  echo "旧的没停下来" >&2; return 1
}
esc() { sed -e 's/&/\&amp;/g' -e 's/</\&lt;/g' -e 's/>/\&gt;/g'; }

case "${1:-}" in
  path) service_path ;;
  install)
    mkdir -p "$DIR/logs" "$HOME/Library/LaunchAgents"
    D="$(echo "$DIR" | esc)"
    cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array>
    <string>/usr/bin/python3</string><string>-I</string><string>-B</string><string>$D/pm.py</string><string>run</string>
  </array>
  <key>WorkingDirectory</key><string>$D</string>
  <key>EnvironmentVariables</key><dict>
    <key>PATH</key><string>$(service_path | esc)</string>
    <key>LANG</key><string>en_US.UTF-8</string>
    <key>TZ</key><string>Asia/Dubai</string>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>30</integer>
  <key>ProcessType</key><string>Interactive</string>
  <key>StandardOutPath</key><string>/dev/null</string>
  <key>StandardErrorPath</key><string>$D/logs/crash.log</string>
</dict></plist>
EOF
    plutil -lint -s "$PLIST" || exit 1
    unload || exit 1
    launchctl bootstrap "$DOMAIN" "$PLIST" || { sleep 3; launchctl bootstrap "$DOMAIN" "$PLIST"; } || { echo "加载失败：$PLIST" >&2; exit 1; }
    echo "已启动 $LABEL" ;;
  uninstall) unload; rm -f "$PLIST"; echo "已卸载，state/ 和 logs/ 都留着" ;;
  restart) launchctl kickstart -k "$DOMAIN/$LABEL" && echo "已重启" ;;
  status) launchctl print "$DOMAIN/$LABEL" 2>/dev/null | grep -E '^\s+(state|pid|last exit code) =' || { echo "没装"; exit 1; } ;;
  logs) tail -n "${2:-50}" "$DIR/logs/gateway.log" ;;
  *) echo "用法：$0 install|uninstall|restart|status|logs [行数]" >&2; exit 2 ;;
esac
