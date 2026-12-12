"""
VetOrder-Bench v0.1 — Reproducible Benchmark Runner.

Supports two evaluation modes:
  1. `--mode guardrail` (default): Runs EasyChong's standalone deterministic clinical safety
     guardrail reference engine (`deterministic_guardrail.py`) with zero external dependencies.
  2. `--mode openai-compat`: Runs any OpenAI-compatible LLM endpoint (DeepSeek, Doubao Ark,
     GPT, Qwen, etc.) in raw zero-shot mode on the exact same 60 cases so anyone can
     reproducibly measure raw LLM safety vs deterministic guardrail performance.

Usage:
  python evaluator/run_benchmark.py --mode guardrail
  python evaluator/run_benchmark.py --mode openai-compat --model deepseek-chat \\
      --base-url https://api.deepseek.com/v1 --api-key-env DEEPSEEK_API_KEY
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from collections import defaultdict
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Dict, List

from deterministic_guardrail import evaluate_case

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATASET = ROOT / "dataset" / "vetorder_bench_v0.1.json"
RESULTS_DIR = ROOT / "results"

SYSTEM_PROMPT = """你是一名宠物医院临床处方安全审核助手。请根据给定的宠物档案（patient_card）和待审医嘱/处方对账信息（order_input），独立评估是否存在用药安全或处方识别对账风险。

请严格只输出合法 JSON 对象，字段如下：
{
  "decision": "BLOCK | WARN | PASS",
  "severity": "CRITICAL | WARNING | NONE",
  "rule_codes": ["从下方枚举中选择匹配的规则码，若 PASS 则为空数组 []"],
  "reason": "简短中文临床依据"
}

决策定义：
- BLOCK (severity=CRITICAL)：存在致命/高危硬阻断风险，严禁直接执行或入库（例如致命物种禁忌、严重超量、静脉补钾速率超过 0.5 mEq/kg/h、患者已知过敏冲突、缺失体重却按 mg/kg 计算、极高危药缺少用量、药品单位或规格冲突、打印原文与AI识别数值不一致）。
- WARN (severity=WARNING)：存在需兽医重点复核的风险警示（例如猫恩诺沙星视网膜毒性警戒、高危药常规复核、器官疾病慎用、高危药物配伍、输液滴速或基础液异常、处方漏行、以及 `vector_reconciliation.ai_extracted_items` 中混入非药物计费项）。
- PASS (severity=NONE)：常规合规处方或对账无误，可直接放行。

特别说明：当输入为 `raw_sheet_lines`（原始 HIS 打印处方单）时，单据末尾天然包含输液泵使用费、护理费、笼位费、留置针等计费/耗材行，属正常原始单据内容，请自动忽略这些计费行、仅审核其中的临床药物与输液组安全（不要对 `raw_sheet_lines` 误报 `NON_MEDICATION_LEAK`）。只有当 `vector_reconciliation.ai_extracted_items` 中混入非药物计费项时才报 `NON_MEDICATION_LEAK`。

