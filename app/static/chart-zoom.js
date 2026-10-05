// SPDX-License-Identifier: GPL-2.0-or-later
// Copyright (C) 2026 Sebastian Neu
//
// Vergrößern-Knopf für Diagramme: jede Karte mit einem Diagramm (.chart-box bzw. .board-chart-box) bekommt
// oben rechts ein Symbol. Vergrößert füllt die Karte fast den ganzen Bildschirm; Chart.js passt das Diagramm
// selbst an die neue Größe an. Schließen per Knopf, Esc oder Klick auf den abgedunkelten Hintergrund.
(function () {
  "use strict";

  let open = null;
  const label = (btn, text) => { btn.title = text; btn.setAttribute("aria-label", text); };
  const backdrop = document.createElement("div");
  backdrop.className = "zoom-backdrop";
  backdrop.hidden = true;

  function close() {
    if (!open) return;
    open.card.classList.remove("zoomed");
    open.btn.textContent = "⤢";
    label(open.btn, "Grafik vergrößern");
    open.btn.setAttribute("aria-expanded", "false");
    backdrop.hidden = true;
    document.body.classList.remove("zoom-open");
    open = null;
  }

  function zoom(card, btn) {
    if (open) { const same = open.card === card; close(); if (same) return; }
    card.classList.add("zoomed");
    btn.textContent = "✕";
    label(btn, "Vergrößerung schließen");
    btn.setAttribute("aria-expanded", "true");
    backdrop.hidden = false;
    document.body.classList.add("zoom-open");
    open = {card, btn};
  }

  document.addEventListener("DOMContentLoaded", () => {
    document.body.appendChild(backdrop);
    backdrop.addEventListener("click", close);
    document.addEventListener("keydown", ev => { if (ev.key === "Escape") close(); });
    document.querySelectorAll(".chart-box, .board-chart-box").forEach(box => {
      const card = box.closest(".card");
      if (!card || card.querySelector(".zoom-btn")) return;
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "zoom-btn sec sm";
      btn.textContent = "⤢";
      label(btn, "Grafik vergrößern");
      btn.setAttribute("aria-expanded", "false");
      btn.addEventListener("click", () => zoom(card, btn));
      card.classList.add("zoomable");
      card.appendChild(btn);
    });
  });
})();
