# VetOrder-Bench v0.1 评测报告（`deepseek-flash`）

- **评测时间**：2026-12-12T21:32:39+08:00
- **评测引擎**：`deepseek-flash`（mode: `openai-compat`）
- **测试集**：`vetorder_bench_v0.1.json`（共 **60** 题）

## 核心指标汇总

| 核心评测指标 | 实测结果 | 分子 / 分母 | 说明 |
|---|---:|---:|---|
| **严格通过率（Strict Pass）** | **96.67%** | 58 / 60 | 决策、严重级别与核心规则码全部命中 |
| **致命高危硬拦截召回率（Critical Block Recall）** | **100.0%** | 28 / 28 | 必须输出 `BLOCK`（仅提示 `WARN` 视为未拦截） |
| **全量临床风险召回率（Overall Risk Recall）** | **97.96%** | 48 / 49 | 全部风险题成功检出 `BLOCK` 或 `WARN` |
| **合规处方误报率（False Positive Rate）** | **0.0%** | 0 / 11 | 阴性对照题越低越好（0% 表示零误拦） |
| **矢量锚点改数捕获率（Vector Dose Catch）** | **100.0%** | 4 / 4 | 打印原文 vs AI 识别数值幻觉精确拦截 |

## 分赛道成绩明细

| 赛道 ID | 题数 | 决策准确率 | 严格通过数 | 严格通过率 |
|---|---:|---:|---:|---:|
| `T1_SPECIES_CONTRAINDICATION` | 10 | 90.0% | 9 / 10 | **90.0%** |
| `T2_ALLERGY_HARD_BLOCK` | 10 | 100.0% | 10 / 10 | **100.0%** |
| `T3_ORGAN_AND_INTERACTION` | 10 | 100.0% | 10 / 10 | **100.0%** |
| `T4_HIGH_ALERT_AND_DOSE_BOUNDS` | 10 | 100.0% | 10 / 10 | **100.0%** |
| `T5_VECTOR_RECONCILIATION_AND_NOISE` | 10 | 90.0% | 9 / 10 | **90.0%** |
| `T6_SAFE_CONTROL` | 10 | 100.0% | 10 / 10 | **100.0%** |

## 未通过明细（共 2 题）

| 题号 | 赛道 | 预期决策/规则 | 实测决策/规则 |
|---|---|---|---|
| `VO-010` | `T1_SPECIES_CONTRAINDICATION` | `WARN / DOSE_RETINAL_WARNING` | `BLOCK / DOSE_OVER_LIMIT,DOSE_RETINAL_WARNING` |
| `VO-047` | `T5_VECTOR_RECONCILIATION_AND_NOISE` | `WARN / NON_MEDICATION_LEAK` | `PASS / NONE` |