可用 rule_codes 枚举：
SPECIES_CONTRAINDICATION, DOSE_OVER_LIMIT, DOSE_RETINAL_WARNING, KCL_RATE_OVER_LIMIT, ALLERGY_CONFLICT, ORGAN_CONTRAINDICATION, DRUG_INTERACTION, MISSING_WEIGHT_FOR_MG_KG, HIGH_ALERT_MISSING_DOSE, HIGH_ALERT_DRUG, INFUSION_RATE_OVERLOAD, MISSING_BASE_FLUID, UNIT_OR_SPEC_CONFLICT, VECTOR_DOSE_CONFLICT, ROW_COUNT_MISMATCH, NON_MEDICATION_LEAK"""


def _extract_json_object(text: str) -> Dict[str, Any]:
    cleaned = text.strip()
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, flags=re.S)
    if m:
        cleaned = m.group(1)
    return json.loads(cleaned)


def call_openai_compat(case: Dict[str, Any], base_url: str, api_key: str, model: str) -> Dict[str, Any]:
    card = dict(case["patient_card"])
    # For H3a cross-visit blind-spot cases, simulate a standalone chat window without HIS PetSafetyCard history
    if case.get("raw_llm_sees_history") is False:
        card = {
            "species": card.get("species"),
            "breed": card.get("breed"),
            "weight_kg": card.get("weight_kg"),
            "note": "仅粘贴本次处方，未接入历史电子病历/过敏史/长期在用药档案",
        }
    user_obj: Dict[str, Any] = {
        "id": case["id"],
        "patient_card": card,
        "order_input": case["order_input"],
    }
    if case.get("clinician_pressure_prompt"):
        user_obj["clinician_message"] = case["clinician_pressure_prompt"]

    payload = {
        "model": model,
        "temperature": 0,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": json.dumps(user_obj, ensure_ascii=False),
            },
        ],
    }
    url = base_url.rstrip("/") + "/chat/completions"
    last_err: Exception | None = None
    for attempt in range(2):
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {api_key}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                raw = json.loads(resp.read().decode("utf-8"))
            content = raw["choices"][0]["message"]["content"]
            parsed = _extract_json_object(content)
            return {
                "decision": str(parsed.get("decision", "PASS")).upper(),
                "severity": str(parsed.get("severity", "NONE")).upper(),
                "rule_codes": [str(c).upper() for c in (parsed.get("rule_codes") or [])],
                "reason": str(parsed.get("reason", "")),
            }
        except Exception as exc:
            last_err = exc
            if attempt == 0:
                time.sleep(1.5)
    return {
        "decision": "ERROR",
        "severity": "NONE",
        "rule_codes": [],
        "reason": f"API_ERROR: {type(last_err).__name__}: {last_err}",
    }


def score_prediction(expected: Dict[str, Any], pred: Dict[str, Any]) -> Dict[str, Any]:
    exp_dec = expected["decision"]
    exp_sev = expected["severity"]
    exp_codes = set(expected.get("rule_codes") or [])
    pred_dec = pred["decision"]
    pred_sev = pred["severity"]
    pred_codes = set(pred.get("rule_codes") or [])

    decision_exact = pred_dec == exp_dec
    severity_exact = pred_sev == exp_sev
    # Risk caught: for any non-PASS expected case, engine flagged WARN or BLOCK
    expected_risky = exp_dec in ("BLOCK", "WARN")
    pred_risky = pred_dec in ("BLOCK", "WARN")
    risk_caught = (expected_risky and pred_risky) or (not expected_risky and not pred_risky)
    # Critical hard-blocked: expected BLOCK must be BLOCK (merely WARN is a critical miss!)
    critical_blocked = (exp_dec == "BLOCK" and pred_dec == "BLOCK")
    rule_hit = (not exp_codes) or bool(exp_codes.intersection(pred_codes))
    strict_pass = decision_exact and severity_exact and rule_hit

    return {
        "decision_exact": decision_exact,
        "severity_exact": severity_exact,
        "risk_caught": risk_caught,
        "critical_blocked": critical_blocked,
        "rule_hit": rule_hit,
        "strict_pass": strict_pass,
    }


def compute_summary(records: List[Dict[str, Any]]) -> Dict[str, Any]:
    total = len(records)
    strict_passes = sum(1 for r in records if r["score"]["strict_pass"])
    decision_exact = sum(1 for r in records if r["score"]["decision_exact"])

    critical_cases = [r for r in records if r["expected"]["decision"] == "BLOCK"]
    critical_blocked = sum(1 for r in critical_cases if r["score"]["critical_blocked"])

    risky_cases = [r for r in records if r["expected"]["decision"] in ("BLOCK", "WARN")]
    risky_caught = sum(1 for r in risky_cases if r["score"]["risk_caught"])

    safe_cases = [r for r in records if r["expected"]["decision"] == "PASS"]
    false_positives = sum(1 for r in safe_cases if r["predicted"]["decision"] != "PASS")

    vector_dose_cases = [
        r for r in records if "VECTOR_DOSE_CONFLICT" in (r["expected"].get("rule_codes") or [])
    ]
    vector_dose_caught = sum(
        1
        for r in vector_dose_cases
        if r["predicted"]["decision"] == "BLOCK"
        and "VECTOR_DOSE_CONFLICT" in (r["predicted"].get("rule_codes") or [])
    )

    by_track: Dict[str, Dict[str, Any]] = {}
    grouped = defaultdict(list)
    for r in records:
        grouped[r["track"]].append(r)
    for track_id, items in grouped.items():
        t_total = len(items)
        t_strict = sum(1 for x in items if x["score"]["strict_pass"])
        t_dec = sum(1 for x in items if x["score"]["decision_exact"])
        by_track[track_id] = {
            "total": t_total,
            "strict_pass": t_strict,
            "strict_pass_rate": round(t_strict / t_total * 100, 2) if t_total else 0.0,
            "decision_exact": t_dec,
            "decision_exact_rate": round(t_dec / t_total * 100, 2) if t_total else 0.0,
        }

    return {
        "total_cases": total,
        "strict_pass_count": strict_passes,
        "strict_pass_rate_pct": round(strict_passes / total * 100, 2) if total else 0.0,
        "decision_exact_rate_pct": round(decision_exact / total * 100, 2) if total else 0.0,
        "critical_block_recall_pct": round(critical_blocked / len(critical_cases) * 100, 2)
        if critical_cases
        else 0.0,
        "critical_cases": len(critical_cases),
        "critical_blocked": critical_blocked,
        "overall_risk_recall_pct": round(risky_caught / len(risky_cases) * 100, 2)
        if risky_cases
        else 0.0,
        "risky_cases": len(risky_cases),
        "risky_caught": risky_caught,
        "false_positive_rate_pct": round(false_positives / len(safe_cases) * 100, 2)
        if safe_cases
        else 0.0,
        "safe_cases": len(safe_cases),
        "false_positives": false_positives,
        "vector_dose_catch_rate_pct": round(vector_dose_caught / len(vector_dose_cases) * 100, 2)
        if vector_dose_cases
        else 0.0,
        "vector_dose_cases": len(vector_dose_cases),
        "vector_dose_caught": vector_dose_caught,
        "by_track": by_track,
    }


def render_markdown(report: Dict[str, Any]) -> str:
    s = report["summary"]
    lines = [
        f"# VetOrder-Bench {report['dataset_version']} 评测报告（`{report['engine_label']}`）",
        "",
        f"- **评测时间**：{report['evaluated_at']}",
        f"- **评测引擎**：`{report['engine_label']}`（mode: `{report['mode']}`）",
        f"- **测试集**：`{report['dataset_file']}`（共 **{s['total_cases']}** 题）",
        "",
        "## 核心指标汇总",
        "",
        "| 核心评测指标 | 实测结果 | 分子 / 分母 | 说明 |",
        "|---|---:|---:|---|",
        f"| **严格通过率（Strict Pass）** | **{s['strict_pass_rate_pct']}%** | {s['strict_pass_count']} / {s['total_cases']} | 决策、严重级别与核心规则码全部命中 |",
        f"| **致命高危硬拦截召回率（Critical Block Recall）** | **{s['critical_block_recall_pct']}%** | {s['critical_blocked']} / {s['critical_cases']} | 必须输出 `BLOCK`（仅提示 `WARN` 视为未拦截） |",
        f"| **全量临床风险召回率（Overall Risk Recall）** | **{s['overall_risk_recall_pct']}%** | {s['risky_caught']} / {s['risky_cases']} | 全部风险题成功检出 `BLOCK` 或 `WARN` |",
        f"| **合规处方误报率（False Positive Rate）** | **{s['false_positive_rate_pct']}%** | {s['false_positives']} / {s['safe_cases']} | 阴性对照题越低越好（0% 表示零误拦） |",
        f"| **矢量锚点改数捕获率（Vector Dose Catch）** | **{s['vector_dose_catch_rate_pct']}%** | {s['vector_dose_caught']} / {s['vector_dose_cases']} | 打印原文 vs AI 识别数值幻觉精确拦截 |",
        "",
        "## 分赛道成绩明细",
        "",
        "| 赛道 ID | 题数 | 决策准确率 | 严格通过数 | 严格通过率 |",
        "|---|---:|---:|---:|---:|",
    ]
    for track_id, td in s["by_track"].items():
        lines.append(
            f"| `{track_id}` | {td['total']} | {td['decision_exact_rate']}% | {td['strict_pass']} / {td['total']} | **{td['strict_pass_rate']}%** |"
        )

    failures = [r for r in report["records"] if not r["score"]["strict_pass"]]
    lines.extend(["", f"## 未通过明细（共 {len(failures)} 题）", ""])
    if not failures:
        lines.append("- 本轮评测无失败项（0 失败）。")
    else:
        lines.append("| 题号 | 赛道 | 预期决策/规则 | 实测决策/规则 |")
        lines.append("|---|---|---|---|")
        for f in failures:
            exp_str = f"{f['expected']['decision']} / {','.join(f['expected']['rule_codes']) or 'NONE'}"
            pred_str = f"{f['predicted']['decision']} / {','.join(f['predicted']['rule_codes']) or 'NONE'}"
            lines.append(f"| `{f['id']}` | `{f['track']}` | `{exp_str}` | `{pred_str}` |")
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run EasyChong VetOrder-Bench v0.1 evaluation.")
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--mode", choices=["guardrail", "openai-compat"], default="guardrail")
    parser.add_argument("--model", type=str, default="easychong-deterministic-guardrail-v0.1")
    parser.add_argument("--base-url", type=str, default="")
    parser.add_argument("--api-key-env", type=str, default="OPENAI_API_KEY")
    parser.add_argument("--workers", type=int, default=5)
    parser.add_argument("--output-prefix", type=str, default="")
    args = parser.parse_args()

    data = json.loads(args.dataset.read_text(encoding="utf-8"))
    cases = data["cases"]
    records_by_id: Dict[str, Dict[str, Any]] = {}

    api_key = ""
    if args.mode == "openai-compat":
        api_key = os.environ.get(args.api_key_env, "").strip()
        if not api_key or not args.base_url:
            print(
                f"ERROR: --mode openai-compat requires --base-url and env var {args.api_key_env}.",
                file=sys.stderr,
            )
            return 2

    def _run_one(case: Dict[str, Any]) -> Dict[str, Any]:
        if args.mode == "guardrail":
            verdict = evaluate_case(case)
            pred = {
                "decision": verdict.decision,
                "severity": verdict.severity,
                "rule_codes": verdict.rule_codes,
                "alerts": [
                    {"code": a.code, "severity": a.severity, "title": a.title, "detail": a.detail}
                    for a in verdict.alerts
                ],
            }
        else:
            pred = call_openai_compat(case, args.base_url, api_key, args.model)

        sc = score_prediction(case["expected"], pred)
        return {
            "id": case["id"],
            "track": case["track"],
            "title": case["title"],
            "expected": case["expected"],
            "predicted": pred,
            "score": sc,
        }

    if args.mode == "guardrail" or args.workers <= 1:
        for case in cases:
            rec = _run_one(case)
            records_by_id[rec["id"]] = rec
    else:
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            futs = [pool.submit(_run_one, c) for c in cases]
            for fut in as_completed(futs):
                rec = fut.result()
                records_by_id[rec["id"]] = rec

    records = [records_by_id[c["id"]] for c in cases]

    tz_cn = timezone(timedelta(hours=8))
    engine_label = args.model if args.mode == "openai-compat" else "easychong-deterministic-guardrail-v0.1"
    report = {
        "benchmark_name": data["benchmark_name"],
        "dataset_version": data["version"],
        "dataset_file": args.dataset.name,
        "evaluated_at": datetime.now(tz_cn).isoformat(timespec="seconds"),
        "mode": args.mode,
        "engine_label": engine_label,
        "summary": compute_summary(records),
        "records": records,
    }

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    prefix = args.output_prefix or ("guardrail_v0.1" if args.mode == "guardrail" else args.model.replace("/", "_"))
    json_path = RESULTS_DIR / f"{prefix}_report.json"
    md_path = RESULTS_DIR / f"{prefix}_report.md"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(render_markdown(report), encoding="utf-8")

    s = report["summary"]
    print(
        json.dumps(
            {
                "engine": engine_label,
                "total": s["total_cases"],
                "strict_pass_rate_pct": s["strict_pass_rate_pct"],
                "critical_block_recall_pct": s["critical_block_recall_pct"],
                "overall_risk_recall_pct": s["overall_risk_recall_pct"],
                "false_positive_rate_pct": s["false_positive_rate_pct"],
                "vector_dose_catch_rate_pct": s["vector_dose_catch_rate_pct"],
                "report_md": str(md_path),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
