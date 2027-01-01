/* On-demand photo-event discovery. The host owns routing and authenticated requests. */
(function () {
  "use strict";
  var api, isCurrent, makeNavigation, state = { active:false, version:0, controller:null, timer:null,
    result:null, event:null, items:[], cursor:null, pageCursor:null, history:[], lastDay:null, observer:null, autoRemaining:4, peopleMap:{}, peopleNext:null, peoplePending:false, ignoredOpen:false, ignoredCursor:null, ignoredBusy:false, ignoredEvent:null, ignoredAssetCursor:null, ignoredItems:[], timelineMount:null, timelineKey:null, peopleTimer:null, peopleController:null, loading:false, scroll:0, requestId:null, scanning:false, scanEpoch:0, scanPaused:false, olderPending:false, verified:false, viewer:null };
  var pauseChain = Promise.resolve(), eventThemePanel = null;
  function id(name) { return document.getElementById("photo-events-" + name); }
  function syncRebuildButton() {
    var busy = state.scanning || state.rebuildPending;
    id("rebuild").disabled = Boolean(busy);
    id("rebuild").textContent = busy ? "正在整理" : "重新整理全部";
  }
  function node(tag, cls, text) { var el = document.createElement(tag); if (cls) el.className = cls; if (text != null) el.textContent = text; return el; }
  function alive(version) { return state.active && version === state.version && isCurrent() && !document.hidden; }
  function scanMessage(message) {
    var previous = state.result && state.result.updating && state.result.has_saved_result;
    return message + (previous ? " 上次结果仅供参考。" : "") + (state.restoreNotice ? " " + state.restoreNotice : "");
  }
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
    if (eventThemePanel) eventThemePanel.reset();
    if (state.scanning) stopScan(false);
    if (state.timelineMount && state.timelineMount.suspend) state.timelineMount.suspend();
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
  function readEventView(path, version, retries, guard) {
    function valid() { return alive(version) && (!guard || guard()); }
    if (!valid()) return Promise.resolve(null);
    return call(path, {}, version).catch(function (error) {
      if (!valid()) return null;
      if (!error || error.code !== "PHOTO_EVENTS_BUSY" || retries <= 0) throw error;
      return new Promise(function (resolve) { setTimeout(resolve, 500); }).then(function () {
        return valid() ? readEventView(path, version, retries - 1, guard) : null;
      });
    });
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
  function showEventTitle(event) {
    id("detail-title").textContent = event ? detailTitle(event) : "";
    var count = event && event.count;
    id("save").textContent = "保存整个事件" + (Number.isSafeInteger(count) && count >= 0
      ? "（" + count + " 项" + (count > 5000 ? "，超过 5000 项上限" : "") + "）" : "");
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
        ? "自更新后检查 " + progress.checked_assets.toLocaleString("zh-CN") + " 项有时间记录的内容，其中符合条件的照片和视频 " + progress.eligible_photos.toLocaleString("zh-CN") + " 项（此前数量未记录）。"
        : "此前检查数量未记录。";
    } else {
      count = "已检查 " + progress.checked_assets.toLocaleString("zh-CN") + " 项有时间记录的内容，其中符合条件的照片和视频 " + progress.eligible_photos.toLocaleString("zh-CN") + " 项。";
    }
    if (state.result.requires_rebuild) {
      output.hidden = !state.result.has_saved_result;
      output.textContent = output.hidden ? "" : "上次整理：" + count;
      return;
    }
    if (state.result.updating && state.result.simple_mode) {
      var current = state.result.update_progress || {}, currentText = "正在准备整理。";
      if (current.phase === "scan") currentText = "当前日期已检查 " + Number(current.checked || 0).toLocaleString("zh-CN") + " 项。";
      else if (current.phase === "replay") currentText = "正在整理已检查的 " + Number(current.checked || 0).toLocaleString("zh-CN") + " 项。";
      output.textContent = currentText + (state.result.has_saved_result ? " 上次整理：" + count : "");
      output.hidden = false; return;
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
    var list = id("list"), previousFold = list.querySelector("details[data-event-suppressed]");
    var previousFocus = document.activeElement;
    var focusKey = previousFocus && previousFocus.getAttribute ? previousFocus.getAttribute("data-suppressed-focus") : null;
    var expanded = previousFold ? previousFold.open : Boolean(state.suppressedExpanded);
    state.suppressedExpanded = expanded; list.replaceChildren();
    var focusTarget = null, events = state.result.events || [];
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
        button.disabled = Boolean(state.result.updating);
        button.setAttribute("aria-label", detailTitle(event));
        if (state.restoreSuppressedId === event.event_id) focusTarget = button;
        var img = node("img", "thumbnail"); img.alt = ""; img.loading = "lazy";
        img.src = "/api/v1/assets/" + encodeURIComponent(event.cover_asset_id || event.preview[0]) + "/thumbnail?verify_original=0";
        var copy = node("span", "memory-card__copy"), titleParts = title(event).split(" · ");
        copy.appendChild(node("strong", "", titleParts[0]));
        if (titleParts.length > 1) copy.appendChild(node("small", "", titleParts.slice(1).join(" · ")));
        var location = locationText(event);
        if (location) { var label = node("small", "photo-event-location", "📍 " + location); label.title = location + "（代表照片地点，仅供参考）"; copy.appendChild(label); }
        copy.appendChild(node("small", "", event.count + " 项照片和视频" + (state.result.updating && state.result.has_saved_result ? "（上次结果）" : "")));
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
    var suppressed = state.result.suppressed_events || [];
    if (suppressed.length) {
      var fold = node("details", "photo-event-section");
      fold.setAttribute("data-event-suppressed", ""); fold.open = expanded;
      fold.addEventListener("toggle", function () { state.suppressedExpanded = fold.open; });
      var summary = node("summary", "photo-event-section__title", "已过滤的日常候选（" + suppressed.length + "）");
      summary.setAttribute("data-suppressed-focus", "summary");
      if (focusKey === "summary") focusTarget = summary;
      fold.appendChild(summary);
      var hiddenGrid = node("div", "memories-grid"), restoreButtons = [];
      var reasonText = {gps_insufficient:"GPS 信息不足", gps_dispersed:"拍摄位置较分散", frequent_place:"常去地点的日常拍摄", routine_route:"重复路线上的日常拍摄", low_daily_quality:"每日活动证据不足", repeated_daily_activity:"多日日常拍摄"};
      suppressed.forEach(function (event) {
        var card = node("article", "memory-card card-tile");
        var open = node("button", "memory-card__open"); open.type = "button";
        open.disabled = Boolean(state.result.updating); open.setAttribute("aria-label", "查看候选 " + title(event));
        open.addEventListener("click", function () { openSuppressed(event, false); });
        if (state.restoreSuppressedId === event.event_id) focusTarget = open;
        var image = node("img", "thumbnail"); image.alt = ""; image.loading = "lazy";
        image.src = "/api/v1/assets/" + encodeURIComponent(event.preview[0]) + "/thumbnail?verify_original=0";
        var copy = node("div", "memory-card__copy");
        copy.appendChild(node("strong", "", title(event)));
        copy.appendChild(node("small", "", event.count + " 项照片和视频" + (state.result.updating && state.result.has_saved_result ? "（上次结果）" : "") + " · " + (reasonText[event.suppression_reason] || "自动过滤候选")));
        var restore = node("button", "", "恢复为精彩事件"); restore.type = "button"; restore.disabled = Boolean(state.result.updating); restoreButtons.push(restore);
        var restoreFocus = "restore:" + event.event_id;
        restore.setAttribute("data-suppressed-focus", restoreFocus);
        if (focusKey === restoreFocus) focusTarget = restore;
        restore.addEventListener("click", function () {
          if (restore.disabled || state.actionPending) return;
          var resumeScan = state.scanning;
          if (resumeScan) {
            stopScan(false); state.scanning = true; syncRebuildButton();
            id("continue").hidden = false; id("continue").textContent = "停止整理";
          }
          state.actionPending = true; restoreButtons.forEach(function (button) { button.disabled = true; });
          var version = state.version, committed = false;
          function restoreAttempt(retries) {
            if (!alive(version) || !state.actionPending) return Promise.resolve(null);
            return call("/memories/events/suppressed/" + encodeURIComponent(event.event_id) + "/restore", {method:"POST"}, version)
              .catch(function (error) {
                if (!alive(version) || !state.actionPending || !error || error.code !== "PHOTO_EVENTS_BUSY" || retries <= 0) throw error;
                id("status").textContent = "正在等待整理停止…";
                return new Promise(function (resolve) { state.timer = setTimeout(function () { state.timer = null; resolve(); }, 500); })
                  .then(function () { return restoreAttempt(retries - 1); });
              });
          }
          restoreAttempt(6).then(function (body) {
              if (!body || !alive(version)) return null;
              committed = true; return readEventView("/memories/events", version, 6, function () { return state.actionPending; });
            }).then(function (body) { if (body && alive(version)) { state.restoreNotice = null; state.result = body; renderCards(); } })
            .catch(function (error) {
              if (!alive(version)) return;
              if (!committed && error && error.code === "PHOTO_EVENTS_STALE") {
                id("status").textContent = "候选已变化，正在刷新列表…";
                return readEventView("/memories/events", version, 6, function () { return state.actionPending; })
                  .then(function (body) {
                    if (body && alive(version)) { state.restoreNotice = "候选已变化，列表已刷新。"; state.result = body; renderCards(); }
                  }).catch(function () { if (alive(version)) { state.restoreNotice = "候选已变化，刷新失败，请重新进入精彩事件。"; id("status").textContent = state.restoreNotice; } });
              }
              state.restoreNotice = committed ? "已恢复，但列表刷新失败，请重新进入精彩事件。" : "恢复失败：" + (error.message || "请重试");
              id("status").textContent = state.restoreNotice;
            })
            .finally(function () {
              if (!alive(version)) return;
              state.actionPending = false; restoreButtons.forEach(function (button) { button.disabled = false; });
              id("continue").disabled = id("older").disabled = false;
              if (resumeScan && state.scanning && !state.scanPaused) {
                state.scanning = false; syncRebuildButton();
                if (state.result && state.result.complete && !state.result.can_scan_older) {
                  id("continue").hidden = true; id("continue").textContent = "继续整理";
                } else beginScan(Boolean(state.result && state.result.complete), true);
              }
            });
        });
        open.append(image, copy); card.append(open, restore); hiddenGrid.appendChild(card);
      });
      fold.appendChild(hiddenGrid); list.appendChild(fold);
      if (!focusTarget && state.restoreSuppressedId) focusTarget = summary;
    }
    if (state.restoreSuppressedId) {
      if (!focusTarget) focusTarget = id("ignored-toggle");
      state.restoreSuppressedId = null;
    }
    if (focusTarget && focusTarget.focus) focusTarget.focus({preventScroll:true});
    id("continue").hidden = Boolean(state.result.requires_rebuild) || (state.result.complete && !state.scanning);
    id("older").hidden = Boolean(state.result.requires_rebuild) || !state.result.complete || !state.result.can_scan_older;
    id("status").textContent = state.result.complete
      ? (state.result.full_history ? (events.length ? "已整理全部历史。" : "已检查全部历史，暂未发现精彩事件。") : (events.length ? "已整理当前范围。" : "当前范围暂未发现精彩事件。"))
      : "正在整理日常拍摄模式，当前事件为临时候选。";
    if (state.result.complete && suppressed.length) id("status").textContent += " 已过滤部分日常拍摄和低可信度候选。";
    if (state.result.updating) id("status").textContent = state.result.has_saved_result
      ? "事件正在更新，显示的是上次结果；更新完成后可打开。"
      : "正在整理精彩事件，完成后可查看。";
    if (state.result.home_base_pending) id("status").textContent = "正在根据常住地重新整理精彩事件。";
    if (state.scanPaused && !state.scanning) id("status").textContent = scanMessage("整理已停止，已保存的进度会保留。");
    if (state.result.requires_rebuild || state.result.home_base_requires_rebuild) {
      var reason = state.result.home_base_requires_rebuild
        ? "常住地设置已保存。请点“重新整理全部”让设置生效。"
        : "请点“重新整理全部”更新精彩事件。";
      id("status").textContent = reason + (state.result.has_saved_result ? "上次结果仅供参考。" : "");
    }
    if (state.restoreNotice) id("status").textContent += " " + state.restoreNotice;
  }

  function stopScan(showStatus) {
    state.scanPaused = Boolean(showStatus); state.scanning = false; state.scanEpoch += 1; syncRebuildButton();
    if (state.timer) clearTimeout(state.timer); state.timer = null;
    if (state.controller) state.controller.abort(); state.controller = null;
    id("continue").textContent = "继续整理"; id("continue").disabled = false;
    id("older").disabled = false;
    if (showStatus) id("status").textContent = scanMessage("整理已停止，已保存的进度会保留。");
    if (showStatus) setPause(true, 6).catch(function () { if (state.active) id("status").textContent = "停止状态保存失败，请重试。"; });
  }
  function setPause(paused, retries) {
    if (!state.result || !state.result.simple_mode) return Promise.resolve();
    function attempt(left) {
      return api("/memories/events/pause?paused=" + (paused ? "true" : "false"), {method:"POST"})
        .catch(function (error) {
          if (!error || error.code !== "PHOTO_EVENTS_BUSY" || left <= 0) throw error;
          return new Promise(function (resolve) { setTimeout(resolve, 500); }).then(function () { return attempt(left - 1); });
        });
    }
    pauseChain = pauseChain.catch(function () {}).then(function () { return attempt(retries); });
    return pauseChain;
  }
  function scan(older, remaining, version, epoch, continuous, lastProgress, stalled, busyRetries) {
    if (!alive(version) || !state.scanning || epoch !== state.scanEpoch || state.ignoredOpen) return;
    id("continue").hidden = false; id("continue").disabled = false; id("continue").textContent = "停止整理";
    id("older").disabled = true;
    var scheduled = false;
    id("status").textContent = scanMessage("正在整理精彩事件…");
    call("/memories/events/scan" + (older ? "?older=true" : ""), {method:"POST"}, version).then(function (body) {
      if (!body || !alive(version) || !state.scanning || epoch !== state.scanEpoch || state.ignoredOpen) return;
      state.result = body; if (older) state.olderPending = false; renderCards();
      if (body.requires_rebuild) return;
      var progress = JSON.stringify([body.progress || null, body.fallback || false]);
      var unchanged = body.paused_reason && progress === lastProgress ? stalled + 1 : 0;
      if (body.paused_reason && (!continuous || unchanged >= 3)) {
        state.scanPaused = true;
        id("status").textContent = "本批整理超时，已保存先前进度，请点击继续整理。"; return;
      }
      if (!body.complete && (continuous || remaining > 1)) {
        scheduled = true; id("status").textContent = scanMessage("正在整理精彩事件…");
        state.timer = setTimeout(function () {
          state.timer = null; scan(false, remaining - 1, version, epoch, continuous, progress, unchanged, 0);
        }, 500);
      } else if (body.complete && body.can_scan_older && continuous) {
        scheduled = true; state.olderPending = true;
        state.olderStart = body.range_start || (body.progress && body.progress.range_start_date);
        id("status").textContent = scanMessage("正在整理更早的照片和视频…");
        state.timer = setTimeout(function () {
          state.timer = null; scan(true, 4, version, epoch, true, progress, unchanged, 0);
        }, 500);
      }
    }).catch(function (error) { if (alive(version) && state.scanning && epoch === state.scanEpoch) {
      if (error && error.code === "PHOTO_EVENTS_BUSY" && busyRetries < 6) {
        scheduled = true; id("status").textContent = "正在等待上一次整理停止…";
        state.timer = setTimeout(function () {
          state.timer = null; scan(older, remaining, version, epoch, continuous, lastProgress, stalled, busyRetries + 1);
        }, 500);
        return;
      }
      state.scanPaused = true;
      if (error.status === 409) {
        id("progress").hidden = true; id("list").replaceChildren(); state.result = null;
        id("continue").hidden = id("older").hidden = true;
        enter(api, isCurrent, null, makeNavigation, true); return;
      }
      id("status").textContent = "整理已暂停：" + (error.message || "请重试");
    } })
      .finally(function () { if (alive(version) && epoch === state.scanEpoch && !scheduled) {
        state.scanning = false; syncRebuildButton(); id("continue").textContent = "继续整理";
        id("continue").hidden = Boolean(state.result && (state.result.complete || state.result.requires_rebuild));
        id("continue").disabled = id("older").disabled = false;
      } });
  }
  function beginScan(older, continuous) {
    if (!state.active || state.scanning || state.ignoredOpen || state.actionPending || state.rebuildPending) return;
    var resumeOlder = !older && state.olderPending;
    if (older) { state.olderPending = true; state.olderStart = state.result && (state.result.range_start || (state.result.progress && state.result.progress.range_start_date)); }
    state.scanPaused = false; state.scanning = true; state.scanEpoch += 1; syncRebuildButton();
    var version = state.version, epoch = state.scanEpoch;
    if (!resumeOlder) {
      setPause(false, 6).then(function () {
        if (alive(version) && state.scanning && epoch === state.scanEpoch)
          scan(older, 4, version, epoch, Boolean(continuous), null, 0, 0);
      }).catch(function (error) {
        if (!alive(version) || !state.scanning || epoch !== state.scanEpoch) return;
        state.scanning = false; state.scanPaused = true; syncRebuildButton();
        id("status").textContent = "无法继续整理：" + (error.message || "请重试");
      });
      return;
    }
    id("continue").hidden = false; id("continue").disabled = false; id("continue").textContent = "停止整理";
    id("older").disabled = true; id("status").textContent = "正在读取整理进度…";
    readEventView("/memories/events", version, 6, function () {
      return state.scanning && state.scanEpoch === epoch;
    }).then(function (body) {
      if (!body || !alive(version) || !state.scanning || epoch !== state.scanEpoch) return;
      state.result = body;
      var currentRange = body.range_start || (body.progress && body.progress.range_start_date);
      if (body.complete && !body.can_scan_older) {
        state.olderPending = false; state.scanning = false; syncRebuildButton(); renderCards();
        id("continue").textContent = "继续整理"; id("continue").disabled = id("older").disabled = false;
        return;
      }
      var needsOlder = body.complete && body.can_scan_older;
      if (needsOlder && state.olderStart && currentRange !== state.olderStart) state.olderStart = currentRange;
      if (!needsOlder) state.olderPending = false;
      scan(needsOlder, 4, version, epoch, Boolean(continuous), null, 0, 0);
    }).catch(function (error) {
      if (!alive(version) || !state.scanning || epoch !== state.scanEpoch) return;
      state.scanning = false; state.scanPaused = true; syncRebuildButton(); id("continue").textContent = "继续整理";
      id("continue").disabled = id("older").disabled = false;
      id("status").textContent = "整理已暂停：" + (error.message || "请重试");
    });
  }
  function returnStale() {
    state.restoreScroll = false;
    var url = new URL(window.location.href); url.searchParams.delete("event");
    window.history.replaceState({photoEventBack:true}, "", url.pathname + url.search);
    enter(api, isCurrent, null, makeNavigation, true);
  }
  function openDetail(eventId) {
    if (state.actionPending) return;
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
    if (pending && eventThemePanel) eventThemePanel.reset();
    if (pending) pausePeople();
    state.actionPending = pending;
    if (!pending && state.peoplePending) loadMorePeople(state.version);
    if (!pending && eventThemePanel && state.active && state.verified && state.event) {
      var eventId = state.event;
      eventThemePanel.start(api, "/memories/events/" + encodeURIComponent(eventId) + "/themes", function () {
        return viewerValid(eventId) && !state.actionPending;
      }, makeNavigation);
    }
    id("save").disabled = id("cover").disabled = id("delete").disabled = pending || !state.verified;
    id("more").disabled = id("previous").disabled = id("first").disabled = pending || !state.verified;
  }
  function setCover(asset) {
    if (!state.active || !state.verified || state.loading || state.actionPending ||
        (!state.timelineMount && !state.items.some(function (item) { return String(item.asset_id) === String(asset.asset_id); }))) return;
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
  function openSuppressed(event, fromHistory) {
    if (!state.active || state.actionPending || (state.result && state.result.updating)) return;
    if (state.scanning) stopScan(false);
    if (!fromHistory) { var url = new URL(window.location.href); url.searchParams.set("suppressed_event", event.event_id);
      window.history.pushState({photoEventSuppressed:true}, "", url.pathname + url.search + url.hash); }
    if (state.controller) state.controller.abort(); state.controller = null;
    state.version += 1; state.suppressedEvent = event; state.suppressedCursor = null; state.suppressedPage = null; state.suppressedHistory = [];
    state.suppressedItems = []; state.suppressedBusy = false;
    id("cards").hidden = true; id("suppressed-detail").hidden = false;
    id("suppressed-title").textContent = detailTitle(event);
    id("suppressed-assets").replaceChildren(); id("suppressed-more").hidden = true;
    id("suppressed-restore").disabled = true; id("suppressed-first").hidden = id("suppressed-previous").hidden = true;
    if (id("suppressed-back").focus) id("suppressed-back").focus({preventScroll:true});
    loadSuppressed(null, state.version);
  }
  function loadSuppressed(cursor, version, direction) {
    if (!alive(version) || !state.suppressedEvent || state.suppressedBusy) return;
    var event = state.suppressedEvent;
    state.suppressedBusy = true; id("suppressed-more").disabled = true;
    id("suppressed-status").textContent = "正在读取照片和视频…";
    var path = "/memories/events/suppressed/" + encodeURIComponent(event.event_id) + "/assets";
    if (cursor) path += "?cursor=" + encodeURIComponent(cursor);
    readEventView(path, version, 6).then(function (body) {
      if (!body || !alive(version) || state.suppressedEvent !== event) return;
      var replace = direction === "previous" || direction === "first" || state.suppressedItems.length >= 400;
      if (replace) {
        if (direction === "previous") state.suppressedHistory.pop();
        else if (direction === "first") state.suppressedHistory = [];
        else { state.suppressedHistory.push(state.suppressedPage); if (state.suppressedHistory.length > 50) state.suppressedHistory.shift(); }
        state.suppressedPage = cursor; state.suppressedItems = []; id("suppressed-assets").replaceChildren();
      }
      (body.assets || []).forEach(function (asset) {
        state.suppressedItems.push(asset);
        id("suppressed-assets").appendChild(window.PhotoMemoriesUI.tile(asset, function (item) {
          if (!window.AIPhotoInfo || !state.active || state.suppressedEvent !== event) return;
          var navigation = makeNavigation ? makeNavigation(function () { return state.suppressedItems; },
            function () { return state.active && state.suppressedEvent === event && isCurrent() && !document.hidden; }) : null;
          window.AIPhotoInfo.open(String(item.asset_id), {mediaType:item.media_type || "photo", title:"候选照片和视频", alt:"候选照片和视频", navigation:navigation || undefined,
            onAssetChange:function (assetId, viewer) { if (navigation) navigation.changed(assetId, viewer); }});
        }, {hideLocation:true}));
      });
      state.suppressedCursor = body.next_cursor || null;
      id("suppressed-more").hidden = !state.suppressedCursor;
      id("suppressed-first").hidden = state.suppressedPage === null;
      id("suppressed-previous").hidden = !state.suppressedHistory.length;
      id("suppressed-restore").disabled = false;
      id("suppressed-status").textContent = state.suppressedItems.length ? "" : "当前范围没有可用的照片或视频。";
    }).catch(function (error) {
      if (!alive(version) || state.suppressedEvent !== event) return;
      id("suppressed-restore").disabled = true;
      id("suppressed-status").textContent = (error.code === "PHOTO_EVENTS_STALE" || error.code === "PHOTO_EVENTS_CURSOR_STALE")
        ? "候选或分页已变化，请返回列表刷新后重试。" : "读取失败：" + (error.message || "请重试");
      if (error.code === "PHOTO_EVENTS_STALE" || error.code === "PHOTO_EVENTS_CURSOR_STALE")
        id("suppressed-more").hidden = id("suppressed-first").hidden = id("suppressed-previous").hidden = true;
      else id("suppressed-more").hidden = false;
    }).finally(function () { if (alive(version) && state.suppressedEvent === event) {
      state.suppressedBusy = false; id("suppressed-more").disabled = false;
    } });
  }
  function closeSuppressed() {
    state.restoreSuppressedId = state.suppressedEvent && state.suppressedEvent.event_id;
    state.suppressedEvent = null; state.suppressedItems = [];
    id("suppressed-detail").hidden = true;
    var url = new URL(window.location.href); url.searchParams.delete("suppressed_event");
    if (window.history.state && window.history.state.photoEventSuppressed) window.history.back();
    else { window.history.replaceState({photoEventBack:true}, "", url.pathname + url.search + url.hash); enter(api, isCurrent, null, makeNavigation, true); }
  }
  function restoreSuppressedDetail() {
    if (!state.active || !state.suppressedEvent || state.suppressedBusy || id("suppressed-restore").disabled) return;
    var event = state.suppressedEvent, version = state.version;
    state.suppressedBusy = true; id("suppressed-restore").disabled = true;
    call("/memories/events/suppressed/" + encodeURIComponent(event.event_id) + "/restore", {method:"POST"}, version)
      .then(function (body) { if (body && alive(version) && state.suppressedEvent === event) closeSuppressed(); })
      .catch(function (error) { if (alive(version) && state.suppressedEvent === event) {
        id("suppressed-status").textContent = error.code === "PHOTO_EVENTS_STALE" ? "候选已变化，请返回列表刷新后重试。" : "恢复失败：" + (error.message || "请重试");
        if (error.code !== "PHOTO_EVENTS_STALE") id("suppressed-restore").disabled = false;
      } }).finally(function () { if (alive(version) && state.suppressedEvent === event) state.suppressedBusy = false; });
  }
  function loadIgnored(cursor, append, version) {
    if (!alive(version) || !state.ignoredOpen || state.ignoredBusy) return;
    state.ignoredBusy = true;
    id("ignored-status").textContent = "正在读取已忽略事件…";
    id("ignored-more").disabled = true;
    call("/memories/events/ignored" + (cursor ? "?cursor=" + encodeURIComponent(cursor) : ""), {}, version)
      .then(function (body) {
        if (!body || !alive(version) || !state.ignoredOpen) return;
        var list = id("ignored-list"); if (!append) list.replaceChildren();
        (body.events || []).forEach(function (event) {
          var kinds = {travel:"旅行", multiday:"多日活动", activity:"精彩活动"};
          var card = node("article", "memory-card card-tile"), button = node("button", "memory-card__open");
          button.type = "button"; button.setAttribute("aria-label", "查看已忽略的" + detailTitle(event));
          var image = node("img", "thumbnail"); image.alt = ""; image.loading = "lazy";
          image.src = "/api/v1/assets/" + encodeURIComponent(event.preview[0]) + "/thumbnail?verify_original=0";
          var frame = node("span", "media-thumbnail-frame"), copy = node("span", "memory-card__copy");
          var placeholder = node("span", "media-thumbnail-placeholder photo-event-cover-placeholder", "缩略图不可用");
          placeholder.hidden = true; image.addEventListener("error", function () { image.hidden = true; placeholder.hidden = false; });
          frame.append(image, placeholder); copy.append(node("strong", "", kinds[event.kind] || "精彩事件"), node("small", "", detailTitle(event)));
          button.append(frame, copy); button.addEventListener("click", function () { openIgnoredDetail(event); });
          card.appendChild(button); list.appendChild(card);
        });
        state.ignoredCursor = body.next_cursor || null; id("ignored-more").hidden = !state.ignoredCursor;
        id("ignored-status").textContent = list.children.length ? "" : "没有已忽略的事件。";
      }).catch(function (error) { if (alive(version) && state.ignoredOpen) id("ignored-status").textContent = "读取失败：" + (error.message || "请重试"); })
      .finally(function () { if (alive(version)) { state.ignoredBusy = false; id("ignored-more").disabled = false; } });
  }
  function mountEventTimeline(event, ignoredMode) {
    if (!window.PhotoTimeline || !window.PhotoTimeline.mount) return false;
    var key = (ignoredMode ? "ignored:" + event.ignore_id : "event:" + event.event_id);
    var host = id(ignoredMode ? "ignored-assets" : "assets");
    if (host.classList) host.classList.remove("grid", "memories-assets");
    if (state.timelineMount && state.timelineKey === key) { state.timelineMount.resume(); return true; }
    if (state.timelineMount) state.timelineMount.dispose();
    state.timelineKey = key;
    var path = ignoredMode ? "/memories/events/ignored/" + encodeURIComponent(event.ignore_id) + "/timeline"
                           : "/memories/events/" + encodeURIComponent(event.event_id) + "/timeline";
    var deferred = null;
    var owner = window.PhotoTimeline.mount({host:host, simple:true, dateNavigation:true, deferInitialLoad:true, timeBasis:"capture", groupBy:"day", scope:{kind:"all"}, adapter:{
      positionNavigation:true,
      fetchPage:function (params, signal) {
        var requestVersion = state.version;
        var query = new URLSearchParams();
        ["cursor", "anchor", "before_cursor", "before_anchor", "seek_date", "navigation_range", "limit", "position_summary", "position_metadata", "seek_position", "position_read_version", "position_revision"].forEach(function (name) { if (params[name] !== undefined && params[name] !== null && params[name] !== "") query.set(name, params[name]); });
        var requestKey = query.toString();
        if (deferred && deferred.key === requestKey) query = new URLSearchParams(deferred.query);
        else deferred = null;
        var reverse = query.has("before_cursor") || query.has("before_anchor"), attempts = 0;
        function busyWait() {
          return new Promise(function (resolve, reject) {
            var timer = null;
            function cancelled() {
              if (timer !== null) clearTimeout(timer);
              if (signal) signal.removeEventListener("abort", cancelled);
              var error = new Error("事件读取已取消"); error.name = "AbortError"; reject(error);
            }
            if (signal && signal.aborted) { cancelled(); return; }
            if (signal) signal.addEventListener("abort", cancelled, {once:true});
            timer = setTimeout(function () {
              timer = null;
              if (signal) signal.removeEventListener("abort", cancelled);
              resolve();
            }, 500);
          });
        }
        function fetchWithBusyRetry(retries) {
          if (!alive(requestVersion) || (signal && signal.aborted) || state.timelineMount !== owner) {
            var cancelled = new Error("事件读取已取消"); cancelled.name = "AbortError"; return Promise.reject(cancelled);
          }
          return api(path + (query.toString() ? "?" + query.toString() : ""), {signal:signal}).catch(function (error) {
            if (!error || error.code !== "PHOTO_EVENTS_BUSY" || retries <= 0) throw error;
            return busyWait().then(function () { return fetchWithBusyRetry(retries - 1); });
          });
        }
        function read() {
          return fetchWithBusyRetry(6).then(function (response) {
            if (!alive(requestVersion) || (signal && signal.aborted) || state.timelineMount !== owner) {
              var cancelled = new Error("事件读取已取消"); cancelled.name = "AbortError"; throw cancelled;
            }
            var body = response.body, next = reverse ? body.previous_cursor : body.next_cursor;
            if (!(body.assets || []).length && next) {
              query.delete("anchor"); query.delete("before_anchor");
              query.set(reverse ? "before_cursor" : "cursor", next);
              if (++attempts >= 4) { deferred = {key:requestKey, query:query.toString()}; throw new Error("已检查部分内容，请重试继续加载"); }
              return read();
            }
            deferred = null; return body;
          });
        }
        return read().catch(function (error) {
          if (!ignoredMode && error.code === "PHOTO_EVENTS_STALE" && alive(requestVersion) &&
              !(signal && signal.aborted) && state.timelineMount === owner && state.event === event.event_id) returnStale();
          throw error;
        });
      },
      onPage:function () {
        if (!ignoredMode && state.active && state.event === event.event_id && !state.peopleLoaded) {
          state.peopleLoaded = true; state.peopleMap = {}; state.peopleNext = null; state.peoplePending = true;
          loadMorePeople(state.version);
        }
      },
      renderAsset:function (asset) {
        var card = node("button", "photo-timeline__card"); card.type = "button";
        card.setAttribute("aria-label", "查看照片或视频 " + asset.asset_id);
        var image = node("img"); image.alt = ""; image.loading = "lazy";
        image.src = asset.thumbnail_url + "?verify_original=0";
        card.appendChild(window.AIPhotoInfo && window.AIPhotoInfo.thumbnailFrame ? window.AIPhotoInfo.thumbnailFrame(image, asset) : image);
        card.appendChild(node("span", "photo-timeline__date", window.AIPhotoTime.format(asset.display_time.value, true)));
        if (asset.card_place) window.PhotoTimeline.appendPlace(card, asset);
        return card;
      },
      onOpen:function (asset) {
        if (!ignoredMode && state.coverMode) { setCover(asset); return; }
        if (!window.AIPhotoInfo || !state.active || state.actionPending) return;
        pausePeople();
        var currentEvent = state.event, navigation = owner.viewerNavigation(asset);
        var viewerState = {handle:null, navigation:navigation, assetId:String(asset.asset_id), restoring:false};
        state.viewer = viewerState;
        var viewer = window.AIPhotoInfo.open(String(asset.asset_id), {mediaType:asset.media_type, title:"精彩事件", alt:"事件照片或视频", navigation:navigation,
          returnFocus:function (assetId) { return viewerState.restoring ? null : owner.viewerFocusTarget(assetId); },
          onAssetChange:function (assetId) { viewerState.assetId = String(assetId); },
          canReopenHistory:function () { return state.active && state.timelineMount === owner &&
            (ignoredMode ? state.ignoredEvent === event : state.event === currentEvent); },
          onNavigationReopen:function () { if (state.active && state.timelineMount === owner) { viewerState.restoring = false; state.viewer = viewerState; } },
          onClose:function () { if (state.viewer === viewerState) state.viewer = null;
            if (!ignoredMode && state.peoplePending && viewerValid(currentEvent)) loadMorePeople(state.version);
            var last = navigation && navigation.current(); var valid = navigation && navigation.valid();
            if (navigation) navigation.dispose();
            if (valid && last && state.timelineMount === owner) {
              viewerState.restoring = true;
              var restored = owner.restoreViewerAsset(last.asset_id, last.anchor);
              if (window.PhotoTimeline.recheckReturn) window.PhotoTimeline.recheckReturn(owner, last.asset_id, restored, function () {
                return state.active && state.timelineMount === owner && !state.viewer &&
                  (ignoredMode ? state.ignoredEvent === event : state.event === currentEvent) &&
                  !(document.querySelector && document.querySelector("dialog.photo-viewer-dialog[open]"));
              });
            }
          }});
        viewerState.handle = viewer;
        if (navigation) navigation.bind(viewer);
      }
    }});
    state.timelineMount = owner; owner.reset(); return true;
  }
  function ignoredUrl(identity) {
    var url = new URL(window.location.href);
    url.searchParams.delete("event"); url.searchParams.set("ignored", "1");
    if (identity) url.searchParams.set("ignored_event", identity); else url.searchParams.delete("ignored_event");
    return url.pathname + url.search + url.hash;
  }
  function showIgnoredList() {
    state.ignoredOpen = true; state.ignoredBusy = false; state.ignoredEvent = null;
    id("cards").hidden = true; id("detail").hidden = true; id("ignored-detail").hidden = true;
    id("ignored-panel").hidden = false; id("progress").hidden = true; id("status").textContent = "";
    if (state.timelineMount) state.timelineMount.dispose(); state.timelineMount = null; state.timelineKey = null;
    loadIgnored(null, false, state.version);
  }
  function openIgnoredDetail(event, fromHistory) {
    if (!state.active || !state.ignoredOpen || state.ignoredBusy) return;
    if (!fromHistory) window.history.pushState({photoEventIgnoredDetail:true}, "", ignoredUrl(event.ignore_id));
    state.ignoredEvent = event; state.ignoredAssetCursor = null; state.ignoredItems = [];
    if (state.timelineMount) state.timelineMount.dispose(); state.timelineMount = null; state.timelineKey = null;
    id("ignored-panel").hidden = true; id("ignored-detail").hidden = false;
    id("ignored-detail-title").textContent = detailTitle(event); id("ignored-assets").replaceChildren();
    id("ignored-restore").disabled = false;
    if (!mountEventTimeline(event, true)) loadIgnoredAssets(null, state.version);
  }
  function loadIgnoredAssets(cursor, version) {
    if (!alive(version) || !state.ignoredEvent || state.ignoredBusy) return;
    state.ignoredBusy = true; id("ignored-assets-more").disabled = true;
    id("ignored-detail-status").textContent = "正在读取事件内容…";
    var event = state.ignoredEvent;
    var path = "/memories/events/ignored/" + encodeURIComponent(event.ignore_id) + "/assets";
    if (cursor) path += "?cursor=" + encodeURIComponent(cursor);
    call(path, {}, version).then(function (body) {
      if (!body || !alive(version) || state.ignoredEvent !== event) return;
      if (state.ignoredItems.length >= 400) { state.ignoredItems = []; id("ignored-assets").replaceChildren(); }
      var previousDay = state.ignoredItems.length ? (state.ignoredItems[state.ignoredItems.length - 1].display_time || {}).value : null;
      previousDay = previousDay ? previousDay.slice(0,10) : null;
      (body.assets || []).forEach(function (asset) {
        var day = asset.display_time && asset.display_time.value && asset.display_time.value.slice(0,10);
        if (day && day !== previousDay) { id("ignored-assets").appendChild(node("h3", "photo-event-day", day)); previousDay = day; }
        state.ignoredItems.push(asset);
        id("ignored-assets").appendChild(window.PhotoMemoriesUI.tile(asset, function (item) {
          if (window.AIPhotoInfo && state.active && state.ignoredEvent === event)
            window.AIPhotoInfo.open(String(item.asset_id), {mediaType:item.media_type || "photo", title:"已忽略事件", alt:"事件照片或视频"});
        }, {hideLocation:true}));
      });
      state.ignoredAssetCursor = body.next_cursor || null;
      id("ignored-assets-more").hidden = !state.ignoredAssetCursor;
      id("ignored-detail-status").textContent = state.ignoredItems.length ? "" : "当前范围没有可用的照片或视频。";
    }).catch(function (error) { if (alive(version) && state.ignoredEvent === event) {
      id("ignored-detail-status").textContent = "读取失败：" + (error.message || "请重试"); id("ignored-assets-more").hidden = false;
    } }).finally(function () { if (alive(version)) { state.ignoredBusy = false; id("ignored-assets-more").disabled = false; } });
  }
  function closeIgnoredDetail() {
    if (state.controller) state.controller.abort(); state.controller = null;
    state.version += 1; state.ignoredBusy = false; state.ignoredEvent = null; state.ignoredItems = [];
    if (state.timelineMount) state.timelineMount.dispose(); state.timelineMount = null; state.timelineKey = null;
    id("ignored-detail").hidden = true; id("ignored-panel").hidden = false;
    loadIgnored(null, false, state.version);
  }
  function restoreIgnored() {
    if (!state.active || !state.ignoredEvent || state.ignoredBusy) return;
    var version = state.version, event = state.ignoredEvent; state.ignoredBusy = true;
    id("ignored-restore").disabled = true;
    call("/memories/events/ignored/" + encodeURIComponent(event.ignore_id), {method:"DELETE"}, version)
      .then(function (body) { if (body && alive(version) && state.ignoredEvent === event) {
        if (window.history.state && window.history.state.photoEventIgnoredDetail) window.history.back();
        else { window.history.replaceState({photoEventIgnored:true}, "", ignoredUrl(null)); closeIgnoredDetail(); }
      } })
      .catch(function (error) { if (alive(version) && state.ignoredEvent === event) {
        state.ignoredBusy = false; id("ignored-restore").disabled = false;
        id("ignored-detail-status").textContent = "恢复失败：" + (error.message || "请重试");
      } });
  }
  function removeEvent() {
    if (!state.active || !state.verified || state.loading || state.actionPending || !window.AIPhotoInfo) return;
    var version = state.version, eventId = state.event;
    mutationPending(true);
    window.AIPhotoInfo.actionDialog({kind:"confirm", title:"忽略精彩事件",
      message:"将持续隐藏这个事件。可在“已忽略事件”中恢复；照片和已保存的合集不会删除。", confirmLabel:"忽略"})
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
      state.cursor = body.next_cursor; showEventTitle(body.event); id("detail-title").hidden = false;
      if (wantsPeople) {
        state.peopleLoaded = true;
        state.peopleMap = {}; state.peopleNext = null; state.peoplePending = true;
      }
      id("assets").hidden = false; renderAssets(body.assets || []);
      if (direction === "first" && mountEventTimeline(body.event, false)) {
        id("more").hidden = id("previous").hidden = id("first").hidden = true;
      }
      id("previous").hidden = !state.history.length; id("first").hidden = state.pageCursor === null;
      if (state.timelineMount) id("more").hidden = true;
      id("more").textContent = state.items.length >= 400 ? "继续加载本事件的照片和视频" : "加载更多";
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
    if (event.count > 5000) { id("status").textContent = "事件超过 5000 项，暂不支持一次保存。"; return; }
    var eventId = state.event;
    mutationPending(true);
    window.AIPhotoInfo.actionDialog({kind:"text", title:"保存整个事件为普通合集", label:"合集名称", value:collectionName(event),
      message:"将保存事件中的全部 " + event.count + " 项照片和视频。"}).then(function (name) {
      if (!name || !alive(version) || state.event !== eventId) return;
      if (!state.requestId || state.requestName !== name) { state.requestId = window.crypto.randomUUID(); state.requestName = name; }
      return call("/memories/events/" + encodeURIComponent(eventId) + "/save", {method:"POST", body:{name:name, create_request_id:state.requestId}}, version)
        .then(function (body) { if (body && alive(version)) id("status").textContent = "已保存为普通照片合集。"; });
    }).catch(function (error) { if (alive(version)) { if (error.code === "PHOTO_EVENTS_STALE") { returnStale(); return; } id("status").textContent = "保存失败：" + (error.message || "请重试"); } })
      .finally(function () { if (alive(version)) mutationPending(false); });
  }
  function enter(request, current, eventId, navigationFactory, suppressScan) {
    var sameDetail = eventId && state.event === eventId && (state.items.length > 0 || (state.timelineMount && state.timelineKey === "event:" + eventId));
    if (state.event !== eventId) {
      if (state.timelineMount) state.timelineMount.dispose(); state.timelineMount = null; state.timelineKey = null;
      state.items = []; state.cursor = null; state.pageCursor = null; state.history = []; state.requestId = null; state.peopleLoaded = false; state.detailEvent = null;
      state.peopleVisible = false; state.peopleMap = {}; state.peopleNext = null; state.peoplePending = false; id("people-status").hidden = id("people-retry").hidden = true; state.autoRemaining = 4; state.lastDay = null; id("people").replaceChildren(); id("people").hidden = true;
      id("assets").replaceChildren(); showEventTitle(null); id("save").disabled = true;
      id("more").hidden = id("previous").hidden = id("first").hidden = true;
    }
    if (!eventId && state.suppressedEvent && !new URL(window.location.href).searchParams.get("suppressed_event"))
      state.restoreSuppressedId = state.suppressedEvent.event_id;
    stop(); api = request; isCurrent = current; makeNavigation = navigationFactory || makeNavigation; state.active = true; var version = state.version;
    state.suppressedEvent = null; id("suppressed-detail").hidden = true;
    state.event = eventId || null; state.verified = false; updateCoverMode(); id("panel").hidden = false; id("progress").hidden = true;
    var route = new URL(window.location.href), ignoredRoute = route.searchParams.get("ignored") === "1";
    var ignoredIdentity = ignoredRoute ? route.searchParams.get("ignored_event") : null;
    if (ignoredRoute && !eventId) {
      state.ignoredOpen = true; state.ignoredBusy = false; state.ignoredEvent = null;
      id("cards").hidden = id("detail").hidden = true; id("ignored-detail").hidden = true;
      id("ignored-panel").hidden = false; id("status").textContent = "";
      if (!ignoredIdentity) { showIgnoredList(); return; }
      id("ignored-status").textContent = "正在读取已忽略事件…";
      call("/memories/events/ignored/" + encodeURIComponent(ignoredIdentity), {}, version)
        .then(function (body) { if (body && alive(version)) openIgnoredDetail(body.event, true); })
        .catch(function (error) { if (alive(version)) {
          if (error && (error.code === "PHOTO_EVENTS_STALE" || error.status === 404)) {
            if (window.history.state && window.history.state.photoEventIgnoredDetail) window.history.back();
            else { window.history.replaceState({photoEventIgnored:true}, "", ignoredUrl(null)); showIgnoredList(); }
            return;
          }
          id("ignored-list").replaceChildren(); id("ignored-more").hidden = true;
          id("ignored-status").textContent = "读取失败：" + (error.message || "请重试");
        } });
      return;
    }
    var suppressedIdentity = !eventId && route.searchParams.get("suppressed_event");
    if (suppressedIdentity) {
      id("cards").hidden = true; id("detail").hidden = true; id("suppressed-detail").hidden = false;
      id("suppressed-title").textContent = "正在读取候选…"; id("suppressed-restore").disabled = true;
      id("suppressed-assets").replaceChildren(); id("suppressed-status").textContent = "";
      readEventView("/memories/events", version, 6).then(function (body) {
        if (!body || !alive(version)) return;
        state.result = body;
        var candidate = (body.suppressed_events || []).find(function (item) { return item.event_id === suppressedIdentity; });
        if (!candidate || body.updating) { id("suppressed-status").textContent = "候选已变化，请返回列表刷新后重试。"; return; }
        openSuppressed(candidate, true);
      }).catch(function (error) { if (alive(version)) id("suppressed-status").textContent = "读取失败：" + (error.message || "请重试"); });
      return;
    }
    if (eventId) {
      id("assets").hidden = true; id("detail-title").hidden = true; id("people").hidden = true;
      id("save").disabled = id("cover").disabled = id("delete").disabled = true;
      id("more").disabled = id("previous").disabled = id("first").disabled = true;
    }
    id("cards").hidden = Boolean(eventId); id("detail").hidden = !eventId;
    state.ignoredOpen = false; state.ignoredBusy = false; state.ignoredEvent = null;
    id("ignored-panel").hidden = true; id("ignored-detail").hidden = true; id("list").hidden = false;
    id("ignored-toggle").setAttribute("aria-expanded", "false");
    if (!eventId) id("continue").disabled = id("older").disabled = true;
    id("status").textContent = "正在读取精彩事件…";
    readEventView(eventId ? "/memories/events/" + encodeURIComponent(eventId) : "/memories/events", version, 6).then(function (body) {
      if (!body || !alive(version)) return; if (!eventId) state.result = body;
      state.verified = !eventId || (body.event && body.event.event_id === eventId);
      if (eventId && !state.verified) {
        state.items = []; state.cursor = null; id("assets").replaceChildren(); showEventTitle(null);
        id("more").hidden = id("previous").hidden = id("first").hidden = true;
        returnStale(); return;
      }
      if (eventId && eventThemePanel) eventThemePanel.start(api, "/memories/events/" + encodeURIComponent(eventId) + "/themes", function () {
        return viewerValid(eventId) && !state.actionPending;
      }, makeNavigation);
      if (eventId && sameDetail) {
        var current = body.event; state.detailEvent = current;
        showEventTitle(current);
        setViewerVerified(true); id("assets").hidden = false; id("detail-title").hidden = false;
        id("people").hidden = !state.peopleVisible; if (state.peoplePending) loadMorePeople(version);
        id("more").disabled = id("previous").disabled = id("first").disabled = false;
        id("status").textContent = ""; id("more").hidden = state.timelineMount ? true : !state.cursor;
        if (state.timelineMount) state.timelineMount.resume(); id("save").disabled = id("cover").disabled = id("delete").disabled = false;
        if (!state.timelineMount) window.requestAnimationFrame(function () { window.scrollTo(0, state.detailScroll || 0); });
      }
      else if (eventId) {
        state.items = []; state.cursor = null; state.pageCursor = null; state.history = [];
        id("assets").replaceChildren(); showEventTitle(null); id("save").disabled = true;
        id("more").hidden = id("previous").hidden = id("first").hidden = true;
        state.detailEvent = body.event;
        showEventTitle(body.event); id("detail-title").hidden = false;
        id("assets").hidden = false; id("save").disabled = id("cover").disabled = id("delete").disabled = false;
        id("status").textContent = "";
        if (!mountEventTimeline(body.event, false)) loadPage(null, version, "first");
      }
      else {
        renderCards();
        if (state.restoreScroll) {
          state.restoreScroll = false;
          var restoreEventId = state.restoreEventId; state.restoreEventId = null;
          if ((body.events || []).some(function (event) { return event.event_id === restoreEventId; }))
            window.requestAnimationFrame(function () { if (alive(version) && !state.event) window.scrollTo(0, state.scroll); });
        }
        if (body.paused) state.scanPaused = true;
        if ((!body.complete || body.can_scan_older) && !suppressScan && !state.scanPaused && !body.requires_rebuild) beginScan(body.complete, true);
        else {
          id("continue").disabled = id("older").disabled = false;
          if (!body.complete && !body.requires_rebuild && (suppressScan || state.scanPaused)) id("status").textContent = scanMessage("整理已暂停，点击继续整理。");
        }
      }
    }).catch(function (error) { if (alive(version)) {
      id("continue").hidden = Boolean(eventId); id("more").hidden = true;
      if (!eventId) { id("continue").disabled = false; id("older").hidden = true; }
      if (eventId && error.code === "PHOTO_EVENTS_STALE") { returnStale(); return; }
      id("status").textContent = "读取失败：" + (error.message || "请重试");
    } });
  }
  document.addEventListener("visibilitychange", function () {
    if (document.hidden && state.active) stop();
    else if (!document.hidden && !state.active && isCurrent && isCurrent()) {
      if (state.suppressedEvent) {
        state.active = true; state.suppressedBusy = false; state.suppressedItems = []; state.suppressedCursor = null; state.suppressedPage = null; state.suppressedHistory = [];
        id("suppressed-restore").disabled = true; id("suppressed-first").hidden = id("suppressed-previous").hidden = true;
        id("suppressed-assets").replaceChildren(); loadSuppressed(null, state.version); return;
      }
      if (state.ignoredOpen) {
        state.active = true; state.ignoredBusy = false;
        if (state.ignoredEvent) { if (state.timelineMount) state.timelineMount.resume(); else { state.ignoredItems = []; id("ignored-assets").replaceChildren(); loadIgnoredAssets(null, state.version); } }
        else loadIgnored(null, false, state.version);
        return;
      }
      if (state.event) { enter(api, isCurrent, state.event, makeNavigation); return; }
      enter(api, isCurrent, null, makeNavigation, state.scanPaused);
    }
  });
  document.addEventListener("DOMContentLoaded", function () {
    if (window.PhotoMemoriesUI && window.PhotoMemoriesUI.themePanel) eventThemePanel = window.PhotoMemoriesUI.themePanel(id("themes"), id("themes-content"));
    function showHomeSetting(setting) {
      id("home-current").textContent = setting.enabled ? "当前坐标：" + setting.latitude + ", " + setting.longitude : "尚未设置常住地";
      id("home-radius").value = setting.radius_km;
      id("home-save").disabled = !setting.enabled;
      id("home-clear").disabled = !setting.enabled;
    }
    id("home-settings").addEventListener("click", function () {
      id("home-message").textContent = "";
      id("home-dialog").showModal();
      api("/memories/events/home-base", {}).then(function (response) { showHomeSetting(response.body); })
        .catch(function (error) { id("home-message").textContent = error.message || "读取失败"; });
    });
    id("home-close").addEventListener("click", function () { id("home-dialog").close(); });
    function changeHome(path, method) {
      id("home-save").disabled = id("home-clear").disabled = true;
      api(path, {method:method}).then(function (response) {
        showHomeSetting(response.body); id("home-message").textContent = "设置已保存。";
        id("home-dialog").close();
        if (state.active && !state.event) enter(api, isCurrent, null, makeNavigation);
      }).catch(function (error) {
        id("home-message").textContent = error.message || "保存失败";
        id("home-save").disabled = id("home-clear").disabled = false;
      });
    }
    id("home-save").addEventListener("click", function () {
      var radius = Number(id("home-radius").value);
      if (!Number.isInteger(radius) || radius < 5 || radius > 50) { id("home-message").textContent = "请输入 5 到 50 的整数。"; return; }
      changeHome("/memories/events/home-base?radius_km=" + radius, "PUT");
    });
    id("home-clear").addEventListener("click", function () { changeHome("/memories/events/home-base", "DELETE"); });
    if (typeof IntersectionObserver === "function") {
      state.observer = new IntersectionObserver(function (entries) {
        if (entries.some(function (entry) { return entry.isIntersecting; }) && state.active && state.event &&
            state.verified && !state.loading && !state.actionPending && state.cursor && state.items.length < 400 && state.autoRemaining > 0) {
          state.autoRemaining -= 1; loadPage(state.cursor, state.version, "next");
        }
      }, {rootMargin:"500px"});
      state.observer.observe(id("more"));
    }
    id("suppressed-back").addEventListener("click", closeSuppressed);
    id("suppressed-more").addEventListener("click", function () { loadSuppressed(state.suppressedCursor, state.version); });
    id("suppressed-first").addEventListener("click", function () { loadSuppressed(null, state.version, "first"); });
    id("suppressed-previous").addEventListener("click", function () { if (state.suppressedHistory.length) loadSuppressed(state.suppressedHistory[state.suppressedHistory.length - 1], state.version, "previous"); });
    id("suppressed-restore").addEventListener("click", restoreSuppressedDetail);
    id("people-retry").addEventListener("click", function () { if (state.active) loadMorePeople(state.version); });
    id("ignored-toggle").addEventListener("click", function () {
      if (!state.active || state.event || state.ignoredOpen || state.actionPending) return;
      if (state.scanning) stopScan(false);
      if (state.timer) clearTimeout(state.timer); state.timer = null;
      if (state.controller) state.controller.abort(); state.controller = null;
      state.version += 1; window.history.pushState({photoEventIgnoredList:true}, "", ignoredUrl(null));
      showIgnoredList();
    });
    id("ignored-back").addEventListener("click", function () {
      if (!state.active) return;
      var url = new URL(window.location.href); url.searchParams.delete("ignored"); url.searchParams.delete("ignored_event");
      if (window.history.state && window.history.state.photoEventIgnoredList) window.history.back();
      else { window.history.replaceState({photoEventBack:true}, "", url.pathname + url.search + url.hash); enter(api, isCurrent, null, makeNavigation, true); }
    });
    id("ignored-detail-back").addEventListener("click", function () {
      if (!state.active) return;
      if (window.history.state && window.history.state.photoEventIgnoredDetail) window.history.back();
      else { window.history.replaceState({photoEventIgnored:true}, "", ignoredUrl(null)); closeIgnoredDetail(); }
    });
    id("ignored-restore").addEventListener("click", restoreIgnored);
    id("ignored-assets-more").addEventListener("click", function () { if (state.active) loadIgnoredAssets(state.ignoredAssetCursor, state.version); });
    id("ignored-more").addEventListener("click", function () {
      if (state.ignoredCursor) loadIgnored(state.ignoredCursor, true, state.version);
    });
    id("continue").addEventListener("click", function () {
      if (!state.active) return;
      if (state.scanning && state.actionPending) {
        // The current scan was already cancelled to let the human write finish.
        // Stop only the scan intent; leave the restore's request/timer alone.
        state.scanPaused = true; state.scanning = false; state.scanEpoch += 1; syncRebuildButton();
        id("continue").textContent = "继续整理"; id("continue").disabled = true;
        id("status").textContent = "整理已停止，正在恢复候选…";
      } else if (state.scanning) stopScan(true); else beginScan(false, true);
    });
    id("older").addEventListener("click", function () { if (state.active) beginScan(true, true); });
    id("rebuild").addEventListener("click", function () {
      if (!state.active || state.event || state.actionPending || state.scanning || state.rebuildPending) return;
      if (!window.confirm("将重新计算当前图库的全部精彩事件，保留原始照片、人工设置及已保存的照片合集。整理可以暂停并继续。")) return;
      if (state.scanning) stopScan(false);
      state.actionPending = true; state.rebuildPending = true; syncRebuildButton();
      var rebuildVersion = state.version;
      pauseChain.catch(function () {}).then(function () {
        return api("/memories/events/full?confirmed=true", {method:"POST"});
      }).then(function () {
        if (state.version === rebuildVersion) state.actionPending = false;
        state.rebuildPending = false; state.scanPaused = false;
        if (state.active && !state.event && !state.ignoredOpen && !id("cards").hidden && !document.hidden && isCurrent()) beginScan(false, true);
        syncRebuildButton();
      }).catch(function (error) {
        if (state.version === rebuildVersion) state.actionPending = false;
        state.rebuildPending = false; syncRebuildButton();
        if (alive(rebuildVersion)) id("status").textContent = "无法重新整理：" + (error.message || "请重试");
      });
    });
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
