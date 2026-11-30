# -*- coding: utf-8 -*-
"""审计报告导出（Markdown）。审计场景里，结论必须能落成一份可签字的文件。"""
from datetime import datetime

LV = {"red": "🔴 高", "orange": "🟠 中", "yellow": "🟡 低", "blue": "🔵 观察"}


def _pct(x, digits=2):
    return "—" if x is None else f"{x*100:.{digits}f}%"


def assessment_md(a):
    s = a["summary"]
    L = []
    L.append(f"# 质量风险预警清单 · 评估 #{a['id']}")
    L.append("")
    L.append(f"- 生成时间：{a['created_at']}")
    L.append(f"- 数据截止：{s['anchor']}")
    L.append(f"- 评估引擎：{a['engine']}"
             + ("（规则引擎）" if a["engine"] == "rule" else "（大模型增强）"))
    L.append(f"- 数据版本：{', '.join(f'{k}@v{v}' for k, v in a['dataset_versions'].items())}")
    L.append(f"- 输入指纹：`{a['input_hash'][:24]}`　输出指纹：`{a['output_hash'][:24]}`")
    L.append(f"- 全厂风险指数：**{s['risk_index']}** / 100")
    L.append("")
    L.append("## 一、风险分布")
    L.append("")
    L.append("| 等级 | 项数 |")
    L.append("|---|---|")
    for k in ("red", "orange", "yellow", "blue"):
        L.append(f"| {LV[k]} | {s['levels'].get(k, 0)} |")
    L.append("")
    q = s["quality"]
    L.append(f"- 生产批次 {q['batches']} 个，检测记录 {q['records']} 条，历史质量问题 {q['issues']} 起"
             f"（开放 {q['open_issues']} 起，涉及质量成本 ¥{q['open_cost']:,.0f}）")
    L.append(f"- 近 30 天总体不合格率 {_pct(q['ng_rate_30'], 3)}（样本 {q['samples_30']:,}）")
    L.append(f"- 控制计划覆盖率 {_pct(s['coverage']['rate'], 1)}，"
             f"共 {s['coverage']['cells']} 个工序×特性单元，其中 {s['coverage']['gaps']} 个无控制项")
    L.append("")
    if s.get("llm") and s["llm"].get("ok"):
        L.append("## 二、管理层摘要（大模型）")
        L.append("")
        L.append(s["llm"].get("brief", ""))
        L.append("")

    L.append("## 三、预警清单")
    L.append("")
    L.append("| # | 等级 | 风险分 | 工序 | 控制特性 | S | O | D | 置信度 | 主要驱动 |")
    L.append("|---|---|---|---|---|---|---|---|---|---|")
    for i, it in enumerate(a["items"], 1):
        if it["score"] < 32:
            continue
        drv = "；".join(x["name"] for x in it["signals"][:3])
        L.append(f"| {i} | {LV[it['level']]} | {it['score']} | {it['step_label']} | "
                 f"{it['characteristic']} | {it['S']} | {it['O']} | {it['D']} | "
                 f"{it['confidence']} | {drv} |")
    L.append("")

    L.append("## 四、高风险项详情")
    L.append("")
    for it in a["items"]:
        if it["score"] < 52:
            continue
        L.append(f"### {LV[it['level']]}　{it['step_label']} · {it['characteristic']}")
        L.append("")
        L.append(f"- 风险分 **{it['score']}**（S={it['S']} 发生度 O={it['O']} 探测度 D={it['D']}）"
                 f"，置信度 {it['confidence']}")
        L.append(f"- 特性等级：{it['classify_label']}")
        m = it["metrics"]
        L.append(f"- 近 30 天不合格率 {_pct(m['rate30'], 3)}，基线 {_pct(m['baseline'], 3)}"
                 f"（{m['n30']:,} 样本）")
        if m["cpk"] is not None:
            L.append(f"- 过程能力 CPK = {m['cpk']}")
        L.append("")
        L.append(f"**判断依据**：{it['narrative']}")
        L.append("")
        if it["signals"]:
            L.append("| 信号 | 说明 |")
            L.append("|---|---|")
            for sg in it["signals"]:
                L.append(f"| {sg['name']} | {sg['detail']} |")
            L.append("")
        cp = it["evidence"]["control_plan"]
        if cp:
            L.append("**现行控制**："
                     f"{cp['cp_id']} / {cp['control_method']} / 检验方式 {cp['inspection_type']} / "
                     f"样本 {cp['sample_size']} / 频率 {cp['frequency']} / 版本 {cp['revision']}")
            L.append("")
            L.append(f"**反应计划**：{cp['reaction_plan'] or '（空）'}")
        else:
            L.append("**现行控制**：控制计划中无该控制项（覆盖缺口）")
        L.append("")
        if it["evidence"]["issues"]:
            L.append("**关联历史问题**：")
            L.append("")
            L.append("| 问题编号 | 发现日期 | 缺陷 | 严重度 | 状态 | 复发 |")
            L.append("|---|---|---|---|---|---|")
            for x in it["evidence"]["issues"]:
                L.append(f"| {x['issue_id']} | {x['found_date']} | {x['defect_name']} | "
                         f"{x['severity']} | {x['status']} | {x['recurrence']} |")
            L.append("")
        if it.get("llm"):
            L.append(f"**根因假设（大模型）**：{it['llm'].get('root_cause_hypothesis', '')}")
            L.append("")
        L.append("**建议措施**：")
        L.append("")
        for n, r in enumerate(it["recommendations"], 1):
            L.append(f"{n}. {r}")
        for r in (it.get("llm") or {}).get("extra_actions", []):
            L.append(f"- {r}（大模型补充）")
        L.append("")
    L.append("---")
    L.append("")
    L.append("> 本报告由质量智能体自动生成。风险分由规则引擎计算，同一数据版本 + 同一参数必然得到同一结果；")
    L.append("> 大模型仅补充根因假设与措施建议，不参与打分。")
    return "\n".join(L)


