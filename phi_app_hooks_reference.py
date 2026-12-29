"""Reference extract of the two integration hook blocks injected into phi_app.py.

IMPORTANT: This file is NOT the full phi_app.py (which resides only on the local host PC).
It contains the exact latest effective EPHIM_AUTH_RESET (?v=auth9) and EPHIM_DHIS2
blocks plus the enforce_observer_readonly_guardrail() allowlist entries added by v4.
"""

# Observer read-only guardrail allowlist entries added in phi_app.py:
#   "/api/v2/auth/me",
#   "/api/v2/auth/forgot-password",
#   "/api/v2/auth/reset-password",
#   "/api/v2/auth/change-password",
#   "/api/v2/auth/recovery-questions",
#   "/api/v2/auth/recovery-reset",


# === EPHIM_AUTH_RESET_START ===
def _ephim_register_auth_reset_routes(_app):
    import re as _ar_re
    import sys as _ar_sys
    from flask import jsonify, redirect, request, session
    from phi_password_reset import (
        admin_set_temp_password,
        change_password_with_current,
        complete_password_reset,
        complete_recovery_reset,
        create_reset_token,
        dismiss_reset_request,
        ensure_reset_table,
        get_recovery_questions,
        list_reset_requests,
        request_password_reset,
        setup_user_recovery,
        user_has_recovery,
    )

    ensure_reset_table()

    def _is_active_staff():
        if session.get("user_id") is None or session.get("ephim_guest_observer"):
            return False
        boot = globals().get("SERVER_BOOT_ID")
        if boot is not None and session.get("boot_id") != boot:
            return False
        return True

    def _is_active_admin():
        if not _is_active_staff():
            return False
        role = str(session.get("role") or "").strip().lower()
        return ("admin" in role) and ("observer" not in role) and ("guest" not in role)

    def _bind(rule, endpoint, view_fn, methods):
        for r in list(_app.url_map.iter_rules()):
            if r.rule == rule:
                _app.view_functions[r.endpoint] = view_fn
                return
        _app.add_url_rule(rule, endpoint, view_fn, methods=methods)

    has_login_get = any(
        r.rule == "/login" and "GET" in (r.methods or set())
        for r in _app.url_map.iter_rules()
    )
    if not has_login_get and "ephim_login_get_redirect" not in _app.view_functions:
        _app.add_url_rule("/login", "ephim_login_get_redirect", lambda: redirect("/"), methods=["GET"])

    def _auth_me():
        if not _is_active_staff():
            return jsonify({"authenticated": False, "is_guest": bool(session.get("ephim_guest_observer")), "is_admin": False})
        uid = session.get("user_id")
        is_adm = _is_active_admin()
        pend = list_reset_requests(limit=1)["pending_count"] if is_adm else 0
        return jsonify({
            "authenticated": True,
            "is_guest": False,
            "username": str(session.get("username") or ""),
            "role": str(session.get("role") or ""),
            "is_admin": is_adm,
            "has_recovery": user_has_recovery(uid),
            "pending_reset_count": pend,
        })

    def _forgot_pw():
        data = request.get_json(silent=True) or request.form or {}
        uname = str(data.get("username") or "").strip()
        note = str(data.get("contact_note") or "").strip()
        if not uname:
            return jsonify({"ok": False, "message": "Please enter your username."}), 400
        return jsonify(request_password_reset(uname, contact_note=note, client_ip=request.remote_addr or "")), 200

    def _reset_pw():
        data = request.get_json(silent=True) or request.form or {}
        cur_mod = _ar_sys.modules.get(__name__)
        ok, msg = complete_password_reset(
            str(data.get("username") or "").strip(),
            str(data.get("reset_code") or "").strip(),
            str(data.get("new_password") or ""),
            str(data.get("confirm_password") or ""),
            app_module=cur_mod,
        )
        return jsonify({"ok": ok, "message": msg, "error": ("" if ok else msg)}), (200 if ok else 400)

    def _change_pw():
        data = request.get_json(silent=True) or request.form or {}
        cur_mod = _ar_sys.modules.get(__name__)
        ok, msg = change_password_with_current(
            str(data.get("username") or "").strip(),
            str(data.get("current_password") or ""),
            str(data.get("new_password") or ""),
            str(data.get("confirm_password") or ""),
            app_module=cur_mod,
        )
        return jsonify({"ok": ok, "message": msg, "error": ("" if ok else msg)}), (200 if ok else 400)

    def _setup_recovery():
        if not _is_active_staff():
            return jsonify({"ok": False, "error": "Please sign in first."}), 401
        data = request.get_json(silent=True) or request.form or {}
        cur_mod = _ar_sys.modules.get(__name__)
        ok, msg, rk = setup_user_recovery(
            session.get("user_id"),
            str(data.get("current_password") or ""),
            str(data.get("question_1") or ""),
            str(data.get("answer_1") or ""),
            str(data.get("question_2") or ""),
            str(data.get("answer_2") or ""),
            app_module=cur_mod,
        )
        return jsonify({"ok": ok, "message": msg, "error": ("" if ok else msg), "recovery_key": rk}), (200 if ok else 400)

    def _rec_questions():
        data = request.get_json(silent=True) or request.form or {}
        res = get_recovery_questions(str(data.get("username") or "").strip())
        return jsonify(res), (200 if res.get("ok") else 400)

    def _rec_reset():
        data = request.get_json(silent=True) or request.form or {}
        cur_mod = _ar_sys.modules.get(__name__)
        ok, msg = complete_recovery_reset(
            str(data.get("username") or "").strip(),
            str(data.get("recovery_code") or "").strip(),
            str(data.get("answer_1") or ""),
            str(data.get("answer_2") or ""),
            str(data.get("new_password") or ""),
            str(data.get("confirm_password") or ""),
            app_module=cur_mod,
        )
        return jsonify({"ok": ok, "message": msg, "error": ("" if ok else msg)}), (200 if ok else 400)

    def _admin_list_reqs():
        if not _is_active_admin():
            return jsonify({"ok": False, "error": "System Admin role required."}), 403
        return jsonify(list_reset_requests()), 200

    def _admin_gen_reset():
        if not _is_active_admin():
            return jsonify({"ok": False, "error": "System Admin role required."}), 403
        data = request.get_json(silent=True) or request.form or {}
        uname = str(data.get("username") or "").strip()
        actor = str(session.get("username") or "admin")
        ok, reason, code, _email = create_reset_token(uname, actor="admin:" + actor, ttl_minutes=15)
        if not ok or not code:
            return jsonify({"ok": False, "error": f"Could not generate reset code ({reason})."}), 400
        return jsonify({"ok": True, "username": uname, "reset_code": code, "expires_in_minutes": 15})

    def _admin_temp_pw():
        if not _is_active_admin():
            return jsonify({"ok": False, "error": "System Admin role required."}), 403
        data = request.get_json(silent=True) or request.form or {}
        cur_mod = _ar_sys.modules.get(__name__)
        ok, msg = admin_set_temp_password(
            str(data.get("username") or "").strip(),
            str(data.get("temp_password") or ""),
            str(session.get("username") or "admin"),
            app_module=cur_mod,
        )
        return jsonify({"ok": ok, "message": msg, "error": ("" if ok else msg)}), (200 if ok else 400)

    def _admin_dismiss():
        if not _is_active_admin():
            return jsonify({"ok": False, "error": "System Admin role required."}), 403
        data = request.get_json(silent=True) or request.form or {}
        ok, msg = dismiss_reset_request(int(data.get("id") or 0), str(session.get("username") or "admin"))
        return jsonify({"ok": ok, "message": msg}), (200 if ok else 400)

    _bind("/api/v2/auth/me", "ephim_auth_me", _auth_me, ["GET"])
    _bind("/api/v2/auth/forgot-password", "ephim_auth_forgot_pw", _forgot_pw, ["POST"])
    _bind("/api/v2/auth/reset-password", "ephim_auth_reset_pw", _reset_pw, ["POST"])
    _bind("/api/v2/auth/change-password", "ephim_auth_change_pw", _change_pw, ["POST"])
    _bind("/api/v2/auth/setup-recovery", "ephim_auth_setup_rec", _setup_recovery, ["POST"])
    _bind("/api/v2/auth/recovery-questions", "ephim_auth_rec_q", _rec_questions, ["POST"])
    _bind("/api/v2/auth/recovery-reset", "ephim_auth_rec_reset", _rec_reset, ["POST"])
    _bind("/api/v2/auth/admin-reset-requests", "ephim_auth_admin_reqs", _admin_list_reqs, ["GET"])
    _bind("/api/v2/auth/admin-generate-reset", "ephim_auth_admin_gen_reset", _admin_gen_reset, ["POST"])
    _bind("/api/v2/auth/admin-set-temp-password", "ephim_auth_admin_temp_pw", _admin_temp_pw, ["POST"])
    _bind("/api/v2/auth/admin-dismiss-reset", "ephim_auth_admin_dismiss", _admin_dismiss, ["POST"])

    def _inject_welcome_auth_js(resp):
        try:
            p = (request.path or "/").rstrip("/").lower() or "/"
            if p == "/static/ephim_welcome_auth.js":
                resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
                return resp
            if resp.status_code != 200:
                return resp
            ce = (resp.headers.get("Content-Encoding") or "").lower()
            if ce in ("gzip", "br", "deflate"):
                return resp
            is_skip = p.startswith("/static/") or p.startswith("/api/") or p.startswith("/public-portal")
            if is_skip:
                return resp
            ct = (resp.content_type or "").lower()
            if "html" not in ct:
                return resp

            is_root = (p == "/")
            is_welcome = (p == "/welcome")
            is_staff = _is_active_staff()
            if not (is_root or is_welcome or is_staff):
                return resp

            resp.direct_passthrough = False
            html = resp.get_data().decode("utf-8", errors="replace")
            hl = html.lower()

            is_login_card = (
                is_root
                and (not is_staff)
                and bool(_ar_re.search(r"type\s*=\s*['\"]?password\b", hl))
                and ("sign in to your role workspace" in hl or "login to e-phim" in hl)
            )

            if is_login_card and "ephimInlinePwBar" not in html:
                bar_html = (
                    '<div id="ephimInlinePwBar" style="margin:12px 0 10px;display:flex;flex-wrap:wrap;'
                    'align-items:center;justify-content:center;gap:8px;font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;">'
                    '<button type="button" id="ephimInlineForgotBtn" data-ephim-pw-open="forgot" '
                    'style="min-height:36px;padding:6px 14px;border:1.5px solid #0284c7;border-radius:999px;'
                    'background:#f0f9ff;color:#0369a1;font-weight:800;font-size:0.8rem;cursor:pointer;">'
                    'Forgot Password?</button>'
                    '<button type="button" id="ephimInlineChangeBtn" data-ephim-pw-open="change" '
                    'style="min-height:36px;padding:6px 14px;border:1.5px solid #0f766e;border-radius:999px;'
                    'background:#f0fdfa;color:#115e59;font-weight:800;font-size:0.8rem;cursor:pointer;">'
                    'Change Password</button>'
                    '</div>'
                )
                form_matches = list(_ar_re.finditer(r"<form\b[^>]*>[\s\S]*?</form>", html, flags=_ar_re.IGNORECASE))
                target_m = None
                for m in form_matches:
                    blk = m.group(0).lower()
                    open_m = _ar_re.match(r"<form\b[^>]*>", blk, flags=_ar_re.IGNORECASE)
                    ot = open_m.group(0) if open_m else ""
                    has_pw = bool(_ar_re.search(r"type\s*=\s*['\"]?password\b", blk))
                    if has_pw and "/login" in ot:
                        target_m = m
                        break
                if target_m is None:
                    for m in form_matches:
                        blk = m.group(0).lower()
                        has_pw = bool(_ar_re.search(r"type\s*=\s*['\"]?password\b", blk))
                        if has_pw and ("login to e-phim" in blk or "sign in" in blk) and "confirm password" not in blk:
                            target_m = m
                            break
                if target_m is not None:
                    html = html[:target_m.end()] + bar_html + html[target_m.end():]

            elif is_welcome and "ephimWelcomePwLinks" not in html:
                wbar = (
                    '<div id="ephimWelcomePwLinks" style="max-width:720px;margin:18px auto 28px;padding:12px 16px;'
                    'display:flex;flex-wrap:wrap;align-items:center;justify-content:center;gap:10px;'
                    'background:rgba(255,255,255,0.92);border:1px solid #cbd5e1;border-radius:14px;'
                    'font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;">'
                    '<a href="/" style="min-height:36px;padding:7px 15px;border-radius:999px;background:#0f766e;'
                    'color:#fff;font-weight:800;font-size:0.8rem;text-decoration:none;display:inline-flex;align-items:center;">'
                    'Staff Login / Register &rarr;</a>'
                    '<button type="button" data-ephim-pw-open="forgot" '
                    'style="min-height:36px;padding:6px 14px;border:1.5px solid #0284c7;border-radius:999px;'
                    'background:#f0f9ff;color:#0369a1;font-weight:800;font-size:0.8rem;cursor:pointer;">'
                    'Forgot Password?</button>'
                    '<button type="button" data-ephim-pw-open="change" '
                    'style="min-height:36px;padding:6px 14px;border:1.5px solid #0f766e;border-radius:999px;'
                    'background:#f0fdfa;color:#115e59;font-weight:800;font-size:0.8rem;cursor:pointer;">'
                    'Change Password</button>'
                    '</div>'
                )
                if _ar_re.search(r"</body>", html, flags=_ar_re.IGNORECASE):
                    last_b = list(_ar_re.finditer(r"</body>", html, flags=_ar_re.IGNORECASE))[-1]
                    html = html[:last_b.start()] + wbar + html[last_b.start():]
                else:
                    html = html + wbar

            if is_login_card or is_welcome or is_staff:
                tag = '<script src="/static/ephim_welcome_auth.js?v=auth9" defer></script>'
                if "ephim_welcome_auth.js" in html:
                    html = _ar_re.sub(r"ephim_welcome_auth\.js(\?v=[^\"'>\s]*)?", "ephim_welcome_auth.js?v=auth9", html)
                elif _ar_re.search(r"</body>", html, flags=_ar_re.IGNORECASE):
                    last_body = list(_ar_re.finditer(r"</body>", html, flags=_ar_re.IGNORECASE))[-1]
                    html = html[:last_body.start()] + tag + html[last_body.start():]
                else:
                    html = html + tag
                resp.set_data(html)
                resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        except Exception as _exc:
            print("[EPHIM_AUTH_INJECT_ERROR]", request.path, type(_exc).__name__, _exc)
        return resp

    _funcs = _app.after_request_funcs.setdefault(None, [])
    _funcs[:] = [_f for _f in _funcs if getattr(_f, "__name__", "") != "_inject_welcome_auth_js"]
    _insert_at = 0
    for _i, _fn in enumerate(_funcs):
        if getattr(_fn, "__name__", "") == "disable_html_caching":
            _insert_at = _i + 1
            break
    _funcs.insert(_insert_at, _inject_welcome_auth_js)

