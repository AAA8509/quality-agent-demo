/* 质量智能体 · 前端逻辑（无框架、无构建） */
(() => {
  "use strict";

  // ================================================================== 状态
  const S = {
    view: "overview",
    boot: null,
    domain: null,
    overview: null,
    current: null,          // 当前评估（含 items）
    filter: { level: "all", step: "", q: "" },
    snapA: null,
    snapB: null,
    diff: null,
    activeDs: null,
  };
  const LEVEL_ORDER = { red: 0, orange: 1, yellow: 2, blue: 3 };
  const LEVEL_CN = { red: "高风险", orange: "中风险", yellow: "低风险", blue: "观察" };

  // ================================================================== 工具
  const $ = (sel, el = document) => el.querySelector(sel);
  const $$ = (sel, el = document) => Array.from(el.querySelectorAll(sel));
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  function pct(x, d = 2) {
    if (x === null || x === undefined || isNaN(x)) return "—";
    return (x * 100).toFixed(d) + "%";
  }
  function num(x, d = 0) {
    if (x === null || x === undefined || isNaN(x)) return "—";
    return Number(x).toLocaleString("zh-CN", { maximumFractionDigits: d, minimumFractionDigits: 0 });
  }
  function money(x) {
    if (!x) return "¥0";
    return "¥" + Number(x).toLocaleString("zh-CN", { maximumFractionDigits: 0 });
  }
  function timeShort(s) {
    if (!s) return "—";
    return String(s).slice(5, 16);
  }

  function toast(msg, kind = "") {
    const el = document.createElement("div");
    el.className = "toast " + kind;
    el.textContent = msg;
    $("#toasts").appendChild(el);
    setTimeout(() => {
      el.style.transition = "opacity .3s, transform .3s";
      el.style.opacity = "0";
      el.style.transform = "translateY(6px)";
      setTimeout(() => el.remove(), 320);
    }, kind === "err" ? 5200 : 2800);
  }

  function bytesToB64(u8) {
    let s = "";
    const chunk = 0x8000;
    for (let i = 0; i < u8.length; i += chunk) {
      s += String.fromCharCode.apply(null, u8.subarray(i, i + chunk));
    }
    return btoa(s);
  }

  async function api(path, opts = {}) {
    const init = { method: opts.method || "GET", headers: {} };
    if (opts.body !== undefined) {
      init.headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(opts.body);
    }
    const res = await fetch("/api/" + path, init);
    let data;
    try { data = await res.json(); } catch (e) { throw new Error("响应解析失败 (" + res.status + ")"); }
    if (!res.ok || data.ok === false) throw new Error(data.error || ("请求失败 " + res.status));
    return data;
  }

  // ================================================================== 启动
  async function boot() {
    bindGlobal();
    try {
      const [b, d] = await Promise.all([api("bootstrap"), api("domain")]);
      S.boot = b;
      S.domain = d;
      renderShell();
      if (!b.assessments.length) {
        await runAssessment("rule", "初始化基线评估", true);
      } else {
        await loadAssessment(b.assessments[0].id);
      }
      await loadOverview();
      renderOverview();
      renderTopActions();
      const h = parseHash();
      if (h.v && VIEW_META[h.v] && h.v !== "overview") {
        switchView(h.v);
        if (h.key) handleDeepLink(h);
      }
    } catch (e) {
      console.error(e);
      toast("启动失败：" + e.message, "err");
    }
  }

  function renderShell() {
    const b = S.boot;
    $("#engineName").textContent = b.llm && b.llm.ready ? "大模型增强可用" : "规则引擎";
    $("#engineState").textContent = b.llm && b.llm.ready
      ? (b.llm.model || "已配置")
      : "离线可运行 · 未接大模型";
    const dot = $("#engineBox .dot");
    dot.className = "dot" + (b.llm && b.llm.ready ? "" : " off");
    $("#sideAnchor").textContent = "数据截止 " + (S.overview ? S.overview.anchor : "—");
    if (S.current) {
      const n = S.current.levels ? (S.current.levels.red + S.current.levels.orange) : 0;
      $("#navWarnBadge").textContent = n || "";
    }
  }

  async function loadAssessment(id) {
    const raw = await api("assessments/" + id);
    // 兼容：无论接口是否把 summary 平铺，统一成扁平结构
    const a = raw.summary ? { ...raw.summary, ...raw } : raw;
    S.current = a;
    if (a.levels) {
      const n = a.levels.red + a.levels.orange;
      $("#navWarnBadge").textContent = n || "";
    }
    return a;
  }

  async function loadOverview() {
    S.overview = await api("overview");
    $("#sideAnchor").textContent = "数据截止 " + S.overview.anchor;
  }

  async function runAssessment(engine, note, silent) {
    const btn = $("#btnAssess");
    if (btn) { btn.disabled = true; btn.innerHTML = '<span class="loading"></span> 评估中…'; }
    try {
      const r = await api("assess", { method: "POST", body: { engine, note } });
      S.current = r;
      const llmFail = r.llm && !r.llm.ok;
      if (!silent) {
        toast(llmFail ? ("规则引擎完成；大模型未启用：" + r.llm.reason)
          : `评估完成：${r.items.length} 个单元，高危 ${r.levels.red} 项`, llmFail ? "" : "ok");
      } else if (llmFail) {
        console.info("llm skipped:", r.llm.reason);
      }
      $("#navWarnBadge").textContent = (r.levels.red + r.levels.orange) || "";
      await loadOverview();
      S.boot = await api("bootstrap");
      renderOverview();
      renderWarnings();
      renderAudit();
      renderShell();
      return r;
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = "运行评估"; }
    }
  }

  // ================================================================== 视图切换
  const VIEW_META = {
    overview: ["概览", "全厂质量态势与风险分布"],
    warnings: ["预警清单", "AI 风险评估结果 · 按风险分排序 · 点击行查看证据链"],
    data: ["数据资产", "控制计划 · 历史质量问题 · 检测记录 · 生产批次"],
    kb: ["知识库", "从历史异常里找答案 · 生成汇总与问题报告 · 导入更多文件"],
    audit: ["审计回溯", "评估快照对比 · 数据版本留痕 · 可导出审计报告"],
    settings: ["模型设置", "大模型接入（可选）与评估口径说明"],
  };

  function switchView(name) {
    S.view = name;
    $$(".nav-item").forEach((b) => b.classList.toggle("active", b.dataset.view === name));
    $$(".view").forEach((v) => v.classList.toggle("active", v.id === "view-" + name));
    const [t, s] = VIEW_META[name];
    $("#viewTitle").textContent = t;
    $("#viewSub").textContent = s;
    $("#viewRoot").scrollTop = 0;
    renderTopActions();
    if (name === "overview") renderOverview();
    if (name === "warnings") renderWarnings();
    if (name === "data") renderData();
    if (name === "kb") renderKb();
    if (name === "audit") renderAudit();
    if (name === "settings") renderSettings();
    if (location.hash !== "#/" + name) location.hash = "#/" + name;
  }

  function parseHash() {
    const raw = decodeURIComponent(String(location.hash || "").replace(/^#\/?/, ""));
    const i = raw.indexOf("/");
    if (i < 0) return { v: raw, key: "" };
    return { v: raw.slice(0, i), key: raw.slice(i + 1) };
  }

  function renderTopActions() {
    const box = $("#topActions");
    box.innerHTML = "";
    if (S.view === "overview") {
      box.innerHTML = `<button class="btn" id="taRefresh">刷新数据</button>
        <button class="btn primary" id="taAssess">重新评估</button>`;
      $("#taRefresh").onclick = async () => { await loadOverview(); renderOverview(); toast("已刷新", "ok"); };
      $("#taAssess").onclick = () => runAssessment("rule", "手动重新评估");
    } else if (S.view === "audit") {
      box.innerHTML = `<button class="btn" id="taSim">模拟数据更新</button>
        <button class="btn" id="taAuditLog">刷新日志</button>`;
      $("#taAuditLog").onclick = async () => { await renderAudit(); toast("已刷新", "ok"); };
      $("#taSim").onclick = simulateUpdate;
    } else if (S.view === "data") {
      box.innerHTML = `<span class="hint">数据版本：${Object.entries(S.boot.datasets_versions || {}).map(([k, v]) => k + "@v" + v).join(" · ")}</span>`;
    } else if (S.view === "kb") {
      box.innerHTML = `<span class="hint">来源：车间生产异常问题记录表 · ${num(KB.stats ? KB.stats.total : 0)} 条事件已入库</span>`;
    } else if (S.current) {
      box.innerHTML = `<span class="hint">当前快照 #${S.current.id} · ${S.current.created_at}</span>`;
    }
  }

  // ================================================================== 概览
  function renderOverview() {
    if (!S.overview) return;
    const o = S.overview;
    const a = S.current;
    const lv = a ? a.levels : { red: 0, orange: 0, yellow: 0, blue: 0 };
    const qi = a ? a.risk_index : 0;
    const riLevel = qi >= 70 ? "red" : qi >= 52 ? "orange" : qi >= 32 ? "yellow" : "green";

    $("#ovKpis").innerHTML = [
      kpi("全厂风险指数（加权）", qi.toFixed(1), "/100", `高 ${lv.red} · 中 ${lv.orange} · 低 ${lv.yellow} · 观察 ${lv.blue}`, riLevel),
      kpi("高风险项", lv.red, "项", `中风险 ${lv.orange} 项 · 共 ${a ? a.item_total : 0} 个分析单元`, lv.red > 0 ? "red" : "green"),
      kpi("控制计划覆盖", pct(a ? a.coverage.rate : 0, 1), "", `缺口 ${a ? a.coverage.gaps : 0} 个特性无控制项`, (a && a.coverage.gaps > 0) ? "orange" : "green"),
      kpi("近 30 天不合格率", pct(a && a.quality ? a.quality.ng_rate_30 : o.totals.ng_rate_90, 3).replace("%", ""), "%",
        `${num(o.totals.records)} 条检测记录 · 近 30 天样本 ${num(a && a.quality ? a.quality.samples_30 : 0)}`, "blue"),
      kpi("开放质量问题", o.totals.open_issues, "起", `累计 ${o.totals.issues} 起 · 涉及成本 ${money((a && a.quality.open_cost) || 0)}`, o.totals.open_issues > 3 ? "orange" : "green"),
      kpi("在制卡片", num(o.totals.cards), "张", `${o.totals.batches} 个批次 · ${o.totals.machines} 台个人化设备`, "blue"),
    ].join("");

    // 重点关注
    const top = (a ? a.items : []).slice(0, 3);
    $("#ovFocus").innerHTML = top.length ? top.map((it, i) => `
      <div class="focus-item" data-key="${esc(it.key)}">
        <span class="focus-rank">0${i + 1}</span>
        <div class="focus-main">
          <div class="focus-char">${esc(it.characteristic)}</div>
          <div class="focus-step">${esc(it.step_label)} · ${esc(it.classify_label)} · 置信度 ${it.confidence}</div>
        </div>
        <div class="focus-score ${it.level}">${it.score.toFixed(1)}</div>
      </div>`).join("") : `<div class="empty">还没有评估结果</div>`;
    $$("#ovFocus .focus-item").forEach((el) => {
      el.onclick = () => openItem(el.dataset.key);
    });

    // 工序风险分布（宽度按单元数缩放，既能看构成也能看规模）
    const byStep = (a ? a.by_step : []).slice().sort((x, y) => y.max_score - x.max_score);
    const maxN = Math.max(1, ...byStep.map((s) => s.n));
    $("#ovStepBars").innerHTML = byStep.length ? byStep.map((s) => {
      const tot = Math.max(1, s.n);
      const seg = (k) => (s[k] / tot * 100).toFixed(1);
      const w = (s.n / maxN * 100).toFixed(1);
      return `<div class="stepbar-row">
        <div class="stepbar-label">${esc(s.step_label)}</div>
        <div class="stepbar-track-wrap"><div class="stepbar-track" style="width:${w}%"
          title="${esc(s.step_label)}：${s.n} 个单元（高 ${s.red} / 中 ${s.orange} / 低 ${s.yellow} / 观察 ${s.blue}）">
          <div class="stepbar-seg red" style="width:${seg("red")}%"></div>
          <div class="stepbar-seg orange" style="width:${seg("orange")}%"></div>
          <div class="stepbar-seg yellow" style="width:${seg("yellow")}%"></div>
          <div class="stepbar-seg blue" style="width:${seg("blue")}%"></div>
        </div></div>
        <div class="stepbar-score" style="color:${colorOf(s.max_score)}">${s.max_score.toFixed(0)}</div>
      </div>`;
    }).join("") + `<div class="chart-legend">
        <span><i style="background:#f0432f"></i>高风险</span>
        <span><i style="background:#f09a2f"></i>中风险</span>
        <span><i style="background:#d9b53c"></i>低风险</span>
        <span><i style="background:#3c6f9e"></i>观察</span>
      </div>` : `<div class="empty">无数据</div>`;

    // 趋势
    lineChart($("#ovTrend"), o.series);

    // Pareto
    hbar($("#ovPareto"), o.pareto.map((p) => ({
      label: p.step_label, value: p.ng, extra: pct(p.share, 1), color: "red",
    })), (v) => num(v) + " 件");

    // 设备
    hbar($("#ovMachines"), o.machines.map((m) => ({
      label: m.machine, value: m.rate, extra: num(m.ng) + "/" + num(m.samples),
      color: m.rate > 0.004 ? "red" : m.rate > 0.002 ? "orange" : "green",
    })), (v) => pct(v, 3));

    // 缺陷成本
    hbar($("#ovDefects"), o.defects.slice(0, 7).map((d) => ({
      label: d.name.split(" / ")[0], value: d.cost, extra: d.count + " 起",
      color: d.security ? "red" : "orange", title: d.name,
    })), (v) => money(v));

    // 账龄
    const ag = o.aging;
    const maxAg = Math.max(1, ...ag.map((x) => x.count));
    $("#ovAging").innerHTML = `
      <div class="bar-list">
        ${ag.map((x) => `<div class="bar-row">
            <div class="bar-label">${esc(x.label)}</div>
            <div class="bar-track"><div class="bar-fill ${x.count > 0 && x.label.includes(">90") ? "red" : "orange"}"
              style="width:${(x.count / maxAg * 100).toFixed(0)}%"></div></div>
            <div class="bar-val">${x.count} 起</div>
          </div>`).join("")}
      </div>
      <div class="mini-open">${o.open_issues.slice(0, 5).map((x) => `
        <div class="chg">
          <span class="k">${esc(x.issue_id)}</span>
          <span>${esc(x.step_label)} · ${esc(x.defect_name)}</span>
          <span class="spacer"></span>
          <span class="tag ${x.age > 90 ? "CC" : "N"}">${x.age} 天</span>
        </div>`).join("")}</div>`;
  }

  function kpi(label, value, unit, foot, cls) {
    return `<div class="kpi ${cls || ""}">
      <div class="kpi-label">${esc(label)}</div>
      <div class="kpi-value">${esc(value)}<span class="unit">${esc(unit || "")}</span></div>
      <div class="kpi-foot">${esc(foot || "")}</div>
    </div>`;
  }

  function colorOf(score) {
    if (score >= 70) return "#f0432f";
    if (score >= 52) return "#f09a2f";
    if (score >= 32) return "#d9b53c";
    return "#4a97d8";
  }

  function rateCell(m) {
    if (m.rate30 === null || m.rate30 === undefined || !m.n30) return `<span class="muted">—</span>`;
    const v = m.rate30;
    const txt = v > 0 && v < 0.00005 ? "&lt;0.01%" : pct(v, 2);
    const sub = m.n30 < 300 ? `<div class="subn">n=${num(m.n30)}</div>` : "";
    return txt + sub;
  }

  // ---------------------------------------------------------------- 图表
  function lineChart(el, series) {
    if (!el) return;
    if (!series || !series.length) { el.innerHTML = `<div class="empty">无趋势数据</div>`; return; }
    const W = 640, H = 186, P = { l: 42, r: 12, t: 12, b: 24 };
    const pts = series.filter((p) => p.samples > 0);
    if (!pts.length) { el.innerHTML = `<div class="empty">无趋势数据</div>`; return; }
    const maxR = Math.max(...pts.map((p) => p.rate), 0.0005) * 1.25;
    const iw = W - P.l - P.r, ih = H - P.t - P.b;
    const X = (i) => P.l + (pts.length === 1 ? iw / 2 : (i / (pts.length - 1)) * iw);
    const Y = (v) => P.t + ih - (v / maxR) * ih;

    let d = pts.map((p, i) => `${i ? "L" : "M"}${X(i).toFixed(1)},${Y(p.rate).toFixed(1)}`).join(" ");
    const area = `${d} L${X(pts.length - 1).toFixed(1)},${(P.t + ih).toFixed(1)} L${P.l},${(P.t + ih).toFixed(1)} Z`;

    const ticks = 4;
    let grid = "";
    for (let i = 0; i <= ticks; i++) {
      const v = (maxR / ticks) * i, y = Y(v);
      grid += `<line class="gridline" x1="${P.l}" y1="${y.toFixed(1)}" x2="${W - P.r}" y2="${y.toFixed(1)}"/>`;
      grid += `<text class="lbl" x="${P.l - 7}" y="${(y + 3).toFixed(1)}" text-anchor="end">${(v * 100).toFixed(2)}</text>`;
    }
    let xl = "";
    const step = Math.max(1, Math.floor(pts.length / 5));
    for (let i = 0; i < pts.length; i += step) {
      xl += `<text class="lbl" x="${X(i).toFixed(1)}" y="${H - 6}" text-anchor="middle">${pts[i].date.slice(5)}</text>`;
    }
    const dots = pts.map((p, i) => `<circle class="dot" cx="${X(i).toFixed(1)}" cy="${Y(p.rate).toFixed(1)}" r="2.1"/>`).join("");

    el.innerHTML = `<svg class="chart" viewBox="0 0 ${W} ${H}" preserveAspectRatio="xMidYMid meet">
      <defs><linearGradient id="areaGrad" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0%" stop-color="#4aa8ff" stop-opacity=".26"/>
        <stop offset="100%" stop-color="#4aa8ff" stop-opacity="0"/>
      </linearGradient></defs>
      ${grid}
      <path class="area" d="${area}"/>
      <path class="line" d="${d}"/>
      ${dots}
      <line class="axis" x1="${P.l}" y1="${P.t + ih}" x2="${W - P.r}" y2="${P.t + ih}"/>
      ${xl}
    </svg>`;
  }

  function hbar(el, rows, fmt) {
    if (!el) return;
    if (!rows || !rows.length) { el.innerHTML = `<div class="empty">无数据</div>`; return; }
    const max = Math.max(...rows.map((r) => r.value), 1e-12);
    el.innerHTML = `<div class="bar-list">${rows.map((r) => `
      <div class="bar-row">
        <div class="bar-label" title="${esc(r.title || r.label)}">${esc(r.label)}</div>
        <div class="bar-track"><div class="bar-fill ${r.color || ""}" style="width:${Math.max(2, r.value / max * 100).toFixed(1)}%"></div></div>
        <div class="bar-val">${esc(fmt ? fmt(r.value) : r.value)}</div>
      </div>`).join("")}</div>`;
  }

  // ================================================================== 预警清单
  function renderWarnings() {
    const a = S.current;
    if (!a) { $("#warnEmpty").hidden = false; return; }
    $("#warnEmpty").hidden = true;

    const items = a.items;
    const levels = { all: items.length, red: 0, orange: 0, yellow: 0, blue: 0 };
    items.forEach((i) => levels[i.level]++);

    $("#warnChips").innerHTML = [["all", "全部"], ["red", "高风险"], ["orange", "中风险"], ["yellow", "低风险"], ["blue", "观察"]]
      .map(([k, l]) => `<button class="chip ${S.filter.level === k ? "on" : ""}" data-lv="${k}">
        ${l}<span class="n">${levels[k]}</span></button>`).join("");
    $$("#warnChips .chip").forEach((c) => {
      c.onclick = () => { S.filter.level = c.dataset.lv; renderWarnings(); };
    });

    if (!$("#warnStep").options.length) {
      const steps = [...new Set(items.map((i) => i.process_step))];
      $("#warnStep").innerHTML = `<option value="">全部工序</option>` +
        steps.map((s) => `<option value="${esc(s)}">${esc(items.find((i) => i.process_step === s).step_label)}</option>`).join("");
      $("#warnStep").onchange = (e) => { S.filter.step = e.target.value; renderWarnings(); };
      $("#warnSearch").oninput = (e) => { S.filter.q = e.target.value.trim(); renderWarnings(); };
    }

    let rows = items.slice();
    if (S.filter.level !== "all") rows = rows.filter((i) => i.level === S.filter.level);
    if (S.filter.step) rows = rows.filter((i) => i.process_step === S.filter.step);
    if (S.filter.q) {
      const q = S.filter.q.toLowerCase();
      rows = rows.filter((i) => (i.characteristic + i.step_label + i.key).toLowerCase().includes(q));
    }

    const tb = $("#warnTable tbody");
    tb.innerHTML = rows.map((it) => {
      const m = it.metrics;
      const drivers = it.signals.slice(0, 3).map((s) => esc(s.name)).join(" · ") || "—";
      return `<tr class="clickable" data-key="${esc(it.key)}">
        <td><span class="level-tag ${it.level}">${it.level_label}</span></td>
        <td class="num"><b class="score-cell" style="color:${colorOf(it.score)}">${it.score.toFixed(1)}</b></td>
        <td>${esc(it.step_label)}</td>
        <td>${esc(it.characteristic)}</td>
        <td><span class="tag ${it.classify}">${it.classify}</span></td>
        <td class="num">${rateCell(m)}</td>
        <td class="muted">${esc(m.inspection_type || "—")}</td>
        <td class="muted" style="max-width:260px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${drivers}</td>
        <td class="num">${it.confidence.toFixed(2)}</td>
      </tr>`;
    }).join("");
    $$("#warnTable tbody tr").forEach((tr) => { tr.onclick = () => openItem(tr.dataset.key); });

    $("#btnExport").onclick = () => {
      if (!S.current) return;
      window.location.href = "/api/assessments/" + S.current.id + "/export";
    };
    $("#btnAssess").onclick = () => runAssessment($("#assessEngine").value, "手动评估");
  }

  // ================================================================== 详情抽屉
  function openItem(key) {
    const it = (S.current ? S.current.items : []).find((x) => x.key === key);
    if (!it) return;
    const m = it.metrics;
    const cp = it.evidence.control_plan;

    $("#drawerKicker").textContent = `${it.step_label} · ${it.classify_label}`;
    $("#drawerTitle").textContent = it.characteristic;

    const sodDesc = {
      S: "严重度：失效后果的破坏力",
      O: "发生度：当前过程多久出一次",
      D: "探测度：现有控制能否拦住",
    };
    const sod = ["S", "O", "D"].map((k) => `
      <div class="sod-card">
        <div class="sod-k">${k} · ${sodDesc[k].split("：")[0]}</div>
        <div class="sod-v">${it[k]}</div>
        <div class="sod-bar"><i style="width:${(it[k] / 10 * 100).toFixed(0)}%"></i></div>
        <div class="sod-desc">${sodDesc[k].split("：")[1]}</div>
      </div>`).join("");

    const kv = (k, v) => `<div class="kv"><span class="k">${esc(k)}</span><span class="v">${v}</span></div>`;

    $("#drawerBody").innerHTML = `
      <div class="score-hero">
        <div class="hero-score ${it.level}">${it.score.toFixed(1)}</div>
        <div class="hero-meta">
          <div class="row1">
            <span class="level-tag ${it.level}">${it.level_label}</span>
            <span class="tag ${it.classify}">${it.classify_label}</span>
          </div>
          <div class="hint">置信度 ${it.confidence} · 风险分 = 100×(0.45S′+0.40O′+0.15D′)+缺口惩罚 ${it.penalty || 0}</div>
        </div>
      </div>

      <div class="dsec"><h4>严重度 / 发生度 / 探测度</h4><div class="sod">${sod}</div></div>

      <div class="dsec"><h4>AI 判断依据</h4><div class="narrative">${esc(it.narrative)}</div></div>

      ${it.llm ? `<div class="dsec"><h4>大模型补充</h4>
        <div class="narrative" style="border-left-color:#f09a2f">
          <b style="color:#ffb866">根因假设：</b>${esc(it.llm.root_cause_hypothesis)}<br>
          <b style="color:#ffb866">洞察：</b>${esc(it.llm.insight)}
        </div></div>` : ""}

      <div class="dsec"><h4>风险信号 <span class="hint">${it.signals.length} 条 · 权重用于排序与解释，实际打分走 S/O/D</span></h4>
        <div class="sig-list">
          ${it.signals.map((s) => `<div class="sig">
            <div><div class="sig-name">${esc(s.name)}</div><div class="sig-detail">${esc(s.detail)}</div></div>
            <span class="sig-w">权重 ${s.weight}</span>
          </div>`).join("") || `<div class="empty">无显著信号</div>`}
        </div>
      </div>

      <div class="dsec"><h4>关键指标</h4>
        <div class="kv-grid">
          ${kv("近 30 天不合格率", pct(m.rate30, 3))}
          ${kv("历史基线", pct(m.baseline, 3))}
          ${kv("相对基线倍数", m.ratio ? m.ratio.toFixed(1) + "×" : "—")}
          ${kv("近 30 天样本", num(m.n30))}
          ${kv("近 90 天不合格数", num(m.ng90))}
          ${kv("趋势（每 30 天）", m.trend ? (m.trend * 100).toFixed(3) + "pp" : "—")}
          ${kv("过程能力 CPK", m.cpk === null ? "无实测" : m.cpk.toFixed(2))}
          ${kv("超差实测数", m.oos)}
          ${kv("检验方式", esc(m.inspection_type || "—"))}
          ${kv("不合格聚集设备", m.conc_machine ? `${esc(m.top_machine)} (${pct(m.conc_machine, 0)})` : "—")}
          ${kv("控制计划版本", esc(cp ? cp.revision : "无"))}
          ${kv("30 天工艺暴露", num(m.exposure) + " 张")}
        </div>
      </div>

      <div class="dsec"><h4>现行控制</h4>
        ${cp ? `<div class="cp-card">
          <div class="cp-row"><span class="k">控制项</span><span class="v">${esc(cp.cp_id)} · ${esc(cp.spec)}
            <span class="cp-rev">${esc(cp.revision)} / ${esc(cp.effective_date)}</span></span></div>
          <div class="cp-row"><span class="k">控制方法</span><span class="v">${esc(cp.control_method)}</span></div>
          <div class="cp-row"><span class="k">检验 / 抽样</span><span class="v">${esc(cp.inspection_type)} · ${esc(cp.sample_size)} · ${esc(cp.frequency)}</span></div>
          <div class="cp-row"><span class="k">反应计划</span><span class="v" style="color:${cp.reaction_plan ? "inherit" : "#ff8a7a"}">${esc(cp.reaction_plan || "（未定义）")}</span></div>
          <div class="cp-row"><span class="k">责任人</span><span class="v">${esc(cp.owner)}</span></div>
        </div>` : `<div class="cp-card gap">
          <div class="cp-row"><span class="k">控制项</span><span class="v" style="color:#ff8a7a">控制计划中不存在该控制特性 —— 这是结构性缺口</span></div>
          <div class="cp-row"><span class="k">含义</span><span class="v" style="color:var(--txt-2)">该风险目前没有任何预防性控制，只能靠事后发现</span></div>
        </div>`}
      </div>

      ${it.evidence.issues.length ? `<div class="dsec"><h4>关联历史问题 <span class="hint">共 ${it.evidence.issue_total} 起</span></h4>
        <table class="mini-tbl">
          <thead><tr><th>编号</th><th>日期</th><th>缺陷</th><th class="num">严重度</th><th>状态</th><th class="num">复发</th></tr></thead>
          <tbody>${it.evidence.issues.map((x) => `<tr>
            <td class="mono">${esc(x.issue_id)}</td>
            <td class="mono">${esc(x.found_date)}</td>
            <td title="${esc(x.root_cause)}">${esc(x.defect_name)}</td>
            <td class="num">${x.severity}</td>
            <td>${esc(x.status)}</td>
            <td class="num">${x.recurrence}</td>
          </tr>`).join("")}</tbody>
        </table></div>` : ""}

      <div class="dsec"><h4>建议措施</h4>
        <div class="act-list">
          ${it.recommendations.map((r) => `<div class="act">${esc(r)}</div>`).join("")}
          ${((it.llm || {}).extra_actions || []).map((r) => `<div class="act llm">${esc(r)}</div>`).join("")}
        </div>
      </div>`;

    $("#drawer").hidden = false;
    $("#drawerMask").hidden = false;
    $("#drawerBody").scrollTop = 0;
  }

  function closeDrawer() {
    $("#drawer").hidden = true;
    $("#drawerMask").hidden = true;
  }

  // ================================================================== 数据资产
  async function renderData() {
    const grid = $("#dsGrid");
    if (!grid.dataset.loaded) {
      grid.innerHTML = `<div class="empty">加载中…</div>`;
      const ds = (await api("datasets")).datasets;
      grid.dataset.loaded = "1";
      grid.innerHTML = ds.map((d) => `
        <div class="ds-card" data-kind="${esc(d.kind)}">
          <div class="ds-top">
            <div class="ds-title">${esc(d.label)}</div>
            <span class="tag mono">${esc(d.kind)}</span>
            <div class="spacer"></div>
            <span class="sha">${esc(d.versions[0] ? d.versions[0].sha256.slice(0, 10) : "—")}</span>
          </div>
          <div class="ds-desc">${esc(d.desc)}</div>
          <div class="ds-stats">
            <div class="ds-stat"><div class="k">当前版本</div><div class="v">v${d.versions[0] ? d.versions[0].version : 0}</div></div>
            <div class="ds-stat"><div class="k">行数</div><div class="v">${num(d.versions[0] ? d.versions[0].n_rows : 0)}</div></div>
            <div class="ds-stat"><div class="k">版本数</div><div class="v">${d.total_versions}</div></div>
          </div>
          <div class="ver-list">${d.versions.slice(0, 10).map((v) => `
            <span class="ver ${v.version === (d.versions[0] || {}).version ? "cur" : ""}"
              data-kind="${esc(d.kind)}" data-ver="${v.version}"
              title="${esc(v.created_at)} · ${esc(v.source)} · ${num(v.n_rows)} 行">v${v.version}</span>`).join("")}
          </div>
          <div class="ds-foot">
            <button class="btn sm" data-act="preview" data-kind="${esc(d.kind)}">预览</button>
            <button class="btn sm" data-act="import" data-kind="${esc(d.kind)}">导入</button>
            <div class="spacer"></div>
            <a class="btn sm ghost" href="/api/datasets/${esc(d.kind)}/template">模板</a>
            <a class="btn sm ghost" href="/api/datasets/${esc(d.kind)}/export">导出</a>
          </div>
        </div>`).join("");

      $$("#dsGrid [data-act=preview]").forEach((b) => { b.onclick = () => previewDataset(b.dataset.kind); });
      $$("#dsGrid [data-act=import]").forEach((b) => { b.onclick = () => importDataset(b.dataset.kind); });
      $$("#dsGrid .ver").forEach((v) => {
        v.onclick = () => previewDataset(v.dataset.kind, Number(v.dataset.ver));
      });
    }
    $("#btnSeed").onclick = async () => {
      if (!confirm("将基于当前规则重新生成一套完整样例数据，并新增一版数据集。继续？")) return;
      try {
        await api("seed", { method: "POST", body: {} });
        toast("样例数据已重新生成", "ok");
        grid.dataset.loaded = "";
        S.activeDs = null;
        S.boot = await api("bootstrap");
        renderData();
        renderShell();
        renderTopActions();
      } catch (e) { toast(e.message, "err"); }
    };
    if (!S.activeDs) {
      S.activeDs = "batches";
      previewDataset("batches");
    }
  }

  async function previewDataset(kind, version) {
    try {
      S.activeDs = kind;
      const qs = new URLSearchParams({ limit: "40" });
      if (version) qs.set("version", String(version));
      const r = await api(`datasets/${kind}?${qs.toString()}`);
      const cols = r.columns || [];
      $("#dsPreviewPanel").hidden = false;
      $("#dsPreviewTitle").textContent = kind + " · v" + r.version;
      $("#dsPreviewSub").textContent = `共 ${num(r.n_rows)} 行，显示前 ${Math.min(40, r.rows.length)} 行 · 更新于 ${r.created_at || "—"} · sha ${r.sha256 || ""}`;
      $("#dsPreview").innerHTML = `<table class="tbl">
        <thead><tr>${cols.map((c) => `<th>${esc(c.label)}</th>`).join("")}</tr></thead>
        <tbody>${r.rows.map((row) => `<tr>${cols.map((c) => {
          const v = row[c.name];
          const cls = c.type === "int" || c.type === "float" ? "num mono" : (c.name.endsWith("_id") || c.name.endsWith("_code") || c.name === "found_date" ? "mono" : "");
          return `<td class="${cls}">${esc(v === null || v === undefined ? "" : v)}</td>`;
        }).join("")}</tr>`).join("")}</tbody></table>`;
      $("#dsPreviewPanel").scrollIntoView({ behavior: "smooth", block: "nearest" });
    } catch (e) { toast(e.message, "err"); }
  }

  function importDataset(kind) {
    const input = document.createElement("input");
    input.type = "file";
    input.accept = ".csv,.xlsx,.xls,.txt";
    input.onchange = async () => {
      const f = input.files[0];
      if (!f) return;
      const buf = await f.arrayBuffer();
      const b64 = bytesToB64(new Uint8Array(buf));
      try {
        toast("正在解析 " + f.name + " …");
        const r = await api(`datasets/${kind}/import`, { method: "POST", body: { filename: f.name, content_base64: b64 } });
        const rep = r.report;
        let msg = `导入成功：${rep.rows} 行 → v${r.version.version}`;
        if (rep.error_count) msg += `，${rep.error_count} 行有问题（已跳过）`;
        if (rep.missing_columns.length) msg += `，缺列：${rep.missing_columns.join("、")}`;
        toast(msg, rep.error_count ? "" : "ok");
        if (rep.error_count || rep.missing_columns.length) console.table(rep.errors);
        $("#dsGrid").dataset.loaded = "";
        S.boot = await api("bootstrap");
        renderData();
        renderShell();
      } catch (e) { toast("导入失败：" + e.message, "err"); }
    };
    input.click();
  }

  // ================================================================== 审计回溯
  async function simulateUpdate() {
    const b = $("#taSim");
    if (b) { b.disabled = true; b.innerHTML = '<span class="loading"></span> 写入中…'; }
    try {
      const r = await api("simulate", { method: "POST", body: {} });
      toast(`已追加 ${r.added_issues} 起质量问题、${r.added_records} 条检测记录（新数据版本）`, "ok");
      await runAssessment("rule", "数据更新后复评", true);
      S.boot = await api("bootstrap");
      const l = S.boot.assessments;
      S.auditCleared = false;
      S.snapA = l[1] ? l[1].id : null;
      S.snapB = l[0] ? l[0].id : null;
      S.diff = (S.snapA && S.snapB) ? await api(`diff?a=${S.snapA}&b=${S.snapB}`) : null;
      await renderAudit();
      toast("已生成对比", "ok");
    } catch (e) {
      toast("模拟失败：" + e.message, "err");
    } finally {
      const b2 = $("#taSim");
      if (b2) { b2.disabled = false; b2.textContent = "模拟数据更新"; }
    }
  }

  async function renderAudit() {
    S.boot = await api("bootstrap");
    const list = S.boot.assessments;
    const el = $("#snapList");
    el.innerHTML = list.length ? list.map((a) => `
      <div class="snap ${S.snapA === a.id ? "sel-a" : ""} ${S.snapB === a.id ? "sel-b" : ""}" data-id="${a.id}">
        ${S.snapA === a.id ? '<span class="badge-ab">A</span>' : ""}
        ${S.snapB === a.id ? '<span class="badge-ab">B</span>' : ""}
        <div class="s-top">
          <span class="s-id">#${a.id}</span>
          <span class="tag ${a.engine === "llm" ? "SC" : "N"}">${a.engine === "llm" ? "LLM" : "规则"}</span>
          <span class="s-time">${timeShort(a.created_at)}</span>
        </div>
        <div class="s-mid">
          <span class="s-idx" style="color:${colorOf(a.risk_index)}">${a.risk_index.toFixed(1)}</span>
          <span class="hint">风险指数</span>
          <div class="spacer"></div>
          <span class="hint">高 ${a.levels.red} · 中 ${a.levels.orange}</span>
        </div>
        <div class="s-note">${esc(a.note || "（无备注）")} · ${a.output_hash}</div>
      </div>`).join("") : `<div class="empty">还没有评估快照</div>`;

    $$("#snapList .snap").forEach((n) => {
      n.onclick = () => {
        const id = Number(n.dataset.id);
        if (S.snapA === id) { S.snapA = null; }
        else if (S.snapB === id) { S.snapB = null; }
        else if (S.snapA === null) { S.snapA = id; }
        else if (S.snapB === null) { S.snapB = id; }
        else { S.snapB = id; }
        S.diff = null;
        renderAuditListOnly();
        renderDiff();
      };
    });

    $("#btnDiff").onclick = async () => {
      if (!S.snapA || !S.snapB) return toast("请先选择 A（基线）和 B（对比）两条快照", "err");
      try {
        S.diff = await api(`diff?a=${S.snapA}&b=${S.snapB}`);
        renderDiff();
        toast("对比完成", "ok");
      } catch (e) { toast(e.message, "err"); }
    };
    $("#btnDiffClear").onclick = () => {
      S.snapA = S.snapB = null; S.diff = null; S.auditCleared = true;
      renderAuditListOnly(); renderDiff();
    };

    // 默认对比最近两次评估，进页面就有东西看
    if (!S.auditCleared && list.length >= 2 && !S.snapA && !S.snapB) {
      S.snapA = list[1].id;
      S.snapB = list[0].id;
      try { S.diff = await api(`diff?a=${S.snapA}&b=${S.snapB}`); } catch (e) { S.diff = null; }
      renderAuditListOnly();
    }

    renderDiff();
    renderAuditLog();
  }

  function renderAuditListOnly() {
    $$("#snapList .snap").forEach((n) => {
      const id = Number(n.dataset.id);
      n.classList.toggle("sel-a", S.snapA === id);
      n.classList.toggle("sel-b", S.snapB === id);
      const olds = n.querySelectorAll(".badge-ab");
      olds.forEach((x) => x.remove());
      if (S.snapA === id) n.insertAdjacentHTML("afterbegin", '<span class="badge-ab">A</span>');
      if (S.snapB === id) n.insertAdjacentHTML("afterbegin", '<span class="badge-ab">B</span>');
    });
  }

  function renderDiff() {
    const box = $("#diffBody");
    const d = S.diff;
    if (!d) {
      box.innerHTML = `<div class="empty">在左侧快照列表中选两条（A 基线 / B 对比），然后点「开始对比」</div>`;
      return;
    }
    const sd = d.summary_delta;
    const card = (k, v, deltaTxt, cls) => `
      <div class="delta-card"><div class="delta-k">${k}</div>
        <div class="delta-v">${v}</div>
        ${deltaTxt ? `<div class="delta-d ${cls || "flat"}">${deltaTxt}</div>` : ""}</div>`;

    const riDelta = sd.risk_index.delta;
    const covDelta = sd.coverage.delta;
    let html = `<div class="hint">#${d.a.id}（${d.a.created_at}）→ #${d.b.id}（${d.b.created_at}）</div>
      <div class="delta-cards" style="margin-top:10px">
        ${card("风险指数", sd.risk_index.b.toFixed(1), (riDelta >= 0 ? "+" : "") + riDelta.toFixed(1), riDelta > 0 ? "up" : riDelta < 0 ? "down" : "flat")}
        ${card("高风险项", sd.levels.red.b, (sd.levels.red.delta >= 0 ? "+" : "") + sd.levels.red.delta, sd.levels.red.delta > 0 ? "up" : sd.levels.red.delta < 0 ? "down" : "flat")}
        ${card("中风险项", sd.levels.orange.b, (sd.levels.orange.delta >= 0 ? "+" : "") + sd.levels.orange.delta, sd.levels.orange.delta > 0 ? "up" : sd.levels.orange.delta < 0 ? "down" : "flat")}
        ${card("覆盖率", pct(sd.coverage.b, 1), (covDelta >= 0 ? "+" : "") + (covDelta * 100).toFixed(1) + "pp", covDelta > 0 ? "down" : covDelta < 0 ? "up" : "flat")}
        ${card("近 30 天不合格率", pct(sd.ng_rate_30.b, 3), "", "")}
        ${card("升级 / 下降", d.counts.upgraded + " / " + d.counts.downgraded, "共 " + d.counts.changed + " 项变化", "flat")}
      </div>`;

    if (d.dataset_changes.length) {
      html += `<div class="diff-section"><h4>数据与参数变化 <span class="cnt">${d.dataset_changes.length}</span></h4>
        <div class="chg-list">${d.dataset_changes.map((c) => `<div class="chg">
          <span>${esc(c.label)}</span><span class="k">${esc(JSON.stringify(c.from))} → ${esc(JSON.stringify(c.to))}</span>
        </div>`).join("")}</div></div>`;
    }

    const chgTable = (rows, kind) => `<table class="diff-tbl">
      <thead><tr><th>工序</th><th>控制特性</th><th class="num">前</th><th class="num">后</th>
      <th class="num">变化</th><th>等级</th><th>${kind === "up" ? "新增信号" : "消除信号"}</th></tr></thead>
      <tbody>${rows.map((c) => `<tr>
        <td>${esc(c.step_label)}</td><td>${esc(c.characteristic)}</td>
        <td class="num">${c.score_a.toFixed(1)}</td><td class="num">${c.score_b.toFixed(1)}</td>
        <td class="num ${c.delta > 0 ? "up" : c.delta < 0 ? "down" : "flat"}">${(c.delta > 0 ? "+" : "") + c.delta.toFixed(1)}</td>
        <td>${c.level_a_label === c.level_b_label ? esc(c.level_b_label) :
          `<span class="muted">${esc(c.level_a_label)}</span> → <span class="level-tag ${c.level_b}" style="font-size:10px">${esc(c.level_b_label)}</span>`}</td>
        <td class="muted">${esc((kind === "up" ? c.signals_added : c.signals_removed).join("、") || "—")}</td>
      </tr>`).join("")}</tbody></table>`;

    html += `<div class="diff-section"><h4>风险升级 <span class="cnt">${d.upgraded.length}</span></h4>
      ${d.upgraded.length ? chgTable(d.upgraded, "up") : `<div class="empty" style="padding:14px">无升级项</div>`}</div>`;

    html += `<div class="diff-section"><h4>风险下降 <span class="cnt">${d.downgraded.length}</span></h4>
      ${d.downgraded.length ? chgTable(d.downgraded, "down") : `<div class="empty" style="padding:14px">无下降项</div>`}</div>`;

    if (d.added.length || d.removed.length) {
      html += `<div class="diff-section"><h4>新增 / 消除 <span class="cnt">${d.added.length} / ${d.removed.length}</span></h4>
        <div class="chg-list">
          ${d.added.map((c) => `<div class="chg"><span class="tag CC">新增</span><span>${esc(c.step_label)} · ${esc(c.characteristic)}</span>
            <span class="spacer"></span><span class="k">${c.score.toFixed(1)}</span></div>`).join("")}
          ${d.removed.map((c) => `<div class="chg"><span class="tag N">消除</span><span>${esc(c.step_label)} · ${esc(c.characteristic)}</span>
            <span class="spacer"></span><span class="k">${c.score.toFixed(1)}</span></div>`).join("")}
        </div></div>`;
    }

    html += `<div class="diff-section" style="display:flex;gap:8px">
        <a class="btn" href="/api/diff/${d.a.id}/${d.b.id}/export">导出审计报告（Markdown）</a>
        <span class="hint" style="align-self:center">输出指纹 ${esc(d.a.output_hash)} → ${esc(d.b.output_hash)}</span>
      </div>`;
    box.innerHTML = html;
  }

  async function renderAuditLog() {
    try {
      const r = await api("audit?limit=120");
      $("#auditLog").innerHTML = r.events.map((e) => `<div class="log-row">
        <span class="log-ts">${esc(e.ts)}</span>
        <span class="log-actor">${esc(e.actor)}</span>
        <span class="log-action">${esc(e.action)}</span>
        <span class="log-detail">${esc(JSON.stringify(e.detail || {}).slice(0, 90))}</span>
      </div>`).join("") || `<div class="empty">暂无日志</div>`;
    } catch (e) { console.error(e); }
  }

  // ================================================================== 知识库
  const KB = { stats: null, hits: [], q: "", reportUrl: "" };

  async function renderKb() {
    try {
      const st = await api("kb/stats");
      KB.stats = st;
      $("#navKbBadge").textContent = st.total ? num(st.total) : "";
      renderKbKpis(st);
      fillKbFilters(st);
      renderTopActions();
      if (!KB.hits.length) await kbSearch("");
    } catch (e) { toast("知识库加载失败：" + e.message, "err"); }
  }

  function renderKbKpis(st) {
    const years = st.years || [];
    const span = years.length ? `${years[0]}–${years[years.length - 1]}` : "—";
    const topCat = (st.categories || [])[0];
    $("#kbKpis").innerHTML = [
      kpi("历史异常事件", num(st.total || 0), "条", `覆盖 ${span} 年`, "blue"),
      kpi("有改善措施", pct(st.measure_rate || 0, 1), "", `仅 ${num(st.with_measure || 0)} 条记录到根治措施`, (st.measure_rate || 0) < 0.2 ? "orange" : "green"),
      kpi("有责任人", pct(st.owner_rate || 0, 1), "", `${num(st.with_owner || 0)} 条明确了责任归属`, (st.owner_rate || 0) < 0.5 ? "orange" : "green"),
      kpi("最大问题类别", topCat ? topCat.group : "—", "", topCat ? `${num(topCat.n)} 条` : "", "blue"),
      kpi("可检索片段", num(st.snippets || 0), "条", "现象 / 原因 / 处置 / 措施 分别索引", "blue"),
    ].join("");
  }

  function fillKbFilters(st) {
    const y = $("#kbYear");
    if (!y.options.length) {
      y.innerHTML = `<option value="">全部年份</option>` +
        (st.years || []).slice().reverse().map((v) => `<option value="${v}">${v} 年</option>`).join("");
      y.onchange = () => kbSearch($("#kbQuery").value.trim());
    }
    const c = $("#kbCat");
    if (!c.options.length) {
      c.innerHTML = `<option value="">全部类别</option>` +
        (st.categories || []).filter((x) => x.group !== "未分类").map((x) =>
          `<option value="${esc(x.group)}">${esc(x.group)}（${x.n}）</option>`).join("");
      c.onchange = () => kbSearch($("#kbQuery").value.trim());
    }
    const s = $("#kbStation");
    if (!s.options.length) {
      s.innerHTML = `<option value="">全部工位</option>` +
        (st.stations || []).slice(0, 24).filter((x) => x.station !== "未记录").map((x) =>
          `<option value="${esc(x.station)}">${esc(x.station)}（${x.n}）</option>`).join("");
      s.onchange = () => kbSearch($("#kbQuery").value.trim());
    }
  }

  async function kbSearch(q) {
    KB.q = q || "";
    const qs = new URLSearchParams();
    if (KB.q) qs.set("q", KB.q);
    if ($("#kbYear").value) qs.set("year", $("#kbYear").value);
    if ($("#kbCat").value) qs.set("category", $("#kbCat").value);
    if ($("#kbStation").value) qs.set("station", $("#kbStation").value);
    qs.set("limit", "30");
    $("#kbResultTitle").textContent = KB.q ? `检索「${KB.q}」` : "最近事件";
    $("#kbResultHint").textContent = "加载中…";
    $("#kbReportPanel").hidden = true;
    $("#kbResultsPanel").hidden = false;
    try {
      const r = await api("kb/search?" + qs.toString());
      KB.hits = r.hits;
      renderKbHits(r.hits);
      $("#kbResultHint").textContent = `${r.hits.length} 条命中 · 点击任意一条查看原始记录`;
    } catch (e) {
      $("#kbResultHint").textContent = "";
      toast(e.message, "err");
    }
  }

  function markTerms(escaped, q) {
    if (!q) return escaped;
    const terms = [...new Set(q.split(/\s+/).filter((t) => t.length >= 2))];
    let out = escaped;
    for (const t of terms) {
      const safe = esc(t);
      out = out.split(safe).join(`<mark>${safe}</mark>`);
    }
    return out;
  }

  function renderKbHits(hits) {
    const box = $("#kbResults");
    if (!hits.length) {
      box.innerHTML = `<div class="empty">没有命中。换个说法试试，例如只输入核心现象词。</div>`;
      return;
    }
    box.innerHTML = hits.map((h) => {
      const e = h.event;
      return `<div class="kb-hit" data-id="${e.id}" data-kind="${esc(h.kind)}">
        <div class="kb-hit-top">
          <span class="kb-kind ${esc(h.kind)}">${esc(h.kind_label)}</span>
          <span class="d">${esc(e.d || "—")}</span>
          <span>${esc(e.station || "—")}</span>
          <span class="tag ${e.side === "外部" ? "SC" : "N"}" style="font-size:9.5px">${esc(e.side || "—")}</span>
          <div class="spacer"></div>
          <span>${esc(e.customer || "—")}</span>
        </div>
        <div class="kb-hit-text">${markTerms(esc(h.text), KB.q)}</div>
        <div class="kb-hit-meta">
          <span>${esc(e.category_group || "未分类")}</span>
          ${e.action ? `<span>处置：${esc(String(e.action).slice(0, 40))}</span>` : ""}
        </div>
      </div>`;
    }).join("");
    $$("#kbResults .kb-hit").forEach((el) => {
      el.onclick = () => openKbEvent(Number(el.dataset.id));
    });
  }

  async function openKbEvent(id) {
    try {
      const r = await api("kb/event/" + id);
      const e = r.event;
      $("#drawerKicker").textContent = `${e.d || "日期不详"} · ${e.station || ""} · ${e.category_group || ""}`;
      $("#drawerTitle").textContent = String(e.symptom || "").slice(0, 26) + (String(e.symptom || "").length > 26 ? "…" : "");

      const kv = (k, v) => `<div class="kv"><span class="k">${esc(k)}</span><span class="v">${v}</span></div>`;
      const block = (title, text, empty) => `
        <div class="dsec"><h4>${esc(title)}</h4>
          <div class="narrative${text && text.length > 1 ? "" : " empty-block"}">${
            text && text.length > 1 ? esc(text) : `<span class="muted">${esc(empty)}</span>`}</div>
        </div>`;

      $("#drawerBody").innerHTML = `
        <div class="dsec" style="display:flex;gap:8px;flex-wrap:wrap">
          <a class="btn sm primary" href="#" id="kbMakeReport">生成该问题报告</a>
          <a class="btn sm" href="#" id="kbFindSim">找相似问题的处置方案</a>
        </div>

        <div class="dsec"><h4>基本信息</h4>
          <div class="kv-grid">
            ${kv("订单号", esc(e.order_no || "—"))}
            ${kv("订单量", e.order_qty ? num(e.order_qty) + " 张" : "—")}
            ${kv("不良数量", e.qty_defect !== null && e.qty_defect !== undefined ? num(e.qty_defect) + " 张" : esc(e.qty_raw || "—"))}
            ${kv("数量可信度", esc(e.qty_kind || "—"))}
            ${kv("班次", esc(e.shift || "—"))}
            ${kv("异常类型", esc(e.side || "—"))}
            ${kv("类别（原始填写）", esc(e.category_raw || "空"))}
            ${kv("类别（归并）", esc(e.category_group || "—"))}
          </div>
        </div>

        ${block("问题描述", e.symptom, "未填写")}
        ${block("原因分析", e.cause, "未填写")}
        ${block("处理结果", e.action, "未填写")}
        ${block("改善措施", e.measure, "未记录 —— 这条记录无法用于知识沉淀")}

        <div class="dsec"><h4>闭环与责任人</h4>
          <div class="kv-grid">
            ${kv("反馈人", esc(e.reporter || "—"))}
            ${kv("确认人", esc(e.confirmer || "—"))}
            ${kv("责任人", esc(e.owner || "—"))}
            ${kv("确认签名", esc(e.verifier || "—"))}
            ${kv("验收日期", esc(e.verified || "—"))}
          </div>
        </div>

        ${r.related.length ? `<div class="dsec"><h4>相关事件 <span class="hint">${r.related.length} 条</span></h4>
          <table class="mini-tbl"><thead><tr><th>日期</th><th>工位</th><th>现象</th><th>处置</th></tr></thead>
          <tbody>${r.related.map((x) => `<tr>
            <td class="mono">${esc(x.d || "—")}</td><td>${esc(x.station || "—")}</td>
            <td>${esc(String(x.symptom || "").slice(0, 30))}</td>
            <td class="muted">${esc(String(x.action || "").slice(0, 24))}</td>
          </tr>`).join("")}</tbody></table></div>` : ""}`;

      $("#drawer").hidden = false;
      $("#drawerMask").hidden = false;
      $("#drawerBody").scrollTop = 0;
      $("#kbMakeReport").onclick = (ev) => { ev.preventDefault(); closeDrawer(); kbReport("event", { id }); };
      $("#kbFindSim").onclick = (ev) => { ev.preventDefault(); closeDrawer(); kbReport("solution", { event_id: id }); };
    } catch (e) { toast(e.message, "err"); }
  }

  function handleDeepLink(h) {
    if (!h.key) return;
    if (h.v === "kb" && h.key.indexOf("report/") === 0) {
      const p = h.key.split("/");
      if (p[1] === "annual") return kbReport("annual", { year: p[2] });
      if (p[1] === "event") return kbReport("event", { id: Number(p[2]) });
      if (p[1] === "solution") return kbReport("solution", { q: decodeURIComponent(p.slice(2).join("/") || "") });
      return;
    }
    openItem(h.key);
  }

  async function kbReport(kind, opts = {}) {
    let url = "", exportUrl = "";
    if (kind === "annual") {
      const y = opts.year || $("#kbYear").value ||
        (KB.stats && KB.stats.years.length ? KB.stats.years[KB.stats.years.length - 1] : new Date().getFullYear());
      url = `kb/report/annual?year=${y}`;
      exportUrl = url + "&format=md";
    } else if (kind === "solution") {
      const qs = new URLSearchParams();
      if (opts.event_id) qs.set("event_id", opts.event_id);
      else qs.set("q", opts.q || KB.q || $("#kbQuery").value.trim());
      url = "kb/report/solution?" + qs.toString();
      exportUrl = url + "&format=md";
    } else if (kind === "event") {
      url = `kb/report/event/${opts.id}`;
      exportUrl = url + "?format=md";
    }
    try {
      const r = await api(url);
      $("#kbResultHint").textContent = "";
      $("#kbResultsPanel").hidden = true;
      $("#kbReportPanel").hidden = false;
      $("#kbReportTitle").textContent = r.title;
      $("#kbReportBody").innerHTML = r.html;
      $("#btnKbExport").href = "/api/" + exportUrl;
      $("#kbReportPanel").scrollIntoView({ behavior: "smooth", block: "start" });
    } catch (e) { toast("报告生成失败：" + e.message, "err"); }
  }

  function importKb() {
    const input = document.createElement("input");
    input.type = "file";
    input.accept = ".xlsx,.xls";
    input.onchange = async () => {
      const f = input.files[0];
      if (!f) return;
      const b64 = bytesToB64(new Uint8Array(await f.arrayBuffer()));
      toast("正在解析 " + f.name + " …");
      try {
        const r = await api("kb/import", { method: "POST", body: { filename: f.name, content_base64: b64 } });
        toast(`导入完成：新增 ${r.inserted} 条，重复 ${r.duplicated} 条，跳过 ${r.skipped} 条`, r.error_count ? "" : "ok");
        $("#kbYear").innerHTML = ""; $("#kbCat").innerHTML = ""; $("#kbStation").innerHTML = "";
        KB.hits = [];
        await renderKb();
      } catch (e) { toast("导入失败：" + e.message, "err"); }
    };
    input.click();
  }

  // ================================================================== 设置
  function renderSettings() {
    const c = (S.boot && S.boot.llm) || {};
    $("#llmBase").value = c.base_url || "";
    $("#llmModel").value = c.model || "";
    $("#llmKey").value = "";
    $("#llmKey").placeholder = c.has_key ? ("当前已配置：" + (c.key_masked || "••••")) : "sk-…（留空则不修改）";
    $("#llmEnabled").checked = !!c.enabled;
    $("#llmNote").innerHTML = c.ready
      ? `大模型已启用（${esc(c.model)}）。运行评估时选择「大模型增强」即可获得根因假设与额外措施；不改变风险分。`
      : `当前未接入大模型，全部结论由规则引擎生成。<br>填入任意 OpenAI 兼容接口（DeepSeek / 通义 / 本地 vLLM 等）即可启用增强。未启用时评估按钮仍可正常使用。`;

    $("#btnSaveLlm").onclick = async () => {
      try {
        const body = {
          base_url: $("#llmBase").value.trim(),
          model: $("#llmModel").value.trim(),
          enabled: $("#llmEnabled").checked,
        };
        const k = $("#llmKey").value.trim();
        if (k) body.api_key = k;
        const r = await api("config/llm", { method: "POST", body });
        S.boot.llm = r;
        renderSettings();
        renderShell();
        toast("已保存", "ok");
      } catch (e) { toast(e.message, "err"); }
    };
    $("#btnTestLlm").onclick = async () => {
      const b = $("#btnTestLlm");
      b.disabled = true; b.innerHTML = '<span class="loading"></span> 测试中…';
      try {
        const r = await api("config/llm/test", { method: "POST", body: {} });
        toast("连接正常：" + (r.model || ""), "ok");
      } catch (e) {
        toast("连接失败：" + e.message, "err");
      } finally { b.disabled = false; b.textContent = "测试连接"; }
    };
    $("#btnClearKey").onclick = async () => {
      try {
        await api("config/llm", { method: "POST", body: { clear_key: true, enabled: false } });
        S.boot.llm = await api("config/llm");
        renderSettings(); renderShell();
        toast("已清除 Key", "ok");
      } catch (e) { toast(e.message, "err"); }
    };
  }

  // ================================================================== 事件
  function bindGlobal() {
    $$("#nav .nav-item").forEach((b) => { b.onclick = () => switchView(b.dataset.view); });
    $("#drawerClose").onclick = closeDrawer;
    $("#drawerMask").onclick = closeDrawer;
    $("#btnKbSearch").onclick = () => kbSearch($("#kbQuery").value.trim());
    $("#kbQuery").addEventListener("keydown", (e) => {
      if (e.key === "Enter") kbSearch($("#kbQuery").value.trim());
    });
    $("#btnKbImport").onclick = importKb;
    $("#btnKbAnnual").onclick = () => kbReport("annual");
    $("#btnKbSolution").onclick = () => {
      const q = $("#kbQuery").value.trim();
      if (!q) return toast("先在搜索框里输入一个问题描述，例如「磁条偏移」", "err");
      kbReport("solution", { q });
    };
    $("#btnKbBack").onclick = () => {
      $("#kbReportPanel").hidden = true;
      $("#kbResultsPanel").hidden = false;
    };
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") closeDrawer();
    });
    window.addEventListener("hashchange", () => {
      const h = parseHash();
      if (h.v && VIEW_META[h.v]) {
        switchView(h.v);
        if (h.key) handleDeepLink(h);
      }
    });
    window.addEventListener("resize", () => {
      if (S.view === "overview" && S.overview) lineChart($("#ovTrend"), S.overview.series);
    });
  }

  boot();
})();
