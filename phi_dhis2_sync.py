"""E-PHIM V2.3 DHIS2 Facility Report Integration & Manual-Signal Linking Module.

Supports:
  1. Offline DHIS2 JSON / CSV uploads (and optional XLSX if openpyxl is installed).
  2. Live DHIS2 Web API pulls (aggregate dataValueSets & tracker/events) via env vars.
  3. Authenticated webhook ingestion (POST /api/v2/dhis2/ingest via X-EPHIM-API-Key).
  4. Non-destructive cross-linking with manual field-worker rows in signal_clusters.

Environment variables (optional; keep secrets out of code & SQLite):
  DHIS2_BASE_URL          e.g., https://your-dhis2-server.org
  DHIS2_API_TOKEN         Personal Access Token (recommended)
  DHIS2_USERNAME          Fallback Basic Auth username
  DHIS2_PASSWORD          Fallback Basic Auth password
  DHIS2_VERIFY_SSL        "1" (default) or "0" only for self-signed LAN test servers
  EPHIM_DHIS2_INGEST_KEY  Shared secret required for unauthenticated webhook pushes
"""
from __future__ import annotations

import base64
import csv
from datetime import date, datetime, timedelta, timezone
import hashlib
import hmac
import io
import json
import math
import os
import re
import sqlite3
import ssl
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

DB_PATH = "ethiopia_phi.db"
MAX_UPLOAD_BYTES = 5 * 1024 * 1024  # 5 MB
LINK_WINDOW_DAYS = 14


def _connect(row_factory: bool = True) -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=20)
    conn.execute("PRAGMA busy_timeout = 20000")
    if row_factory:
        conn.row_factory = sqlite3.Row
    return conn