# Invocation inside phi_app.py (placed before if __name__ == "__main__":):
# _ephim_register_auth_reset_routes(app)
# === EPHIM_AUTH_RESET_END ===


# === EPHIM_DHIS2_START ===
def _ephim_register_dhis2_routes(_app):
    import hmac as _dh_hmac
    import json as _dh_json
    import os as _dh_os
    import re as _dh_re
    from flask import Response, jsonify, redirect, request, session
    from phi_dhis2_sync import (
        DHIS2_PAGE_HTML,
        MAX_UPLOAD_BYTES,
        SAMPLE_CSV,
        ensure_dhis2_tables,
        get_dhis2_dashboard_data,
        ingest_normalized_records,
        ingest_uploaded_file,
        parse_dhis2_json_payload,
        pull_from_dhis2_api,
        save_data_element_map,
        save_org_unit_map,
    )

    ensure_dhis2_tables()

    def _is_active_staff():
        if session.get("user_id") is None or session.get("ephim_guest_observer"):
            return False
        boot = globals().get("SERVER_BOOT_ID")
        if boot is not None and session.get("boot_id") != boot:
            return False
        return True

    def _is_mapper_role():
        if not _is_active_staff():
            return False
        role = str(session.get("role") or "").strip().lower()
        return ("admin" in role or "epi" in role) and ("observer" not in role) and ("guest" not in role)

    def _bind(rule, endpoint, fn, methods):
        for r in list(_app.url_map.iter_rules()):
            if r.rule == rule:
                _app.view_functions[r.endpoint] = fn
                return
        _app.add_url_rule(rule, endpoint, fn, methods=methods)

    def _page():
        if not _is_active_staff():
            return redirect("/")
        return Response(DHIS2_PAGE_HTML, mimetype="text/html; charset=utf-8")

    def _sample_csv():
        if not _is_active_staff():
            return jsonify({"ok": False, "error": "Sign in required."}), 401
        return Response(
            SAMPLE_CSV,
            mimetype="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="dhis2_facility_sample.csv"'},
        )

    def _status():
        if not _is_active_staff():
            return jsonify({"ok": False, "error": "Active staff session required."}), 403
        return jsonify(get_dhis2_dashboard_data()), 200

    def _import_file():
        if not _is_active_staff():
            return jsonify({"ok": False, "error": "Active staff session required."}), 403
        f = request.files.get("file")
        if not f or not f.filename:
            return jsonify({"ok": False, "error": "Choose a CSV, JSON, or XLSX file to upload."}), 400
        rtype = str(request.form.get("report_type") or "aggregate").strip().lower()
        raw_bytes = f.stream.read(MAX_UPLOAD_BYTES + 1)
        res = ingest_uploaded_file(f.filename, raw_bytes, str(session.get("username") or "staff"), report_type=rtype)
        return jsonify(res), (200 if res.get("ok") else 400)

    def _pull():
        if not _is_active_staff():
            return jsonify({"ok": False, "error": "Active staff session required."}), 403
        data = request.get_json(silent=True) or {}
        res = pull_from_dhis2_api(
            str(session.get("username") or "staff"),
            mode=str(data.get("mode") or "aggregate"),
            org_unit=str(data.get("org_unit") or ""),
            data_set=str(data.get("data_set") or ""),
            period=str(data.get("period") or ""),
            start_date=str(data.get("start_date") or ""),
            end_date=str(data.get("end_date") or ""),
        )
        return jsonify(res), (200 if res.get("ok") else 400)

    def _ingest_webhook():
        actor = ""
        if _is_active_staff():
            actor = "staff:" + str(session.get("username") or "staff")
        else:
            expected = _dh_os.environ.get("EPHIM_DHIS2_INGEST_KEY", "").strip()
            if not expected:
                return jsonify({"ok": False, "error": "Webhook key (EPHIM_DHIS2_INGEST_KEY) is not configured."}), 503
            provided = (request.headers.get("X-EPHIM-API-Key") or "").strip()
            if not provided or not _dh_hmac.compare_digest(provided, expected):
                return jsonify({"ok": False, "error": "Invalid or missing X-EPHIM-API-Key."}), 401
            actor = "dhis2_webhook"
        raw_payload = request.stream.read(MAX_UPLOAD_BYTES + 1)
        if len(raw_payload) > MAX_UPLOAD_BYTES:
            return jsonify({"ok": False, "error": "Webhook payload is too large (max 5 MB)."}), 413
        try:
            payload = _dh_json.loads(raw_payload.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return jsonify({"ok": False, "error": "Valid JSON payload required."}), 400
        recs = parse_dhis2_json_payload(payload)
        if not recs:
            return jsonify({"ok": False, "error": "No valid DHIS2 facility report records found in payload."}), 400
        res = ingest_normalized_records(recs, "dhis2_webhook", actor, mode_label="webhook_push")
        return jsonify(res), (200 if res.get("ok") else 400)

    def _map_ou():
        if not _is_mapper_role():
            return jsonify({"ok": False, "error": "Admin or Epidemiologist role required."}), 403
        d = request.get_json(silent=True) or {}
        ok, msg = save_org_unit_map(
            d.get("org_unit_uid", ""), d.get("facility_name", ""), d.get("region", ""),
            d.get("woreda", ""), d.get("facility_type", ""), str(session.get("username") or "admin"),
        )
        return jsonify({"ok": ok, "message": msg, "error": ("" if ok else msg)}), (200 if ok else 400)

    def _map_de():
        if not _is_mapper_role():
            return jsonify({"ok": False, "error": "Admin or Epidemiologist role required."}), 403
        d = request.get_json(silent=True) or {}
        ok, msg = save_data_element_map(
            d.get("data_element_uid", ""), d.get("hazard", ""), d.get("metric_type", "cases"),
            d.get("description", ""), str(session.get("username") or "admin"),
        )
        return jsonify({"ok": ok, "message": msg, "error": ("" if ok else msg)}), (200 if ok else 400)

    _bind("/dhis2-sync", "ephim_dhis2_page", _page, ["GET"])
    _bind("/api/v2/dhis2/sample.csv", "ephim_dhis2_sample_csv", _sample_csv, ["GET"])
    _bind("/api/v2/dhis2/status", "ephim_dhis2_status", _status, ["GET"])
    _bind("/api/v2/dhis2/import-file", "ephim_dhis2_import_file", _import_file, ["POST"])
    _bind("/api/v2/dhis2/pull", "ephim_dhis2_pull", _pull, ["POST"])
    _bind("/api/v2/dhis2/ingest", "ephim_dhis2_ingest", _ingest_webhook, ["POST"])
    _bind("/api/v2/dhis2/map/org-unit", "ephim_dhis2_map_ou", _map_ou, ["POST"])
    _bind("/api/v2/dhis2/map/data-element", "ephim_dhis2_map_de", _map_de, ["POST"])

    def _inject_dhis2_nav_pill(resp):
        try:
            p = (request.path or "/").rstrip("/").lower() or "/"
            if p in ("/welcome", "/login", "/dhis2-sync") or p.startswith(("/static/", "/api/", "/public-portal")):
                return resp
            if resp.status_code != 200 or not _is_active_staff():
                return resp
            if "html" not in (resp.content_type or "").lower():
                return resp
            if (resp.headers.get("Content-Encoding") or "").lower() in ("gzip", "br", "deflate"):
                return resp
            resp.direct_passthrough = False
            html = resp.get_data().decode("utf-8", errors="replace")
            if "ephimDhis2NavLink" in html:
                return resp
            snippet = (
                "<script>(function(){"
                "function add(){if(document.getElementById('ephimDhis2NavLink'))return;"
                "var a=document.createElement('a');a.id='ephimDhis2NavLink';a.href='/dhis2-sync';"
                "a.textContent='DHIS2 Reports';"
                "a.style.cssText='padding:8px 13px;border:1.5px solid #0284c7;border-radius:999px;background:#f0f9ff;color:#0369a1;font-size:0.76rem;font-weight:800;text-decoration:none;box-shadow:0 4px 14px rgba(15,23,42,0.16);font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;';"
                "var bar=document.getElementById('ephimAccountPillBar');"
                "if(bar){bar.insertBefore(a,bar.firstChild);}else{a.style.position='fixed';a.style.right='16px';a.style.bottom='176px';a.style.zIndex='9888';document.body.appendChild(a);}}"
                "if(document.readyState==='loading'){document.addEventListener('DOMContentLoaded',function(){setTimeout(add,350);});}else{setTimeout(add,350);}"
                "setTimeout(function(){var a=document.getElementById('ephimDhis2NavLink');var b=document.getElementById('ephimAccountPillBar');if(a&&b&&a.parentNode!==b){a.style.position='';a.style.right='';a.style.bottom='';b.insertBefore(a,b.firstChild);}},1200);"
                "})();</script>"
            )
            if _dh_re.search(r"</body>", html, flags=_dh_re.IGNORECASE):
                last_b = list(_dh_re.finditer(r"</body>", html, flags=_dh_re.IGNORECASE))[-1]
                html = html[:last_b.start()] + snippet + html[last_b.start():]
            else:
                html = html + snippet
            resp.set_data(html)
        except Exception as _exc:
            print("[EPHIM_DHIS2_NAV_ERROR]", request.path, type(_exc).__name__, _exc)
        return resp

    _funcs = _app.after_request_funcs.setdefault(None, [])
    _insert_at = 0
    for _i, _fn in enumerate(_funcs):
        if getattr(_fn, "__name__", "") == "disable_html_caching":
            _insert_at = _i + 1
            break
    _funcs.insert(_insert_at, _inject_dhis2_nav_pill)

# Invocation inside phi_app.py (placed before if __name__ == "__main__":):
# _ephim_register_dhis2_routes(app)
# === EPHIM_DHIS2_END ===
