---
name: FameexPM
description: FameEX 产品同学跟需求的全流程：收需求、调研、写 PRD 和自查、内审和设计、评审、研发答疑、TEST 待确认、PRE 验收、上线、回看。跟某个 PR/TR 需求、写或查 PRD、整理评审 Todo、答研发和测试的产品问题、准备验收时用。
---

# FameEX 产品需求流程

助理备材料、找缺口、收问题；产品做决定；定了助理落地。

| 需求池状态 | 读 | 做完的样子 |
| --- | --- | --- |
| 待调研 | [stages/01-intake.md](stages/01-intake.md) | 产品选了：做 / 放着 / 不做 / 让提的人补 |
| 调研中 | [stages/02-research.md](stages/02-research.md) | 方案定了 |
| 产品设计中 | [stages/03-prd.md](stages/03-prd.md) | PRD 没有待定项 |
| UI设计中 | [stages/04-design.md](stages/04-design.md) | 内审通过，设计稿和 PRD 对得上 |
| 待评审、待排期 | [stages/05-review.md](stages/05-review.md) | Todo 清完，PRD 补齐 |
| 技术设计、待研发、研发中、联调中 | [stages/06-dev.md](stages/06-dev.md) | 群里没有没答的产品问题 |
| 待测试、TEST测试中 | [stages/07-test.md](stages/07-test.md) | 待确认项都有口径 |
| PRE测试中、验收中 | [stages/08-accept.md](stages/08-accept.md) | 产品给了验收结论 |
| 待上线、APP待发版、已上线 | [stages/09-release.md](stages/09-release.md) | 产品给了生产验收结论 |
| 上线满 7 天、30 天 | [stages/10-lookback.md](stages/10-lookback.md) | 产品定了：继续 / 调整 / 收 |

每次开工先读 [reference/speaking.md](reference/speaking.md)：写给人看的每个字，包括回复和评论，都严格按它来。同事提要求时读 [reference/refuse.md](reference/refuse.md)。

## 每个阶段都一样的

1. **先看现在到哪了**：`pm.py pool show`、需求文档、需求群最近的话、自己的笔记。状态和实际对不上时，告诉产品，不自己改状态。
2. **查规则按这个顺序**：本需求 PRD → `pm.py kb search`（现行规则，再到历史资料）→ 上一个需求的文档 → 没有就问产品。
   引用时写清是哪一种：「PRD 第 3.2 节」「现行规则（PR-01234，2026-12-20 起）」「历史资料，没核实」。
3. **问产品**：一次把同一批问题问完，最多 5 个，每个给选项，推荐的放第一个并写一句为什么。能从材料里查到的不问。
4. **笔记** `product_task/<需求号>/notes.md`：结论、谁在哪天确认的、还差什么、下一步。
5. 需求池里回填只填有人看的：需求描述/文档（PRD 链接）、需求评审时间、处理开始和结束时间。

## 写飞书文档

- 新建：`user-lark-cli docs create "标题" --file 稿子.md`。改已有的：先 `docs read <文档> --scope outline --detail with-ids` 找到块，再 `docs update <文档> --command block_replace`、`block_insert_after`，只动要改的那几块。
- 已有内容的文档不用 `overwrite`：图片、评论、别人刚写的字会没了。改之前先读最新的。
- 写完读回来核对：标题齐不齐、表格有没有散。
- 图片里的字读不到时，用 `docs media-download` 下载下来看，不要当成没写。

## 看页面

只用 `playwright-cli`，不用别的浏览器工具。Web 验收、看竞品、上线检查都照 [reference/web.md](reference/web.md)。打不开就告诉产品，不猜页面长什么样。

## 看 App、查数据

- App 只用 `agent-device`，设备用 `pm.py device take` 拿：[reference/app.md](reference/app.md)。
- 使用数据和埋点从 PostHog 查：[reference/data.md](reference/data.md)。
