# -*- coding: utf-8 -*-
"""HTTP 服务：标准库实现，零第三方依赖。

同时承担三件事：静态页面、JSON API、文件下载（模板/导出）。
"""
import base64
import hashlib
import hmac
import json
import os
import re
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlsplit

from . import importer, kb, kb_reports, seed
from .domain import (CLASSIFY, DATASETS, DATASET_ORDER, DEFECTS, INSPECTION_STRENGTH,
                     MEASURABLE, PROCESS_STEPS)
from .engine import analytics, assess, diff as diffmod, llm, report
from .store import Store

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB_DIR = os.path.join(ROOT, "web")
# 允许用 QA_DB 指向别处：云端挂持久盘、或本地开多个互不干扰的实例
DB_PATH = os.environ.get("QA_DB") or os.path.join(ROOT, "data", "quality.db")

MIME = {
    ".html": "text/html; charset=utf-8", ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8", ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon",
    ".woff2": "font/woff2",
}

_lock = threading.RLock()
_store = None

# ---------------------------------------------------------------- 访问口令
# 设了 QA_PASSWORD 就要求口令；没设则完全开放（仅本机开发时这样用）。
COOKIE_NAME = "qa_auth"
_COOKIE_MAX_AGE = 7 * 24 * 3600


def password():
    return (os.environ.get("QA_PASSWORD") or "").strip()


def session_token():
    p = password()
    if not p:
        return ""
    return hmac.new(p.encode("utf-8"), b"qa-session-v1", hashlib.sha256).hexdigest()


def _cookie_map(handler):
    raw = handler.headers.get("Cookie") or ""
    out = {}
    for part in raw.split(";"):
        if "=" in part:
            k, v = part.strip().split("=", 1)
            out[k] = v
    return out


def is_authed(handler):
    if not password():
        return True
    return _cookie_map(handler).get(COOKIE_NAME) == session_token()


LOGIN_HTML = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>访问验证 · 质量智能体</title>
<style>
*{box-sizing:border-box}
body{margin:0;min-height:100vh;display:grid;place-items:center;background:#0c0f12;color:#dde4ea;
  font-family:-apple-system,"PingFang SC","Microsoft YaHei","Noto Sans SC",sans-serif;font-size:13px}
