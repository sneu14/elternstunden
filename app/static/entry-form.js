// SPDX-License-Identifier: GPL-2.0-or-later
// Copyright (C) 2026 Sebastian Neu
//
// Stunden erfassen: Sobald eine Familie gewählt ist, zeigt die Seitenleiste ihre festen Tätigkeiten, die letzten
// 5 automatischen Buchungen und die letzten 5 sonst eingetragenen Stunden (geladen von
// /admin/familien/<id>/feste.json). Texte nur per textContent.
(function () {
  "use strict";

  function el(tag, cls, text) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined) n.textContent = text;
    return n;
  }

  function entries(body, title, rows, empty) {
    body.append(el("h3", null, title));
    if (!rows.length) { body.append(el("p", "small muted", empty)); return; }
    const table = el("table", "small no-stack");
    rows.forEach(e => {
      const tr = el("tr");
      const text = el("td", null, e.text);
      if (e.status !== "approved") text.append(" ", el("span", `pill ${e.status}`, e.status_label));
      tr.append(el("td", "nowrap", e.date), el("td", "num", `${e.hours} h`), text);
      table.append(tr);
    });
    body.append(table);
  }

  function render(panel, d) {
    const body = panel.querySelector("[data-body]");
    body.replaceChildren();
    body.append(el("h2", null, "Feste Tätigkeiten"));
    if (d.fixed.length) {
      const ul = el("ul", "fixed-list");
      d.fixed.forEach(f => {
        const li = el("li");
        const a = el("a", null, f.title);
        a.href = f.url;
        li.append(a, el("span", "muted", ` – ${f.hours} h pro Monat, seit ${f.since}`));
        if (!f.active) li.append(" ", el("span", "pill", "pausiert"));
        ul.append(li);
      });
      body.append(ul);
    } else {
      body.append(el("p", "small muted", "Dieser Familie ist keine feste Tätigkeit zugeordnet."));
    }
    entries(body, "Zuletzt automatisch gebucht", d.auto, "Noch keine automatischen Buchungen.");
    entries(body, "Zuletzt eingetragen", d.other, "Noch keine weiteren Einträge.");
    panel.hidden = false;
  }

  document.addEventListener("DOMContentLoaded", () => {
    const panel = document.getElementById("family-fixed");
    if (!panel) return;
    const base = panel.dataset.url;   // …/familien/0/feste.json
    let seq = 0;
    async function load(fid) {
      const mine = ++seq;
      if (!fid) { panel.hidden = true; return; }
      try {
        const r = await fetch(base.replace("/0/", `/${encodeURIComponent(fid)}/`), {credentials: "same-origin"});
        if (!r.ok) throw new Error(r.status);
        const d = await r.json();
        if (mine === seq) render(panel, d);       // nur die Antwort zur zuletzt gewählten Familie anzeigen
      } catch (e) {
        if (mine === seq) panel.hidden = true;
      }
    }
    const select = document.getElementById("family_id");
    if (select) select.addEventListener("change", () => load(select.value));
    load(select ? select.value : panel.dataset.family);
  });
})();
