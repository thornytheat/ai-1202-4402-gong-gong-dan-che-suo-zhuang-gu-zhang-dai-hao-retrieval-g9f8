# 公共单车锁桩故障代号检索的数据处理

- 领域 AI/ML / 搜索与推荐

## 功能模块

| 模块 | 操作 | 对外入口 | 核心文件 | 测试 |
|---|---|---|---|---|
| M1 词典与上下文 | 输入“咬锁报警”，查找当前有效叫法“锁舌故障”并保留位置。 | lexicon | `src/bikedock/dock_codes/contracts.py` `src/bikedock/dock_codes/phrases.py` `src/bikedock/dock_codes/service.py` | `tests/test_dock_codes.py` |
| M2 目录增量与签发 | 巡检资料员隔离坏行，签发或恢复公共单车锁桩报修报码相关名册。 | stage、publish、restore | `src/bikedock/alarm_manuals/contracts.py` `src/bikedock/alarm_manuals/changes.py` `src/bikedock/alarm_manuals/service.py` | `tests/test_alarm_manuals.py` |
| M3 准入和限制 | 控制器代次只能由经核验的向下兼容条目扩展。窗口与限制版本按请求时刻读取。 | restrictions | `src/bikedock/station_scope/contracts.py` `src/bikedock/station_scope/eligibility.py` `src/bikedock/station_scope/service.py` | `tests/test_station_scope.py` |
| M4 候选发现 | 在可见条目上构建倒排表，结合当前业务的第二个候选来源。 | maintenance | `src/bikedock/fault_lookup/contracts.py` `src/bikedock/fault_lookup/matching.py` `src/bikedock/fault_lookup/service.py` | `tests/test_fault_lookup.py` |
| M5 特征兼容 | 按采样和到达双时点读取开锁延时，并提供明确的目录兜底。 | observations | `src/bikedock/alarm_latency/contracts.py` `src/bikedock/alarm_latency/history.py` `src/bikedock/alarm_latency/service.py` | `tests/test_alarm_latency.py` |
| M6 业务裁决 | 按照目录、匹配证据和实测信号编排带代号与设备型式的巡检条目。 | maintenance | `src/bikedock/inspection_priority/contracts.py` `src/bikedock/inspection_priority/selection.py` `src/bikedock/inspection_priority/service.py` | `tests/test_inspection_priority.py` |
| M7 签发和回读 | 生成带代号与设备型式的巡检条目的可追溯摘要，根据实时生效版本校验反馈与回读。 | receipt、feedback | `src/bikedock/inspection_card/contracts.py` `src/bikedock/inspection_card/audit.py` `src/bikedock/inspection_card/service.py` | `tests/test_inspection_card.py` |
| M8 试投与成效 | 隔离试投新版排序，逐张卡核对哪些推荐促成了处理；撤回后恢复常规排序，晚到反馈仍归原卡。 | experiment、withdrawal、effects | `src/bikedock/inspection_trial/contracts.py` `src/bikedock/inspection_trial/service.py` | `tests/test_inspection_trial.py` |

## 边界与回归验证