.card{width:344px;padding:30px 28px 24px;border-radius:14px;
  background:linear-gradient(180deg,#141c23,#10161c);border:1px solid #212b34;
  box-shadow:0 24px 60px rgba(0,0,0,.55);margin:20px}
.mark{width:38px;height:38px;border-radius:10px;display:grid;place-items:center;margin-bottom:18px;
  background:linear-gradient(145deg,#1b3a55,#12222e);border:1px solid #2b4c68;color:#4aa8ff}
h1{font-size:16.5px;margin:0 0 7px;font-weight:600;letter-spacing:.01em}
p{margin:0 0 20px;font-size:12px;line-height:1.65;color:#62707d}
input{width:100%;height:38px;padding:0 12px;border-radius:8px;font-size:14px;outline:none;
  background:#0f151b;border:1px solid #2c3843;color:#dde4ea;transition:border-color .15s}
input:focus{border-color:#3f7db3;box-shadow:0 0 0 3px rgba(74,168,255,.12)}
button{width:100%;height:38px;margin-top:12px;border-radius:8px;cursor:pointer;font-size:14px;
  font-weight:600;color:#eaf4ff;border:1px solid #3d84c9;
  background:linear-gradient(180deg,#2f74b8,#245c94);transition:background .15s}
button:hover{background:linear-gradient(180deg,#3785ce,#2a6aa8)}
.err{margin-top:12px;padding:7px 10px;border-radius:7px;font-size:12px;color:#ff9a8c;
  background:rgba(240,67,47,.09);border:1px solid rgba(240,67,47,.3)}
.foot{margin-top:20px;text-align:center;font-size:10.5px;color:#4e5b66;line-height:1.6}
</style></head><body>
<form class="card" method="post" action="/api/login">
  <div class="mark"><svg viewBox="0 0 24 24" width="20" height="20"><rect x="2.6" y="5.4" width="18.8" height="13.2" rx="2.4" fill="none" stroke="currentColor" stroke-width="1.8"/><path d="M2.6 9.6h18.8" stroke="currentColor" stroke-width="1.8"/><path d="M7.2 15.1l1.9 1.9 4-4.4" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg></div>
  <h1>质量智能体</h1>
  <p>该演示站已开启访问保护。<br>请输入访问口令后查看。</p>
  <input type="password" name="password" placeholder="访问口令" autofocus autocomplete="current-password">
  <button type="submit">进入演示</button>
  __ERR__
  <div class="foot">智能卡个人化产线 · 质量风险预警与审计 Demo</div>
</form></body></html>
"""


def store():
    global _store
    if _store is None:
        _store = Store(DB_PATH)
        _ensure_data(_store)
    return _store


def _ensure_data(st):
    if not st.latest_version("batches"):
        # 锚定到"今天"：这样演示站放几个月再打开，看到的仍是"最近半年"的数据，
        # 而不是一堆过期记录。随机种子是固定的，所以各项比率、风险分不会变。
        from datetime import date as _date
        table = seed.generate(anchor=_date.today())
        for kind in DATASET_ORDER:
            st.put_dataset(kind, table[kind], label="内置样例 v1", source="seed", actor="system")
        st.log("system", "seed.init", "demo", {"batches": len(table["batches"]),
                                               "anchor": str(_date.today())})


def _kb_hit(h):
    """检索命中：只回传前端需要的字段，避免整行事件撑爆响应。"""
    e = h["event"]
    return {
        "score": h["score"], "kind": h["kind"], "kind_label": h["kind_label"], "text": h["text"],
        "event": {k: e.get(k) for k in (
            "id", "d", "shift", "station", "station_group", "customer", "order_no",
            "category_group", "category_raw", "side", "symptom", "action", "measure",
            "qty_raw", "order_qty")},
    }


def load_table(st=None):
    st = st or store()
    table = {}
    for kind in DATASET_ORDER:
        _row, rows = st.load(kind)
        table[kind] = rows or []
    return table


# ---------------------------------------------------------------- 演示数据
def append_demo_update(st=None):
    """演示用：在现有数据上追加几条「今天发生」的记录，用来展示回溯对比。"""
    st = st or store()
    from datetime import datetime as _dt, timedelta as _td

    _row, issues = st.load("quality_issues")
    _row2, recs = st.load("inspection_records")
    _row3, batches = st.load("batches")
    issues, recs = list(issues), list(recs)
    today = _dt.now()
    bid = (batches[-1]["batch_id"] if batches else "B-DEMO-001")
    machine = (batches[-1].get("machine") if batches else "PERSO-01") or "PERSO-01"

    new_issues = [
        {"issue_id": f"QI-{today.strftime('%y%m')}-901", "found_date": today.strftime("%Y-%m-%d"),
         "batch_id": bid, "process_step": "PRINT", "defect_code": "D04",
         "defect_desc": "卡号印刷错误 / OCR 不一致", "severity": 8, "qty_affected": 23,
         "root_cause": "印刷工位光源衰减，浅色卡面 OCR 误识率上升",
         "containment": "该批补做 OCR 全检并隔离可疑卡", "corrective_action": "更换光源并重新标定阈值",
         "status": "开放", "recurrence": 2, "cost_cny": 1860.0, "owner": "高翔"},
        {"issue_id": f"QI-{today.strftime('%y%m')}-902",
         "found_date": (today - _td(days=1)).strftime("%Y-%m-%d"),
         "batch_id": bid, "process_step": "MS_ENCODE", "defect_code": "D02",
         "defect_desc": "磁条不可读 / Track 数据错误", "severity": 9, "qty_affected": 11,
         "root_cause": "编码磁头压力偏移，Track2 后半段写入不完整",
         "containment": "同批 100% 读回复测", "corrective_action": "调整磁头压力并纳入班前点检",
         "status": "开放", "recurrence": 2, "cost_cny": 2410.0, "owner": "徐明"},
    ]
    new_recs, k = [], 0
    for n in range(6):
        k += 1
        new_recs.append({
            "record_id": f"INS-9{k:05d}", "batch_id": bid, "process_step": "PRINT",
            "characteristic": "卡号OCR一致性", "inspection_type": "首件", "sample_size": 3,
            "defect_qty": 1 if n % 3 == 0 else 0, "measured_value": None, "lsl": None, "usl": None,
            "result": "NG" if n % 3 == 0 else "OK", "inspector": "周敏",
            "inspect_time": (today - _td(days=n % 4, hours=n)).strftime("%Y-%m-%d %H:%M"),
        })
    for n in range(8):
        k += 1
        ng = 2 if n in (1, 5) else 0
        new_recs.append({
            "record_id": f"INS-9{k:05d}", "batch_id": bid, "process_step": "MS_ENCODE",
            "characteristic": "磁道数据读回一致性", "inspection_type": "在线100%",
            "sample_size": 2000, "defect_qty": ng, "measured_value": None, "lsl": None, "usl": None,
            "result": "NG" if ng else "OK", "inspector": "吴涛",
            "inspect_time": (today - _td(days=n % 3)).strftime("%Y-%m-%d %H:%M"),
        })

    vi = st.put_dataset("quality_issues", issues + new_issues,
                        label="演示：追加今日质量问题", source="simulate")
    vr = st.put_dataset("inspection_records", recs + new_recs,
                        label="演示：追加今日检测记录", source="simulate")
    st.log("user", "demo.simulate", "dataset",
           {"added_issues": len(new_issues), "added_records": len(new_recs), "machine": machine})
    return {"added_issues": len(new_issues), "added_records": len(new_recs),
            "versions": {"quality_issues": vi, "inspection_records": vr}}


def reset_db():
    """删库重建（只应在启动时、store() 之前调用）。删不掉要吵，不要静默。"""
    global _store
    _store = None
    failed = []
    for suffix in ("", "-journal", "-wal", "-shm"):
        p = DB_PATH + suffix
        if not os.path.exists(p):
            continue
        try:
            os.remove(p)
        except OSError as e:
            failed.append(f"{os.path.basename(p)}: {e.strerror or e}")
    if failed:
        print(f"  [!] 无法清空数据库（可能还有另一个实例在跑）：{'；'.join(failed)}", flush=True)
        print(f"      当前库：{DB_PATH}", flush=True)
    return not failed


def ensure_demo_snapshots(st=None):
    """让演示站一打开就有「基线 + 数据更新后」两次评估可对比。"""
    st = st or store()
    if st.list_assessments(1):
        return 0

    def _run(note):
        table = load_table(st)
        t0 = time.time()
        summary, items = assess.run(table, engine="rule", params={}, note=note)
        dur = int((time.time() - t0) * 1000)
        return st.save_assessment("rule", note, st.snapshot_map(),
                                  summary.get("params") or {}, summary, items, dur)

    _run("演示基线（数据更新前）")
    append_demo_update(st)
    _run("数据更新后复评")
    return 2


def json_resp(handler, obj, status=200, headers=None):
    body = json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    for k, v in (headers or {}).items():
        handler.send_header(k, v)
    handler.end_headers()
    handler.wfile.write(body)


def file_resp(handler, filename, content_bytes, ctype="text/plain; charset=utf-8"):
    handler.send_response(200)
    handler.send_header("Content-Type", ctype)
    handler.send_header("Content-Length", str(len(content_bytes)))
    if filename:
        from urllib.parse import quote
        handler.send_header("Content-Disposition",
                            f"attachment; filename*=UTF-8''{quote(filename)}")
    handler.end_headers()
    handler.wfile.write(content_bytes)


class Handler(BaseHTTPRequestHandler):
    server_version = "QualityAgent/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        if os.environ.get("QA_VERBOSE"):
            print(f"[{time.strftime('%H:%M:%S')}] {fmt % args}")

    # ------------------------------------------------------------------ GET
    def do_GET(self):
        try:
            self._route("GET")
        except BrokenPipeError:
            pass
        except Exception:
            traceback.print_exc()
            try:
                json_resp(self, {"ok": False, "error": "服务内部错误"}, 500)
            except Exception:
                pass

    def do_POST(self):
        try:
            parts = urlsplit(self.path)
            path = parts.path
            if path == "/api/login":
                return self._handle_login()
            if not is_authed(self):
                if path.startswith("/api/"):
                    return json_resp(self, {"ok": False, "error": "需要口令", "login": "/login"}, 401)
                return self._redirect("/login")
            if path.startswith("/api/"):
                return self._api_post(path[5:].strip("/"),
                                      {k: v[0] for k, v in parse_qs(parts.query).items()})
            return json_resp(self, {"ok": False, "error": "not found"}, 404)
        except BrokenPipeError:
            pass
        except Exception:
            traceback.print_exc()
            try:
                json_resp(self, {"ok": False, "error": "服务内部错误"}, 500)
            except Exception:
                pass

    # ------------------------------------------------------------------ core
    def _redirect(self, location, status=303):
        self.send_response(status)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _login_page(self, q, status=200):
        err = ('<div class="err">口令不正确，请重试。</div>'
               if str(q.get("e", "")) == "1" else "")
        body = LOGIN_HTML.replace("__ERR__", err).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _handle_login(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b""
        ctype = (self.headers.get("Content-Type") or "").lower()
        pwd = ""
        if "application/json" in ctype:
            try:
                pwd = str((json.loads(raw.decode("utf-8", "replace") or "{}") or {}).get("password") or "")
            except Exception:
                pwd = ""
        else:
            form = parse_qs(raw.decode("utf-8", "replace"))
            pwd = (form.get("password") or [""])[0]

        expected = password()
        time.sleep(0.35)          # 拖慢暴力尝试
        if not expected or hmac.compare_digest(pwd, expected):
            secure = " Secure" if (self.headers.get("X-Forwarded-Proto") or "").lower() == "https" else ""
            cookie = (f"{COOKIE_NAME}={session_token()}; Path=/; Max-Age={_COOKIE_MAX_AGE}; "
                      f"HttpOnly; SameSite=Lax;{secure}")
            self.send_response(303)
            self.send_header("Location", "/")
            self.send_header("Set-Cookie", cookie)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        return self._redirect("/login?e=1")

    def _route(self, method):
        parts = urlsplit(self.path)
        path = parts.path
        q = {k: v[0] for k, v in parse_qs(parts.query).items()}

        # ---- 公开：登录页、静态资源、健康检查
        if path == "/login":
            return self._login_page(q)
        if path.startswith("/static/"):
            return self._static(path[8:])
        if path in ("/api/health", "/healthz"):
            return json_resp(self, {"ok": True, "ts": time.strftime("%Y-%m-%d %H:%M:%S")})

        # ---- 口令
        if not is_authed(self):
            if path.startswith("/api/"):
                return json_resp(self, {"ok": False, "error": "需要口令", "login": "/login"}, 401)
            return self._redirect("/login")

        if path.startswith("/api/"):
            return self._api(method, path[5:].strip("/"), q)

        # ---- 静态文件
        if path in ("/", "/index.html"):
            return self._static("index.html")
        return self._static("index.html")   # SPA 回退

    def _static(self, name):
        safe = os.path.normpath(name).replace("\\", "/")
        if safe.startswith("..") or os.path.isabs(safe):
            return json_resp(self, {"ok": False, "error": "bad path"}, 400)
        full = os.path.join(WEB_DIR, safe)
        if not os.path.exists(full) or not os.path.isfile(full):
            return json_resp(self, {"ok": False, "error": "not found"}, 404)
        ext = os.path.splitext(full)[1].lower()
        with open(full, "rb") as f:
            data = f.read()
        self.send_response(200)
        self.send_header("Content-Type", MIME.get(ext, "application/octet-stream"))
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b""
        if not raw:
            return {}
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception:
            raise ValueError("请求体不是合法 JSON")

    # ------------------------------------------------------------------ api
    def _api(self, method, path, q):
        seg = path.split("/") if path else []
        st = store()

        # ---- 健康检查 / 启动数据
        if path == "health":
            return json_resp(self, {"ok": True, "ts": time.strftime("%Y-%m-%d %H:%M:%S")})

        if path == "bootstrap":
            ds = []
            for kind in DATASET_ORDER:
                v = st.latest_version(kind)
                ds.append({
                    "kind": kind, "label": DATASETS[kind]["label"],
                    "desc": DATASETS[kind]["desc"], "version": v["version"] if v else 0,
                    "n_rows": v["n_rows"] if v else 0,
                    "sha256": (v["sha256"][:12] if v else ""),
                    "created_at": v["created_at"] if v else "",
                    "source": v["source"] if v else "",
                })
            return json_resp(self, {
                "ok": True,
                "datasets": ds,
                "datasets_versions": st.snapshot_map(),
                "counts": st.counts(),
                "llm": llm.public_config(),
                "assessments": [{
                    "id": a["id"], "created_at": a["created_at"], "engine": a["engine"],
                    "note": a["note"], "risk_index": a["summary"]["risk_index"],
                    "levels": a["summary"]["levels"], "output_hash": a["output_hash"][:16],
                } for a in st.list_assessments(50)],
            })

        if path == "domain":
            return json_resp(self, {
                "ok": True,
                "process_steps": [{"code": c, "label": n, "desc": d} for c, n, d in PROCESS_STEPS],
                "defects": [{"code": k, "name": v["name"], "severity": v["severity"],
                             "security": v["security"], "characteristic": v["char"],
                             "steps": v["steps"]} for k, v in DEFECTS.items()],
                "classify": CLASSIFY,
                "inspection": [{"name": k, **v} for k, v in INSPECTION_STRENGTH.items()],
                "measurable": {k: {"unit": u, "lsl": l, "usl": h} for k, (u, l, h) in MEASURABLE.items()},
            })

        if path == "overview":
            t0 = time.time()
            table = load_table(st)
            return json_resp(self, {"ok": True, **analytics.overview(table),
                                    "elapsed_ms": int((time.time() - t0) * 1000)})

        # ---- 数据集
        if seg and seg[0] == "datasets":
            if len(seg) == 1:
                out = []
                for kind in DATASET_ORDER:
                    vers = st.list_versions(kind, 60)
                    out.append({
                        "kind": kind, "label": DATASETS[kind]["label"],
                        "desc": DATASETS[kind]["desc"], "pk": DATASETS[kind]["pk"],
                        "columns": [{"name": c[0], "label": c[1], "type": c[2]}
                                    for c in DATASETS[kind]["columns"]],
                        "versions": vers[:20], "total_versions": len(vers),
                    })
                return json_resp(self, {"ok": True, "datasets": out})

            kind = seg[1]
            if kind not in DATASETS:
                return json_resp(self, {"ok": False, "error": "未知数据集"}, 404)

            if len(seg) >= 3 and seg[2] == "template":
                csv_text = importer.template_csv(kind)
                return file_resp(self, f"{kind}_模板.csv", csv_text.encode("utf-8"))

            if len(seg) >= 3 and seg[2] == "export":
                _row, rows = st.load(kind)
                return file_resp(self, f"{kind}_v{_row['version']}.csv",
                                 importer.rows_to_csv(kind, rows).encode("utf-8"))

            if len(seg) >= 3 and seg[2] == "rows":
                ver = int(q.get("version") or 0) or None
                row, rows = st.load(kind, ver)
                if not row:
                    return json_resp(self, {"ok": False, "error": "无数据"}, 404)
                limit = int(q.get("limit") or 200)
                return json_resp(self, {"ok": True, "kind": kind, "version": row["version"],
                                        "n_rows": len(rows), "rows": rows[:limit]})

            # GET /api/datasets/{kind}?version=
            ver = int(q.get("version") or 0) or None
            row, rows = st.load(kind, ver)
            if not row:
                return json_resp(self, {"ok": True, "kind": kind, "version": 0, "rows": [], "n_rows": 0})
            limit = int(q.get("limit") or 300)
            return json_resp(self, {"ok": True, "kind": kind, "version": row["version"],
                                    "created_at": row["created_at"], "sha256": row["sha256"][:16],
                                    "n_rows": len(rows), "rows": rows[:limit],
                                    "columns": [{"name": c[0], "label": c[1], "type": c[2]}
                                                for c in DATASETS[kind]["columns"]]})

        # ---- 评估
        if path == "assessments":
            return json_resp(self, {"ok": True, "assessments": [
                {**{k: v for k, v in a.items() if k not in ("params",)},
                 "output_hash": a["output_hash"][:16], "input_hash": a["input_hash"][:16]}
                for a in st.list_assessments(100)]})

        if seg and seg[0] == "assessments" and len(seg) >= 2 and seg[1].isdigit():
            aid = int(seg[1])
            a = st.get_assessment(aid)
            if not a:
                return json_resp(self, {"ok": False, "error": "评估不存在"}, 404)
            if len(seg) >= 3 and seg[2] == "export":
                md = report.assessment_md(a)
                return file_resp(self, f"质量风险预警清单_#{aid}.md", md.encode("utf-8"))
            # 详情与 POST /api/assess 保持同一形状：summary 的字段平铺到顶层
            detail = {k: v for k, v in a.items() if k != "summary"}
            detail.update(a["summary"])
            detail["summary"] = a["summary"]
            return json_resp(self, {"ok": True, **detail})

        if path == "diff":
            a_id, b_id = q.get("a"), q.get("b")
            if not a_id or not b_id:
                return json_resp(self, {"ok": False, "error": "需要 a 与 b 两个评估 id"}, 400)
            A = st.get_assessment(int(a_id))
            B = st.get_assessment(int(b_id))
            if not A or not B:
                return json_resp(self, {"ok": False, "error": "评估不存在"}, 404)
            return json_resp(self, {"ok": True, **diffmod.compare(A, B)})

        if seg and seg[0] == "diff" and len(seg) >= 3 and seg[1].isdigit() and seg[2].isdigit():
            A = st.get_assessment(int(seg[1]))
            B = st.get_assessment(int(seg[2]))
            if not A or not B:
                return json_resp(self, {"ok": False, "error": "评估不存在"}, 404)
            md = report.diff_md(diffmod.compare(A, B))
            return file_resp(self, f"审计回溯报告_{seg[1]}_to_{seg[2]}.md", md.encode("utf-8"))

        # ---- 审计日志
        if path == "audit":
            return json_resp(self, {"ok": True, "events": st.audit(int(q.get("limit") or 200))})

        # ---- LLM 配置
        if path == "config/llm":
            return json_resp(self, {"ok": True, **llm.public_config()})

        # ---- 知识库
        if seg and seg[0] == "kb":
            if len(seg) == 2 and seg[1] == "stats":
                return json_resp(self, {"ok": True, **kb.stats()})

            if len(seg) == 2 and seg[1] == "search":
                hits = kb.search(
                    query=q.get("q", ""),
                    year=int(q["year"]) if q.get("year") else None,
                    category=q.get("category") or None,
                    station=q.get("station") or None,
                    side=q.get("side") or None,
                    kinds=(q["kind"].split(",") if q.get("kind") else None),
                    limit=min(int(q.get("limit") or 30), 100))
                return json_resp(self, {"ok": True, "hits": [_kb_hit(h) for h in hits]})

            if len(seg) >= 3 and seg[1] == "event" and seg[2].isdigit():
                got = kb.get_event(int(seg[2]))
                if not got:
                    return json_resp(self, {"ok": False, "error": "事件不存在"}, 404)
                return json_resp(self, {"ok": True, **got})

            if len(seg) >= 3 and seg[1] == "report":
                kind = seg[2]
                if kind == "annual":
                    year = int(q.get("year") or time.localtime().tm_year)
                    rep = kb_reports.annual(year)
                    fname = f"{year}年质量问题汇总.md"
                elif kind == "solution":
                    rep = kb_reports.solution(
                        query=q.get("q"),
                        event_id=int(q["event_id"]) if q.get("event_id") else None)
                    fname = "问题方案参考.md"
                elif kind == "event" and len(seg) >= 4 and seg[3].isdigit():
                    rep = kb_reports.event_report(int(seg[3]))
                    fname = f"异常报告_{seg[3]}.md"
                else:
                    return json_resp(self, {"ok": False, "error": "未知报告"}, 404)
                if q.get("format") == "md":
                    return file_resp(self, fname, rep["markdown"].encode("utf-8"))
                return json_resp(self, {"ok": True, **rep})

        return json_resp(self, {"ok": False, "error": f"未知接口 {path}"}, 404)

    # ------------------------------------------------------------------ post
    def _api_post(self, path, q):
        st = store()
        seg = path.split("/") if path else []
        body = self._body()

        if path == "seed":
            from datetime import date as _date
            table = seed.generate(anchor=_date.today())
            out = []
            for kind in DATASET_ORDER:
                v = st.put_dataset(kind, table[kind],
                                   label=body.get("label") or "重新生成样例", source="seed")
                out.append(v)
            return json_resp(self, {"ok": True, "versions": out})

        if path == "simulate":
            return json_resp(self, {"ok": True, **append_demo_update(st)})

        if seg and seg[0] == "datasets" and len(seg) >= 3 and seg[2] == "import":
            kind = seg[1]
            if kind not in DATASETS:
                return json_resp(self, {"ok": False, "error": "未知数据集"}, 404)
            filename = body.get("filename") or ""
            try:
                if body.get("content_base64"):
                    raw = base64.b64decode(body["content_base64"])
                elif body.get("text") is not None:
                    raw = str(body["text"]).encode("utf-8")
                else:
                    return json_resp(self, {"ok": False, "error": "缺少文件内容"}, 400)
            except Exception as e:
                return json_resp(self, {"ok": False, "error": f"文件解码失败: {e}"}, 400)

            try:
                rows, rep = importer.parse(kind, filename, raw)
            except ValueError as e:
                return json_resp(self, {"ok": False, "error": str(e)}, 400)

            if not rep.get("ok") or not rows:
                return json_resp(self, {"ok": False, "error": "未解析到有效数据行", "report": rep}, 400)
            if body.get("dry_run"):
                return json_resp(self, {"ok": True, "dry_run": True, "report": rep,
                                        "preview": rows[:5]})

            v = st.put_dataset(kind, rows, label=f"导入 {os.path.basename(filename) or 'upload'}",
                               source="upload", actor="user")
            st.log("user", "dataset.import", f"{kind}@v{v['version']}",
                   {"file": filename, "report": {k: rep[k] for k in
                                                 ("rows", "error_count", "missing_columns")}})
            return json_resp(self, {"ok": True, "version": v, "report": rep})

        if path == "kb/import":
            filename = body.get("filename") or "upload.xlsx"
            try:
                raw = base64.b64decode(body.get("content_base64") or "")
            except Exception as e:
                return json_resp(self, {"ok": False, "error": f"文件解码失败: {e}"}, 400)
            if not raw:
                return json_resp(self, {"ok": False, "error": "缺少文件内容"}, 400)
            try:
                res = kb.ingest_excel(raw, filename, actor="user")
            except ValueError as e:
                return json_resp(self, {"ok": False, "error": str(e)}, 400)
            except Exception as e:
                traceback.print_exc()
                return json_resp(self, {"ok": False, "error": f"导入失败: {e}"}, 500)
            st.log("user", "kb.import", filename,
                   {k: res.get(k) for k in ("total_rows", "inserted", "duplicated", "error_count")})
            return json_resp(self, {"ok": True, **res})

        if path == "assess":
            t0 = time.time()
            engine = body.get("engine") or "rule"
            with _lock:
                table = load_table(st)
                versions = st.snapshot_map()
                try:
                    summary, items = assess.run(table, engine=engine,
                                                params=body.get("params") or {},
                                                note=body.get("note") or "")
                except Exception as e:
                    traceback.print_exc()
                    return json_resp(self, {"ok": False, "error": f"评估失败: {e}"}, 500)
                dur = int((time.time() - t0) * 1000)
                aid = st.save_assessment(summary.get("engine", engine), summary.get("note", ""),
                                         versions, summary.get("params") or {}, summary, items, dur)
            return json_resp(self, {"ok": True, "id": aid, "duration_ms": dur,
                                    **summary, "items": items})

        if path == "config/llm":
            try:
                cfg = llm.save_config(body)
                st.log("user", "config.llm", "llm", {"model": cfg["model"], "enabled": cfg["enabled"],
                                                    "has_key": cfg["has_key"]})
            except Exception as e:
                return json_resp(self, {"ok": False, "error": str(e)}, 400)
            return json_resp(self, {"ok": True, **cfg})

        if path == "config/llm/test":
            try:
                res = llm.test_connection()
                st.log("user", "config.llm.test", "llm", {"ok": True})
                return json_resp(self, {"ok": True, **res})
            except Exception as e:
                st.log("user", "config.llm.test", "llm", {"ok": False, "error": str(e)[:200]})
                return json_resp(self, {"ok": False, "error": str(e)})

        return json_resp(self, {"ok": False, "error": f"未知接口 {path}"}, 404)


class _Server(ThreadingHTTPServer):
    """浏览器关页面/探测工具断连都会抛 ConnectionReset，不该当成错误刷屏。"""
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address):
        import sys as _sys
        exc = _sys.exc_info()[1]
        if isinstance(exc, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)):
            return
        super().handle_error(request, client_address)


def serve(port=8765, host="127.0.0.1"):
    store()   # 预热 + 首次播种
    try:
        httpd = _Server((host, port), Handler)
    except OSError as e:
        raise OSError(
            f"端口 {port} 无法绑定（{e.strerror or e}）。"
            f"多半是已经有一个实例在跑，或者换了端口：python run.py --port {port + 1}"
        ) from None
    return httpd


def _open_browser_later(url, delay=0.9):
    import threading
    import webbrowser

    def _go():
        try:
            webbrowser.open(url)
        except Exception:
            pass

    t = threading.Timer(delay, _go)
    t.daemon = True
    t.start()


def main(argv=None):
    import argparse
    import os

    def _flag(name, default=False):
        v = str(os.environ.get(name, "")).strip().lower()
        if not v:
            return default
        return v in ("1", "true", "yes", "on")

    ap = argparse.ArgumentParser(description="质量智能体 Demo")
    ap.add_argument("--port", type=int, default=None,
                    help="端口，默认取 $PORT，再退回 8765")
    ap.add_argument("--host", default=None,
                    help="监听地址，默认取 $QA_HOST，再退回 127.0.0.1")
    ap.add_argument("--no-browser", action="store_true", help="不要自动打开浏览器")
    ap.add_argument("--reset", action="store_true", help="启动前清空数据库并重建样例（等同 QA_RESET=1）")
    args = ap.parse_args(argv)

    port = args.port or int(os.environ.get("PORT") or 8765)
    host = args.host or os.environ.get("QA_HOST") or "127.0.0.1"

    # 云端部署：每次启动都回到干净样例，保证访客看到的画面一致
    if args.reset or _flag("QA_RESET"):
        reset_db()

    url = f"http://{host}:{port}"
    try:
        httpd = serve(port, host)
    except OSError as e:
        print()
        print("  [x] " + str(e))
        print()
        return 1

    if _flag("QA_DEMO"):
        try:
            ensure_demo_snapshots()
        except Exception:
            traceback.print_exc()

    # 云端演示站：知识库为空时自动装入脱敏样例，保证访客打开就有内容
    if _flag("QA_KB_SEED"):
        try:
            if not kb.stats().get("total"):
                res = kb.ingest_seed()
                print(f"  知识库已装入脱敏样例：{res.get('inserted')} 条事件", flush=True)
        except Exception:
            traceback.print_exc()

    pwd_on = bool(password())
    print("=" * 62, flush=True)
    print("  质量智能体 · 智能卡个人化产线", flush=True)
    print(f"  监听   {host}:{port}", flush=True)
    if host in ("127.0.0.1", "localhost"):
        print(f"  访问   {url}", flush=True)
    print(f"  口令   {'已开启（QA_PASSWORD）' if pwd_on else '未设置 —— 任何能访问的人都能改数据！'}",
          flush=True)
    print("  Ctrl+C 停止", flush=True)
    print("=" * 62, flush=True)
    print(flush=True)

    quiet = _flag("QA_NO_BROWSER")
    local = host in ("127.0.0.1", "localhost")
    if not args.no_browser and not quiet and local:
        _open_browser_later(url + ("/login" if pwd_on else ""))

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        httpd.server_close()
    return 0
