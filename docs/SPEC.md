# 公共单车锁桩故障代号检索接口约定

## 查询

请求使用 JSON 对象。`request_id` 在同一读者下唯一，完全相同的重试读取已签发回执。`subject` 关联同一次业务，`text` 是原始查询。`district`、`category` 可限制地区与锁桩型式，`controller_rev` 描述请求规格。`amount` 与 `limit` 为正整数。`from_request` 关联本读者同一业务的前序回执。

`at` 是 UTC Unix 秒，可省略。目录、词典和观测取当时版本。历史请求仍需通过现在的授权和禁令。目录条目、关闭令和有效期均使用 `[opens, closes)`。

## 目录与限制

一个目录条目由 `identifier`、`title`、`detail`、`source`、`district`、`category`、`tags`、`audience`、`opens`、`closes`、`capacity`、`controller_rev`、`quality`、`fallback`、`flags` 和 `partner` 给出。`sequence` 为来源端单调游标，`upsert` 替换条目，`withdraw` 保留游标并移出当前目录。`fallback` 的单位为 ms，在没有可用观测时使用。控制器代次只能由经核验的向下兼容条目扩展。

`POST /api/admin/stage` 使用 `draft, expected_generation, changes` 准备增量，`publish` 使用 `draft, effective_at` 签发，`restore` 使用 `target_generation, expected_generation, effective_at` 恢复旧内容并保留当前游标。相同编号和版本的相同操作可重试，提交到旧世代会得到 409。`restrictions` 用 `rules` 全量替换现行限制，包含 `kind, selector, subject, opens, closes, reason`。授权的 `subject` 为 `principal:role`，角色须出现在条目 `audience`。

## 检索与在线特征

主通道采用TF-IDF 余弦，只统计可见且通过准入的目录。第二候选来源为 `title_neighborhood`。系统以 `weight / (rrf_floor + rank)` 合并两个通道，原始分数不跨通道直接比较。名次和平分按标识稳定打破。

`observations` 用 `rows` 追加 `unlock_delay`，包含 `identifier, field, sampled, received, schema, unit, value, origin`。`lexicon` 用 `entries` 提交 `source, target, priority, scope`。两者均带 `expected_generation` 与 `effective_at`。第 2 版使用 ms，第 1 版的 s 按 `legacy_factor` 转换。采样与交付两时刻都不晚于查询时才可用，并受 `feature_ttl` 约束。优先采用登记来源的新鲜快照，次选其他可转换来源。

## 签发与反馈

`work_items` 是最终列表，`selection` 是给车桩巡检员的业务摘要。`rejected` 给出过滤原因汇总，未授权条目不参与候选统计。`binding` 记录目录、词典、限制和观测版本。上游换版后旧回执返回 `edition_changed`，客户端以新请求编号重新查询。反馈字段为 `request_id, action_id, kind, item_id, note`，同一 `action_id` 可安全重试。

## 试投与成效

`experiment` 用 `name, version, expected_generation, effective_at, percent 或 allocation, weights, limit` 声明新版排序。`allocation` 用 `control` 与 `treatment` 的比例（合计 100）；`percent` 是试投占比的简写。主请求可带 `experiment` 点名所参与的试投，点名其他试投时仅记常规卡。分配按 `subject + request_id` 稳定落桶：同一请求并发重试只会回读同一张回执，推荐次数不会重复计入。

试投生效后，命中 `treatment` 的卡按 `weights` 融合两个通道重新排序，`control` 卡保持常规排序；`details.routing` 与 `details.experiment` 记录归属。`POST /api/admin/withdrawal` 用 `expected_generation, effective_at`（可选 `name`）撤回试投：撤回后新发的卡立即恢复常规排序，但仍登记一张控制卡用于追溯。试投版本不进入回执证据绑定，撤回不会让已发出的卡失效。

`GET /api/maintenance/effects` 不带编号时按当前读者列出近 `event_horizon` 内的发卡；带 `request_id` 时只读一张卡，未发出该卡返回 `receipt_missing`。每张卡给出 `request_id, subject, variant, assignment, issued_at, as_of, items` 以及逐条的 `effect`：`outcome`（`promoted` 表示有处理反馈）、`counted` 是否计入试投、`retained` 是否保留原卡有依据的贡献、`attribution` 归因依据、`feedback` 的 `request_id` 与 `action_id`，可追回发卡和反馈。

归因由系统在反馈时判定并按发卡时的原卡记账：晚到的反馈仍归试投时发出的原卡；若撤回后的常规续查卡也推荐了同一故障条，则这笔处理可能由常规排序促成，`basis` 为 `successor_control`，`counted` 为 `false` 而 `retained` 为 `true`，原卡保留其有依据的贡献但不计入试投。只有真实发生处理时才计入 `counted`。`view` 按卡汇总 `recommended`、`promoted`、`counted` 的试投与常规对照。
