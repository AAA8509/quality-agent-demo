# -*- coding: utf-8 -*-
"""知识库核心：异常事件入库、归一化、检索。

设计要点（全部来自真实数据的约束）：
  * 事件即知识：一条异常记录本身就是一条可检索的知识单元，不做文档切片。
  * 结构强于语义：分类/客户/工位/日期过滤，比向量检索更准也更可控。
  * 同义词是真问题：车间里"磁条偏移/磁道错位/磁条位置偏差"是一件事，必须先归一。
  * "类别"是自由文本框（约 300 种取值，还有人名），所以归并到 10 个受控大类，
    原文照样保留。
"""
import hashlib
import io
import json
import os
import re
import sqlite3
import threading
import time
from collections import Counter, defaultdict
from datetime import datetime

DB_PATH = os.environ.get("QA_DB") or os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "quality.db")

_lock = threading.RLock()
_conn = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS kb_events (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    src_file     TEXT,
    src_row      INTEGER,
    d            TEXT,
    d_raw        TEXT,
    y            INTEGER,
    m            INTEGER,
    shift        TEXT,
    station      TEXT,
    station_group TEXT,
    station_raw  TEXT,
    order_no     TEXT,
    order_qty    REAL,
    qty_defect   REAL,
    qty_raw      TEXT,
    qty_kind     TEXT,
    customer     TEXT,
    symptom      TEXT,
    cause        TEXT,
    action       TEXT,
    measure      TEXT,
    side         TEXT,
    category     TEXT,
    category_group TEXT,
    category_raw TEXT,
    reporter     TEXT,
    confirmer    TEXT,
    owner        TEXT,
    verifier     TEXT,
    verified     TEXT,
    tags         TEXT,
    dedup        TEXT UNIQUE,
    created_at   TEXT
);
CREATE INDEX IF NOT EXISTS ix_kb_y ON kb_events (y, m);
CREATE INDEX IF NOT EXISTS ix_kb_station ON kb_events (station);
CREATE INDEX IF NOT EXISTS ix_kb_cat ON kb_events (category_group);
CREATE INDEX IF NOT EXISTS ix_kb_customer ON kb_events (customer);

