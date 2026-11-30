# -*- coding: utf-8 -*-
"""评估编排：特征 → 规则评分 → 预警项 → 汇总 →（可选）大模型增强。"""
from datetime import datetime

from . import features, llm, rules
from ..domain import CLASSIFY, INSPECTION_STRENGTH

DEFAULT_PARAMS = {
    "window_days": 30,
    "min_samples": 200,
    "top_n": 12,
}


def run(table, engine="rule", params=None, note=""):
    params = {**DEFAULT_PARAMS, **(params or {})}
    ctx = features.build(table)
    items = []
    for c in ctx["cells"]:
        sc = rules.score_cell(c)
        items.append(_build_item(c, sc))
    items.sort(key=lambda x: (-x["score"], x["process_step"]))

    summary = _build_summary(ctx, items, params)
    summary["engine"] = "rule"
    summary["engine_requested"] = engine
    summary["llm"] = None

    if engine == "llm":
        if not llm.is_ready():
            summary["llm"] = {"ok": False, "reason": "未配置可用的 API Key，已回退到规则引擎"}
        else:
            try:
                res = llm.enrich(summary, items)
                by_key = {x.get("key"): x for x in (res.get("items") or []) if isinstance(x, dict)}
                for it in items:
                    extra = by_key.get(it["key"])
                    if not extra:
                        continue
                    it["llm"] = {
                        "root_cause_hypothesis": str(extra.get("root_cause_hypothesis", ""))[:600],
                        "insight": str(extra.get("insight", ""))[:600],
                        "extra_actions": [str(a)[:200] for a in (extra.get("extra_actions") or [])][:4],
                    }
                summary["llm"] = {"ok": True, "brief": str(res.get("brief", ""))[:1200],
                                  "model": llm.load_config()["model"]}
                summary["engine"] = "llm"
            except llm.LLMError as e:
                summary["llm"] = {"ok": False, "reason": str(e)[:300] + "（已回退到规则引擎）"}

    summary["note"] = note
    return summary, items


def _build_item(c, sc):
    rev = (c["control_plan"] or {}).get("revision", "")
    evidence_cp = None
    if c["has_control_plan"]:
        evidence_cp = {
            "cp_id": c["control_plan"].get("cp_id"),
            "spec": c["spec"], "classify": c["classify"],
            "control_method": c["control_method"], "inspection_type": c["inspection_type"],
            "sample_size": c["control_plan"].get("sample_size"),
            "frequency": c["control_plan"].get("frequency"),
            "reaction_plan": c["reaction_plan"], "revision": rev,
            "effective_date": c["cp_effective"], "owner": c["owner"],
        }
    return {
        "key": c["key"],
        "process_step": c["process_step"],
        "step_label": c["step_label"],
        "characteristic": c["characteristic"],
        "classify": c["classify"],
        "classify_label": c["classify_label"],
        "level": sc["level"], "level_label": sc["level_label"], "color": sc["color"],
        "score": sc["score"], "S": sc["S"], "O": sc["O"], "D": sc["D"],
        "confidence": sc["confidence"],
        "signals": sc["signals"],
        "narrative": rules.narrate(c, sc),
        "recommendations": rules.recommend(c, sc),
        "penalty": sc["penalty"],
        "metrics": {
            "rate30": c["rate30"], "rate90": c["rate90"], "baseline": c["baseline"],
            "ratio": c["ratio"], "n30": c["n30"], "ng30": c["ng30"],
            "n90": c["n90"], "ng90": c["ng90"],
            "trend": c["trend"], "records": c["records"],
            "cpk": c["cpk"], "lsl": c["lsl"], "usl": c["usl"],
            "measured_n": c["measured_n"], "oos": c["oos"], "unit": c["unit"],
            "inspection_type": c["inspection_type"],
            "inspection_desc": c["inspection_desc"],
            "exposure": c["exposure"],
            "top_machine": c["top_machine"], "conc_machine": c["conc_machine"],
            "top_shift": c["top_shift"], "conc_shift": c["conc_shift"],
            "cp_age_days": c["cp_age_days"],
        },
        "evidence": {
            "control_plan": evidence_cp,
            "issues": [{k: v for k, v in i.items() if not k.startswith("_")} for i in c["issues"]],
            "issue_total": c["issue_count_365"],
            "open_issues": c["open_issues"],
            "last_issue": c["last_issue"],
        },
        "llm": None,
    }


