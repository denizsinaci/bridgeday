"use strict";
(() => {
  const boot = JSON.parse(document.getElementById("bootstrap").textContent);
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const state = {
    lang: boot.lang,
    errors: [],          // [{field, text: {en, tr, de}}]
    planHtml: null,      // {en, tr, de}
    job: null,           // current job snapshot
    recent: [],
    note: null,          // [key, params]: why the last search stopped, shown in the form
    resultJob: null,     // the finished job whose report is shown
  };

  // -- translations ---------------------------------------------------------------

  function lookup(lang, key) {
    let node = boot.i18n[lang];
    for (const part of key.split(".")) {
      if (node == null || typeof node !== "object") { return undefined; }
      node = node[part];
    }
    return node;
  }
  function fill(text, params) {
    return String(text).replace(/\{(\w+)\}/g, (m, k) => (params && k in params ? params[k] : m));
  }
  function t(key, params) {
    const text = lookup(state.lang, key) ?? lookup("en", key) ?? key;
    return fill(text, params);
  }
  function num(n) { return Number(n).toLocaleString(state.lang); }
  function count(key, n) {
    const forms = lookup(state.lang, `count.${key}`) || lookup("en", `count.${key}`);
    return fill(n === 1 ? forms.one : forms.other, { n: num(n) });
  }
  function pick(texts) { return texts ? texts[state.lang] ?? texts.en ?? "" : ""; }

  function applyTexts() {
    document.documentElement.lang = state.lang;
    $$("[data-i18n]").forEach((el) => { el.textContent = t(el.dataset.i18n); });
    $$("[data-i18n-placeholder]").forEach((el) => { el.placeholder = t(el.dataset.i18nPlaceholder); });
    $$("[data-i18n-aria]").forEach((el) => { el.setAttribute("aria-label", t(el.dataset.i18nAria)); });
    $$("[data-set-lang]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.setLang === state.lang)));
    document.title = t("ui.title");
  }

  // -- server calls -------------------------------------------------------------------

  async function get(path) {
    const response = await fetch(path, { credentials: "same-origin" });
    if (!response.ok) { throw new Error(`${response.status}`); }
    return response.json();
  }
  async function post(path, body) {
    const response = await fetch(path, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-Bridgeday-Token": boot.csrf },
      body: JSON.stringify(body || {}),
    });
    if (!response.ok) { throw new Error(`${response.status}`); }
    return response.json();
  }

  // -- airport and country pickers --------------------------------------------------

  const pickers = {};
  function Picker(root) {
    const input = $("input", root), list = $(".suggestions", root), picked = $(".picked", root);
    const self = { name: root.dataset.name, codes: [], labels: {}, items: [], active: -1 };
    let timer = null, seq = 0;

    function render() {
      picked.replaceChildren(...self.codes.map((code) => {
        const li = document.createElement("li");
        li.className = "chip picked-chip";
        const label = pick(self.labels[code]) || code;
        li.append(label);
        const remove = document.createElement("button");
        remove.type = "button";
        remove.className = "remove";
        remove.textContent = "×";
        remove.setAttribute("aria-label", t("ui.remove_place", { name: label }));
        remove.addEventListener("click", () => { self.remove(code); input.focus(); });
        li.append(remove);
        return li;
      }));
    }
    function close() {
      list.hidden = true;
      input.setAttribute("aria-expanded", "false");
      input.removeAttribute("aria-activedescendant");
      self.active = -1;
    }
    function show(items) {
      self.items = items;
      self.active = items.length ? 0 : -1;
      if (!items.length) {
        const li = document.createElement("li");
        li.className = "none";
        li.textContent = t("ui.no_matches");
        list.replaceChildren(li);
      } else {
        list.replaceChildren(...items.map((item, i) => {
          const li = document.createElement("li");
          li.id = `${self.name}-option-${i}`;
          li.setAttribute("role", "option");
          li.className = item.kind;
          const main = document.createElement("span");
          main.className = "label";
          main.textContent = pick(item.labels) || item.label;
          const detail = document.createElement("span");
          detail.className = "detail";
          detail.textContent = pick(item.detail);
          li.append(main, detail);
          li.addEventListener("mousedown", (event) => { event.preventDefault(); choose(i); });
          return li;
        }));
      }
      list.hidden = false;
      input.setAttribute("aria-expanded", "true");
      highlight();
    }
    function highlight() {
      $$("[role=option]", list).forEach((li, i) => li.setAttribute("aria-selected", String(i === self.active)));
      const current = $(`#${self.name}-option-${self.active}`);
      if (current) {
        input.setAttribute("aria-activedescendant", current.id);
        current.scrollIntoView({ block: "nearest" });
      }
    }
    function choose(i) {
      const item = self.items[i];
      if (!item) { return; }
      self.add(item.code, item.labels);
      input.value = "";
      close();
      clearError(self.name);
    }
    async function lookupNow() {
      const q = input.value.trim();
      if (!q) { close(); return; }
      const mine = ++seq;
      const kinds = root.dataset.kinds;
      try {
        const items = await get(`/api/airports?q=${encodeURIComponent(q)}&lang=${state.lang}&kinds=${kinds}`);
        if (mine === seq) { show(items.filter((item) => !self.codes.includes(item.code))); }
      } catch (e) { /* the server stopped */ }
    }
    input.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(lookupNow, 120); });
    input.addEventListener("keydown", (event) => {
      if (event.key === "ArrowDown" && !list.hidden) {
        self.active = Math.min(self.active + 1, self.items.length - 1); highlight(); event.preventDefault();
      } else if (event.key === "ArrowUp" && !list.hidden) {
        self.active = Math.max(self.active - 1, 0); highlight(); event.preventDefault();
      } else if (event.key === "Enter") {
        if (!list.hidden && self.active >= 0) { choose(self.active); event.preventDefault(); }
      } else if (event.key === "Escape") {
        close();
      } else if (event.key === "Backspace" && !input.value && self.codes.length) {
        self.remove(self.codes[self.codes.length - 1]);
      }
    });
    input.addEventListener("blur", () => setTimeout(close, 100));
    root.addEventListener("click", (event) => { if (event.target === root || event.target === picked) { input.focus(); } });

    self.add = (code, labels) => {
      if (!self.codes.includes(code)) { self.codes.push(code); }
      if (labels) { self.labels[code] = labels; }
      render();
      formChanged();
      if (self.name === "origins") { loadRegions(); }
    };
    self.remove = (code) => {
      self.codes = self.codes.filter((c) => c !== code);
      render();
      formChanged();
      if (self.name === "origins") { loadRegions(); }
    };
    self.set = (codes, labels) => {
      self.codes = codes.slice();
      Object.assign(self.labels, labels || {});
      render();
    };
    self.render = render;
    return self;
  }
  $$(".picker").forEach((root) => { pickers[root.dataset.name] = Picker(root); });

  // -- holiday country and region ---------------------------------------------------------

  const countrySelect = $("#holiday_country"), stateSelect = $("#holiday_state");
  function renderCountries() {
    const value = countrySelect.value;
    const first = countrySelect.options[0];
    const options = boot.holidayCountries
      .map((c) => ({ code: c.code, name: c.names[state.lang] || c.names.en }))
      .sort((a, b) => a.name.localeCompare(b.name, state.lang))
      .map((c) => new Option(c.name, c.code));
    countrySelect.replaceChildren(first, ...options);
    countrySelect.value = value;
  }
  let regionSeq = 0;
  async function loadRegions(selected) {
    const wanted = selected ?? stateSelect.value;
    const country = countrySelect.value;
    const airport = pickers.origins.codes[0] || "";
    const mine = ++regionSeq;
    let regions = [];
    if (country || airport) {
      try {
        regions = await get(`/api/regions?country=${encodeURIComponent(country)}&airport=${encodeURIComponent(airport)}`);
      } catch (e) { regions = []; }
    }
    if (mine !== regionSeq) { return; }
    const first = stateSelect.options[0];
    stateSelect.replaceChildren(first, ...regions.map((r) => new Option(r.name ? `${r.name} (${r.code})` : r.code, r.code)));
    stateSelect.value = regions.some((r) => r.code === wanted) ? wanted : "";
    stateSelect.disabled = regions.length === 0;
  }
  countrySelect.addEventListener("change", () => loadRegions(""));

  // -- the form --------------------------------------------------------------------------

  const form = $("#search-form");
  const FIELDS = ["start", "end", "leave", "holiday_country", "holiday_state", "home_radius_km",
    "min_hours", "work_end", "max_stops", "dest_ground_km", "home_ground_km", "sort"];

  function formData() {
    const data = { origins: pickers.origins.codes.slice(), destinations: pickers.destinations.codes.slice() };
    for (const name of FIELDS) { data[name] = form.elements[name].value.trim(); }
    return data;
  }
  async function setForm(data, labels) {
    pickers.origins.set(data.origins ? String(data.origins).split(/[,\s]+/).filter(Boolean) : [], labels);
    pickers.destinations.set(data.destinations ? String(data.destinations).split(/[,\s]+/).filter(Boolean) : [], labels);
    for (const name of FIELDS) {
      if (name === "holiday_state") { continue; }
      const el = form.elements[name];
      el.value = data[name] ?? (name === "max_stops" ? "1" : name === "sort" ? "price" : el.defaultValue || "");
    }
    await loadRegions(data.holiday_state || "");
  }
  function isoDay(d) {
    const local = new Date(d.getTime() - d.getTimezoneOffset() * 60000);
    return local.toISOString().slice(0, 10);
  }
  function defaultDates() {
    const today = new Date(`${boot.today}T12:00:00`);
    const start = new Date(today); start.setDate(start.getDate() + 7);
    const end = new Date(start); end.setDate(end.getDate() + 60);
    form.elements.start.value = isoDay(start);
    form.elements.end.value = isoDay(end);
    form.elements.start.min = boot.today;
    form.elements.end.min = boot.today;
  }

  function clearError(field) {
    state.errors = state.errors.filter((e) => e.field !== field);
    renderErrors();
  }
  function renderErrors() {
    $$(".field").forEach((el) => { el.classList.remove("invalid"); });
    $$(".error").forEach((el) => { el.hidden = true; el.textContent = ""; });
    const formError = $(".form-error");
    const general = [];
    for (const error of state.errors) {
      const field = error.field && $(`.field[data-field="${CSS.escape(error.field)}"]`);
      if (field) {
        field.classList.add("invalid");
        const p = $(".error", field);
        p.textContent = p.textContent ? `${p.textContent} ${pick(error.text)}` : pick(error.text);
        p.hidden = false;
        if (field.closest("details")) { field.closest("details").open = true; }
      } else {
        general.push(pick(error.text));
      }
    }
    if (state.errors.length) {
      formError.textContent = [t("error.fix"), ...general].join(" ");
      formError.hidden = false;
    }
  }
  FIELDS.forEach((name) => form.elements[name].addEventListener("input", () => clearError(name)));
  // A plan is only shown for the form as it was when it was made.
  function formChanged() {
    if (state.planHtml) { state.planHtml = null; renderPlan(); }
  }
  form.addEventListener("input", formChanged);
  form.addEventListener("change", formChanged);

  function renderPlan() {
    const panel = $("#plan");
    if (state.planHtml) {
      panel.innerHTML = pick(state.planHtml); // rendered and escaped by the server
      panel.hidden = false;
    } else {
      panel.hidden = true;
      panel.replaceChildren();
    }
  }
  function setBusy(busy) {
    $("#plan-button").disabled = busy;
    $("#search-button").disabled = busy;
  }

  $("#plan-button").addEventListener("click", async () => {
    setBusy(true);
    try {
      const answer = await post("/api/plan", { form: formData() });
      state.errors = answer.ok ? [] : answer.errors;
      state.planHtml = answer.ok ? answer.html : null;
      renderErrors();
      renderPlan();
    } catch (e) {
      stopped();
    } finally {
      setBusy(false);
    }
  });
  form.addEventListener("submit", (event) => { event.preventDefault(); search(formData()); });

  // -- searching -------------------------------------------------------------------------

  async function search(data) {
    setBusy(true);
    try {
      const answer = await post("/api/search", { form: data });
      if (!answer.ok) {
        state.errors = answer.errors;
        renderErrors();
        show("form");
        return;
      }
      state.errors = [];
      state.note = null;
      renderErrors();
      renderMessage();
      state.job = answer.job;
      show("progress");
      renderProgress();
      poll(answer.job.id);
    } catch (e) {
      stopped();
    } finally {
      setBusy(false);
    }
  }
  async function poll(id) {
    while (state.job && state.job.id === id) {
      await new Promise((resolve) => setTimeout(resolve, 500));
      let snapshot;
      try { snapshot = await get(`/api/jobs/${id}`); } catch (e) { stopped(); return; }
      if (!state.job || state.job.id !== id) { return; }
      state.job = snapshot;
      renderProgress();
      if (snapshot.status === "done") { finished(snapshot); return; }
      if (snapshot.status === "cancelled" || snapshot.status === "failed") {
        state.note = snapshot.status === "cancelled"
          ? ["progress.cancelled", {}] : ["progress.failed", { error: snapshot.error }];
        state.job = null;
        show("form");
        renderMessage();
        return;
      }
    }
  }
  function renderProgress() {
    const job = state.job;
    if (!job) { return; }
    const panel = $("#progress");
    $(".phase", panel).textContent = job.status === "cancelling" ? t("progress.cancelling") : t(`progress.${job.phase}`);
    const bar = $("progress", panel);
    if (job.total) { bar.max = job.total; bar.value = job.done; } else { bar.removeAttribute("value"); }
    $(".counts", panel).textContent = t("progress.counts", {
      done: num(job.done), total: num(job.total), sent: num(job.requests), cached: num(job.cache_hits),
    });
    $("#cancel").disabled = job.status !== "running";
  }
  $("#cancel").addEventListener("click", async () => {
    if (!state.job) { return; }
    try { state.job = await post(`/api/jobs/${state.job.id}/cancel`); } catch (e) { stopped(); return; }
    renderProgress();
  });
  function finished(job) {
    state.job = null;
    state.note = null;
    state.resultJob = job;
    const frame = $("#report");
    frame.style.height = "70vh";
    frame.src = `/report/${job.id}?lang=${state.lang}`;
    show("result");
    renderMessage();
    loadRecent();
  }
  function renderMessage() {
    const job = state.resultJob;
    $(".result-message").textContent = job
      ? t("progress.done", { trips: count("trips", job.trips), seconds: num(job.seconds) }) : "";
    const note = $(".form-note");
    note.textContent = state.note ? t(state.note[0], state.note[1]) : "";
    note.hidden = !state.note;
  }
  function show(which) {
    $("#search-panel").hidden = which !== "form";
    $("#progress").hidden = which !== "progress";
    $("#result").hidden = which !== "result";
  }
  $("#edit").addEventListener("click", () => {
    state.note = null;
    show("form");
    renderMessage();
    renderErrors();
  });

  // The report frame tells us its height, so the page scrolls as one.
  window.addEventListener("message", (event) => {
    if (event.origin !== window.location.origin) { return; }
    const frame = $("#report");
    if (event.source === frame.contentWindow && event.data && event.data.bridgedayHeight) {
      frame.style.height = `${Math.ceil(event.data.bridgedayHeight) + 4}px`;
    }
  });

  // -- recent searches ---------------------------------------------------------------

  async function loadRecent() {
    try { state.recent = await get("/api/recent"); } catch (e) { state.recent = []; }
    renderRecent();
  }
  function renderRecent() {
    const list = $(".recent-list");
    list.replaceChildren(...state.recent.map((entry) => {
      const li = document.createElement("li");
      const title = document.createElement("p");
      title.className = "recent-title";
      title.textContent = pick(entry.title);
      const summary = document.createElement("p");
      summary.className = "muted";
      summary.textContent = pick(entry.summary);
      const buttons = document.createElement("div");
      buttons.className = "recent-actions";
      const rerun = document.createElement("button");
      rerun.type = "button";
      rerun.className = "primary small";
      rerun.textContent = t("recent.rerun");
      rerun.addEventListener("click", async () => { await setForm(entry.form, entry.labels); search(formData()); });
      const edit = document.createElement("button");
      edit.type = "button";
      edit.className = "small";
      edit.textContent = t("recent.load");
      edit.addEventListener("click", async () => {
        await setForm(entry.form, entry.labels);
        state.planHtml = null; renderPlan();
        show("form");
        form.scrollIntoView({ behavior: "smooth" });
      });
      const forget = document.createElement("button");
      forget.type = "button";
      forget.className = "quiet small";
      forget.textContent = "×";
      forget.title = t("recent.forget");
      forget.setAttribute("aria-label", t("recent.forget"));
      forget.addEventListener("click", async () => {
        try { await post("/api/recent/forget", { id: entry.id }); } catch (e) { stopped(); return; }
        loadRecent();
      });
      buttons.append(rerun, edit, forget);
      li.append(title, summary, buttons);
      return li;
    }));
    $(".recent-empty").hidden = state.recent.length > 0;
  }

  // -- language and quitting ---------------------------------------------------------------

  function setLang(lang) {
    if (!boot.langs.includes(lang)) { return; }
    state.lang = lang;
    applyTexts();
    Object.values(pickers).forEach((p) => p.render());
    renderCountries();
    renderErrors();
    renderPlan();
    renderProgress();
    renderRecent();
    renderMessage();
    const frame = $("#report");
    if (frame.contentWindow && frame.src) {
      frame.contentWindow.postMessage({ bridgedayLang: lang }, window.location.origin);
    }
    post("/api/settings", { lang }).catch(() => {});
  }
  $$("[data-set-lang]").forEach((b) => b.addEventListener("click", () => setLang(b.dataset.setLang)));

  function stopped() {
    $("#app").hidden = true;
    $(".topbar").hidden = true;
    $("#stopped").hidden = false;
  }
  $("#quit").addEventListener("click", async () => {
    try { await post("/api/quit"); } catch (e) { /* already gone */ }
    stopped();
  });

  // -- start ------------------------------------------------------------------------------

  applyTexts();
  renderCountries();
  defaultDates();
  loadRegions("");
  loadRecent();
})();
