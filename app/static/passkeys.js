// SPDX-License-Identifier: GPL-2.0-or-later
// Copyright (C) 2026 Sebastian Neu
//
// Passkeys (WebAuthn) im Admin: einrichten (Mein Konto) und anmelden (Login-Seite).
// Der Server liefert die Optionen als JSON (base64url); hier werden sie in ArrayBuffer umgewandelt und die
// Antwort des Browsers wieder als JSON zurückgeschickt. Geprüft wird ausschließlich auf dem Server.
(function () {
  "use strict";

  const b64ToBuf = s => {
    s = s.replace(/-/g, "+").replace(/_/g, "/");
    const bin = atob(s + "===".slice((s.length + 3) % 4));
    return Uint8Array.from(bin, c => c.charCodeAt(0)).buffer;
  };
  const bufToB64 = buf => btoa(String.fromCharCode(...new Uint8Array(buf)))
    .replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  const csrf = () => (document.querySelector("input[name=csrf_token]") || {}).value || "";

  function creationOptions(o) {
    return {...o, challenge: b64ToBuf(o.challenge), user: {...o.user, id: b64ToBuf(o.user.id)},
            excludeCredentials: (o.excludeCredentials || []).map(c => ({...c, id: b64ToBuf(c.id)}))};
  }
  function requestOptions(o) {
    return {...o, challenge: b64ToBuf(o.challenge),
            allowCredentials: (o.allowCredentials || []).map(c => ({...c, id: b64ToBuf(c.id)}))};
  }
  function credentialJSON(c) {
    const r = c.response, out = {id: c.id, rawId: bufToB64(c.rawId), type: c.type,
                                 clientExtensionResults: c.getClientExtensionResults ? c.getClientExtensionResults() : {},
                                 authenticatorAttachment: c.authenticatorAttachment || undefined, response: {
      clientDataJSON: bufToB64(r.clientDataJSON)}};
    if (r.attestationObject) {
      out.response.attestationObject = bufToB64(r.attestationObject);
      out.response.transports = r.getTransports ? r.getTransports() : [];
    } else {
      out.response.authenticatorData = bufToB64(r.authenticatorData);
      out.response.signature = bufToB64(r.signature);
      out.response.userHandle = r.userHandle ? bufToB64(r.userHandle) : null;
    }
    return out;
  }
  async function postJSON(url, body) {
    const r = await fetch(url, {method: "POST", credentials: "same-origin",
                                headers: {"Content-Type": "application/json", "X-CSRFToken": csrf()},
                                body: JSON.stringify(body)});
    return r.json().catch(() => ({ok: false, error: `Fehler ${r.status}`}));
  }
  // Fehler vom Browser (DOMException mit eigenem Namen) oder vom Server (Error mit Meldung)
  const errorText = e => (e && e.name && e.name !== "Error" ? abortMessage(e) : (e && e.message) || abortMessage(e));
  // Weiterleiten; zeigt das Ziel auf dieselbe Seite (nur anderer Anker), trotzdem neu laden
  function go(url) {
    const u = new URL(url, location.href);
    if (u.pathname === location.pathname && u.search === location.search) {
      location.hash = u.hash;
      location.reload();
    } else {
      location.href = u.href;
    }
  }
  function show(el, msg) { if (el) { el.textContent = msg; el.hidden = !msg; } }
  function abortMessage(e) {
    return e && e.name === "NotAllowedError" ? "Abgebrochen oder Zeit abgelaufen." :
      e && e.name === "InvalidStateError" ? "Dieser Passkey ist bereits eingerichtet." :
      "Der Passkey konnte nicht verwendet werden" + (e && e.message ? `: ${e.message}` : ".");
  }

  document.addEventListener("DOMContentLoaded", () => {
    const supported = !!(window.PublicKeyCredential && navigator.credentials);
    document.querySelectorAll("[data-passkey-unsupported]").forEach(el => { el.hidden = supported; });
    document.querySelectorAll("[data-passkey-supported]").forEach(el => { el.hidden = !supported; });
    if (!supported) return;

    // Anmeldung
    const login = document.getElementById("passkey-login");
    if (login) {
      const msg = document.getElementById("passkey-login-msg");
      login.addEventListener("click", async () => {
        show(msg, "");
        login.disabled = true;
        try {
          const r = await fetch(login.dataset.options, {method: "POST", credentials: "same-origin",
                                                        headers: {"X-CSRFToken": csrf()}});
          const d = await r.json();
          if (!d.ok) throw new Error(d.error);
          const cred = await navigator.credentials.get({publicKey: requestOptions(d.options)});
          const res = await postJSON(login.dataset.verify, {credential: credentialJSON(cred), next: login.dataset.next || null});
          if (!res.ok) throw new Error(res.error);
          go(res.redirect);
        } catch (e) {
          show(msg, errorText(e));
          login.disabled = false;
        }
      });
    }

    // Einrichten
    const form = document.getElementById("passkey-add");
    if (form) {
      const msg = document.getElementById("passkey-add-msg");
      form.addEventListener("submit", async ev => {
        ev.preventDefault();
        show(msg, "");
        const btn = form.querySelector("button");
        btn.disabled = true;
        try {
          const r = await fetch(form.action, {method: "POST", credentials: "same-origin", body: new FormData(form)});
          const d = await r.json();
          if (!d.ok) throw new Error(d.error);
          const cred = await navigator.credentials.create({publicKey: creationOptions(d.options)});
          const res = await postJSON(form.dataset.verify, {credential: credentialJSON(cred)});
          if (!res.ok) throw new Error(res.error);
          go(res.redirect);
        } catch (e) {
          show(msg, errorText(e));
          btn.disabled = false;
        }
      });
    }
  });
})();
