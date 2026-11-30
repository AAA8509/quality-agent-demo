# -*- coding: utf-8 -*-
"""风险规则与评分。

模型刻意做成「信号（可解释） → S/O/D → 风险分」三段式：
  * 每个信号都有明确的中文说明和触发条件，审计时能逐条解释；
  * S（严重度）来自缺陷目录 / 历史最大严重度 / 特性等级下限；
  * O（发生度）来自不合格率水平、相对基线的倍数、复发、开放问题、变更与悬置；
  * D（探测度）来自检验方式强度，再叠加控制计划覆盖缺口与反应计划缺失。
最终风险分 = 100 × (0.45·S' + 0.40·O' + 0.15·D') + 结构性缺口惩罚。

这不是通用 FMEA，而是针对"卡片个人化"这种强数据完整性场景调过的口径：
发生度高但探测能力强，风险不会归零——因为在个人化场景里，即使 100% 剔除，
2% 的芯片认证失败率本身已经意味着设备或密钥体系出了问题。
"""
from ..domain import CLASSIFY, DEFECTS, INSPECTION_STRENGTH, actions_for
from .features import clamp, _log_rank

# 信号字典（代码, 中文名, 说明）—— 前端图例与审计报告共用
SIGNALS = {
    "SPEC_VIOLATION":  ("超出规范水平", "近 30 天不合格率已越过规范允许的通过率阈值"),
    "ZERO_BASELINE":   ("基线为零后破零", "此前半年零不合格，近 30 天开始出现不合格"),
    "RATE_SPIKE":      ("不合格率激增", "近 30 天不合格率达到历史基线的 3 倍以上"),
    "RATE_UP":         ("不合格率上偏", "近 30 天不合格率高于历史基线 1.5 倍以上"),
    "TREND_UP":        ("趋势恶化", "近 90 天不合格率呈上升回归趋势"),
    "COVERAGE_GAP":    ("控制计划覆盖缺口", "该特性有历史问题或检测记录，但控制计划中没有对应控制项"),
    "NO_REACTION_PLAN":("缺少反应计划", "控制计划有控制项但未定义异常时的反应计划"),
    "DETECTION_WEAK":  ("探测能力不足", "关键/重要特性仅用首件、巡检或抽检，存在漏检空间"),
    "CPK_CRITICAL":    ("过程能力严重不足", "CPK < 1.00，过程已无法稳定满足公差"),
    "CPK_LOW":         ("过程能力不足", "CPK 在 1.00 ~ 1.33 之间，低于行业常规门槛"),
    "OOS_PRESENT":     ("存在超差实测", "检验记录中有实测值超出规范限"),
    "RECURRENCE":      ("问题复发", "同一缺陷模式在年内已复发 2 次及以上"),
    "OPEN_STALE":      ("问题悬置", "关联质量问题处于开放状态超过 60 天未闭环"),
    "SECURITY_DEFECT": ("资金/数据安全类", "该缺陷可能导致账户资金或持卡人数据受损"),
    "MACHINE_CONCENTRATION": ("设备/班次聚集", "近 90 天不合格集中在一台设备或一个班次"),
    "CHANGE_RISK":     ("变更后新发缺陷", "控制计划近期改版，且改版后出现该缺陷"),
    "HIGH_SEVERITY":   ("历史高严重度", "年内出现过严重度 ≥ 9 的质量问题"),
    "STALE_CONTROL":   ("控制计划陈旧", "控制计划生效已超过 365 天未评审"),
    "THIN_EVIDENCE":   ("证据不足", "样本量或记录数偏少，结论置信度低"),
}

# 风险等级
LEVELS = [
    ("red", "高风险", 70, "#f0432f"),
    ("orange", "中风险", 52, "#f09a2f"),
    ("yellow", "低风险", 32, "#d9b53c"),
    ("blue", "观察", 0, "#4a97d8"),
]


def level_of(score):
    for code, label, th, color in LEVELS:
        if score >= th:
            return code, label, color
    return "blue", "观察", "#4a97d8"


