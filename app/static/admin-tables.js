// SPDX-License-Identifier: GPL-2.0-or-later
// Copyright (C) 2026 Sebastian Neu
//
// Listen am Handy ohne seitliches Scrollen: Jede Tabelle mit einer Kopfzeile aus <th> bekommt die Spaltennamen
// als data-label an den Zellen. Auf schmalen Bildschirmen stellt style.css jede Zeile dann als Block mit
// "Spalte: Wert"-Zeilen untereinander dar (Klasse "stack"). Tabellen mit .no-stack oder mit <th> in den
// Datenzeilen (Schlüssel/Wert-Tabellen) bleiben unverändert.
(function () {
  "use strict";

  function prepare(table) {
    if (table.classList.contains("no-stack") || table.classList.contains("stack")) return;
    const rows = Array.from(table.rows);
    if (rows.length < 2) return;
    const head = Array.from(rows[0].cells);
    if (head.length < 2 || head.some(c => c.tagName !== "TH")) return;
    if (rows.slice(1).some(r => Array.from(r.cells).some(c => c.tagName === "TH"))) return;
    const labels = [];
    head.forEach(c => {
      const text = c.textContent.replace(/\s+/g, " ").trim();
      for (let i = 0; i < (c.colSpan || 1); i++) labels.push(text);
    });
    rows.slice(1).forEach(r => {
      let col = 0;
      Array.from(r.cells).forEach(c => {
        const span = c.colSpan || 1;
        if (span > 1) c.classList.add("stack-full");
        else if (labels[col]) c.dataset.label = labels[col];
        col += span;
      });
    });
    rows[0].classList.add("stack-head");
    table.classList.add("stack");
  }

  document.addEventListener("DOMContentLoaded", () => {
    document.querySelectorAll("main table").forEach(prepare);
  });
})();
