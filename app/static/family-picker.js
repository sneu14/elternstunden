// SPDX-License-Identifier: GPL-2.0-or-later
// Copyright (C) 2026 Sebastian Neu
//
// Familienauswahl mit Suche und farbigen Gruppen-Chips.
// Erweitert ein normales <select class="family-picker">; ohne JavaScript bleibt die normale Auswahlliste.
// Jede <option> trägt data-name, data-sub (Kinder) und data-tags (JSON: [{n: Name, c: Farbe, t: Schriftfarbe}]).
(function () {
  "use strict";

  const norm = s => (s || "").toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "");

  function chips(tags) {
    const wrap = document.createElement("span");
    wrap.className = "tags";
    (tags || []).forEach(tg => {
      const el = document.createElement("span");
      el.className = "tag";
      el.style.background = tg.c;
      el.style.color = tg.t;
      el.textContent = tg.n;                       // Text, kein HTML
      wrap.appendChild(el);
    });
    return wrap;
  }

  function enhance(select) {
    const items = Array.from(select.options).map(o => {
      let tags = [];
      try { tags = JSON.parse(o.dataset.tags || "[]"); } catch (e) { tags = []; }
      const name = o.dataset.name || o.textContent.trim();
      const sub = o.dataset.sub || "";
      return {value: o.value, name, sub, tags,
              search: norm([name, sub, tags.map(t => t.n).join(" ")].join(" "))};
    });
    const required = select.required;
    select.required = false;          // versteckte Pflichtfelder blockieren sonst das Absenden ohne Meldung
    select.hidden = true;
    select.tabIndex = -1;

    const box = document.createElement("div");
    box.className = "picker";
    const field = document.createElement("div");
    field.className = "picker-field";
    const input = document.createElement("input");
    input.type = "text";
    input.className = "picker-input";
    input.autocomplete = "off";
    input.placeholder = "Familie suchen …";
    input.setAttribute("role", "combobox");
    input.setAttribute("aria-expanded", "false");
    input.setAttribute("aria-label", select.getAttribute("aria-label") || "Familie");
    if (required) input.required = true;
    if (select.id) { input.id = select.id + "-search"; document.querySelectorAll(`label[for="${select.id}"]`).forEach(l => l.htmlFor = input.id); }
    const selChips = document.createElement("span");
    selChips.className = "picker-chips";
    const list = document.createElement("ul");
    list.className = "picker-list";
    list.setAttribute("role", "listbox");
    list.hidden = true;
    field.append(input, selChips);
    box.append(field, list);
    select.after(box);

    let shown = [], active = -1;

    const current = () => items.find(it => it.value === select.value && it.value !== "");
    const showSelected = () => {
      const cur = current();
      input.value = cur ? cur.name + (cur.sub ? ` (${cur.sub})` : "") : "";
      selChips.replaceChildren(chips(cur ? cur.tags : []));
      input.setCustomValidity("");
    };

    function render(filter) {
      const q = norm(filter);
      // Platzhalter ("– bitte wählen –") nur, wenn die Auswahl optional ist ("– keine –")
      shown = items.filter(it => it.value === "" ? !required : (!q || it.search.includes(q)));
      list.replaceChildren(...shown.map((it, i) => {
        const li = document.createElement("li");
        li.setAttribute("role", "option");
        li.className = "picker-item" + (it.value === select.value ? " selected" : "");
        const text = document.createElement("span");
        text.className = "picker-text";
        const b = document.createElement("b");
        b.textContent = it.name;
        text.appendChild(b);
        if (it.sub) { const s = document.createElement("span"); s.className = "muted small"; s.textContent = " " + it.sub; text.appendChild(s); }
        li.append(text, chips(it.tags));
        li.addEventListener("mousedown", ev => { ev.preventDefault(); choose(it); });
        li.addEventListener("mousemove", () => setActive(i));
        return li;
      }));
      if (!shown.length) {
        const li = document.createElement("li");
        li.className = "picker-empty muted";
        li.textContent = "Keine passende Familie gefunden.";
        list.appendChild(li);
      }
      setActive(shown.length ? 0 : -1);
    }

    function setActive(i) {
      active = i;
      Array.from(list.children).forEach((li, j) => li.classList.toggle("active", j === i));
      const el = list.children[i];
      if (el && el.scrollIntoView) el.scrollIntoView({block: "nearest"});
    }

    function open() {
      list.hidden = false;
      input.setAttribute("aria-expanded", "true");
    }
    function close() {
      list.hidden = true;
      input.setAttribute("aria-expanded", "false");
    }
    function choose(it) {
      select.value = it.value;
      select.dispatchEvent(new Event("change", {bubbles: true}));
      showSelected();
      close();
    }

    input.addEventListener("focus", () => { render(""); open(); input.select(); });
    input.addEventListener("input", () => { render(input.value); open(); });
    input.addEventListener("keydown", ev => {
      if (ev.key === "ArrowDown") { ev.preventDefault(); open(); setActive(Math.min(active + 1, shown.length - 1)); }
      else if (ev.key === "ArrowUp") { ev.preventDefault(); setActive(Math.max(active - 1, 0)); }
      else if (ev.key === "Enter") { if (!list.hidden && shown[active]) { ev.preventDefault(); choose(shown[active]); } }
      else if (ev.key === "Escape") { close(); showSelected(); }
    });
    input.addEventListener("blur", () => { close(); showSelected(); });

    // Pflichtfeld: verständliche Meldung, wenn keine Familie gewählt ist
    const form = select.form;
    if (form && required) {
      form.addEventListener("submit", ev => {
        if (!current()) {
          ev.preventDefault();
          input.setCustomValidity("Bitte eine Familie aus der Liste wählen.");
          input.reportValidity();
        }
      });
    }
    showSelected();
  }

  document.addEventListener("DOMContentLoaded", () => {
    document.querySelectorAll("select.family-picker").forEach(enhance);
  });
})();