# ---------------------------------------------------------------- 信号检测
def detect_signals(c):
    sig = []
    cp = c["control_plan"]
    insp = c["inspection_type"]
    rank = INSPECTION_STRENGTH.get(insp, {}).get("rank", 5)

    # --- 控制计划结构
    if not c["has_control_plan"]:
        sig.append(("COVERAGE_GAP", 1.0,
                    "该特性在控制计划中没有控制项" +
                    (f"，但年内已有 {c['issue_count_365']} 起问题" if c["issue_count_365"] else "")))
    if cp and not str(c["reaction_plan"] or "").strip():
        sig.append(("NO_REACTION_PLAN", 1.0, "控制计划中反应计划为空"))
    if c["classify"] in ("CC", "SC") and rank >= 3:
        sig.append(("DETECTION_WEAK", 1.0,
                    f"{c['classify_label']}仅采用「{insp or '未定义'}」检验"))
    if c["cp_age_days"] is not None and c["cp_age_days"] > 365:
        sig.append(("STALE_CONTROL", 0.6, f"控制计划生效于 {c['cp_effective']}，已 {c['cp_age_days']} 天"))

    # --- 发生度
    ratio = c["ratio"]
    if c.get("baseline_zero"):
        sig.append(("ZERO_BASELINE", 1.0,
                    f"此前半年零不合格，近 30 天出现 {c['ng30']} 例（{c['rate30']*100:.2f}%）"))
    elif c["rate30"] is not None and c["n30"] >= 30 and ratio and ratio >= 3:
        sig.append(("RATE_SPIKE", 1.0, f"近 30 天不合格率 {c['rate30']*100:.2f}%，为基线 {ratio:.1f} 倍"))
    elif c["rate30"] is not None and c["n30"] >= 30 and ratio and ratio >= 1.5:
        sig.append(("RATE_UP", 0.8, f"近 30 天不合格率 {c['rate30']*100:.2f}%，基线 {c['baseline']*100:.2f}%"))
    if c["trend"] > 0 and c["rate30"] is not None and c["rate30"] > 0:
        sig.append(("TREND_UP", 0.6, f"近 90 天每 30 天不合格率上升约 {c['trend']*100:.2f} 个百分点"))
    allowed = _allowed_rate(c.get("spec", ""), c["classify"])
    if (allowed is not None and c["rate30"] is not None and c["n30"] >= 30
            and c["rate30"] > allowed and c["ng30"] >= 3):
        sig.append(("SPEC_VIOLATION", 1.0,
                    f"不合格率 {c['rate30']*100:.2f}% 已超出规范允许的 {allowed*100:.2f}%"))

    # --- 能力
    cpk = c["cpk"]
    if cpk is not None:
        if cpk < 1.0:
            sig.append(("CPK_CRITICAL", 1.0, f"CPK = {cpk:.2f} < 1.00"))
        elif cpk < 1.33:
            sig.append(("CPK_LOW", 1.0, f"CPK = {cpk:.2f} < 1.33"))
    if c["oos"] > 0:
        sig.append(("OOS_PRESENT", 0.6, f"有 {c['oos']} 个实测值超出规范限"))

    # --- 历史与状态
    if c["max_recurrence"] >= 2:
        sig.append(("RECURRENCE", 0.9, f"同缺陷模式年内复发 {c['max_recurrence']} 次"))
    if c["open_age"] > 60:
        sig.append(("OPEN_STALE", 0.8, f"关联问题开放已 {c['open_age']} 天"))
    if c["max_severity"] >= 9:
        sig.append(("HIGH_SEVERITY", 0.7, f"年内最高严重度 {c['max_severity']}"))
    if DEFECTS.get(c["key_defect"], {}).get("security"):
        sig.append(("SECURITY_DEFECT", 0.8, f"主缺陷 {c['key_defect']} {c['key_defect_name']} 属资金/数据安全类"))

    # --- 聚集与变更
    if c["conc_machine"] is not None and c["conc_machine"] >= 0.6:
        sig.append(("MACHINE_CONCENTRATION", 1.0,
                    f"近 90 天 {c['conc_machine']*100:.0f}% 不合格集中在 {c['top_machine']}"))
    if c["cp_age_days"] is not None and c["cp_age_days"] <= 60:
        after = [i for i in c["issues"] if i["_d"] and _after(i["found_date"], c["cp_effective"])]
        if after and c["issue_count_90"] > 0:
            sig.append(("CHANGE_RISK", 1.0,
                        f"控制计划 {c['cp_revision']} 于 {c['cp_effective']} 改版，改版后出现 {len(after)} 起问题"))

    if c["n30"] < 300 and c["records"] < 4:
        sig.append(("THIN_EVIDENCE", 1.0, f"近 30 天样本仅 {c['n30']}，历史记录 {c['records']} 条"))

    return sig


def _after(found, effective):
    try:
        return str(found) >= str(effective)
    except Exception:
        return False


def _allowed_rate(spec, cls):
    """从规范文本里解析允许的不合格率，例如「一次认证通过率 ≥ 99.5%」。"""
    import re
    s = str(spec or "")
    m = re.search(r"(?:≥|>=)\s*(\d+(?:\.\d+)?)\s*%", s)
    if m:
        try:
            return max(0.0, 1 - float(m.group(1)) / 100.0)
        except ValueError:
            pass
    m = re.search(r"(?:≤|<=)\s*(\d+(?:\.\d+)?)\s*%", s)   # 直接给不合格率上限
    if m:
        try:
            return float(m.group(1)) / 100.0
        except ValueError:
            pass
    if "100%" in s:
        return 0.0
    return None


