(function () {
  "use strict";
  var history = window.SearchHistory;
  if (!history) return;
  function bindForm(id, category, formId, enabled) {
    var input = document.getElementById(id), form = document.getElementById(formId);
    if (!input || !form) return;
    var composing = false;
    input.addEventListener("compositionstart", function () { composing = true; });
    input.addEventListener("compositionend", function () { composing = false; });
    input.addEventListener("keydown", function (e) { if (e.key === "Enter" && (composing || e.isComposing || e.keyCode === 229)) e.preventDefault(); });
    history.mount(input, { category: category, enabled: enabled, select: function (value) { input.value = value; form.requestSubmit(); } });
    form.addEventListener("submit", function (e) {
      if (composing) { e.preventDefault(); e.stopImmediatePropagation(); return; }
      if (formId === "global-search-form" && history.beforeGlobalSearch) history.beforeGlobalSearch();
      if (formId === "global-search-form" && !input.value.trim()) {
        e.preventDefault();
        window.location.assign("/search");
        return;
      }
      if (!enabled || enabled()) history.remember(typeof category === "function" ? category() : category, input.value);
    }, true);
  }
  function bindButton(id, category, buttonId, enabled) {
    var input = document.getElementById(id), button = document.getElementById(buttonId);
    if (!input || !button) return;
    history.bindButton(input, button, category, enabled);
  }
  function setup() {
    bindForm("global-search-query", "global", "global-search-form");
    bindForm("pa-query", "person-filter", "pa-find");
    bindForm("pa-photo-query", "scope", "pa-search-photos");
    bindForm("dir-name", "place-management", "directory-filters");
    bindButton("picker-name", "place-picker", "picker-search");
    bindButton("pa-edit-query", "person-picker", "pa-edit-find", function () { var button = document.getElementById("pa-edit-find"); return button && !button.hidden && !inputDisabled(); });
    function inputDisabled() { var input = document.getElementById("pa-edit-query"); return !input || input.disabled; }
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", setup); else setup();
})();
