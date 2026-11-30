# -*- coding: utf-8 -*-
"""特征层：把四张原始表聚合成可评分的分析单元。

分析单元（cell）的定义是 (工序, 控制特性)。选择这个粒度是因为：
  * 控制计划本身就是按"工序 × 特性"组织的，天然对齐；
  * 质量问题能通过缺陷代码映射到特性；
  * 检测记录也带特性字段。
三者能在这个粒度上对齐，风险才讲得清"哪道工序的哪个特性出了什么事"。

所有统计窗口都以数据中最新日期为锚点（而不是"今天"），这样导入任何历史数据
都能得到一致的结论。
"""
import math
from collections import defaultdict
from datetime import datetime, timedelta

from ..domain import (CLASSIFY, DEFECT_CHAR, DEFECTS, DEFECTS as _D, INSPECTION_STRENGTH,
                     MEASURABLE, PROCESS_STEPS, STEP_DESC, STEP_LABEL, STEP_ORDER)

EPS = 1e-9


def parse_dt(s):
    if not s:
        return None
    s = str(s).strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%Y/%m/%d %H:%M", "%Y/%m/%d"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(s)
    except ValueError:
        return None


def fnum(x):
    if x is None or x == "":
        return None
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def clamp(x, lo, hi):
    return max(lo, min(hi, x))


def _log_rank(v, lo, hi):
    """把 (0, ∞) 上的比率压到 0..1，对数尺度，避免大数淹没小数。"""
    v = max(v, lo * 0.5)
    if hi <= lo:
        return 0.0
    return clamp((math.log10(v) - math.log10(lo)) / (math.log10(hi) - math.log10(lo)), 0.0, 1.0)


def _linreg_slope(xs, ys):
    n = len(xs)
    if n < 3:
        return 0.0
    mx = sum(xs) / n
    my = sum(ys) / n
    den = sum((x - mx) ** 2 for x in xs)
    if den < EPS:
        return 0.0
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den


def cpk_of(values, lsl, usl):
    """过程能力指数。样本不足或标准差为 0 时返回 None / 999。"""
    vals = [v for v in values if v is not None]
    n = len(vals)
    if n < 8 or lsl is None or usl is None:
        return None
    mean = sum(vals) / n
    var = sum((v - mean) ** 2 for v in vals) / (n - 1)
    sd = math.sqrt(max(var, 0.0))
    if sd < 1e-9:
        return 999.0
    cpu = (usl - mean) / (3 * sd)
    cpl = (mean - lsl) / (3 * sd)
    return round(min(cpu, cpl), 3)