def diff_md(d):
    a, b = d["a"], d["b"]
    L = [f"# 审计回溯报告：评估 #{a['id']} → #{b['id']}", ""]
    L.append(f"- 基线评估：#{a['id']}，{a['created_at']}，引擎 {a['engine']}，风险指数 {a['risk_index']}")
    L.append(f"- 对比评估：#{b['id']}，{b['created_at']}，引擎 {b['engine']}，风险指数 {b['risk_index']}")
    L.append(f"- 差异 {d['summary_delta']['risk_index']['delta']:+.1f} 分")
    L.append("")
    if d["dataset_changes"]:
        L.append("## 一、数据与参数变化")
        L.append("")
        L.append("| 对象 | 前 | 后 |")
        L.append("|---|---|---|")
        for c in d["dataset_changes"]:
            L.append(f"| {c['label']} | {c['from']} | {c['to']} |")
        L.append("")
    L.append("## 二、等级变化")
    L.append("")
    L.append("| 等级 | 前 | 后 | 变化 |")
    L.append("|---|---|---|---|")
    for k, v in d["summary_delta"]["levels"].items():
        L.append(f"| {LV[k]} | {v['a']} | {v['b']} | {v['delta']:+d} |")
    L.append("")
    L.append("## 三、风险升级项")
    L.append("")
    if d["upgraded"]:
        L.append("| 工序 | 控制特性 | 前 | 后 | 变化 | 等级 | 新增信号 |")
        L.append("|---|---|---|---|---|---|---|")
        for c in d["upgraded"]:
            L.append(f"| {c['step_label']} | {c['characteristic']} | {c['score_a']} | {c['score_b']} | "
                     f"{c['delta']:+.1f} | {c['level_a_label']}→{c['level_b_label']} | "
                     f"{'、'.join(c['signals_added']) or '—'} |")
    else:
        L.append("无。")
    L.append("")
    L.append("## 四、风险下降项")
    L.append("")
    if d["downgraded"]:
        L.append("| 工序 | 控制特性 | 前 | 后 | 变化 | 等级 | 消除信号 |")
        L.append("|---|---|---|---|---|---|---|")
        for c in d["downgraded"]:
            L.append(f"| {c['step_label']} | {c['characteristic']} | {c['score_a']} | {c['score_b']} | "
                     f"{c['delta']:+.1f} | {c['level_a_label']}→{c['level_b_label']} | "
                     f"{'、'.join(c['signals_removed']) or '—'} |")
    else:
        L.append("无。")
    L.append("")
    if d["added"]:
        L.append("## 五、新增风险项")
        L.append("")
        for c in d["added"]:
            L.append(f"- {c['step_label']} · {c['characteristic']}：{c['score']}（{c['level_label']}）")
        L.append("")
    if d["removed"]:
        L.append("## 六、已消除风险项")
        L.append("")
        for c in d["removed"]:
            L.append(f"- {c['step_label']} · {c['characteristic']}：原 {c['score']}（{c['level_label']}）")
        L.append("")
    L.append("---")
    L.append("")
    L.append(f"> 本报告由质量智能体自动生成于 {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}。")
    return "\n".join(L)
