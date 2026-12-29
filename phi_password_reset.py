"""E-PHIM V2.2 Password Reset & Account Recovery Module.

Supports:
  1. In-app Admin Reset Queue (`password_reset_requests`) -> Issue 15-min code or temp password.
  2. Self-service offline recovery (`user_recovery_secrets`) -> Security questions or personal Recovery Key.
  3. Automatic SMTP email delivery (port 465 SSL or port 587 STARTTLS) when configured.
  4. Direct password change when current password is known.
  5. Host-PC break-glass CLI: `py phi_password_reset.py <username>`
"""
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
import hashlib
import hmac
import os
import re
import secrets
import smtplib
import sqlite3
import sys

DB_PATH = "ethiopia_phi.db"
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # omits 0/O/1/I
DEFAULT_TTL_MINUTES = 15
MAX_CODE_ATTEMPTS = 5
MAX_RECOVERY_ATTEMPTS = 5
MAX_REQUESTS_PER_WINDOW = 5
PBKDF2_ITERATIONS = 600_000
LEGACY_PBKDF2_ITERATIONS = 100_000

SECURITY_QUESTIONS = [
    "What is the name of the first town or neighborhood you lived in?",
    "What is the name of your first school?",
    "What is the first name of a childhood friend or mentor?",
    "What was your first job title or workplace?",
    "What is the name of a favorite teacher?",
    "What city were you born in?",
]


