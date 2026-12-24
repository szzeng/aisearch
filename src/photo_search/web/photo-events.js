/* On-demand photo-event discovery. The host owns routing and authenticated requests. */
(function () {
  "use strict";
  var api, isCurrent, makeNavigation, state = { active:false, version:0, controller:null, timer:null,
    result:null, event:null, items:[], cursor:null, pageCursor:null, history:[], loading:false, scroll:0, requestId:null, scanning:false, verified:false, viewer:null };
  function id(name) { return document.getElementById("photo-events-" + name); }
  function node(tag, cls, text) { var el = document.createElement(tag); if (cls) el.className = cls; if (text != null) el.textContent = text; return el; }
  function alive(version) { return state.active && version === state.version && isCurrent() && !document.hidden; }
  function viewerValid(eventId) {
    return state.active && state.verified && state.event === eventId && isCurrent() && !document.hidden;
  }
  function setViewerVerified(verified) {
    var viewer = state.viewer;
    if (!viewer || !viewer.handle || !viewer.handle.dialog || !viewer.handle.dialog.open) return;
    var details = viewer.handle.dialog.querySelector(".photo-viewer-details");
    if (details) details.disabled = !verified;
    if (!verified) {
      var panel = viewer.handle.dialog.querySelector(".photo-viewer-full-details");
      if (panel) panel.hidden = true;
      if (details) details.setAttribute("aria-expanded", "false");
    }
    if (!verified && viewer.handle.setNavigationEnabled) viewer.handle.setNavigationEnabled(false, false);
    if (verified && viewer.navigation && viewer.navigation.changed) viewer.navigation.changed(viewer.assetId, viewer.handle);
  }
  function stop() {
    state.active = false; state.verified = false; state.scanning = false; state.loading = false; state.version += 1;
    id("progress").hidden = true;
    setViewerVerified(false);
    if (state.controller) state.controller.abort(); state.controller = null;
    if (state.timer) clearTimeout(state.timer); state.timer = null;
  }
  function call(path, options, version) {
    var controller = new AbortController(); state.controller = controller;
    options = options || {}; options.signal = controller.signal;
    return api(path, options).then(function (response) {
      if (!alive(version)) return null;
      return response.body;
    }).finally(function () { if (state.controller === controller) state.controller = null; });
  }
  function dateRange(event) {
    return event.start_date + (event.start_date === event.end_date ? "" : "—" + event.end_date);
  }
  function title(event) {
    var start = event.start_civil, end = event.end_civil;
    if (!start || !end) return dateRange(event);
    var startTime = start.slice(11, 16), endTime = end.slice(11, 16);
    if (event.kind === "activity" && event.start_date === event.end_date)
      return event.start_date + " · " + startTime + " — " + endTime;
    if (event.start_date !== event.end_date && (event.end - 1) - event.start <= 4 * 3600000)
      return event.start_date + " " + startTime + " — " + event.end_date + " " + endTime;
    return event.start_date + (event.start_date === event.end_date ? "" : " — " + event.end_date);
  }
  function collectionName(event) {
    var location = locationText(event), dates = dateRange(event);
    var labels = {travel:"旅行", multiday:"多日活动", activity:"精彩活动"};
    var suffix = location ? " · " + dates : " " + (labels[event.kind] || "精彩活动");
    var prefix = location || dates, budget = Math.max(0, 80 - Array.from(suffix).length);
    if (Array.from(prefix).length > budget && location) {
      var hasCandidate = (event.location_summary.locations || []).some(function (item) { return item.source === "GPS_NEARBY_CITY"; });
      var marker = hasCandidate ? "（含附近城市候选）" : "";
      prefix = prefix.replace(/（附近城市候选）/g, "");
      return Array.from(prefix).slice(0, Math.max(0, budget - Array.from(marker).length)).join("") + marker + suffix;
    }
    return Array.from(prefix).slice(0, budget).join("") + suffix;
  }
  function detailTitle(event) {
    var location = locationText(event);
    return title(event) + (location ? " · " + location : "") + " · " + event.count + " 张照片";
  }
  function renderProgress() {
    var progress = state.result && state.result.progress, output = id("progress");
    if (!progress) { output.hidden = true; return; }
    var count;
    if (progress.earlier_unknown) {
      count = progress.checked_assets
        ? "自更新后检查 " + progress.checked_assets.toLocaleString("zh-CN") + " 个带时间的资产，其中符合条件的照片 " + progress.eligible_photos.toLocaleString("zh-CN") + " 张（此前数量未记录）。"
        : "此前检查数量未记录。";
    } else {
      count = "已检查 " + progress.checked_assets.toLocaleString("zh-CN") + " 个带时间的资产，其中符合条件的照片 " + progress.eligible_photos.toLocaleString("zh-CN") + " 张。";
    }
    var position = progress.position_date
      ? (state.result.complete ? "已覆盖至：" : "当前检查位置：") + progress.position_date + "（按资料时间）。"
      : "尚未完成首批检查。";
    output.textContent = count + " 范围：" + progress.range_start_date + " 至 " + progress.range_end_date + "。" + position;
    output.hidden = false;
  }
  function locationText(event) {
    var locations = event && event.location_summary && event.location_summary.locations || [];
    if (!locations.length) return "";
    return locations.map(function (item) {
      return item.label + (item.source === "GPS_NEARBY_CITY" ? "（附近城市候选）" : "");
    }).join("、");
  }
  function renderCards() {
    renderProgress();
    var list = id("list"); list.replaceChildren();
    var events = state.result.events || [];
    [{kind:"travel", label:"旅行"}, {kind:"multiday", label:"多日活动"},
      {kind:"activity", label:"精彩活动"}].forEach(function (group) {
      var entries = events.filter(function (event) { return event.kind === group.kind; }).sort(function (a, b) {
        return (b.start - a.start) || String(a.event_id).localeCompare(String(b.event_id));
      });
      if (!entries.length) return;
      var section = node("section", "photo-event-section");
      section.appendChild(node("h3", "photo-event-section__title", group.label + "（" + entries.length + "）"));
      var grid = node("div", "memories-grid");
      entries.forEach(function (event) {
        var card = node("article", "memory-card card-tile"), button = node("button", "memory-card__open"); button.type = "button";
        button.setAttribute("aria-label", detailTitle(event));
        var img = node("img", "thumbnail"); img.alt = ""; img.loading = "lazy";
        img.src = "/api/v1/assets/" + encodeURIComponent(event.preview[0]) + "/thumbnail?verify_original=0";
        var copy = node("span", "memory-card__copy"), titleParts = title(event).split(" · ");
        copy.appendChild(node("strong", "", titleParts[0]));
        if (titleParts.length > 1) copy.appendChild(node("small", "", titleParts.slice(1).join(" · ")));
        var location = locationText(event);
        if (location) { var label = node("small", "photo-event-location", "📍 " + location); label.title = location + "（精选照片地点，仅供参考）"; copy.appendChild(label); }
        copy.appendChild(node("small", "", event.count + " 张照片"));
        button.append(img, copy);
        button.addEventListener("click", function () { state.scroll = window.scrollY || 0; state.restoreScroll = true; state.restoreEventId = event.event_id; openDetail(event.event_id); });
        card.appendChild(button); grid.appendChild(card);
      });
      section.appendChild(grid); list.appendChild(section);
    });
    id("continue").hidden = state.result.complete;
    id("older").hidden = !state.result.complete || !state.result.can_scan_older;
    id("status").textContent = state.result.complete
      ? (events.length ? "已整理当前范围。" : "当前范围没有发现候选事件。")
      : "已检查部分照片，继续整理可以发现更多事件。";
  }

  function scan(older, remaining, version) {
    if (!alive(version) || remaining <= 0) return;
    id("continue").disabled = id("older").disabled = true;
    var scheduled = false;
    id("status").textContent = "正在整理精彩事件…";
    call("/memories/events/scan" + (older ? "?older=true" : ""), {method:"POST"}, version).then(function (body) {
      if (!body || !alive(version)) return;
      state.result = body; renderCards();
      if (body.paused_reason) { id("status").textContent = "本批整理超时，已保存先前进度，请点击继续整理。"; return; }
      if (!body.complete && remaining > 1) { scheduled = true; state.timer = setTimeout(function () { state.timer = null; scan(false, remaining - 1, version); }, 500); }
    }).catch(function (error) { if (alive(version)) {
      if (error.status === 409) {
        id("progress").hidden = true; id("list").replaceChildren(); state.result = null;
        id("continue").hidden = id("older").hidden = true;
        enter(api, isCurrent, null, makeNavigation, true); return;
      }
      id("status").textContent = "整理已暂停：" + (error.message || "请重试");
    } })
      .finally(function () { if (alive(version) && !scheduled) { state.scanning = false; id("continue").disabled = id("older").disabled = false; } });
  }
  function beginScan(older) {
    if (!state.active || state.scanning) return;
    state.scanning = true; scan(older, 4, state.version);
  }
  function returnStale() {
    state.restoreScroll = false;
    var url = new URL(window.location.href); url.searchParams.delete("event");
    window.history.replaceState({photoEventBack:true}, "", url.pathname + url.search);
    enter(api, isCurrent, null, makeNavigation, true);
  }
  function openDetail(eventId) {
    stop(); var url = new URL(window.location.href); url.searchParams.set("event", eventId);
    window.history.pushState({photoEvent:true}, "", url.pathname + url.search);
    enter(api, isCurrent, eventId);
  }
  function openViewer(asset) {
    if (!window.AIPhotoInfo || !state.active || !state.verified || !state.items.some(function (item) { return String(item.asset_id) === String(asset.asset_id); })) return;
    if (state.controller) state.controller.abort();
    if (state.timer) { clearTimeout(state.timer); state.timer = null; }
    var currentEvent = state.event;
    state.detailScroll = window.scrollY || 0;
    var navigation = makeNavigation ? makeNavigation(function () { return state.items; },
      function () { return viewerValid(currentEvent); }) : null;
    var viewerState = {handle:null, navigation:navigation, assetId:String(asset.asset_id)};
    state.viewer = viewerState;
    viewerState.handle = window.AIPhotoInfo.open(String(asset.asset_id), {mediaType:"photo", title:"精彩事件照片", alt:"精彩事件照片", navigation:navigation || undefined,
      onAssetChange:function (assetId, viewer) { viewerState.assetId = String(assetId); if (navigation) navigation.changed(assetId, viewer); },
      onOpenFullDetails:function (assetId) { if (viewerValid(currentEvent)) return window.AIPhotoInfo.navigateToDetails(assetId, "home"); },
      returnFocus:function (assetId) { if (!viewerValid(currentEvent)) return null; var tile = id("assets").querySelector('[data-asset-id="' + String(assetId) + '"]'); return tile && tile.querySelector("button"); },
      onClose:function () { if (state.viewer === viewerState) state.viewer = null; }
    });
  }
  function renderAssets(assets) {
    assets.forEach(function (asset) {
      state.items.push(asset);
      id("assets").appendChild(window.PhotoMemoriesUI.tile(asset, openViewer));
    });
    id("more").hidden = !state.cursor;
  }
  function loadPage(pageCursor, version, direction) {
    if (!alive(version) || state.loading || !state.verified) return;
    state.loading = true; id("more").disabled = id("previous").disabled = id("first").disabled = true;
    var path = "/memories/events/" + encodeURIComponent(state.event) + "/assets" + (pageCursor ? "?cursor=" + encodeURIComponent(pageCursor) : "");
    call(path, {}, version).then(function (body) {
      if (!body || !alive(version)) return;
      if (direction === "next" && !(body.assets || []).length && !body.next_cursor) {
        state.cursor = null; id("more").hidden = true; id("status").textContent = "已浏览全部照片。"; return;
      }
      if (direction === "next") { state.history.push(state.pageCursor); if (state.history.length > 50) state.history.shift(); }
      else if (direction === "previous") state.history.pop();
      else if (direction === "first") state.history = [];
      state.verified = true; setViewerVerified(true); state.pageCursor = pageCursor; state.items = []; id("assets").replaceChildren(); id("save").disabled = false;
      state.cursor = body.next_cursor; id("detail-title").textContent = detailTitle(body.event); id("detail-title").hidden = false;
      id("assets").hidden = false; renderAssets(body.assets || []);
      id("previous").hidden = !state.history.length; id("first").hidden = state.pageCursor === null;
      id("status").textContent = state.cursor && !(body.assets || []).length ? "已检查部分照片，请继续加载下一页。" : "";
    }).catch(function (error) { if (alive(version)) {
      if (error.code === "PHOTO_EVENTS_STALE") { state.verified = false; setViewerVerified(false); returnStale(); return; }
      id("more").hidden = false; id("status").textContent = "照片读取失败：" + (error.message || "请重试");
    } })
      .finally(function () { if (alive(version)) { state.loading = false; id("more").disabled = id("previous").disabled = id("first").disabled = !state.verified; } });
  }
  function save(version) {
    var event = (state.result.events || []).find(function (item) { return item.event_id === state.event; });
    if (!event || !state.verified || !window.AIPhotoInfo) return;
    if (event.count > 5000) { id("status").textContent = "事件超过 5000 张，暂不支持一次保存。"; return; }
    window.AIPhotoInfo.actionDialog({kind:"text", title:"保存为照片合集", label:"合集名称", value:collectionName(event),
      message:"将保存事件中的全部 " + event.count + " 张照片。"}).then(function (name) {
      if (!name || !alive(version)) return;
      if (!state.requestId || state.requestName !== name) { state.requestId = window.crypto.randomUUID(); state.requestName = name; }
      return call("/memories/events/" + encodeURIComponent(state.event) + "/save", {method:"POST", body:{name:name, create_request_id:state.requestId}}, version)
        .then(function (body) { if (body && alive(version)) id("status").textContent = "已保存为普通照片合集。"; });
    }).catch(function (error) { if (alive(version)) { if (error.code === "PHOTO_EVENTS_STALE") { returnStale(); return; } id("status").textContent = "保存失败：" + (error.message || "请重试"); } });
  }
  function enter(request, current, eventId, navigationFactory, suppressScan) {
    var sameDetail = eventId && state.event === eventId && state.items.length > 0;
    if (state.event !== eventId) {
      state.items = []; state.cursor = null; state.pageCursor = null; state.history = []; state.requestId = null;
      id("assets").replaceChildren(); id("detail-title").textContent = ""; id("save").disabled = true;
      id("more").hidden = id("previous").hidden = id("first").hidden = true;
    }
    stop(); api = request; isCurrent = current; makeNavigation = navigationFactory || makeNavigation; state.active = true; var version = state.version;
    state.event = eventId || null; state.verified = false; id("panel").hidden = false; id("progress").hidden = true;
    if (eventId) {
      id("assets").hidden = true; id("detail-title").hidden = true; id("save").disabled = true;
      id("more").disabled = id("previous").disabled = id("first").disabled = true;
    }
    id("cards").hidden = Boolean(eventId); id("detail").hidden = !eventId;
    if (!eventId) id("continue").disabled = id("older").disabled = true;
    id("status").textContent = "正在读取精彩事件…";
    call("/memories/events", {}, version).then(function (body) {
      if (!body || !alive(version)) return; state.result = body;
      state.verified = !eventId || (body.events || []).some(function (item) { return item.event_id === eventId; });
      if (eventId && !state.verified) {
        state.items = []; state.cursor = null; id("assets").replaceChildren(); id("detail-title").textContent = "";
        id("more").hidden = id("previous").hidden = id("first").hidden = true;
        returnStale(); return;
      }
      if (eventId && sameDetail) {
        var current = (body.events || []).find(function (item) { return item.event_id === eventId; });
        id("detail-title").textContent = detailTitle(current);
        setViewerVerified(true); id("assets").hidden = false; id("detail-title").hidden = false;
        id("more").disabled = id("previous").disabled = id("first").disabled = false;
        id("status").textContent = ""; id("more").hidden = !state.cursor; id("save").disabled = false;
        window.requestAnimationFrame(function () { window.scrollTo(0, state.detailScroll || 0); });
      }
      else if (eventId) {
        state.items = []; state.cursor = null; state.pageCursor = null; state.history = [];
        id("assets").replaceChildren(); id("detail-title").textContent = ""; id("save").disabled = true;
        id("more").hidden = id("previous").hidden = id("first").hidden = true;
        loadPage(null, version, "first");
      }
      else {
        renderCards();
        if (state.restoreScroll) {
          state.restoreScroll = false;
          var restoreEventId = state.restoreEventId; state.restoreEventId = null;
          if ((body.events || []).some(function (event) { return event.event_id === restoreEventId; }))
            window.requestAnimationFrame(function () { if (alive(version) && !state.event) window.scrollTo(0, state.scroll); });
        }
        if (!body.complete && !suppressScan) beginScan(false);
        else {
          id("continue").disabled = id("older").disabled = false;
          if (!body.complete && suppressScan) id("status").textContent = "整理已暂停，点击继续整理。";
        }
      }
    }).catch(function (error) { if (alive(version)) {
      id("continue").hidden = Boolean(eventId); id("more").hidden = true;
      if (!eventId) { id("continue").disabled = false; id("older").hidden = true; }
      id("status").textContent = "读取失败：" + (error.message || "请重试");
    } });
  }
  document.addEventListener("visibilitychange", function () {
    if (document.hidden && state.active) stop();
    else if (!document.hidden && !state.active && isCurrent && isCurrent()) {
      if (state.event) { enter(api, isCurrent, state.event, makeNavigation); return; }
      enter(api, isCurrent, null, makeNavigation, true);
    }
  });
  document.addEventListener("DOMContentLoaded", function () {
    id("continue").addEventListener("click", function () { if (state.active) beginScan(false); });
    id("older").addEventListener("click", function () { if (state.active) beginScan(true); });
    id("more").addEventListener("click", function () { if (state.active && (state.cursor || !state.items.length)) loadPage(state.cursor, state.version, state.cursor ? "next" : "first"); });
    id("previous").addEventListener("click", function () { if (state.active && state.history.length) loadPage(state.history[state.history.length - 1], state.version, "previous"); });
    id("first").addEventListener("click", function () { if (state.active) loadPage(null, state.version, "first"); });
    id("save").addEventListener("click", function () { if (state.active) save(state.version); });
    id("back").addEventListener("click", function () {
      stop(); var url = new URL(window.location.href); url.searchParams.delete("event");
      window.history.pushState({photoEventBack:true}, "", url.pathname + url.search); enter(api, isCurrent, null);
    });
  });
  window.PhotoEventsUI = {enter:enter, stop:stop};
})();
