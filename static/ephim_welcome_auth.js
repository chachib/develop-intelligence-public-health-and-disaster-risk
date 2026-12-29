(function () {
    if (window.__ephimWelcomeAuthV9) return;
    window.__ephimWelcomeAuthV9 = true;

    var LAST_USER_KEY = "ephim_last_username";
    var DEFAULT_QUESTIONS = [
        "What is the name of the first town or neighborhood you lived in?",
        "What is the name of your first school?",
        "What is the first name of a childhood friend or mentor?",
        "What was your first job title or workplace?",
        "What is the name of a favorite teacher?",
        "What city were you born in?"
    ];

    function esc(s) {
        return String(s || "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#39;");
    }

    function isVisible(el) {
        if (!el || !el.getBoundingClientRect) return false;
        var st = window.getComputedStyle(el);
        if (st.display === "none" || st.visibility === "hidden" || parseFloat(st.opacity) === 0) return false;
        var r = el.getBoundingClientRect();
        return r.width > 10 && r.height > 10;
    }

    function getSavedUser() {
        try { return localStorage.getItem(LAST_USER_KEY) || ""; } catch (e) { return ""; }
    }

    function saveUser(u, remember) {
        try {
            if (remember && u) localStorage.setItem(LAST_USER_KEY, u);
            else localStorage.removeItem(LAST_USER_KEY);
        } catch (e) {}
    }

    function copyText(txt, onDone) {
        if (navigator.clipboard && navigator.clipboard.writeText) {
            navigator.clipboard.writeText(txt).then(function () { if (onDone) onDone(); })
                .catch(function () { window.prompt("Copy this value:", txt); });
        } else {
            window.prompt("Copy this value:", txt);
        }
    }

    function postJson(url, payload) {
        return fetch(url, {
            method: "POST",
            credentials: "same-origin",
            headers: { "Content-Type": "application/json", "Accept": "application/json" },
            body: JSON.stringify(payload || {}),
        }).then(function (resp) {
            return resp.text().then(function (raw) {
                var data = null;
                try { data = raw ? JSON.parse(raw) : {}; } catch (e) { data = null; }
                return { ok: resp.ok, status: resp.status, data: data };
            });
        });
    }

    function getJson(url) {
        return fetch(url, {
            method: "GET",
            credentials: "same-origin",
            headers: { "Accept": "application/json" },
        }).then(function (resp) {
            return resp.text().then(function (raw) {
                var data = null;
                try { data = raw ? JSON.parse(raw) : {}; } catch (e) { data = null; }
                return { ok: resp.ok, status: resp.status, data: data };
            });
        });
    }

    function addPwToggle(inputEl) {
        if (!inputEl || !inputEl.parentNode || inputEl.dataset.ephimToggleAdded === "1") return;
        inputEl.dataset.ephimToggleAdded = "1";
        var parent = inputEl.parentNode;
        var existingBtns = parent.querySelectorAll("button[type='button']");
        for (var i = 0; i < existingBtns.length; i++) {
            if (/show|hide|eye/i.test((existingBtns[i].textContent || "") + " " + (existingBtns[i].getAttribute("aria-label") || ""))) {
                return;
            }
        }
        var row = document.createElement("div");
        var _mb = window.getComputedStyle(inputEl).marginBottom || "0px"; row.style.cssText = "display:flex;align-items:stretch;gap:6px;width:100%;margin-top:4px;margin-bottom:" + _mb + ";"; inputEl.style.marginBottom = "0";
        parent.insertBefore(row, inputEl);
        row.appendChild(inputEl);
        inputEl.style.marginTop = "0";
        inputEl.style.flex = "1";
        inputEl.style.minWidth = "0";

        var btn = document.createElement("button");
        btn.type = "button";
        btn.setAttribute("aria-label", "Show password");
        btn.textContent = "Show";
        btn.style.cssText =
            "padding:0 12px;border:1px solid #94a3b8;border-radius:8px;background:#f8fafc;" +
            "color:#334155;font-size:0.78rem;font-weight:700;cursor:pointer;white-space:nowrap;min-height:38px;";
        btn.addEventListener("click", function () {
            var isPw = inputEl.type === "password";
            inputEl.type = isPw ? "text" : "password";
            btn.textContent = isPw ? "Hide" : "Show";
            btn.setAttribute("aria-label", isPw ? "Hide password" : "Show password");
        });
        row.appendChild(btn);
    }

    function findInputs(form) {
        var u = form.querySelector('input[name="username"], input[autocomplete="username"], input[type="email"], input[type="text"]');
        var p = form.querySelector('input[name="password"], input[type="password"]');
        return { u: u, p: p };
    }

    function mkMsg(el, kind, htmlContent) {
        el.style.display = "block";
        var ok = kind === "ok";
        var info = kind === "info";
        el.style.background = ok ? "#dcfce7" : (info ? "#e0f2fe" : "#ffe4e6");
        el.style.color = ok ? "#14532d" : (info ? "#0c4a6e" : "#881337");
        el.style.border = "1px solid " + (ok ? "#16a34a" : (info ? "#0284c7" : "#e11d48"));
        el.innerHTML = htmlContent;
    }

    function openPasswordModal(startTab, prefillUser, targetUserInput, targetPwInput) {
        var prev = document.getElementById("ephimForgotPwModal");
        if (prev) prev.remove();

        var activeTab = (startTab === "change" || startTab === "recovery") ? startTab : "forgot";
        var uVal = esc(prefillUser || (targetUserInput ? targetUserInput.value : "") || getSavedUser() || "");

        var bg = document.createElement("div");
        bg.id = "ephimForgotPwModal";
        bg.setAttribute("role", "dialog");
        bg.setAttribute("aria-modal", "true");
        bg.style.cssText =
            "position:fixed;inset:0;z-index:10095;background:rgba(15,23,42,0.64);backdrop-filter:blur(4px);" +
            "display:flex;align-items:center;justify-content:center;padding:14px;font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;";

        var inpStyle = "display:block;width:100%;box-sizing:border-box;margin-top:4px;padding:8px 10px;border:1px solid #94a3b8;border-radius:8px;font-size:0.86rem;";
        var lblStyle = "font-size:0.75rem;font-weight:700;color:#334155;";

        bg.innerHTML =
            '<div style="background:#fff;color:#0f172a;border-radius:16px;max-width:540px;width:100%;max-height:92vh;overflow:auto;box-shadow:0 24px 60px rgba(15,23,42,0.34);">' +
            '<div style="display:flex;justify-content:space-between;align-items:center;padding:14px 18px;border-bottom:1px solid #e2e8f0;background:#f8fafc;">' +
            '<div><div style="font-size:1rem;font-weight:800;">Forgot or Change Password</div>' +
            '<div style="font-size:0.73rem;color:#475569;">Ask your Admin (or email), use Self-Service Recovery, or change with current password.</div></div>' +
            '<button type="button" id="ephimFpClose" style="border:none;background:#e2e8f0;border-radius:999px;padding:6px 12px;font-weight:800;cursor:pointer;">&#10005;</button></div>' +

            '<div style="display:flex;gap:6px;padding:10px 16px;border-bottom:1px solid #e2e8f0;background:#fff;flex-wrap:wrap;">' +
            '<button type="button" id="ephimTabForgot" style="flex:1;min-width:120px;min-height:36px;border-radius:999px;border:1px solid #0284c7;font-weight:800;font-size:0.75rem;cursor:pointer;">Reset Code (Admin/Email)</button>' +
            '<button type="button" id="ephimTabRecovery" style="flex:1;min-width:120px;min-height:36px;border-radius:999px;border:1px solid #7c3aed;font-weight:800;font-size:0.75rem;cursor:pointer;">Self-Service Recovery</button>' +
            '<button type="button" id="ephimTabChange" style="flex:1;min-width:120px;min-height:36px;border-radius:999px;border:1px solid #0f766e;font-weight:800;font-size:0.75rem;cursor:pointer;">Know Current PW</button></div>' +

            '<div style="padding:14px 18px;display:flex;flex-direction:column;gap:12px;">' +
            '<div id="ephimFpMsg" style="display:none;padding:10px 12px;border-radius:10px;font-size:0.79rem;line-height:1.4;font-weight:600;"></div>' +

            '<div id="ephimPaneForgot" style="display:flex;flex-direction:column;gap:12px;">' +
            '<form id="ephimFpReqForm" style="border:1px solid #cbd5e1;border-radius:12px;padding:12px;background:#f8fafc;display:flex;flex-direction:column;gap:8px;">' +
            '<div style="font-size:0.83rem;font-weight:800;">Step 1 &mdash; Notify System Admin (or Send Email Code)</div>' +
            '<label style="' + lblStyle + '">Username<input id="ephimFpReqUser" type="text" autocomplete="username" autocapitalize="none" spellcheck="false" value="' + uVal + '" required style="' + inpStyle + '"></label>' +
            '<label style="' + lblStyle + '">Phone / Contact Note for Admin (optional)<input id="ephimFpNote" type="text" maxlength="160" placeholder="e.g., Ext. 204 or call me on ..." style="' + inpStyle + '"></label>' +
            '<button type="submit" id="ephimFpReqBtn" style="min-height:38px;padding:8px 14px;border:none;border-radius:999px;background:#0284c7;color:#fff;font-weight:800;font-size:0.82rem;cursor:pointer;">Send Reset Request</button>' +
            '</form>' +
            '<form id="ephimFpSetForm" autocomplete="on" style="border:1px solid #cbd5e1;border-radius:12px;padding:12px;background:#fff;display:flex;flex-direction:column;gap:8px;">' +
            '<div style="font-size:0.83rem;font-weight:800;">Step 2 &mdash; Enter 15-Minute Code &amp; New Password</div>' +
            '<label style="' + lblStyle + '">Username<input id="ephimFpSetUser" name="username" type="text" autocomplete="username" autocapitalize="none" spellcheck="false" value="' + uVal + '" required style="' + inpStyle + '"></label>' +
            '<label style="' + lblStyle + '">One-Time Reset Code<input id="ephimFpCode" type="text" autocomplete="one-time-code" placeholder="XXXX-XXXX" required style="' + inpStyle + 'letter-spacing:0.06em;text-transform:uppercase;"></label>' +
            '<label style="' + lblStyle + '">New Password (min 8 chars)<input id="ephimFpNewPw" name="new-password" type="password" autocomplete="new-password" minlength="8" required style="' + inpStyle + '"></label>' +
            '<label style="' + lblStyle + '">Confirm New Password<input id="ephimFpConfPw" name="confirm-password" type="password" autocomplete="new-password" minlength="8" required style="' + inpStyle + '"></label>' +
            '<button type="submit" id="ephimFpSetBtn" style="min-height:40px;padding:8px 14px;border:none;border-radius:999px;background:#15803d;color:#fff;font-weight:800;font-size:0.84rem;cursor:pointer;">Reset Password</button>' +
            '</form>' +
            '<div style="font-size:0.71rem;color:#64748b;line-height:1.35;">Sole Admin locked out with no email or Recovery Key? On the server PC run <code style="background:#e2e8f0;padding:1px 4px;border-radius:4px;">py phi_password_reset.py &lt;username&gt;</code>.</div>' +
            '</div>' +

            '<form id="ephimPaneRecovery" autocomplete="on" style="display:none;flex-direction:column;gap:8px;border:1px solid #cbd5e1;border-radius:12px;padding:12px;background:#faf5ff;">' +
            '<div style="font-size:0.83rem;font-weight:800;">Instant Self-Service Reset (No Admin or Email Needed)</div>' +
            '<div style="font-size:0.72rem;color:#475569;">Use either your saved 12-character <strong>Recovery Key</strong> OR answer your 2 security questions.</div>' +
            '<label style="' + lblStyle + '">Username' +
            '<div style="display:flex;gap:6px;margin-top:4px;">' +
            '<input id="ephimRecUser" name="username" type="text" autocomplete="username" autocapitalize="none" spellcheck="false" value="' + uVal + '" required style="flex:1;padding:8px 10px;border:1px solid #94a3b8;border-radius:8px;font-size:0.86rem;">' +
            '<button type="button" id="ephimLoadQBtn" style="padding:0 12px;border:1px solid #7c3aed;border-radius:8px;background:#fff;color:#6d28d9;font-size:0.75rem;font-weight:800;cursor:pointer;white-space:nowrap;">Load Questions</button>' +
            '</div></label>' +
            '<label style="' + lblStyle + '">Option A &mdash; Personal Recovery Key<input id="ephimRecKey" type="text" placeholder="XXXX-XXXX-XXXX (leave blank if using questions)" style="' + inpStyle + 'text-transform:uppercase;letter-spacing:0.04em;"></label>' +
            '<div id="ephimRecQBox" style="display:none;flex-direction:column;gap:8px;padding:10px;background:#fff;border:1px dashed #a78bfa;border-radius:8px;">' +
            '<div style="font-size:0.72rem;font-weight:800;color:#6d28d9;">Option B &mdash; Security Questions</div>' +
            '<label style="' + lblStyle + '"><span id="ephimRecQ1Lbl">Question 1</span><input id="ephimRecA1" type="text" style="' + inpStyle + '"></label>' +
            '<label style="' + lblStyle + '"><span id="ephimRecQ2Lbl">Question 2</span><input id="ephimRecA2" type="text" style="' + inpStyle + '"></label>' +
            '</div>' +
            '<label style="' + lblStyle + '">New Password (min 8 chars)<input id="ephimRecNewPw" name="new-password" type="password" autocomplete="new-password" minlength="8" required style="' + inpStyle + '"></label>' +
            '<label style="' + lblStyle + '">Confirm New Password<input id="ephimRecConfPw" name="confirm-password" type="password" autocomplete="new-password" minlength="8" required style="' + inpStyle + '"></label>' +
            '<button type="submit" id="ephimRecBtn" style="min-height:40px;padding:8px 14px;border:none;border-radius:999px;background:#7c3aed;color:#fff;font-weight:800;font-size:0.84rem;cursor:pointer;">Reset Password Now</button>' +
            '</form>' +

            '<form id="ephimPaneChange" autocomplete="on" style="display:none;flex-direction:column;gap:8px;border:1px solid #cbd5e1;border-radius:12px;padding:12px;background:#fff;">' +
            '<div style="font-size:0.83rem;font-weight:800;">Change Password Using Current Password</div>' +
            '<label style="' + lblStyle + '">Username<input id="ephimCpUser" name="username" type="text" autocomplete="username" autocapitalize="none" spellcheck="false" value="' + uVal + '" required style="' + inpStyle + '"></label>' +
            '<label style="' + lblStyle + '">Current Password<input id="ephimCpCurPw" name="current-password" type="password" autocomplete="current-password" required style="' + inpStyle + '"></label>' +
            '<label style="' + lblStyle + '">New Password (min 8 chars)<input id="ephimCpNewPw" name="new-password" type="password" autocomplete="new-password" minlength="8" required style="' + inpStyle + '"></label>' +
            '<label style="' + lblStyle + '">Confirm New Password<input id="ephimCpConfPw" name="confirm-password" type="password" autocomplete="new-password" minlength="8" required style="' + inpStyle + '"></label>' +
            '<button type="submit" id="ephimCpBtn" style="min-height:40px;padding:8px 14px;border:none;border-radius:999px;background:#0f766e;color:#fff;font-weight:800;font-size:0.84rem;cursor:pointer;">Update Password</button>' +
            '</form>' +
            '</div></div>';

        document.body.appendChild(bg);
        ["#ephimFpNewPw", "#ephimFpConfPw", "#ephimRecNewPw", "#ephimRecConfPw", "#ephimCpCurPw", "#ephimCpNewPw", "#ephimCpConfPw"].forEach(function (sel) {
            addPwToggle(bg.querySelector(sel));
        });

        var msgBox = bg.querySelector("#ephimFpMsg");
        var panes = {
            forgot: bg.querySelector("#ephimPaneForgot"),
            recovery: bg.querySelector("#ephimPaneRecovery"),
            change: bg.querySelector("#ephimPaneChange"),
        };
        var tabs = {
            forgot: [bg.querySelector("#ephimTabForgot"), "#0284c7", "#f0f9ff", "#0369a1"],
            recovery: [bg.querySelector("#ephimTabRecovery"), "#7c3aed", "#f5f3ff", "#6d28d9"],
            change: [bg.querySelector("#ephimTabChange"), "#0f766e", "#f0fdfa", "#115e59"],
        };

        function switchTab(t) {
            activeTab = t;
            msgBox.style.display = "none";
            Object.keys(panes).forEach(function (k) {
                var on = k === t;
                panes[k].style.display = on ? "flex" : "none";
                tabs[k][0].style.background = on ? tabs[k][1] : tabs[k][2];
                tabs[k][0].style.color = on ? "#fff" : tabs[k][3];
            });
        }
        tabs.forgot[0].onclick = function () { switchTab("forgot"); };
        tabs.recovery[0].onclick = function () { switchTab("recovery"); };
        tabs.change[0].onclick = function () { switchTab("change"); };
        switchTab(activeTab);

        function showResult(kind, text, unameForFill) {
            var html = esc(text);
            mkMsg(msgBox, kind, html);
            if (kind === "ok" && unameForFill) {
                var ub = document.createElement("button");
                ub.type = "button";
                ub.textContent = "Sign In with New Password ->";
                ub.style.cssText = "display:block;margin-top:8px;padding:6px 12px;border:none;border-radius:999px;background:#15803d;color:#fff;font-weight:800;font-size:0.78rem;cursor:pointer;";
                ub.onclick = function () {
                    if (targetUserInput) targetUserInput.value = unameForFill;
                    bg.remove();
                    if (targetPwInput) targetPwInput.focus();
                };
                msgBox.appendChild(ub);
            }
        }

        bg.addEventListener("click", function (e) { if (e.target === bg) bg.remove(); });
        bg.querySelector("#ephimFpClose").onclick = function () { bg.remove(); };

        var reqUserEl = bg.querySelector("#ephimFpReqUser");
        var setUserEl = bg.querySelector("#ephimFpSetUser");
        var recUserEl = bg.querySelector("#ephimRecUser");
        var cpUserEl = bg.querySelector("#ephimCpUser");
        reqUserEl.addEventListener("input", function () {
            setUserEl.value = reqUserEl.value;
            recUserEl.value = reqUserEl.value;
            cpUserEl.value = reqUserEl.value;
        });

        bg.querySelector("#ephimFpReqForm").addEventListener("submit", function (e) {
            e.preventDefault();
            var btn = bg.querySelector("#ephimFpReqBtn");
            btn.disabled = true; btn.textContent = "Sending...";
            postJson("/api/v2/auth/forgot-password", {
                username: reqUserEl.value.trim(),
                contact_note: bg.querySelector("#ephimFpNote").value.trim(),
            }).then(function (res) {
                if (!res.ok || !res.data || !res.data.ok) {
                    showResult("err", (res.data && (res.data.message || res.data.error)) || ("HTTP " + res.status));
                    return;
                }
                showResult("info", res.data.message);
                bg.querySelector("#ephimFpCode").focus();
            }).catch(function (err) {
                showResult("err", err.message || "Request failed.");
            }).finally(function () {
                btn.disabled = false; btn.textContent = "Send Reset Request";
            });
        });

        bg.querySelector("#ephimFpSetForm").addEventListener("submit", function (e) {
            e.preventDefault();
            var btn = bg.querySelector("#ephimFpSetBtn");
            var u = setUserEl.value.trim();
            var p1 = bg.querySelector("#ephimFpNewPw").value;
            var p2 = bg.querySelector("#ephimFpConfPw").value;
            if (p1.length < 8) { showResult("err", "New password must be at least 8 characters long."); return; }
            if (p1 !== p2) { showResult("err", "New password and confirmation do not match."); return; }
            btn.disabled = true; btn.textContent = "Resetting...";
            postJson("/api/v2/auth/reset-password", {
                username: u,
                reset_code: bg.querySelector("#ephimFpCode").value.trim(),
                new_password: p1,
                confirm_password: p2,
            }).then(function (res) {
                if (!res.ok || !res.data || !res.data.ok) {
                    showResult("err", (res.data && (res.data.message || res.data.error)) || ("HTTP " + res.status));
                    return;
                }
                showResult("ok", res.data.message, u);
                bg.querySelector("#ephimFpCode").value = "";
                bg.querySelector("#ephimFpNewPw").value = "";
                bg.querySelector("#ephimFpConfPw").value = "";
            }).catch(function (err) {
                showResult("err", err.message || "Password reset failed.");
            }).finally(function () {
                btn.disabled = false; btn.textContent = "Reset Password";
            });
        });

        bg.querySelector("#ephimLoadQBtn").onclick = function () {
            var u = recUserEl.value.trim();
            if (!u) { showResult("err", "Enter your username first."); return; }
            postJson("/api/v2/auth/recovery-questions", { username: u }).then(function (res) {
                if (!res.ok || !res.data || !res.data.ok) {
                    showResult("err", (res.data && (res.data.message || res.data.error)) || ("HTTP " + res.status));
                    return;
                }
                if (!res.data.configured) {
                    bg.querySelector("#ephimRecQBox").style.display = "none";
                    showResult("info", res.data.message);
                    return;
                }
                bg.querySelector("#ephimRecQ1Lbl").textContent = res.data.question_1;
                bg.querySelector("#ephimRecQ2Lbl").textContent = res.data.question_2;
                bg.querySelector("#ephimRecQBox").style.display = "flex";
                showResult("info", "Security questions loaded. Answer both questions below (or enter your Recovery Key).");
            }).catch(function (err) {
                showResult("err", err.message || "Could not load questions.");
            });
        };

        bg.querySelector("#ephimPaneRecovery").addEventListener("submit", function (e) {
            e.preventDefault();
            var btn = bg.querySelector("#ephimRecBtn");
            var u = recUserEl.value.trim();
            var p1 = bg.querySelector("#ephimRecNewPw").value;
            var p2 = bg.querySelector("#ephimRecConfPw").value;
            if (p1.length < 8) { showResult("err", "New password must be at least 8 characters long."); return; }
            if (p1 !== p2) { showResult("err", "New password and confirmation do not match."); return; }
            btn.disabled = true; btn.textContent = "Verifying...";
            postJson("/api/v2/auth/recovery-reset", {
                username: u,
                recovery_code: bg.querySelector("#ephimRecKey").value.trim(),
                answer_1: bg.querySelector("#ephimRecA1").value.trim(),
                answer_2: bg.querySelector("#ephimRecA2").value.trim(),
                new_password: p1,
                confirm_password: p2,
            }).then(function (res) {
                if (!res.ok || !res.data || !res.data.ok) {
                    showResult("err", (res.data && (res.data.message || res.data.error)) || ("HTTP " + res.status));
                    return;
                }
                showResult("ok", res.data.message, u);
            }).catch(function (err) {
                showResult("err", err.message || "Recovery failed.");
            }).finally(function () {
                btn.disabled = false; btn.textContent = "Reset Password Now";
            });
        });

        bg.querySelector("#ephimPaneChange").addEventListener("submit", function (e) {
            e.preventDefault();
            var btn = bg.querySelector("#ephimCpBtn");
            var u = cpUserEl.value.trim();
            var p1 = bg.querySelector("#ephimCpNewPw").value;
            var p2 = bg.querySelector("#ephimCpConfPw").value;
            if (p1.length < 8) { showResult("err", "New password must be at least 8 characters long."); return; }
            if (p1 !== p2) { showResult("err", "New password and confirmation do not match."); return; }
            btn.disabled = true; btn.textContent = "Updating...";
            postJson("/api/v2/auth/change-password", {
                username: u,
                current_password: bg.querySelector("#ephimCpCurPw").value,
                new_password: p1,
                confirm_password: p2,
            }).then(function (res) {
                if (!res.ok || !res.data || !res.data.ok) {
                    showResult("err", (res.data && (res.data.message || res.data.error)) || ("HTTP " + res.status));
                    return;
                }
                showResult("ok", res.data.message, u);
                bg.querySelector("#ephimCpCurPw").value = "";
                bg.querySelector("#ephimCpNewPw").value = "";
                bg.querySelector("#ephimCpConfPw").value = "";
            }).catch(function (err) {
                showResult("err", err.message || "Password change failed.");
            }).finally(function () {
                btn.disabled = false; btn.textContent = "Update Password";
            });
        });
    }

    function openRecoverySetupModal(me, onSaved) {
        var prev = document.getElementById("ephimRecSetupModal");
        if (prev) prev.remove();
        var opts1 = DEFAULT_QUESTIONS.map(function (q, idx) {
            return '<option value="' + esc(q) + '"' + (idx === 0 ? ' selected' : '') + '>' + esc(q) + '</option>';
        }).join("");
        var opts2 = DEFAULT_QUESTIONS.map(function (q, idx) {
            return '<option value="' + esc(q) + '"' + (idx === 1 ? ' selected' : '') + '>' + esc(q) + '</option>';
        }).join("");
        var inpStyle = "display:block;width:100%;box-sizing:border-box;margin-top:4px;padding:8px 10px;border:1px solid #94a3b8;border-radius:8px;font-size:0.86rem;";
        var lblStyle = "font-size:0.75rem;font-weight:700;color:#334155;";

        var bg = document.createElement("div");
        bg.id = "ephimRecSetupModal";
        bg.style.cssText = "position:fixed;inset:0;z-index:10095;background:rgba(15,23,42,0.62);display:flex;align-items:center;justify-content:center;padding:14px;font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;";
        bg.innerHTML =
            '<div style="background:#fff;color:#0f172a;border-radius:16px;max-width:500px;width:100%;max-height:92vh;overflow:auto;box-shadow:0 24px 60px rgba(15,23,42,0.34);">' +
            '<div style="display:flex;justify-content:space-between;align-items:center;padding:14px 18px;border-bottom:1px solid #e2e8f0;background:#f5f3ff;">' +
            '<div><div style="font-size:1rem;font-weight:800;color:#4c1d95;">Set Up Offline Account Recovery</div>' +
            '<div style="font-size:0.73rem;color:#5b21b6;">Account: <strong>' + esc(me.username) + '</strong> &mdash; lets you reset your own password anytime without email or Admin help.</div></div>' +
            '<button type="button" id="ephimRsClose" style="border:none;background:#e2e8f0;border-radius:999px;padding:6px 12px;font-weight:800;cursor:pointer;">&#10005;</button></div>' +
            '<form id="ephimRsForm" style="padding:16px 18px;display:flex;flex-direction:column;gap:10px;">' +
            '<div id="ephimRsMsg" style="display:none;padding:10px 12px;border-radius:10px;font-size:0.8rem;line-height:1.4;font-weight:600;"></div>' +
            '<label style="' + lblStyle + '">Current Password (required to verify)<input id="ephimRsCur" type="password" autocomplete="current-password" required style="' + inpStyle + '"></label>' +
            '<label style="' + lblStyle + '">Security Question 1<select id="ephimRsQ1" style="' + inpStyle + '">' + opts1 + '</select></label>' +
            '<label style="' + lblStyle + '">Answer 1<input id="ephimRsA1" type="text" required style="' + inpStyle + '"></label>' +
            '<label style="' + lblStyle + '">Security Question 2<select id="ephimRsQ2" style="' + inpStyle + '">' + opts2 + '</select></label>' +
            '<label style="' + lblStyle + '">Answer 2<input id="ephimRsA2" type="text" required style="' + inpStyle + '"></label>' +
            '<button type="submit" id="ephimRsBtn" style="min-height:40px;padding:8px 16px;border:none;border-radius:999px;background:#7c3aed;color:#fff;font-weight:800;font-size:0.84rem;cursor:pointer;">Save Recovery &amp; Generate Recovery Key</button>' +
            '</form></div>';

        document.body.appendChild(bg);
        addPwToggle(bg.querySelector("#ephimRsCur"));
        bg.addEventListener("click", function (e) { if (e.target === bg) bg.remove(); });
        bg.querySelector("#ephimRsClose").onclick = function () { bg.remove(); };

        bg.querySelector("#ephimRsForm").addEventListener("submit", function (e) {
            e.preventDefault();
            var btn = bg.querySelector("#ephimRsBtn");
            var msg = bg.querySelector("#ephimRsMsg");
            btn.disabled = true; btn.textContent = "Saving...";
            postJson("/api/v2/auth/setup-recovery", {
                current_password: bg.querySelector("#ephimRsCur").value,
                question_1: bg.querySelector("#ephimRsQ1").value,
                answer_1: bg.querySelector("#ephimRsA1").value.trim(),
                question_2: bg.querySelector("#ephimRsQ2").value,
                answer_2: bg.querySelector("#ephimRsA2").value.trim(),
            }).then(function (res) {
                if (!res.ok || !res.data || !res.data.ok) {
                    mkMsg(msg, "err", esc((res.data && (res.data.error || res.data.message)) || ("HTTP " + res.status)));
                    return;
                }
                var rk = res.data.recovery_key || "";
                mkMsg(
                    msg,
                    "ok",
                    esc(res.data.message) +
                    '<div style="margin-top:8px;display:flex;gap:8px;align-items:center;flex-wrap:wrap;">' +
                    '<code style="background:#fff;border:1px solid #16a34a;padding:6px 10px;border-radius:8px;font-size:0.95rem;letter-spacing:0.08em;color:#0f172a;">' + esc(rk) + '</code>' +
                    '<button type="button" id="ephimCopyRk" style="padding:5px 12px;border:none;border-radius:999px;background:#15803d;color:#fff;font-weight:800;font-size:0.75rem;cursor:pointer;">Copy Key</button></div>'
                );
                var ck = msg.querySelector("#ephimCopyRk");
                if (ck) ck.onclick = function () { copyText(rk, function () { ck.textContent = "Copied!"; }); };
                bg.querySelector("#ephimRsCur").value = "";
                bg.querySelector("#ephimRsA1").value = "";
                bg.querySelector("#ephimRsA2").value = "";
                if (onSaved) onSaved();
            }).catch(function (err) {
                mkMsg(msg, "err", esc(err.message || "Save failed."));
            }).finally(function () {
                btn.disabled = false; btn.textContent = "Save Recovery & Generate Recovery Key";
            });
        });
    }

    function openAdminResetModal(onBadgeUpdate) {
        var prev = document.getElementById("ephimAdminResetModal");
        if (prev) prev.remove();

        var bg = document.createElement("div");
        bg.id = "ephimAdminResetModal";
        bg.style.cssText = "position:fixed;inset:0;z-index:10095;background:rgba(15,23,42,0.62);display:flex;align-items:center;justify-content:center;padding:14px;font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;";
        bg.innerHTML =
            '<div style="background:#fff;color:#0f172a;border-radius:16px;max-width:660px;width:100%;max-height:92vh;overflow:auto;box-shadow:0 24px 60px rgba(15,23,42,0.34);">' +
            '<div style="display:flex;justify-content:space-between;align-items:center;padding:14px 18px;border-bottom:1px solid #e2e8f0;background:#0f172a;color:#fff;">' +
            '<div><div style="font-size:1rem;font-weight:800;">Admin Password Reset Manager</div>' +
            '<div style="font-size:0.73rem;color:#cbd5e1;">Approve locked-out user requests, issue 15-min reset codes, or set temporary passwords.</div></div>' +
            '<button type="button" id="ephimArClose" style="border:none;background:#334155;color:#fff;border-radius:999px;padding:6px 12px;font-weight:800;cursor:pointer;">&#10005;</button></div>' +
            '<div style="padding:16px 18px;display:flex;flex-direction:column;gap:14px;">' +
            '<div id="ephimArMsg" style="display:none;padding:10px 12px;border-radius:10px;font-size:0.8rem;line-height:1.4;font-weight:600;"></div>' +
            '<div style="border:1px solid #cbd5e1;border-radius:12px;padding:12px;background:#f8fafc;">' +
            '<div style="font-size:0.82rem;font-weight:800;margin-bottom:8px;">Direct Reset for Any Active User</div>' +
            '<div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">' +
            '<select id="ephimArUserSel" style="flex:1;min-width:160px;padding:8px 10px;border:1px solid #94a3b8;border-radius:8px;font-size:0.85rem;"></select>' +
            '<button type="button" id="ephimArGenBtn" style="padding:8px 14px;border:none;border-radius:999px;background:#0284c7;color:#fff;font-weight:800;font-size:0.78rem;cursor:pointer;">Issue 15-Min Code</button>' +
            '<button type="button" id="ephimArTempBtn" style="padding:8px 14px;border:none;border-radius:999px;background:#b45309;color:#fff;font-weight:800;font-size:0.78rem;cursor:pointer;">Set Temp Password</button>' +
            '</div></div>' +
            '<div><div style="font-size:0.84rem;font-weight:800;margin-bottom:8px;">Pending &amp; Recent Requests</div>' +
            '<div id="ephimArList" style="font-size:0.8rem;color:#475569;">Loading...</div></div>' +
            '</div></div>';

        document.body.appendChild(bg);
        bg.addEventListener("click", function (e) { if (e.target === bg) bg.remove(); });
        bg.querySelector("#ephimArClose").onclick = function () { bg.remove(); };

        var msg = bg.querySelector("#ephimArMsg");
        var listEl = bg.querySelector("#ephimArList");
        var selEl = bg.querySelector("#ephimArUserSel");

        function issueCode(uname) {
            postJson("/api/v2/auth/admin-generate-reset", { username: uname }).then(function (res) {
                if (!res.ok || !res.data || !res.data.ok) {
                    mkMsg(msg, "err", esc((res.data && res.data.error) || ("HTTP " + res.status)));
                    return;
                }
                var c = res.data.reset_code;
                mkMsg(
                    msg,
                    "ok",
                    "One-time code for <strong>" + esc(res.data.username) + "</strong> (expires in 15 min): " +
                    '<div style="margin-top:6px;display:flex;gap:8px;align-items:center;flex-wrap:wrap;">' +
                    '<code style="background:#fff;border:1px solid #16a34a;padding:5px 10px;border-radius:8px;font-size:1rem;letter-spacing:0.08em;color:#0f172a;">' + esc(c) + '</code>' +
                    '<button type="button" id="ephimCopyArCode" style="padding:5px 12px;border:none;border-radius:999px;background:#15803d;color:#fff;font-weight:800;font-size:0.75rem;cursor:pointer;">Copy Code</button></div>'
                );
                var cb = msg.querySelector("#ephimCopyArCode");
                if (cb) cb.onclick = function () { copyText(c, function () { cb.textContent = "Copied!"; }); };
                refresh();
            });
        }

        function setTempPw(uname) {
            var tp = window.prompt("Enter temporary password for '" + uname + "' (min 8 characters):", "");
            if (tp === null) return;
            if (tp.length < 8) { mkMsg(msg, "err", "Temporary password must be at least 8 characters long."); return; }
            postJson("/api/v2/auth/admin-set-temp-password", { username: uname, temp_password: tp }).then(function (res) {
                if (!res.ok || !res.data || !res.data.ok) {
                    mkMsg(msg, "err", esc((res.data && (res.data.error || res.data.message)) || ("HTTP " + res.status)));
                    return;
                }
                mkMsg(msg, "ok", esc(res.data.message));
                refresh();
            });
        }

        function refresh() {
            getJson("/api/v2/auth/admin-reset-requests").then(function (res) {
                if (!res.ok || !res.data || !res.data.ok) {
                    listEl.textContent = (res.data && res.data.error) || ("Failed (HTTP " + res.status + ")");
                    return;
                }
                if (onBadgeUpdate) onBadgeUpdate(res.data.pending_count || 0);
                var users = res.data.active_users || [];
                selEl.innerHTML = users.map(function (u) {
                    return '<option value="' + esc(u.username) + '">' + esc(u.username) + ' (' + esc(u.role || "User") + ')</option>';
                }).join("");
                var reqs = res.data.requests || [];
                if (!reqs.length) {
                    listEl.innerHTML = '<div style="padding:10px;background:#f8fafc;border-radius:8px;color:#64748b;">No password reset requests yet.</div>';
                    return;
                }
                listEl.innerHTML = reqs.map(function (r) {
                    var badgeColor = r.status === "pending" ? "#dc2626" : (r.status === "code_issued" ? "#0284c7" : "#64748b");
                    return '<div style="border:1px solid #e2e8f0;border-radius:10px;padding:10px;margin-bottom:8px;display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;">' +
                        '<div><strong style="font-size:0.86rem;color:#0f172a;">' + esc(r.username) + '</strong> ' +
                        '<span style="font-size:0.68rem;font-weight:800;padding:2px 7px;border-radius:999px;background:' + badgeColor + ';color:#fff;text-transform:uppercase;">' + esc(r.status) + '</span>' +
                        '<div style="font-size:0.71rem;color:#64748b;margin-top:2px;">' + esc(r.requested_at) + (r.requested_ip ? (' &bull; ' + esc(r.requested_ip)) : '') + (r.contact_note ? (' &bull; Note: ' + esc(r.contact_note)) : '') + '</div></div>' +
                        '<div style="display:flex;gap:6px;flex-wrap:wrap;">' +
                        '<button type="button" data-gen="' + esc(r.username) + '" style="padding:5px 10px;border:none;border-radius:999px;background:#0284c7;color:#fff;font-size:0.72rem;font-weight:800;cursor:pointer;">Issue Code</button>' +
                        '<button type="button" data-tmp="' + esc(r.username) + '" style="padding:5px 10px;border:none;border-radius:999px;background:#b45309;color:#fff;font-size:0.72rem;font-weight:800;cursor:pointer;">Temp PW</button>' +
                        (r.status === "pending" ? '<button type="button" data-dis="' + esc(r.id) + '" style="padding:5px 10px;border:1px solid #94a3b8;border-radius:999px;background:#fff;color:#475569;font-size:0.72rem;font-weight:700;cursor:pointer;">Dismiss</button>' : '') +
                        '</div></div>';
                }).join("");
                listEl.querySelectorAll("[data-gen]").forEach(function (b) { b.onclick = function () { issueCode(b.getAttribute("data-gen")); }; });
                listEl.querySelectorAll("[data-tmp]").forEach(function (b) { b.onclick = function () { setTempPw(b.getAttribute("data-tmp")); }; });
                listEl.querySelectorAll("[data-dis]").forEach(function (b) {
                    b.onclick = function () {
                        postJson("/api/v2/auth/admin-dismiss-reset", { id: Number(b.getAttribute("data-dis")) }).then(refresh);
                    };
                });
            });
        }

        bg.querySelector("#ephimArGenBtn").onclick = function () { if (selEl.value) issueCode(selEl.value); };
        bg.querySelector("#ephimArTempBtn").onclick = function () { if (selEl.value) setTempPw(selEl.value); };
        refresh();
    }

    function enhanceForm(form) {
        if (!form) return;
        form.setAttribute("autocomplete", "on");
        var pair = findInputs(form);
        var u = pair.u, p = pair.p;
        if (u) {
            u.setAttribute("autocomplete", "username");
            u.setAttribute("autocapitalize", "none");
            u.setAttribute("spellcheck", "false");
            if (!u.getAttribute("name")) u.setAttribute("name", "username");
            u.removeAttribute("readonly");
            var saved = getSavedUser();
            if (saved && !u.value) u.value = saved;
        }
        if (p) {
            p.setAttribute("autocomplete", "current-password");
            if (!p.getAttribute("name")) p.setAttribute("name", "password");
            p.removeAttribute("readonly");
            addPwToggle(p);
        }
        if (form.dataset.ephimAuthEnhanced === "1") return;
        form.dataset.ephimAuthEnhanced = "1";
        form.addEventListener("submit", function () {
            var chk = form.querySelector(".ephim-remember-user");
            if (u) saveUser(u.value.trim(), !chk || chk.checked);
        });
        var extra = document.createElement("div");
        extra.style.cssText = "margin-top:10px;display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px;font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;";
        extra.innerHTML =
            '<label style="display:inline-flex;align-items:center;gap:5px;font-size:0.76rem;color:#334155;font-weight:600;cursor:pointer;"><input type="checkbox" class="ephim-remember-user" checked> Remember username</label>' +
            '<div style="display:flex;flex-wrap:wrap;gap:6px;">' +
            '<button type="button" class="ephim-open-forgot" style="min-height:34px;padding:5px 12px;border:1px solid #0284c7;border-radius:999px;background:#f0f9ff;color:#0369a1;font-weight:700;font-size:0.78rem;cursor:pointer;">Forgot Password?</button>' +
            '<button type="button" class="ephim-open-change" style="min-height:34px;padding:5px 12px;border:1px solid #0f766e;border-radius:999px;background:#f0fdfa;color:#115e59;font-weight:700;font-size:0.78rem;cursor:pointer;">Change Password</button></div>';
        extra.querySelector(".ephim-open-forgot").onclick = function () { openPasswordModal("forgot", u ? u.value : "", u, p); };
        extra.querySelector(".ephim-open-change").onclick = function () { openPasswordModal("change", u ? u.value : "", u, p); };
        if (form.parentNode) form.parentNode.insertBefore(extra, form.nextSibling);
    }

    function ensureVisibleWelcomeCard(hasVisibleExistingForm) {
        if (document.getElementById("ephimWelcomeStaffAuth")) return;
        var card = document.createElement("section");
        card.id = "ephimWelcomeStaffAuth";
        card.style.cssText =
            "display:block;clear:both;width:min(94vw,540px);margin:20px auto 32px;padding:18px 20px;" +
            "box-sizing:border-box;background:#fff;color:#0f172a;border:1.5px solid #cbd5e1;" +
            "border-radius:16px;box-shadow:0 8px 24px rgba(15,23,42,0.10);position:relative;z-index:20;" +
            "font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;";

        if (hasVisibleExistingForm) {
            card.innerHTML =
                '<div style="display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:10px;">' +
                '<div style="font-size:0.84rem;font-weight:700;color:#0f172a;">Password Help &amp; Account Recovery</div>' +
                '<div style="display:flex;flex-wrap:wrap;gap:8px;">' +
                '<button type="button" id="ephimBarForgot" style="min-height:36px;padding:6px 14px;border:none;border-radius:999px;background:#0284c7;color:#fff;font-weight:800;font-size:0.78rem;cursor:pointer;">Forgot Password?</button>' +
                '<button type="button" id="ephimBarChange" style="min-height:36px;padding:6px 14px;border:none;border-radius:999px;background:#0f766e;color:#fff;font-weight:800;font-size:0.78rem;cursor:pointer;">Change Password</button></div></div>';
            document.body.appendChild(card);
            var ff = document.querySelector('form[action*="/login"]');
            var pr = ff ? findInputs(ff) : { u: null, p: null };
            card.querySelector("#ephimBarForgot").onclick = function () { openPasswordModal("forgot", pr.u ? pr.u.value : "", pr.u, pr.p); };
            card.querySelector("#ephimBarChange").onclick = function () { openPasswordModal("change", pr.u ? pr.u.value : "", pr.u, pr.p); };
            return;
        }

        var saved = esc(getSavedUser());
        card.innerHTML =
            '<div style="margin-bottom:10px;"><h2 style="margin:0;font-size:1.05rem;font-weight:800;color:#0f172a;">Staff Sign-In &amp; Password Recovery</h2>' +
            '<div style="font-size:0.75rem;color:#475569;margin-top:2px;">Sign in, autofill saved credentials, or recover a forgotten password.</div></div>' +
            '<form id="ephimWelcomeLoginForm" method="POST" action="/login" autocomplete="on" style="display:flex;flex-direction:column;gap:10px;">' +
            '<label style="font-size:0.78rem;font-weight:700;color:#334155;">Username<input id="ephimWelcomeUser" name="username" type="text" autocomplete="username" autocapitalize="none" spellcheck="false" value="' + saved + '" required placeholder="Enter your staff username" style="display:block;width:100%;box-sizing:border-box;margin-top:4px;padding:9px 11px;border:1px solid #94a3b8;border-radius:8px;font-size:0.9rem;"></label>' +
            '<label style="font-size:0.78rem;font-weight:700;color:#334155;">Password<input id="ephimWelcomePass" name="password" type="password" autocomplete="current-password" required placeholder="Browser-saved password autofills here" style="display:block;width:100%;box-sizing:border-box;margin-top:4px;padding:9px 11px;border:1px solid #94a3b8;border-radius:8px;font-size:0.9rem;"></label>' +
            '<label style="display:inline-flex;align-items:center;gap:6px;font-size:0.76rem;color:#334155;font-weight:600;cursor:pointer;"><input type="checkbox" id="ephimRememberUser" checked> Remember username on this browser</label>' +
            '<div style="display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px;margin-top:2px;">' +
            '<button type="submit" style="min-height:40px;padding:8px 20px;border:none;border-radius:999px;background:#0f172a;color:#fff;font-weight:800;font-size:0.86rem;cursor:pointer;">Sign In</button>' +
            '<div style="display:flex;flex-wrap:wrap;gap:6px;">' +
            '<button type="button" id="ephimWelcomeForgotBtn" style="min-height:36px;padding:6px 12px;border:1px solid #0284c7;border-radius:999px;background:#f0f9ff;color:#0369a1;font-weight:700;font-size:0.8rem;cursor:pointer;">Forgot Password?</button>' +
            '<button type="button" id="ephimWelcomeChangeBtn" style="min-height:36px;padding:6px 12px;border:1px solid #0f766e;border-radius:999px;background:#f0fdfa;color:#115e59;font-weight:700;font-size:0.8rem;cursor:pointer;">Change Password</button></div></div></form>';
        document.body.appendChild(card);
        var uEl = card.querySelector("#ephimWelcomeUser");
        var pEl = card.querySelector("#ephimWelcomePass");
        var remEl = card.querySelector("#ephimRememberUser");
        addPwToggle(pEl);
        card.querySelector("#ephimWelcomeLoginForm").addEventListener("submit", function () { saveUser(uEl.value.trim(), remEl.checked); });
        card.querySelector("#ephimWelcomeForgotBtn").onclick = function () { openPasswordModal("forgot", uEl.value, uEl, pEl); };
        card.querySelector("#ephimWelcomeChangeBtn").onclick = function () { openPasswordModal("change", uEl.value, uEl, pEl); };
    }


    function _isFixedOrInsideFixed(el) {
        var cur = el;
        for (var d = 0; cur && d < 5 && cur !== document.body; d++) {
            var pos = window.getComputedStyle(cur).position;
            if (pos === "fixed" || pos === "sticky") return true;
            cur = cur.parentElement;
        }
        return false;
    }

    function _findCopilotBtn() {
        var bar = document.getElementById("ephimAccountPillBar");
        var nodes = document.querySelectorAll("button, a, [role='button'], div[id*='copilot' i], div[class*='copilot' i]");
        var best = null;
        var bestTop = Infinity;
        for (var i = 0; i < nodes.length; i++) {
            var el = nodes[i];
            if (bar && (el === bar || bar.contains(el))) continue;
            var meta = (
                (el.id || "") + " " +
                (typeof el.className === "string" ? el.className : "") + " " +
                (el.getAttribute("aria-label") || "") + " " +
                (el.getAttribute("title") || "") + " " +
                (el.textContent || "").slice(0, 80)
            ).toLowerCase();
            if (meta.indexOf("copilot") === -1) continue;
            var st = window.getComputedStyle(el);
            if (st.display === "none" || st.visibility === "hidden" || parseFloat(st.opacity) === 0) continue;
            if (!_isFixedOrInsideFixed(el)) continue;
            var r = el.getBoundingClientRect();
            if (r.width < 28 || r.width > 340 || r.height < 24 || r.height > 120) continue;
            if (r.right < window.innerWidth - 320) continue;
            if (r.bottom < window.innerHeight - 240) continue;
            if (r.top < bestTop) {
                bestTop = r.top;
                best = { el: el, rect: r };
            }
        }
        return best;
    }

    function _positionAboveCopilot(bar) {
        if (!bar) return;
        var found = _findCopilotBtn();
        var bottomPx = 86;
        var rightPx = 16;
        if (found) {
            bottomPx = Math.max(76, Math.round(window.innerHeight - found.rect.top + 10));
            rightPx = Math.max(14, Math.round(window.innerWidth - found.rect.right));
        }
        var bVal = bottomPx + "px";
        var rVal = rightPx + "px";
        if (bar.style.bottom !== bVal) bar.style.bottom = bVal;
        if (bar.style.right !== rVal) bar.style.right = rVal;
    }

    function initStaffPills() {
        if (document.getElementById("ephimAccountPillBar")) return;
        getJson("/api/v2/auth/me").then(function (res) {
            if (!res.ok || !res.data || !res.data.authenticated || res.data.is_guest) return;
            var me = res.data;
            var bar = document.createElement("div");
            bar.id = "ephimAccountPillBar";
            bar.style.cssText =
                "position:fixed;right:16px;bottom:86px;z-index:9890;display:flex;" +
                "flex-direction:column;align-items:flex-end;gap:6px;" +
                "font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;";

            var recBtn = document.createElement("button");
            recBtn.type = "button";
            recBtn.style.cssText =
                "padding:8px 13px;border:1.5px solid #7c3aed;border-radius:999px;background:#fff;color:#5b21b6;" +
                "font-size:0.76rem;font-weight:800;cursor:pointer;box-shadow:0 4px 14px rgba(15,23,42,0.16);";
            function setRecLabel(has) {
                recBtn.textContent = has ? "Account Recovery (Ready)" : "Set Up Recovery Key";
            }
            setRecLabel(!!me.has_recovery);
            recBtn.onclick = function () { openRecoverySetupModal(me, function () { setRecLabel(true); }); };
            bar.appendChild(recBtn);

            if (me.is_admin) {
                var admBtn = document.createElement("button");
                admBtn.type = "button";
                admBtn.style.cssText =
                    "padding:8px 14px;border:none;border-radius:999px;background:#0f172a;color:#fff;" +
                    "font-size:0.76rem;font-weight:800;cursor:pointer;box-shadow:0 4px 14px rgba(15,23,42,0.24);";
                function setBadge(n) {
                    admBtn.innerHTML = "Password Resets" + (n > 0 ? ' <span style="margin-left:5px;padding:1px 7px;border-radius:999px;background:#ef4444;color:#fff;font-size:0.7rem;">' + n + '</span>' : '');
                }
                setBadge(me.pending_reset_count || 0);
                admBtn.onclick = function () { openAdminResetModal(setBadge); };
                bar.appendChild(admBtn);
            }
            document.body.appendChild(bar);
            _positionAboveCopilot(bar);
            setTimeout(function () { _positionAboveCopilot(bar); }, 400);
            setTimeout(function () { _positionAboveCopilot(bar); }, 1500);
            window.addEventListener("resize", function () { _positionAboveCopilot(bar); });
            var _cpTimer = null;
            var _cpObs = new MutationObserver(function () {
                if (_cpTimer) return;
                _cpTimer = setTimeout(function () { _cpTimer = null; _positionAboveCopilot(bar); }, 150);
            });
            _cpObs.observe(document.body, { childList: true, subtree: true });
        }).catch(function () {});
    }

    function findLoginForm() {
        var explicit = document.querySelector('form[action*="/login"]');
        if (explicit && explicit.querySelector('input[type="password"]')) return explicit;
        var forms = document.querySelectorAll("form");
        for (var i = 0; i < forms.length; i++) {
            var f = forms[i];
            var pw = f.querySelector('input[type="password"]');
            if (!pw) continue;
            var txt = ((f.getAttribute("action") || "") + " " + (f.textContent || "")).toLowerCase();
            if ((txt.indexOf("login to e-phim") !== -1 || txt.indexOf("sign in") !== -1) && txt.indexOf("confirm password") === -1) {
                return f;
            }
        }
        return null;
    }

    function buildInlineBar() {
        var bar = document.createElement("div");
        bar.id = "ephimInlinePwBar";
        bar.style.cssText = "margin:12px 0 10px;display:flex;flex-wrap:wrap;align-items:center;justify-content:center;gap:8px;font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;";
        bar.innerHTML =
            '<button type="button" id="ephimInlineForgotBtn" data-ephim-pw-open="forgot" ' +
            'style="min-height:36px;padding:6px 14px;border:1.5px solid #0284c7;border-radius:999px;background:#f0f9ff;color:#0369a1;font-weight:800;font-size:0.8rem;cursor:pointer;">Forgot Password?</button>' +
            '<button type="button" id="ephimInlineChangeBtn" data-ephim-pw-open="change" ' +
            'style="min-height:36px;padding:6px 14px;border:1.5px solid #0f766e;border-radius:999px;background:#f0fdfa;color:#115e59;font-weight:800;font-size:0.8rem;cursor:pointer;">Change Password</button>';
        return bar;
    }

    function enhanceLoginControls() {
        var form = findLoginForm();
        if (!form) return null;
        var pair = findInputs(form);
        form.setAttribute("autocomplete", "on");
        if (pair.u) {
            pair.u.setAttribute("autocomplete", "username");
            pair.u.setAttribute("autocapitalize", "none");
            pair.u.setAttribute("spellcheck", "false");
            pair.u.removeAttribute("readonly");
            var saved = getSavedUser();
            if (saved && !pair.u.value) pair.u.value = saved;
        }
        if (pair.p) {
            pair.p.setAttribute("autocomplete", "current-password");
            pair.p.removeAttribute("readonly");
            addPwToggle(pair.p);
        }
        if (form.dataset.ephimSubmitBound !== "1") {
            form.dataset.ephimSubmitBound = "1";
            form.addEventListener("submit", function () {
                if (pair.u && pair.u.value.trim()) saveUser(pair.u.value.trim(), true);
            });
        }
        if (!document.getElementById("ephimInlinePwBar") && form.parentNode) {
            form.parentNode.insertBefore(buildInlineBar(), form.nextSibling);
        }
        return pair;
    }

    window.ephimOpenPwModal = function (tab) {
        var form = findLoginForm();
        var pair = form ? findInputs(form) : { u: null, p: null };
        openPasswordModal(tab || "forgot", pair.u ? pair.u.value : "", pair.u, pair.p);
    };

    document.addEventListener("click", function (ev) {
        var t = ev.target && ev.target.closest ? ev.target.closest("[data-ephim-pw-open]") : null;
        if (!t) return;
        ev.preventDefault();
        ev.stopPropagation();
        window.ephimOpenPwModal(t.getAttribute("data-ephim-pw-open") || "forgot");
    });

    function init() {
        var path = (window.location.pathname || "/").replace(/\/+$/, "").toLowerCase() || "/";
        if (path === "/welcome") {
            // Leave the 3-door /welcome page intact; Forgot/Change buttons work via delegated click above
            return;
        }
        if (path === "/" || path === "/login") {
            var enhanced = enhanceLoginControls();
            if (!enhanced) {
                // Logged-in dashboard or Guest Observer view on "/"
                initStaffPills();
            }
            return;
        }
        if (path.indexOf("/public-portal") !== 0) {
            initStaffPills();
        }
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", init);
    } else {
        init();
    }
})();
