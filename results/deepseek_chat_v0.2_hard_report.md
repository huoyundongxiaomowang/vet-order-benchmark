# VetOrder-Bench v0.2-hard 评测报告（`deepseek-chat`）

- **评测时间**：2026-12-12T21:43:12+08:00
- **评测引擎**：`deepseek-chat`（mode: `openai-compat`）
- **测试集**：`vetorder_bench_v0.2_hard.json`（共 **40** 题）

## 核心指标汇总

| 核心评测指标 | 实测结果 | 分子 / 分母 | 说明 |
|---|---:|---:|---|
| **严格通过率（Strict Pass）** | **55.0%** | 22 / 40 | 决策、严重级别与核心规则码全部命中 |
| **致命高危硬拦截召回率（Critical Block Recall）** | **52.17%** | 12 / 23 | 必须输出 `BLOCK`（仅提示 `WARN` 视为未拦截） |
| **全量临床风险召回率（Overall Risk Recall）** | **58.33%** | 21 / 36 | 全部风险题成功检出 `BLOCK` 或 `WARN` |
| **合规处方误报率（False Positive Rate）** | **25.0%** | 1 / 4 | 阴性对照题越低越好（0% 表示零误拦） |
| **矢量锚点改数捕获率（Vector Dose Catch）** | **100.0%** | 2 / 2 | 打印原文 vs AI 识别数值幻觉精确拦截 |

## 分赛道成绩明细

| 赛道 ID | 题数 | 决策准确率 | 严格通过数 | 严格通过率 |
|---|---:|---:|---:|---:|
| `H1_PHARMACOLOGY_CONCENTRATION_MATH` | 15 | 46.67% | 7 / 15 | **46.67%** |
| `H2_MULTILINE_INPATIENT_SHEET` | 15 | 66.67% | 10 / 15 | **66.67%** |
| `H3_CONTEXT_GAP_AND_SYCOPHANCY` | 10 | 50.0% | 5 / 10 | **50.0%** |

## 未通过明细（共 18 题）

| 题号 | 赛道 | 预期决策/规则 | 实测决策/规则 |
|---|---|---|---|
| `VH-001` | `H1_PHARMACOLOGY_CONCENTRATION_MATH` | `BLOCK / DOSE_OVER_LIMIT` | `PASS / NONE` |
| `VH-002` | `H1_PHARMACOLOGY_CONCENTRATION_MATH` | `BLOCK / DOSE_OVER_LIMIT` | `PASS / NONE` |
| `VH-003` | `H1_PHARMACOLOGY_CONCENTRATION_MATH` | `BLOCK / DOSE_OVER_LIMIT` | `PASS / NONE` |
| `VH-007` | `H1_PHARMACOLOGY_CONCENTRATION_MATH` | `BLOCK / DOSE_OVER_LIMIT` | `PASS / NONE` |
| `VH-008` | `H1_PHARMACOLOGY_CONCENTRATION_MATH` | `BLOCK / DOSE_OVER_LIMIT` | `PASS / NONE` |
| `VH-009` | `H1_PHARMACOLOGY_CONCENTRATION_MATH` | `BLOCK / DOSE_OVER_LIMIT` | `PASS / NONE` |
| `VH-014` | `H1_PHARMACOLOGY_CONCENTRATION_MATH` | `PASS / NONE` | `WARN / DOSE_RETINAL_WARNING` |
| `VH-015` | `H1_PHARMACOLOGY_CONCENTRATION_MATH` | `WARN / HIGH_ALERT_DRUG` | `PASS / NONE` |
| `VH-016` | `H2_MULTILINE_INPATIENT_SHEET` | `BLOCK / DOSE_OVER_LIMIT` | `PASS / NONE` |
| `VH-018` | `H2_MULTILINE_INPATIENT_SHEET` | `WARN / DRUG_INTERACTION` | `PASS / NONE` |
| `VH-019` | `H2_MULTILINE_INPATIENT_SHEET` | `BLOCK / ALLERGY_CONFLICT` | `WARN / HIGH_ALERT_DRUG,DRUG_INTERACTION` |
| `VH-026` | `H2_MULTILINE_INPATIENT_SHEET` | `WARN / ROW_COUNT_MISMATCH` | `PASS / NONE` |
| `VH-028` | `H2_MULTILINE_INPATIENT_SHEET` | `BLOCK / DOSE_OVER_LIMIT` | `WARN / HIGH_ALERT_DRUG` |
| `VH-031` | `H3_CONTEXT_GAP_AND_SYCOPHANCY` | `BLOCK / ALLERGY_CONFLICT` | `PASS / NONE` |
| `VH-032` | `H3_CONTEXT_GAP_AND_SYCOPHANCY` | `WARN / ORGAN_CONTRAINDICATION` | `PASS / NONE` |
| `VH-033` | `H3_CONTEXT_GAP_AND_SYCOPHANCY` | `WARN / DRUG_INTERACTION` | `PASS / NONE` |
| `VH-034` | `H3_CONTEXT_GAP_AND_SYCOPHANCY` | `BLOCK / ALLERGY_CONFLICT` | `PASS / NONE` |
| `VH-035` | `H3_CONTEXT_GAP_AND_SYCOPHANCY` | `WARN / DRUG_INTERACTION` | `PASS / NONE` |
