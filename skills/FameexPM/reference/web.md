# 看网页、Web 验收

只用 `playwright-cli`。网址从配置取：`pm.py config get web.pre`（还有 `web.test`、`web.prod`）。

## 走一遍

```bash
S=PR-01234; D=product_task/$S; mkdir -p $D/evidence
playwright-cli -s=$S open "$(python3 -I -B project/fameexpm-autopilot/pm.py config get web.pre)"
playwright-cli -s=$S resize 1440 900                 # 配置里的 web.viewport
playwright-cli -s=$S snapshot                        # 看页面，拿元素编号
playwright-cli -s=$S click e12
playwright-cli -s=$S screenshot --filename=$D/evidence/01_开仓默认值.png
playwright-cli -s=$S close
```

- **一律后台无界面跑**：`open` 不加 `--headed`，不弹窗口、不抢产品的鼠标键盘。只有 `web.headed` 是 true（产品自己打开的）才加。
- 每次点击、跳转、刷新后重新 `snapshot`，旧编号会失效。页面大就用 `find 文字`。
- H5 用 `open --device "iphone 15"`，另开一个会话名（`PR-01234-h5`）。
- 多语言：切语言后再截一张，重点看有没有露出英文或词条编号。

## 登录

用测试账号。登录一次存下来，下次直接用：

```bash
playwright-cli -s=$S state-save product_task/.auth/pre.json      # 存
playwright-cli -s=$S state-load product_task/.auth/pre.json      # 用，load 完 reload
```

- PRE 现货后台不用要账号，看下面「PRE 现货后台」。
- 没有账号就自己注册，不问产品要，也不弹窗口让产品登录。
- **遇到滑块、点图标这类验证，自己过**：不发卡片问产品，不弹窗口请产品来拖。只限自家的 TEST、PRE、生产，用测试账号；别人的网站不处理。
  - 先看这台电脑上有没有 `product_task/.tools/captcha.md`，有就照它做；没有就看截图自己操作。
  - 最多过 3 轮。还不行就停，换个时间再试，报告里写明哪里没验到。
  - 具体做法和脚本只留在本机，不写进这个仓库，也不外传。
- `product_task/.auth/` 里的文件不外传、不贴进文档。
- 生产环境只看不写：不下单、不提币、不改设置。验证过了也一样。
- 登录连错 2 次就停，先查原因（看接口返回、问清账号格式），不请产品反复点、反复给验证码。

## PRE 现货后台

所有需求共用助理自己的一个账号，不用产品登录、也不用找他要验证码：

```bash
C="project/fameexpm-autopilot/skills/FameexPM/scripts/pre_cms.py"
python3 -I -B $C check                                   # 登录有没有效，失效了自动重新登录
python3 -I -B $C get /coin-gift/list --method GET        # 查数据：走接口
python3 -I -B $C state PR-01234                          # 要截图才用：印出登录状态文件，给 playwright-cli state-load
```

1. **默认只查不改**。只有一种例外：备验收条件，直接在页面上做，不用问，边界照 [unblock.md](unblock.md)「在后台动手的边界」。这个账号的角色带写权限，脚本会拦下像写操作的接口；不要换别的办法去调。
2. **查数据一律走接口**，不在页面上操作。只有要截图时才打开页面：`open` 后台网址 → `state-load` → 进到那一页 → `screenshot` → `close`，再删掉那份登录状态文件。页面上只翻页、搜索、打开详情，除了第 1 条那种例外，不点审核、保存、删除。
3. 截图里有真实用户的姓名、手机号、邮箱、资产的，先遮掉再用。
4. 登录连错 2 次脚本会停，错多了会锁 24 小时。先查原因，查清了再加 `--reset`；查不清告诉产品卡在哪一步。
5. 页面上没有某个按钮，多半是账号没有那个权限：告诉产品缺哪个，不强行显示。
6. 验收要用的后台账号，TEST、PRE 上自己建，不用问。怎么收验证码、手机号怎么填，看 `python3 -I -B project/fameexpm-autopilot/pm.py config get web.pre_cms_note`。
7. 密码和谷歌验证密钥只在钥匙串里，不写进文档、笔记和消息。

## 截图

- 文件名写清是什么：`编号_看什么_一致.png`、`编号_看什么_不一致.png`。
- 不一致的先标出来再截：`playwright-cli -s=$S highlight e12 --style "outline: 3px solid red"`，截完 `highlight --hide`。
- 数据不对时，用 `requests` 和 `response-body <编号>` 看接口返回的是什么，分清是页面显示错还是数据本身错。

## 收尾

说话、等人、结束之前，先 `close` 自己的会话，用 `list` 确认关了。不用 `close-all`、`kill-all`，会关掉别的需求的。
