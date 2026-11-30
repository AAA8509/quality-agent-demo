# -*- coding: utf-8 -*-
"""数据导入：CSV / Excel → 标准化行。

原则：宽松导入、严格校验。
  * 列名接受中文标签或英文字段名，顺序无所谓；
  * 缺列只警告不致命（下游统计会退化为"未知"）；
  * 缺主键、主键重复、无法解析的行 → 计入错误明细，不静默丢弃。
"""
import csv
import io
import re

from .domain import DATASETS


def _norm(s):
    return re.sub(r"\s+", "", str(s or "")).strip().lower()


def field_map(kind):
    """{标准化表头: 字段名}，中英双语都认。"""
    cols = DATASETS[kind]["columns"]
    m = {}
    for name, label, _t in cols:
        m[_norm(name)] = name
        m[_norm(label)] = name
    return m


def detect_encoding(raw):
    for enc in ("utf-8-sig", "utf-8", "gb18030", "gbk"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace"), "utf-8(replace)"


def read_table(filename, raw):
    """返回 (headers, rows_of_lists, meta)"""
    name = (filename or "").lower()
    if name.endswith((".xlsx", ".xlsm", ".xls")):
        try:
            from openpyxl import load_workbook
        except ImportError:
            raise ValueError("环境缺少 openpyxl，无法解析 Excel，请改用 CSV")
        wb = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
        ws = wb[wb.sheetnames[0]]
        rows = list(ws.iter_rows(values_only=True))
        if not rows:
            return [], [], {"sheet": ws.title, "encoding": "xlsx"}
        headers = [str(c) if c is not None else "" for c in rows[0]]
        body = [[c for c in r] for r in rows[1:]]
        # 去掉全空行
        body = [r for r in body if any(c not in (None, "") for c in r)]
        return headers, body, {"sheet": ws.title, "encoding": "xlsx"}
    text, enc = detect_encoding(raw)
    reader = csv.reader(io.StringIO(text))
    rows = [r for r in reader if any(str(c).strip() for c in r)]
    if not rows:
        return [], [], {"encoding": enc}
    return rows[0], rows[1:], {"encoding": enc}


def _coerce(value, typ):
    if value is None:
        return None
    s = str(value).strip()
    if s == "" or s.lower() in ("none", "null", "nan", "nat"):
        return None
    if typ == "int":
        try:
            return int(float(s.replace(",", "")))
        except ValueError:
            return None
    if typ == "float":
        try:
            return float(s.replace(",", "").replace("%", ""))
        except ValueError:
            return None
    if typ in ("date", "datetime"):
        return s
    return s


def parse(kind, filename, raw):
    if kind not in DATASETS:
        raise ValueError(f"未知数据集: {kind}")
    spec = DATASETS[kind]
    cols = spec["columns"]
    types = {c[0]: c[2] for c in cols}
    labels = {c[0]: c[1] for c in cols}
    fmap = field_map(kind)
    pk = spec["pk"]

    headers, body, meta = read_table(filename, raw)
    if not headers:
        return [], {"ok": False, "error": "文件为空或没有表头", "meta": meta}

    mapping = []       # 每列 -> 字段名 or None
    unknown = []
    for h in headers:
        key = _norm(h)
        f = fmap.get(key)
        if f and f not in mapping:
            mapping.append(f)
        else:
            mapping.append(None)
            if str(h).strip():
                unknown.append(str(h))

    found = [f for f in mapping if f]
    missing = [f for f in types if f not in found]

    rows, errors, seen = [], [], set()
    for i, raw_row in enumerate(body, start=2):
        row = {}
        bad = []
        for j, cell in enumerate(raw_row):
            f = mapping[j] if j < len(mapping) else None
            if not f:
                continue
            v = _coerce(cell, types.get(f, "text"))
            if v is None and cell not in (None, ""):
                if types.get(f) in ("int", "float", "date", "datetime"):
                    bad.append(f"{labels.get(f, f)}={cell!r}")
            row[f] = v
        key = str(row.get(pk) or "").strip()
        if not key:
            errors.append({"row": i, "error": f"缺少主键 {labels.get(pk, pk)}"})
            continue
        if key in seen:
            errors.append({"row": i, "error": f"主键重复 {key}"})
            continue
        seen.add(key)
        if bad:
            errors.append({"row": i, "error": "类型无法解析: " + "、".join(bad)})
        rows.append(row)

    return rows, {
        "ok": True,
        "kind": kind,
        "label": spec["label"],
        "rows": len(rows),
        "columns_found": len(found),
        "columns_expected": len(types),
        "missing_columns": [labels[f] for f in missing],
        "unknown_columns": unknown[:12],
        "errors": errors[:30],
        "error_count": len(errors),
        "meta": meta,
    }


def template_csv(kind):
    spec = DATASETS[kind]
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([c[1] for c in spec["columns"]])
    # 一行示例值，方便对照
    sample = {
        "text": "示例", "int": 100, "float": 0.52, "date": "2026-01-01", "datetime": "2026-01-01 08:00",
    }
    w.writerow([sample.get(c[2], "") for c in spec["columns"]])
    buf.seek(0)
    return "\ufeff" + buf.read()


def rows_to_csv(kind, rows):
    spec = DATASETS[kind]
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([c[1] for c in spec["columns"]])
    for r in rows:
        w.writerow([r.get(c[0], "") for c in spec["columns"]])
    return "\ufeff" + buf.getvalue()
