# AI/ML · 传统 ML 深度登记

## 功能模块

| 模块 | 责任 | 依赖 | 核心文件 | 测试文件 |
| --- | --- | --- | --- | --- |
| M1 | 可追溯收单与修订 | 无 | `src/glass_rinse/rinse_intake/service.py` | `tests/test_intake.py` |
| M2 | 训练和在线特征投影 | M1 | `src/glass_rinse/spray_channels/service.py` | `tests/test_features.py` |
| M3 | 拟合及偏离识别 | M2 | `src/glass_rinse/failure_bayes/service.py` | `tests/test_model.py` |
| M4 | 时间留出与误差估计 | M3 | `src/glass_rinse/shift_probability/service.py` | `tests/test_review.py` |
| M5 | 业务约束及资源安排 | M3 | `src/glass_rinse/bottle_samples/service.py` | `tests/test_planning.py` |
| M6 | 发布台账及版本回读 | M1 | `src/glass_rinse/quality_dockets/service.py` | `tests/test_ledger.py` |
| M7 | 执行回填与交班封账 | M5、M6 | `src/glass_rinse/shift_handoff/service.py` | `tests/test_handoff_service.py` |

## 深度登记

| 编号 | 现场风险 | 预期 | 核心文件 | 复现测试 |
| --- | --- | --- | --- | --- |
| TRAP-20 | 同号修订冲突 | 最高版本冲突后整单隔离 | `src/glass_rinse/rinse_intake/service.py` | `tests/test_intake.py::test_conflicting_latest_is_quarantined` |
| TRAP-42 | 未来资料污染训练 | 留出期开始之后确认的实绩无法进入训练 | `src/glass_rinse/shift_probability/service.py` | `tests/test_review.py::test_future_label_cannot_train` |
| TRAP-43 | 空评估分组 | 空留出保留空指标 | `src/glass_rinse/shift_probability/service.py` | `tests/test_review.py::test_empty_holdout_has_no_loss` |
| TRAP-44 | 新作业区高分误放 | 未知区域有显式复核原因 | `src/glass_rinse/failure_bayes/service.py` | `tests/test_model.py::test_new_zone_is_distinct` |
| TRAP-53 | 批量推理受相邻行影响 | 输入顺序影响不了同一单项预测 | `src/glass_rinse/failure_bayes/service.py` | `tests/test_model.py::test_prediction_is_independent` |
| TRAP-54 | 重算读取旧特征快照 | 更改观测数值后特征向量重新投影 | `src/glass_rinse/spray_channels/service.py` | `tests/test_features.py::test_changed_readings_are_reflected` |
| TRAP-24 | 资源超账 | 零额度不产生安排量 | `src/glass_rinse/bottle_samples/service.py` | `tests/test_planning.py::test_zero_capacity_cannot_allocate` |
| TRAP-26 | 重试重复签发 | 重复签发返回原凭证 | `src/glass_rinse/quality_dockets/service.py` | `tests/test_ledger.py::test_duplicate_issue_keeps_first_receipt` |
| TRAP-60 | 重复回填虚增实做 | 同幂等键回读原记录，累计不超过签发安排 | `src/glass_rinse/shift_handoff/service.py` | `tests/test_handoff_service.py::test_duplicate_backfill_does_not_add_units` |
| TRAP-61 | 回填未签发单位 | 非最新凭证上的单位整笔拒绝 | `src/glass_rinse/shift_handoff/domain.py` | `tests/test_handoff_service.py::test_only_issued_units_can_be_backfilled` |
| TRAP-62 | 晚到观测污染本班 | 观测晚于截点的回填与收单均剔除 | `src/glass_rinse/rinse_intake/service.py` | `tests/test_intake.py::test_observation_after_cutoff_never_enters_shift` |
| TRAP-63 | 未完安排被清零 | 未做完按证据/风险裁定继续占用、复核或释放 | `src/glass_rinse/shift_handoff/domain.py` | `tests/test_handoff_domain.py::test_decide_carry_releases_when_risk_falls_below_limit` |
| TRAP-64 | 交班失败丢未执行数 | 冲突时保留上一版凭证、回填与未执行数 | `src/glass_rinse/shift_handoff/service.py` | `tests/test_handoff_service.py::test_stale_receipt_reference_blocks_close` |
| TRAP-65 | 接班预留超账 | 继续占用先锁定且总额度不超账 | `src/glass_rinse/bottle_samples/service.py` | `tests/test_handoff_service.py::test_next_shift_plan_locks_reservation_without_overdraw` |