CREATE TABLE IF NOT EXISTS kb_snippets (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id INTEGER NOT NULL,
    kind     TEXT NOT NULL,
    text     TEXT NOT NULL,
    norm     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_kb_snip_event ON kb_snippets (event_id);
CREATE INDEX IF NOT EXISTS ix_kb_snip_kind ON kb_snippets (kind);
"""

KIND_LABEL = {"symptom": "现象", "cause": "原因", "action": "处置", "measure": "改善措施"}


def conn():
    global _conn
    if _conn is None:
        os.makedirs(os.path.dirname(os.path.abspath(DB_PATH)), exist_ok=True)
        _conn = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=20)
        _conn.row_factory = sqlite3.Row
        with _lock:
            _conn.executescript(SCHEMA)
            _conn.commit()
    return _conn


# ---------------------------------------------------------------- 归一化
# 同义词 → 规范词。检索前对文本做替换，这样"磁条偏移"和"磁道错位"能互相命中。
SYNONYMS = [
    (["磁条", "磁道", "写磁", "刷磁", "磁条偏移", "磁道错位"], "磁条"),
    (["芯片", "IC", "模块", "触点"], "芯片"),
    (["卡号", "卡面卡号", "账号"], "卡号"),
    (["偏移", "错位", "偏差", "跑位", "位置错误", "位置有偏差"], "错位"),
    (["刮伤", "划伤", "刮花", "擦伤", "刮痕", "划痕"], "划伤"),
    (["烫色", "烫金", "烫印"], "烫色"),
    (["重影", "重印", "叠印"], "重影"),
    (["少卡", "短少", "缺卡", "少装", "少数量"], "少卡"),
    (["多卡", "多张", "多装", "数量多"], "多卡"),
    (["放行", "特采", "让步接收", "正常流转", "可接受"], "放行"),
    (["返工", "重做", "返修", "重印", "重新打印"], "返工"),
    (["报废", "作废", "销毁"], "报废"),
    (["补数", "补卡", "补发", "补做", "补印"], "补数"),
    (["来料", "来料不良", "供卡", "卡体", "卡基", "封装"], "来料"),
    (["标签", "条码", "条形码"], "标签"),
]

_TOKEN_RE = re.compile(r"[a-z0-9]+|[\u4e00-\u9fa5]+")


def norm_text(text):
    """统一同义词 + 去噪，用于建索引和查询。"""
    s = str(text or "").lower()
    s = re.sub(r"[\s\u3000]+", "", s)
    for variants, canon in SYNONYMS:
        for v in variants:
            s = s.replace(v.lower(), canon)
    return s


def tokens(text):
    """中文按二元组切，英文数字整体保留。"""
    out = []
    for run in _TOKEN_RE.findall(norm_text(text)):
        if run.isascii():
            out.append(run)
        else:
            if len(run) == 1:
                out.append(run)
            for i in range(len(run) - 1):
                out.append(run[i:i + 2])
    return out


STATION_ZH = {
    "日卡": "日卡", "邮封": "邮封", "批卡": "批卡", "标签房": "标签房", "检卡机": "检卡机",
    "外包": "外包", "样卡": "样卡", "质量": "质量", "客户反馈": "客户反馈", "封装": "封装",
    "印刷": "印刷", "数据": "数据中心", "技术": "技术支撑", "包装": "包装", "物料": "物料区",
    "金库": "金库", "退件": "退件房", "排序机": "排序机", "彩照": "彩照", "卡库机": "卡库机",
    "门禁": "门禁",
}


def norm_station(raw):
    """398 种写法 → (归一工位, 分组)。MX/MS 只统一写法，不臆断设备语义。"""
    s = str(raw or "").strip()
    if s in ("", "/", "\\", "-", "无", "None"):
        return ("未记录", "未记录")
    up = s.upper().replace(" ", "")
    m = re.match(r"^(MXD|MX|MS|PAI)[A-Z0-9]*?[-_]?0*(\d+)$", up)
    if m:
        return (f"{m.group(1)}-{m.group(2)}", "个人化设备")
    if "OQC" in up:
        return ("OQC", "终检")
    for k, v in STATION_ZH.items():
        if k in s:
            return (v, "工位/环节")
    if re.match(r"^\d+#?$", s):
        return (s.rstrip("#") + "#", "编号工位")
    return (s[:14], "其他")


SIDE_MAP = {"外部制程": "外部", "外部问题": "外部", "客户反馈": "客户",
            "内部问题": "内部", "内部制程": "内部"}


def norm_side(raw):
    s = str(raw or "").strip()
    if not s or s in ("/", "\\"):
        return "未标注"
    if s in SIDE_MAP:
        return SIDE_MAP[s]
    if "外部" in s and "内部" in s:
        return "外部+内部"
    if "外部" in s:
        return "外部"
    if "内部" in s:
        return "内部"
    if "客户" in s or "反馈" in s:
        return "客户"
    return "其他"


# 类别归并：约 300 种自由文本 → 10 个受控大类（按顺序匹配，先具体后笼统）
CATEGORY_RULES = [
    ("来料/物料", ["来料", "供卡", "卡体", "卡基", "混料", "物料", "辅料", "材料",
                   "芯片异常", "模块", "封装", "凹刻带", "送料"]),
    ("检测/检验", ["检测", "检验", "抽检", "首检", "在线检测", "扫描"]),
    ("数量/核对", ["少卡", "多卡", "不对数", "数量", "重卡", "跳卡", "丢卡", "丟卡",
                   "漏单", "重单", "漏发", "清单", "多装", "少装", "包双卡", "配对"]),
    ("包装/物流", ["包装", "邮封", "邮寄", "邮局", "发货", "退件", "面单", "装箱",
                   "装错箱", "装错盒", "盒子", "箱", "地址", "入库", "仓库", "装封", "排序"]),
    ("外观/印刷", ["外观", "印刷", "打印", "烫色", "重影", "版面", "色带", "照片",
                   "图案", "凹刻", "标签", "印刷不良"]),
    ("设备/工具", ["设备", "工具", "检卡机", "数卡器", "刷磁器", "卡库机", "彩照",
                   "门禁", "电脑", "网卡", "硬件"]),
    ("数据/系统", ["软件", "系统", "数据", "模板", "模版", "配置", "索引", "文件",
                   "报表", "报告", "网络", "加密机", "密钥", "激活", "ATR", "服务器",
                   "程序", "代码", "格式", "传输", "下发", "上传", "回盘", "推单"]),
    ("工艺/操作", ["工艺", "操作", "变更", "个人化", "磁道", "写磁", "刷磁", "错位",
                   "混卡", "混批次", "用错", "手工", "尺寸", "弯曲", "电性能", "频率"]),
    ("客户/订单", ["客户", "订单", "联社", "需求", "PMC", "客服"]),
    ("其他", []),
]


def norm_category(raw):
    s = re.sub(r"\s+", " ", str(raw or "")).strip()
    if not s or s in ("/", "\\", "-"):
        return ("未分类", "未分类")
    for group, kws in CATEGORY_RULES:
        for k in kws:
            if k in s:
                return (s[:30], group)
    return (s[:30], "其他")


ACTION_RULES = [
    ("反馈上游", ["反馈", "通知", "联系", "已告知", "报备"]),
    ("报废", ["报废", "作废", "销毁"]),
    ("放行", ["放行", "可接受", "让步", "特采", "正常流转"]),
    ("返工", ["返工", "重做", "返修", "重印", "重新", "补印"]),
    ("补数", ["补数", "补卡", "补发", "补做"]),
    ("退回", ["退回", "退料", "退库", "退还"]),
    ("复检", ["复检", "全检", "重检", "复测", "抽检"]),
]


def action_tags(text):
    t = str(text or "")
    if not t or t in ("/", "\\"):
        return []
    return [name for name, kws in ACTION_RULES if any(k in t for k in kws)]


def parse_date(raw):
    m = re.search(r"(\d{4})[.\-/年](\d{1,2})[.\-/月](\d{1,2})", str(raw or ""))
    if not m:
        return None
    y, mo, d = (int(x) for x in m.groups())
    if not (2000 <= y <= 2100 and 1 <= mo <= 12 and 1 <= d <= 31):
        return None
    return f"{y:04d}-{mo:02d}-{d:02d}"


def parse_qty(raw):
    """不良数量混杂：数字 / '部分卡体' / '1\\n1'（多批各 1 张）/ '200/1盒'。"""
    s = str(raw or "").strip()
    if not s or s in ("/", "\\", "-", "None"):
        return (None, "空")
    try:
        return (float(s), "数字")
    except ValueError:
        pass
    nums = re.findall(r"\d+(?:\.\d+)?", s)
    if nums and re.fullmatch(r"[\d\s\n./、,，盒张]+", s):
        return (sum(float(n) for n in nums), "多值合计")
    if "部分" in s:
        return (None, "部分")
    return (None, "文字")


def clean(t, limit=800):
    s = re.sub(r"[\u3000]+", " ", str(t or "")).strip()
    return s[:limit]


def dedup_key(d, order_no, symptom):
    raw = f"{d or ''}|{order_no or ''}|{norm_text(symptom)[:80]}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- 入库
HEADER_FIELDS = [
    ("生产日期", "d_raw"), ("班次", "shift"), ("设备号", "station_raw"), ("订单号", "order_no"),
    ("订单量", "order_qty_raw"), ("不良数量", "qty_raw"), ("品名", "customer"),
    ("异常问题详细描述", "symptom"), ("异常描述", "symptom"),
    ("原因分析", "cause"), ("处理结果", "action"), ("改善措施", "measure"),
    ("异常类型", "side_raw"), ("类别", "category_raw"),
    ("反馈人", "reporter"), ("确认人", "confirmer"), ("责任人", "owner"),
    ("确认签名", "verifier"), ("验收日期", "verified"),
]


def _clean_label(v):
    """表头清洗：去掉括号及其内容、所有空白。'订单量\\n（张）' → '订单量'。"""
    s = str(v or "")
    s = re.sub(r"[（(][^）)]*[）)]", "", s)
    return re.sub(r"[\s\u3000]+", "", s)


def _map_columns(header_rows):
    """在两行表头里按标签找列；返回 {字段: 列下标}。

    只做「清洗后完全相等」的匹配：两行表头里有「交接」「验收」这种组标签，
    用 startswith 会把「验收」错配到「验收日期」上去。
    """
    out = {}
    for row in header_rows:
        for idx, cell in enumerate(row):
            lab = _clean_label(cell)
            if not lab:
                continue
            for want, field in HEADER_FIELDS:
                if field in out:
                    continue
                if lab == _clean_label(want):
                    out[field] = idx
                    break
    return out


def read_excel(raw, filename=""):
    """读取异常登记表，返回 (rows_dict, meta)。兼容两行表头与列顺序变化。"""
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(raw), data_only=True, read_only=True)
    ws = wb[wb.sheetnames[0]]
    sheet_title = ws.title
    all_rows = [list(r) for r in ws.iter_rows(values_only=True)]
    wb.close()

    hdr_idx = None
    for i, row in enumerate(all_rows[:8]):
        labels = [_clean_label(c) for c in row]
        if any(l.startswith("生产日期") for l in labels) and any(l.startswith("异常") for l in labels):
            hdr_idx = i
            break
    if hdr_idx is None:
        raise ValueError("没找到表头行（应包含「生产日期」「异常问题详细描述」等列）")

    header_rows = [all_rows[hdr_idx]]
    if hdr_idx + 1 < len(all_rows):
        header_rows.append(all_rows[hdr_idx + 1])   # 第二行是 反馈人/确认人/责任人/确认签名/验收日期
    cmap = _map_columns(header_rows)

    records = []
    for r in all_rows[hdr_idx + 2:]:
        if not any(v not in (None, "") for v in r):
            continue
        rec = {}
        for field, idx in cmap.items():
            rec[field] = r[idx] if idx < len(r) else None
        if not any(v not in (None, "") for v in rec.values()):
            continue
        records.append(rec)

    missing = [f for f in ("d_raw", "symptom") if f not in cmap]
    if missing:
        raise ValueError(f"缺少必需列：{missing}")

    meta = {"sheet": sheet_title, "header_row": hdr_idx + 1,
            "columns": {k: v + 1 for k, v in sorted(cmap.items(), key=lambda x: x[1])}}
    return records, meta


def ingest_excel(raw, filename="", actor="user"):
    """导入一份异常登记表。按 (日期|订单号|描述) 去重，支持增量。"""
    records, meta = read_excel(raw, filename)
    return ingest_records(records, filename, meta, actor=actor)


def ingest_seed(n=1500):
    """装入内置脱敏样例（云端演示站用，不含任何真实客户/人员信息）。"""
    from . import kb_seed
    records = kb_seed.generate(n)
    return ingest_records(records, "内置脱敏样例", {"sheet": "seed", "generated": True},
                          actor="system")


def ingest_records(records, filename="", meta=None, actor="user"):
    c = conn()
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    inserted = dup = skipped = 0
    errors = []

    with _lock:
        for i, rec in enumerate(records, start=2):
            try:
                symptom = clean(rec.get("symptom"))
                if not symptom:
                    skipped += 1
                    continue
                d = parse_date(rec.get("d_raw"))
                order_no = clean(rec.get("order_no"), 40) or ""
                key = dedup_key(d, order_no, symptom)
                exists = c.execute("SELECT 1 FROM kb_events WHERE dedup = ?", (key,)).fetchone()
                if exists:
                    dup += 1
                    continue

                station, sgroup = norm_station(rec.get("station_raw"))
                cat_raw, cgroup = norm_category(rec.get("category_raw"))
                qty, qkind = parse_qty(rec.get("qty_raw"))
                try:
                    oqty = float(str(rec.get("order_qty_raw") or "").strip().replace(",", ""))
                except (TypeError, ValueError):
                    oqty = None
                # 数量合理性标记：很多记录把订单量误填进不良数量，或者单位混用（张/万张）
                if qty is not None and oqty and oqty > 0:
                    if qty == oqty:
                        qkind = "整单（疑似误填）"
                    elif qty > oqty:
                        qkind = "超出订单量"
                act = clean(rec.get("action"))
                cur = c.execute(
                    "INSERT INTO kb_events (src_file,src_row,d,d_raw,y,m,shift,station,"
                    "station_group,station_raw,order_no,order_qty,qty_defect,qty_raw,qty_kind,"
                    "customer,symptom,cause,action,measure,side,category,category_group,"
                    "category_raw,reporter,confirmer,owner,verifier,verified,tags,dedup,created_at)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (filename, i, d, clean(rec.get("d_raw"), 30),
                     int(d[:4]) if d else None, int(d[5:7]) if d else None,
                     clean(rec.get("shift"), 10) or "未记录", station, sgroup,
                     clean(rec.get("station_raw"), 30), order_no, oqty, qty,
                     clean(rec.get("qty_raw"), 30), qkind, clean(rec.get("customer"), 40),
                     symptom, clean(rec.get("cause")), act, clean(rec.get("measure")),
                     norm_side(rec.get("side_raw")), cat_raw[0], cgroup, cat_raw[0],
                     clean(rec.get("reporter"), 30), clean(rec.get("confirmer"), 30),
                     clean(rec.get("owner"), 30), clean(rec.get("verifier"), 30),
                     clean(rec.get("verified"), 30),
                     json.dumps(action_tags(act), ensure_ascii=False), key, now))
                eid = cur.lastrowid
                _add_snippets(c, eid, symptom=symptom, cause=rec.get("cause"),
                              action=act, measure=rec.get("measure"))
                inserted += 1
            except Exception as e:                       # 单行失败不拖垮整批
                errors.append({"row": i, "error": str(e)[:120]})
        c.commit()

    invalidate_index()
    return {"ok": True, "file": filename, "meta": meta,
            "total_rows": len(records), "inserted": inserted,
            "duplicated": dup, "skipped": skipped,
            "error_count": len(errors), "errors": errors[:20]}


def _add_snippets(c, event_id, **fields):
    for kind, text in fields.items():
        t = clean(text, 500)
        if not t or t in ("/", "\\", "-"):
            continue
        if len(t) < 2:
            continue
        c.execute("INSERT INTO kb_snippets (event_id, kind, text, norm) VALUES (?,?,?,?)",
                  (event_id, kind, t, norm_text(t)))


# ---------------------------------------------------------------- 检索
_index = {"stamp": 0, "postings": None, "lens": None, "n": 0, "avgdl": 0.0, "snip": None}


def invalidate_index():
    _index["stamp"] = 0


def _build_index():
    c = conn()
    rows = c.execute("SELECT s.id, s.event_id, s.kind, s.text, s.norm, e.y, e.station, "
                     "e.category_group, e.customer, e.side FROM kb_snippets s "
                     "JOIN kb_events e ON e.id = s.event_id").fetchall()
    postings = defaultdict(list)
    lens, meta = {}, {}
    for r in rows:
        sid = r["id"]
        toks = tokens(r["norm"])
        if not toks:
            continue
        tf = Counter(toks)
        lens[sid] = len(toks)
        meta[sid] = {"event_id": r["event_id"], "kind": r["kind"], "text": r["text"],
                     "y": r["y"], "station": r["station"], "cat": r["category_group"],
                     "customer": r["customer"], "side": r["side"]}
        for t, n in tf.items():
            postings[t].append((sid, n))
    _index.update({
        "stamp": time.time(), "postings": postings, "lens": lens, "meta": meta,
        "n": len(lens), "avgdl": (sum(lens.values()) / len(lens)) if lens else 0.0,
    })


def _ensure_index():
    if not _index["stamp"]:
        with _lock:
            if not _index["stamp"]:
                _build_index()


K1, B = 1.5, 0.75


def search(query="", year=None, category=None, station=None, side=None,
           kinds=None, limit=30):
    """混合检索：分词 BM25 打分 + 结构化过滤。"""
    _ensure_index()
    c = conn()
    postings, lens = _index["postings"], _index["lens"]
    meta, n, avgdl = _index["meta"], _index["n"], _index["avgdl"]

    scores = defaultdict(float)
    q_toks = tokens(query) if query else []
    for t in q_toks:
        plist = postings.get(t)
        if not plist:
            continue
        df = len(plist)
        idf = ((n - df + 0.5) / (df + 0.5)) ** 2 if df else 0
        for sid, tf in plist:
            dl = lens.get(sid, 1)
            denom = tf + K1 * (1 - B + B * dl / max(avgdl, 1))
            scores[sid] += idf * (tf * (K1 + 1)) / denom

    if not q_toks:                       # 无查询词 → 按时间倒序取最近
        rows = c.execute(
            "SELECT s.id FROM kb_snippets s JOIN kb_events e ON e.id = s.event_id "
            "WHERE s.kind = 'symptom' ORDER BY e.d DESC LIMIT ?", (limit * 3,)).fetchall()
        cand = [r["id"] for r in rows]
        ranked = [(sid, 0.0) for sid in cand]
    else:
        ranked = sorted(scores.items(), key=lambda x: -x[1])[:limit * 6]

    out = []
    for sid, sc in ranked:
        m = meta.get(sid)
        if not m:
            continue
        if year and m["y"] != year:
            continue
        if category and m["cat"] != category:
            continue
        if station and m["station"] != station:
            continue
        if side and m["side"] != side:
            continue
        if kinds and m["kind"] not in kinds:
            continue
        ev = c.execute("SELECT * FROM kb_events WHERE id = ?", (m["event_id"],)).fetchone()
        if not ev:
            continue
        out.append({"score": round(sc, 4), "snippet_id": sid, "kind": m["kind"],
                    "kind_label": KIND_LABEL.get(m["kind"], m["kind"]),
                    "text": m["text"], "event": dict(ev)})
        if len(out) >= limit:
            break
    return out


def stats():
    c = conn()
    q = lambda s, *a: c.execute(s, a).fetchone()[0]
    total = q("SELECT COUNT(*) FROM kb_events")
    if not total:
        return {"total": 0}
    with_measure = q("SELECT COUNT(*) FROM kb_events WHERE LENGTH(TRIM(COALESCE(measure,''))) > 1")
    with_cause = q("SELECT COUNT(*) FROM kb_events WHERE LENGTH(TRIM(COALESCE(cause,''))) > 2")
    with_owner = q("SELECT COUNT(*) FROM kb_events WHERE LENGTH(TRIM(COALESCE(owner,''))) > 0 "
                   "AND owner NOT IN ('/','\\')")
    yrs = [r[0] for r in c.execute(
        "SELECT y FROM kb_events WHERE y IS NOT NULL GROUP BY y ORDER BY y").fetchall()]
    cats = [{"group": r[0], "n": r[1]} for r in c.execute(
        "SELECT category_group, COUNT(*) FROM kb_events GROUP BY category_group "
        "ORDER BY 2 DESC").fetchall()]
    stations = [{"station": r[0], "group": r[1], "n": r[2]} for r in c.execute(
        "SELECT station, station_group, COUNT(*) FROM kb_events GROUP BY station "
        "ORDER BY 3 DESC LIMIT 30").fetchall()]
    snippets = q("SELECT COUNT(*) FROM kb_snippets")
    return {"total": total, "years": yrs, "with_measure": with_measure,
            "with_cause": with_cause, "with_owner": with_owner,
            "categories": cats, "stations": stations, "snippets": snippets,
            "measure_rate": round(with_measure / total, 3),
            "owner_rate": round(with_owner / total, 3)}


def get_event(event_id):
    c = conn()
    r = c.execute("SELECT * FROM kb_events WHERE id = ?", (event_id,)).fetchone()
    if not r:
        return None
    ev = dict(r)
    ev["tags"] = json.loads(ev.get("tags") or "[]")
    sibs = c.execute(
        "SELECT * FROM kb_events WHERE id != ? AND (order_no = ? OR "
        "(customer = ? AND station = ? AND d BETWEEN date(?, '-30 day') AND date(?, '+30 day'))) "
        "ORDER BY ABS(julianday(d) - julianday(?)) LIMIT 8",
        (event_id, ev["order_no"], ev["customer"], ev["station"],
         ev["d"], ev["d"], ev["d"])).fetchall()
    return {"event": ev, "related": [dict(x) for x in sibs]}
