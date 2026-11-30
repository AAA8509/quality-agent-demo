# -*- coding: utf-8 -*-
"""三类报告：年度汇总 / 相似问题方案 / 单事件报告。

报告同时产出 Markdown（可下载、可归档）和 HTML（前端直接渲染）。
所有结论都由数据推出来，缺证据的地方明确写"缺"，不编。
"""
import html
import re
from collections import Counter, defaultdict

from . import kb

LV = {"外部": "外部", "内部": "内部", "客户": "客户", "外部+内部": "内外部", "未标注": "未标注"}


def pct(a, b):
    return "—" if not b else f"{a / b * 100:.1f}%"


# ---------------------------------------------------------------- md -> html
def md_to_html(md):
    lines = md.split("\n")
    out, i = [], 0
    in_table = in_list = False

    def close():
        nonlocal in_table, in_list
        if in_table:
            out.append("</tbody></table>")
            in_table = False
        if in_list:
            out.append("</ul>")
            in_list = False

    def inline(s):
        s = html.escape(s)
        s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
        s = re.sub(r"`(.+?)`", r"<code>\1</code>", s)
        return s

    while i < len(lines):
        line = lines[i]
        s = line.strip()
        if not s:
            close()
            i += 1
            continue
        if s.startswith("|") and i + 1 < len(lines) and re.match(r"^\|[\s:\-|]+\|$", lines[i + 1].strip()):
            close()
            cells = [c.strip() for c in s.strip("|").split("|")]
            out.append("<table class='kbt'><thead><tr>" +
                       "".join(f"<th>{inline(c)}</th>" for c in cells) + "</tr></thead><tbody>")
            in_table = True
            i += 2
            while i < len(lines) and lines[i].strip().startswith("|"):
                row = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                out.append("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in row) + "</tr>")
                i += 1
            close()
            continue
        if s in ("---", "***", "___"):
            close()
            out.append("<hr/>")
            i += 1
            continue
        m = re.match(r"^(#{1,4})\s+(.*)$", s)
        if m:
            close()
            lv = len(m.group(1))
            out.append(f"<h{lv + 1}>{inline(m.group(2))}</h{lv + 1}>")
            i += 1
            continue
        if s.startswith(("- ", "* ")):
            if not in_list:
                out.append("<ul>")
                in_list = True
            out.append(f"<li>{inline(s[2:])}</li>")
            i += 1
            continue
        if s.startswith(">"):
            close()
            out.append(f"<blockquote>{inline(s[1:].strip())}</blockquote>")
            i += 1
            continue
        close()
        out.append(f"<p>{inline(s)}</p>")
        i += 1
    close()
    return "".join(out)


def _pack(md, title):
    return {"markdown": md, "html": md_to_html(md), "title": title}


# ---------------------------------------------------------------- 年度汇总
def annual(year):
    c = kb.conn()
    rows = [dict(r) for r in c.execute("SELECT * FROM kb_events WHERE y = ?", (year,)).fetchall()]
    if not rows:
        return _pack(f"# {year} 年质量问题汇总\n\n该年度暂无记录。", f"{year} 年度汇总")

    total = len(rows)
    orders = len({r["order_no"] for r in rows if r["order_no"]})
    customers = Counter(r["customer"] for r in rows if r["customer"] and r["customer"] != "/")
    months = Counter(r["m"] for r in rows if r["m"])
    cats = Counter(r["category_group"] for r in rows)
    stations = Counter(r["station"] for r in rows)
    sides = Counter(LV.get(r["side"], r["side"]) for r in rows)
    tagcnt = Counter()
    for r in rows:
        for t in (r["tags"] or "").split(","):
            pass
    import json as _json
    for r in rows:
        for t in _json.loads(r["tags"] or "[]"):
            tagcnt[t] += 1
    measure_n = sum(1 for r in rows if len((r["measure"] or "").strip()) > 1)
    owner_n = sum(1 for r in rows if (r["owner"] or "").strip() not in ("", "/", "\\", "None"))
    verif_n = sum(1 for r in rows if (r["verifier"] or "").strip() not in ("", "/", "\\", "None"))
    qty_n = sum(r["qty_defect"] or 0 for r in rows
                if r["qty_kind"] in ("数字", "多值合计"))
    qty_bad = sum(1 for r in rows if r["qty_kind"] in ("整单（疑似误填）", "超出订单量"))

    prev = c.execute("SELECT COUNT(*) FROM kb_events WHERE y = ?", (year - 1,)).fetchone()[0]

    ext = sides.get("外部", 0) + sides.get("客户", 0)
    scrap = tagcnt.get("报废", 0)
    release = tagcnt.get("放行", 0)
    ext_cats = Counter(r["category_group"] for r in rows if r["side"] in ("外部", "客户"))

    md = []
    md.append(f"# {year} 年质量问题汇总与分析")
    md.append("")
    md.append(f"> 数据来源：车间生产异常问题记录表。本年度共 **{total}** 条异常记录。")
    md.append("")
    md.append("## 一、总体情况")
    md.append("")
    md.append("| 指标 | 数值 |")
    md.append("|---|---|")
    md.append(f"| 异常记录数 | {total} |")
    if prev:
        md.append(f"| 上一年度 | {prev}（同比 {(total - prev) / prev * 100:+.0f}%） |")
    md.append(f"| 涉及订单 | {orders} |")
    md.append(f"| 涉及发卡行 | {len(customers)} |")
    if qty_n:
        md.append(f"| 已量化不良数量 | {qty_n:,.0f} 张 |")
    if qty_bad:
        md.append(f"| 数量存疑记录 | {qty_bad}（不良数量≥订单量，已从合计中剔除） |")
    md.append(f"| 记录到改善措施 | {measure_n}（{pct(measure_n, total)}） |")
    md.append(f"| 记录到责任人 | {owner_n}（{pct(owner_n, total)}） |")
    md.append("")

    md.append("## 二、问题来源")
    md.append("")
    md.append("| 来源 | 条数 | 占比 |")
    md.append("|---|---|---|")
    for k, v in sides.most_common():
        md.append(f"| {k} | {v} | {pct(v, total)} |")
    md.append("")
    md.append(f"外部（含客户）共 **{ext}** 条，占 **{pct(ext, total)}**。")
    md.append("")

    md.append("## 三、问题分类")
    md.append("")
    md.append("| 类别 | 条数 | 占比 |")
    md.append("|---|---|---|")
    for k, v in cats.most_common(10):
        md.append(f"| {k} | {v} | {pct(v, total)} |")
    md.append("")

    md.append("## 四、发生工位")
    md.append("")
    md.append("| 工位 | 条数 | 占比 |")
    md.append("|---|---|---|")
    for k, v in stations.most_common(10):
        md.append(f"| {k} | {v} | {pct(v, total)} |")
    md.append("")

    md.append("## 五、处置结果")
    md.append("")
    md.append("| 处置动作 | 条数 | 占比 |")
    md.append("|---|---|---|")
    for k, v in tagcnt.most_common():
        md.append(f"| {k} | {v} | {pct(v, total)} |")
    md.append("")
    md.append("> 一条记录可能同时包含多个动作（例如「反馈」与「报废」），故占比之和可超过 100%。")
    md.append("")

    md.append("## 六、月度分布")
    md.append("")
    md.append("| 月份 | 条数 |")
    md.append("|---|---|")
    for m in sorted(months):
        md.append(f"| {m} 月 | {months[m]} |")
    md.append("")

    md.append("## 七、发卡行分布（Top 10）")
    md.append("")
    md.append("| 发卡行 | 条数 |")
    md.append("|---|---|")
    for k, v in customers.most_common(10):
        md.append(f"| {k} | {v} |")
    md.append("")

    md.append("## 八、结论")
    md.append("")
    for line in _annual_findings(total, prev, sides, cats, stations, tagcnt, measure_n, ext_cats):
        md.append(f"- {line}")
    md.append("")
    md.append("---")
    md.append("")
    md.append("> 本报告由质量智能体基于异常登记表自动生成。数字来自原始记录，结论按固定规则推导，可复核。")
    return _pack("\n".join(md), f"{year} 年度汇总")


def _annual_findings(total, prev, sides, cats, stations, tagcnt, measure_n, ext_cats=None):
    out = []
    ext = sides.get("外部", 0) + sides.get("客户", 0)
    if ext / max(total, 1) > 0.6:
        src = (ext_cats or cats).most_common(1)
        top_cat = src[0] if src else ("—", 0)
        out.append(f"**外部问题占主导**：{ext} 条（{pct(ext, total)}）。"
                   f"这意味着改善重心在供应商与来料端，而不是车间内部操作。"
                   f"其中「{top_cat[0]}」{top_cat[1]} 条，是最值得切入的口子。")
    if tagcnt.get("报废"):
        ratio = total / max(tagcnt["报废"], 1)
        out.append(f"**报废率高**：{tagcnt['报废']} 条（{pct(tagcnt['报废'], total)}）最终报废，"
                   f"平均每 {ratio:.1f} 起异常就有 1 起造成实物损失。")
    if tagcnt.get("放行"):
        out.append(f"**放行比例不低**：{tagcnt['放行']} 条（{pct(tagcnt['放行'], total)}）经确认后放行。"
                   f"建议复核放行标准是否统一，避免形成「习惯性放行」。")
    if measure_n / max(total, 1) < 0.3:
        out.append(f"**闭环证据缺失**：仅 {measure_n} 条（{pct(measure_n, total)}）记录了改善措施。"
                   f"当前记录能说明「发生了什么、怎么处置」，但无法证明「是否根治」，"
                   f"这是知识沉淀最大的缺口。")
    if prev:
        d = (total - prev) / prev
        if d < -0.1:
            out.append(f"**总量下降**：同比 {d*100:+.0f}%，异常上报量在收敛。")
        elif d > 0.1:
            out.append(f"**总量上升**：同比 {d*100:+.0f}%，需确认是问题变多还是上报更充分。")
    top_st = stations.most_common(1)
    if top_st and top_st[0][1] / max(total, 1) > 0.15:
        out.append(f"**工位集中**：「{top_st[0][0]}」一个工位就占 {pct(top_st[0][1], total)}，"
                   f"优先做该工位的专项改善，投入产出最高。")
    return out


# ---------------------------------------------------------------- 相似问题方案
def solution(query=None, event_id=None, limit=12):
    if event_id:
        got = kb.get_event(event_id)
        if not got:
            return _pack("# 未找到该事件", "相似问题")
        ev = got["event"]
        query = ev["symptom"]
        head = f"# 问题方案参考：{ev['symptom'][:40]}"
        sub = f"> 来源事件 #{ev['id']}（{ev['d'] or '日期不详'} · {ev['station']} · {ev['category_group']}）"
    else:
        query = (query or "").strip()
        head = f"# 问题方案参考：{query[:40]}"
        sub = f"> 检索式：**{query}**"

    hits = kb.search(query=query, limit=limit * 3)
    # 同一事件只留最相关的一条
    seen, picks = set(), []
    for h in hits:
        eid = h["event"]["id"]
        if eid in seen:
            continue
        seen.add(eid)
        picks.append(h)
        if len(picks) >= limit:
            break

    total_hits = len(picks)
    tagcnt = Counter()
    cases = []
    for h in picks:
        ev = h["event"]
        tags = _tags(ev)
        for t in tags:
            tagcnt[t] += 1
        cases.append(ev)

    with_measure = [e for e in cases if len((e.get("measure") or "").strip()) > 1]

    md = [head, "", sub, ""]
    md.append("## 一、检索结果")
    md.append("")
    if not total_hits:
        md.append("没有找到相似的历史记录。建议换个说法（例如只输入核心现象词），或补充同义词。")
        return _pack("\n".join(md), "相似问题")
    md.append(f"在 {kb.stats().get('total', 0):,} 条历史异常中，命中 **{total_hits}** 条相似记录，"
              f"时间跨度 {min((e['d'] for e in cases if e['d']), default='—')} ~ "
              f"{max((e['d'] for e in cases if e['d']), default='—')}。")
    md.append("")

    md.append("## 二、历史处置方式分布")
    md.append("")
    md.append("| 处置动作 | 次数 | 占比 |")
    md.append("|---|---|---|")
    for k, v in tagcnt.most_common():
        md.append(f"| {k} | {v} | {pct(v, total_hits)} |")
    md.append("")
    md.append("> 这是「过去实际怎么处理的」统计，不代表「应该怎么处理」。")
    md.append("")

    md.append("## 三、历史案例")
    md.append("")
    md.append("| 日期 | 工位 | 发卡行 | 现象 | 处置 |")
    md.append("|---|---|---|---|---|")
    for e in cases[:8]:
        md.append(f"| {e.get('d') or '—'} | {e.get('station') or '—'} | {e.get('customer') or '—'} | "
                  f"{_cut(e.get('symptom'), 40)} | {_cut(e.get('action'), 40)} |")
    md.append("")

    md.append("## 四、可复用的改善措施")
    md.append("")
    if with_measure:
        for e in with_measure[:8]:
            md.append(f"- **{e.get('d') or '—'} · {e.get('station') or '—'}**：{_cut(e.get('measure'), 90)}")
    else:
        md.append("**这批历史记录里没有一条填写了改善措施。**")
        md.append("")
        md.append("这意味着系统只能告诉你「以前是怎么处置的」（放行、返工、报废、补数），"
                  "无法告诉你「根因是什么、怎么防住」。")
        md.append("")
        md.append("要补上这一环，需要接入 8D 报告、供应商整改报告或纠正措施跟踪表。")
    md.append("")

    md.append("## 五、建议")
    md.append("")
    for line in _solution_findings(tagcnt, with_measure, total_hits, cases):
        md.append(f"- {line}")
    md.append("")

    return _pack("\n".join(md), "相似问题方案")


def _solution_findings(tagcnt, with_measure, total, cases):
    out = []
    if total:
        top = tagcnt.most_common(1)
        if top:
            out.append(f"历史上处理这类问题最常用的是「{top[0][0]}」（{top[0][1]}/{total}）。"
                       f"先确认这种做法在当前场景下是否仍然成立。")
        if tagcnt.get("放行"):
            out.append(f"有 {tagcnt['放行']} 次最终「放行」。这类问题若反复放行，"
                       f"应重新评估：是标准过严，还是确实在带病流出。")
        if tagcnt.get("报废") or tagcnt.get("返工"):
            out.append(f"有 {(tagcnt.get('报废') or 0) + (tagcnt.get('返工') or 0)} 次需要返工或报废，"
                       f"说明该缺陷一旦发生就会造成实物损失——优先级应高于纯记录类问题。"
                       if (tagcnt.get("报废") or 0) + (tagcnt.get("返工") or 0) > 0 else "")
    out = [x for x in out if x]
    if not with_measure:
        out.append("**当前没有可复用的根因与措施记录**，上述建议仅基于处置结果推断，"
                   "不能替代工程分析。要得到真正的方案，需要补齐措施类文档。")
    src = Counter((e.get("category_group") or "未分类") for e in cases)
    if src:
        k, v = src.most_common(1)[0]
        out.append(f"命中案例集中在「{k}」类（{v}/{len(cases)}），可从这条线做横向排查。")
    return out


def _tags(ev):
    import json as _json
    try:
        return _json.loads(ev.get("tags") or "[]")
    except Exception:
        return []


def _cut(s, n):
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    return (s[:n] + "…") if len(s) > n else (s or "—")


# ---------------------------------------------------------------- 单事件报告
def event_report(event_id):
    got = kb.get_event(event_id)
    if not got:
        return _pack("# 未找到该事件", "事件报告")
    e = got["event"]
    tags = _tags(e)

    md = [f"# 质量异常报告 · {e.get('d') or '日期不详'} {e.get('station') or ''}", ""]
    md.append("## 一、基本信息")
    md.append("")
    md.append("| 项目 | 内容 |")
    md.append("|---|---|")
    for k, v in [("记录编号", f"#{e['id']}"), ("生产日期", e.get("d") or "—"),
                 ("班次", e.get("shift")), ("工位/设备", f"{e.get('station')}（{e.get('station_group')}）"),
                 ("订单号", e.get("order_no") or "—"),
                 ("订单量", f"{e['order_qty']:,.0f} 张" if e.get("order_qty") else "—"),
                 ("不良数量", f"{e['qty_defect']:,.0f} 张" if e.get("qty_defect") is not None
                  else (e.get("qty_raw") or "—")),
                 ("发卡行", e.get("customer") or "—"),
                 ("异常类型", f"{LV.get(e.get('side'), e.get('side'))}"),
                 ("类别", f"{e.get('category_group')}（原始填写：{e.get('category_raw') or '空'}）")]:
        md.append(f"| {k} | {v} |")
    md.append("")

    md.append("## 二、问题描述")
    md.append("")
    md.append(e.get("symptom") or "（未填写）")
    md.append("")
    md.append("## 三、原因分析")
    md.append("")
    cause = (e.get("cause") or "").strip()
    if len(cause) <= 6:
        md.append(f"{cause or '（未填写）'}")
        md.append("")
        md.append("> 注意：该栏内容过短，很可能只是复述了类别，而非真实根因。")
    else:
        md.append(cause)
    md.append("")

    md.append("## 四、处理结果")
    md.append("")
    md.append(e.get("action") or "（未填写）")
    md.append("")
    if tags:
        md.append(f"处置动作标签：{'、'.join(tags)}")
        md.append("")

    md.append("## 五、改善措施")
    md.append("")
    m = (e.get("measure") or "").strip()
    if len(m) > 1:
        md.append(m)
    else:
        md.append("**未记录。** 这类记录无法用于知识沉淀——出了什么问题、怎么处置的都有，"
                  "但「以后怎么防」是空的。")
    md.append("")

    md.append("## 六、闭环与责任人")
    md.append("")
    md.append("| 环节 | 人员 |")
    md.append("|---|---|")
    for k, v in [("反馈人", e.get("reporter")), ("确认人", e.get("confirmer")),
                 ("责任人", e.get("owner")), ("确认签名", e.get("verifier")),
                 ("验收日期", e.get("verified"))]:
        md.append(f"| {k} | {v or '—'} |")
    md.append("")

    if got["related"]:
        md.append("## 七、相关事件")
        md.append("")
        md.append("| 日期 | 工位 | 现象 | 处置 |")
        md.append("|---|---|---|---|")
        for r in got["related"]:
            md.append(f"| {r.get('d') or '—'} | {r.get('station') or '—'} | "
                      f"{_cut(r.get('symptom'), 34)} | {_cut(r.get('action'), 28)} |")
        md.append("")

    md.append("---")
    md.append("")
    md.append(f"> 本报告由质量智能体根据异常登记表第 {e.get('src_row')} 行生成，"
              f"原文未做改写；分类与分词标签为系统自动标注。")
    return _pack("\n".join(md), f"异常报告 #{event_id}")
