(function () {
  "use strict";
  var prefix = "aisearch.search-history.v1.", memory = Object.create(null), unavailable = Object.create(null), mounts = new WeakMap();
  var mounted = new Set(), observer = null;
  function watch(instance) {
    mounted.add(instance);
    if (observer) return;
    observer = new MutationObserver(function (changes) {
      var removed = changes.some(function (change) { return change.type === "childList" && change.removedNodes.length; });
      mounted.forEach(function (item) {
        if (removed && !item.input.isConnected) item.destroy();
        else if (!item.panel.hidden) item.position();
      });
    });
    observer.observe(document.body, { childList: true, attributes: true, subtree: true, attributeFilter: ["hidden", "open"] });
  }
  function key(category) { return prefix + category; }
  function clean(values) {
    var result = [];
    if (!Array.isArray(values)) return result;
    values.forEach(function (value) {
      if (typeof value !== "string") return;
      value = value.trim();
      if (value && value.length <= 256 && result.indexOf(value) < 0 && result.length < 20) result.push(value);
    });
    return result;
  }
  function read(category) {
    var k = key(category);
    if (unavailable[k]) return (memory[k] || []).slice();
    var raw;
    try { raw = window.localStorage.getItem(k); }
    catch (_) { unavailable[k] = true; return (memory[k] || []).slice(); }
    var list;
    try { list = clean(raw === null ? [] : JSON.parse(raw)); } catch (_) { list = []; }
    memory[k] = list; return list.slice();
  }
  function write(category, values) {
    var k = key(category), list = clean(values); memory[k] = list;
    try { window.localStorage.setItem(k, JSON.stringify(list)); } catch (_) { unavailable[k] = true; /* Session fallback. */ }
    return list;
  }
  function remember(category, value, replace) {
    if (typeof value !== "string") return;
    value = value.trim(); if (!value || value.length > 256) return;
    write(category, [value].concat(read(category).filter(function (old) { return old !== value && old !== replace; })));
  }
  function mount(input, options) {
    if (!input || mounts.has(input)) return mounts.get(input);
    options = options || {};
    var category = function () { return typeof options.category === "function" ? options.category() : options.category; };
    var get = options.read || function () { return read(category()); };
    var label = options.label || function (entry) { return entry; };
    var panel = document.createElement("div"); panel.className = "search-history-panel"; panel.hidden = true;
    panel.setAttribute("aria-label", "最近搜索");
    (input.closest("dialog") || document.body).appendChild(panel);
    var controller = new AbortController(), signal = controller.signal;
    function close() { panel.hidden = true; }
    function position() {
      if (panel.hidden) return;
      if (!input.isConnected || !input.getClientRects().length || (options.enabled && !options.enabled())) { close(); return; }
      var rect = input.getBoundingClientRect();
      var left = Math.max(4, Math.min(rect.left, window.innerWidth - 8));
      var below = window.innerHeight - rect.bottom - 8, above = rect.top - 8;
      var height = Math.max(0, Math.min(270, below >= 160 || below >= above ? below : above));
      panel.style.left = left + "px";
      panel.style.top = (below >= 160 || below >= above ? rect.bottom + 4 : Math.max(4, rect.top - height - 4)) + "px";
      panel.style.width = Math.max(0, Math.min(rect.width, window.innerWidth - left - 4)) + "px";
      panel.style.maxHeight = height + "px";
    }
    function render() {
      var renderedCategory = category();
      var values = get(); panel.replaceChildren();
      if (!values.length) { close(); return; }
      var head = document.createElement("div"); head.className = "search-history-heading";
      var title = document.createElement("span"); title.textContent = "最近搜索"; head.appendChild(title);
      var clear = document.createElement("button"); clear.type = "button"; clear.textContent = "清空历史";
      clear.addEventListener("click", function () { if (category() !== renderedCategory) { close(); return; } if (options.clear) options.clear(); else write(renderedCategory, []); close(); }); head.appendChild(clear); panel.appendChild(head);
      values.forEach(function (entry) {
        var row = document.createElement("div"); row.className = "search-history-row";
        var select = document.createElement("button"); select.type = "button"; select.className = "search-history-select";
        var icon = document.createElementNS("http://www.w3.org/2000/svg", "svg"); icon.setAttribute("viewBox", "0 0 24 24"); icon.setAttribute("aria-hidden", "true"); icon.setAttribute("focusable", "false"); icon.setAttribute("class", "search-history-icon"); var use = document.createElementNS("http://www.w3.org/2000/svg", "use"); use.setAttribute("href", "/web/assets/icons/sprite.svg#history"); icon.appendChild(use);
        var text = document.createElement("span"); text.className = "search-history-text"; text.textContent = label(entry);
        var detail = options.detail && options.detail(entry);
        text.title = detail ? label(entry) + " — " + detail : label(entry);
        select.append(icon, text);
        if (detail && detail !== label(entry)) {
          var secondary = document.createElement("small"); secondary.className = "search-history-detail";
          secondary.textContent = detail; secondary.title = detail; select.appendChild(secondary);
        } select.addEventListener("click", function () {
          close();
          if (category() !== renderedCategory) return;
          var identity = JSON.stringify(entry);
          if (get().some(function (current) { return JSON.stringify(current) === identity; })) options.select(entry);
        });
        var remove = document.createElement("button"); remove.type = "button"; remove.className = "search-history-remove"; var removeIcon = document.createElementNS("http://www.w3.org/2000/svg", "svg"); removeIcon.setAttribute("viewBox", "0 0 24 24"); removeIcon.setAttribute("aria-hidden", "true"); removeIcon.setAttribute("focusable", "false"); var removeUse = document.createElementNS("http://www.w3.org/2000/svg", "use"); removeUse.setAttribute("href", "/web/assets/icons/sprite.svg#close"); removeIcon.appendChild(removeUse); remove.appendChild(removeIcon); remove.setAttribute("aria-label", "删除 " + label(entry));
        remove.addEventListener("click", function () { if (category() !== renderedCategory) { close(); return; } if (options.remove) options.remove(entry); else write(renderedCategory, read(renderedCategory).filter(function (item) { return item !== entry; })); render(); });
        row.append(select, remove); panel.appendChild(row);
      });
      panel.hidden = false; position();
    }
    input.addEventListener("focus", function () { if (!options.enabled || options.enabled()) render(); }, { signal: signal });
    input.addEventListener("click", function () { if (panel.hidden && (!options.enabled || options.enabled())) render(); }, { signal: signal });
    input.addEventListener("input", close, { signal: signal });
    document.addEventListener("pointerdown", function (e) { if (e.target !== input && !panel.contains(e.target)) close(); }, { signal: signal });
    document.addEventListener("keydown", function (e) { if (e.key === "Escape") close(); }, { signal: signal });
    window.addEventListener("scroll", position, { capture: true, signal: signal });
    window.addEventListener("resize", position, { signal: signal });
    window.addEventListener("pagehide", close, { signal: signal });
    var instance = { input: input, panel: panel, position: position, close: close, destroy: function () {
      controller.abort(); panel.remove(); mounts.delete(input); mounted.delete(instance);
      if (!mounted.size && observer) { observer.disconnect(); observer = null; }
    } };
    watch(instance);
    mounts.set(input, instance); return instance;
  }
  function bindButton(input, button, category, enabled) {
    if (!input || !button) return;
    var composing = false;
    input.addEventListener("compositionstart", function () { composing = true; });
    input.addEventListener("compositionend", function () { composing = false; });
    input.addEventListener("keydown", function (event) {
      if (event.key !== "Enter") return;
      if (composing || event.isComposing || event.keyCode === 229) { event.preventDefault(); return; }
      if (!enabled || enabled()) { event.preventDefault(); button.click(); }
    });
    mount(input, { category: category, enabled: enabled, select: function (value) { input.value = value; button.click(); } });
    button.addEventListener("click", function (event) {
      if (composing) { event.preventDefault(); event.stopImmediatePropagation(); return; }
      if (!enabled || enabled()) remember(category, input.value);
    }, true);
  }
  window.SearchHistory = { read: read, write: write, remember: remember, mount: mount, bindButton: bindButton };
})();