# ---------------------------------------------------------------- 评分
def score_cell(c):
    sig = detect_signals(c)
    codes = {s[0] for s in sig}
    cp = c["control_plan"]
    insp = c["inspection_type"]

    # ---- S 严重度
    sev_catalog = DEFECTS.get(c["key_defect"], {}).get("severity", 0)
    S = max(sev_catalog, c["max_severity"], CLASSIFY[c["classify"]]["severity_floor"])
    S = clamp(S, 1, 10)

    # ---- O 发生度
    # 卡片产线很多特性只有首件/抽检，样本天然很小。若因为样本小就忽略已出现的不合格，
    # 会漏掉"首批就出问题"这种最危险的情况，所以这里对小样本做降级而非忽略。
    if c["n30"] and c["n30"] >= 30:
        r = c["rate30"]
    elif c["n90"] and c["n90"] >= 100:
        r = c["rate90"]
    elif c["ng30"] > 0:
        r = c["rate30"]
    else:
        r = None
    occ_abs = _log_rank(r, 0.0008, 0.05) if r else 0.0
    occ_ratio = 1.0 if c.get("baseline_zero") else clamp(((c["ratio"] or 1) - 1) / 3.0, 0, 1)
    rec_norm = clamp(c["max_recurrence"] / 3.0, 0, 1)
    issue_norm = clamp(c["issue_count_90"] / 3.0, 0, 1)
    change_norm = 1.0 if "CHANGE_RISK" in codes else 0.0
    stale_norm = 1.0 if "OPEN_STALE" in codes else 0.0
    o_idx = (0.36 * occ_abs + 0.26 * occ_ratio + 0.12 * rec_norm
             + 0.12 * issue_norm + 0.07 * change_norm + 0.07 * stale_norm)
    O = clamp(1 + 9 * o_idx, 1, 10)

    # ---- D 探测度
    base_d = INSPECTION_STRENGTH.get(insp, {}).get("detect", 7)
    D = float(base_d)
    if not c["has_control_plan"]:
        D += 2.0
    if cp and not str(c["reaction_plan"] or "").strip():
        D += 1.5
    if c["classify"] in ("CC", "SC") and not c["has_measurement"]:
        D += 1.0
    if insp == "在线100%":
        D -= 1.0
    D = clamp(D, 1, 10)

    # ---- 合成
    score = 100.0 * (0.45 * (S - 1) / 9 + 0.40 * (O - 1) / 9 + 0.15 * (D - 1) / 9)

    # ---- 结构性缺口惩罚：这些是"制度层"的问题，不该被统计数字稀释
    penalty = 0.0
    if not c["has_control_plan"] and c["issue_count_365"] > 0 and c["max_severity"] >= 8:
        penalty += 8.0
    if cp and not str(c["reaction_plan"] or "").strip() and c["max_severity"] >= 7:
        penalty += 4.0
    if "RATE_SPIKE" in codes:
        penalty += 5.0
    if "SPEC_VIOLATION" in codes:
        penalty += 4.0
    # 过程能力是独立维度，不进 S/O/D，直接进惩罚项，避免被特性等级掩盖
    if c["cpk"] is not None:
        if c["cpk"] < 1.0:
            penalty += 10.0
        elif c["cpk"] < 1.33:
            penalty += 4.0
    score = clamp(score + penalty, 0, 100)

    # ---- 置信度
    conf = 0.34
    conf += 0.34 * clamp(c["n30"] / 4000.0, 0, 1)
    conf += 0.12 * clamp(c["records"] / 12.0, 0, 1)
    conf += 0.08 if c["has_control_plan"] else 0.0
    conf += 0.07 if c["has_measurement"] else 0.0
    conf += 0.05 if c["issue_count_365"] else 0.0
    if "THIN_EVIDENCE" in codes:
        conf = min(conf, 0.5)
    conf = round(clamp(conf, 0.25, 0.97), 2)

    level, level_label, color = level_of(score)
    return {
        "S": round(S, 1), "O": round(O, 2), "D": round(D, 1),
        "score": round(score, 1),
        "level": level, "level_label": level_label, "color": color,
        "confidence": conf,
        "signals": [{"code": s[0], "name": SIGNALS[s[0]][0], "desc": s[1],
                     "detail": s[2], "weight": _signal_weight(s[0], s[1])} for s in sig],
        "penalty": round(penalty, 1),
    }


