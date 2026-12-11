(function () {
  document.documentElement.classList.add("js");
  var list = document.getElementById("trips");
  var form = document.getElementById("filters");
  if (!list || !form) { return; }
  var cards = Array.prototype.slice.call(list.querySelectorAll(".trip"));
  var keys = { price: ["price"], value: ["value", "price"], leave: ["leave", "price"],
               hours: ["hours"], date: ["start", "price"] };
  function number(value) { return value === "" ? null : Number(value); }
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
    document.getElementById("count").textContent = shown === cards.length
      ? "All " + cards.length + " trips" : shown + " of " + cards.length + " trips";
    document.getElementById("empty").hidden = shown > 0;
  }
  form.addEventListener("input", apply);
  form.addEventListener("change", apply);
  form.addEventListener("reset", function () { setTimeout(apply, 0); });
  apply();
})();