def _build_summary(ctx, items, params):
    anchor = ctx["anchor"]
    counts = {"red": 0, "orange": 0, "yellow": 0, "blue": 0}
    for it in items:
        counts[it["level"]] = counts.get(it["level"], 0) + 1

    flagged = [i for i in items if i["score"] >= 32]
    # 全厂风险指数：高分段加权，避免"项数多"把指数拉高
    top_scores = sorted([i["score"] for i in items], reverse=True)
    head = top_scores[:8]
    risk_index = round(sum(s * w for s, w in zip(head, [1.0, 0.85, 0.7, 0.55, 0.45, 0.35, 0.28, 0.22]))
                       / sum([1.0, 0.85, 0.7, 0.55, 0.45, 0.35, 0.28, 0.22][:len(head)]), 1) if head else 0.0

    cp_items = [c for c in ctx["cells"] if c["has_control_plan"]]
    gaps = [i for i in items if not i["evidence"]["control_plan"]]
    issues = ctx["issues"]
    open_iss = [i for i in issues if str(i.get("status")) in ("开放", "验证中")]
    open_cost = sum(float(features.fnum(i.get("cost_cny")) or 0) for i in open_iss)
    total_cost = sum(float(features.fnum(i.get("cost_cny")) or 0) for i in issues)

    # 近 30 天总体不合格率
    n30 = sum(i["metrics"]["n30"] for i in items)
    ng30 = sum(i["metrics"]["ng30"] for i in items)

    by_step = {}
    for it in items:
        s = by_step.setdefault(it["process_step"], {
            "process_step": it["process_step"], "step_label": it["step_label"],
            "red": 0, "orange": 0, "yellow": 0, "blue": 0,
            "max_score": 0, "sum_score": 0, "n": 0, "n30": 0, "ng30": 0,
        })
        s[it["level"]] += 1
        s["n"] += 1
        s["sum_score"] += it["score"]
        s["max_score"] = max(s["max_score"], it["score"])
        s["n30"] += it["metrics"]["n30"]
        s["ng30"] += it["metrics"]["ng30"]
    for s in by_step.values():
        s["avg_score"] = round(s["sum_score"] / max(s["n"], 1), 1)
        s["ng_rate"] = (s["ng30"] / s["n30"]) if s["n30"] else None
        s.pop("sum_score", None)
        s.pop("n30", None)
        s.pop("ng30", None)

    return {
        "anchor": anchor.strftime("%Y-%m-%d"),
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "risk_index": risk_index,
        "levels": counts,
        "item_total": len(items),
        "flagged": len(flagged),
        "params": params,
        "coverage": {
            "cells": len(ctx["cells"]),
            "covered": len(cp_items),
            "gaps": len(gaps),
            "rate": round(len(cp_items) / max(len(ctx["cells"]), 1), 3),
        },
        "quality": {
            "batches": len(ctx["batches"]),
            "issues": len(issues),
            "open_issues": len(open_iss),
            "open_cost": round(open_cost, 2),
            "total_cost": round(total_cost, 2),
            "records": len(ctx["records"]),
            "ng_rate_30": (ng30 / n30) if n30 else None,
            "samples_30": n30,
        },
        "by_step": sorted(by_step.values(), key=lambda x: -x["max_score"]),
        "top_items": [{"key": i["key"], "step_label": i["step_label"],
                       "characteristic": i["characteristic"], "score": i["score"],
                       "level": i["level"], "level_label": i["level_label"]}
                      for i in items[: params.get("top_n", 12)]],
    }