| 编号 | 场景 | 常见错误 | 处理方式 | 实现 | 用例 |
|---|---|---|---|---|---|
| TRAP-19 | 同一短语有多个词条 | 解析顺序左右最终词 | 显式优先级和稳定平局规则 | `src/bikedock/dock_codes/service.py` | `tests/test_dock_codes.py::TestGlossary::test_competing_rules_have_deterministic_priority` |
| TRAP-23 | 相邻窗口共用边界 | 边界时刻重复放行 | 按半开区间读取有效窗口 | `src/bikedock/station_scope/eligibility.py` | `tests/test_station_scope.py::TestEligibility::test_adjacent_windows_are_half_open` |
| TRAP-26 | 两位审核员准备同一版增量 | 迟到签发覆盖新目录 | 发布时比较目录世代 | `src/bikedock/alarm_manuals/service.py` | `tests/test_alarm_manuals.py::TestEdition::test_concurrent_review_cannot_overwrite_newer_generation` |
| TRAP-35 | 准入条件过滤全部候选 | 空候选仍计算相关性或回退旧结果 | 掩码后无结果直接返回原因 | `src/bikedock/fault_lookup/service.py` | `tests/test_service_entry.py::TestBusinessEntry::test_rollback_must_not_resurrect_suspended_result` |
| TRAP-42 | 特征已采集但请求时尚未交付 | 事后看到的读数改变历史顺序 | 同时检查采样与接收时刻 | `src/bikedock/alarm_latency/history.py` | `tests/test_alarm_latency.py::TestSignal::test_future_and_late_arrival_never_enter_early_decision` |
| TRAP-43 | 可见目录为空或没有相关条目 | 空集上错误打分 | 为全过滤与无召回分别编码 | `src/bikedock/fault_lookup/service.py` | `tests/test_fault_lookup.py::TestRecall::test_empty_corpus_and_zero_relevant_terms_are_distinct` |
| TRAP-45 | 混用全角标识、组合重音与符号 | 替换时偏移落在相邻词 | 每个词保留原文位置范围 | `src/bikedock/dock_codes/phrases.py` | `tests/test_dock_codes.py::TestGlossary::test_original_offsets_with_fullwidth_and_combining_mark` |
| TRAP-50 | 两个通道原始分数尺度不同 | 原始分值较大的路线盖过其他候选 | 按名次融合并用固定输入对账 | `src/bikedock/fault_lookup/matching.py` | `tests/test_fault_lookup.py::TestRecall::test_reciprocal_rank_resists_raw_score_scale` |
| TRAP-53 | 无关的长查询和当前请求混跑 | 跨请求状态影响当前分数 | 每个查询用自己的词集合与上下文 | `src/bikedock/fault_lookup/service.py` | `tests/test_fault_lookup.py::TestRecall::test_prior_query_does_not_change_scores_for_current_request` |
| TRAP-54 | 更新词典、目录或权限后继续使用旧回执 | 新版本仍返回旧候选或旧证据 | 为索引键和回执绑定上游版本 | `src/bikedock/inspection_card/audit.py` | `tests/test_inspection_card.py::TestReceipt::test_stale_receipt_rejected_even_on_repeat` |
| TRAP-55 | 同一发卡请求并发重试 | 推荐次数按请求次数重复累加 | 以请求编号保存一张发卡，重试只回读 | `src/bikedock/inspection_trial/service.py` | `tests/test_inspection_trial.py::TestTrialEffect::test_concurrent_retry_counts_one_recommendation` |
| TRAP-56 | 试投撤回后新发卡仍走新版排序 | 撤回未即时恢复常规排序 | 按发卡时刻判定试投是否生效 | `src/bikedock/inspection_trial/service.py` | `tests/test_inspection_trial.py::TestTrialEffect::test_withdrawal_restores_conventional_order_at_once` |
| TRAP-57 | 晚到反馈在撤回后才到达 | 归到续查卡或直接丢弃 | 由系统按发卡时的原卡归因 | `src/bikedock/inspection_trial/service.py` | `tests/test_inspection_trial.py::TestTrialEffect::test_late_feedback_still_belongs_to_the_original_card` |
| TRAP-58 | 撤回后续查与旧卡推荐同一故障条 | 把常规推荐促成的处理算给试投 | 判定为 `successor_control`：保留旧卡贡献不计入试投 | `src/bikedock/inspection_trial/service.py` | `tests/test_inspection_trial.py::TestTrialEffect::test_cross_withdrawal_continuation_keeps_old_grounding_not_the_credit` |

版本、金额和数量均以响应中的来源数据复核。单候选倒排分数与解析式对账，放大一路分数后名次融合结果须保持稳定。
