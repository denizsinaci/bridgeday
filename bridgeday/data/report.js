(function () {
  var root = document.documentElement;
  root.classList.add("js");
  var STORE = "bridgeday.lang";
  var embedded = window.parent !== window;
  if (embedded) { root.classList.add("embedded"); }
  var panes = Array.prototype.slice.call(document.querySelectorAll(".lang-pane"));
  var keys = { price: ["price"], value: ["value", "price"], leave: ["leave", "price"],
               hours: ["hours"], date: ["start", "price"] };
  function number(value) { return value === "" ? null : Number(value); }
  function fill(template, values) {
    return template.replace(/\{(\w+)\}/g, function (m, k) { return k in values ? values[k] : m; });
  }

  function setup(pane) {
    var list = pane.querySelector(".trips"), form = pane.querySelector(".filters");
    if (!list || !form) { return null; }
    var cards = Array.prototype.slice.call(list.querySelectorAll(".trip"));
    var count = form.querySelector(".count"), empty = pane.querySelector(".empty");
    function trips(n) { return fill(n === 1 ? count.dataset.one : count.dataset.other, { n: n }); }
    function apply() {
      var maxPrice = number(form.maxprice.value), minHours = number(form.minhours.value);
      var leave = form.leave.value, home = form.home.value, dest = form.dest.value;
      var shown = 0;
      cards.forEach(function (card) {
        var d = card.dataset;
        var ok = (maxPrice === null || Number(d.price) <= maxPrice) &&
                 (leave === "" || Number(d.leave) <= Number(leave)) &&
                 (minHours === null || Number(d.hours) >= minHours) &&
                 (home === "" || d.homes.split(" ").indexOf(home) >= 0) &&
                 (dest === "" || d.dests.split(" ").indexOf(dest) >= 0);
        card.hidden = !ok;
        if (ok) { shown += 1; }
      });
      var sort = form.sort.value, order = keys[sort] || keys.price, desc = sort === "hours";
      cards.slice().sort(function (a, b) {
        for (var i = 0; i < order.length; i += 1) {
          var x = a.dataset[order[i]], y = b.dataset[order[i]];
          if (order[i] !== "start") { x = Number(x); y = Number(y); }
          if (x < y) { return desc ? 1 : -1; }
          if (x > y) { return desc ? -1 : 1; }
        }
        return Number(a.dataset.rank) - Number(b.dataset.rank);
      }).forEach(function (card) { list.appendChild(card); });
      count.textContent = shown === cards.length
        ? fill(count.dataset.all, { trips: trips(cards.length) })
        : fill(count.dataset.some, { shown: shown, trips: trips(cards.length) });
      empty.hidden = shown > 0;
    }
    form.addEventListener("input", apply);
    form.addEventListener("change", apply);
    form.addEventListener("reset", function () { setTimeout(apply, 0); });
    apply();
    return { form: form, apply: apply };
  }
  var filters = {};
  panes.forEach(function (pane) { filters[pane.dataset.lang] = setup(pane); });

  function current() {
    for (var i = 0; i < panes.length; i += 1) { if (!panes[i].hidden) { return panes[i].dataset.lang; } }
    return root.dataset.lang;
  }
  function setLang(lang, remember) {
    var target = null;
    panes.forEach(function (pane) { if (pane.dataset.lang === lang) { target = pane; } });
    if (!target) { return; }
    var from = filters[current()], to = filters[lang];
    if (from && to && from !== to) {
      // Keep the filters as they were when switching language.
      Array.prototype.forEach.call(from.form.elements, function (el) {
        if (el.name && to.form.elements[el.name]) { to.form.elements[el.name].value = el.value; }
      });
      to.apply();
    }
    panes.forEach(function (pane) { pane.hidden = pane !== target; });
    document.querySelectorAll("[data-set-lang]").forEach(function (button) {
      button.setAttribute("aria-pressed", String(button.dataset.setLang === lang));
    });
    root.lang = lang;
    root.dataset.lang = lang;
    document.title = target.dataset.title;
    if (remember && !embedded) {
      try { localStorage.setItem(STORE, lang); } catch (e) { /* private mode */ }
    }
  }
  document.addEventListener("click", function (event) {
    var button = event.target.closest && event.target.closest("[data-set-lang]");
    if (button) { setLang(button.dataset.setLang, true); }
  });
  // The web UI shows this report in a frame and switches its language.
  window.addEventListener("message", function (event) {
    if (event.origin === window.location.origin && event.data && event.data.bridgedayLang) {
      setLang(event.data.bridgedayLang, false);
    }
  });
  if (embedded) {
    // Tell the web UI how tall the report is, so it needs no scrollbar of its own.
    var report = function () {
      window.parent.postMessage({ bridgedayHeight: document.body.getBoundingClientRect().height },
                                window.location.origin);
    };
    if (window.ResizeObserver) { new ResizeObserver(report).observe(document.body); }
    window.addEventListener("load", report);
    report();
  }
  if (root.dataset.explicit !== "1" && !embedded) {
    var saved = null;
    try { saved = localStorage.getItem(STORE); } catch (e) { /* private mode */ }
    if (saved) { setLang(saved, false); }
  }
})();
