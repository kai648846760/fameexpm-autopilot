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

- `web.headed` 是 true 时，`open` 后面加 `--headed`，产品能看着点。
- 每次点击、跳转、刷新后重新 `snapshot`，旧编号会失效。页面大就用 `find 文字`。
- H5 用 `open --device "iphone 15"`，另开一个会话名（`PR-01234-h5`）。
- 多语言：切语言后再截一张，重点看有没有露出英文或词条编号。

## 登录

用测试账号。登录一次存下来，下次直接用：

```bash
playwright-cli -s=$S state-save product_task/.auth/pre.json      # 存
playwright-cli -s=$S state-load product_task/.auth/pre.json      # 用，load 完 reload
```

- 没有账号就问产品要，或请产品自己登录：加 `--headed` 打开，等产品登完再存。
- 要验证码、滑块时请产品来，不绕过。`product_task/.auth/` 里的文件不外传、不贴进文档。
- 生产环境只看不写：不下单、不提币、不改设置。

## 截图

- 文件名写清是什么：`编号_看什么_一致.png`、`编号_看什么_不一致.png`。
- 不一致的先标出来再截：`playwright-cli -s=$S highlight e12 --style "outline: 3px solid red"`，截完 `highlight --hide`。
- 数据不对时，用 `requests` 和 `response-body <编号>` 看接口返回的是什么，分清是页面显示错还是数据本身错。

## 收尾

说话、等人、结束之前，先 `close` 自己的会话，用 `list` 确认关了。不用 `close-all`、`kill-all`，会关掉别的需求的。