def build(table, anchor=None):
    """table: {kind: rows} -> 分析上下文 dict"""
    batches = table.get("batches", [])
    cps = table.get("control_plan", [])
    issues = table.get("quality_issues", [])
    recs = table.get("inspection_records", [])

    bmap = {}
    for b in batches:
        bmap[str(b.get("batch_id", "")).strip()] = b

    # ---- 日期解析 + 锚点
    bdate = {}
    for bid, b in bmap.items():
        d = parse_dt(b.get("start_time")) or parse_dt(b.get("end_time"))
        bdate[bid] = d
    dates = [d for d in bdate.values() if d]
    for r in recs:
        d = parse_dt(r.get("inspect_time"))
        if d:
            dates.append(d)
    for i in issues:
        d = parse_dt(i.get("found_date"))
        if d:
            dates.append(d)
    if anchor:
        anchor_dt = parse_dt(anchor) or datetime.now()
    else:
        anchor_dt = max(dates) if dates else datetime.now()
    W30 = anchor_dt - timedelta(days=30)
    W90 = anchor_dt - timedelta(days=90)
    W180 = anchor_dt - timedelta(days=180)

    # ---- 控制计划索引
    cp_index = {}
    for cp in cps:
        key = (str(cp.get("process_step", "")).strip(), str(cp.get("characteristic", "")).strip())
        cp_index[key] = cp

    # ---- 质量问题映射到特性
    issue_by_cell = defaultdict(list)
    issue_by_defect = defaultdict(list)
    for it in issues:
        step = str(it.get("process_step", "")).strip()
        code = str(it.get("defect_code", "")).strip()
        char = str(it.get("characteristic", "")).strip() or DEFECT_CHAR.get(code, "")
        d = parse_dt(it.get("found_date"))
        rec = {
            "issue_id": it.get("issue_id"), "found_date": it.get("found_date"), "_d": d,
            "process_step": step, "defect_code": code,
            "defect_name": DEFECTS.get(code, {}).get("name", it.get("defect_desc", "")),
            "severity": int(fnum(it.get("severity")) or DEFECTS.get(code, {}).get("severity", 5)),
            "status": it.get("status", ""), "recurrence": int(fnum(it.get("recurrence")) or 0),
            "qty_affected": int(fnum(it.get("qty_affected")) or 0),
            "batch_id": it.get("batch_id"), "root_cause": it.get("root_cause", ""),
            "corrective_action": it.get("corrective_action", ""),
            "containment": it.get("containment", ""),
            "cost_cny": fnum(it.get("cost_cny")) or 0.0,
            "owner": it.get("owner", ""),
        }
        issue_by_cell[(step, char)].append(rec)
        issue_by_defect[code].append(rec)

    # ---- 检测记录索引
    rec_by_cell = defaultdict(list)
    for r in recs:
        step = str(r.get("process_step", "")).strip()
        char = str(r.get("characteristic", "")).strip()
        d = parse_dt(r.get("inspect_time"))
        n = int(fnum(r.get("sample_size")) or 1)
        ng = int(fnum(r.get("defect_qty")) or 0)
        mv = fnum(r.get("measured_value"))
        rec_by_cell[(step, char)].append({
            "record_id": r.get("record_id"), "batch_id": r.get("batch_id"), "_d": d,
            "inspection_type": r.get("inspection_type", ""), "n": max(n, 1), "ng": max(ng, 0),
            "mv": mv, "lsl": fnum(r.get("lsl")), "usl": fnum(r.get("usl")),
            "result": r.get("result", ""), "inspector": r.get("inspector", ""),
        })

    # ---- 单元集合：控制计划 ∪ 检测 ∪ 问题 ∪ 已知缺口
    cells = set(cp_index.keys()) | set(rec_by_cell.keys()) | set(issue_by_cell.keys())
    # 只有问题、没有控制计划也没检测的单元也要进来（这就是覆盖缺口）
    for (step, char) in list(issue_by_cell.keys()):
        if char:
            cells.add((step, char))

    out_cells = []
    for (step, char) in sorted(cells, key=lambda k: (STEP_ORDER.get(k[0], 99), k[1])):
        if not step or not char:
            continue
        cp = cp_index.get((step, char))
        rs = sorted(rec_by_cell.get((step, char), []), key=lambda x: x["_d"] or datetime.min)
        iss = sorted(issue_by_cell.get((step, char), []), key=lambda x: x["_d"] or datetime.min)

        # --- 检测统计
        r30 = [r for r in rs if r["_d"] and r["_d"] >= W30]
        r90 = [r for r in rs if r["_d"] and r["_d"] >= W90]
        r180 = [r for r in rs if r["_d"] and r["_d"] >= W180]
        n30 = sum(r["n"] for r in r30)
        ng30 = sum(r["ng"] for r in r30)
        n90 = sum(r["n"] for r in r90)
        ng90 = sum(r["ng"] for r in r90)
        n_before = sum(r["n"] for r in r180 if not (r["_d"] and r["_d"] >= W30))
        ng_before = sum(r["ng"] for r in r180 if not (r["_d"] and r["_d"] >= W30))

        rate30 = ng30 / n30 if n30 else None
        rate90 = ng90 / n90 if n90 else None
        rate_before = ng_before / n_before if n_before else None
        baseline = rate_before if rate_before is not None else rate90

        # 趋势：近 90 天按记录时间回归不合格率
        trend = 0.0
        if len(r90) >= 3:
            xs = [((r["_d"] - W90).total_seconds() / 86400.0) for r in r90 if r["_d"]]
            ys = [(r["ng"] / r["n"]) if r["n"] else 0.0 for r in r90 if r["_d"]]
            if len(xs) >= 3:
                trend = _linreg_slope(xs, ys) * 30.0  # 换算成「每 30 天变化量」

        # --- 实测能力
        mvs = [r["mv"] for r in rs if r["mv"] is not None]
        lsl = next((r["lsl"] for r in rs if r["lsl"] is not None), None)
        usl = next((r["usl"] for r in rs if r["usl"] is not None), None)
        cpk = cpk_of(mvs[-120:], lsl, usl)
        oos = sum(1 for v in mvs if lsl is not None and usl is not None and not (lsl <= v <= usl))

        # --- 问题统计
        i90 = [x for x in iss if x["_d"] and x["_d"] >= W90]
        i365 = [x for x in iss if x["_d"] and (anchor_dt - x["_d"]).days <= 365]
        open_iss = [x for x in iss if str(x["status"]) in ("开放", "验证中")]
        open_age = max([(anchor_dt - x["_d"]).days for x in open_iss if x["_d"]] or [0])
        max_sev = max([x["severity"] for x in i365] or [0])
        rec_max = max([x["recurrence"] for x in i365] or [0])
        last_issue = max([x["_d"] for x in iss if x["_d"]] or [None], key=lambda z: z or datetime.min)
        codes = [x["defect_code"] for x in i365]
        key_code = max(set(codes), key=codes.count) if codes else ""

        # --- 缺陷聚集度（近 90 天不合格集中在某台设备/某个班次的比例）
        def concentration(field):
            agg = defaultdict(int)
            for r in r90:
                if r["ng"] > 0:
                    b = bmap.get(str(r.get("batch_id", "")).strip(), {})
                    agg[str(b.get(field, "?"))] += r["ng"]
            tot = sum(agg.values())
            if tot < 3 or not agg:
                return None, "?"
            k = max(agg, key=agg.get)
            return round(agg[k] / tot, 3), k

        conc_machine, top_machine = concentration("machine")
        conc_shift, top_shift = concentration("shift")

        # --- 工艺暴露量（近 30 天经过该工序的卡片数）
        exposure = 0
        for b in batches:
            d = bdate.get(str(b.get("batch_id", "")).strip())
            if d and d >= W30:
                exposure += int(fnum(b.get("quantity")) or 0)

        cls = str((cp or {}).get("classify", "")).strip().upper() or ("CC" if _is_security_cell(iss) else "N")
        cls = cls if cls in CLASSIFY else "N"
        insp = str((cp or {}).get("inspection_type", "")).strip()
        if not insp and rs:
            insp = rs[-1]["inspection_type"]
        insp = insp if insp in INSPECTION_STRENGTH else ("抽检" if rs else "")

        out_cells.append({
            "key": f"{step}|{char}",
            "process_step": step,
            "step_label": STEP_LABEL.get(step, step),
            "step_desc": STEP_DESC.get(step, ""),
            "characteristic": char,
            "classify": cls,
            "classify_label": CLASSIFY[cls]["label"],
            "control_plan": cp,
            "has_control_plan": bool(cp),
            "inspection_type": insp,
            "inspection_desc": INSPECTION_STRENGTH.get(insp, {}).get("desc", ""),
            "spec": (cp or {}).get("spec", ""),
            "control_method": (cp or {}).get("control_method", ""),
            "reaction_plan": (cp or {}).get("reaction_plan", ""),
            "cp_revision": (cp or {}).get("revision", ""),
            "cp_effective": (cp or {}).get("effective_date", ""),
            "cp_age_days": _age_days((cp or {}).get("effective_date"), anchor_dt),
            "owner": (cp or {}).get("owner", ""),

            "n30": n30, "ng30": ng30, "rate30": rate30,
            "n90": n90, "ng90": ng90, "rate90": rate90,
            "rate_before": rate_before,
            "baseline": baseline,
            "baseline_zero": bool(baseline is not None and baseline == 0 and ng30 > 0),
            "ratio": (rate30 / baseline) if (rate30 is not None and baseline) else None,
            "trend": round(trend, 5),
            "records": len(rs),

            "has_measurement": lsl is not None and usl is not None,
            "measured_n": len(mvs), "lsl": lsl, "usl": usl,
            "cpk": cpk, "oos": oos,
            "unit": MEASURABLE.get(char, ("", lsl, usl))[0],

            "issue_count_90": len(i90), "issue_count_365": len(i365),
            "open_issues": len(open_iss), "open_age": open_age,
            "max_severity": max_sev, "max_recurrence": rec_max,
            "last_issue": last_issue.strftime("%Y-%m-%d") if last_issue else None,
            "key_defect": key_code,
            "key_defect_name": DEFECTS.get(key_code, {}).get("name", ""),
            "issues": i365[:12],
            "exposure": exposure,
            "conc_machine": conc_machine, "top_machine": top_machine,
            "conc_shift": conc_shift, "top_shift": top_shift,
        })

    ctx = {
        "anchor": anchor_dt,
        "cells": out_cells,
        "batches": batches,
        "bmap": bmap,
        "bdate": bdate,
        "issues": issues,
        "records": recs,
        "control_plan": cps,
        "cp_index": cp_index,
        "issue_by_defect": issue_by_defect,
        "used_versions": None,
    }
    return ctx


def _is_security_cell(iss):
    return any(DEFECTS.get(x["defect_code"], {}).get("security") for x in iss)


def _age_days(s, anchor_dt):
    d = parse_dt(s)
    if not d:
        return None
    return (anchor_dt - d).days
