(function () {
  "use strict";
  var KEY = "photosearch-appearance";
  var modes = ["system", "light", "dark"];
  var root = document.documentElement;
  var media = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;
  function stored() {
    try { var value = window.localStorage.getItem(KEY); return modes.indexOf(value) >= 0 ? value : "system"; }
    catch (_) { return "system"; }
  }
  function apply(mode) {
    var resolved = mode === "system" ? (media && media.matches ? "dark" : "light") : mode;
    root.setAttribute("data-theme", resolved);
    root.setAttribute("data-appearance", mode);
    root.style.colorScheme = resolved;
    var favicon = document.getElementById("app-favicon");
    if (favicon) favicon.href = "/web/assets/brand/favicon-" + resolved + ".svg";
  }
  var current = stored();
  apply(current);
  window.PhotoSearchAppearance = {
    get: function () { return current; },
    set: function (mode) {
      if (modes.indexOf(mode) < 0) mode = "system";
      current = mode;
      try { window.localStorage.setItem(KEY, mode); } catch (_) {}
      apply(mode);
    }
  };
  if (media) {
    var onSystemChange = function () { if (current === "system") apply("system"); };
    if (media.addEventListener) media.addEventListener("change", onSystemChange);
    else if (media.addListener) media.addListener(onSystemChange);
  }
  document.addEventListener("DOMContentLoaded", function () {
    var select = document.getElementById("appearance-mode");
    if (!select) return;
    select.value = current;
    select.addEventListener("change", function () { window.PhotoSearchAppearance.set(select.value); });
  });
})();
