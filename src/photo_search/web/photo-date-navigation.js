/* Shared date control. Query identity and page replacement remain with the owner. */
(function (root) {
  "use strict";
  var DAY = 86400000;
  function toDay(value) {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(value || "")) return NaN;
    var number = Date.parse(value + "T00:00:00Z");
    return Number.isFinite(number) && new Date(number).toISOString().slice(0, 10) === value ? Math.floor(number / DAY) : NaN;
  }
  function dayText(number) { return new Date(number * DAY).toISOString().slice(0, 10); }
  function atScrollEnd(scroller) {
    if (!scroller) return false;
    var height = Number(scroller.scrollHeight), view = Number(scroller.clientHeight), top = Number(scroller.scrollTop);
    return Number.isFinite(height) && Number.isFinite(view) && Number.isFinite(top) &&
      view > 0 && height > view + 1 && height - view - top <= 1;
  }
  function mount(options) {
    var host = options.host, disposed = false, epoch = 0, controller = null, min = NaN, max = NaN, dragging = false, positionRange = null;
    var previewTimer = null, previewController = null, previewEpoch = 0, lastPreview = 0, previewInFlight = null;
    var rail = document.createElement("aside"); rail.className = "photo-date-navigation"; rail.hidden = true;
    var label = document.createElement("output"); label.className = "photo-date-navigation__label";
    var slider = document.createElement("input"); slider.type = "range"; slider.min = "0"; slider.max = "10000";
    slider.value = "0"; slider.setAttribute("aria-label", "按日期定位照片");
    var dateInput = document.createElement("input"); dateInput.type = "date"; dateInput.setAttribute("aria-label", "选择照片日期");
    var button = document.createElement("button"); button.type = "button"; button.textContent = "定位";
    var first = document.createElement("button"); first.type = "button"; first.className = "photo-date-navigation__latest";
    var last = document.createElement("button"); last.type = "button"; last.className = "photo-date-navigation__earliest";
    var preview = document.createElement("div"); preview.className = "photo-date-navigation__preview";
    var ticks = document.createElement("div"); ticks.className = "photo-date-navigation__ticks";
    var panel = document.createElement("div"); panel.className = "photo-date-navigation__panel";
    var controls = document.createElement("div"); controls.className = "photo-date-navigation__date-controls";
    controls.append(dateInput, button); panel.append(label, preview, controls);
    rail.append(first, slider, last, ticks, panel);
    if (options.before) host.insertBefore(rail, options.before); else host.prepend(rail);
    // The rail must stay available at both ends of the list, including when
    // the list is shorter than the viewport. Keep it aligned to its owner and
    // hide it when that owner is off screen or has been hidden by its page.
    var layoutFrame = null;
    function layoutRail() {
      layoutFrame = null;
      if (disposed || !host.getBoundingClientRect || !rail.classList) return;
      var rect = host.getBoundingClientRect(), width = root.innerWidth, height = root.innerHeight;
      var left = Math.max(0, rect.left), right = Math.min(width, rect.right);
      // In a timeline, the filter and status rows are above the photos.
      // A plain photo window uses the top of its grid as the anchor.
      var start = options.before && options.before.getBoundingClientRect
        ? options.before.getBoundingClientRect().top : rect.top;
      var top = Math.max(0, rect.top, start), bottom = Math.min(height, rect.bottom);
      for (var parent = host.parentElement; parent && root.getComputedStyle; parent = parent.parentElement) {
        var style = root.getComputedStyle(parent), clip = parent.getBoundingClientRect();
        if (/^(auto|scroll|hidden|clip)$/.test(style.overflowX)) { left = Math.max(left, clip.left); right = Math.min(right, clip.right); }
        if (/^(auto|scroll|hidden|clip)$/.test(style.overflowY)) { top = Math.max(top, clip.top); bottom = Math.min(bottom, clip.bottom); }
      }
      var visible = rect.width > 0 && rect.height > 0 && right > left && bottom > top;
      rail.classList.toggle("is-outside", !visible);
      if (visible) {
        rail.style.right = Math.max(0, width - right) + "px";
        rail.style.setProperty("--rail-anchor-top", top + "px");
      }
    }
    function scheduleLayout() {
      if (layoutFrame !== null || !root.requestAnimationFrame) return;
      layoutFrame = root.requestAnimationFrame(layoutRail);
    }
    if (root.addEventListener) {
      root.addEventListener("scroll", scheduleLayout, true);
      root.addEventListener("resize", scheduleLayout);
    }
    var layoutObserver = root.ResizeObserver ? new root.ResizeObserver(scheduleLayout) : null;
    if (layoutObserver) {
      layoutObserver.observe(host);
      if (options.before) layoutObserver.observe(options.before);
    }
    function selectedAt(position) {
      if (positionRange) {
        var index = Number(position), months = positionRange.position_months || [];
        for (var j = 0; j < months.length; j += 1) {
          if (index < months[j].count) return months[j].month + "-01";
          index -= months[j].count;
        }
      }
      return dayText(Math.round(max - (max - min) * Number(position) / 10000));
    }
    function selected() { return selectedAt(slider.value); }
    function show() { if (!Number.isFinite(min) || !Number.isFinite(max)) return; var value = selected();
      if (positionRange) { label.textContent = value.slice(0, 7); dateInput.value = ""; slider.setAttribute("aria-valuetext", value.slice(0, 7)); }
      else { label.textContent = value; dateInput.value = value; slider.setAttribute("aria-valuetext", value); } }
    function cancelPreview() {
      previewEpoch += 1; if (previewTimer !== null) clearTimeout(previewTimer); previewTimer = null;
      if (previewController) previewController.abort(); previewController = null;
      Array.prototype.forEach.call(preview.querySelectorAll("img"), function (image) { image.removeAttribute("src"); });
      preview.replaceChildren();
    }
    function queuePreview() {
      if (!options.previewDate && !(positionRange && options.previewPosition)) return;
      cancelPreview(); var current = previewEpoch, value = selected();
      var position = positionRange ? Number(slider.value) : null;
      function begin() {
        previewTimer = null;
        if (disposed || current !== previewEpoch) return;
        if (previewInFlight) { previewInFlight.finally(begin); return; }
        var wait = 500 - (Date.now() - lastPreview);
        if (wait > 0) { previewTimer = setTimeout(begin, wait); return; }
        lastPreview = Date.now(); previewController = new AbortController(); var signal = previewController.signal;
        var request = Promise.resolve().then(function () { return position !== null && options.previewPosition ? options.previewPosition(position, signal) : options.previewDate(value, signal); }).then(function (result) {
          if (disposed || signal.aborted || current !== previewEpoch) return;
          var items = Array.isArray(result) ? result : result && result.items;
          if (result && result.date && Number.isFinite(toDay(result.date))) { label.textContent = result.date; dateInput.value = result.date; slider.setAttribute("aria-valuetext", result.date); }
          (items || []).slice(0, 6).forEach(function (item) {
            var image = document.createElement("img"); image.alt = ""; image.loading = "lazy";
            image.onerror = function () { image.removeAttribute("src"); image.className = "is-missing"; };
            image.src = item.url; preview.append(image);
          });
        }).catch(function () {});
        previewInFlight = request.finally(function () { previewInFlight = null; if (current === previewEpoch) previewController = null; });
      }
      previewTimer = setTimeout(begin, 250);
    }
    function cancel() { epoch += 1; if (controller) controller.abort(); controller = null; cancelPreview(); }
    function seek(value) { if (disposed || !Number.isFinite(toDay(value))) return;
      cancel(); var current = epoch; controller = new AbortController();
      Promise.resolve(options.seekDate(value, controller.signal)).catch(function (error) {
        if (current === epoch && error.name !== "AbortError" && options.onError) options.onError(error);
      }).finally(function () { if (current === epoch) controller = null; }); }
    function seekPosition(target) {
      if (!positionRange || !options.seekPosition || disposed) return;
      cancel(); var current = epoch; controller = new AbortController();
      Promise.resolve(options.seekPosition(Number.isInteger(target) ? target : Number(slider.value), controller.signal)).catch(function (error) {
        if (current === epoch && error.name !== "AbortError" && options.onError) options.onError(error);
      }).finally(function () { if (current === epoch) controller = null; });
    }
    slider.addEventListener("input", function () { if (controller) cancel(); show(); queuePreview(); });
    slider.addEventListener("pointerdown", function () { cancel(); dragging = true; });
    slider.addEventListener("pointerup", function () { dragging = false; });
    slider.addEventListener("pointercancel", function () { dragging = false; });
    slider.addEventListener("change", function () { if (positionRange) seekPosition(); else seek(selected()); });
    button.addEventListener("click", function () { seek(dateInput.value); });
    first.addEventListener("click", function () { if (positionRange) seekPosition(0); else if (Number.isFinite(max)) seek(dayText(max)); });
    last.addEventListener("click", function () { if (positionRange) seekPosition(positionRange.position_total - 1); else if (Number.isFinite(min)) seek(dayText(min)); });
    function update(range) {
      cancel(); min = toDay(range && range.earliest); max = toDay(range && range.latest);
      positionRange = range && options.seekPosition && Number.isSafeInteger(range.position_total) && range.position_total > 0 && Array.isArray(range.position_months) ? range : null;
      slider.max = positionRange ? String(Math.max(0, positionRange.position_total - 1)) : "10000";
      rail.hidden = !Number.isFinite(min) || !Number.isFinite(max) || (!positionRange && max <= min);
      scheduleLayout();
      ticks.replaceChildren();
      if (!rail.hidden) { first.textContent = range.latest.slice(0, 4); last.textContent = range.earliest.slice(0, 4);
        first.setAttribute("aria-label", "定位到最新照片 " + range.latest); first.title = "定位到最新照片";
        last.setAttribute("aria-label", "定位到最早照片 " + range.earliest); last.title = "定位到最早照片";
        dateInput.min = range.earliest; dateInput.max = range.latest; slider.value = "0"; show();
        var seen = {};
        for (var i = 1; i < 6; i += 1) {
          var ordinal = positionRange ? Math.round((positionRange.position_total - 1) * i / 6) : null;
          var day = Math.round(max - (max - min) * i / 6), text = positionRange ? selectedAt(ordinal) : dayText(day);
          var caption = max - min <= 730 ? text.slice(0, 7) : text.slice(0, 4);
          if (seen[caption]) continue; seen[caption] = true;
          var mark = document.createElement("button"); mark.type = "button"; mark.textContent = caption;
          mark.setAttribute("aria-label", "定位到 " + text); mark.style.top = String(i * 100 / 6) + "%";
          (function (target, index) { mark.addEventListener("click", function () { if (index !== null) seekPosition(index); else seek(target); }); })(text, ordinal);
          ticks.append(mark);
        }
      }
    }
    function sync(value, position) { var day = toDay(value); if (dragging || rail.hidden) return;
      if (!Number.isFinite(day)) { if (positionRange) { cancelPreview(); label.textContent = "时间未知"; dateInput.value = ""; slider.setAttribute("aria-valuetext", "当前照片无日期"); } return; }
      if (positionRange) {
        if (!Number.isSafeInteger(position) || position < 0 || position >= positionRange.position_total) return;
        if (Number(slider.value) !== position) cancelPreview();
        slider.value = String(position); label.textContent = value; dateInput.value = value; slider.setAttribute("aria-valuetext", value);
      } else { slider.value = String(Math.max(0, Math.min(10000, Math.round((max - day) * 10000 / (max - min))))); show(); } }
    return {update:update, sync:sync, cancel:cancel, dispose:function () { disposed = true; cancel();
      if (root.removeEventListener) { root.removeEventListener("scroll", scheduleLayout, true); root.removeEventListener("resize", scheduleLayout); }
      if (layoutObserver) layoutObserver.disconnect();
      if (layoutFrame !== null && root.cancelAnimationFrame) root.cancelAnimationFrame(layoutFrame);
      rail.remove(); }, node:rail};
  }
  root.PhotoDateNavigation = {mount:mount, toDay:toDay, dayText:dayText, atScrollEnd:atScrollEnd};
})(window);
