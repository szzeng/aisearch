/* On-demand photo-event discovery. The host owns routing and authenticated requests. */
(function () {
  "use strict";
  var api, isCurrent, makeNavigation, state = { active:false, version:0, controller:null, timer:null,
    result:null, event:null, items:[], cursor:null, pageCursor:null, history:[], lastDay:null, observer:null, autoRemaining:4, peopleMap:{}, peopleNext:null, peoplePending:false, peopleTimer:null, peopleController:null, loading:false, scroll:0, requestId:null, scanning:false, verified:false, viewer:null };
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
  function pausePeople() {
    if (state.peopleTimer) clearTimeout(state.peopleTimer); state.peopleTimer = null;
    if (state.peopleController) state.peopleController.abort(); state.peopleController = null;
  }
  function stop() {
    pausePeople();
    state.active = false; state.verified = false; state.scanning = false; state.loading = false; state.actionPending = false; state.coverMode = false; state.version += 1;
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
    return title(event) + (location ? " · " + location : "") + " · " + event.count + " 项照片和视频";
  }
  function renderPeople(names, details) {
    var host = id("people");
    if (!names.length) return;
    if (!state.peopleVisible) {
      host.replaceChildren(); host.appendChild(node("span", "photo-event-people__label", "事件中的人物："));
      state.peopleVisible = true; host.hidden = false;
    }
    if (!Array.isArray(details) || !details.length) {
      host.appendChild(node("span", "", names.join("、"))); return;
    }
    details.forEach(function (person) {
      var personId = Number(person.person_id), label = String(person.name || "");
      if (!Number.isSafeInteger(personId) || personId < 1 || !label) return;
      var link = node("a", "photo-event-person");
      var url = new URL("/persons", window.location.href);
      url.searchParams.set("person_id", String(personId));
      var generation = new URL(window.location.href).searchParams.get("mws_generation");
      if (generation) url.searchParams.set("mws_generation", generation);
      link.href = url.pathname + url.search;
      link.setAttribute("aria-label", "查看" + label + "的人物相册");
      var avatar = node("span", "photo-event-person__avatar");
      var fallback = node("span", "photo-event-person__fallback", Array.from(label)[0] || "人");
      if (typeof person.thumbnail_url === "string" && /^\/api\/v1\/faces\/[0-9a-f]{64}\/thumbnail$/.test(person.thumbnail_url)) {
        var image = node("img"); image.alt = ""; image.loading = "lazy"; image.src = person.thumbnail_url;
        fallback.hidden = true;
        image.addEventListener("error", function () { image.hidden = true; fallback.hidden = false; });
        avatar.appendChild(image);
      }
      avatar.appendChild(fallback);
      var text = node("span", "photo-event-person__name", label); text.title = label;
      link.append(avatar, text); host.appendChild(link);
    });
  }
  function addPeople(details) {
    var added = [];
    (Array.isArray(details) ? details : []).forEach(function (person) {
      var key = String(person.person_id || "");
      if (key && !state.peopleMap[key]) { state.peopleMap[key] = person; added.push(person); }
    });
    if (added.length) renderPeople(added.map(function (person) { return person.name; }), added);
  }
  function loadMorePeople(version) {
    if (!alive(version) || !state.event || !state.peoplePending || state.peopleController || state.viewer || state.loading || state.actionPending) return;
    var eventId = state.event, cursor = state.peopleNext, controller = new AbortController();
    state.peopleController = controller;
    id("people-status").hidden = false; id("people-status").textContent = "正在查找事件中的人物…";
    id("people-retry").hidden = true;
    api("/memories/events/" + encodeURIComponent(eventId) + "/people" + (cursor ? "?cursor=" + encodeURIComponent(cursor) : ""),
        {signal:controller.signal}).then(function (response) {
      if (!alive(version) || state.event !== eventId || controller.signal.aborted) return;
      var body = response.body; addPeople(body.people || []); state.peopleNext = body.next_cursor || null; state.peoplePending = Boolean(state.peopleNext);
      if (state.peopleNext) state.peopleTimer = setTimeout(function () { state.peopleTimer = null; loadMorePeople(version); }, 250);
      else { id("people-status").hidden = true; id("people-retry").hidden = true; }
    }).catch(function (error) {
      if (!alive(version) || controller.signal.aborted) return;
      if (error && (error.code === "PHOTO_EVENTS_STALE" || error.code === "PHOTO_EVENTS_CURSOR_STALE")) { state.peoplePending = false; returnStale(); return; }
      id("people-status").hidden = false; id("people-status").textContent = "人物尚未全部查找，请继续。";
      id("people-retry").hidden = false;
    }).finally(function () { if (state.peopleController === controller) state.peopleController = null; });
  }
  function renderProgress() {
    var progress = state.result && state.result.progress, output = id("progress");
    if (!progress) { output.hidden = true; return; }
    var count;
    if (progress.earlier_unknown) {
      count = progress.checked_assets
        ? "自更新后检查 " + progress.checked_assets.toLocaleString("zh-CN") + " 个带时间的资产，其中符合条件的照片和视频 " + progress.eligible_photos.toLocaleString("zh-CN") + " 项（此前数量未记录）。"
        : "此前检查数量未记录。";
    } else {
      count = "已检查 " + progress.checked_assets.toLocaleString("zh-CN") + " 个带时间的资产，其中符合条件的照片和视频 " + progress.eligible_photos.toLocaleString("zh-CN") + " 项。";
    }
    if (state.result.full_history && state.result.complete) {
      output.textContent = count + " 已扫描全部历史（按资料时间）。";
      output.hidden = false; return;
    }
    var position = progress.position_date
      ? (state.result.complete ? "已覆盖至：" : "当前检查位置：") + progress.position_date + "（按资料时间）。"
      : "尚未完成首批检查。";
    output.textContent = count + (state.result.full_history ? " 扫描范围：全部历史。" : " 范围：" + progress.range_start_date + " 至 " + progress.range_end_date + "。") + position;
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
        img.src = "/api/v1/assets/" + encodeURIComponent(event.cover_asset_id || event.preview[0]) + "/thumbnail?verify_original=0";
        var copy = node("span", "memory-card__copy"), titleParts = title(event).split(" · ");
        copy.appendChild(node("strong", "", titleParts[0]));
        if (titleParts.length > 1) copy.appendChild(node("small", "", titleParts.slice(1).join(" · ")));
        var location = locationText(event);
        if (location) { var label = node("small", "photo-event-location", "📍 " + location); label.title = location + "（代表照片地点，仅供参考）"; copy.appendChild(label); }
        copy.appendChild(node("small", "", event.count + " 项照片和视频"));
        var frame = node("span", "media-thumbnail-frame");
        var placeholder = node("span", "media-thumbnail-placeholder photo-event-cover-placeholder", "缩略图不可用");
        placeholder.hidden = true;
        img.addEventListener("error", function () { img.hidden = true; placeholder.hidden = false; });
        frame.append(img, placeholder); button.append(frame, copy);
        button.addEventListener("click", function () { state.scroll = window.scrollY || 0; state.restoreScroll = true; state.restoreEventId = event.event_id; openDetail(event.event_id); });
        card.appendChild(button); grid.appendChild(card);
      });
      section.appendChild(grid); list.appendChild(section);
    });
    id("continue").hidden = state.result.complete;
    id("older").hidden = !state.result.complete || !state.result.can_scan_older;
    id("status").textContent = state.result.complete
      ? (state.result.full_history ? (events.length ? "已整理全部历史。" : "全部历史没有发现候选事件。") : (events.length ? "已整理当前范围。" : "当前范围没有发现候选事件。"))
      : "已检查部分照片和视频，继续整理可以发现更多事件。";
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
    pausePeople();
    if (state.controller) state.controller.abort();
    if (state.timer) { clearTimeout(state.timer); state.timer = null; }
    var currentEvent = state.event;
    state.detailScroll = window.scrollY || 0;
    var navigation = makeNavigation ? makeNavigation(function () { return state.items; },
      function () { return viewerValid(currentEvent); }) : null;
    var viewerState = {handle:null, navigation:navigation, assetId:String(asset.asset_id)};
    state.viewer = viewerState;
    viewerState.handle = window.AIPhotoInfo.open(String(asset.asset_id), {mediaType:asset.media_type || "photo", title:"精彩事件照片和视频", alt:"精彩事件照片和视频", navigation:navigation || undefined,
      onAssetChange:function (assetId, viewer) { viewerState.assetId = String(assetId); if (navigation) navigation.changed(assetId, viewer); },
      onOpenFullDetails:function (assetId) { if (viewerValid(currentEvent)) return window.AIPhotoInfo.navigateToDetails(assetId, "home"); },
      returnFocus:function (assetId) { if (!viewerValid(currentEvent)) return null; var tile = id("assets").querySelector('[data-asset-id="' + String(assetId) + '"]'); return tile && tile.querySelector("button"); },
      onClose:function () { if (state.viewer === viewerState) state.viewer = null; if (state.peoplePending && viewerValid(currentEvent)) loadMorePeople(state.version); }
    });
  }
  function updateCoverMode() {
    id("cover").textContent = state.coverMode ? "取消选择" : "设置封面";
    id("cover").setAttribute("aria-pressed", state.coverMode ? "true" : "false");
  }
  function mutationPending(pending) {
    if (pending) pausePeople();
    state.actionPending = pending;
    if (!pending && state.peoplePending) loadMorePeople(state.version);
    id("save").disabled = id("cover").disabled = id("delete").disabled = pending || !state.verified;
    id("more").disabled = id("previous").disabled = id("first").disabled = pending || !state.verified;
  }
  function setCover(asset) {
    if (!state.active || !state.verified || state.loading || state.actionPending ||
        !state.items.some(function (item) { return String(item.asset_id) === String(asset.asset_id); })) return;
    var version = state.version, eventId = state.event;
    mutationPending(true); id("status").textContent = "正在设置封面…";
    call("/memories/events/" + encodeURIComponent(eventId) + "/cover?asset_id=" + encodeURIComponent(asset.asset_id),
      {method:"PUT"}, version).then(function (body) {
      if (!body || !alive(version) || state.event !== eventId) return;
      state.coverMode = false; updateCoverMode();
      if (state.detailEvent) state.detailEvent.cover_asset_id = body.cover_asset_id;
      id("status").textContent = "封面已设置。";
    }).catch(function (error) { if (alive(version)) {
      if (error.code === "PHOTO_EVENTS_STALE") { returnStale(); return; }
      id("status").textContent = "设置封面失败：" + (error.message || "请重试");
    } }).finally(function () { if (alive(version)) mutationPending(false); });
  }
  function removeEvent() {
    if (!state.active || !state.verified || state.loading || state.actionPending || !window.AIPhotoInfo) return;
    var version = state.version, eventId = state.event;
    mutationPending(true);
    window.AIPhotoInfo.actionDialog({kind:"confirm", title:"移除精彩事件",
      message:"仅从本次列表中移除；重新整理或重启后可能再次出现。照片和已保存的合集不会删除。", confirmLabel:"移除"})
      .then(function (confirmed) {
        if (!confirmed || !alive(version) || state.event !== eventId) return;
        return call("/memories/events/" + encodeURIComponent(eventId), {method:"DELETE"}, version)
          .then(function (body) { if (body && alive(version)) returnStale(); });
      }).catch(function (error) { if (alive(version)) {
        if (error.code === "PHOTO_EVENTS_STALE") { returnStale(); return; }
        id("status").textContent = "移除失败：" + (error.message || "请重试");
      } }).finally(function () { if (alive(version)) mutationPending(false); });
  }
  function renderAssets(assets) {
    assets.forEach(function (asset) {
      var day = asset.display_time && asset.display_time.value && asset.display_time.value.slice(0, 10);
      if (day && day !== state.lastDay) {
        id("assets").appendChild(node("h3", "photo-event-day", day)); state.lastDay = day;
      }
      state.items.push(asset);
      id("assets").appendChild(window.PhotoMemoriesUI.tile(asset, function (item) {
        if (state.coverMode) setCover(item); else if (!state.actionPending) openViewer(item);
      }, {hideLocation:true}));
    });
    id("more").hidden = !state.cursor;
  }
  function loadPage(pageCursor, version, direction) {
    if (!alive(version) || state.loading || state.actionPending || !state.verified) return;
    pausePeople(); state.loading = true; id("more").disabled = id("previous").disabled = id("first").disabled = true;
    var path = "/memories/events/" + encodeURIComponent(state.event) + "/assets";
    var params = [], wantsPeople = !state.peopleLoaded;
    if (pageCursor) params.push("cursor=" + encodeURIComponent(pageCursor));
    if (params.length) path += "?" + params.join("&");
    call(path, {}, version).then(function (body) {
      if (!body || !alive(version)) return;
      if (direction === "next" && !(body.assets || []).length && !body.next_cursor) {
        state.cursor = null; id("more").hidden = true; id("status").textContent = "已浏览全部照片和视频。"; return;
      }
      var replace = direction !== "next" || state.items.length >= 400;
      if (direction === "next" && replace) { state.history.push(state.pageCursor); if (state.history.length > 50) state.history.shift(); }
      else if (direction === "previous") state.history.pop();
      else if (direction === "first") state.history = [];
      state.verified = true; setViewerVerified(true);
      if (replace) { state.pageCursor = pageCursor; state.items = []; state.lastDay = null; id("assets").replaceChildren(); }
      id("save").disabled = id("cover").disabled = id("delete").disabled = false;
      if (!Object.prototype.hasOwnProperty.call(body.event, "location_summary") && state.detailEvent &&
          state.detailEvent.event_id === body.event.event_id && Object.prototype.hasOwnProperty.call(state.detailEvent, "location_summary"))
        body.event.location_summary = state.detailEvent.location_summary;
      state.detailEvent = body.event;
      state.cursor = body.next_cursor; id("detail-title").textContent = detailTitle(body.event); id("detail-title").hidden = false;
      if (wantsPeople) {
        state.peopleLoaded = true;
        state.peopleMap = {}; state.peopleNext = null; state.peoplePending = true;
      }
      id("assets").hidden = false; renderAssets(body.assets || []);
      id("previous").hidden = !state.history.length; id("first").hidden = state.pageCursor === null;
      id("more").textContent = state.items.length >= 400 ? "继续浏览更早内容" : "加载更多";
      id("status").textContent = state.coverMode ? "请选择照片或视频作为封面。" :
        (state.cursor && !(body.assets || []).length ? "已检查部分照片，请继续加载下一页。" : "");
    }).catch(function (error) { if (alive(version)) {
      if (error.code === "PHOTO_EVENTS_STALE") { state.verified = false; setViewerVerified(false); returnStale(); return; }
      id("more").hidden = false; id("status").textContent = "照片和视频读取失败：" + (error.message || "请重试");
    } })
      .finally(function () { if (alive(version)) { state.loading = false; id("more").disabled = id("previous").disabled = id("first").disabled = !state.verified;
        if (state.peoplePending) loadMorePeople(version);
        if (state.observer && state.cursor && state.items.length < 400 && state.autoRemaining > 0) { state.observer.unobserve(id("more")); state.observer.observe(id("more")); }
      } });
  }
  function save(version) {
    var event = state.detailEvent && state.detailEvent.event_id === state.event ? state.detailEvent : null;
    if (!event || !state.verified || state.loading || state.actionPending || !window.AIPhotoInfo) return;
    if (event.count > 5000) { id("status").textContent = "事件超过 5000 张，暂不支持一次保存。"; return; }
    var eventId = state.event;
    mutationPending(true);
    window.AIPhotoInfo.actionDialog({kind:"text", title:"保存为照片合集", label:"合集名称", value:collectionName(event),
      message:"将保存事件中的全部 " + event.count + " 项照片和视频。"}).then(function (name) {
      if (!name || !alive(version) || state.event !== eventId) return;
      if (!state.requestId || state.requestName !== name) { state.requestId = window.crypto.randomUUID(); state.requestName = name; }
      return call("/memories/events/" + encodeURIComponent(eventId) + "/save", {method:"POST", body:{name:name, create_request_id:state.requestId}}, version)
        .then(function (body) { if (body && alive(version)) id("status").textContent = "已保存为普通照片合集。"; });
    }).catch(function (error) { if (alive(version)) { if (error.code === "PHOTO_EVENTS_STALE") { returnStale(); return; } id("status").textContent = "保存失败：" + (error.message || "请重试"); } })
      .finally(function () { if (alive(version)) mutationPending(false); });
  }
  function enter(request, current, eventId, navigationFactory, suppressScan) {
    var sameDetail = eventId && state.event === eventId && state.items.length > 0;
    if (state.event !== eventId) {
      state.items = []; state.cursor = null; state.pageCursor = null; state.history = []; state.requestId = null; state.peopleLoaded = false; state.detailEvent = null;
      state.peopleVisible = false; state.peopleMap = {}; state.peopleNext = null; state.peoplePending = false; id("people-status").hidden = id("people-retry").hidden = true; state.autoRemaining = 4; state.lastDay = null; id("people").replaceChildren(); id("people").hidden = true;
      id("assets").replaceChildren(); id("detail-title").textContent = ""; id("save").disabled = true;
      id("more").hidden = id("previous").hidden = id("first").hidden = true;
    }
    stop(); api = request; isCurrent = current; makeNavigation = navigationFactory || makeNavigation; state.active = true; var version = state.version;
    state.event = eventId || null; state.verified = false; updateCoverMode(); id("panel").hidden = false; id("progress").hidden = true;
    if (eventId) {
      id("assets").hidden = true; id("detail-title").hidden = true; id("people").hidden = true;
      id("save").disabled = id("cover").disabled = id("delete").disabled = true;
      id("more").disabled = id("previous").disabled = id("first").disabled = true;
    }
    id("cards").hidden = Boolean(eventId); id("detail").hidden = !eventId;
    if (!eventId) id("continue").disabled = id("older").disabled = true;
    id("status").textContent = "正在读取精彩事件…";
    call("/memories/events" + (eventId ? "?verify=true" : ""), {}, version).then(function (body) {
      if (!body || !alive(version)) return; state.result = body;
      state.verified = !eventId || (body.events || []).some(function (item) { return item.event_id === eventId; });
      if (eventId && !state.verified) {
        state.items = []; state.cursor = null; id("assets").replaceChildren(); id("detail-title").textContent = "";
        id("more").hidden = id("previous").hidden = id("first").hidden = true;
        returnStale(); return;
      }
      if (eventId && sameDetail) {
        var current = state.detailEvent || (body.events || []).find(function (item) { return item.event_id === eventId; });
        id("detail-title").textContent = detailTitle(current);
        setViewerVerified(true); id("assets").hidden = false; id("detail-title").hidden = false;
        id("people").hidden = !state.peopleVisible; if (state.peoplePending) loadMorePeople(version);
        id("more").disabled = id("previous").disabled = id("first").disabled = false;
        id("status").textContent = ""; id("more").hidden = !state.cursor; id("save").disabled = id("cover").disabled = id("delete").disabled = false;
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
    if (typeof IntersectionObserver === "function") {
      state.observer = new IntersectionObserver(function (entries) {
        if (entries.some(function (entry) { return entry.isIntersecting; }) && state.active && state.event &&
            state.verified && !state.loading && !state.actionPending && state.cursor && state.items.length < 400 && state.autoRemaining > 0) {
          state.autoRemaining -= 1; loadPage(state.cursor, state.version, "next");
        }
      }, {rootMargin:"500px"});
      state.observer.observe(id("more"));
    }
    id("people-retry").addEventListener("click", function () { if (state.active) loadMorePeople(state.version); });
    id("continue").addEventListener("click", function () { if (state.active) beginScan(false); });
    id("older").addEventListener("click", function () { if (state.active) beginScan(true); });
    id("more").addEventListener("click", function () { if (state.active && (state.cursor || !state.items.length)) { state.autoRemaining = 4; loadPage(state.cursor, state.version, state.cursor ? "next" : "first"); } });
    id("previous").addEventListener("click", function () { if (state.active && state.history.length) loadPage(state.history[state.history.length - 1], state.version, "previous"); });
    id("first").addEventListener("click", function () { if (state.active) loadPage(null, state.version, "first"); });
    id("save").addEventListener("click", function () { if (state.active && !state.actionPending) save(state.version); });
    id("cover").addEventListener("click", function () {
      if (!state.active || !state.verified || state.loading || state.actionPending) return;
      state.coverMode = !state.coverMode; updateCoverMode();
      id("status").textContent = state.coverMode ? "请选择照片或视频作为封面。" : "";
    });
    id("delete").addEventListener("click", removeEvent);
    id("back").addEventListener("click", function () {
      stop(); var url = new URL(window.location.href); url.searchParams.delete("event");
      window.history.pushState({photoEventBack:true}, "", url.pathname + url.search); enter(api, isCurrent, null);
    });
  });
  window.PhotoEventsUI = {enter:enter, stop:stop};
})();
