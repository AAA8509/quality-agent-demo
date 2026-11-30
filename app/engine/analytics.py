# -*- coding: utf-8 -*-
"""仪表盘分析：把原始表切成看板需要的形状。

这里全部是"事实统计"，不含风险判断——风险判断只在 assess 里做，
避免看板和预警口径打架。
"""
from collections import defaultdict
from datetime import timedelta

from . import features
from ..domain import DEFECTS, PROCESS_STEPS, STEP_LABEL, STEP_ORDER


def overview(table):
    ctx = features.build(table)
    anchor = ctx["anchor"]
    batches = ctx["batches"]
    recs = ctx["records"]
    issues = ctx["issues"]
    bmap = ctx["bmap"]
    bdate = ctx["bdate"]

    # ---- 日趋势：近 90 天
    W90 = anchor - timedelta(days=90)
    daily = defaultdict(lambda: [0, 0])
    for r in recs:
        d = features.parse_dt(r.get("inspect_time"))
        if not d or d < W90:
            continue
        key = d.strftime("%Y-%m-%d")
        daily[key][0] += int(features.fnum(r.get("sample_size")) or 1)
        daily[key][1] += int(features.fnum(r.get("defect_qty")) or 0)
    series = []
    for day in sorted(daily):
        n, ng = daily[day]
        series.append({"date": day, "samples": n, "ng": ng,
                       "rate": (ng / n) if n else 0.0})

    # ---- 工序 Pareto（近 90 天不合格数）
    pareto = defaultdict(int)
    for r in recs:
        d = features.parse_dt(r.get("inspect_time"))
        if d and d >= W90:
            pareto[str(r.get("process_step", ""))] += int(features.fnum(r.get("defect_qty")) or 0)
    pareto_list = [{"process_step": k, "step_label": STEP_LABEL.get(k, k), "ng": v}
                   for k, v in pareto.items() if v > 0]
    pareto_list.sort(key=lambda x: -x["ng"])
    tot = sum(x["ng"] for x in pareto_list) or 1
    acc = 0
    for x in pareto_list:
        acc += x["ng"]
        x["share"] = round(x["ng"] / tot, 4)
        x["cum"] = round(acc / tot, 4)

    # ---- 设备对比
    machines = defaultdict(lambda: {"samples": 0, "ng": 0, "batches": 0, "issues": 0, "cards": 0})
    for b in batches:
        m = str(b.get("machine", "?"))
        machines[m]["batches"] += 1
        machines[m]["cards"] += int(features.fnum(b.get("quantity")) or 0)
    for r in recs:
        d = features.parse_dt(r.get("inspect_time"))
        if not d or d < W90:
            continue
        b = bmap.get(str(r.get("batch_id", "")).strip(), {})
        m = str(b.get("machine", "?"))
        machines[m]["samples"] += int(features.fnum(r.get("sample_size")) or 1)
        machines[m]["ng"] += int(features.fnum(r.get("defect_qty")) or 0)
    for it in issues:
        d = features.parse_dt(it.get("found_date"))
        if d and d >= W90:
            b = bmap.get(str(it.get("batch_id", "")).strip(), {})
            machines[str(b.get("machine", "?"))]["issues"] += 1
    machine_list = []
    for m, v in machines.items():
        v = dict(v)
        v["machine"] = m
        v["rate"] = (v["ng"] / v["samples"]) if v["samples"] else 0.0
        machine_list.append(v)
    machine_list.sort(key=lambda x: -x["rate"])

    # ---- 缺陷 Pareto（全年，按数量与质量成本）
    dcount = defaultdict(lambda: [0, 0, 0.0])
    for it in issues:
        code = str(it.get("defect_code", ""))
        row = dcount[code]
        row[0] += 1
        row[1] += int(features.fnum(it.get("qty_affected")) or 0)
        row[2] += float(features.fnum(it.get("cost_cny")) or 0)
    defect_list = []
    for code, (cnt, qty, cost) in dcount.items():
        defect_list.append({
            "defect_code": code,
            "name": DEFECTS.get(code, {}).get("name", code),
            "security": bool(DEFECTS.get(code, {}).get("security")),
            "count": cnt, "qty": qty, "cost": round(cost, 2),
        })
    defect_list.sort(key=lambda x: (-x["cost"], -x["count"]))

    # ---- 开放问题账龄
    open_iss = []
    for it in issues:
        if str(it.get("status")) not in ("开放", "验证中"):
            continue
        d = features.parse_dt(it.get("found_date"))
        age = (anchor - d).days if d else 0
        open_iss.append({
            "issue_id": it.get("issue_id"), "found_date": it.get("found_date"),
            "age": age, "process_step": it.get("process_step"),
            "step_label": STEP_LABEL.get(str(it.get("process_step", "")), it.get("process_step")),
            "defect_code": it.get("defect_code"),
            "defect_name": DEFECTS.get(str(it.get("defect_code", "")), {}).get("name", ""),
            "severity": it.get("severity"), "status": it.get("status"),
            "qty_affected": it.get("qty_affected"),
            "cost": features.fnum(it.get("cost_cny")) or 0.0,
            "owner": it.get("owner"),
        })
    open_iss.sort(key=lambda x: -x["age"])
    buckets = [{"label": "≤30 天", "count": 0}, {"label": "31-60 天", "count": 0},
               {"label": "61-90 天", "count": 0}, {"label": ">90 天", "count": 0}]
    for x in open_iss:
        a = x["age"]
        buckets[0 if a <= 30 else 1 if a <= 60 else 2 if a <= 90 else 3]["count"] += 1

    # ---- 工序控制覆盖
    step_cov = []
    for code, label, desc in PROCESS_STEPS:
        cps = [c for c in ctx["control_plan"] if str(c.get("process_step")) == code]
        iss = [i for i in issues if str(i.get("process_step")) == code]
        step_cov.append({
            "process_step": code, "step_label": label, "step_desc": desc,
            "cp_count": len(cps),
            "issue_count": len(iss),
            "open_count": len([i for i in iss if str(i.get("status")) in ("开放", "验证中")]),
            "covered": len([c for c in cps if str(c.get("characteristic") or "").strip()]),
        })

    totals = {
        "batches": len(batches),
        "cards": sum(int(features.fnum(b.get("quantity")) or 0) for b in batches),
        "issues": len(issues),
        "open_issues": len(open_iss),
        "records": len(recs),
        "machines": len(machine_list),
    }
    n90 = sum(x["samples"] for x in machine_list)
    ng90 = sum(x["ng"] for x in machine_list)
    totals["ng_rate_90"] = (ng90 / n90) if n90 else 0.0

    return {
        "anchor": anchor.strftime("%Y-%m-%d"),
        "totals": totals,
        "series": series,
        "pareto": pareto_list,
        "machines": machine_list,
        "defects": defect_list,
        "open_issues": open_iss,
        "aging": buckets,
        "step_coverage": step_cov,
    }