def _connect(row_factory: bool = True) -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=20)
    conn.execute("PRAGMA busy_timeout = 20000")
    if row_factory:
        conn.row_factory = sqlite3.Row
    return conn


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _fmt_ts(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_ts(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.strptime(str(ts), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _norm_code(raw: str) -> str:
    return re.sub(r"[\s-]+", "", str(raw or "")).upper()


def _norm_answer(raw: str) -> str:
    return re.sub(r"\s+", " ", str(raw or "").strip()).lower()


def _hash_code(norm_code: str) -> str:
    return hashlib.sha256(norm_code.encode("utf-8")).hexdigest()


def _pbkdf2_hash(norm_value: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", norm_value.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return f"{salt.hex()}:{PBKDF2_ITERATIONS}:{dk.hex()}"


def _pbkdf2_verify(norm_value: str, stored: str | None) -> bool:
    if not stored or ":" not in stored or not norm_value:
        return False
    try:
        parts = stored.split(":")
        if len(parts) == 2:
            salt_hex, dk_hex = parts
            iterations = LEGACY_PBKDF2_ITERATIONS
        elif len(parts) == 3:
            salt_hex, iterations_raw, dk_hex = parts
            iterations = int(iterations_raw)
            if not LEGACY_PBKDF2_ITERATIONS <= iterations <= 1_000_000:
                return False
        else:
            return False
        salt = bytes.fromhex(salt_hex)
        dk = hashlib.pbkdf2_hmac("sha256", norm_value.encode("utf-8"), salt, iterations)
        return hmac.compare_digest(dk.hex(), dk_hex)
    except Exception:
        return False


def _users_meta(conn: sqlite3.Connection) -> dict:
    cols = {r[1] for r in conn.execute("PRAGMA table_info(users)").fetchall()}
    return {
        "cols": cols,
        "id_col": "user_id" if "user_id" in cols else "id",
        "pw_col": "password_hash" if "password_hash" in cols else "password",
        "has_active": "active" in cols,
        "has_email": "email" in cols,
        "has_role": "role" in cols,
        "has_full_name": "full_name" in cols,
    }


def _apply_password_update(conn: sqlite3.Connection, meta: dict, uid, new_hash: str) -> None:
    sets = [f"{meta['pw_col']} = ?"]
    params = [new_hash]
    if "failed_attempts" in meta["cols"]:
        sets.append("failed_attempts = 0")
    if "locked_until" in meta["cols"]:
        sets.append("locked_until = NULL")
    if "is_locked" in meta["cols"]:
        sets.append("is_locked = 0")
    params.append(uid)
    conn.execute(f"UPDATE users SET {', '.join(sets)} WHERE {meta['id_col']} = ?", params)


def ensure_reset_table() -> None:
    conn = _connect(row_factory=False)
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS password_reset_tokens (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                username TEXT NOT NULL,
                token_hash TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                used_at TEXT,
                attempts INTEGER DEFAULT 0,
                requested_by TEXT DEFAULT 'self_service',
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_pw_reset_user ON password_reset_tokens (LOWER(username), id DESC)"
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS password_reset_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                username TEXT NOT NULL,
                contact_note TEXT DEFAULT '',
                status TEXT DEFAULT 'pending',
                requested_ip TEXT DEFAULT '',
                requested_at TEXT NOT NULL,
                handled_by TEXT,
                handled_at TEXT
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_pw_req_status ON password_reset_requests (status, id DESC)"
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS user_recovery_secrets (
                user_id INTEGER PRIMARY KEY,
                username TEXT NOT NULL,
                question_1 TEXT NOT NULL,
                answer_1_hash TEXT NOT NULL,
                question_2 TEXT NOT NULL,
                answer_2_hash TEXT NOT NULL,
                recovery_code_hash TEXT NOT NULL,
                failed_attempts INTEGER DEFAULT 0,
                locked_until TEXT,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.commit()
    finally:
        conn.close()


def _log_audit(conn: sqlite3.Connection, actor: str, action: str, obj_ref: str, details: str) -> None:
    try:
        has_audit = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='audit_events'"
        ).fetchone()
        if not has_audit:
            return
        ts = _utc_now().strftime("%Y-%m-%d %H:%M:%S")
        conn.execute(
            "INSERT INTO audit_events (actor, action, object_ref, timestamp, details) VALUES (?, ?, ?, ?, ?)",
            (actor, action, obj_ref, ts, str(details)[:260]),
        )
    except Exception:
        pass


def _hash_new_password(new_password: str, existing_hash: str, app_module=None) -> str:
    if app_module is not None:
        for fn_name in ("hash_password", "_hash_password"):
            fn = getattr(app_module, fn_name, None)
            if callable(fn):
                return fn(new_password)

    eh = str(existing_hash or "")
    if eh.startswith(("scrypt:", "pbkdf2:")) or not eh:
        from werkzeug.security import check_password_hash, generate_password_hash
        method = eh.split("$", 1)[0] if "$" in eh else ""
        if method.startswith("pbkdf2:"):
            parts = method.split(":")
            hashed = generate_password_hash(new_password, method=":".join(parts[:2]))
        elif method.startswith("scrypt:"):
            hashed = generate_password_hash(new_password, method="scrypt")
        else:
            hashed = generate_password_hash(new_password)
        assert check_password_hash(hashed, new_password), "Password hash self-check failed."
        return hashed

    if eh.startswith(("$2a$", "$2b$", "$2y$")):
        import bcrypt
        hashed = bcrypt.hashpw(new_password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")
        assert bcrypt.checkpw(new_password.encode("utf-8"), hashed.encode("utf-8"))
        return hashed

    raise RuntimeError(f"Unrecognized existing password hash format (prefix={eh[:12]!r}).")


def _verify_existing_password(plain_password: str, stored_hash: str, app_module=None) -> bool:
    sh = str(stored_hash or "")
    if sh.startswith(("scrypt:", "pbkdf2:")):
        from werkzeug.security import check_password_hash
        return bool(check_password_hash(sh, plain_password))
    if sh.startswith(("$2a$", "$2b$", "$2y$")):
        import bcrypt
        return bool(bcrypt.checkpw(plain_password.encode("utf-8"), sh.encode("utf-8")))
    if app_module is not None:
        for fn_name in ("verify_password", "_verify_password", "check_password"):
            fn = getattr(app_module, fn_name, None)
            if callable(fn):
                return bool(fn(plain_password, sh))
    raise RuntimeError(f"Unrecognized existing password hash format (prefix={sh[:12]!r}).")


def _try_send_smtp_email(to_email: str, username: str, code: str, ttl_minutes: int) -> tuple[bool, str]:
    host = os.environ.get("SMTP_HOST", "").strip()
    if not host:
        return False, "SMTP_HOST not set"
    if not to_email or "@" not in to_email:
        return False, "user email missing"
    port = int(os.environ.get("SMTP_PORT", "587"))
    smtp_user = os.environ.get("SMTP_USER", "").strip()
    smtp_pass = os.environ.get("SMTP_PASS", "")
    sender = os.environ.get("SMTP_FROM", smtp_user or "no-reply@ephim.local").strip()
    use_tls = os.environ.get("SMTP_TLS", "1").strip() != "0"

    msg = EmailMessage()
    msg["Subject"] = "E-PHIM One-Time Password Reset Code"
    msg["From"] = sender
    msg["To"] = to_email
    msg.set_content(
        f"Hello {username},\n\n"
        f"Your one-time E-PHIM password reset code is: {code}\n"
        f"This code expires in {ttl_minutes} minutes and can be used once on the /welcome page.\n\n"
        "If you did not request this reset, ignore this message and notify your System Admin."
    )
    try:
        if port == 465:
            with smtplib.SMTP_SSL(host, port, timeout=15) as server:
                if smtp_user and smtp_pass:
                    server.login(smtp_user, smtp_pass)
                server.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=15) as server:
                if use_tls:
                    server.starttls()
                if smtp_user and smtp_pass:
                    server.login(smtp_user, smtp_pass)
                server.send_message(msg)
        return True, "sent"
    except Exception as exc:
        print(f"[EPHIM_SMTP_ERROR] {type(exc).__name__}: {exc}")
        return False, f"{type(exc).__name__}"


def _mark_requests_status(conn: sqlite3.Connection, user_id, new_status: str, actor: str) -> None:
    now_s = _fmt_ts(_utc_now())
    if new_status == "code_issued":
        conn.execute(
            "UPDATE password_reset_requests SET status = 'code_issued', handled_by = ?, handled_at = ? "
            "WHERE user_id = ? AND status = 'pending'",
            (actor, now_s, user_id),
        )
    elif new_status == "completed":
        conn.execute(
            "UPDATE password_reset_requests SET status = 'completed', handled_by = COALESCE(handled_by, ?), handled_at = ? "
            "WHERE user_id = ? AND status IN ('pending', 'code_issued')",
            (actor, now_s, user_id),
        )


def create_reset_token(
    username: str,
    actor: str = "self_service",
    ttl_minutes: int = DEFAULT_TTL_MINUTES,
    enforce_rate_limit: bool = False,
) -> tuple[bool, str, str | None, str | None]:
    ensure_reset_table()
    uname = str(username or "").strip()
    if not uname:
        return False, "empty_username", None, None

    now = _utc_now()
    conn = _connect()
    try:
        meta = _users_meta(conn)
        sel_email = ", email" if meta["has_email"] else ""
        sel_active = ", COALESCE(active, 1) AS active" if meta["has_active"] else ", 1 AS active"
        row = conn.execute(
            f"SELECT {meta['id_col']} AS uid, username{sel_email}{sel_active} "
            "FROM users WHERE LOWER(username) = LOWER(?) LIMIT 1",
            (uname,),
        ).fetchone()
        if not row or not row["active"]:
            return False, "user_not_found_or_inactive", None, None

        if enforce_rate_limit:
            window_start = _fmt_ts(now - timedelta(minutes=ttl_minutes))
            recent_cnt = conn.execute(
                "SELECT COUNT(*) FROM password_reset_tokens "
                "WHERE LOWER(username) = LOWER(?) AND created_at >= ?",
                (row["username"], window_start),
            ).fetchone()[0]
            if recent_cnt >= MAX_REQUESTS_PER_WINDOW:
                return False, "rate_limited", None, None

        conn.execute(
            "UPDATE password_reset_tokens SET used_at = ? WHERE user_id = ? AND used_at IS NULL",
            (_fmt_ts(now), row["uid"]),
        )

        raw = "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))
        pretty_code = raw[:4] + "-" + raw[4:]
        token_hash = _hash_code(raw)
        expires_at = _fmt_ts(now + timedelta(minutes=ttl_minutes))

        conn.execute(
            """
            INSERT INTO password_reset_tokens
            (user_id, username, token_hash, expires_at, attempts, requested_by, created_at)
            VALUES (?, ?, ?, ?, 0, ?, ?)
            """,
            (row["uid"], row["username"], token_hash, expires_at, actor, _fmt_ts(now)),
        )
        if not actor.startswith("self_service"):
            _mark_requests_status(conn, row["uid"], "code_issued", actor)
        _log_audit(conn, actor, "V2_PASSWORD_RESET_CODE_CREATED", "user:" + row["username"], f"ttl={ttl_minutes}m")
        conn.commit()
        email = row["email"] if meta["has_email"] else None
        return True, "created", pretty_code, email
    finally:
        conn.close()


def request_password_reset(username: str, contact_note: str = "", client_ip: str = "") -> dict:
    """Queue reset request for Admin UI, and send SMTP email automatically if configured."""
    ensure_reset_table()
    uname = str(username or "").strip()
    note = str(contact_note or "").strip()[:180]
    if not uname:
        return {"ok": False, "message": "Please enter your username."}

    now = _utc_now()
    now_s = _fmt_ts(now)
    smtp_enabled = bool(os.environ.get("SMTP_HOST", "").strip())
    queued = False

    conn = _connect()
    try:
        meta = _users_meta(conn)
        sel_email = ", email" if meta["has_email"] else ""
        sel_active = ", COALESCE(active, 1) AS active" if meta["has_active"] else ", 1 AS active"
        user = conn.execute(
            f"SELECT {meta['id_col']} AS uid, username{sel_email}{sel_active} "
            "FROM users WHERE LOWER(username) = LOWER(?) LIMIT 1",
            (uname,),
        ).fetchone()

        if user and user["active"]:
            window_start = _fmt_ts(now - timedelta(minutes=DEFAULT_TTL_MINUTES))
            existing_req = conn.execute(
                "SELECT id FROM password_reset_requests "
                "WHERE user_id = ? AND status = 'pending' AND requested_at >= ? ORDER BY id DESC LIMIT 1",
                (user["uid"], window_start),
            ).fetchone()
            if existing_req:
                conn.execute(
                    "UPDATE password_reset_requests SET contact_note = ?, requested_at = ?, requested_ip = ? WHERE id = ?",
                    (note or "", now_s, client_ip[:60], existing_req["id"]),
                )
            else:
                conn.execute(
                    "INSERT INTO password_reset_requests (user_id, username, contact_note, status, requested_ip, requested_at) "
                    "VALUES (?, ?, ?, 'pending', ?, ?)",
                    (user["uid"], user["username"], note, client_ip[:60], now_s),
                )
            queued = True
            _log_audit(conn, "anonymous_welcome", "V2_PASSWORD_RESET_REQUESTED", "user:" + user["username"], f"smtp={smtp_enabled}")
        else:
            _log_audit(conn, "anonymous_welcome", "V2_PASSWORD_RESET_REQUESTED", "user:" + uname[:60], "unknown_or_inactive")
        conn.commit()
    finally:
        conn.close()

    if smtp_enabled and queued:
        ok, _reason, code, email = create_reset_token(
            uname,
            actor="self_service:" + client_ip if client_ip else "self_service",
            ttl_minutes=DEFAULT_TTL_MINUTES,
            enforce_rate_limit=True,
        )
        if ok and code and email:
            sent, _err = _try_send_smtp_email(email, uname, code, DEFAULT_TTL_MINUTES)
            if sent:
                c2 = _connect()
                try:
                    meta2 = _users_meta(c2)
                    ur = c2.execute(
                        f"SELECT {meta2['id_col']} AS uid FROM users WHERE LOWER(username) = LOWER(?)",
                        (uname,),
                    ).fetchone()
                    if ur:
                        _mark_requests_status(c2, ur["uid"], "code_issued", "smtp_auto")
                    c2.commit()
                finally:
                    c2.close()

    msg = (
        "If the account is eligible for recovery, instructions will be sent to its registered email "
        "or made available to your System Admin. If you do not receive instructions, contact your Admin."
    )

    return {
        "ok": True,
        "message": msg,
        "queued_for_admin": True,
    }


def complete_password_reset(
    username: str,
    reset_code: str,
    new_password: str,
    confirm_password: str,
    app_module=None,
) -> tuple[bool, str]:
    ensure_reset_table()
    uname = str(username or "").strip()
    norm = _norm_code(reset_code)
    new_pw = str(new_password or "")
    conf_pw = str(confirm_password or "")

    if not uname:
        return False, "Username is required."
    if len(norm) < 6:
        return False, "Enter the full one-time reset code."
    if len(new_pw) < 8:
        return False, "New password must be at least 8 characters long."
    if new_pw != conf_pw:
        return False, "New password and confirmation do not match."

    now = _utc_now()
    conn = _connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        meta = _users_meta(conn)
        sel_active = ", COALESCE(active, 1) AS active" if meta["has_active"] else ", 1 AS active"
        user = conn.execute(
            f"SELECT {meta['id_col']} AS uid, username, {meta['pw_col']} AS pw_hash{sel_active} "
            "FROM users WHERE LOWER(username) = LOWER(?) LIMIT 1",
            (uname,),
        ).fetchone()
        if not user or not user["active"]:
            return False, "Invalid username or reset code."

        tok = conn.execute(
            "SELECT * FROM password_reset_tokens "
            "WHERE user_id = ? AND used_at IS NULL ORDER BY id DESC LIMIT 1",
            (user["uid"],),
        ).fetchone()
        if not tok:
            return False, "No active reset code found. Ask your Admin to click 'Issue Code' in Password Resets."

        exp_dt = _parse_ts(tok["expires_at"])
        if exp_dt is None or now > exp_dt:
            conn.execute("UPDATE password_reset_tokens SET used_at = ? WHERE id = ?", (_fmt_ts(now), tok["id"]))
            conn.commit()
            return False, "That reset code has expired. Request a new code and try again."

        attempts = int(tok["attempts"] or 0)
        if attempts >= MAX_CODE_ATTEMPTS:
            conn.execute("UPDATE password_reset_tokens SET used_at = ? WHERE id = ?", (_fmt_ts(now), tok["id"]))
            conn.commit()
            return False, "Too many failed attempts. Request a new reset code."

        if not hmac.compare_digest(_hash_code(norm), str(tok["token_hash"])):
            new_attempts = attempts + 1
            if new_attempts >= MAX_CODE_ATTEMPTS:
                conn.execute(
                    "UPDATE password_reset_tokens SET attempts = ?, used_at = ? WHERE id = ?",
                    (new_attempts, _fmt_ts(now), tok["id"]),
                )
            else:
                conn.execute(
                    "UPDATE password_reset_tokens SET attempts = ? WHERE id = ?",
                    (new_attempts, tok["id"]),
                )
            _log_audit(conn, user["username"], "V2_PASSWORD_RESET_FAILED", "user:" + user["username"], f"attempts={new_attempts}")
            conn.commit()
            return False, f"Invalid reset code ({max(0, MAX_CODE_ATTEMPTS - new_attempts)} attempt(s) remaining)."

        new_hash = _hash_new_password(new_pw, user["pw_hash"], app_module=app_module)
        _apply_password_update(conn, meta, user["uid"], new_hash)
        conn.execute("UPDATE password_reset_tokens SET used_at = ? WHERE id = ?", (_fmt_ts(now), tok["id"]))
        _mark_requests_status(conn, user["uid"], "completed", user["username"])
        _log_audit(conn, user["username"], "V2_PASSWORD_RESET_COMPLETED", "user:" + user["username"], "via_one_time_code")
        conn.commit()
        return True, f"Password changed for '{user['username']}'. You can now sign in with your new password."
    except Exception as exc:
        conn.rollback()
        return False, f"Could not update password ({type(exc).__name__}): {exc}"
    finally:
        conn.close()


def change_password_with_current(
    username: str,
    current_password: str,
    new_password: str,
    confirm_password: str,
    app_module=None,
) -> tuple[bool, str]:
    ensure_reset_table()
    uname = str(username or "").strip()
    cur_pw = str(current_password or "")
    new_pw = str(new_password or "")
    conf_pw = str(confirm_password or "")

    if not uname:
        return False, "Username is required."
    if not cur_pw:
        return False, "Current password is required."
    if len(new_pw) < 8:
        return False, "New password must be at least 8 characters long."
    if new_pw != conf_pw:
        return False, "New password and confirmation do not match."
    if new_pw == cur_pw:
        return False, "New password must be different from your current password."

    conn = _connect()
    try:
        meta = _users_meta(conn)
        sel_active = ", COALESCE(active, 1) AS active" if meta["has_active"] else ", 1 AS active"
        user = conn.execute(
            f"SELECT {meta['id_col']} AS uid, username, {meta['pw_col']} AS pw_hash{sel_active} "
            "FROM users WHERE LOWER(username) = LOWER(?) LIMIT 1",
            (uname,),
        ).fetchone()
        if not user or not user["active"]:
            return False, "Invalid username or current password."

        if not _verify_existing_password(cur_pw, user["pw_hash"], app_module=app_module):
            _log_audit(conn, user["username"], "V2_PASSWORD_CHANGE_FAILED", "user:" + user["username"], "bad_current_pw")
            conn.commit()
            return False, "Invalid username or current password."

        new_hash = _hash_new_password(new_pw, user["pw_hash"], app_module=app_module)
        _apply_password_update(conn, meta, user["uid"], new_hash)
        _mark_requests_status(conn, user["uid"], "completed", user["username"])
        _log_audit(conn, user["username"], "V2_PASSWORD_CHANGED_SELF", "user:" + user["username"], "verified_current_pw")
        conn.commit()
        return True, f"Password changed for '{user['username']}'. You can now sign in with your new password."
    except Exception as exc:
        conn.rollback()
        return False, f"Could not update password ({type(exc).__name__}): {exc}"
    finally:
        conn.close()


def admin_set_temp_password(username: str, temp_password: str, admin_actor: str, app_module=None) -> tuple[bool, str]:
    ensure_reset_table()
    uname = str(username or "").strip()
    tpw = str(temp_password or "")
    if not uname:
        return False, "Username is required."
    if len(tpw) < 8:
        return False, "Temporary password must be at least 8 characters long."

    now_s = _fmt_ts(_utc_now())
    conn = _connect()
    try:
        meta = _users_meta(conn)
        sel_active = ", COALESCE(active, 1) AS active" if meta["has_active"] else ", 1 AS active"
        user = conn.execute(
            f"SELECT {meta['id_col']} AS uid, username, {meta['pw_col']} AS pw_hash{sel_active} "
            "FROM users WHERE LOWER(username) = LOWER(?) LIMIT 1",
            (uname,),
        ).fetchone()
        if not user or not user["active"]:
            return False, f"Active user '{uname}' not found."

        new_hash = _hash_new_password(tpw, user["pw_hash"], app_module=app_module)
        _apply_password_update(conn, meta, user["uid"], new_hash)
        conn.execute("UPDATE password_reset_tokens SET used_at = ? WHERE user_id = ? AND used_at IS NULL", (now_s, user["uid"]))
        _mark_requests_status(conn, user["uid"], "completed", "admin:" + admin_actor)
        _log_audit(conn, "admin:" + admin_actor, "V2_PASSWORD_SET_TEMP_BY_ADMIN", "user:" + user["username"], "temp_password_assigned")
        conn.commit()
        return True, f"Temporary password set for '{user['username']}'. Share it securely and ask them to change it after signing in."
    except Exception as exc:
        conn.rollback()
        return False, f"Failed to set password ({type(exc).__name__}): {exc}"
    finally:
        conn.close()


def list_reset_requests(limit: int = 40) -> dict:
    ensure_reset_table()
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT id, user_id, username, contact_note, status, requested_ip, requested_at, handled_by, handled_at "
            "FROM password_reset_requests ORDER BY CASE status WHEN 'pending' THEN 0 WHEN 'code_issued' THEN 1 ELSE 2 END, id DESC LIMIT ?",
            (int(limit),),
        ).fetchall()
        pending_cnt = conn.execute(
            "SELECT COUNT(*) FROM password_reset_requests WHERE status = 'pending'"
        ).fetchone()[0]
        meta = _users_meta(conn)
        sel_role = ", role" if meta["has_role"] else ", '' AS role"
        sel_active = ", COALESCE(active, 1) AS active" if meta["has_active"] else ", 1 AS active"
        users = [
            dict(r) for r in conn.execute(
                f"SELECT username{sel_role}{sel_active} FROM users ORDER BY LOWER(username)"
            ).fetchall()
            if r["active"]
        ]
        return {
            "ok": True,
            "pending_count": int(pending_cnt),
            "requests": [dict(r) for r in rows],
            "active_users": users,
        }
    finally:
        conn.close()


def dismiss_reset_request(req_id: int, admin_actor: str) -> tuple[bool, str]:
    ensure_reset_table()
    now_s = _fmt_ts(_utc_now())
    conn = _connect()
    try:
        cur = conn.execute(
            "UPDATE password_reset_requests SET status = 'dismissed', handled_by = ?, handled_at = ? WHERE id = ?",
            ("admin:" + admin_actor, now_s, int(req_id)),
        )
        conn.commit()
        if cur.rowcount == 0:
            return False, "Request not found."
        return True, "Request dismissed."
    finally:
        conn.close()


def user_has_recovery(user_id) -> bool:
    ensure_reset_table()
    conn = _connect()
    try:
        return bool(conn.execute("SELECT 1 FROM user_recovery_secrets WHERE user_id = ?", (user_id,)).fetchone())
    finally:
        conn.close()


def setup_user_recovery(
    user_id,
    current_password: str,
    q1: str,
    a1: str,
    q2: str,
    a2: str,
    app_module=None,
) -> tuple[bool, str, str | None]:
    ensure_reset_table()
    q1, q2 = str(q1 or "").strip(), str(q2 or "").strip()
    na1, na2 = _norm_answer(a1), _norm_answer(a2)
    if not current_password:
        return False, "Enter your current password to confirm this change.", None
    if len(q1) < 8 or len(q2) < 8 or q1.lower() == q2.lower():
        return False, "Choose two different security questions.", None
    if len(na1) < 2 or len(na2) < 2:
        return False, "Both security answers must be at least 2 characters long.", None

    conn = _connect()
    try:
        meta = _users_meta(conn)
        user = conn.execute(
            f"SELECT {meta['id_col']} AS uid, username, {meta['pw_col']} AS pw_hash FROM users WHERE {meta['id_col']} = ? LIMIT 1",
            (user_id,),
        ).fetchone()
        if not user:
            return False, "User account not found.", None
        if not _verify_existing_password(current_password, user["pw_hash"], app_module=app_module):
            return False, "Current password is incorrect.", None

        raw_key = "".join(secrets.choice(CODE_ALPHABET) for _ in range(12))
        pretty_key = raw_key[:4] + "-" + raw_key[4:8] + "-" + raw_key[8:]
        now_s = _fmt_ts(_utc_now())

        conn.execute(
            """
            INSERT INTO user_recovery_secrets
            (user_id, username, question_1, answer_1_hash, question_2, answer_2_hash, recovery_code_hash, failed_attempts, locked_until, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 0, NULL, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                username = excluded.username,
                question_1 = excluded.question_1,
                answer_1_hash = excluded.answer_1_hash,
                question_2 = excluded.question_2,
                answer_2_hash = excluded.answer_2_hash,
                recovery_code_hash = excluded.recovery_code_hash,
                failed_attempts = 0,
                locked_until = NULL,
                updated_at = excluded.updated_at
            """,
            (
                user["uid"],
                user["username"],
                q1[:160],
                _pbkdf2_hash(na1),
                q2[:160],
                _pbkdf2_hash(na2),
                _pbkdf2_hash(raw_key),
                now_s,
            ),
        )
        _log_audit(conn, user["username"], "V2_RECOVERY_SETUP_UPDATED", "user:" + user["username"], "questions_and_key_saved")
        conn.commit()
        return True, "Account recovery saved. Copy and store your personal Recovery Key somewhere safe—it is shown only once.", pretty_key
    except Exception as exc:
        conn.rollback()
        return False, f"Could not save recovery settings ({type(exc).__name__}): {exc}", None
    finally:
        conn.close()


def get_recovery_questions(username: str) -> dict:
    ensure_reset_table()
    uname = str(username or "").strip()
    if not uname:
        return {"ok": False, "configured": False, "message": "Enter your username first."}
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT question_1, question_2 FROM user_recovery_secrets WHERE LOWER(username) = LOWER(?) LIMIT 1",
            (uname,),
        ).fetchone()
        if not row:
            return {
                "ok": True,
                "configured": False,
                "message": "Self-service recovery is not set up for that account yet. Use the 'Reset Code (Admin / Email)' tab instead.",
            }
        return {"ok": True, "configured": True, "question_1": row["question_1"], "question_2": row["question_2"]}
    finally:
        conn.close()


def complete_recovery_reset(
    username: str,
    recovery_code: str,
    answer_1: str,
    answer_2: str,
    new_password: str,
    confirm_password: str,
    app_module=None,
) -> tuple[bool, str]:
    ensure_reset_table()
    uname = str(username or "").strip()
    new_pw = str(new_password or "")
    conf_pw = str(confirm_password or "")
    norm_key = _norm_code(recovery_code)
    na1, na2 = _norm_answer(answer_1), _norm_answer(answer_2)

    if not uname:
        return False, "Username is required."
    if len(new_pw) < 8:
        return False, "New password must be at least 8 characters long."
    if new_pw != conf_pw:
        return False, "New password and confirmation do not match."
    if not norm_key and (not na1 or not na2):
        return False, "Enter either your personal Recovery Key OR both security answers."

    now = _utc_now()
    conn = _connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        meta = _users_meta(conn)
        sel_active = ", COALESCE(active, 1) AS active" if meta["has_active"] else ", 1 AS active"
        user = conn.execute(
            f"SELECT {meta['id_col']} AS uid, username, {meta['pw_col']} AS pw_hash{sel_active} "
            "FROM users WHERE LOWER(username) = LOWER(?) LIMIT 1",
            (uname,),
        ).fetchone()
        if not user or not user["active"]:
            return False, "Recovery details did not match, or self-service recovery is not configured."

        sec = conn.execute("SELECT * FROM user_recovery_secrets WHERE user_id = ? LIMIT 1", (user["uid"],)).fetchone()
        if not sec:
            return False, "Recovery details did not match, or self-service recovery is not configured."

        lock_dt = _parse_ts(sec["locked_until"])
        if lock_dt and now < lock_dt:
            mins = max(1, int((lock_dt - now).total_seconds() // 60) + 1)
            return False, f"Too many failed recovery attempts. Try again in {mins} minute(s) or ask your System Admin."

        matched_key = bool(norm_key) and _pbkdf2_verify(norm_key, sec["recovery_code_hash"])
        matched_qs = (
            bool(na1 and na2)
            and _pbkdf2_verify(na1, sec["answer_1_hash"])
            and _pbkdf2_verify(na2, sec["answer_2_hash"])
        )
        if not (matched_key or matched_qs):
            attempts = int(sec["failed_attempts"] or 0) + 1
            locked_until = _fmt_ts(now + timedelta(minutes=15)) if attempts >= MAX_RECOVERY_ATTEMPTS else None
            conn.execute(
                "UPDATE user_recovery_secrets SET failed_attempts = ?, locked_until = ? WHERE user_id = ?",
                (0 if locked_until else attempts, locked_until, user["uid"]),
            )
            _log_audit(conn, user["username"], "V2_RECOVERY_RESET_FAILED", "user:" + user["username"], f"attempts={attempts}")
            conn.commit()
            if locked_until:
                return False, "Too many failed recovery attempts. Self-service recovery is locked for 15 minutes."
            return False, f"Recovery details did not match ({max(0, MAX_RECOVERY_ATTEMPTS - attempts)} attempt(s) remaining)."

        new_hash = _hash_new_password(new_pw, user["pw_hash"], app_module=app_module)
        _apply_password_update(conn, meta, user["uid"], new_hash)
        conn.execute(
            "UPDATE user_recovery_secrets SET failed_attempts = 0, locked_until = NULL WHERE user_id = ?",
            (user["uid"],),
        )
        conn.execute("UPDATE password_reset_tokens SET used_at = ? WHERE user_id = ? AND used_at IS NULL", (_fmt_ts(now), user["uid"]))
        _mark_requests_status(conn, user["uid"], "completed", user["username"])
        _log_audit(conn, user["username"], "V2_RECOVERY_RESET_COMPLETED", "user:" + user["username"], "key" if matched_key else "questions")
        conn.commit()
        return True, f"Password reset successfully for '{user['username']}'. You can now sign in with your new password."
    except Exception as exc:
        conn.rollback()
        return False, f"Could not reset password ({type(exc).__name__}): {exc}"
    finally:
        conn.close()


if __name__ == "__main__":
    if len(sys.argv) < 2 or not sys.argv[1].strip():
        print("Usage: py phi_password_reset.py <username>")
        raise SystemExit(1)
    target = sys.argv[1].strip()
    ok, reason, code, _email = create_reset_token(target, actor="local_host_cli", ttl_minutes=DEFAULT_TTL_MINUTES)
    if not ok or not code:
        print(f"ERROR: Could not create reset code for {target!r} ({reason}).")
        raise SystemExit(1)
    print(f"One-time reset code for {target!r}: {code}")
    print(f"Expires in {DEFAULT_TTL_MINUTES} minutes (single use). Enter it under 'Forgot Password?' -> Step 2 on /welcome.")
