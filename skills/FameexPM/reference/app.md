# App 验收

只用 `agent-device`。

## 用哪台设备

用哪台看配置 `app.prefer`，由 `pm.py device take` 挑好并占住，不自己另选。

**只写了 `emulator`**：一律用无头模拟器。接着真机也不碰，模拟器起不来就告诉产品原因，不改用真机。

**没改过配置的**，按这个顺序：

1. 接着安卓真机：用安卓。
2. 没有安卓、接着 iPhone：用 iPhone。
3. 都没接：用 `sdkmanager` 装的官方安卓模拟器，无头跑。

有真机就不开模拟器。连着真机却用不了（没授权、iPhone 缺签名）时，它会说原因：把原因告诉产品，再用下一种。

## 走一遍

```bash
PM="python3 -I -B project/fameexpm-autopilot/pm.py"
$PM device take                              # 占设备，印出型号、尺寸和打开 App 的命令
agent-device open … --foreground …           # 照它印的跑，回来就是第一屏和元素编号
agent-device press @e12 --settle --session pr01234
agent-device fill @e5 "100" --settle --session pr01234
agent-device wait text "提交成功" --session pr01234
agent-device screenshot "$PWD/product_task/PR-01234/evidence/11_App_提交成功_一致.png" --session pr01234
$PM device release                           # 用完立刻还，模拟器会一起关掉
```

- `take` 返回 10：别的需求在用，用 `wake` 约 15 分钟后再来，不抢。
- 先认编号，再认文字，坐标最后才用。编号点过就变，以 `--settle` 打出来的新编号为准。不会用就看 `agent-device help manual-qa`。
- 文件路径写绝对路径。结论看文字和状态，截图只是证据。
- 报告里写清用的是哪台：型号、系统版本、真机还是模拟器、App 版本号。

## 装包

1. 包在需求群里，研发会发 apk：`user-lark-cli im download 消息编号 --out product_task/PR-01234/apk/`。看文件名和发的人说明，分清 TEST 还是 PRE。没有就问产品找谁要。
2. **模拟器**：直接 `adb -s <编号> install -r <apk>`。
3. **真机是产品自己的手机**：装包会替换他正在用的 App。先 `say --ask` 问，说清会换成哪个版本。装不上（签名不一样）就停下，**不卸载**，改用模拟器或请产品来。
4. iPhone 装不了 apk，用产品手机上 TestFlight 装好的那一版。

## 真机上的规矩

- 只动 FameEX 这个 App。不看短信、相册、聊天，不改系统设置；为了验收切过深色、语言的，验完改回去。
- 登录的是产品自己的真实账号时，只看不写：不下单、不提币、不改设置。要操作就换测试账号，先问他。
- 弹出系统授权，请产品来点。模拟器上自己点。
- 滑块、点图标这类验证自己过，不找产品，规矩同 [web.md](web.md) 的「登录」。

## 看着像 Bug、其实是工具的问题

- 点了没反应：先重新 `snapshot -i`，再点一次；还不行请产品手点一下。只有自动化点不动，不算 Bug。
- 首页轮播图最容易点不动，真机手点是好的。
- 连不上 TEST：多半是手机没开 VPN，告诉产品。
- 模拟器没有的：推送、指纹、相机、应用商店更新、真实性能。这些列给产品在自己手机上看。
