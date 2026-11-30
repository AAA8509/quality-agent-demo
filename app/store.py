# -*- coding: utf-8 -*-
"""持久化层：SQLite。

设计要点（这是"可审计"的基础）：
  * 数据集不可变：每次导入/生成都会产生一个新的 version，旧版本永久保留。
  * 评估快照：一次评估记录它当时用到的是哪几个数据版本 + 参数 + 引擎，
    所以任何时候都能复现当时的结论。
  * 审计日志：append-only，记录谁在什么时候改了什么。
"""
import hashlib
import json
import os
import sqlite3
import threading
from datetime import datetime

SCHEMA = """
CREATE TABLE IF NOT EXISTS dataset_versions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    kind        TEXT    NOT NULL,
    version     INTEGER NOT NULL,
    created_at  TEXT    NOT NULL,
    label       TEXT,
    source      TEXT,
    n_rows      INTEGER NOT NULL,
    sha256      TEXT    NOT NULL,
    payload     TEXT    NOT NULL,
    UNIQUE (kind, version)
);

CREATE TABLE IF NOT EXISTS assessments (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at       TEXT NOT NULL,
    engine           TEXT NOT NULL,
    note             TEXT,
    dataset_versions TEXT NOT NULL,
    params           TEXT,
    input_hash       TEXT NOT NULL,
    output_hash      TEXT NOT NULL,
    summary          TEXT NOT NULL,
    items            TEXT NOT NULL,
    duration_ms      INTEGER
);

CREATE TABLE IF NOT EXISTS audit_log (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    ts      TEXT NOT NULL,
    actor   TEXT,
    action  TEXT NOT NULL,
    target  TEXT,
    detail  TEXT
);
CREATE INDEX IF NOT EXISTS ix_audit_ts ON audit_log (ts DESC);
"""

_lock = threading.RLock()


def now_str():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def canonical(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha(obj):
    return hashlib.sha256(canonical(obj).encode("utf-8")).hexdigest()


class Store:
    def __init__(self, db_path):
        self.db_path = db_path
        os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with _lock:
            self._conn.executescript(SCHEMA)
            self._conn.commit()

    # ------------------------------------------------------------ datasets
    def put_dataset(self, kind, rows, label=None, source="seed", actor="system"):
        payload = canonical(rows)
        digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        with _lock:
            cur = self._conn.execute(
                "SELECT COALESCE(MAX(version), 0) AS v FROM dataset_versions WHERE kind = ?", (kind,))
            version = cur.fetchone()["v"] + 1
            self._conn.execute(
                "INSERT INTO dataset_versions (kind, version, created_at, label, source, n_rows, sha256, payload)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (kind, version, now_str(), label or f"v{version}", source, len(rows), digest, payload))
            self._conn.commit()
        self.log(actor, "dataset.import", f"{kind}@v{version}",
                 {"source": source, "n_rows": len(rows), "sha256": digest[:12], "label": label})
        return {"kind": kind, "version": version, "n_rows": len(rows),
                "sha256": digest, "created_at": now_str(), "source": source}

    def latest_version(self, kind):
        with _lock:
            row = self._conn.execute(
                "SELECT * FROM dataset_versions WHERE kind = ? ORDER BY version DESC LIMIT 1", (kind,)).fetchone()
        return dict(row) if row else None

    def get_version(self, kind, version):
        with _lock:
            row = self._conn.execute(
                "SELECT * FROM dataset_versions WHERE kind = ? AND version = ?", (kind, version)).fetchone()
        return dict(row) if row else None

    def load(self, kind, version=None):
        row = self.get_version(kind, version) if version else self.latest_version(kind)
        if not row:
            return None, []
        return row, json.loads(row["payload"])

    def list_versions(self, kind=None, limit=200):
        sql = "SELECT id, kind, version, created_at, label, source, n_rows, sha256 FROM dataset_versions"
        args = ()
        if kind:
            sql += " WHERE kind = ?"
            args = (kind,)
        sql += " ORDER BY id DESC LIMIT ?"
        args = args + (limit,)
        with _lock:
            rows = self._conn.execute(sql, args).fetchall()
        return [dict(r) for r in rows]

    def snapshot_map(self):
        """当前生效的数据版本 {kind: version}"""
        out = {}
        for kind in ("batches", "control_plan", "quality_issues", "inspection_records"):
            r = self.latest_version(kind)
            if r:
                out[kind] = r["version"]
        return out

    # ------------------------------------------------------------ assessments
    def save_assessment(self, engine, note, dataset_versions, params, summary, items, duration_ms):
        input_hash = sha({"datasets": dataset_versions, "params": params, "engine": engine})
        output_hash = sha({"summary": summary, "items": items})
        with _lock:
            cur = self._conn.execute(
                "INSERT INTO assessments (created_at, engine, note, dataset_versions, params,"
                " input_hash, output_hash, summary, items, duration_ms) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (now_str(), engine, note or "", canonical(dataset_versions), canonical(params),
                 input_hash, output_hash, canonical(summary), canonical(items), duration_ms))
            self._conn.commit()
            aid = cur.lastrowid
        self.log("user", "assessment.run", f"assessment#{aid}",
                 {"engine": engine, "items": len(items), "output_hash": output_hash[:12]})
        return aid

    def get_assessment(self, aid, with_items=True):
        with _lock:
            row = self._conn.execute("SELECT * FROM assessments WHERE id = ?", (aid,)).fetchone()
        if not row:
            return None
        d = dict(row)
        d["dataset_versions"] = json.loads(d["dataset_versions"])
        d["params"] = json.loads(d["params"]) if d["params"] else {}
        d["summary"] = json.loads(d["summary"])
        if with_items:
            d["items"] = json.loads(d["items"])
        else:
            d.pop("items", None)
        return d

    def list_assessments(self, limit=100):
        with _lock:
            rows = self._conn.execute(
                "SELECT id, created_at, engine, note, dataset_versions, params, input_hash,"
                " output_hash, summary, duration_ms FROM assessments ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["dataset_versions"] = json.loads(d["dataset_versions"])
            d["params"] = json.loads(d["params"]) if d["params"] else {}
            d["summary"] = json.loads(d["summary"])
            out.append(d)
        return out

    # ------------------------------------------------------------ audit
    def log(self, actor, action, target, detail=None):
        with _lock:
            self._conn.execute(
                "INSERT INTO audit_log (ts, actor, action, target, detail) VALUES (?,?,?,?,?)",
                (now_str(), actor or "-", action, target or "", canonical(detail or {})))
            self._conn.commit()

    def audit(self, limit=200):
        with _lock:
            rows = self._conn.execute(
                "SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["detail"] = json.loads(d["detail"]) if d["detail"] else {}
            except Exception:
                pass
            out.append(d)
        return out

    def counts(self):
        with _lock:
            c = self._conn.execute("SELECT COUNT(*) AS n FROM dataset_versions").fetchone()["n"]
            a = self._conn.execute("SELECT COUNT(*) AS n FROM assessments").fetchone()["n"]
            l = self._conn.execute("SELECT COUNT(*) AS n FROM audit_log").fetchone()["n"]
        return {"dataset_versions": c, "assessments": a, "audit_events": l}