def _utc_now_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def ensure_dhis2_tables() -> None:
    conn = _connect(row_factory=False)
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS facility_dhis2_reports (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                dedup_key TEXT UNIQUE NOT NULL,
                source_channel TEXT NOT NULL,
                report_type TEXT DEFAULT 'aggregate',
                org_unit_uid TEXT DEFAULT '',
                facility_name TEXT DEFAULT '',
                region TEXT DEFAULT 'Ethiopia (Unspecified)',
                woreda TEXT DEFAULT '',
                data_element_uid TEXT DEFAULT '',
                category_option_combo TEXT DEFAULT '',
                hazard TEXT DEFAULT 'Unspecified Hazard',
                metric_type TEXT DEFAULT 'cases',
                period TEXT DEFAULT '',
                report_date TEXT NOT NULL,
                value_num REAL DEFAULT 0,
                value_raw TEXT DEFAULT '',
                stored_by TEXT DEFAULT '',
                raw_source_ref TEXT DEFAULT '',
                linked_signal_cluster_id INTEGER,
                link_mode TEXT DEFAULT 'unlinked',
                imported_by TEXT DEFAULT '',
                imported_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_dhis2_reports_date ON facility_dhis2_reports (report_date DESC, id DESC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_dhis2_reports_cluster ON facility_dhis2_reports (linked_signal_cluster_id)"
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS facility_dhis2_report_revisions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                report_id INTEGER NOT NULL,
                previous_value_num REAL NOT NULL,
                previous_value_raw TEXT NOT NULL,
                replacement_value_num REAL NOT NULL,
                replacement_value_raw TEXT NOT NULL,
                changed_by TEXT NOT NULL,
                source_channel TEXT NOT NULL,
                changed_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_dhis2_revision_report ON facility_dhis2_report_revisions (report_id, id DESC)"
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS dhis2_org_unit_map (
                org_unit_uid TEXT PRIMARY KEY,
                facility_name TEXT NOT NULL,
                region TEXT NOT NULL,
                woreda TEXT DEFAULT '',
                facility_type TEXT DEFAULT '',
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS dhis2_data_element_map (
                data_element_uid TEXT PRIMARY KEY,
                hazard TEXT NOT NULL,
                metric_type TEXT DEFAULT 'cases',
                description TEXT DEFAULT '',
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS dhis2_sync_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                mode TEXT NOT NULL,
                actor TEXT NOT NULL,
                status TEXT NOT NULL,
                fetched_count INTEGER DEFAULT 0,
                inserted_count INTEGER DEFAULT 0,
                duplicate_count INTEGER DEFAULT 0,
                linked_manual_count INTEGER DEFAULT 0,
                created_signal_count INTEGER DEFAULT 0,
                note TEXT DEFAULT '',
                ran_at TEXT NOT NULL
            )
            """
        )
        conn.commit()
    finally:
        conn.close()


def _log_audit(conn: sqlite3.Connection, actor: str, action: str, obj_ref: str, details: str) -> None:
    try:
        if not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='audit_events'"
        ).fetchone():
            return
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        conn.execute(
            "INSERT INTO audit_events (actor, action, object_ref, timestamp, details) VALUES (?, ?, ?, ?, ?)",
            (actor, action, obj_ref, ts, str(details)[:260]),
        )
    except Exception:
        pass


def _pick_allowed_value(ddl: str, col_name: str, preferred: list[str]) -> str:
    if ddl:
        pat = re.compile(
            r"\b" + re.escape(col_name) + r"\b[^,\n)]*CHECK\s*\([^)]*\bIN\s*\(([^)]+)\)",
            flags=re.IGNORECASE,
        )
        m = pat.search(ddl)
        if m:
            allowed = re.findall(r"'([^']+)'", m.group(1))
            if allowed:
                lower_map = {a.lower(): a for a in allowed}
                for cand in preferred:
                    if cand.lower() in lower_map:
                        return lower_map[cand.lower()]
                return allowed[0]
    return preferred[0]


def _parse_number(raw) -> float:
    if raw is None:
        raise ValueError("value is missing")
    s = str(raw).strip().replace(",", "")
    if not s:
        raise ValueError("value is empty")
    try:
        value = float(s)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"value {s!r} is not numeric") from exc
    if not math.isfinite(value) or value < 0:
        raise ValueError("value must be a finite non-negative number")
    return value


def _parse_iso_date(raw: str | None) -> date | None:
    if not raw:
        return None
    s = str(raw).strip()
    if len(s) < 10 or (len(s) > 10 and s[10] not in " T"):
        return None
    try:
        return date.fromisoformat(s[:10])
    except Exception:
        return None


def _period_to_iso_date(period: str | None) -> str:
    p = str(period or "").strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", p):
        parsed = _parse_iso_date(p)
        if parsed is not None:
            return parsed.isoformat()
        raise ValueError(f"period {p!r} is not a valid date")
    m = re.fullmatch(r"(\d{4})(\d{2})(\d{2})", p)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
        except ValueError as exc:
            raise ValueError(f"period {p!r} is not a valid date") from exc
    m = re.fullmatch(r"(\d{4})W(\d{1,2})", p, flags=re.IGNORECASE)
    if m:
        try:
            y, w = int(m.group(1)), int(m.group(2))
            return date.fromisocalendar(y, w, 1).isoformat()
        except ValueError as exc:
            raise ValueError(f"period {p!r} is not a valid ISO week") from exc
    m = re.fullmatch(r"(\d{4})(\d{2})", p)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), 1).isoformat()
        except ValueError as exc:
            raise ValueError(f"period {p!r} is not a valid month") from exc
    m = re.fullmatch(r"(\d{4})Q([1-4])", p, flags=re.IGNORECASE)
    if m:
        q_month = {1: "01", 2: "04", 3: "07", 4: "10"}[int(m.group(2))]
        try:
            return date(int(m.group(1)), int(q_month), 1).isoformat()
        except ValueError as exc:
            raise ValueError(f"period {p!r} is not a valid quarter") from exc
    if re.fullmatch(r"\d{4}", p):
        try:
            return date(int(p), 1, 1).isoformat()
        except ValueError as exc:
            raise ValueError(f"period {p!r} is not a valid year") from exc
    raise ValueError(f"period {p!r} is not in a supported DHIS2 format")


def _norm_metric_type(raw: str | None) -> str:
    s = str(raw or "cases").strip().lower()
    if "death" in s or "fatal" in s or "mort" in s:
        return "deaths"
    if "confirm" in s:
        return "confirmed"
    if "suspect" in s or "alert" in s:
        return "suspected"
    if "case" in s or "count" in s or "total" in s:
        return "cases"
    return "other"


def _make_dedup_key(rec: dict) -> str:
    parts = [
        rec.get("report_type", "aggregate").lower(),
        rec.get("org_unit_uid", "").strip().lower(),
        rec.get("facility_name", "").strip().lower(),
        rec.get("data_element_uid", "").strip().lower(),
        rec.get("category_option_combo", "").strip().lower(),
        rec.get("hazard", "").strip().lower(),
        rec.get("metric_type", "cases").strip().lower(),
        rec.get("period", "").strip().lower() or rec.get("report_date", ""),
        rec.get("raw_source_ref", "").strip().lower() if rec.get("report_type") == "event" else "",
    ]
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()


def _load_maps(conn: sqlite3.Connection) -> tuple[dict, dict]:
    ou_map = {
        r["org_unit_uid"]: dict(r)
        for r in conn.execute("SELECT * FROM dhis2_org_unit_map").fetchall()
    }
    de_map = {
        r["data_element_uid"]: dict(r)
        for r in conn.execute("SELECT * FROM dhis2_data_element_map").fetchall()
    }
    return ou_map, de_map


def _link_report_to_signal(
    conn: sqlite3.Connection,
    rec: dict,
    report_id: int,
    prefer_existing_dhis2: bool = False,
) -> tuple[int | None, str]:
    """Cross-link DHIS2 facility report to manual field-worker signal or a tagged DHIS2 signal."""
    has_sc = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='signal_clusters'"
    ).fetchone()
    if not has_sc:
        return None, "unlinked"

    if rec["value_num"] <= 0:
        return None, "zero_report"

    ddl_row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='signal_clusters'"
    ).fetchone()
    ddl = ddl_row[0] if ddl_row and ddl_row[0] else ""
    info = conn.execute("PRAGMA table_info(signal_clusters)").fetchall()
    col_names = {r[1] for r in info}
    id_col = "cluster_id" if "cluster_id" in col_names else ("id" if "id" in col_names else None)
    if not id_col:
        return None, "unlinked"

    hazard = rec["hazard"].strip()
    region = rec["region"].strip()
    fac = rec["facility_name"].strip()
    period = rec["period"].strip() or rec["report_date"]
    r_dt = _parse_iso_date(rec["report_date"]) or datetime.now(timezone.utc).date()

    # 1. Non-destructively link to an existing MANUAL field-worker signal within +/- LINK_WINDOW_DAYS
    hz_low = hazard.lower()
    reg_low = region.lower()
    fac_low = fac.lower()
    if not prefer_existing_dhis2 and hz_low and hz_low != "unspecified hazard":
        manual_rows = conn.execute(
            f"SELECT {id_col} AS cid, topic, hazard_category, location, first_seen, last_seen, uncertainty_note "
            "FROM signal_clusters "
            "WHERE COALESCE(uncertainty_note, '') NOT LIKE '%Source: DHIS2%' "
            "ORDER BY rowid DESC LIMIT 200"
        ).fetchall()
        for mr in manual_rows:
            mt = (str(mr["topic"] or "") + " " + str(mr["hazard_category"] or "")).lower()
            ml = str(mr["location"] or "").lower()
            hazard_match = (hz_low in mt) or (str(mr["topic"] or "").strip().lower() in hz_low and len(str(mr["topic"] or "").strip()) >= 3)
            loc_match = (reg_low and reg_low != "ethiopia (unspecified)" and reg_low in ml) or (fac_low and fac_low in ml)
            if not (hazard_match and loc_match):
                continue
            ref_dt = _parse_iso_date(mr["last_seen"]) or _parse_iso_date(mr["first_seen"])
            if ref_dt is not None and abs((r_dt - ref_dt).days) > LINK_WINDOW_DAYS:
                continue
            cid = mr["cid"]
            tag = f"DHIS2 linked (period={period}, {rec['metric_type']}={int(rec['value_num']) if rec['value_num'].is_integer() else rec['value_num']})"
            old_note = str(mr["uncertainty_note"] or "").strip()
            if tag not in old_note:
                new_note = (old_note + " | " if old_note else "") + tag
                conn.execute(
                    f"UPDATE signal_clusters SET uncertainty_note = ? WHERE {id_col} = ?",
                    (new_note[:600], cid),
                )
            return cid, "linked_manual"

    # 2. Reuse existing DHIS2 cluster for the same hazard + region + period (never duplicate!)
    dhis2_key = f"DHIS2_KEY:{hz_low}|{reg_low}|{period.lower()}"
    ex = conn.execute(
        f"SELECT {id_col} AS cid, report_count FROM signal_clusters "
        "WHERE COALESCE(uncertainty_note, '') LIKE ? LIMIT 1",
        (f"%{dhis2_key}%",),
    ).fetchone()
    if ex:
        cid = ex["cid"]
        agg_rows = conn.execute(
            "SELECT metric_type, SUM(value_num) AS total, COUNT(DISTINCT COALESCE(NULLIF(facility_name,''), org_unit_uid)) AS facs "
            "FROM facility_dhis2_reports WHERE linked_signal_cluster_id = ? OR id = ? GROUP BY metric_type",
            (cid, report_id),
        ).fetchall()
        parts = []
        tot_cases = 0
        fac_cnt = 1
        for ar in agg_rows:
            val = float(ar["total"] or 0)
            fac_cnt = max(fac_cnt, int(ar["facs"] or 1))
            parts.append(f"{ar['metric_type']}={int(val) if val.is_integer() else round(val, 1)}")
            if ar["metric_type"] in ("cases", "suspected", "confirmed"):
                tot_cases += int(round(val))
        summary = f"DHIS2 facility reports ({period}) across {fac_cnt} facility/unit(s) in {region}: " + ", ".join(parts) + "."
        conn.execute(
            f"UPDATE signal_clusters SET ai_summary = ?, report_count = ?, last_seen = ? WHERE {id_col} = ?",
            (summary[:500], max(1, tot_cases), rec["report_date"], cid),
        )
        return cid, "updated_dhis2_signal"

    # 3. Create new DHIS2-sourced signal_clusters row (leave domestic 7-1-7 dates NULL!)
    val_disp = int(rec["value_num"]) if rec["value_num"].is_integer() else round(rec["value_num"], 1)
    title = f"[DHIS2] {hazard} — {region} ({period})"
    summary = (
        f"DHIS2 facility report ({rec['source_channel']}, period={period}) from "
        f"{fac or rec['org_unit_uid'] or region}: {rec['metric_type']}={val_disp}."
    )
    unc_note = f"Source: DHIS2 Facility Report | {dhis2_key} | Coexists alongside manual field-worker submissions."
    status_val = _pick_allowed_value(ddl, "status", ["monitoring", "open", "active", "verified", "Monitoring"])
    conf_val = _pick_allowed_value(ddl, "evidence_confidence", ["Facility Reported", "Official", "Medium", "Moderate", "High"])

    cand = {
        "topic": hazard,
        "title": title[:240],
        "location": (f"{region} ({fac})" if (fac and fac.lower() != region.lower()) else region)[:180],
        "first_seen": rec["report_date"],
        "last_seen": rec["report_date"],
        "status": status_val,
        "ai_summary": summary[:500],
        "uncertainty_note": unc_note[:600],
        "report_count": max(1, int(round(rec["value_num"]))),
        "hazard_category": hazard,
        "evidence_confidence": conf_val,
        # Leave 7-1-7 timeliness milestones NULL for aggregate/facility imports
        "onset_date": None,
        "detected_at": None,
        "notified_at": None,
        "early_response_at": None,
    }
    ins_cols, ins_vals = [], []
    for r in info:
        cname, ctype, notnull, dflt, pk = r[1], (r[2] or "").upper(), r[3], r[4], r[5]
        if pk == 1 and "INT" in ctype:
            continue
        if cname == id_col and pk == 1 and "TEXT" in ctype:
            ins_cols.append(cname)
            ins_vals.append("DHIS2-" + hashlib.sha1(dhis2_key.encode("utf-8")).hexdigest()[:10].upper())
            continue
        if cname in cand:
            val = cand[cname]
            if val is None and notnull == 1 and dflt is None:
                val = 0 if ("INT" in ctype or "REAL" in ctype) else ""
            ins_cols.append(cname)
            ins_vals.append(val)
        elif notnull == 1 and dflt is None:
            ins_cols.append(cname)
            ins_vals.append(0 if ("INT" in ctype or "REAL" in ctype) else "")

    placeholders = ", ".join(["?"] * len(ins_cols))
    cur = conn.execute(
        f"INSERT INTO signal_clusters ({', '.join(ins_cols)}) VALUES ({placeholders})",
        ins_vals,
    )
    new_cid = cur.lastrowid if id_col not in ins_cols else ins_vals[ins_cols.index(id_col)]
    return new_cid, "created_dhis2_signal"


def _display_value(value: float) -> str:
    return str(int(value)) if value.is_integer() else str(round(value, 1))


def _refresh_corrected_signal(conn: sqlite3.Connection, rec: dict, report: sqlite3.Row) -> str:
    link_mode = str(report["link_mode"] or "unlinked")
    cluster_id = report["linked_signal_cluster_id"]
    if link_mode == "linked_manual" and cluster_id is not None:
        columns = {r[1] for r in conn.execute("PRAGMA table_info(signal_clusters)").fetchall()}
        id_col = "cluster_id" if "cluster_id" in columns else ("id" if "id" in columns else None)
        if "uncertainty_note" in columns and id_col:
            row = conn.execute(
                f"SELECT uncertainty_note FROM signal_clusters WHERE {id_col} = ? LIMIT 1",
                (cluster_id,),
            ).fetchone()
            if row:
                previous_value = float(report["value_num"] or 0)
                old_tag = f"DHIS2 linked (period={rec['period']}, {rec['metric_type']}={_display_value(previous_value)})"
                new_tag = f"DHIS2 linked (period={rec['period']}, {rec['metric_type']}={_display_value(rec['value_num'])})"
                note = str(row["uncertainty_note"] or "")
                if old_tag in note:
                    note = note.replace(old_tag, new_tag)
                elif new_tag not in note:
                    note = (note + " | " if note else "") + new_tag
                conn.execute(
                    f"UPDATE signal_clusters SET uncertainty_note = ? WHERE {id_col} = ?",
                    (note[:600], cluster_id),
                )
        return link_mode

    if link_mode in ("created_dhis2_signal", "updated_dhis2_signal"):
        new_cluster_id, new_mode = _link_report_to_signal(conn, rec, int(report["id"]), prefer_existing_dhis2=True)
        if new_cluster_id is not None:
            conn.execute(
                "UPDATE facility_dhis2_reports SET linked_signal_cluster_id = ?, link_mode = ? WHERE id = ?",
                (new_cluster_id, new_mode, report["id"]),
            )
            return new_mode
    return link_mode


def ingest_normalized_records(
    records: list[dict],
    source_channel: str,
    actor: str,
    mode_label: str = "import",
) -> dict:
    ensure_dhis2_tables()
    now_s = _utc_now_str()
    inserted = 0
    corrected = 0
    dups = 0
    linked_manual = 0
    created_sig = 0
    zero_cnt = 0
    updated_sig = 0

    conn = _connect()
    try:
        ou_map, de_map = _load_maps(conn)
        for record_index, raw in enumerate(records, start=1):
            ou_uid = str(raw.get("org_unit_uid") or "").strip()
            de_uid = str(raw.get("data_element_uid") or "").strip()
            ou_info = ou_map.get(ou_uid, {})
            de_info = de_map.get(de_uid, {})

            fac = str(raw.get("facility_name") or ou_info.get("facility_name") or ou_uid or "").strip()
            region = str(raw.get("region") or ou_info.get("region") or "Ethiopia (Unspecified)").strip()
            woreda = str(raw.get("woreda") or ou_info.get("woreda") or "").strip()
            hazard = str(raw.get("hazard") or de_info.get("hazard") or de_uid or "Unspecified Hazard").strip()
            metric_type = _norm_metric_type(raw.get("metric_type") or de_info.get("metric_type") or "cases")
            period = str(raw.get("period") or "").strip()
            report_date = str(raw.get("report_date") or "").strip()
            try:
                if not report_date:
                    report_date = _period_to_iso_date(period)
                else:
                    parsed_date = _parse_iso_date(report_date)
                    if parsed_date is None:
                        raise ValueError(f"report date {report_date!r} is invalid")
                    report_date = parsed_date.isoformat()
            except ValueError as exc:
                raise ValueError(f"record {record_index}: {exc}") from exc
            if not period:
                period = report_date

            val_raw = str(raw.get("value") if raw.get("value") is not None else raw.get("value_num", "0")).strip()
            try:
                val_num = _parse_number(val_raw)
            except ValueError as exc:
                raise ValueError(f"record {record_index}: {exc}") from exc
            rec = {
                "report_type": str(raw.get("report_type") or "aggregate").strip().lower(),
                "org_unit_uid": ou_uid,
                "facility_name": fac,
                "region": region,
                "woreda": woreda,
                "data_element_uid": de_uid,
                "category_option_combo": str(raw.get("category_option_combo") or "").strip(),
                "hazard": hazard,
                "metric_type": metric_type,
                "period": period,
                "report_date": report_date,
                "value_num": val_num,
                "value_raw": val_raw[:80],
                "stored_by": str(raw.get("stored_by") or "")[:100],
                "raw_source_ref": str(raw.get("raw_source_ref") or "")[:120],
            }
            dkey = _make_dedup_key(rec)
            existing = conn.execute(
                "SELECT id, value_num, value_raw, linked_signal_cluster_id, link_mode "
                "FROM facility_dhis2_reports WHERE dedup_key = ?",
                (dkey,),
            ).fetchone()
            if existing:
                if float(existing["value_num"] or 0) == val_num:
                    dups += 1
                    continue
                conn.execute(
                    """
                    INSERT INTO facility_dhis2_report_revisions
                    (report_id, previous_value_num, previous_value_raw, replacement_value_num,
                     replacement_value_raw, changed_by, source_channel, changed_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        existing["id"], float(existing["value_num"] or 0), str(existing["value_raw"] or ""),
                        val_num, rec["value_raw"], actor, source_channel, now_s,
                    ),
                )
                conn.execute(
                    "UPDATE facility_dhis2_reports SET value_num = ?, value_raw = ?, stored_by = ?, "
                    "source_channel = ?, imported_by = ?, imported_at = ? WHERE id = ?",
                    (val_num, rec["value_raw"], rec["stored_by"], source_channel, actor, now_s, existing["id"]),
                )
                corrected += 1
                link_mode = _refresh_corrected_signal(conn, rec, existing)
                if link_mode == "updated_dhis2_signal":
                    updated_sig += 1
                continue

            cur = conn.execute(
                """
                INSERT INTO facility_dhis2_reports
                (dedup_key, source_channel, report_type, org_unit_uid, facility_name, region, woreda,
                 data_element_uid, category_option_combo, hazard, metric_type, period, report_date,
                 value_num, value_raw, stored_by, raw_source_ref, link_mode, imported_by, imported_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'unlinked', ?, ?)
                """,
                (
                    dkey, source_channel, rec["report_type"], rec["org_unit_uid"], rec["facility_name"],
                    rec["region"], rec["woreda"], rec["data_element_uid"], rec["category_option_combo"],
                    rec["hazard"], rec["metric_type"], rec["period"], rec["report_date"],
                    rec["value_num"], rec["value_raw"], rec["stored_by"], rec["raw_source_ref"],
                    actor, now_s,
                ),
            )
            rid = cur.lastrowid
            inserted += 1

            cid, lmode = _link_report_to_signal(conn, rec, rid)
            conn.execute(
                "UPDATE facility_dhis2_reports SET linked_signal_cluster_id = ?, link_mode = ? WHERE id = ?",
                (cid, lmode, rid),
            )
            if lmode == "linked_manual":
                linked_manual += 1
            elif lmode == "created_dhis2_signal":
                created_sig += 1
            elif lmode == "updated_dhis2_signal":
                updated_sig += 1
            elif lmode == "zero_report":
                zero_cnt += 1

        note = f"inserted={inserted} corrected={corrected} dups={dups} linked_manual={linked_manual} created_sig={created_sig} updated_sig={updated_sig} zero={zero_cnt}"
        conn.execute(
            """
            INSERT INTO dhis2_sync_runs
            (mode, actor, status, fetched_count, inserted_count, duplicate_count, linked_manual_count, created_signal_count, note, ran_at)
            VALUES (?, ?, 'ok', ?, ?, ?, ?, ?, ?, ?)
            """,
            (mode_label, actor, len(records), inserted, dups, linked_manual, created_sig, note, now_s),
        )
        _log_audit(conn, actor, "V2_DHIS2_IMPORT", source_channel, note)
        conn.commit()
        return {
            "ok": True,
            "fetched": len(records),
            "inserted": inserted,
            "corrected": corrected,
            "duplicates": dups,
            "linked_manual": linked_manual,
            "created_signals": created_sig,
            "updated_signals": updated_sig,
            "zero_reports": zero_cnt,
            "message": (
                f"Imported {inserted} new facility report(s), corrected {corrected} existing report(s) "
                f"({dups} unchanged duplicate(s) skipped). "
                f"Linked to manual field signals: {linked_manual}; "
                f"new DHIS2 signals created: {created_sig}; zero-case reports: {zero_cnt}."
            ),
        }
    except Exception as exc:
        conn.rollback()
        try:
            conn.execute(
                "INSERT INTO dhis2_sync_runs (mode, actor, status, fetched_count, note, ran_at) VALUES (?, ?, 'error', ?, ?, ?)",
                (mode_label, actor, len(records), f"{type(exc).__name__}: {exc}"[:260], now_s),
            )
            conn.commit()
        except Exception:
            pass
        return {"ok": False, "error": f"Import failed ({type(exc).__name__}): {exc}"}
    finally:
        conn.close()


def _normalize_row_dict(row: dict, report_type: str = "aggregate") -> list[dict]:
    """Convert either native DHIS2 keys OR flat facility CSV keys into normalized record(s)."""
    norm = {str(k or "").strip().lower().replace(" ", "_"): v for k, v in row.items()}
    ou_uid = norm.get("orgunit") or norm.get("org_unit") or norm.get("org_unit_uid") or norm.get("orgunituid") or ""
    fac = norm.get("facility_name") or norm.get("facility") or norm.get("orgunitname") or norm.get("health_facility") or ""
    region = norm.get("region") or norm.get("admin1") or ""
    woreda = norm.get("woreda") or norm.get("district") or norm.get("admin2") or ""
    period = norm.get("period") or norm.get("epi_week") or norm.get("reporting_period") or ""
    rdate = norm.get("report_date") or norm.get("date") or norm.get("eventdate") or norm.get("occurredat") or ""
    coc = norm.get("categoryoptioncombo") or norm.get("category_option_combo") or ""
    stored_by = norm.get("storedby") or norm.get("stored_by") or norm.get("reported_by") or ""
    src_ref = norm.get("event") or norm.get("event_id") or norm.get("reference") or ""

    if "dataelement" in norm or "data_element" in norm or "data_element_uid" in norm:
        de_uid = norm.get("dataelement") or norm.get("data_element") or norm.get("data_element_uid") or ""
        val = norm.get("value")
        return [{
            "report_type": report_type,
            "org_unit_uid": ou_uid,
            "facility_name": fac,
            "region": region,
            "woreda": woreda,
            "data_element_uid": de_uid,
            "category_option_combo": coc,
            "hazard": norm.get("hazard") or norm.get("disease") or "",
            "metric_type": norm.get("metric_type") or "",
            "period": period,
            "report_date": rdate,
            "value": val,
            "stored_by": stored_by,
            "raw_source_ref": src_ref,
        }]

    hazard = norm.get("hazard") or norm.get("disease") or norm.get("condition") or norm.get("event_type") or "Unspecified Hazard"
    out = []
    has_split = False
    for col, mtype in (("cases", "cases"), ("suspected_cases", "suspected"), ("confirmed_cases", "confirmed"), ("deaths", "deaths")):
        if col in norm and str(norm.get(col) if norm.get(col) is not None else "").strip() != "":
            has_split = True
            out.append({
                "report_type": report_type,
                "org_unit_uid": ou_uid,
                "facility_name": fac,
                "region": region,
                "woreda": woreda,
                "data_element_uid": "",
                "category_option_combo": coc,
                "hazard": hazard,
                "metric_type": mtype,
                "period": period,
                "report_date": rdate,
                "value": norm.get(col),
                "stored_by": stored_by,
                "raw_source_ref": src_ref,
            })
    if not has_split:
        out.append({
            "report_type": report_type,
            "org_unit_uid": ou_uid,
            "facility_name": fac,
            "region": region,
            "woreda": woreda,
            "data_element_uid": "",
            "category_option_combo": coc,
            "hazard": hazard,
            "metric_type": norm.get("metric_type") or "cases",
            "period": period,
            "report_date": rdate,
            "value": norm.get("value") if norm.get("value") is not None else norm.get("count", 0),
            "stored_by": stored_by,
            "raw_source_ref": src_ref,
        })
    return out


def parse_dhis2_json_payload(payload, default_report_type: str = "aggregate") -> list[dict]:
    """Parse DHIS2 dataValueSets, tracker/events, or flat JSON array (never stores patient identifiers)."""
    records: list[dict] = []
    if isinstance(payload, dict):
        if isinstance(payload.get("dataValues"), list):
            top_ou = payload.get("orgUnit") or ""
            top_period = payload.get("period") or ""
            for dv in payload["dataValues"]:
                if not isinstance(dv, dict):
                    continue
                row = dict(dv)
                if not row.get("orgUnit") and top_ou:
                    row["orgUnit"] = top_ou
                if not row.get("period") and top_period:
                    row["period"] = top_period
                records.extend(_normalize_row_dict(row, report_type="aggregate"))
            return records

        ev_list = payload.get("instances") if isinstance(payload.get("instances"), list) else (
            payload.get("events") if isinstance(payload.get("events"), list) else None
        )
        if ev_list is not None:
            for ev in ev_list:
                if not isinstance(ev, dict):
                    continue
                ev_id = str(ev.get("event") or "")
                ev_ou = str(ev.get("orgUnit") or "")
                ev_ou_name = str(ev.get("orgUnitName") or "")
                ev_date = str(ev.get("occurredAt") or ev.get("eventDate") or "")[:10]
                ev_dvs = ev.get("dataValues") if isinstance(ev.get("dataValues"), list) else []
                for dv in ev_dvs:
                    if not isinstance(dv, dict):
                        continue
                    records.append({
                        "report_type": "event",
                        "org_unit_uid": ev_ou,
                        "facility_name": ev_ou_name,
                        "region": "",
                        "woreda": "",
                        "data_element_uid": str(dv.get("dataElement") or ""),
                        "category_option_combo": "",
                        "hazard": "",
                        "metric_type": "cases",
                        "period": ev_date,
                        "report_date": ev_date,
                        "value": dv.get("value"),
                        "stored_by": str(dv.get("storedBy") or ""),
                        "raw_source_ref": ev_id,
                    })
            return records

        if isinstance(payload.get("reports"), list):
            for r in payload["reports"]:
                if isinstance(r, dict):
                    records.extend(_normalize_row_dict(r, report_type=default_report_type))
            return records

        return _normalize_row_dict(payload, report_type=default_report_type)

    if isinstance(payload, list):
        for r in payload:
            if isinstance(r, dict):
                records.extend(_normalize_row_dict(r, report_type=default_report_type))
    return records


def ingest_uploaded_file(filename: str, raw_bytes: bytes, actor: str, report_type: str = "aggregate") -> dict:
    if len(raw_bytes) > MAX_UPLOAD_BYTES:
        return {"ok": False, "error": "File is too large (max 5 MB)."}
    fn = str(filename or "").lower()
    if fn.endswith(".json"):
        try:
            payload = json.loads(raw_bytes.decode("utf-8-sig"))
        except Exception as exc:
            return {"ok": False, "error": f"Invalid JSON file: {exc}"}
        recs = parse_dhis2_json_payload(payload, default_report_type=report_type)
        if not recs:
            return {"ok": False, "error": "No valid DHIS2 report rows found in JSON file."}
        return ingest_normalized_records(recs, "dhis2_json", actor, mode_label="file_json")

    if fn.endswith(".csv"):
        try:
            text = raw_bytes.decode("utf-8-sig")
            reader = csv.DictReader(io.StringIO(text))
            recs = []
            for row in reader:
                if not any(str(v or "").strip() for v in row.values()):
                    continue
                recs.extend(_normalize_row_dict(row, report_type=report_type))
        except Exception as exc:
            return {"ok": False, "error": f"Invalid CSV file: {exc}"}
        if not recs:
            return {"ok": False, "error": "No data rows found in CSV file."}
        return ingest_normalized_records(recs, "dhis2_csv", actor, mode_label="file_csv")

    if fn.endswith(".xlsx"):
        try:
            import openpyxl
        except Exception:
            return {"ok": False, "error": "XLSX import requires openpyxl. Save as CSV or JSON in Excel/DHIS2 and upload again."}
        try:
            wb = openpyxl.load_workbook(io.BytesIO(raw_bytes), read_only=True, data_only=True)
            ws = wb.active
            rows_iter = ws.iter_rows(values_only=True)
            headers = [str(h or "").strip() for h in next(rows_iter)]
            recs = []
            for vals in rows_iter:
                if not any(v is not None and str(v).strip() != "" for v in vals):
                    continue
                row_d = {headers[i]: (vals[i] if i < len(vals) else "") for i in range(len(headers)) if headers[i]}
                recs.extend(_normalize_row_dict(row_d, report_type=report_type))
        except Exception as exc:
            return {"ok": False, "error": f"Invalid XLSX file: {exc}"}
        if not recs:
            return {"ok": False, "error": "No data rows found in XLSX worksheet."}
        return ingest_normalized_records(recs, "dhis2_csv", actor, mode_label="file_xlsx")

    return {"ok": False, "error": "Unsupported file type. Upload a .csv, .json, or .xlsx file."}


def get_dhis2_env_status() -> dict:
    base = os.environ.get("DHIS2_BASE_URL", "").strip()
    has_tok = bool(os.environ.get("DHIS2_API_TOKEN", "").strip())
    has_basic = bool(os.environ.get("DHIS2_USERNAME", "").strip() and os.environ.get("DHIS2_PASSWORD", ""))
    has_hook_key = bool(os.environ.get("EPHIM_DHIS2_INGEST_KEY", "").strip())
    return {
        "api_configured": bool(base and (has_tok or has_basic)),
        "base_url_set": bool(base),
        "auth_mode": "token" if has_tok else ("basic" if has_basic else "none"),
        "verify_ssl": os.environ.get("DHIS2_VERIFY_SSL", "1").strip() != "0",
        "webhook_key_set": has_hook_key,
    }


def pull_from_dhis2_api(
    actor: str,
    mode: str = "aggregate",
    org_unit: str = "",
    data_set: str = "",
    period: str = "",
    start_date: str = "",
    end_date: str = "",
    include_children: bool = True,
) -> dict:
    base = os.environ.get("DHIS2_BASE_URL", "").strip().rstrip("/")
    token = os.environ.get("DHIS2_API_TOKEN", "").strip()
    user = os.environ.get("DHIS2_USERNAME", "").strip()
    pw = os.environ.get("DHIS2_PASSWORD", "")
    if not base or not (token or (user and pw)):
        return {
            "ok": False,
            "error": (
                "Live DHIS2 API credentials are not configured yet. Set DHIS2_BASE_URL and "
                "DHIS2_API_TOKEN (or DHIS2_USERNAME + DHIS2_PASSWORD) in PowerShell before starting E-PHIM, "
                "or use the CSV/JSON File Upload tab."
            ),
        }

    if not org_unit.strip():
        return {"ok": False, "error": "Enter a DHIS2 orgUnit UID (facility, woreda, or region root)."}

    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = "ApiToken " + token
    else:
        b64 = base64.b64encode((user + ":" + pw).encode("utf-8")).decode("ascii")
        headers["Authorization"] = "Basic " + b64

    if mode == "event":
        params = {"orgUnit": org_unit.strip(), "ouMode": "DESCENDANTS" if include_children else "SELECTED", "pageSize": "500"}
        if start_date.strip():
            params["occurredAfter"] = start_date.strip()
        if end_date.strip():
            params["occurredBefore"] = end_date.strip()
        if data_set.strip():
            params["program"] = data_set.strip()
        url = base + "/api/tracker/events.json?" + urlencode(params)
    else:
        if not data_set.strip():
            return {"ok": False, "error": "Enter a DHIS2 dataSet UID for aggregate dataValueSets pull."}
        params = {
            "dataSet": data_set.strip(),
            "orgUnit": org_unit.strip(),
            "children": "true" if include_children else "false",
        }
        if period.strip():
            params["period"] = period.strip()
        else:
            if start_date.strip():
                params["startDate"] = start_date.strip()
            if end_date.strip():
                params["endDate"] = end_date.strip()
        url = base + "/api/dataValueSets.json?" + urlencode(params)

    ctx = None
    if os.environ.get("DHIS2_VERIFY_SSL", "1").strip() == "0":
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE

    try:
        req = Request(url, headers=headers, method="GET")
        with urlopen(req, timeout=25, context=ctx) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            payload = json.loads(body)
    except HTTPError as exc:
        return {"ok": False, "error": f"DHIS2 server returned HTTP {exc.code}. Check URL, UID, and token permissions."}
    except URLError as exc:
        return {"ok": False, "error": f"Could not reach DHIS2 server ({exc.reason})."}
    except Exception as exc:
        return {"ok": False, "error": f"DHIS2 API pull failed ({type(exc).__name__}): {exc}"}

    recs = parse_dhis2_json_payload(payload, default_report_type=mode)
    if not recs:
        return {"ok": True, "fetched": 0, "inserted": 0, "duplicates": 0, "message": "DHIS2 responded cleanly, but returned 0 records for that filter."}
    return ingest_normalized_records(recs, "dhis2_api", actor, mode_label="api_" + mode)


def save_org_unit_map(org_unit_uid: str, facility_name: str, region: str, woreda: str, facility_type: str, actor: str) -> tuple[bool, str]:
    ensure_dhis2_tables()
    uid = str(org_unit_uid or "").strip()
    fac = str(facility_name or "").strip()
    reg = str(region or "").strip()
    if not uid or not fac or not reg:
        return False, "orgUnit UID, facility name, and region are required."
    conn = _connect()
    try:
        conn.execute(
            """
            INSERT INTO dhis2_org_unit_map (org_unit_uid, facility_name, region, woreda, facility_type, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(org_unit_uid) DO UPDATE SET
                facility_name = excluded.facility_name,
                region = excluded.region,
                woreda = excluded.woreda,
                facility_type = excluded.facility_type,
                updated_at = excluded.updated_at
            """,
            (uid, fac[:160], reg[:100], str(woreda or "").strip()[:100], str(facility_type or "").strip()[:60], _utc_now_str()),
        )
        _log_audit(conn, actor, "V2_DHIS2_MAP_ORGUNIT", uid, f"{fac} ({reg})")
        conn.commit()
        return True, f"Saved facility mapping: {uid} -> {fac} ({reg})."
    finally:
        conn.close()


def save_data_element_map(data_element_uid: str, hazard: str, metric_type: str, description: str, actor: str) -> tuple[bool, str]:
    ensure_dhis2_tables()
    uid = str(data_element_uid or "").strip()
    hz = str(hazard or "").strip()
    if not uid or not hz:
        return False, "dataElement UID and disease/hazard name are required."
    mtype = _norm_metric_type(metric_type)
    conn = _connect()
    try:
        conn.execute(
            """
            INSERT INTO dhis2_data_element_map (data_element_uid, hazard, metric_type, description, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(data_element_uid) DO UPDATE SET
                hazard = excluded.hazard,
                metric_type = excluded.metric_type,
                description = excluded.description,
                updated_at = excluded.updated_at
            """,
            (uid, hz[:120], mtype, str(description or "").strip()[:200], _utc_now_str()),
        )
        _log_audit(conn, actor, "V2_DHIS2_MAP_DATAELEMENT", uid, f"{hz} [{mtype}]")
        conn.commit()
        return True, f"Saved data element mapping: {uid} -> {hz} ({mtype})."
    finally:
        conn.close()


def get_dhis2_dashboard_data(limit: int = 80) -> dict:
    ensure_dhis2_tables()
    conn = _connect()
    try:
        total = conn.execute("SELECT COUNT(*) FROM facility_dhis2_reports").fetchone()[0]
        linked_manual = conn.execute("SELECT COUNT(*) FROM facility_dhis2_reports WHERE link_mode = 'linked_manual'").fetchone()[0]
        created_sig = conn.execute("SELECT COUNT(*) FROM facility_dhis2_reports WHERE link_mode = 'created_dhis2_signal'").fetchone()[0]
        zero_cnt = conn.execute("SELECT COUNT(*) FROM facility_dhis2_reports WHERE link_mode = 'zero_report'").fetchone()[0]
        reports = [
            dict(r) for r in conn.execute(
                "SELECT * FROM facility_dhis2_reports ORDER BY report_date DESC, id DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        ]
        org_maps = [dict(r) for r in conn.execute("SELECT * FROM dhis2_org_unit_map ORDER BY region, facility_name").fetchall()]
        de_maps = [dict(r) for r in conn.execute("SELECT * FROM dhis2_data_element_map ORDER BY hazard, data_element_uid").fetchall()]
        runs = [dict(r) for r in conn.execute("SELECT * FROM dhis2_sync_runs ORDER BY id DESC LIMIT 12").fetchall()]
        return {
            "ok": True,
            "env": get_dhis2_env_status(),
            "stats": {
                "total_reports": total,
                "linked_manual": linked_manual,
                "created_signals": created_sig,
                "zero_reports": zero_cnt,
                "mapped_facilities": len(org_maps),
                "mapped_data_elements": len(de_maps),
            },
            "reports": reports,
            "org_maps": org_maps,
            "de_maps": de_maps,
            "runs": runs,
        }
    finally:
        conn.close()


SAMPLE_CSV = (
    "facility_name,region,woreda,hazard,period,cases,deaths,reported_by\n"
    "Sample Health Center,Oromia,Adama,Cholera,2026W51,3,0,DHIS2_Export\n"
    "Sample General Hospital,Amhara,Bahir Dar,Measles,2026W51,0,0,DHIS2_Export\n"
)

DHIS2_PAGE_HTML = r"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>E-PHIM — DHIS2 Facility Report Integration</title>
  <style>
    :root { --bg:#f1f5f9; --card:#fff; --ink:#0f172a; --muted:#475569; --teal:#0f766e; --blue:#0284c7; --line:#cbd5e1; }
    * { box-sizing:border-box; }
    body { margin:0; font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif; background:var(--bg); color:var(--ink); }
    header { background:#0f172a; color:#fff; padding:14px 20px; display:flex; align-items:center; justify-content:space-between; flex-wrap:wrap; gap:10px; }
    header h1 { margin:0; font-size:1.1rem; }
    header a { color:#bae6fd; text-decoration:none; font-size:0.84rem; font-weight:700; }
    main { max-width:1180px; margin:18px auto; padding:0 16px 40px; }
    .kpis { display:grid; grid-template-columns:repeat(auto-fit,minmax(160px,1fr)); gap:10px; margin-bottom:14px; }
    .kpi { background:var(--card); border:1px solid var(--line); border-radius:12px; padding:12px; }
    .kpi .num { font-size:1.45rem; font-weight:800; color:var(--teal); }
    .kpi .lbl { font-size:0.74rem; color:var(--muted); margin-top:2px; font-weight:600; }
    .tabs { display:flex; gap:8px; flex-wrap:wrap; margin-bottom:12px; }
    .tab { padding:8px 14px; border:1px solid var(--line); border-radius:999px; background:#fff; color:var(--ink); font-weight:700; font-size:0.8rem; cursor:pointer; }
    .tab.active { background:var(--teal); color:#fff; border-color:var(--teal); }
    .card { background:var(--card); border:1px solid var(--line); border-radius:14px; padding:16px; margin-bottom:14px; }
    .grid2 { display:grid; grid-template-columns:repeat(auto-fit,minmax(240px,1fr)); gap:10px; }
    label { display:block; font-size:0.76rem; font-weight:700; color:#334155; }
    input, select { width:100%; margin-top:4px; padding:8px 10px; border:1px solid #94a3b8; border-radius:8px; font-size:0.85rem; }
    .btn { padding:9px 16px; border:none; border-radius:999px; background:var(--teal); color:#fff; font-weight:800; font-size:0.82rem; cursor:pointer; }
    .btn.blue { background:var(--blue); }
    .btn.sec { background:#e2e8f0; color:var(--ink); }
    .msg { padding:10px 12px; border-radius:10px; font-size:0.82rem; margin-bottom:12px; display:none; font-weight:600; }
    .msg.ok { display:block; background:#dcfce7; color:#14532d; border:1px solid #16a34a; }
    .msg.err { display:block; background:#ffe4e6; color:#881337; border:1px solid #e11d48; }
    table { width:100%; border-collapse:collapse; font-size:0.79rem; }
    th, td { border-bottom:1px solid #e2e8f0; padding:8px 6px; text-align:left; vertical-align:top; }
    th { background:#f8fafc; font-weight:800; color:#334155; }
    .badge { display:inline-block; padding:2px 8px; border-radius:999px; font-size:0.68rem; font-weight:800; }
    .b-manual { background:#dbeafe; color:#1e40af; }
    .b-new { background:#dcfce7; color:#166534; }
    .b-zero { background:#e2e8f0; color:#475569; }
    .scroll { overflow-x:auto; }
    .pill { font-size:0.74rem; padding:4px 10px; border-radius:999px; font-weight:700; display:inline-block; margin-right:6px; }
    .p-on { background:#dcfce7; color:#166534; }
    .p-off { background:#fef3c7; color:#92400e; }
  </style>
</head>
<body>
  <header>
    <div>
      <h1>DHIS2 Facility Report Capture &amp; Field-Signal Linking</h1>
      <div style="font-size:0.74rem;color:#cbd5e1;">Captures facility DHIS2 reports alongside manual field-worker submissions without overwriting manual data.</div>
    </div>
    <div style="display:flex;gap:14px;align-items:center;">
      <a href="/">&larr; Dashboard</a>
      <a href="/draft-alerts">Draft Review</a>
    </div>
  </header>
  <main>
    <div class="card" id="envBar" style="padding:10px 14px;font-size:0.8rem;">Loading DHIS2 status...</div>
    <div id="msgBox" class="msg"></div>
    <div class="kpis" id="kpiRow"></div>

    <div class="tabs">
      <button type="button" class="tab active" data-pane="upload">1. Upload CSV / JSON (Offline)</button>
      <button type="button" class="tab" data-pane="api">2. Live DHIS2 API Pull</button>
      <button type="button" class="tab" data-pane="map">3. Facility &amp; Disease Mapping</button>
      <button type="button" class="tab" data-pane="reports">4. Linked Reports &amp; History</button>
    </div>

    <section class="card" id="pane-upload">
      <h2 style="margin:0 0 6px;font-size:1rem;">Import Facility DHIS2 Export (CSV, JSON, or XLSX)</h2>
      <p style="margin:0 0 12px;font-size:0.79rem;color:var(--muted);">Accepts native DHIS2 <code>dataValueSets</code> JSON, <code>tracker/events</code> JSON (personal identifiers ignored), native DHIS2 CSV, or flat facility CSV (<code>facility_name, region, woreda, hazard, period, cases, deaths</code>). Duplicates are automatically skipped.</p>
      <form id="uploadForm" style="display:flex;flex-direction:column;gap:10px;">
        <div class="grid2">
          <label>Select DHIS2 File<input type="file" id="dhFile" accept=".csv,.json,.xlsx" required></label>
          <label>Report Type<select id="dhType"><option value="aggregate">Aggregate (Weekly IDSR / dataValueSets)</option><option value="event">Event / Case-Based (anonymized)</option></select></label>
        </div>
        <div style="display:flex;gap:8px;flex-wrap:wrap;">
          <button type="submit" class="btn">Import &amp; Link Reports</button>
          <a class="btn sec" href="/api/v2/dhis2/sample.csv" style="text-decoration:none;display:inline-flex;align-items:center;">Download Sample CSV</a>
        </div>
      </form>
    </section>

    <section class="card" id="pane-api" style="display:none;">
      <h2 style="margin:0 0 6px;font-size:1rem;">Pull Directly from DHIS2 Web API</h2>
      <p style="margin:0 0 12px;font-size:0.79rem;color:var(--muted);">Uses environment variables <code>DHIS2_BASE_URL</code> and <code>DHIS2_API_TOKEN</code> (or <code>DHIS2_USERNAME</code> / <code>DHIS2_PASSWORD</code>). Credentials are never saved in the database.</p>
      <form id="apiPullForm" style="display:flex;flex-direction:column;gap:10px;">
        <div class="grid2">
          <label>Sync Mode<select id="apiMode"><option value="aggregate">Aggregate (/api/dataValueSets.json)</option><option value="event">Events (/api/tracker/events.json)</option></select></label>
          <label>orgUnit UID (Region / Woreda / Facility)<input type="text" id="apiOu" placeholder="e.g., YOUR_ORG_UNIT_UID" required></label>
          <label>dataSet UID (aggregate) or program UID (event)<input type="text" id="apiDs" placeholder="e.g., YOUR_DATASET_UID"></label>
          <label>Period (e.g., 2026W51 or 202612)<input type="text" id="apiPeriod" placeholder="2026W51"></label>
          <label>Start Date (optional)<input type="date" id="apiStart"></label>
          <label>End Date (optional)<input type="date" id="apiEnd"></label>
        </div>
        <div><button type="submit" class="btn blue">Pull from DHIS2 Server</button></div>
      </form>
    </section>

    <section class="card" id="pane-map" style="display:none;">
      <div class="grid2">
        <form id="ouMapForm" style="display:flex;flex-direction:column;gap:8px;border:1px solid #e2e8f0;padding:12px;border-radius:10px;">
          <h3 style="margin:0;font-size:0.9rem;">Map DHIS2 Facility (orgUnit UID)</h3>
          <label>orgUnit UID<input id="mOuUid" required placeholder="Exact DHIS2 UID"></label>
          <label>Facility Name<input id="mOuFac" required placeholder="Facility name"></label>
          <label>Region<input id="mOuReg" required placeholder="e.g., Oromia, Amhara, Addis Ababa"></label>
          <label>Woreda (optional)<input id="mOuWor"></label>
          <button type="submit" class="btn">Save Facility Mapping</button>
        </form>
        <form id="deMapForm" style="display:flex;flex-direction:column;gap:8px;border:1px solid #e2e8f0;padding:12px;border-radius:10px;">
          <h3 style="margin:0;font-size:0.9rem;">Map DHIS2 Indicator (dataElement UID)</h3>
          <label>dataElement UID<input id="mDeUid" required placeholder="Exact DHIS2 UID"></label>
          <label>Disease / Hazard<input id="mDeHz" required placeholder="e.g., Cholera, Measles, Malaria"></label>
          <label>Metric Type<select id="mDeMt"><option value="cases">Cases</option><option value="suspected">Suspected</option><option value="confirmed">Confirmed</option><option value="deaths">Deaths</option><option value="other">Other</option></select></label>
          <label>Note (optional)<input id="mDeDesc"></label>
          <button type="submit" class="btn blue">Save Element Mapping</button>
        </form>
      </div>
      <div class="grid2" style="margin-top:12px;">
        <div class="scroll"><h4 style="margin:6px 0;">Mapped Facilities</h4><div id="ouMapTbl"></div></div>
        <div class="scroll"><h4 style="margin:6px 0;">Mapped Data Elements</h4><div id="deMapTbl"></div></div>
      </div>
    </section>

    <section class="card" id="pane-reports" style="display:none;">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">
        <h2 style="margin:0;font-size:1rem;">Captured Facility Reports (Coexisting With Manual Signals)</h2>
        <button type="button" class="btn sec" id="refreshBtn">Refresh</button>
      </div>
      <div class="scroll" id="repTbl"></div>
      <h3 style="margin:16px 0 6px;font-size:0.9rem;">Recent Import / Sync Runs</h3>
      <div class="scroll" id="runTbl"></div>
    </section>
  </main>
  <script>
    function esc(s) {
      return String(s == null ? "" : s).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;");
    }
    function showMsg(ok, txt) {
      var m = document.getElementById("msgBox");
      m.className = "msg " + (ok ? "ok" : "err");
      m.textContent = txt;
    }
    document.querySelectorAll(".tab").forEach(function (t) {
      t.onclick = function () {
        document.querySelectorAll(".tab").forEach(function (x) { x.classList.remove("active"); });
        t.classList.add("active");
        ["upload","api","map","reports"].forEach(function (p) {
          document.getElementById("pane-" + p).style.display = (t.getAttribute("data-pane") === p) ? "block" : "none";
        });
      };
    });
    function linkBadge(mode, cid) {
      if (mode === "linked_manual") return '<span class="badge b-manual">Linked to Manual #' + esc(cid) + '</span>';
      if (mode === "created_dhis2_signal" || mode === "updated_dhis2_signal") return '<span class="badge b-new">DHIS2 Signal #' + esc(cid) + '</span>';
      if (mode === "zero_report") return '<span class="badge b-zero">Zero Report (0)</span>';
      return '<span class="badge b-zero">' + esc(mode) + '</span>';
    }
    function loadAll() {
      fetch("/api/v2/dhis2/status", { credentials: "same-origin" }).then(function (r) { return r.json(); }).then(function (d) {
        if (!d.ok) { showMsg(false, d.error || "Could not load DHIS2 status."); return; }
        var e = d.env || {};
        document.getElementById("envBar").innerHTML =
          '<span class="pill ' + (e.api_configured ? "p-on" : "p-off") + '">Live API: ' + (e.api_configured ? ("Ready (" + esc(e.auth_mode) + ")") : "Env vars not set (use CSV/JSON Upload)") + '</span>' +
          '<span class="pill ' + (e.webhook_key_set ? "p-on" : "p-off") + '">Webhook Push Key: ' + (e.webhook_key_set ? "Configured" : "Not set (fails closed)") + '</span>' +
          '<span style="color:#475569;">Endpoint: <code>POST /api/v2/dhis2/ingest</code></span>';
        var st = d.stats || {};
        document.getElementById("kpiRow").innerHTML = [
          ["Facility Reports", st.total_reports],
          ["Linked to Manual Signals", st.linked_manual],
          ["New DHIS2 Signals", st.created_signals],
          ["Zero-Case Reports", st.zero_reports],
          ["Mapped Facilities", st.mapped_facilities],
          ["Mapped Elements", st.mapped_data_elements]
        ].map(function (k) { return '<div class="kpi"><div class="num">' + esc(k[1]) + '</div><div class="lbl">' + esc(k[0]) + '</div></div>'; }).join("");

        document.getElementById("ouMapTbl").innerHTML = (d.org_maps || []).length
          ? '<table><tr><th>UID</th><th>Facility</th><th>Region</th></tr>' + d.org_maps.map(function (x) {
              return '<tr><td><code>' + esc(x.org_unit_uid) + '</code></td><td>' + esc(x.facility_name) + '</td><td>' + esc(x.region) + '</td></tr>';
            }).join("") + '</table>'
          : '<div style="font-size:0.78rem;color:#64748b;">No facility mappings yet.</div>';

        document.getElementById("deMapTbl").innerHTML = (d.de_maps || []).length
          ? '<table><tr><th>UID</th><th>Hazard</th><th>Metric</th></tr>' + d.de_maps.map(function (x) {
              return '<tr><td><code>' + esc(x.data_element_uid) + '</code></td><td>' + esc(x.hazard) + '</td><td>' + esc(x.metric_type) + '</td></tr>';
            }).join("") + '</table>'
          : '<div style="font-size:0.78rem;color:#64748b;">No data element mappings yet.</div>';

        document.getElementById("repTbl").innerHTML = (d.reports || []).length
          ? '<table><tr><th>Date / Period</th><th>Facility / Region</th><th>Hazard</th><th>Metric</th><th>Value</th><th>Channel</th><th>Link</th></tr>' +
            d.reports.map(function (r) {
              return '<tr><td>' + esc(r.report_date) + '<br><span style="color:#64748b;">' + esc(r.period) + '</span></td>' +
                '<td><strong>' + esc(r.facility_name || r.org_unit_uid) + '</strong><br><span style="color:#64748b;">' + esc(r.region) + '</span></td>' +
                '<td>' + esc(r.hazard) + '</td><td>' + esc(r.metric_type) + '</td><td><strong>' + esc(r.value_num) + '</strong></td>' +
                '<td>' + esc(r.source_channel) + '</td><td>' + linkBadge(r.link_mode, r.linked_signal_cluster_id) + '</td></tr>';
            }).join("") + '</table>'
          : '<div style="font-size:0.8rem;color:#64748b;">No DHIS2 facility reports captured yet. Upload a CSV/JSON file in Tab 1 to start.</div>';

        document.getElementById("runTbl").innerHTML = (d.runs || []).length
          ? '<table><tr><th>Time (UTC)</th><th>Mode</th><th>Actor</th><th>Status</th><th>Details</th></tr>' +
            d.runs.map(function (x) {
              return '<tr><td>' + esc(x.ran_at) + '</td><td>' + esc(x.mode) + '</td><td>' + esc(x.actor) + '</td><td>' + esc(x.status) + '</td><td>' + esc(x.note) + '</td></tr>';
            }).join("") + '</table>'
          : '<div style="font-size:0.78rem;color:#64748b;">No sync runs yet.</div>';
      }).catch(function (err) { showMsg(false, err.message); });
    }
    document.getElementById("refreshBtn").onclick = loadAll;
    document.getElementById("uploadForm").addEventListener("submit", function (e) {
      e.preventDefault();
      var f = document.getElementById("dhFile").files[0];
      if (!f) return;
      var fd = new FormData();
      fd.append("file", f);
      fd.append("report_type", document.getElementById("dhType").value);
      fetch("/api/v2/dhis2/import-file", { method: "POST", credentials: "same-origin", body: fd })
        .then(function (r) { return r.json(); })
        .then(function (d) { showMsg(!!d.ok, d.message || d.error || "Done"); if (d.ok) loadAll(); })
        .catch(function (err) { showMsg(false, err.message); });
    });
    document.getElementById("apiPullForm").addEventListener("submit", function (e) {
      e.preventDefault();
      fetch("/api/v2/dhis2/pull", {
        method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          mode: document.getElementById("apiMode").value,
          org_unit: document.getElementById("apiOu").value.trim(),
          data_set: document.getElementById("apiDs").value.trim(),
          period: document.getElementById("apiPeriod").value.trim(),
          start_date: document.getElementById("apiStart").value,
          end_date: document.getElementById("apiEnd").value,
        })
      }).then(function (r) { return r.json(); })
        .then(function (d) { showMsg(!!d.ok, d.message || d.error || "Done"); if (d.ok) loadAll(); })
        .catch(function (err) { showMsg(false, err.message); });
    });
    document.getElementById("ouMapForm").addEventListener("submit", function (e) {
      e.preventDefault();
      fetch("/api/v2/dhis2/map/org-unit", {
        method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          org_unit_uid: document.getElementById("mOuUid").value.trim(),
          facility_name: document.getElementById("mOuFac").value.trim(),
          region: document.getElementById("mOuReg").value.trim(),
          woreda: document.getElementById("mOuWor").value.trim(),
        })
      }).then(function (r) { return r.json(); }).then(function (d) { showMsg(!!d.ok, d.message || d.error); if (d.ok) loadAll(); });
    });
    document.getElementById("deMapForm").addEventListener("submit", function (e) {
      e.preventDefault();
      fetch("/api/v2/dhis2/map/data-element", {
        method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          data_element_uid: document.getElementById("mDeUid").value.trim(),
          hazard: document.getElementById("mDeHz").value.trim(),
          metric_type: document.getElementById("mDeMt").value,
          description: document.getElementById("mDeDesc").value.trim(),
        })
      }).then(function (r) { return r.json(); }).then(function (d) { showMsg(!!d.ok, d.message || d.error); if (d.ok) loadAll(); });
    });
    loadAll();
  </script>
</body>
</html>
"""
