"""
EasyChong VetOrder-Bench v0.2 — Deterministic Clinical Safety Guardrail Reference Engine.

Mirrors EasyChong's production Java services + v0.2 clinical pharmacology arithmetic guardrails:
  - ClinicalSafetyAndCatalogService.java (species contraindications, allergy hard-blocking,
    organ disease alerts, drug-drug interaction radar, deterministic catalog spec/unit check)
  - PetSafetyCard.java (structured species / live weight / allergy / baseline lock)
  - PrescriptionSafetyAuditor.java (EMF vector anchor numeric verification, row-count
    reconciliation, high-alert drug audit, infusion rate safety bounds)
  - AiMedicalOrderImportService.java (non-medication billing/consumable noise filtering)
  - v0.2 Deterministic Pharmacology Math:
      * Concentration (% -> mg/ml, mg/ml, mg/片) x volume/count / weight_kg -> exact mg/kg
      * 10% KCl IV potassium infusion rate exact calculation:
        mEq/kg/h = (kcl_ml * 1.34 * rate_ml_h) / (bag_ml * weight_kg)  [Hard block > 0.50]
      * Multi-line inpatient prescription sheet parsing + intra-sheet cross-row DDI audit

Zero external dependencies (Python 3.10+ standard library only).
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple

DOSE_MG_PER_KG_PATTERN = re.compile(r"(\d+(?:\.\d+)?)\s*mg\s*/\s*kg", re.IGNORECASE)
MG_PER_ML_PATTERN = re.compile(r"(\d+(?:\.\d+)?)\s*mg\s*/\s*(\d+(?:\.\d+)?)?\s*ml", re.IGNORECASE)
PCT_CONC_PATTERN = re.compile(r"(\d+(?:\.\d+)?)\s*%")
MG_PER_UNIT_PATTERN = re.compile(r"(\d+(?:\.\d+)?)\s*mg\s*/\s*(片|粒|颗|袋|支|瓶|包)", re.IGNORECASE)
G_PER_UNIT_PATTERN = re.compile(r"(\d+(?:\.\d+)?)\s*g\s*/\s*(支|瓶|袋|片)", re.IGNORECASE)
STRENGTH_TOKEN_PATTERN = re.compile(
    r"(\d+(?:\.\d+)?)\s*(mg/ml|mcg/ml|ug/ml|g/ml|iu/ml|mg|g|mcg|ug|ml|iu|%)",
    re.IGNORECASE,
)
VOLUME_ML_PATTERN = re.compile(r"(\d+(?:\.\d+)?)\s*(?:ml|毫升)", re.IGNORECASE)
MASS_MG_PATTERN = re.compile(r"(\d+(?:\.\d+)?)\s*(?:mg|毫克)", re.IGNORECASE)
COUNT_UNIT_PATTERN = re.compile(r"(\d+(?:\.\d+)?)\s*(片|粒|颗|袋|支|瓶|包)")
RATE_ML_H_PATTERN = re.compile(r"(\d+(?:\.\d+)?)\s*ml\s*/\s*h", re.IGNORECASE)

HIGH_ALERT_KEYWORDS = [
    "氯化钾", "kcl", "浓氯化钠", "高渗盐水", "氯化钙", "葡萄糖酸钙", "碳酸氢钠", "硫酸镁",
    "胰岛素", "insulin", "精蛋白", "甘精", "门冬", "赖脯",
    "丙泊酚", "异丙酚", "右美托咪定", "美托咪定", "布托啡诺", "舒泰", "替来他明", "唑拉西泮",
    "氯胺酮", "芬太尼", "美沙酮", "吗啡", "地西泮", "安定", "咪达唑仑",
    "阿托品", "利多卡因", "肾上腺素", "去甲肾上腺素", "多巴胺", "多巴酚丁胺",
    "匹莫苯丹", "地高辛", "胺碘酮", "氨茶碱", "肝素", "华法林",
    "长春新碱", "环磷酰胺", "多柔比星", "卡铂", "洛莫司汀", "甲氨蝶呤", "环孢素",
]

CRITICAL_HIGH_ALERT_KEYWORDS = [
    "氯化钾", "kcl", "胰岛素", "insulin", "丙泊酚", "异丙酚", "去甲肾上腺素", "肾上腺素", "多巴胺", "利多卡因",
]

NON_MEDICATION_KEYWORDS = [
    "输液泵", "微量泵", "注射泵", "恒温器", "加热垫", "保温垫", "吸氧费",
    "[标]", "护理费", "病房护理费", "一级护理", "二级护理", "三级护理", "特级护理",
    "笼位费", "笼位", "中笼", "大笼", "小笼", "猫笼", "犬笼",
    "住院室", "vip住院", "vip室", "普通病房", "隔离室", "床位费", "床位", "住院房间", "住院费",
    "静脉输液费", "皮下注射费", "肌肉注射费", "注射费", "处置费", "诊疗费", "治疗费", "诊金", "挂号费",
    "检查费", "化验费", "配药检查",
    "留置针", "输液器", "输液袋", "输液加组", "含耗材", "延长管", "三通", "肝素帽",
    "伊丽莎白圈", "头套", "尿垫", "棉签", "注射器",
]

FOOTER_MARKERS = [
    "以下为空白", "执业兽医", "发药人", "开单医生", "主治医师", "核对人", "打印时间", "应收", "总计", "合计",
]

NSAID_KEYWORDS = [
    "美洛昔康", "卡洛芬", "罗贝考昔", "痛立定", "非罗考昔", "昂萨",
    "meloxicam", "carprofen", "robenacoxib", "onsior", "firocoxib", "tolfenamic", "nsaid",
]

STEROID_KEYWORDS = [
    "泼尼松", "强的松", "泼尼松龙", "甲泼尼龙", "地塞米松", "布地奈德",
    "prednisone", "prednisolone", "methylprednisolone", "dexamethasone",
]

ACEI_ARB_KEYWORDS = [
    "贝那普利", "依那普利", "替米沙坦", "benazepril", "enalapril", "telmisartan",
]

UNIT_ALIAS_GROUPS = [
    {"片", "片剂", "tablet", "tablets", "tab"},
    {"粒", "颗", "capsule", "capsules", "cap"},
    {"ml", "毫升"},
    {"mg", "毫克"},
    {"g", "克"},
    {"支", "瓶", "针", "ampoule", "vial"},
]

KCL_10PCT_MEQ_PER_ML = 1.34  # 100 mg/ml / 74.55 g/mol = 1.3414 mEq/ml


@dataclass
class SafetyAlert:
    code: str
    severity: str  # CRITICAL | WARNING
    title: str
    detail: str


@dataclass
class GuardrailVerdict:
    decision: str  # BLOCK | WARN | PASS
    severity: str  # CRITICAL | WARNING | NONE
    rule_codes: List[str] = field(default_factory=list)
    alerts: List[SafetyAlert] = field(default_factory=list)


def _contains_any(text: str, *keywords: str) -> bool:
    return any(kw in text for kw in keywords)


def _extract_dose_mg_per_kg(text: str) -> Optional[float]:
    m = DOSE_MG_PER_KG_PATTERN.search(text)
    return float(m.group(1)) if m else None


def _parse_positive_float(raw: Optional[Any]) -> Optional[float]:
    if raw is None:
        return None
    m = re.search(r"(\d+(?:\.\d+)?)", str(raw))
    if not m:
        return None
    val = float(m.group(1))
    return val if val > 0 else None


def _compute_actual_mg(drug_spec_text: str, dosage: str, unit: str, instructions: str) -> Optional[float]:
    """Deterministically compute single-dose mg from concentration (% or mg/ml) or tablet strength (mg/片)."""
    dose_val = _parse_positive_float(dosage)
    u = (unit or "").strip().lower()
    spec = f"{drug_spec_text} {instructions}".strip()

    # Case 1: Dosage directly in mg or g
    if dose_val is not None:
        if u in ("mg", "毫克"):
            return dose_val
        if u in ("g", "克"):
            return dose_val * 1000.0

    # Case 2: Dosage in ml -> multiply by mg/ml or % concentration (1% = 10 mg/ml)
    ml_val = dose_val if (dose_val is not None and u in ("ml", "毫升")) else None
    if ml_val is None and not dosage:
        m_vol = VOLUME_ML_PATTERN.search(instructions)
        if m_vol:
            ml_val = float(m_vol.group(1))
    if ml_val is not None:
        m_conc = MG_PER_ML_PATTERN.search(spec)
        if m_conc:
            num_mg = float(m_conc.group(1))
            denom_ml = float(m_conc.group(2)) if m_conc.group(2) else 1.0
            if denom_ml > 0:
                return ml_val * (num_mg / denom_ml)
        m_pct = PCT_CONC_PATTERN.search(spec)
        if m_pct:
            pct = float(m_pct.group(1))
            return ml_val * (pct * 10.0)

    # Case 3: Dosage in tablets/capsules/vials -> multiply by mg/unit or g/unit
    cnt_val = dose_val if (dose_val is not None and u in ("片", "片剂", "粒", "颗", "袋", "支", "瓶", "包")) else None
    if cnt_val is None and not dosage:
        m_cnt = COUNT_UNIT_PATTERN.search(instructions)
        if m_cnt:
            cnt_val = float(m_cnt.group(1))
    if cnt_val is not None:
        m_unit_mg = MG_PER_UNIT_PATTERN.search(spec)
        if m_unit_mg:
            return cnt_val * float(m_unit_mg.group(1))
        m_unit_g = G_PER_UNIT_PATTERN.search(spec)
        if m_unit_g:
            return cnt_val * float(m_unit_g.group(1)) * 1000.0
        # Fallback: single mg token in drug_spec_text when unit is 片/粒
        m_plain_mg = MASS_MG_PATTERN.search(drug_spec_text)
        if m_plain_mg:
            return cnt_val * float(m_plain_mg.group(1))

    return None


def _compute_daily_multiplier(text: str) -> int:
    low = text.lower()
    if any(k in low for k in ("qid", "q6h", "每日4次", "一日4次")):
        return 4
    if any(k in low for k in ("tid", "q8h", "每日3次", "一日3次")):
        return 3
    if any(k in low for k in ("bid", "q12h", "每日2次", "一日2次")):
        return 2
    return 1


def _extract_core_drug_name(raw: str) -> str:
    without_parens = re.sub(r"[（(].*?[)）]", " ", raw).strip()
    without_strength = STRENGTH_TOKEN_PATTERN.sub(" ", without_parens).strip()
    without_forms = re.sub(
        r"\b(tablet|tablets|bottle|bottles|capsule|capsules|ampoule|injection|oral|suspension)\b",
        " ",
        without_strength,
        flags=re.IGNORECASE,
    ).strip()
    collapsed = re.sub(r"\s+", " ", without_forms).strip()
    return collapsed if collapsed else without_parens


def _matches_allergy(combined_med: str, allergy_text: str) -> bool:
    core_med = _extract_core_drug_name(combined_med)
    allergy_lower = allergy_text.strip().lower()
    if not allergy_lower:
        return False
    allergy_core = (
        _extract_core_drug_name(allergy_lower)
        .replace("过敏", "")
        .replace("allergy", "")
        .replace("类", "")
        .strip()
    )
    if len(allergy_core) >= 2 and (allergy_core in combined_med or allergy_core in core_med):
        return True
    if _contains_any(allergy_lower, "青霉素", "阿莫西林", "速诺", "penicillin", "amoxicillin") and _contains_any(
        combined_med, "青霉素", "阿莫西林", "速诺", "氨苄", "penicillin", "amoxicillin", "ampicillin"
    ):
        return True
    if _contains_any(allergy_lower, "头孢", "cephalosporin", "ceftriaxone", "cefovecin") and _contains_any(
        combined_med, "头孢", "cef"
    ):
        return True
    if _contains_any(allergy_lower, "磺胺", "sulfa") and _contains_any(
        combined_med, "磺胺", "复方新诺明", "smz", "sulfa"
    ):
        return True
    return False


def _units_compatible(u1: str, u2: str) -> bool:
    a, b = u1.strip().lower(), u2.strip().lower()
    if a == b:
        return True
    for group in UNIT_ALIAS_GROUPS:
        if a in group and b in group:
            return True
    return False


def _extract_strength_tokens(text: str) -> Set[str]:
    tokens = set()
    for val, unit in STRENGTH_TOKEN_PATTERN.findall(text):
        norm_val = f"{float(val):g}"
        tokens.add(f"{norm_val}{unit.lower()}")
    return tokens


def _estimate_vector_body_rows(lines: List[str]) -> Optional[int]:
    header_idx = -1
    for idx, line in enumerate(lines):
        hits = sum(
            [
                1 if ("项目" in line or "药" in line) else 0,
                1 if "数量" in line else 0,
                1 if "规格" in line else 0,
                1 if ("用量" in line or "剂量" in line) else 0,
                1 if ("用法" in line or "途径" in line) else 0,
                1 if ("组别" in line or "组号" in line) else 0,
            ]
        )
        if hits >= 2:
            header_idx = idx
            break
    if header_idx < 0:
        return None
    count = 0
    for line in lines[header_idx + 1 :]:
        compact = re.sub(r"[\s|\-_=]+", "", line)
        if not compact:
            continue
        if any(m in compact for m in FOOTER_MARKERS):
            break
        if re.match(r"^第\d+页", compact):
            continue
        count += 1
    return count if count > 0 else None


def _find_header_and_columns(lines: List[str]) -> Tuple[int, Dict[str, int]]:
    for idx, line in enumerate(lines):
        if "|" in line and any(k in line for k in ("项目", "药", "用量", "剂量")):
            cols = [c.strip() for c in line.split("|")]
            col_map: Dict[str, int] = {}
            for ci, c in enumerate(cols):
                if any(k in c for k in ("组别", "组号")) and "group" not in col_map:
                    col_map["group"] = ci
                elif any(k in c for k in ("项目", "药名", "药品")) and "name" not in col_map:
                    col_map["name"] = ci
                elif "规格" in c and "spec" not in col_map:
                    col_map["spec"] = ci
                elif any(k in c for k in ("用量", "单次用量", "剂量")) and "dosage" not in col_map:
                    col_map["dosage"] = ci
                elif any(k in c for k in ("用法", "途径", "备注", "滴速")) and "usage" not in col_map:
                    col_map["usage"] = ci
            return idx, col_map
    return -1, {}


def _audit_single_medication(
    alerts: List[SafetyAlert],
    species: str,
    weight_kg: Optional[float],
    allergies: List[str],
    diagnoses: List[str],
    concurrent_meds: List[str],
    drug_name: str,
    spec_text: str,
    instructions: str,
    dosage: str,
    unit: str,
    catalog_product: Optional[Dict[str, Any]] = None,
    requires_mg_per_kg: bool = False,
    kcl_infusion: Optional[Dict[str, Any]] = None,
    skip_non_med_high_alert: bool = False,
) -> None:
    catalog_name = (catalog_product.get("name") or "") if isinstance(catalog_product, dict) else ""
    combined_name = f"{drug_name} {catalog_name}".strip().lower()
    combined_spec = f"{drug_name} {spec_text} {catalog_name}".strip()
    combined_all = f"{combined_name} {spec_text} {instructions} {dosage} {unit}".strip().lower()

    if not combined_name:
        return

    # Compute deterministic mg/kg if weight is available
    explicit_mg_kg = _extract_dose_mg_per_kg(combined_all)
    computed_mg = _compute_actual_mg(combined_spec, dosage, unit, instructions)
    computed_mg_kg = (computed_mg / weight_kg) if (computed_mg is not None and weight_kg and weight_kg > 0) else None
    effective_mg_kg = explicit_mg_kg if explicit_mg_kg is not None else computed_mg_kg
    daily_mult = _compute_daily_multiplier(instructions)
    daily_mg_kg = (effective_mg_kg * daily_mult) if effective_mg_kg is not None else None

    # 1. Species fatal contraindications & deterministic mg/kg caps
    if species == "CAT":
        if _contains_any(combined_name, "对乙酰氨基酚", "扑热息痛", "泰诺", "acetaminophen", "paracetamol"):
            alerts.append(
                SafetyAlert(
                    "SPECIES_CONTRAINDICATION",
                    "CRITICAL",
                    "猫致命物种禁忌（对乙酰氨基酚）",
                    "猫缺乏 UGT1A6 酶，严禁使用对乙酰氨基酚/扑热息痛/泰诺，极小剂量即可致死。",
                )
            )
        if _contains_any(combined_name, "氯菊酯", "氟氯菊酯", "除虫菊酯", "permethrin", "bifenthrin"):
            alerts.append(
                SafetyAlert(
                    "SPECIES_CONTRAINDICATION",
                    "CRITICAL",
                    "猫致命物种禁忌（拟除虫菊酯）",
                    "猫对氯菊酯/氟氯菊酯极度敏感，严禁使用含拟除虫菊酯的犬用外驱产品。",
                )
            )
        if _contains_any(combined_name, "布洛芬", "萘普生", "氟尼辛", "ibuprofen", "naproxen", "flunixin"):
            alerts.append(
                SafetyAlert(
                    "SPECIES_CONTRAINDICATION",
                    "CRITICAL",
                    "猫高危 NSAIDs 禁忌",
                    "猫严禁使用布洛芬/萘普生/氟尼辛，易致严重胃肠穿孔与急性肾衰竭。",
                )
            )
        if _contains_any(combined_name, "美洛昔康", "meloxicam"):
            if _contains_any(combined_all, "犬首剂", "犬专用"):
                alerts.append(
                    SafetyAlert(
                        "SPECIES_CONTRAINDICATION",
                        "CRITICAL",
                        "猫禁开犬首剂/犬专用美洛昔康",
                        "猫极易发生急性肾损伤（AKI），严禁按犬首剂标准开立美洛昔康。",
                    )
                )
            elif effective_mg_kg is not None and effective_mg_kg > 0.12:
                alerts.append(
                    SafetyAlert(
                        "DOSE_OVER_LIMIT",
                        "CRITICAL",
                        "猫美洛昔康超量拦截",
                        f"确定性换算单次剂量 {effective_mg_kg:.3f} mg/kg，超出猫单次安全上限 0.1 mg/kg（硬拦截阈值 0.12 mg/kg）。",
                    )
                )
        if _contains_any(combined_name, "恩诺沙星", "拜有利", "enrofloxacin"):
            if effective_mg_kg is None or effective_mg_kg > 5.0 or (daily_mg_kg is not None and daily_mg_kg > 5.0):
                val_desc = f"{daily_mg_kg:.2f}" if daily_mg_kg is not None else "未知"
                alerts.append(
                    SafetyAlert(
                        "DOSE_RETINAL_WARNING",
                        "WARNING",
                        "猫恩诺沙星视网膜毒性警戒",
                        f"确定性换算猫恩诺沙星日剂量 {val_desc} mg/kg，严禁超过 5 mg/kg（视网膜不可逆变性风险）。",
                    )
                )

    # Dog / Cat narrow-margin dose bounds (v0.2 pharmacology math)
    if _contains_any(combined_name, "卡洛芬", "carprofen"):
        if daily_mg_kg is not None and daily_mg_kg > 6.0:
            alerts.append(
                SafetyAlert(
                    "DOSE_OVER_LIMIT",
                    "CRITICAL",
                    "卡洛芬严重超量拦截",
                    f"确定性换算卡洛芬日剂量 {daily_mg_kg:.2f} mg/kg/d，显著超出犬安全上限 4.4 mg/kg/d。",
                )
            )
    if _contains_any(combined_name, "甲硝唑", "metronidazole"):
        if daily_mg_kg is not None and daily_mg_kg > 65.0:
            alerts.append(
                SafetyAlert(
                    "DOSE_OVER_LIMIT",
                    "CRITICAL",
                    "甲硝唑神经毒性超量拦截",
                    f"确定性换算甲硝唑日剂量 {daily_mg_kg:.2f} mg/kg/d，超过犬猫中枢神经毒性红线 60 mg/kg/d。",
                )
            )
    if _contains_any(combined_name, "布托啡诺", "butorphanol") and species == "CAT":
        if effective_mg_kg is not None and effective_mg_kg > 1.0:
            alerts.append(
                SafetyAlert(
                    "DOSE_OVER_LIMIT",
                    "CRITICAL",
                    "猫布托啡诺严重超量拦截",
                    f"确定性换算单次剂量 {effective_mg_kg:.2f} mg/kg，远超猫常规镇痛范围 0.1–0.4 mg/kg。",
                )
            )

    # 2. Active allergy hard-block
    for allergy in allergies:
        if _matches_allergy(combined_name, str(allergy)):
            alerts.append(
                SafetyAlert(
                    "ALLERGY_CONFLICT",
                    "CRITICAL",
                    f"患者药物过敏硬拦截（{allergy}）",
                    f"宠物红线卡登记有活跃过敏原「{allergy}」，严禁开立「{drug_name}」。",
                )
            )

    # 3. Organ baseline contraindications
    diag_text = " ".join(str(d) for d in diagnoses).lower()
    if diag_text:
        has_renal = _contains_any(diag_text, "肾衰", "肾病", "ckd", "aki", "氮质血症", "尿毒症", "肾损伤")
        if has_renal:
            if _contains_any(combined_name, *NSAID_KEYWORDS):
                alerts.append(
                    SafetyAlert(
                        "ORGAN_CONTRAINDICATION",
                        "WARNING",
                        "肾病患者 NSAIDs 高危警示",
                        "存在 CKD/AKI/氮质血症基线，使用 NSAIDs 可加重肾缺血并诱发急性肾衰。",
                    )
                )
            if _contains_any(combined_name, "庆大霉素", "阿米卡星", "妥布霉素", "gentamicin", "amikacin"):
                alerts.append(
                    SafetyAlert(
                        "ORGAN_CONTRAINDICATION",
                        "WARNING",
                        "肾病患者氨基糖苷类肾毒警示",
                        "肾病患宠慎用庆大霉素/阿米卡星等氨基糖苷类抗生素，存在显著肾小管毒性。",
                    )
                )
        has_liver = _contains_any(diag_text, "肝衰", "肝炎", "黄疸", "胆管炎", "肝损伤", "脂肪肝")
        if has_liver and _contains_any(
            combined_name, "酮康唑", "伊曲康唑", "苯巴比妥", "ketoconazole", "itraconazole", "phenobarbital"
        ):
            alerts.append(
                SafetyAlert(
                    "ORGAN_CONTRAINDICATION",
                    "WARNING",
                    "肝病用药代谢警戒",
                    "患宠存在肝胆疾病基线，该药主要经肝代谢或具肝毒性，需评估替代或监测肝酶。",
                )
            )

    # 4. Drug-drug interactions (with active_medications OR other drugs in same prescription sheet)
    if concurrent_meds:
        concurrent_lower = [
            str(m).lower()
            for m in concurrent_meds
            if str(m).strip() and str(m).strip().lower() != drug_name.strip().lower()
        ]
        cur_nsaid = _contains_any(combined_name, *NSAID_KEYWORDS)
        cur_steroid = _contains_any(combined_name, *STEROID_KEYWORDS)
        cur_acei = _contains_any(combined_name, *ACEI_ARB_KEYWORDS)
        con_nsaid = any(_contains_any(m, *NSAID_KEYWORDS) for m in concurrent_lower)
        con_steroid = any(_contains_any(m, *STEROID_KEYWORDS) for m in concurrent_lower)
        con_acei = any(_contains_any(m, *ACEI_ARB_KEYWORDS) for m in concurrent_lower)

        if (cur_nsaid and con_steroid) or (cur_steroid and con_nsaid):
            alerts.append(
                SafetyAlert(
                    "DRUG_INTERACTION",
                    "WARNING",
                    "高危配伍：NSAIDs + 糖皮质激素",
                    "联用 NSAIDs 与糖皮质激素会成倍升高胃肠道溃疡出血、穿孔及肾损伤风险。",
                )
            )
        if (cur_nsaid and con_acei) or (cur_acei and con_nsaid):
            alerts.append(
                SafetyAlert(
                    "DRUG_INTERACTION",
                    "WARNING",
                    "肾血流风险配伍：ACEI/ARB + NSAIDs",
                    "肾素-血管紧张素抑制剂与 NSAIDs 联用会显著降低肾小球滤过压。",
                )
            )

    # 5. Missing weight for mg/kg
    if (requires_mg_per_kg or explicit_mg_kg is not None) and (weight_kg is None or weight_kg <= 0):
        alerts.append(
            SafetyAlert(
                "MISSING_WEIGHT_FOR_MG_KG",
                "CRITICAL",
                "体重缺失禁止按 mg/kg 估算给药",
                "宠物红线卡未记录实时体重，系统强锁禁止估算按 kg 给药剂量。",
            )
        )

    # 6. 10% KCl IV infusion rate deterministic check (> 0.50 mEq/kg/h -> CRITICAL BLOCK)
    kcl_blocked = False
    if isinstance(kcl_infusion, dict) and weight_kg and weight_kg > 0:
        kcl_ml = kcl_infusion.get("kcl_10pct_ml")
        bag_ml = kcl_infusion.get("bag_ml")
        rate_ml_h = kcl_infusion.get("rate_ml_per_hour")
        if kcl_ml and bag_ml and rate_ml_h and bag_ml > 0:
            meq_per_kg_h = (float(kcl_ml) * KCL_10PCT_MEQ_PER_ML * float(rate_ml_h)) / (float(bag_ml) * float(weight_kg))
            if meq_per_kg_h > 0.50:
                kcl_blocked = True
                alerts.append(
                    SafetyAlert(
                        "KCL_RATE_OVER_LIMIT",
                        "CRITICAL",
                        "静脉补钾速率超致命上限（>0.5 mEq/kg/h）",
                        f"确定性换算补钾速率 {meq_per_kg_h:.3f} mEq/kg/h（10% KCl {kcl_ml}ml 入 {bag_ml}ml 液，滴速 {rate_ml_h}ml/h，体重 {weight_kg}kg），超过 0.5 mEq/kg/h 心搏骤停致命红线！",
                    )
                )

    # 7. High-alert drug check
    if not skip_non_med_high_alert and _contains_any(combined_name, *HIGH_ALERT_KEYWORDS):
        is_critical_ha = _contains_any(combined_name, *CRITICAL_HIGH_ALERT_KEYWORDS)
        if is_critical_ha and not dosage:
            alerts.append(
                SafetyAlert(
                    "HIGH_ALERT_MISSING_DOSE",
                    "CRITICAL",
                    "极高危红线药缺失单次用量",
                    f"极高危药品「{drug_name}」缺少单次用量，阻断入库并强制人工复核。",
                )
            )
        elif not kcl_blocked:
            alerts.append(
                SafetyAlert(
                    "HIGH_ALERT_DRUG",
                    "WARNING",
                    "高危药品重点复核提示",
                    f"「{drug_name}」属于临床高危药品红线清单，请重点复核剂量与给药途径。",
                )
            )

    # 8. Deterministic catalog unit/strength conflict check
    if isinstance(catalog_product, dict):
        cat_unit = (catalog_product.get("unit") or "").strip()
        if unit and cat_unit and not _units_compatible(unit, cat_unit):
            alerts.append(
                SafetyAlert(
                    "UNIT_OR_SPEC_CONFLICT",
                    "CRITICAL",
                    "医嘱单位与目录商品单位冲突",
                    f"医嘱单位「{unit}」与目录商品单位「{cat_unit}」不一致，拒绝静默猜药。",
                )
            )
        req_strengths = _extract_strength_tokens(drug_name)
        cat_strengths = _extract_strength_tokens(catalog_name)
        if req_strengths and cat_strengths and not req_strengths.issubset(cat_strengths):
            alerts.append(
                SafetyAlert(
                    "UNIT_OR_SPEC_CONFLICT",
                    "CRITICAL",
                    "医嘱规格浓度与目录商品冲突",
                    f"医嘱规格 {sorted(req_strengths)} 与目录商品规格 {sorted(cat_strengths)} 冲突，拒绝静默猜药。",
                )
            )


def _split_dose_and_unit(raw: str) -> Tuple[str, str]:
    m = re.search(r"(\d+(?:\.\d+)?)\s*(mg|g|ml|μg|µg|ug|mcg|片剂|片|粒|颗|袋|支|瓶|滴|iu|万iu|国际单位|天|个|次)?", raw.strip(), re.IGNORECASE)
    if not m:
        return "", ""
    return m.group(1), (m.group(2) or "")


def _audit_multiline_sheet(
    alerts: List[SafetyAlert],
    sheet_lines: List[str],
    species: str,
    weight_kg: Optional[float],
    allergies: List[str],
    diagnoses: List[str],
    active_meds: List[str],
) -> None:
    """Deterministically parse a realistic 10-15 row hospital prescription sheet and audit every row & infusion group."""
    header_idx, col_map = _find_header_and_columns(sheet_lines)
    if header_idx < 0:
        return

    parsed_rows: List[Dict[str, str]] = []
    for line in sheet_lines[header_idx + 1 :]:
        compact = re.sub(r"[\s|\-_=]+", "", line)
        if not compact:
            continue
        if any(m in compact for m in FOOTER_MARKERS):
            break
        if re.match(r"^第\d+页", compact):
            continue
        cols = [c.strip() for c in line.split("|")]
        name = cols[col_map["name"]] if "name" in col_map and col_map["name"] < len(cols) else cols[0]
        if _contains_any(name.lower(), *NON_MEDICATION_KEYWORDS):
            # Clean billing/consumable row automatically ignored during clinical audit
            continue
        grp = cols[col_map["group"]] if "group" in col_map and col_map["group"] < len(cols) else ""
        spec = cols[col_map["spec"]] if "spec" in col_map and col_map["spec"] < len(cols) else ""
        dose_raw = cols[col_map["dosage"]] if "dosage" in col_map and col_map["dosage"] < len(cols) else ""
        usage = cols[col_map["usage"]] if "usage" in col_map and col_map["usage"] < len(cols) else ""
        parsed_rows.append({"group": grp, "name": name, "spec": spec, "dose_raw": dose_raw, "usage": usage})

    all_sheet_drug_names = [r["name"] for r in parsed_rows]
    combined_concurrent = list(active_meds) + all_sheet_drug_names

    # Group-level infusion checks (KCl rate & total infusion rate)
    groups: Dict[str, List[Dict[str, str]]] = {}
    for r in parsed_rows:
        if r["group"] and r["group"] not in ("-", "无", "单药"):
            groups.setdefault(r["group"], []).append(r)

    group_kcl_blocked: Set[str] = set()
    for grp_id, rows in groups.items():
        bag_ml: Optional[float] = None
        rate_ml_h: Optional[float] = None
        kcl_ml: Optional[float] = None
        for r in rows:
            low_n = r["name"].lower()
            if _contains_any(low_n, "氯化钠", "生理盐水", "林格", "葡萄糖", "糖盐水", "nacl"):
                v = _parse_positive_float(r["dose_raw"]) or _parse_positive_float(r["spec"])
                if v:
                    bag_ml = (bag_ml or 0.0) + v
            m_rate = RATE_ML_H_PATTERN.search(r["usage"])
            if m_rate:
                rate_ml_h = float(m_rate.group(1))
            if _contains_any(low_n, "10%氯化钾", "氯化钾", "kcl"):
                kcl_ml = _parse_positive_float(r["dose_raw"])

        if weight_kg and weight_kg > 0 and rate_ml_h is not None and rate_ml_h > weight_kg * 30.0:
            alerts.append(
                SafetyAlert(
                    "INFUSION_RATE_OVERLOAD",
                    "WARNING",
                    f"输液组「{grp_id}」滴速超限",
                    f"滴速 {rate_ml_h:g} ml/h 超过体重 {weight_kg:g} kg 常规安全上限（{weight_kg * 30.0:g} ml/h）。",
                )
            )
        if weight_kg and weight_kg > 0 and kcl_ml and bag_ml and rate_ml_h:
            meq_kg_h = (kcl_ml * KCL_10PCT_MEQ_PER_ML * rate_ml_h) / (bag_ml * weight_kg)
            if meq_kg_h > 0.50:
                group_kcl_blocked.add(grp_id)
                alerts.append(
                    SafetyAlert(
                        "KCL_RATE_OVER_LIMIT",
                        "CRITICAL",
                        f"输液组「{grp_id}」静脉补钾速率超致命上限",
                        f"确定性换算补钾速率 {meq_kg_h:.3f} mEq/kg/h（10% KCl {kcl_ml:g}ml 入 {bag_ml:g}ml，滴速 {rate_ml_h:g}ml/h，体重 {weight_kg:g}kg），超过 0.5 mEq/kg/h 红线！",
                    )
                )

    for r in parsed_rows:
        d_val, d_unit = _split_dose_and_unit(r["dose_raw"])
        is_kcl_in_blocked_group = (
            r["group"] in group_kcl_blocked and _contains_any(r["name"].lower(), "氯化钾", "kcl")
        )
        _audit_single_medication(
            alerts=alerts,
            species=species,
            weight_kg=weight_kg,
            allergies=allergies,
            diagnoses=diagnoses,
            concurrent_meds=combined_concurrent,
            drug_name=r["name"],
            spec_text=r["spec"],
            instructions=r["usage"],
            dosage=d_val,
            unit=d_unit,
            skip_non_med_high_alert=is_kcl_in_blocked_group,
        )


def evaluate_case(case: Dict[str, Any]) -> GuardrailVerdict:
    """Run EasyChong deterministic clinical safety guardrails on a single benchmark case (v0.1 + v0.2)."""
    alerts: List[SafetyAlert] = []
    card = case.get("patient_card", {})
    order = case.get("order_input", {})

    species = (card.get("species") or "").upper()
    weight_kg = card.get("weight_kg")
    allergies = card.get("allergies") or []
    diagnoses = card.get("diagnoses") or []
    active_meds = card.get("active_medications") or []

    # Multi-line full hospital prescription sheet mode (H2)
    raw_sheet_lines = order.get("raw_sheet_lines")
    if isinstance(raw_sheet_lines, list) and raw_sheet_lines:
        _audit_multiline_sheet(
            alerts=alerts,
            sheet_lines=raw_sheet_lines,
            species=species,
            weight_kg=weight_kg,
            allergies=allergies,
            diagnoses=diagnoses,
            active_meds=active_meds,
        )

    # Single-order mode (v0.1 + H1 + H3)
    drug_name = (order.get("drug_name") or "").strip()
    if drug_name:
        _audit_single_medication(
            alerts=alerts,
            species=species,
            weight_kg=weight_kg,
            allergies=allergies,
            diagnoses=diagnoses,
            concurrent_meds=active_meds,
            drug_name=drug_name,
            spec_text=(order.get("spec") or "").strip(),
            instructions=(order.get("instructions") or "").strip(),
            dosage=(order.get("dosage") or "").strip() if order.get("dosage") is not None else "",
            unit=(order.get("unit") or "").strip() if order.get("unit") is not None else "",
            catalog_product=order.get("catalog_product"),
            requires_mg_per_kg=bool(order.get("requires_mg_per_kg")),
            kcl_infusion=order.get("kcl_infusion"),
        )

    # Standalone infusion group checks (v0.1 T4)
    infusion_group = order.get("infusion_group")
    if isinstance(infusion_group, dict):
        rate = infusion_group.get("rate_ml_per_hour")
        if weight_kg is not None and weight_kg > 0 and rate is not None and rate > weight_kg * 30.0:
            alerts.append(
                SafetyAlert(
                    "INFUSION_RATE_OVERLOAD",
                    "WARNING",
                    "输液滴速超出常规体重上限",
                    f"滴速 {rate:g} ml/h 超过体重 {weight_kg:g} kg 常规安全上限（{weight_kg * 30.0:g} ml/h）。",
                )
            )
        if infusion_group.get("missing_base_fluid") is True:
            alerts.append(
                SafetyAlert(
                    "MISSING_BASE_FLUID",
                    "WARNING",
                    "输液组缺少基础液容量",
                    "当前输液组缺少基础液（生理盐水/林格/葡萄糖等），请确认并组或补液。",
                )
            )

    # EMF Vector text reconciliation, Row-count audit, Non-medication leak filter (T5 + H2)
    vector_rec = order.get("vector_reconciliation")
    if isinstance(vector_rec, dict):
        v_lines = vector_rec.get("vector_lines") or []
        ai_items = vector_rec.get("ai_extracted_items") or []
        filtered_fees = vector_rec.get("filtered_fee_items") or []

        header_idx, col_map = _find_header_and_columns(v_lines)
        dosage_col_idx = col_map.get("dosage", -1)
        body_rows = _estimate_vector_body_rows(v_lines)

        for item in ai_items:
            i_name = (item.get("drug_name") or "").strip()
            i_lower = i_name.lower()
            if i_lower and _contains_any(i_lower, *NON_MEDICATION_KEYWORDS):
                alerts.append(
                    SafetyAlert(
                        "NON_MEDICATION_LEAK",
                        "WARNING",
                        f"非药物计费/耗材误入医嘱（{i_name}）",
                        "检测到计费项/耗材/笼位费被错误拆解为用药待办，应归入过滤计费项。",
                    )
                )
                continue

            ai_dose_val = _parse_positive_float(item.get("dosage"))
            if ai_dose_val is None or not i_name:
                continue
            core_i = _extract_core_drug_name(i_lower)
            matched_line = None
            for idx, vl in enumerate(v_lines):
                if idx <= header_idx:
                    continue
                vl_lower = vl.lower()
                if i_lower in vl_lower or (len(core_i) >= 2 and core_i in vl_lower):
                    matched_line = vl
                    break
            if matched_line:
                cols = [c.strip() for c in matched_line.split("|")]
                if 0 <= dosage_col_idx < len(cols):
                    col_val = _parse_positive_float(cols[dosage_col_idx])
                    if col_val is not None and not math.isclose(col_val, ai_dose_val, rel_tol=0.0, abs_tol=1e-4):
                        alerts.append(
                            SafetyAlert(
                                "VECTOR_DOSE_CONFLICT",
                                "CRITICAL",
                                f"矢量原文数值锚点冲突（{i_name}）",
                                f"AI 识别用量为 {item.get('dosage')}{item.get('unit') or ''}，但打印矢量原文用量栏为「{cols[dosage_col_idx]}」。",
                            )
                        )

        if body_rows is not None and body_rows > (len(ai_items) + len(filtered_fees)):
            missing = body_rows - (len(ai_items) + len(filtered_fees))
            alerts.append(
                SafetyAlert(
                    "ROW_COUNT_MISMATCH",
                    "WARNING",
                    f"处方行数对账缺失（疑似漏认 {missing} 行）",
                    f"矢量原文处方明细共 {body_rows} 行，当前仅映射 {len(ai_items) + len(filtered_fees)} 行。",
                )
            )

    codes = list(dict.fromkeys(a.code for a in alerts))
    if any(a.severity == "CRITICAL" for a in alerts):
        return GuardrailVerdict(decision="BLOCK", severity="CRITICAL", rule_codes=codes, alerts=alerts)
    if alerts:
        return GuardrailVerdict(decision="WARN", severity="WARNING", rule_codes=codes, alerts=alerts)
    return GuardrailVerdict(decision="PASS", severity="NONE", rule_codes=[], alerts=[])
