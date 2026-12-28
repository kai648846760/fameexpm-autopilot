# 流程图怎么画

样子和逻辑照 Lucky 的两张图：[PR-02330 合约网格](https://qfglxo2m3dc.sg.larksuite.com/docx/DiLMdgwAHoDjVJxOHOslFQ1LgML) 5.9（画板 `K35gw2Uamh4Qu7bNCKClEVhDgpc`）、PR-01744 成为交易员（画板 `VGPwwbOPmhL5tFb6PSjlslH5gkf`）。没见过的先导出来看：`user-lark-cli whiteboard export <画板> --format svg --output x.svg`。

**不用 Mermaid 画业务流程图。** 它排不齐泳道、线是弯的、主线会歪。写一份 JSON，用 `scripts/flow.py` 排版，颜色、间距、直角线都由它管。

## 先想清楚再画

1. **谁在做** → 泳道。顺序固定：前台（web、h5、app）、FameEX 后端、管理后台。没参与的不画；外部的人和系统单独一条，不放进 FameEX 里。
2. **分几个阶段** → 2 到 5 个，名字写这一段做成了什么：「选择策略与前端校验」「后端校验与创建」。
3. **正常走完是哪条线** → 主线。放中间一列（`col: 0`），从上往下笔直走。
4. **每一步哪里会不行** → 判断。通过的往下走，不通过的横着去旁边（`col: -1` 或 `1`）。
5. **几个判断的「否」去同一个地方** → 合成一个菱形，条件写在第二行。一个一个往下排，会出来好几条绕远的长线。
6. **哪一段自己就有三步以上、还带判断** → 拆成子流程，主图只留一个框，虚线引到右边。

## 每种节点写什么

| 节点 `kind` | 样子 | 第一行 `text` | 第二行起 `note` |
| --- | --- | --- | --- |
| `start` 开始 | 胶囊 | 从哪个动作开始 | 可以不写 |
| `step` 步骤 | 圆角框，颜色跟泳道 | 谁做了什么，动词开头 | 校验什么、存什么、显示什么。细则写「见 6.3.2」 |
| `judge` 判断 | 黄色菱形 | 一个问句，以「？」结尾 | 具体看哪几条 |
| `error` 异常 | 红框，在判断旁边 | toast 原文，或者怎么拦住 | 必须写：用户接着能做什么，系统怎么处理 |
| `sub` 子流程 | 双边框 | 子流程的名字 | 见右侧 |
| `end` 结束 | 胶囊 | 结束，或者最后的结果 | 用户看到什么；有几种结束原因就列全 |

文字是短语，一个节点最多四行。放不下就是写细了，细则挪到正文。

## 线怎么连

- 全是直线和直角线，不穿过节点，尽量不交叉。
- 判断的每条线都写字：是、否，或者具体条件。后端判断、前端提示的，写成「否（通知前端）」。
- 改完能再来的，从异常框连回要重做的那一步；不能再来的，在异常框里写清就停。
- 同一步分几种情况的，并排放成几列，再汇合到一处。
- 一支走到头就地放一个 `end`，不拉一条长线到图底下的「结束」。

## 画法

1. 写 `流程.json`：

```json
{
  "title": "FameEX KYC 信息脱敏｜核心业务流程",
  "lanes": [
    {"id": "admin", "name": "管理后台（员工）", "role": "admin"},
    {"id": "be", "name": "FameEX 后端", "role": "back"}
  ],
  "stages": [
    {"name": "打开页面与判断权限", "rows": [
      [{"id": "open", "lane": "admin", "kind": "start", "text": "打开有 KYC 信息的页面"}],
      [{"id": "can", "lane": "be", "kind": "judge", "text": "可以看完整内容？", "note": "状态为待审核、账号有审核权限，都满足"},
       {"id": "mask", "lane": "be", "col": 1, "kind": "end", "text": "按 6.1 脱敏后返回"}]
    ]},
    {"name": "返回完整内容", "rows": [
      [{"id": "full", "lane": "be", "kind": "end", "text": "返回完整内容", "note": "同时记一条查看记录"}]
    ]}
  ],
  "links": [
    {"from": "open", "to": "can"},
    {"from": "can", "to": "full", "text": "是"},
    {"from": "can", "to": "mask", "text": "否"}
  ]
}
```

   - `role`：`front` 前台、`back` 后端、`admin` 管理后台、`other` 外部。
   - `rows` 里一个数组是一行，同一行的节点水平对齐。`col` 不写就是 0。
   - 子流程写在最外层 `"subflows": [{"title": "首次挂单子流程", "role": "back", "stages": [...]}]`，里面的节点不写 `lane`；连过去的线加 `"dashed": true`。
   - 线走得不好看时加 `"out"`、`"in"`，值是 `top / right / bottom / left`。

2. 排版：`python3 -I -B <本 skill>/scripts/flow.py 流程.json --out 目录`。报「没有生成」的逐条改；提醒交叉的，先试换列、换行。
3. 先看图：`qlmanage -t -s 2600 -o 目录 目录/preview.svg`，打开 `preview.svg.png` 看。
4. 写进画板：没有画板时，在文档对应位置插入 `<whiteboard type="blank"></whiteboard>`，拿到编号；然后 `user-lark-cli whiteboard update <画板> --source 目录/nodes.json --input-format raw --overwrite`。`--overwrite` 会换掉整块画板：先 `whiteboard export <画板> --format json` 存一份；别人手改过的，先把改动并进 JSON。
5. 写完导出 svg 再看一遍。`流程.json` 留在 `product_task/<需求>/`，下次改它再生成，不在画板上手挪。

## 交之前看

1. 不看正文，只看图，能讲出：谁发起、正常怎么走完、哪几处会失败、失败了用户看到什么。
2. 主线是直的，泳道上下齐平，线没有穿过节点，字没有出框。
3. 每个判断的每条线都写了字，都有去处。
4. 图上的文案和正文一字不差；正文里的异常图上都有，图上的异常正文里也都有。
