// SPDX-License-Identifier: GPL-2.0-or-later
// Copyright (C) 2026 Sebastian Neu
//
// Lauftext für den Hinweis im Info-Dashboard: gleichmäßiges Tempo unabhängig von der Textlänge.
// Nach einem Austausch des Bereichs (Aktualisierung ohne Neuladen) erneut window.initTicker() aufrufen.
(function () {
  "use strict";
  const SPEED = 110;  // Pixel pro Sekunde
  window.initTicker = function () {
    const text = document.querySelector("#ticker .ticker-text");
    if (!text) return;
    // Text läuft von rechts ein (padding-left = Bandbreite) und verschwindet links; Dauer aus der Gesamtbreite
    requestAnimationFrame(() => {
      const secs = Math.max(8, text.offsetWidth / SPEED);
      text.style.animationDuration = secs.toFixed(1) + "s";
    });
  };
  document.addEventListener("DOMContentLoaded", window.initTicker);
})();