def _signal_weight(code, strength):
    base = {
        "SPEC_VIOLATION": 18, "RATE_SPIKE": 16, "COVERAGE_GAP": 18, "DETECTION_WEAK": 14,
        "CPK_CRITICAL": 15, "CPK_LOW": 10, "MACHINE_CONCENTRATION": 12, "SECURITY_DEFECT": 12,
        "OPEN_STALE": 10, "RECURRENCE": 9, "RATE_UP": 8, "CHANGE_RISK": 10, "ZERO_BASELINE": 14,
        "NO_REACTION_PLAN": 9, "HIGH_SEVERITY": 8, "OOS_PRESENT": 7, "TREND_UP": 6,
        "STALE_CONTROL": 4, "THIN_EVIDENCE": 0,
    }.get(code, 5)
    return round(base * strength, 1)


# ---------------------------------------------------------------- 叙述生成
def narrate(c, sc):
    """用规则拼出「为什么预警」的因果链。不依赖大模型，保证离线可用、可复现。"""
    parts = []
    if c["rate30"] is not None and c["n30"] >= 30:
        base = c["baseline"]
        if c.get("baseline_zero"):
            parts.append(f"近 30 天「{c['characteristic']}」出现 {c['ng30']} 例不合格"
                         f"（{c['rate30']*100:.2f}%），而此前半年该项记录为零。")
        elif base and c["rate30"]:
            parts.append(f"近 30 天「{c['characteristic']}」不合格率 {c['rate30']*100:.2f}%，"
                         f"是历史基线 {base*100:.2f}% 的 {c['rate30']/base:.1f} 倍。")
        else:
            parts.append(f"近 30 天「{c['characteristic']}」不合格率 {c['rate30']*100:.2f}%。")
    elif c["issue_count_365"]:
        parts.append(f"近一年该特性发生 {c['issue_count_365']} 起质量问题"
                     f"（最高严重度 {c['max_severity']}），但当前缺少足够的检验数据支撑结论。")
    else:
        parts.append("该特性当前无显著异常检测数据。")

    # 抽样覆盖：卡片产线常见"一天做几万张，只抽三张首件"
    if c["exposure"] and c["n30"]:
        cover = c["n30"] / c["exposure"]
        if cover < 0.01:
            parts.append(f"同期该工序流入约 {c['exposure']:,} 张卡片，而这一特性 30 天只检验了 "
                         f"{c['n30']:,} 张（约 {cover*100:.2f}%），抽样本身撑不起这个结论的可信度。")

    if c["conc_machine"] and c["conc_machine"] >= 0.6:
        parts.append(f"不合格明显集中在 {c['top_machine']}（占 {c['conc_machine']*100:.0f}%），"
                     f"更像设备或参数问题而非随机波动。")
    if c["cpk"] is not None:
        tag = "低于 1.33 的常规门槛" if c["cpk"] < 1.33 else "处于可接受区间"
        parts.append(f"过程能力 CPK = {c['cpk']:.2f}，{tag}。")
    if not c["has_control_plan"]:
        parts.append(f"更关键的是，控制计划中不存在「{c['characteristic']}」这一控制项，"
                     f"该风险目前没有任何预防性控制。")
    elif not str(c["reaction_plan"] or "").strip():
        parts.append("控制计划定义了控制方法，但反应计划为空，异常发生时没有既定的止损动作。")
    if c["classify"] in ("CC", "SC") and INSPECTION_STRENGTH.get(c["inspection_type"], {}).get("rank", 5) >= 3:
        parts.append(f"而该特性被定义为{c['classify_label']}，现仅以「{c['inspection_type']}」方式检验，"
                     f"探测能力与特性等级不匹配。")
    if c["open_age"] > 60:
        parts.append(f"关联问题已开放 {c['open_age']} 天仍未闭环，纠正措施有效性存疑。")
    return "".join(parts)


def recommend(c, sc):
    acts = []
    if not c["has_control_plan"]:
        acts.append(f"立即在控制计划中新增「{c['characteristic']}」控制项，明确控制方法、样本量与反应计划")
    if c["control_plan"] and not str(c["reaction_plan"] or "").strip():
        acts.append("补全该控制项的反应计划（隔离范围、通知对象、止损动作）")
    if c["classify"] in ("CC", "SC") and INSPECTION_STRENGTH.get(c["inspection_type"], {}).get("rank", 5) >= 3:
        acts.append(f"将检验方式由「{c['inspection_type']}」升级为「在线100%」或「首件+终检」")
    if c["cpk"] is not None and c["cpk"] < 1.33:
        acts.append("对过程参数做 DOE 或调整中心值，将 CPK 提升至 1.33 以上并复评")
    if c["conc_machine"] and c["conc_machine"] >= 0.6:
        acts.append(f"对 {c['top_machine']} 做专项设备点检与参数复核，其余设备做对照验证")
    if c["open_age"] > 60:
        acts.append("重新评审未闭环问题，确认纠正措施是否真正消除了根因")
    # 补该缺陷类型的通用动作
    for a in actions_for(c["key_defect"]):
        if a not in acts:
            acts.append(a)
    return acts[:6]
