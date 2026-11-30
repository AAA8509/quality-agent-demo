# -*- coding: utf-8 -*-
"""审计回溯：两份评估快照的差异对比。

这是"可审计"的核心能力——不是简单看最新结果，而是回答：
  * 相比上次评估，哪些风险升级了、哪些被消掉了？
  * 分数变化是因为数据变了，还是因为控制计划改了？
  * 每条变化能不能追到具体记录？
"""
LEVEL_RANK = {"blue": 0, "yellow": 1, "orange": 2, "red": 3}


def compare(a, b):
    ia = {it["key"]: it for it in a.get("items", [])}
    ib = {it["key"]: it for it in b.get("items", [])}
    added, removed, changes = [], [], []

    for key, it in ib.items():
        if key not in ia:
            added.append(_brief(it))
    for key, it in ia.items():
        if key not in ib:
            removed.append(_brief(it))

    for key in set(ia) & set(ib):
        x, y = ia[key], ib[key]
        delta = round(y["score"] - x["score"], 1)
        la, lb = x["level"], y["level"]
        level_up = LEVEL_RANK[lb] > LEVEL_RANK[la]
        level_down = LEVEL_RANK[lb] < LEVEL_RANK[la]
        sa = {s["code"] for s in x.get("signals", [])}
        sb = {s["code"] for s in y.get("signals", [])}
        sig_add = sorted(sb - sa)
        sig_del = sorted(sa - sb)
        if abs(delta) < 0.1 and not level_up and not level_down and not sig_add and not sig_del:
            continue
        changes.append({
            **_brief(y),
            "score_a": x["score"], "score_b": y["score"], "delta": delta,
            "level_a": la, "level_a_label": x["level_label"],
            "level_b": lb, "level_b_label": y["level_label"],
            "level_up": level_up, "level_down": level_down,
            "signals_added": _sig_names(sig_add, y),
            "signals_removed": _sig_names(sig_del, x),
            "direction": "up" if delta > 0 else ("down" if delta < 0 else "flat"),
        })

    changes.sort(key=lambda c: (-abs(c["delta"]), -LEVEL_RANK[c["level_b"]]))
    up = [c for c in changes if c["delta"] > 0.05]
    down = [c for c in changes if c["delta"] < -0.05]

    return {
        "a": _meta(a),
        "b": _meta(b),
        "dataset_changes": _dataset_changes(a, b),
        "summary_delta": _summary_delta(a, b),
        "added": added,
        "removed": removed,
        "upgraded": up,
        "downgraded": down,
        "changes": changes,
        "counts": {
            "added": len(added), "removed": len(removed),
            "upgraded": len(up), "downgraded": len(down),
            "changed": len(changes), "unchanged": len(set(ia) & set(ib)) - len(changes),
            "level_up": len([c for c in changes if c["level_up"]]),
            "level_down": len([c for c in changes if c["level_down"]]),
        },
    }


def _brief(it):
    return {
        "key": it["key"], "process_step": it["process_step"], "step_label": it["step_label"],
        "characteristic": it["characteristic"], "score": it.get("score"),
        "level": it.get("level"), "level_label": it.get("level_label"),
        "classify": it.get("classify"), "classify_label": it.get("classify_label"),
    }


def _sig_names(codes, it):
    lut = {s["code"]: s["name"] for s in it.get("signals", [])}
    return [lut.get(c, c) for c in codes]


def _meta(a):
    return {
        "id": a["id"], "created_at": a["created_at"], "engine": a["engine"],
        "note": a.get("note", ""), "output_hash": a["output_hash"][:16],
        "risk_index": a["summary"]["risk_index"], "levels": a["summary"]["levels"],
        "dataset_versions": a["dataset_versions"], "params": a["params"],
    }


def _dataset_changes(a, b):
    out = []
    va, vb = a["dataset_versions"], b["dataset_versions"]
    from ..domain import DATASETS
    for kind in sorted(set(va) | set(vb)):
        x, y = va.get(kind), vb.get(kind)
        if x != y:
            out.append({"kind": kind, "label": DATASETS.get(kind, {}).get("label", kind),
                        "from": x, "to": y})
    pa, pb = a.get("params") or {}, b.get("params") or {}
    if pa != pb:
        out.append({"kind": "params", "label": "评估参数", "from": pa, "to": pb})
    if a["engine"] != b["engine"]:
        out.append({"kind": "engine", "label": "评估引擎", "from": a["engine"], "to": b["engine"]})
    return out


def _summary_delta(a, b):
    sa, sb = a["summary"], b["summary"]
    la, lb = sa["levels"], sb["levels"]
    return {
        "risk_index": {"a": sa["risk_index"], "b": sb["risk_index"],
                       "delta": round(sb["risk_index"] - sa["risk_index"], 1)},
        "levels": {k: {"a": la.get(k, 0), "b": lb.get(k, 0), "delta": lb.get(k, 0) - la.get(k, 0)}
                   for k in ("red", "orange", "yellow", "blue")},
        "coverage": {"a": sa["coverage"]["rate"], "b": sb["coverage"]["rate"],
                     "delta": round(sb["coverage"]["rate"] - sa["coverage"]["rate"], 3)},
        "open_issues": {"a": sa["quality"]["open_issues"], "b": sb["quality"]["open_issues"]},
        "ng_rate_30": {"a": sa["quality"]["ng_rate_30"], "b": sb["quality"]["ng_rate_30"]},
    }
