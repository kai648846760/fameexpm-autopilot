# 查数据（PostHog）

`pm.py data --env prod --text-file q.sql`。`--env` 可以是 `prod`、`pre`、`test`，只能查，不能改。用的是产品自己的 PostHog 账号，看得到什么由他的权限决定。

```sql
select event, count() c, uniq(person_id) u from events
where timestamp >= toDateTime('2026-12-01 00:00:00') and timestamp < toDateTime('2026-12-08 00:00:00')
  and event = '$pageview' and properties.$current_url like '%/futures/%'
group by event order by c desc limit 50
```

1. **先弄清事件叫什么**：看 PRD 的埋点那节，再查最近 7 天有哪些事件、带什么参数。不猜事件名。
2. **先查小范围**：先查一天看对不对，再放大到要的时间。
3. PostHog 的时间是 UTC。写结论时换成业务用的时区，并写明。
4. 人数用 `uniq(person_id)`；没登录的同一个人可能算成好几个。Web 和 App 分开看。
5. 比较要同样长的时间、同样的星期几。避开活动、故障那几天，避不开就写明。
6. 查出 0 不等于没人用：先用一个肯定有的事件验一下，确认不是埋点没上或名字写错。
7. 复杂的图表、漏斗：看 `posthog-cli api --agent-help`，用 `query-funnel`、`query-trends`，带上 `--project-id`（`pm.py data --env prod --project` 会印出编号）。只用查询类的，不建、不改、不删。

结论写：来源、环境、时间范围和时区、怎么算的。把 SQL 和结果存到 `product_task/<需求号>/data/`。用户的邮箱、编号这些不写进文档和消息。

返回「没登录」「没权限」：告诉产品运行 `posthog-cli login`，或请管理员把他加进对应的项目。同时写清要查什么数，不要停在这里等。

## 验收埋点

在 PRE 或 TEST 操作一次，等 1–2 分钟，查这几分钟的事件：名字对不对、参数齐不齐、有没有重复报。Web 自动化打开的页面可能被当成机器人不上报，没查到时用手机或请产品点一次再下结论。
