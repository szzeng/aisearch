/* Shared, read-only photo details for every photo viewer. */
(function () {
  "use strict";
  var API = "/api/v1";
  var sourceRoots = new Map();
  var serial = 0;
  var mounts = new WeakMap();
  var activeHistoryOwner = null;
  var DETAIL_RETURN_KEY = "aisearch.photo-detail-return.v1";
  var DETAIL_RETURN_PATHS = { home: "/", search: "/search", persons: "/persons", places: "/places", map: "/map" };

  function actionDialog(options) {
    options = options || {};
    return new Promise(function (resolve) {
      var dialog = document.createElement("dialog");
      dialog.className = "photo-action-dialog";
      dialog.setAttribute("aria-labelledby", "photo-action-dialog-title");
      var form = document.createElement("form"); form.method = "dialog";
      var title = document.createElement("h2"); title.id = "photo-action-dialog-title"; title.textContent = options.title || "照片合集";
      form.appendChild(title);
      if (options.message) { var message = document.createElement("p"); message.textContent = options.message; form.appendChild(message); }
      var control = null;
      if (options.kind === "text") {
        control = document.createElement("input"); control.type = "text"; control.maxLength = 80;
        control.value = options.value || ""; control.required = true; control.setAttribute("aria-label", options.label || "名称");
      } else if (options.kind === "select") {
        control = document.createElement("select"); control.required = true; control.setAttribute("aria-label", options.label || "选择合集");
        (options.options || []).forEach(function (item) {
          var option = document.createElement("option"); option.value = String(item.value); option.textContent = String(item.label);
          control.appendChild(option);
        });
      }
      if (control) form.appendChild(control);
      var actions = document.createElement("div"); actions.className = "photo-action-dialog-actions";
      var cancel = document.createElement("button"); cancel.type = "button"; cancel.textContent = "取消";
      var submit = document.createElement("button"); submit.type = "submit"; submit.textContent = options.confirmLabel || "确定";
      actions.append(cancel, submit); form.appendChild(actions); dialog.appendChild(form); document.body.appendChild(dialog);
      var settled = false;
      function finish(value) {
        if (settled) return;
        settled = true;
        if (dialog.open) dialog.close();
        dialog.remove(); resolve(value);
      }
      cancel.addEventListener("click", function () { finish(null); });
      form.addEventListener("submit", function (event) {
        event.preventDefault();
        if (control && !form.reportValidity()) return;
        finish(options.kind === "confirm" ? true : control ? control.value : true);
      });
      dialog.addEventListener("cancel", function (event) { event.preventDefault(); finish(null); });
      dialog.addEventListener("click", function (event) { if (event.target === dialog) finish(null); });
      dialog.showModal();
      if (control) control.focus(); else submit.focus();
    });
  }

  function detailReturnPath(value, source) {
    try {
      var url = new URL(String(value || ""), window.location.origin);
      if (url.origin !== window.location.origin || !DETAIL_RETURN_PATHS[source] || url.pathname !== DETAIL_RETURN_PATHS[source]) return null;
      return url.pathname + url.search + url.hash;
    } catch (_) { return null; }
  }
  function saveDetailReturn(assetId, source, returnPath, requiresBackstop) {
    var path = detailReturnPath(returnPath || window.location.href, source);
    if (path) {
      var handoffKey = String(Date.now()) + "-" + Math.random().toString(36).slice(2);
      try { window.sessionStorage.setItem(DETAIL_RETURN_KEY, JSON.stringify({ assetId: String(assetId), source: source, path: path, requiresBackstop: Boolean(requiresBackstop), handoffKey: handoffKey, savedAt: Date.now() })); }
      catch (_) { /* The detail route remains usable without a return snapshot. */ }
      window.__aiPhotoDetailHandoff = { assetId: String(assetId), handoffKey: handoffKey };
    }
    var detailsUrl = "/#/asset/" + encodeURIComponent(assetId) + "/details";
    try {
      if (source === "home" && window.location.pathname === "/" && window.history && window.history.pushState &&
          window.dispatchEvent && typeof Event !== "undefined") {
        window.history.pushState({ photoDetailsRoute: true }, "", detailsUrl);
        window.dispatchEvent(new Event("hashchange"));
        return true;
      }
      window.location.assign(detailsUrl);
    } catch (error) { try { window.sessionStorage.removeItem(DETAIL_RETURN_KEY); } catch (_) {} throw error; }
    return false;
  }
  function consumeDetailReturn(assetId) {
    try {
      var handoff = window.__aiPhotoDetailHandoff;
      window.__aiPhotoDetailHandoff = null;
      var raw = window.sessionStorage.getItem(DETAIL_RETURN_KEY);
      window.sessionStorage.removeItem(DETAIL_RETURN_KEY);
      if (!raw) return null;
      var value = raw && JSON.parse(raw), path = value && detailReturnPath(value.path, value.source), savedAt = Number(value && value.savedAt);
      if (!value || String(value.assetId) !== String(assetId) || !path || !isFinite(savedAt) || savedAt > Date.now() + 60000 || Date.now() - savedAt > 30 * 60 * 1000) return { invalid: true };
      var sameDocumentHandoff = Boolean(handoff && handoff.assetId === String(assetId) && handoff.handoffKey === value.handoffKey);
      var referrerMatches = false;
      try {
        var referrer = new URL(document.referrer);
        var intendedSource = new URL(path, window.location.origin);
        referrerMatches = referrer.origin === window.location.origin && referrer.pathname === intendedSource.pathname && referrer.search === intendedSource.search;
      } catch (_) { /* Direct navigation has no trusted originating document. */ }
      if (!sameDocumentHandoff && !referrerMatches) return { invalid: true };
      return { source: value.source, path: path, requiresBackstop: Boolean(value.requiresBackstop) };
    } catch (_) { return { invalid: true }; }
  }
  function restoreDetailReturn(assetId, intent) {
    if (!intent || !DETAIL_RETURN_PATHS[intent.source]) return false;
    var path = detailReturnPath(intent.path, intent.source);
    if (!path) return false;
    try {
      var handoffKey = String(Date.now()) + "-" + Math.random().toString(36).slice(2);
      window.sessionStorage.setItem(DETAIL_RETURN_KEY, JSON.stringify({ assetId: String(assetId), source: intent.source, path: path, requiresBackstop: Boolean(intent.requiresBackstop), handoffKey: handoffKey, savedAt: Date.now() }));
      window.__aiPhotoDetailHandoff = { assetId: String(assetId), handoffKey: handoffKey };
      return true;
    } catch (_) { return false; }
  }

  function node(tag, text, className) {
    var item = document.createElement(tag);
    if (text !== undefined && text !== null) item.textContent = String(text);
    if (className) item.className = className;
    return item;
  }
  function svgIcon(name, className) {
    var svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 24 24"); svg.setAttribute("aria-hidden", "true"); svg.setAttribute("focusable", "false");
    if (className) svg.setAttribute("class", className);
    var use = document.createElementNS("http://www.w3.org/2000/svg", "use"); use.setAttribute("href", "/web/assets/icons/sprite.svg#" + name); svg.appendChild(use);
    return svg;
  }
  function request(path, signal) {
    return fetch(API + path, { credentials: "same-origin", cache: "no-store", signal: signal, headers: { Accept: "application/json" } })
      .then(function (response) {
        return response.json().then(function (body) {
          if (!response.ok) { var error = new Error(body.message || body.code || "读取失败"); error.status = response.status; throw error; }
          return body;
        });
      });
  }
  var pendingLiveBadges = [], liveBadgeScheduled = false, liveBadgeInFlight = false, liveBadgePruneScheduled = false;
  function pruneLiveBadges() {
    pendingLiveBadges = pendingLiveBadges.filter(function (item) {
      return item.container.isConnected !== false && item.container._liveBadgeSerial === item.serial;
    });
  }
  function scheduleLiveBadges() {
    if (liveBadgeInFlight) {
      if (!liveBadgePruneScheduled) {
        liveBadgePruneScheduled = true; setTimeout(function () { liveBadgePruneScheduled = false; pruneLiveBadges(); }, 0);
      }
    } else if (!liveBadgeScheduled) { liveBadgeScheduled = true; setTimeout(drainLiveBadges, 0); }
  }
  function drainLiveBadges() {
    liveBadgeScheduled = false;
    if (liveBadgeInFlight) return;
    pruneLiveBadges();
    var batch = pendingLiveBadges.splice(0, 100);
    if (!batch.length) return;
    liveBadgeInFlight = true;
    var ids = Array.from(new Set(batch.map(function (item) { return item.id; })));
    request("/assets/live-photo-states?asset_ids=" + encodeURIComponent(ids.join(",")))
      .then(function (body) {
        var present = new Set((body.asset_ids || []).map(String));
        batch.forEach(function (item) {
          if (present.has(item.id) && item.container.isConnected !== false && item.container._liveBadgeAssetId === item.id && item.container._liveBadgeSerial === item.serial) {
            var badge = node("small", "Live", item.className || "video-badge");
            item.container._mediaBadgeNode = badge; item.container.appendChild(badge);
          }
        });
      }).catch(function () { /* Static photos remain usable. */ })
      .then(function () {
        liveBadgeInFlight = false;
        if (pendingLiveBadges.length) scheduleLiveBadges();
      });
  }
  function clearMediaBadge(container) {
    if (container._mediaBadgeNode && container._mediaBadgeNode.remove) container._mediaBadgeNode.remove();
    container._mediaBadgeNode = null;
  }
  function liveBadge(assetId, container, className) {
    clearMediaBadge(container);
    container._liveBadgeAssetId = String(assetId);
    container._liveBadgeSerial = (container._liveBadgeSerial || 0) + 1;
    pendingLiveBadges.push({ id: String(assetId), container: container, serial: container._liveBadgeSerial, className: className });
    scheduleLiveBadges();
  }
  function mediaBadge(item, container) {
    if (!item || !container) return;
    if (item.media_type === "video") {
      clearMediaBadge(container);
      container._liveBadgeSerial = (container._liveBadgeSerial || 0) + 1;
      var duration = Number(item.duration_ms);
      var known = item.duration_ms != null && String(item.duration_ms).trim() !== "" && Number.isFinite(duration) && duration >= 0;
      var badge = node("small", null, "video-badge"); badge.append(svgIcon("play", "video-play-icon")); if (known) badge.appendChild(node("span", " " + (duration / 1000).toFixed(1) + " 秒"));
      badge.setAttribute("aria-label", known ? "视频，时长 " + (duration / 1000).toFixed(1) + " 秒" : "视频");
      container._mediaBadgeNode = badge; container.appendChild(badge);
    } else liveBadge(item.asset_id, container);
  }
  function decorateThumbnail(frame, image, item, useExistingPlaceholder) {
    if (!frame || !item) return;
    frame.classList.add("media-thumbnail-frame");
    mediaBadge(item, frame);
    var location = item.current_location;
    var missing = (item.availability === "missing" && Number(item.location_count) > 0) ||
      Boolean(location && location.availability === "MISSING");
    var status = null;
    if (missing && image) {
      status = node("small", "原文件离线", "media-original-offline"); status.hidden = true; frame.appendChild(status);
    }
    if (!image || !image.addEventListener) return;
    image.addEventListener("load", function () {
      if (frame._thumbnailErrorNode) { frame._thumbnailErrorNode.remove(); frame._thumbnailErrorNode = null; image.hidden = false; }
      if (status) status.hidden = false;
    });
    image.addEventListener("error", function () {
      if (status) status.hidden = true;
      if (useExistingPlaceholder) return;
      image.hidden = true;
      if (!frame._thumbnailErrorNode) {
        frame._thumbnailErrorNode = node("span", "缩略图不可用", "media-thumbnail-placeholder");
        frame.appendChild(frame._thumbnailErrorNode);
      }
    });
  }
  function thumbnailFrame(image, item) {
    var frame = node("span", undefined, "media-thumbnail-frame"); frame.appendChild(image);
    decorateThumbnail(frame, image, item, false); return frame;
  }
  // One delegated native tooltip, measured only when a caption is hovered.
  if (document.addEventListener) {
    var overflowSelector = ".tile-caption span, .tile-caption p, .photo-timeline__filename, .photo-timeline__directory, .photo-timeline__date, .photo-timeline__source, .album-photo__date, .album-photo__location, .pa-photo-date, .pa-photo-source, .collection-location, .location-label, .tile > small, .tile-label, .album-title, .album-parent, .pa-person-collection";
    document.addEventListener("mouseover", function (event) {
      var target = event.target && event.target.closest && event.target.closest(overflowSelector);
      if (!target) return;
      var value = (target.textContent || "").trim();
      if (target._overflowTitle && target._overflowTitle !== value) {
        if (target.getAttribute("title") === target._overflowTitle) target.removeAttribute("title");
        delete target._overflowTitle;
      }
      if (target.hasAttribute("title")) return;
      if (value && (target.scrollWidth > target.clientWidth || target.scrollHeight > target.clientHeight)) {
        target.setAttribute("title", value); target._overflowTitle = value;
      }
    });
    document.addEventListener("mouseout", function (event) {
      var target = event.target && event.target.closest && event.target.closest(overflowSelector);
      if (!target || !target._overflowTitle || (event.relatedTarget && target.contains(event.relatedTarget))) return;
      if (target.getAttribute("title") === target._overflowTitle) target.removeAttribute("title");
      delete target._overflowTitle;
    });
  }
  function writeRequest(path, method, body) {
    var csrf = document.cookie.split(";").map(function (part) { return part.trim(); })
      .find(function (part) { return part.indexOf("ps_csrf=") === 0; });
    var headers = { Accept: "application/json", "Content-Type": "application/json" };
    if (csrf) headers["X-CSRF-Token"] = decodeURIComponent(csrf.slice(8));
    return fetch(API + path, { method: method, credentials: "same-origin", cache: "no-store", headers: headers, body: JSON.stringify(body) })
      .then(function (response) { return response.json().catch(function () { return {}; }).then(function (value) {
        if (!response.ok) { var error = new Error(value.message || value.code || "操作未完成"); error.status = response.status; error.code = value.code; throw error; }
        return value;
      }); });
  }
  function localAction(assetId, locationId, action, button, status, current) {
    if (button.disabled) return;
    var csrf = document.cookie.split(";").map(function (part) { return part.trim(); })
      .find(function (part) { return part.indexOf("ps_csrf=") === 0; });
    var headers = { Accept: "application/json", "Content-Type": "application/json" };
    if (csrf) headers["X-CSRF-Token"] = decodeURIComponent(csrf.slice(8));
    button.disabled = true;
    fetch(API + "/assets/" + encodeURIComponent(assetId) + "/local-action", {
      method: "POST", credentials: "same-origin", cache: "no-store", headers: headers,
      body: JSON.stringify({ action: action, location_id: Number(locationId) })
    }).then(function (response) {
      return response.json().catch(function () { return {}; }).then(function (body) {
        if (!response.ok) throw new Error(body.message || body.code || "本机操作失败");
        return body;
      });
    }).then(function () {
      if (current()) status.textContent = action === "open" ? "已请求系统打开原图。" : "已请求资源管理器定位文件。";
    }).catch(function (error) {
      if (current()) status.textContent = error.message || "本机操作失败。";
    }).then(function () {
      if (current()) button.disabled = false;
    });
  }
  function safePath(root, relative) {
    if (!root || !relative) return null;
    var normalizedRoot = String(root).replace(/\//g, "\\");
    if (!/^[A-Za-z]:\\$/.test(normalizedRoot)) normalizedRoot = normalizedRoot.replace(/\\+$/, "");
    if (!/^[A-Za-z]:\\(?:.*)?$/.test(normalizedRoot) && !/^\\\\[^\\]+\\[^\\]+(?:\\.*)?$/.test(normalizedRoot)) return null;
    var rawRelative = String(relative);
    if (/^[\\/]/.test(rawRelative)) return null;
    var parts = rawRelative.replace(/\\/g, "/").split("/");
    if (parts.some(function (part) { return part === ".." || part === "." || /^[A-Za-z]:/.test(part); })) return null;
    return normalizedRoot + (normalizedRoot.endsWith("\\") ? "" : "\\") + parts.filter(Boolean).join("\\");
  }
  function fileName(location, assetId) {
    var value = location && location.relative_path;
    if (!value) return "照片 #" + assetId;
    var parts = String(value).split(/[\\/]/).filter(Boolean);
    return parts[parts.length - 1] || "照片 #" + assetId;
  }
  function bytes(value) {
    var amount = Number(value);
    if (!isFinite(amount) || amount < 0) return "";
    if (amount < 1024) return amount + " B";
    var units = ["KB", "MB", "GB", "TB"], index = -1;
    while (amount >= 1024 && index < units.length - 1) { amount /= 1024; index++; }
    return amount.toFixed(amount >= 100 ? 0 : amount >= 10 ? 1 : 2) + " " + units[index];
  }
  function addField(list, label, value) {
    if (value === null || value === undefined || value === "") return;
    list.append(node("dt", label)); list.append(node("dd", value));
  }
  function copyPath(path, button, status) {
    function failed() {
      var input = node("textarea", undefined, "photo-info-copy-fallback");
      input.value = path; input.setAttribute("aria-label", "选择并复制完整路径");
      button.after(input); input.focus(); input.select(); status.textContent = "自动复制失败，请手动复制选中的完整路径。";
    }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(path).then(function () { status.textContent = "完整路径已复制。"; }).catch(failed);
    } else failed();
  }
  function sourceRoot(sourceId) {
    var key = String(sourceId);
    if (!sourceRoots.has(key)) sourceRoots.set(key, request("/sources/" + encodeURIComponent(key)).then(function (body) { return body.root_path; }).catch(function (error) { sourceRoots.delete(key); throw error; }));
    return sourceRoots.get(key);
  }
  // One page-wide SDK flight; invalidated targets never accumulate.
  var reverseFlight = false, reverseTarget = null, reverseTimer = null;
  function reverseCancel(target) {
    if (reverseTarget !== target) return;
    reverseTarget = null;
    if (reverseTimer !== null) { clearTimeout(reverseTimer); reverseTimer = null; }
  }
  function reversePump() {
    if (reverseFlight || !reverseTarget || !reverseTarget.ready) return;
    var target = reverseTarget;
    if (!target.valid()) { reverseCancel(target); return; }
    reverseFlight = true; target.started(); target.update("正在读取百度位置…");
    var completed = false;
    function finish(result) {
      if (completed) return;
      completed = true; reverseFlight = false;
      if (reverseTarget === target && target.valid()) {
        var parts = [], text = result && typeof result.address === "string" ? result.address.trim() : "";
        if (text) parts.push(text);
        if (result && typeof result.business === "string" && result.business.trim()) parts.push("商圈：" + result.business.trim());
        var nearby = result && Array.isArray(result.surroundingPois) ? result.surroundingPois.map(function (poi) {
          return poi && typeof poi.title === "string" ? poi.title.trim() : "";
        }).filter(Boolean).slice(0, 3) : [];
        if (nearby.length) parts.push("附近：" + nearby.join("、"));
        reverseTarget = null; target.update(parts.length ? parts.join("；") : "百度位置暂不可用", parts.length > 0);
      }
      reversePump();
    }
    try { new BMap.Geocoder().getLocation(target.point, finish); }
    catch (_) { finish(null); }
  }
  function reverseSchedule(target) {
    if (reverseTarget) reverseCancel(reverseTarget);
    reverseTarget = target; target.ready = false;
    reverseTimer = setTimeout(function () {
      reverseTimer = null;
      if (reverseTarget !== target || !target.valid()) { reverseCancel(target); return; }
      target.ready = true; reversePump();
    }, 1500);
  }
  function disposeMap(state, preserveReverse) {
    if (state.reverseTarget && !preserveReverse) reverseCancel(state.reverseTarget);
    if (state.mapAuthError) {
      window.removeEventListener("aisearch-baidu-auth-error", state.mapAuthError); state.mapAuthError = null;
    }
    if (state.mapMarker) { try { state.mapMarker.remove(); } catch (_) {} state.mapMarker=null; }
    if (state.map) { try { if (state.map.remove) state.map.remove(); else state.map.destroy(); } catch (_) {} state.map = null; }
  }
  function showMap(host, asset, assetId, state) {
    var block = node("section", undefined, "photo-info-map");
    block.append(node("h3", "拍摄位置"));
    var localText = (asset.admin_names || []).join(" · ");
    var localAddress = node("p", localText, "hint"); block.append(localAddress);
    block.append(node("p", "坐标：" + asset.latitude + ", " + asset.longitude, "hint"));
    var homeButton = node("button", "设为常住地"); homeButton.type = "button";
    var homeStatus = node("span", "", "hint"); homeStatus.setAttribute("role", "status");
    homeButton.onclick = function () {
      homeButton.disabled = true;
      writeRequest("/memories/events/home-base?asset_id=" + encodeURIComponent(assetId), "PUT", {})
        .then(function () { homeStatus.textContent = "常住地已保存，精彩事件将在整理后更新。"; })
        .catch(function (error) { homeStatus.textContent = error.message || "保存失败，请重试。"; })
        .finally(function () { homeButton.disabled = false; });
    };
    block.append(homeButton, homeStatus);
    var canvas = node("div", undefined, "photo-info-map-canvas");
    canvas.setAttribute("aria-label", "照片 GPS 位置地图"); block.append(canvas); host.append(block);
    var reset = node("button", "回到拍摄位置"); reset.type = "button"; reset.disabled = true; block.append(reset);
    var url = document.createElement("a"); url.className = "nav-link"; url.textContent = "在地图相册中查看";
    url.href = "/map?asset_id=" + encodeURIComponent(assetId); block.append(url);
    var mapUnavailable = false;
    function unavailable() {
      if (!state.active || !canvas.isConnected) return;
      mapUnavailable = true;
      disposeMap(state); reset.disabled = true; canvas.textContent = "地图暂不可用；已知坐标：" + asset.latitude + ", " + asset.longitude;
    }
    fetch("/api/v1/map/baidu/provider-runtime", {credentials:"same-origin", cache:"no-store"}).then(function (response) {
        if (!response.ok) throw new Error("地图配置不可用"); return response.json();
      }).then(function (runtime) {
        if (!state.active || !canvas.isConnected) return;
        var key=runtime.ak;
        if (runtime.status !== "CONFIGURED" || !key) throw new Error("地图未配置");
          state.mapAuthError=unavailable; window.addEventListener("aisearch-baidu-auth-error",unavailable);
          return window.AISEARCH_BAIDU.load(key).then(function () {
            if (!state.active || !canvas.isConnected || mapUnavailable) return;
            var point=new BMap.Point(asset.longitude,asset.latitude);
            state.map=new BMap.Map(canvas); state.mapEngine="baidu";
            var saved = state.mapView && state.mapView.engine === "baidu" ? state.mapView : null;
            state.map.centerAndZoom(saved ? new BMap.Point(saved.lng, saved.lat) : point, saved ? saved.zoom : 15);
            state.map.enableScrollWheelZoom();
            state.map.setMapType(runtime.default_layer === "satellite" ? BMAP_SATELLITE_MAP : runtime.default_layer === "hybrid" ? BMAP_HYBRID_MAP : BMAP_NORMAL_MAP);
            state.map.addOverlay(new BMap.Marker(point));
            var session = state.locationSession || { started: false, text: "" };
            var address = node("p", session.success ? "" : (session.text || ""), "hint"); block.insertBefore(address, canvas);
            if (session.success) localAddress.textContent = session.text;
            session.update = function (text, success) {
              session.text = text; session.success = Boolean(success);
              if (state.active && canvas.isConnected) {
                localAddress.textContent = success ? text : localText;
                address.textContent = success ? "" : text;
              }
            };
            if (state.locationSession && !session.started) {
              var target = { point: point, valid: function () { return state.locationSession ? session.live : state.active && canvas.isConnected && !mapUnavailable; },
                started: function () { session.started = true; }, update: function (text, success) { session.update(text, success); } };
              state.reverseTarget = target; reverseSchedule(target);
            }
            reset.disabled = false; reset.onclick = function () { if (state.map) state.map.centerAndZoom(point,15); };
          });
    }).catch(unavailable);
  }
  function faceRequestId() { return "photo-face-" + Date.now().toString(36) + "-" + Math.random().toString(36).slice(2); }
  function renderFaceManager(section, assetId, state, body, reload) {
    var toggle = node("button", "管理人脸", "photo-face-manager-toggle"); toggle.type = "button";
    toggle.setAttribute("aria-expanded", "false");
    var panel = node("div", undefined, "photo-face-manager"); panel.hidden = true;
    var status = node("p", "", "hint"); status.setAttribute("role", "status");
    var refresh = node("button", "刷新当前照片人脸"); refresh.type = "button";
    var stale = false;
    function writeFace(path, method, value) {
      if (state.faceWrites || state.faceUncertain || state.scopeUncertain) return Promise.reject({status:423, message:"请先等待写入结束并刷新人脸状态。"});
      if (state.canFaceWrite && !state.canFaceWrite()) return Promise.reject({status:423, message:"照片正在切换，请稍后操作。"});
      state.faceWrites += 1; state.faceWriteVersion += 1;
      return writeRequest(path, method, value).catch(function (error) {
        if (!error.status || error.status >= 500) state.faceUncertain = true;
        throw error;
      }).then(function (result) {
        // The write is confirmed even if the viewer was closed while it ran.
        // Keep refresh failures separate from an unknown write result.
        if (typeof state.onFacesChanged === "function") {
          return Promise.resolve().then(function () { return state.onFacesChanged(Number(assetId), result); })
            .catch(function () {
              if (!state.active) return;
              state.scopeUncertain = true;
              if (!state.faceRefreshWarning) {
                state.faceRefreshWarning = node("div", "", "hint"); state.faceRefreshWarning.setAttribute("role", "status");
                section.append(state.faceRefreshWarning);
              }
              state.faceRefreshWarning.replaceChildren(node("span", "人脸已保存；人物列表刷新失败，请刷新列表查看，不要重复提交。"));
              var retry = node("button", "重试刷新人物列表"); retry.type = "button";
              retry.addEventListener("click", function () {
                if (state.faceWrites) return;
                state.faceWrites += 1; retry.disabled = true;
                Promise.resolve().then(function () { return state.onFacesChanged(Number(assetId), result); }).then(function () {
                  state.scopeUncertain = false; state.faceRefreshWarning.remove(); state.faceRefreshWarning = null;
                }).catch(function () { retry.disabled = false; }).finally(function () { state.faceWrites -= 1; });
              });
              state.faceRefreshWarning.append(retry);
            }).then(function () { return result; });
        }
        try { window.localStorage.setItem("aisearch.persons.changed", faceRequestId()); }
        catch (error) { /* Other pages still refresh when explicitly reopened. */ }
        return result;
      }).finally(function () { state.faceWrites -= 1; });
    }
    function setStale(message) {
      stale = true; panel.dataset.stale = "true"; status.textContent = message;
      panel.querySelectorAll("button, input").forEach(function (control) { control.disabled = true; });
      refresh.disabled = false;
    }
    refresh.addEventListener("click", function () { refresh.disabled = true; reload().then(function () { if (state.active) refresh.disabled = false; }).catch(function () { refresh.disabled = false; status.textContent = "刷新失败，请稍后重试。"; }); });
    toggle.addEventListener("click", function () {
      panel.hidden = !panel.hidden; toggle.setAttribute("aria-expanded", String(!panel.hidden));
      if (panel.hidden || panel.dataset.rendered === "true") return;
      panel.dataset.rendered = "true";
      var faces = (body.faces || []).slice();
      var assigned = faces.filter(function (face) { return face.assigned_person_id !== null && face.assigned_person_id !== undefined; });
      var pending = faces.filter(function (face) { return face.assigned_person_id === null || face.assigned_person_id === undefined; }).filter(function (face) { return !face.ignore_state; });
      var ignored = faces.filter(function (face) {
        return (face.assigned_person_id === null || face.assigned_person_id === undefined)
          && (face.ignore_state === "TEMPORARY" || face.ignore_state === "EXCLUDED");
      });
      var counts = node("p", "已检测 " + faces.length + " 张脸 · 已归属 " + assigned.length + " · 待整理 " + pending.length + " · 已忽略 " + ignored.length, "photo-face-counts");
      if (body.has_more) counts.append(node("span", "（当前已返回前 200 张脸）", "hint"));
      panel.append(counts, refresh);
      var selected = new Set();
      var batch = node("div", undefined, "photo-face-batch");
      var batchToggle = node("button", "批量整理", "photo-face-batch-toggle"); batchToggle.type = "button";
      batch.append(batchToggle);
      var batchActions = node("div", undefined, "photo-face-batch-actions"); batchActions.hidden = true;
      var temporary = node("button", "暂时忽略所选"); temporary.type = "button";
      var excluded = node("button", "明确排除所选"); excluded.type = "button";
      var clear = node("button", "清空"); clear.type = "button";
      batchActions.append(temporary, excluded, clear); batch.append(batchActions); panel.append(batch);
      var batchMode = false;
      batchToggle.setAttribute("aria-expanded", "false");
      batchToggle.addEventListener("click", function () {
        batchMode = !batchMode;
        batchActions.hidden = !batchMode;
        batchToggle.setAttribute("aria-expanded", String(batchMode));
        batchToggle.textContent = batchMode ? "取消批量整理" : "批量整理";
        if (!batchMode) selected.clear();
        panel.querySelectorAll(".photo-face-select").forEach(function (box) { box.hidden = !batchMode; box.checked = batchMode && selected.has(box.dataset.faceId); });
      });
      function applyVisibility(ids, hidden, ignoreState) {
        if (!ids.length || !state.active || stale) return;
        temporary.disabled = excluded.disabled = true; status.textContent = "正在保存人脸状态……";
        writeFace("/faces/inbox/visibility", "POST", { face_ids: ids, hidden: hidden, ignore_state: ignoreState })
          .then(function () { if (!state.active) return; status.textContent = "状态已保存。"; return reload(); })
          .catch(function (error) { if (state.active) {
            if (error.status >= 500 || !error.status) setStale("保存结果暂时无法确认。请先刷新当前照片状态，再决定是否重试。");
            else status.textContent = error.status === 409 ? "人脸状态已变化，请刷新后重试。" : error.status === 422 ? "此人脸当前不符合该操作条件。" : error.message || "操作未完成。";
          } })
          .then(function () { temporary.disabled = excluded.disabled = false; });
      }
      temporary.addEventListener("click", function () { applyVisibility(Array.from(selected), true, "TEMPORARY"); });
      excluded.addEventListener("click", function () { applyVisibility(Array.from(selected), true, "EXCLUDED"); });
      clear.addEventListener("click", function () { selected.clear(); panel.querySelectorAll(".photo-face-select").forEach(function (box) { box.checked = false; }); });
      function group(title, items, canSelect, open) {
        var details = node("details", undefined, "photo-face-group"); details.open = Boolean(open);
        var summary = node("summary", title + " · " + items.length); details.append(summary);
        details.addEventListener("toggle", function () {
          if (details.dataset.loaded === "true" || !details.open) return;
          details.dataset.loaded = "true";
        items.forEach(function (face) {
            var card = node("article", undefined, "photo-face-card");
            card.dataset.faceId = face.face_id;
            var canWrite = face.source_detail !== false && face.write_eligible !== false;
            var image = node("img"); image.alt = "人脸裁剪"; image.loading = "lazy"; image.src = API + "/faces/" + encodeURIComponent(face.face_id) + "/thumbnail";
            card.append(image);
            var personName = face.assigned_person_name || (face.assigned_person_id ? "未命名的人" : "待整理");
            card.append(node("strong", personName));
            if (face.display_quality_reason) card.append(node("span", face.display_quality_reason, "hint"));
            if (canSelect && canWrite) {
              var box = node("input"); box.type = "checkbox"; box.className = "photo-face-select"; box.setAttribute("aria-label", "选择此待整理人脸");
              box.dataset.faceId = face.face_id; box.hidden = !batchMode;
              box.addEventListener("change", function () { if (box.checked) selected.add(face.face_id); else selected.delete(face.face_id); });
              card.append(box);
            }
            if (!canWrite) card.append(node("span", face.source_detail === false ? "识别更新待确认 · 只读" : "映射待确认 · 只读", "hint"));
            else if (face.assigned_person_id !== null && face.assigned_person_id !== undefined) {
              var remove = node("button", "移出人物"); remove.type = "button";
              remove.addEventListener("click", function () {
                remove.disabled = true;
                writeFace("/faces/" + encodeURIComponent(face.face_id) + "/assignment", "PUT", {
                  contract_version: "p3-face-correction-contracts.v1", request_id: remove.dataset.requestId || (remove.dataset.requestId = faceRequestId()), action: "unassign",
                  expected_revision: Number(face.control_revision || 0)
                }).then(reload).catch(function (error) { status.textContent = error.status === 409 ? "归属已变化，请刷新后重试。" : error.message || "移出失败。"; }).then(function () { remove.disabled = false; });
              }); card.append(remove);
              var personAlbum = node("a", "查看该人物相册"); personAlbum.href = "/persons?person_id=" + encodeURIComponent(face.assigned_person_id) + "&from_photo=photo"; card.append(personAlbum);
              var change = node("button", "更换人物"); change.type = "button";
              change.addEventListener("click", function () {
                var query = node("input"); query.type = "search"; query.placeholder = "搜索人物"; query.setAttribute("aria-label", "搜索更换目标人物");
                var find = node("button", "查找人物"); find.type = "button"; var choices = node("div", undefined, "photo-face-choices");
                find.addEventListener("click", function () { find.disabled = true; choices.replaceChildren();
                  request("/persons/browse?kind=all&sort=photos_desc&limit=20&q=" + encodeURIComponent(query.value.trim())).then(function (page) {
                    (page.persons || []).filter(function (person) { return Number(person.person_id) !== Number(face.assigned_person_id); }).forEach(function (person) {
                      var option = node("button", person.name || "未命名的人"); option.type = "button"; option.addEventListener("click", function () {
                        option.disabled = true; writeFace("/faces/" + encodeURIComponent(face.face_id) + "/assignment", "PUT", { contract_version: "p3-face-correction-contracts.v1", request_id: option.dataset.requestId || (option.dataset.requestId = faceRequestId()), action: "assign", target_person_id: person.person_id, expected_revision: Number(face.control_revision || 0) }).then(reload).catch(function (error) { if (error.status >= 500 || !error.status) setStale("更换结果暂时无法确认。请刷新当前照片状态。"); else status.textContent = error.status === 409 ? "归属已变化，请刷新后重试。" : error.message || "更换人物失败。"; });
                      }); choices.append(option);
                    });
                  }).catch(function (error) { status.textContent = error.message || "人物暂时无法读取。"; }).then(function () { find.disabled = false; });
                });
                card.append(query, find, choices);
                if (window.SearchHistory) {
                  window.SearchHistory.bindButton(query, find, "person-picker");
                }
              }); card.append(change);
            } else if (face.ignore_state) {
              var restore = node("button", "恢复"); restore.type = "button";
              restore.addEventListener("click", function () { restore.disabled = true; applyVisibility([face.face_id], false, face.ignore_state); }); card.append(restore);
            } else if (face.source_detail) {
              var query = node("input"); query.type = "search"; query.placeholder = "搜索人物"; query.setAttribute("aria-label", "搜索人物");
              var choices = node("div", undefined, "photo-face-choices"); var choose = node("button", "查找人物"); choose.type = "button";
              choose.addEventListener("click", function () {
                choose.disabled = true; choices.replaceChildren();
                request("/persons/browse?kind=all&sort=photos_desc&limit=20&q=" + encodeURIComponent(query.value.trim()))
                  .then(function (page) { (page.persons || []).forEach(function (person) { var option = node("button", person.name || "未命名的人"); option.type = "button"; option.addEventListener("click", function () {
                    option.disabled = true;
                    writeFace("/faces/" + encodeURIComponent(face.face_id) + "/assignment", "PUT", { contract_version: "p3-face-correction-contracts.v1", request_id: option.dataset.requestId || (option.dataset.requestId = faceRequestId()), action: "assign", target_person_id: person.person_id, expected_revision: Number(face.control_revision || 0) }).then(reload).catch(function (error) { if (error.status >= 500 || !error.status) setStale("指定结果暂时无法确认。请刷新当前照片状态。"); else status.textContent = error.status === 409 ? "归属已变化，请刷新后重试。" : error.message || "指定人物失败。"; });
                  }); choices.append(option); }); if (!(page.persons || []).length) choices.append(node("span", "没有找到人物。", "hint")); })
                  .catch(function (error) { status.textContent = error.message || "人物暂时无法读取。"; }).then(function () { choose.disabled = false; });
              });
              card.append(query, choose, choices);
              if (window.SearchHistory) {
                window.SearchHistory.bindButton(query, choose, "person-picker");
              }
              var create = node("button", "新建未命名人物"); create.type = "button";
              create.addEventListener("click", function () { create.disabled = true; writeFace("/faces/" + encodeURIComponent(face.face_id) + "/create-person", "POST", { contract_version: "p4-person-create-from-face.v1", request_id: create.dataset.requestId || (create.dataset.requestId = faceRequestId()), expected_control_revision: Number(face.control_revision || 0) }).then(reload).catch(function (error) { if (error.status >= 500 || !error.status) setStale("新建结果暂时无法确认。请刷新照片状态，不要使用新请求重复创建。"); else status.textContent = error.status === 409 ? "人脸状态已变化，请刷新后重试。" : error.message || "创建人物失败。"; }).then(function () { create.disabled = false; }); }); card.append(create);
              ["TEMPORARY", "EXCLUDED"].forEach(function (ignoreState) { var ignore = node("button", ignoreState === "TEMPORARY" ? "暂时忽略" : "明确排除"); ignore.type = "button"; ignore.addEventListener("click", function () { applyVisibility([face.face_id], true, ignoreState); }); card.append(ignore); });
            }
            details.append(card);
          });
        });
        return details;
      }
      panel.append(group("已归属", assigned, false, false), group("待整理", pending, true, false));
      var ignoredDetails = node("details", undefined, "photo-face-group");
      ignoredDetails.append(node("summary", "已忽略 · " + ignored.length));
      ignoredDetails.addEventListener("toggle", function () {
        if (!ignoredDetails.open || ignoredDetails.dataset.loaded === "true") return;
        ignoredDetails.dataset.loaded = "true";
        ignoredDetails.append(group("暂时忽略", ignored.filter(function (face) { return face.ignore_state === "TEMPORARY"; }), false, false));
        ignoredDetails.append(group("明确排除", ignored.filter(function (face) { return face.ignore_state === "EXCLUDED"; }), false, false));
      });
      panel.append(ignoredDetails, status);
    });
    section.append(toggle, panel);
  }
  function renderPeople(host, assetId, state) {
    var section = host.parentElement || host.parentNode;
    function paint(body, confirmsCurrentWrite) {
      if (!state.active) return;
      if (confirmsCurrentWrite) state.faceUncertain = false;
      host.replaceChildren();
      Array.prototype.slice.call(section.children).filter(function (item) { return item.className === "photo-face-manager-toggle" || item.className === "photo-face-manager"; }).forEach(function (item) { item.remove(); });
      function reload() {
        var writeVersion = state.faceWriteVersion, readVersion = ++state.faceReadVersion, noWriteAtStart = state.faceWrites === 0;
        return request("/assets/" + encodeURIComponent(assetId) + "/faces", state.readController && state.readController.signal).then(function (body) {
          if (noWriteAtStart && writeVersion === state.faceWriteVersion && readVersion === state.faceReadVersion && state.faceWrites === 0) paint(body, true);
        });
      }
      renderFaceManager(section, assetId, state, body, reload);
      if (typeof state.onFaces === "function") state.onFaces(Number(assetId), body);
      var byPerson = new Map();
      (body.faces || []).forEach(function (face) {
        if (face.assigned_person_id !== null && face.assigned_person_id !== undefined && !byPerson.has(String(face.assigned_person_id))) byPerson.set(String(face.assigned_person_id), face);
      });
      if (!byPerson.size) {
        host.textContent = body.has_more
          ? "前 200 张人脸中还没有已归属人物；还有更多人脸待检查。"
          : "这张照片里还没有已归属的人物。";
        return;
      }
      var entries = Array.from(byPerson.entries()).map(function (entry) {
        return { face: entry[1], person: { person_id: entry[0], canonical_person_id: entry[0], name: entry[1].assigned_person_name,
          avatar_face_id: entry[1].assigned_person_avatar_face_id, asset_count: entry[1].assigned_person_asset_count } };
      });
      return Promise.resolve().then(function () {
        if (!state.active) return;
        var canonicalIds = new Set();
        entries.sort(function (a, b) {
          return Number((b.person || {}).asset_count || 0) - Number((a.person || {}).asset_count || 0)
            || Number((a.person || {}).canonical_person_id || (a.person || {}).person_id || a.face.assigned_person_id)
             - Number((b.person || {}).canonical_person_id || (b.person || {}).person_id || b.face.assigned_person_id);
        }).forEach(function (entry) {
          var face = entry.face, person = entry.person || {};
          var id = Number(person.canonical_person_id || person.person_id || face.assigned_person_id);
          if (!Number.isSafeInteger(id) || id < 1) return;
          if (canonicalIds.has(id)) return;
          canonicalIds.add(id);
          var label = person.name || face.assigned_person_name || "未命名的人";
          var avatar = /^[a-f0-9]{64}$/.test(String(person.avatar_face_id || ""))
            ? API + "/faces/" + person.avatar_face_id + "/thumbnail" : face.thumbnail_url;
          var button = node("button", undefined, "photo-info-person"); button.type = "button";
          button.setAttribute("aria-label", "查看" + label + "的照片");
          var image = node("img"); image.alt = ""; image.loading = "lazy"; image.src = avatar || "";
          image.addEventListener("error", function () { if (avatar !== face.thumbnail_url && face.thumbnail_url) { image.src = face.thumbnail_url; avatar = face.thumbnail_url; } else image.hidden = true; });
          button.append(image, node("span", label));
          button.addEventListener("click", function () {
            if (typeof state.onPerson === "function") { state.onPerson(id); return; }
            window.location.href = "/persons?person_id=" + encodeURIComponent(id) + "&from_photo=photo";
          });
          host.append(button);
        });
        if (body.has_more) host.append(node("p", "只检查了接口返回的人脸范围，人物按有效归属去重。", "hint"));
      });
    }
    return request("/assets/" + encodeURIComponent(assetId) + "/faces", state.readController && state.readController.signal).then(paint);
  }
  function render(host, assetId, options) {
    var prior = mounts.get(host);
    if (prior) prior.dispose();
    var state = { active: true, map: null, mapView: options && options.mapView, locationSession: options && options.locationSession, seq: ++serial, onPerson: options && options.onPerson,
      onFaces: options && options.onFaces, onFacesError: options && options.onFacesError,
      onFacesChanged: options && options.onFacesChanged, canFaceWrite: options && options.canFaceWrite,
      faceWrites: 0, faceWriteVersion: 0, faceReadVersion: 0, faceUncertain: false, scopeUncertain: false,
      readController: typeof window.AbortController === "function" ? new window.AbortController() : null };
    var seq = state.seq;
    var disclosure = node("details", undefined, "photo-info-details");
    disclosure.open = true;
    var summary = node("summary", "照片信息");
    summary.className = "photo-info-summary";
    var content = node("div", undefined, "photo-info-content");
    disclosure.append(summary, content);
    host.replaceChildren(disclosure);
    content.append(node("p", "正在读取照片信息…", "hint"));
    function current() { return state.active && seq === state.seq && host.isConnected; }
    (options && options.detail ? Promise.resolve(options.detail) : request("/assets/" + encodeURIComponent(assetId), state.readController && state.readController.signal)).then(function (detail) {
      if (!current()) return;
      if (options && typeof options.onDetail === "function") options.onDetail(detail);
      content.replaceChildren();
      var title = node("h3", fileName((detail.locations || []).filter(function (x) { return x.availability === "PRESENT"; })[0] || (detail.locations || [])[0], assetId)); content.append(title);
      var list = node("dl", undefined, "photo-info-facts");
      addField(list, "分辨率", detail.width && detail.height ? detail.width + " × " + detail.height + " 像素" : null);
      addField(list, "格式", detail.format ? String(detail.format).toUpperCase() : null);
      if (detail.media_type === "video" && detail.video) {
        var vf = detail.video;
        addField(list, "编码", vf.video_codec ? String(vf.video_codec).toUpperCase() : null);
        addField(list, "时长", vf.duration_ms != null ? (Number(vf.duration_ms) / 1000).toFixed(1) + " 秒" : null);
        addField(list, "帧率", vf.fps_num && vf.fps_den ? (vf.fps_num / vf.fps_den).toFixed(2) + " fps" : null);
      }
      addField(list, "大小", bytes(detail.byte_size));
      var taken = detail.taken_time || null;
      var effective = detail.effective_time || null;
      if (effective) {
        var estimated = effective.source === "FILE_CREATION" || effective.source === "FILE_MTIME";
        addField(list, estimated ? "推定时间" : effective.source === "CAPTURE" ? "拍摄时间" : "时间", effective.value ? window.AIPhotoTime.format(effective.value) :
          (effective.state === "PENDING" ? "时间待处理" : "未知时间"));
        if (estimated) addField(list, "来源", effective.source === "FILE_CREATION" ? "文件创建时间" : "文件修改时间");
        if (taken && taken.taken_at && taken.label !== "capture")
          addField(list, taken.time_source === "EXIF_ROOT" ? "EXIF 根时间（参考）" : "文件时间（参考）", window.AIPhotoTime.format(taken.taken_at));
      } else {
        var pendingVideoTime = detail.media_type === "video" && !(taken && taken.label === "capture" && taken.taken_at);
        addField(list, "时间", pendingVideoTime ? "时间待处理" : taken && taken.taken_at ? (taken.label === "capture" ? "拍摄时间 " : "文件时间 ") + window.AIPhotoTime.format(taken.taken_at) : null);
      }
      addField(list, "相机", taken && taken.camera);
      content.append(list);
      if (window.PhotoTags) {
        var tagSection = node("section", undefined, "photo-info-tags"), tagRows = node("div"), tagStatus = node("p", "", "hint");
        var tagSeq = 0, tagLibrary = null, tagAfter = null;
        var tagMore = node("button", "加载更多标签"); tagMore.type = "button"; tagMore.hidden = true;
        var tagEdit = node("button", "编辑标签"); tagEdit.type = "button"; tagEdit.disabled = true;
        tagSection.append(node("h3", "标签"), tagStatus, tagRows, tagMore, tagEdit); content.append(tagSection);
        function setTagSaving(saving) {
          if (!current() || (saving && state.tagSaving)) return false;
          state.tagSaving = saving;
          tagEdit.disabled = saving || !tagLibrary;
          tagMore.disabled = saving;
          if (saving) tagStatus.textContent = "正在保存…";
          return true;
        }
        function loadTags(reset) {
          var turn = ++tagSeq, cursor = reset ? 0 : tagAfter;
          if (reset) { tagRows.replaceChildren(); tagLibrary = null; tagEdit.disabled = true; }
          tagMore.hidden = true; tagStatus.textContent = "正在读取标签…";
          request("/tags/assets/" + encodeURIComponent(assetId) + "?after=" + encodeURIComponent(cursor) + "&limit=50", state.readController && state.readController.signal).then(function (page) {
            if (!current() || turn !== tagSeq) return;
            if (tagLibrary && String(tagLibrary) !== String(page.library_id)) { tagStatus.textContent = "图库已变化，请重新打开照片。"; return; }
            tagLibrary = page.library_id; tagEdit.disabled = state.tagSaving || !tagLibrary;
            (page.items || []).forEach(function (item) {
              var row = node("p"), link = node("a", item.name);
              link.addEventListener("click", function (event) {
                if (mount.isNavigationBlocked()) event.preventDefault();
              });
              link.href = "/?view=themes&tag=" + encodeURIComponent(item.tag_id) + "&library=" + encodeURIComponent(tagLibrary);
              var generation = String((window.location && window.location.search) || "").match(/(?:^|[?&])mws_generation=([^&]*)/);
              if (generation && generation[1]) link.href += "&mws_generation=" + generation[1];
              var source = item.decision === "EXCLUDE" ? "已排除" : item.kind !== "SYSTEM" ?
                "我的标签" : item.source === "USER" ? "人工加入" : "自动识别";
              row.append(link, node("span", source, "hint"),
                window.PhotoTags.correction(item, assetId, tagLibrary, current, tagStatus, setTagSaving));
              tagRows.append(row);
            });
            tagAfter = page.next_after; tagMore.hidden = tagAfter == null;
            tagStatus.textContent = tagRows.children.length ? "" : "这张照片还没有标签。";
          }).catch(function () { if (current() && turn === tagSeq) tagStatus.textContent = "标签暂时无法读取。"; });
        }
        tagMore.addEventListener("click", function () { if (tagAfter != null) loadTags(false); });
        tagEdit.addEventListener("click", function () {
          if (current() && !state.tagSaving && window.PhotoTags) {
            state.tagEditor = window.PhotoTags.edit([assetId], {libraryId:tagLibrary, isCurrent:current});
          }
        });
        state.onTagsChanged = function (event) {
          var d = event.detail || {};
          if (d.stale) return;
          if (current() && (!tagLibrary || String(d.libraryId) === String(tagLibrary)) && (!d.assetIds || !d.assetIds.length || d.assetIds.some(function (id) { return String(id) === String(assetId); }))) loadTags(true);
        };
        window.addEventListener("photo-tags-changed", state.onTagsChanged); loadTags(true);
      }
      var pathSection = node("section", undefined, "photo-info-paths"); pathSection.append(node("h3", "文件位置"));
      var locations = (detail.locations || []).slice().sort(function (a, b) { return (a.availability === "PRESENT" ? 0 : 1) - (b.availability === "PRESENT" ? 0 : 1); });
      if (!locations.length) pathSection.append(node("p", "没有登记文件位置。", "hint"));
      var status = node("p", "", "hint");
      locations.forEach(function (location) {
        var row = node("div", undefined, "photo-info-location");
        row.append(node("strong", (location.source_display_name || ("来源 #" + location.source_id)) + " · " + (location.availability === "PRESENT" ? "在库" : "不可用")));
        var relative = node("p", location.relative_path || "（无相对路径）", "photo-info-relative"); row.append(relative);
        var actions = node("div", undefined, "photo-info-location-actions"); row.append(actions);
        if (location.availability === "PRESENT") {
          var openOriginal = node("button", detail.media_type === "video" ? "使用 Windows 默认播放器打开原视频" : "系统打开原图", "photo-info-local-action"); openOriginal.type = "button";
          openOriginal.addEventListener("click", function () {
            localAction(assetId, location.location_id, "open", openOriginal, status, current);
          });
          var revealFile = node("button", "定位文件位置", "photo-info-local-action"); revealFile.type = "button";
          revealFile.addEventListener("click", function () {
            localAction(assetId, location.location_id, "reveal", revealFile, status, current);
          });
          var localWindows = typeof navigator !== "undefined" && /Windows/i.test(navigator.userAgent || "") &&
            /^(127\.0\.0\.1|localhost|\[::1\])$/.test(window.location.hostname);
          if (detail.media_type !== "video" || localWindows) actions.append(openOriginal);
          actions.append(revealFile);
        }
        sourceRoot(location.source_id).then(function (root) {
          if (!current()) return;
          var complete = safePath(root, location.relative_path);
          if (!complete) { row.append(node("p", "来源路径暂不可用；以上为相对路径。", "hint")); return; }
          var path = node("p", complete, "photo-info-full-path"); path.tabIndex = 0; row.insertBefore(path, actions);
          var copy = node("button", "复制路径"); copy.type = "button"; copy.addEventListener("click", function () { copyPath(complete, copy, status); }); actions.append(copy);
        }).catch(function () { if (current()) row.append(node("p", "完整路径暂不可用；以上为相对路径。", "hint")); });
        pathSection.append(row);
      });
      pathSection.append(status); content.append(pathSection);
      var ocrSection = null, ocrRequestSeq = 0, ocrResizeObserver = null;
      state.disposeOcr = function () { if (ocrResizeObserver) ocrResizeObserver.disconnect(); ocrResizeObserver = null; };
      function loadOcrText() {
        var requestSeq = ++ocrRequestSeq;
        request("/assets/" + encodeURIComponent(assetId) + "/ocr-text").then(function (result) {
          if (!current() || requestSeq !== ocrRequestSeq) return;
          if (result.status === "none") {
            if (ocrSection) { ocrSection.remove(); ocrSection = null; }
            return;
          }
          if (!ocrSection) ocrSection = node("section", undefined, "photo-info-ocr");
          ocrSection.replaceChildren(node("h3", "图片文字"));
          if (result.status !== "available" || typeof result.text !== "string" || !result.text.trim()) {
            ocrSection.append(node("p", "识别文字暂时无法读取。", "hint"));
            var retry = node("button", "重试"); retry.type = "button";
            retry.addEventListener("click", loadOcrText); ocrSection.append(retry);
            if (!ocrSection.isConnected) content.append(ocrSection);
            return;
          }
          var originalText = result.text;
          var body = node("pre", originalText, "photo-info-ocr-text");
          ocrSection.append(body);
          if (result.truncated) ocrSection.append(node("p", "识别文字较长，仅显示部分。", "hint"));
          var copyStatus = node("p", "", "hint"); copyStatus.setAttribute("role", "status");
          var copy = node("button", result.truncated ? "复制完整文字" : "复制文字"); copy.type = "button";
          function fallbackCopy() {
            if (!current() || requestSeq !== ocrRequestSeq) return;
            var input = node("textarea", undefined, "photo-info-copy-fallback");
            input.value = originalText; input.setAttribute("aria-label", "选择并复制识别文字");
            copy.after(input); input.focus(); input.select(); copyStatus.textContent = "自动复制失败，请手动复制选中的文字。";
          }
          copy.addEventListener("click", function () {
            if (!current() || requestSeq !== ocrRequestSeq || copy.disabled) return;
            function copyLoadedText() {
              if (!current() || requestSeq !== ocrRequestSeq) return;
              if (navigator.clipboard && navigator.clipboard.writeText) {
                navigator.clipboard.writeText(originalText).then(function () {
                  if (current() && requestSeq === ocrRequestSeq) copyStatus.textContent = "识别文字已复制。";
                }).catch(fallbackCopy);
              } else fallbackCopy();
            }
            if (!result.truncated) { copyLoadedText(); return; }
            copy.disabled = true; copyStatus.textContent = "正在读取完整文字…";
            request("/assets/" + encodeURIComponent(assetId) + "/ocr-text?full=true").then(function (full) {
              if (!current() || requestSeq !== ocrRequestSeq) return;
              if (full.status !== "available" || full.truncated || typeof full.text !== "string") throw new Error("OCR unavailable");
              originalText = full.text; result.truncated = false; copyLoadedText();
            }).catch(function () {
              if (current() && requestSeq === ocrRequestSeq) copyStatus.textContent = "完整文字暂时无法读取，请重试。";
            }).finally(function () { if (current() && requestSeq === ocrRequestSeq) copy.disabled = false; });
          });
          ocrSection.append(copy, copyStatus);
          if (!ocrSection.isConnected) content.append(ocrSection);
          var expandText = node("button", "展开"); expandText.type = "button";
          expandText.hidden = true; expandText.setAttribute("aria-expanded", "false");
          function updateOcrDisclosure() {
            if (!current() || requestSeq !== ocrRequestSeq) return;
            expandText.hidden = expandText.getAttribute("aria-expanded") !== "true" && body.scrollHeight <= body.clientHeight;
          }
          expandText.addEventListener("click", function () {
            var expanded = expandText.getAttribute("aria-expanded") === "true";
            body.classList.toggle("is-expanded", !expanded);
            expandText.setAttribute("aria-expanded", String(!expanded));
            expandText.textContent = expanded ? "展开" : "收起";
            if (expanded) updateOcrDisclosure();
          });
          body.after(expandText);
          disclosure.addEventListener("toggle", updateOcrDisclosure);
          state.disposeOcr();
          if (typeof ResizeObserver !== "undefined") { ocrResizeObserver = new ResizeObserver(updateOcrDisclosure); ocrResizeObserver.observe(body); }
          updateOcrDisclosure();
        }).catch(function () {
          if (!current() || requestSeq !== ocrRequestSeq) return;
          if (!ocrSection) ocrSection = node("section", undefined, "photo-info-ocr");
          ocrSection.replaceChildren(node("h3", "图片文字"), node("p", "识别文字暂时无法读取。", "hint"));
          var retry = node("button", "重试"); retry.type = "button";
          retry.addEventListener("click", loadOcrText); ocrSection.append(retry);
          if (!ocrSection.isConnected) content.append(ocrSection);
        });
      }
      if (detail.media_type !== "video") {
        var people = node("section", undefined, "photo-info-people"); people.append(node("h3", "照片中的人物"));
        var peopleRows = node("div", undefined, "photo-info-people-list"); people.append(peopleRows); content.append(people);
        if (!(options && options.people === false)) {
        var correctPeople = node("a", "更正这张照片中的人脸");
        correctPeople.href = "/persons?asset_id=" + encodeURIComponent(assetId); people.append(correctPeople);
        var reviewNote = node("div"); people.append(reviewNote);
        var reviewRequestSeq = 0;
        function loadReviewNote() {
          var reviewSeq = ++reviewRequestSeq;
          reviewNote.textContent = "";
          request("/assets/" + encodeURIComponent(assetId) + "/face-review?limit=1").then(function (page) {
            if (!current() || reviewSeq !== reviewRequestSeq) return;
            if ((page.groups || []).length) {
              var review = node("a", "这张照片有识别更新待确认");
              review.href = "/persons?asset_id=" + encodeURIComponent(assetId) + "#panel-mappings"; reviewNote.append(review);
            }
          }).catch(function () {
            if (!current() || reviewSeq !== reviewRequestSeq) return;
            var retry = node("button", "重试读取识别更新提示"); retry.type = "button";
            retry.addEventListener("click", loadReviewNote); reviewNote.append(retry);
          });
        }
        loadReviewNote();
        }
        renderPeople(peopleRows, assetId, state).catch(function (error) {
          if (!current()) return;
          peopleRows.replaceChildren(node("p", "人物信息暂时无法读取。", "hint"));
          if (typeof state.onFacesError === "function") state.onFacesError(Number(assetId), error);
        });
      }
      request("/map/assets?asset_id=" + encodeURIComponent(assetId) + "&limit=1").then(function (members) {
        if (!current() || !members || members.total !== 1) return;
        return request("/assets/" + encodeURIComponent(assetId) + "/geo").then(function (geo) {
          if (!current()) return;
          var point = geo.normalized_wgs84;
          if (geo.status !== "VALID" || geo.input_revision !== detail.sha256 || !["WGS84", "ASSUMED_WGS84"].includes(geo.datum_status) || !point) return;
          var lat = Number(point.latitude), lon = Number(point.longitude);
          if (!isFinite(lat) || !isFinite(lon) || lat < -90 || lat > 90 || lon < -180 || lon > 180) return;
          showMap(content, { latitude: lat, longitude: lon, admin_names: members.assets && members.assets[0] && members.assets[0].admin_names }, assetId, state);
        });
      }).catch(function () { if (current()) content.append(node("p", "GPS 信息暂时无法读取。", "hint")); });
      if (detail.media_type !== "video") loadOcrText();
    }).catch(function (error) { if (current()) { if (options && options.onDetailError) options.onDetailError(error); content.replaceChildren(node("p", "照片信息暂时无法读取。" + (error.status === 401 ? "请重新打开本机应用。" : ""), "error")); } });
    var mount = { getMapView: function () {
      if (!state.map || !state.map.getCenter || !state.map.getZoom) return null;
      var center = state.map.getCenter(), zoom = Number(state.map.getZoom());
      return center && [Number(center.lng), Number(center.lat), zoom].every(Number.isFinite) ? {engine:state.mapEngine,lng:Number(center.lng),lat:Number(center.lat),zoom:zoom} : null;
    }, isNavigationBlocked: function () {
      return Boolean(state.tagSaving || (state.tagEditor && state.tagEditor.open) ||
        state.faceWrites > 0 || state.faceUncertain || state.scopeUncertain);
    }, dispose: function (preserveReverse) {
      state.active = false;
      state.seq++;
      if (state.tagEditor && state.tagEditor.open) state.tagEditor.close();
      if (state.onTagsChanged) window.removeEventListener("photo-tags-changed", state.onTagsChanged);
      if (state.readController) state.readController.abort();
      if (state.disposeOcr) state.disposeOcr(); disposeMap(state, preserveReverse);
      if (mounts.get(host) === mount) mounts.delete(host);
    } };
    mounts.set(host, mount);
    return mount;
  }
  function renderAdvanced(body, assetId, advanced) {
    var MEDIA_STATE_TEXT = {ready:"已生成", pending:"待生成", source_missing:"原文件不可用", failed:"生成失败", unsupported:"格式暂不支持"};
    var TIME_SOURCE_TEXT = {EXIF_ORIGINAL:"EXIF 原始时间", EXIF_DIGITIZED:"EXIF 数字化时间", EXIF_ROOT:"EXIF 根时间（文件时间）", FILE_MTIME:"文件修改时间"};
    function element(tag, className, value) { return node(tag, value, className); }
    function safeText(value) { return /(?:[A-Za-z]:[\\/])|(?:\\\\[^\s'"])/.test(String(value || "")) ? "错误详情包含本机路径，已省略。" : String(value || ""); }
  function formatMoment(milliseconds) {
    var value = Number(milliseconds);
    if (!isFinite(value) || value <= 0) {
      return "未知";
    }
    var moment = new Date(value);
    if (isNaN(moment.getTime())) {
      return "未知";
    }
    return moment.toLocaleString("zh-CN", { hour12: false });
  }

  function formatBytes(value) {
    var size = Number(value);
    if (!isFinite(size) || size < 0) {
      return "未知";
    }
    var units = ["B", "KiB", "MiB", "GiB"];
    var index = 0;
    while (size >= 1024 && index < units.length - 1) {
      size = size / 1024;
      index += 1;
    }
    return (index === 0 ? size : size.toFixed(1)) + " " + units[index];
  }

  function offsetText(minutes) {
    if (minutes === null || minutes === undefined) {
      return "";
    }
    var value = Number(minutes);
    if (!isFinite(value)) {
      return "";
    }
    var sign = value < 0 ? "-" : "+";
    var absolute = Math.abs(value);
    var hours = Math.floor(absolute / 60);
    var rest = Math.round(absolute % 60);
    var pad = function (part) {
      return (part < 10 ? "0" : "") + part;
    };
    return "（" + sign + pad(hours) + ":" + pad(rest) + "）";
  }

  function buildLocationTable(locations) {
    var table = element("table");
    var head = element("thead");
    var headRow = element("tr");
    ["来源", "相对路径", "可用性（最近扫描）", "大小", "修改时间"].forEach(function (label) {
      var cell = element("th", null, label);
      cell.scope = "col";
      headRow.appendChild(cell);
    });
    head.appendChild(headRow);
    table.appendChild(head);
    var body = element("tbody");
    if (!locations.length) {
      var empty = element("tr");
      var cell = element("td", null, "没有登记任何位置。");
      cell.colSpan = 5;
      empty.appendChild(cell);
      body.appendChild(empty);
    }
    locations.forEach(function (location) {
      var row = element("tr");
      row.appendChild(
        element("td", null, location.source_display_name || "#" + location.source_id)
      );
      row.appendChild(element("td", null, location.relative_path));
      row.appendChild(
        element(
          "td",
          null,
          location.availability === "PRESENT"
            ? "在库"
            : location.availability === "MISSING"
              ? "缺失"
              : location.availability
        )
      );
      row.appendChild(element("td", null, formatBytes(location.size)));
      row.appendChild(element("td", null, formatMoment(Number(location.mtime_ns) / 1000000)));
      body.appendChild(row);
    });
    table.appendChild(body);
    return table;
  }

    var facts = element("section", "detail-section");
    facts.appendChild(element("h3", null, "身份与时间"));
    var factsList = element("dl", "media-list");
    [
      ["资产编号", "#" + body.asset_id],
      ["内容指纹", body.sha256],
      ["字节数", formatBytes(body.byte_size)],
      ["加入时间", formatMoment(body.created_at) + "（入库时间，不是拍摄时间）"],
      [
        "图库记录（最近一次扫描）",
        body.availability === "missing" ? "原文件不可用" : "在库",
      ],
      ["位置数量", String(body.location_count)],
    ].forEach(function (pair) {
      factsList.appendChild(element("dt", null, pair[0]));
      factsList.appendChild(element("dd", null, pair[1]));
    });
    facts.appendChild(factsList);
    advanced.appendChild(facts);

    var capture = element("section", "detail-section");
    capture.appendChild(element("h3", null, "拍摄时间（EXIF）"));
    var captureList = element("dl", "media-list");
    var time = body.taken_time || null;
    var videoTimePending = body.media_type === "video" && (!body.effective_time || body.effective_time.state === "PENDING") && !(time && time.label === "capture" && time.taken_at);
    [
      [
        "结论",
        videoTimePending ? "时间待处理" : time === null
          ? "未抽取（或本程序不信任当前规则版本的既有结果）"
          : time.label === "capture"
            ? "拍摄时间"
            : "文件时间（不是拍摄时间）",
      ],
      ["规范化墙上时间", time === null || !time.taken_at ? "（无）" : String(time.taken_at)],
      [
        "记录时区",
        time === null || time.timezone_offset_minutes === null
          ? "文件未记录（不会显示或推断为 UTC）"
          : offsetText(time.timezone_offset_minutes),
      ],
      [
        "来源",
        time === null
          ? "（无）"
          : TIME_SOURCE_TEXT[time.time_source] || String(time.time_source || "未知"),
      ],
      ["置信度", time === null ? "（无）" : String(time.time_confidence || "未知")],
      ["相机", time === null || !time.camera ? "（无记录）" : String(time.camera)],
      [
        "排序键（civil key）",
        time === null || time.taken_at_sort === null || time.taken_at_sort === undefined
          ? "（无，排在拍摄时间列表末尾）"
          : String(time.taken_at_sort),
      ],
    ].forEach(function (pair) {
      captureList.appendChild(element("dt", null, pair[0]));
      captureList.appendChild(element("dd", null, pair[1]));
    });
    capture.appendChild(captureList);
    capture.appendChild(
      element(
        "p",
        "hint",
        "原始 EXIF 时间文本不会通过接口返回；这里显示的是规范化后的墙上时间，排序键也不是 UTC 时刻。"
      )
    );
    advanced.appendChild(capture);

    var locations = element("section", "detail-section");
    locations.appendChild(element("h3", null, "全部文件位置"));
    locations.appendChild(buildLocationTable(body.locations || []));
    var openOriginal = element("p");
    var link = element("a", null, "打开原图");
    link.href = API + "/assets/" + encodeURIComponent(assetId) + "/original";
    var workspaceGenerationMatch = String((window.location && window.location.search) || "").match(/(?:^|[?&])mws_generation=([^&]*)/);
    var workspaceGeneration = workspaceGenerationMatch ? decodeURIComponent(workspaceGenerationMatch[1]) : "";
    if (workspaceGeneration) link.href += "?mws_generation=" + encodeURIComponent(workspaceGeneration);
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    openOriginal.appendChild(link);
    openOriginal.appendChild(
      element(
        "span",
        "hint",
        "（同源导航，浏览器会带上会话 cookie；原文件不可用时显示结构化错误）"
      )
    );
    locations.appendChild(openOriginal);
    advanced.appendChild(locations);

    var media = element("section", "detail-section");
    media.appendChild(element("h3", null, "产物状态"));
    var mediaList = element("dl", "media-list");
    var kinds = Object.keys(body.media || {});
    if (!kinds.length) {
      mediaList.appendChild(element("dt", null, "（无）"));
      mediaList.appendChild(element("dd", null, "没有登记任何产物类型。"));
    }
    kinds.forEach(function (kind) {
      var item = body.media[kind] || {};
      var label = kind === "thumbnail" ? "缩略图" : kind === "preview" ? "预览" : kind === "video_poster" ? "视频封面" : kind === "video_metadata" ? "视频元数据" : kind;
      mediaList.appendChild(element("dt", null, body.media_type === "video" ? label : label + "（" + item.processor_id + "）"));
      var detail =
        (kind === "video_metadata" && item.state === "ready" ? "已解析" : (MEDIA_STATE_TEXT[item.state] || item.state)) +
        (item.code ? "：代码 " + item.code : "") +
        (item.message ? "（" + safeText(item.message) + "）" : "");
      mediaList.appendChild(element("dd", null, detail));
    });
    media.appendChild(mediaList);
    advanced.appendChild(media);
  }
  // UTC methods here are calendar arithmetic on civil fields, not an instant conversion.
  function contextBounds(value, kind) {
    var match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.(\d{1,3}))?$/.exec(String(value || ""));
    if (!match) return null;
    var civil = new Date(0);
    civil.setUTCFullYear(Number(match[1]), Number(match[2]) - 1, Number(match[3]));
    civil.setUTCHours(Number(match[4]), Number(match[5]), Number(match[6]), Number((match[7] || "").padEnd(3, "0")));
    if (civil.getUTCFullYear() !== Number(match[1]) || civil.getUTCMonth() !== Number(match[2]) - 1 || civil.getUTCDate() !== Number(match[3])) return null;
    var center = civil.getTime(), span = kind === "30m" ? 1800000 : 7200000;
    if (kind === "day") { civil.setUTCHours(0, 0, 0, 0); center = civil.getTime(); }
    function format(ms) {
      var d = new Date(ms), year = d.getUTCFullYear();
      if (year < 1 || year > 9999) return null;
      return String(year).padStart(4, "0") + "-" + String(d.getUTCMonth()+1).padStart(2, "0") + "-" + String(d.getUTCDate()).padStart(2, "0") + "T" + String(d.getUTCHours()).padStart(2, "0") + ":" + String(d.getUTCMinutes()).padStart(2, "0") + ":" + String(d.getUTCSeconds()).padStart(2, "0") + "." + String(d.getUTCMilliseconds()).padStart(3, "0");
    }
    return {capture_from: format(kind === "day" ? center : center - span), capture_to_exclusive: format(kind === "day" ? center + 86400000 : center + span)};
  }
  function preferredContextFolder(folders, context) {
    if (!context || context.sourceId == null || typeof context.path !== "string") return null;
    return folders.find(function (folder) {
      return String(folder.source_id) === String(context.sourceId) && folder.path === context.path;
    }) || null;
  }
  function open(assetId, options) {
    options = options || {};
    var dialog = node("dialog", undefined, "photo-viewer-dialog");
    var heading = node("header", undefined, "photo-viewer-heading");
    var title = node("h2", options.title || "查看照片"); title.id = "photo-viewer-title-" + (++serial);
    heading.append(title);
    var headingActions = node("div", undefined, "photo-viewer-heading-actions");
    var fullDetails = node("button", "完整详情", "photo-viewer-details"); fullDetails.type = "button";
    fullDetails.setAttribute("aria-label", "打开当前照片的完整详情");
    var similarSearch = node("button", undefined, "photo-viewer-similar"); similarSearch.type = "button";
    similarSearch.setAttribute("aria-label", "查找与当前照片相似的照片");
    similarSearch.title = "找相似照片";
    var similarIcon = svgIcon("search", "photo-viewer-similar-icon");
    similarSearch.append(similarIcon, node("span", "找相似照片", "photo-viewer-similar-label"));
    var favoriteButton = node("button", null, "photo-viewer-favorite"); favoriteButton.type = "button"; favoriteButton.appendChild(svgIcon("heart", "photo-viewer-control-icon"));
    favoriteButton.disabled = true;
    favoriteButton.setAttribute("aria-pressed", "false");
    favoriteButton.setAttribute("aria-label", "正在读取收藏状态");
    var photoCollectionButton = node("button", null, "photo-viewer-collection"); photoCollectionButton.type = "button"; photoCollectionButton.appendChild(svgIcon("collection-add", "photo-viewer-control-icon"));
    photoCollectionButton.title = "加入合集"; photoCollectionButton.setAttribute("aria-label", "加入合集");
    var liveButton = node("button", null, "photo-viewer-live"); liveButton.type = "button"; liveButton.append(svgIcon("play", "photo-viewer-control-icon"), node("span", "Live")); liveButton.hidden = true;
    var cleanupButton = node("button", "清理此失效记录"); cleanupButton.type = "button"; cleanupButton.hidden = true;
    headingActions.append(cleanupButton);
    headingActions.append(liveButton);
    var contextMenu = node("details", undefined, "photo-viewer-context");
    var contextSummary = node("summary", "关联浏览"); contextMenu.append(contextSummary);
    var contextActions = node("div", undefined, "photo-viewer-context-actions"); contextMenu.append(contextActions);
    var contextMessage = node("p", "正在读取照片信息…"); contextMessage.setAttribute("role", "status");
    var contextTimes = [["30m", "前后各 30 分钟"], ["2h", "前后各 2 小时"], ["day", "当天拍摄"]].map(function (entry) {
      var button = node("button", entry[1]); button.type = "button"; button.disabled = true; button.dataset.contextKind = entry[0]; contextActions.append(button); return button;
    });
    var contextFolder = node("button", "同一文件夹"); contextFolder.type = "button"; contextActions.append(contextFolder, contextMessage);
    headingActions.append(contextMenu);
    headingActions.append(similarSearch);
    headingActions.append(favoriteButton);
    headingActions.append(photoCollectionButton);
    headingActions.append(fullDetails);
    var close = node("button", null, "photo-viewer-close"); close.type = "button"; close.appendChild(svgIcon("close", "photo-viewer-control-icon")); close.title = "关闭照片预览";
    close.setAttribute("aria-label", "关闭照片预览"); headingActions.append(close); heading.append(headingActions);
    var layout = node("div", undefined, "photo-viewer-layout");
    var figure = node("figure", undefined, "photo-viewer-figure");
    var stage = node("div", undefined, "photo-viewer-stage");
    var image = node("img"); image.alt = options.alt || "照片大图";
    var video = node("video", undefined, "photo-viewer-video"); video.controls = true; video.preload = "metadata"; video.hidden = true;
    var imageNote = node("figcaption", "", "photo-viewer-image-note"); imageNote.setAttribute("role", "status");
    stage.append(image, video); figure.append(stage, imageNote);
    var controls = node("div", undefined, "photo-viewer-controls");
    var zoomOut = node("button", null); zoomOut.appendChild(svgIcon("minus", "photo-viewer-control-icon")); zoomOut.type = "button"; zoomOut.setAttribute("aria-label", "缩小预览"); zoomOut.disabled = true;
    var fit = node("button", "适合窗口"); fit.type = "button"; fit.disabled = true;
    var actual = node("button", "预览 100%"); actual.type = "button"; actual.disabled = true;
    var zoomIn = node("button", null); zoomIn.appendChild(svgIcon("plus", "photo-viewer-control-icon")); zoomIn.type = "button"; zoomIn.setAttribute("aria-label", "放大预览"); zoomIn.disabled = true;
    var zoomLabel = node("span", "读取尺寸中…", "photo-viewer-zoom-label"); zoomLabel.setAttribute("role", "status");
    controls.append(zoomOut, fit, actual, zoomIn, zoomLabel);
    if (options.navigation) {
      var previous = node("button", "上一张"); previous.insertBefore(svgIcon("arrow-left", "photo-viewer-control-icon"), previous.firstChild); previous.type = "button";
      var position = node("span", "", "photo-viewer-position"); position.setAttribute("role", "status");
      var next = node("button", "下一张"); next.append(svgIcon("arrow-right", "photo-viewer-control-icon")); next.type = "button";
      controls.append(previous, position, next);
    }
    figure.append(controls);
    var strip = null, stripToggle = null, stripRetry = null;
    if (options.navigation && typeof options.navigation.getWindow === "function" && typeof options.navigation.select === "function") {
      stripToggle = node("button", "隐藏缩略图", "photo-viewer-strip-toggle"); stripToggle.type = "button";
      stripToggle.setAttribute("aria-expanded", "true");
      controls.append(stripToggle);
      stripRetry = node("button", "重试加载缩略图", "photo-viewer-strip-retry"); stripRetry.type = "button"; stripRetry.hidden = true;
      controls.append(stripRetry);
      strip = node("div", undefined, "photo-viewer-strip");
      strip.setAttribute("aria-label", "照片缩略图");
      stripToggle.addEventListener("click", function () {
        strip.hidden = !strip.hidden;
        stripToggle.textContent = strip.hidden ? "显示缩略图" : "隐藏缩略图";
        stripToggle.setAttribute("aria-expanded", String(!strip.hidden));
        if (strip.hidden) {
          if (stripRequest) { stripRequest.abort(); stripRequest = null; stripEpoch += 1; }
        } else { refreshNavigationWindow(); revealCurrentThumbnail(); }
      });
      figure.append(strip);
    }
    layout.append(figure);
    var panel = node("aside", undefined, "photo-info-panel"); layout.append(panel);
    var extension = node("section", undefined, "photo-viewer-extension");
    if (options.extension) extension.append(options.extension);
    dialog.setAttribute("aria-labelledby", title.id);
    var fullDetailsPanel = node("section", undefined, "photo-viewer-full-details"); fullDetailsPanel.hidden = true;
    fullDetails.setAttribute("aria-expanded", "false");
    dialog.append(heading, layout, fullDetailsPanel, extension); document.body.append(dialog);
    var currentDetail = null, detailReadFailed = false;
    function paintFullDetails() {
      fullDetailsPanel.replaceChildren();
      if (!currentDetail) { fullDetailsPanel.append(node("p", detailReadFailed ? "照片信息暂时无法读取。" : "正在读取照片信息…", detailReadFailed ? "error" : "hint")); return; }
      var details = node("div", undefined, "detail-advanced");
      renderAdvanced(currentDetail, currentAssetId, details);
      fullDetailsPanel.append(details);
    }
    var mounted = null, navBusy = false, generation = 0, livePlayback = 0, currentAssetId = null, historyOwned = false, closingFromHistory = false, navigatingToDetails = false, navigatingToSimilar = false;
    var photoObjectUrl = null, photoRequest = null, photoSerial = 0;
    function releasePhoto() {
      photoSerial++;
      if (photoRequest) photoRequest.abort();
      photoRequest = null;
      if (photoObjectUrl) URL.revokeObjectURL(photoObjectUrl);
      photoObjectUrl = null;
    }
    var historyKey = options.historyEntryKey || "photo-viewer-" + serial;
    var originUrl = window.location.href, originMarker = null, pendingHistoryClose = false;
    function viewerHistoryState() {
      var current = window.history.state && typeof window.history.state === "object"
        ? Object.assign({}, window.history.state) : {};
      current.photoViewerKey = historyKey;
      return current;
    }
    var preview = { image: image, naturalWidth: 0, naturalHeight: 0, scale: 1, mode: "fit", x: 0, y: 0 };
    function applyScale(value, anchorX, anchorY) {
      if (!preview.naturalWidth || !preview.naturalHeight) return;
      var old = preview.scale || 1, scale = Math.max(0.1, Math.min(8, Number(value)));
      if (!isFinite(scale)) scale = old;
      if (anchorX !== undefined && anchorY !== undefined) {
        preview.x = anchorX - (anchorX - preview.x) * scale / old;
        preview.y = anchorY - (anchorY - preview.y) * scale / old;
      }
      preview.scale = scale;
      image.style.width = Math.round(preview.naturalWidth * scale) + "px";
      image.style.height = Math.round(preview.naturalHeight * scale) + "px";
      image.style.transform = "translate(-50%,-50%) translate(" + Math.round(preview.x) + "px," + Math.round(preview.y) + "px)";
      zoomLabel.textContent = Math.round(scale * 100) + "%";
      zoomOut.disabled = scale <= 0.1; zoomIn.disabled = scale >= 8;
      clampPan();
    }
    function clampPan() {
      if (!preview.naturalWidth || !preview.naturalHeight || !stage.clientWidth || !stage.clientHeight) return;
      var width = preview.naturalWidth * preview.scale, height = preview.naturalHeight * preview.scale;
      var maxX = Math.max(0, (width - stage.clientWidth) / 2), maxY = Math.max(0, (height - stage.clientHeight) / 2);
      preview.x = Math.max(-maxX, Math.min(maxX, preview.x)); preview.y = Math.max(-maxY, Math.min(maxY, preview.y));
      image.style.transform = "translate(-50%,-50%) translate(" + Math.round(preview.x) + "px," + Math.round(preview.y) + "px)";
    }
    function fitPreview() {
      if (!preview.naturalWidth || !preview.naturalHeight) return;
      preview.mode = "fit"; preview.x = 0; preview.y = 0;
      var width = stage.clientWidth || preview.naturalWidth, height = stage.clientHeight || preview.naturalHeight;
      applyScale(Math.min(1, width / preview.naturalWidth, height / preview.naturalHeight));
    }
    zoomOut.addEventListener("click", function () { preview.mode = "zoom"; applyScale(preview.scale / 1.25); });
    zoomIn.addEventListener("click", function () { preview.mode = "zoom"; applyScale(preview.scale * 1.25); });
    fit.addEventListener("click", fitPreview);
    actual.addEventListener("click", function () { preview.mode = "zoom"; preview.x = 0; preview.y = 0; applyScale(1); });
    var draggedClickPending = false, previousClickDragged = false, suppressNextDoubleClick = false;
    stage.addEventListener("click", function (event) {
      var wasDrag = draggedClickPending; draggedClickPending = false;
      var clickCount = Number(event.detail) || 0;
      if (clickCount < 2) {
        suppressNextDoubleClick = false;
        previousClickDragged = wasDrag;
        return;
      }
      if (clickCount === 2) suppressNextDoubleClick = wasDrag || previousClickDragged;
      previousClickDragged = false;
    });
    stage.addEventListener("dblclick", function (event) {
      var suppress = suppressNextDoubleClick; suppressNextDoubleClick = false;
      if (suppress || event.target !== image || !preview.naturalWidth || !preview.naturalHeight) return;
      if (preview.mode === "fit") { preview.mode = "zoom"; applyScale(1); } else fitPreview();
    });
    var lastWheelNavigation = 0;
    stage.addEventListener("wheel", function (event) {
      if (!event.ctrlKey && options.navigation && event.deltaY && !event.altKey && !event.metaKey && !event.shiftKey) {
        event.preventDefault();
        var now = Date.now(), button = event.deltaY < 0 ? previous : next;
        if (now - lastWheelNavigation < 250 || !button || button.disabled || (!preview.naturalWidth && video.hidden) || dragging ||
            (document.querySelector && document.querySelector("dialog[open]") !== dialog)) return;
        lastWheelNavigation = now; button.click();
        return;
      }
      if (!event.ctrlKey || !preview.naturalWidth || event.target !== image) return;
      event.preventDefault(); var rect = stage.getBoundingClientRect();
      preview.mode = "zoom"; applyScale(preview.scale * (event.deltaY < 0 ? 1.25 : 1 / 1.25), event.clientX - rect.left - rect.width / 2, event.clientY - rect.top - rect.height / 2);
    }, { passive: false });
    if (strip) strip.addEventListener("wheel", function (event) {
      if (event.ctrlKey || event.shiftKey || event.altKey || event.metaKey || !event.deltaY ||
          Math.abs(event.deltaX) >= Math.abs(event.deltaY)) return;
      event.preventDefault();
      var now = Date.now(), button = event.deltaY < 0 ? previous : next;
      if (now - lastWheelNavigation < 250 || !button || button.disabled || !canNavigate() ||
          (document.querySelector && document.querySelector("dialog[open]") !== dialog)) return;
      lastWheelNavigation = now; button.click();
    }, { passive: false });
    var dragging = null;
    function clearDrag(releaseCapture, completed) {
      var active = dragging; dragging = null;
      if (active && active.active && completed) draggedClickPending = true;
      if (releaseCapture && active && active.captured && stage.releasePointerCapture) {
        try { if (!stage.hasPointerCapture || stage.hasPointerCapture(active.id)) stage.releasePointerCapture(active.id); } catch (error) { /* capture may already be lost */ }
      }
    }
    stage.addEventListener("pointerdown", function (event) {
      if (event.target !== image || !preview.naturalWidth || event.isPrimary === false
          || (event.pointerType === "mouse" && event.button !== undefined && event.button !== 0)
          || (preview.naturalWidth * preview.scale <= stage.clientWidth && preview.naturalHeight * preview.scale <= stage.clientHeight)) return;
      if (dragging) return;
      draggedClickPending = false;
      dragging = { id: event.pointerId, x: event.clientX, y: event.clientY, baseX: preview.x, baseY: preview.y, active: false, captured: false };
    });
    stage.addEventListener("pointermove", function (event) {
      if (!dragging || dragging.id !== event.pointerId) return;
      var deltaX = event.clientX - dragging.x, deltaY = event.clientY - dragging.y;
      if (!dragging.active) {
        if (deltaX * deltaX + deltaY * deltaY < 16) return;
        dragging.active = true;
        if (stage.setPointerCapture) { stage.setPointerCapture(event.pointerId); dragging.captured = true; }
      }
      preview.x = dragging.baseX + deltaX; preview.y = dragging.baseY + deltaY; clampPan();
      if (event.preventDefault) event.preventDefault();
    });
    ["pointerup", "pointercancel", "lostpointercapture"].forEach(function (name) {
      stage.addEventListener(name, function () { clearDrag(name !== "lostpointercapture", name === "pointerup"); });
    });
    var onWindowPointerEnd = function (event) {
      if (dragging && dragging.id === event.pointerId) clearDrag(true, event.type === "pointerup");
    };
    var onWindowBlur = function () { clearDrag(true, false); draggedClickPending = false; previousClickDragged = false; suppressNextDoubleClick = false; };
    var resizeFrame = null;
    function applyViewerResize() {
      resizeFrame = null;
      if (!dialog.open) return;
      if (preview.mode === "fit") fitPreview(); else clampPan();
      ensureCurrentThumbVisible();
      fillVisibleStripTail();
    }
    var onWindowResize = function () {
      if (!dialog.open || resizeFrame !== null) return;
      if (typeof window.requestAnimationFrame === "function") resizeFrame = window.requestAnimationFrame(applyViewerResize);
      else applyViewerResize();
    };
    if (window.addEventListener) {
      window.addEventListener("resize", onWindowResize);
      window.addEventListener("pointerup", onWindowPointerEnd);
      window.addEventListener("pointercancel", onWindowPointerEnd);
      window.addEventListener("blur", onWindowBlur);
    }
    var viewerLocationSession = null;
    function setAsset(nextId, nextOptions) {
      var sameLocationSession = viewerLocationSession && viewerLocationSession.assetId === String(nextId);
      if (!sameLocationSession) { if (viewerLocationSession) viewerLocationSession.live = false; viewerLocationSession = {assetId:String(nextId), live:true, started:false, text:""}; }
      var priorMapView = mounted && currentAssetId === String(nextId) && mounted.getMapView ? mounted.getMapView() : null;
      if (stripRequest && !stripRequest.thumbnailAnchor && currentAssetId !== String(nextId)) {
        stripRequest.abort(); stripRequest = null; stripEpoch += 1;
      }
      clearDrag(true);
      releasePhoto();
      livePlayback++;
      if (typeof video.pause === "function") video.pause(); video.removeAttribute("src"); video.removeAttribute("poster");
      if (typeof video.load === "function") video.load(); video.hidden = true; image.hidden = false;
      video.onended = null; video.onerror = null; video.onloadedmetadata = null; liveButton.hidden = true; liveButton.onclick = null;
      generation++; var thisGeneration = generation;
      cleanupButton.hidden = true; cleanupButton.disabled = false; cleanupButton.onclick = null;
      contextFolder.disabled = false; contextMenu.open = false; contextMessage.textContent = "正在读取照片信息…"; contextTimes.forEach(function (button) { button.disabled = true; });
      currentAssetId = String(nextId); currentDetail = null; detailReadFailed = false; if (!fullDetailsPanel.hidden) paintFullDetails(); preview.naturalWidth = 0; preview.naturalHeight = 0; preview.scale = 1; preview.mode = "fit"; preview.x = 0; preview.y = 0;
      var isFavorite = false;
      favoriteButton.disabled = true; favoriteButton.textContent = "读取收藏…";
      photoCollectionButton.disabled = false;
      photoCollectionButton.classList.add("is-ready");
      photoCollectionButton.replaceChildren(svgIcon("collection-add", "photo-viewer-control-icon"));
      similarSearch.disabled = false;
      favoriteButton.setAttribute("aria-pressed", "false");
      favoriteButton.setAttribute("aria-label", "正在读取收藏状态");
      [zoomOut, fit, actual, zoomIn].forEach(function (button) { button.disabled = true; }); zoomLabel.textContent = "读取尺寸中…";
      imageNote.textContent = "正在加载照片预览…"; image.alt = "照片 #" + currentAssetId; image.removeAttribute("src");
      if (mounted) mounted.dispose(Boolean(sameLocationSession && viewerLocationSession.started));
      panel.replaceChildren();
      var renderOptions = Object.assign({}, options, nextOptions || {}), callerOnDetail = renderOptions.onDetail;
      if (priorMapView) renderOptions.mapView = priorMapView;
      renderOptions.locationSession = viewerLocationSession;
      var originalOffline = false, previewOriginalAvailable = null, photoLoaded = false;
      function isOriginalOffline() { return previewOriginalAvailable === null ? originalOffline : !previewOriginalAvailable; }
      function previewStatus() {
        var low = thumbnailTried || displayKind === "thumbnail";
        return (isOriginalOffline() ? "原文件离线，暂时无法打开原文件。" : "") + (low ? "当前只能显示低清缩略图。" : isOriginalOffline() ? "当前显示缓存预览。" : "");
      }
      var mediaType = nextOptions ? nextOptions.mediaType : undefined, knownVideo = mediaType === "video", videoPrepared = false, photoPrepared = false;
      function prepareVideo() {
        if (videoPrepared) return;
        videoPrepared = true; releasePhoto(); image.onload = null; image.onerror = null; image.removeAttribute("src"); image.hidden = true; video.hidden = false;
        [zoomOut, fit, actual, zoomIn, zoomLabel].forEach(function (item) { item.hidden = true; });
        similarSearch.disabled = true;
        var match = typeof options.matchTimeFor === "function" ? options.matchTimeFor(currentAssetId) : null;
        imageNote.textContent = match != null ? "代表帧位置：" + (Number(match) / 1000).toFixed(1) + " 秒（非场景级精准匹配）" : "";
        video.onloadedmetadata = function () { if (thisGeneration === generation && match != null) video.currentTime = Math.max(0, Number(match) / 1000); };
        video.onerror = function () { if (thisGeneration === generation) imageNote.textContent = "当前浏览器无法播放此视频，可使用 Windows 默认播放器打开原视频。"; };
        video.poster = API + "/assets/" + encodeURIComponent(currentAssetId) + "/thumbnail";
        video.src = API + "/assets/" + encodeURIComponent(currentAssetId) + "/original";
        function autoplayBlocked(error) {
          if (thisGeneration === generation && videoPrepared && !video.hidden && error && error.name === "NotAllowedError")
            imageNote.textContent = "浏览器未允许自动播放，请点击视频播放。";
        }
        try {
          var playback = video.play();
          if (playback && typeof playback.catch === "function") playback.catch(autoplayBlocked);
        } catch (error) { autoplayBlocked(error); }
      }
      renderOptions.canFaceWrite = function () { return !navBusy; };
      renderOptions.onDetail = function (detail) {
        if (thisGeneration !== generation) return;
        currentDetail = detail; if (!fullDetailsPanel.hidden) paintFullDetails();
        var taken = detail.taken_time, effective = detail.effective_time;
        var contextTime = effective ? effective.value : taken && taken.label === "capture" && taken.taken_at;
        var usable = contextTime && contextBounds(contextTime, "30m");
        contextTimes.forEach(function (button) { button.disabled = !usable; });
        contextMessage.textContent = usable ? "" : "当前照片没有可用的时间";
        var locations = (detail.locations || []).slice().sort(function (a, b) { return (a.availability === "PRESENT" ? 0 : 1) - (b.availability === "PRESENT" ? 0 : 1); });
        originalOffline = !locations.some(function (location) { return location.availability === "PRESENT"; });
        if (photoLoaded) imageNote.textContent = previewStatus();
        if (originalOffline) {
          request("/storage/library-retention/assets/" + encodeURIComponent(currentAssetId)).then(function (status) {
            if (thisGeneration !== generation || !status.eligible) return;
            cleanupButton.hidden = false;
            cleanupButton.onclick = function () {
              if (!window.confirm("将永久清理此失效照片或视频记录及其收藏、人工分类、识别结果和搜索索引。不会删除原始文件，也不会删除其他正常照片。此操作不可撤销。")) return;
              cleanupButton.disabled = true;
              writeRequest("/storage/library-retention/cleanup", "POST", {confirmed: true, scope: "SINGLE", asset_id: Number(currentAssetId)}).then(function (created) {
                function poll() {
                  return request("/storage/library-retention/runs/" + encodeURIComponent(created.run_id)).then(function (progress) {
                    if (thisGeneration !== generation) return;
                    var run = progress.run || {};
                    if (run.state === "QUEUED" || run.state === "RUNNING") { window.setTimeout(poll, 1200); return; }
                    if (run.completed_assets === 1) { window.location.reload(); return; }
                    cleanupButton.disabled = false; imageNote.textContent = "清理未完成，请到失效照片与视频维护中查看原因。";
                  });
                }
                return poll();
              }).catch(function () { if (thisGeneration === generation) { cleanupButton.disabled = false; imageNote.textContent = "清理未完成，请到维护页面查看结果并重试。"; } });
            };
          }).catch(function () { /* An unavailable check must never enable cleanup. */ });
        }
        title.textContent = fileName(locations[0], currentAssetId);
        if (detail.media_type === "video") {
          prepareVideo();
          if (detail.video && detail.video.probe_status === "UNSUPPORTED") imageNote.textContent = "该视频编码暂不受支持，无法建立画面搜索；可尝试使用 Windows 默认播放器打开。";
          if (video.canPlayType && !video.canPlayType("video/mp4")) imageNote.textContent = "当前浏览器可能不支持此视频，可使用 Windows 默认播放器打开原视频。";
        } else {
          if (videoPrepared) {
            videoPrepared = false;
            if (typeof video.pause === "function") video.pause(); video.removeAttribute("src"); video.removeAttribute("poster");
            if (typeof video.load === "function") video.load(); video.hidden = true; image.hidden = false;
            video.onloadedmetadata = null; video.onerror = null; similarSearch.disabled = false;
          }
          if (!photoPrepared) setupPhoto();
          [zoomOut, fit, actual, zoomIn, zoomLabel].forEach(function (item) { item.hidden = false; });
          if (detail.live_photo && detail.live_photo.location_id) {
            liveButton.hidden = false;
            liveButton.onclick = function () {
              if (thisGeneration !== generation) return;
              var thisPlay = ++livePlayback;
              function restore(message) {
                if (thisGeneration !== generation || thisPlay !== livePlayback) return;
                video.onended = null; video.onerror = null;
                if (typeof video.pause === "function") video.pause();
                video.removeAttribute("src"); if (typeof video.load === "function") video.load();
                video.hidden = true; image.hidden = false; imageNote.textContent = message || "";
              }
              video.onended = function () { restore(""); };
              video.onerror = function () { restore("动态照片播放不可用，仍可查看静态照片。"); };
              image.hidden = true; video.hidden = false; imageNote.textContent = "";
              video.src = API + "/assets/" + encodeURIComponent(currentAssetId) + "/live-photo-video?location_id=" + encodeURIComponent(detail.live_photo.location_id);
              var playing = video.play();
              if (playing && typeof playing.catch === "function") playing.catch(function () { restore("动态照片播放不可用，仍可查看静态照片。"); });
            };
          }
        }
        if (callerOnDetail) callerOnDetail(detail);
      };
      renderOptions.onDetailError = function () { if (thisGeneration !== generation) return; contextMessage.textContent = "照片信息读取失败，请重试。"; detailReadFailed = true; if (!fullDetailsPanel.hidden) fullDetailsPanel.replaceChildren(node("p", "照片信息暂时无法读取。", "error")); if (!videoPrepared && !photoPrepared) setupPhoto(); };
      mounted = render(panel, currentAssetId, renderOptions);
      var previewUrl = (nextOptions && nextOptions.imageUrl) || options.imageUrl || API + "/assets/" + encodeURIComponent(currentAssetId) + "/preview";
      var thumbnailUrl = API + "/assets/" + encodeURIComponent(currentAssetId) + "/thumbnail", thumbnailTried = false, convertedTried = false, displayKind = "";
      function loadPhoto(url) {
        var requestSerial = ++photoSerial;
        photoRequest = new AbortController();
        fetch(url, { credentials: "same-origin", cache: "no-store", signal: photoRequest.signal }).then(function (response) {
          if (!response.ok) throw new Error("photo unavailable");
          if (thisGeneration !== generation || requestSerial !== photoSerial) return null;
          displayKind = response.headers.get("X-Photo-Display") || "cached";
          var originalAvailable = response.headers.get("X-Original-Available");
          previewOriginalAvailable = originalAvailable === "true" ? true : originalAvailable === "false" ? false : null;
          return response.blob();
        }).then(function (blob) {
          if (!blob || thisGeneration !== generation || requestSerial !== photoSerial) return;
          if (photoObjectUrl) URL.revokeObjectURL(photoObjectUrl);
          photoObjectUrl = URL.createObjectURL(blob); image.src = photoObjectUrl;
        }).catch(function (error) {
          if (thisGeneration !== generation || requestSerial !== photoSerial || error.name === "AbortError") return;
          image.onerror();
        });
      }
      function setupPhoto() {
      if (photoPrepared) return; photoPrepared = true;
      image.onerror = function () {
        if (thisGeneration !== generation) return;
        if (photoObjectUrl) { URL.revokeObjectURL(photoObjectUrl); photoObjectUrl = null; }
        if (!convertedTried && displayKind === "original") { convertedTried = true; loadPhoto(previewUrl + (previewUrl.indexOf("?") < 0 ? "?" : "&") + "converted=1"); return; }
        if (!thumbnailTried) { thumbnailTried = true; imageNote.textContent = "大图暂不可用，正在尝试缩略图……"; image.src = thumbnailUrl; return; }
        imageNote.textContent = "照片预览和缩略图暂不可用。"; image.alt = "照片暂不可用"; zoomLabel.textContent = "预览不可用";
      };
      image.onload = function () {
        if (thisGeneration !== generation) return;
        photoLoaded = true;
        if (typeof options.onPhotoLoaded === "function") options.onPhotoLoaded(currentAssetId);
        imageNote.textContent = previewStatus();
        preview.naturalWidth = image.naturalWidth || 0; preview.naturalHeight = image.naturalHeight || 0;
        if (!preview.naturalWidth || !preview.naturalHeight) return;
        [zoomOut, fit, actual, zoomIn].forEach(function (button) { button.disabled = false; }); fitPreview();
      };
      loadPhoto(previewUrl);
      }
      if (knownVideo) prepareVideo(); else if (mediaType === "photo" || mediaType === "image") setupPhoto();
      function applyFavoriteState(value) {
        if (thisGeneration !== generation || currentAssetId !== String(nextId)) return;
        isFavorite = value;
        favoriteButton.disabled = false;
        favoriteButton.setAttribute("aria-label", isFavorite ? "取消收藏" : "收藏这张照片"); favoriteButton.title = isFavorite ? "取消收藏" : "收藏这张照片"; favoriteButton.replaceChildren(svgIcon(isFavorite ? "heart-filled" : "heart", "photo-viewer-control-icon")); favoriteButton.style.color = isFavorite ? "var(--favorite)" : "";
        favoriteButton.setAttribute("aria-pressed", isFavorite ? "true" : "false");
        favoriteButton.setAttribute("aria-label", isFavorite ? "取消收藏" : "收藏这张照片");
        favoriteButton.title = isFavorite ? "取消收藏" : "收藏这张照片";
      }
      function readFavoriteState() {
        return request("/favorites/states?asset_ids=" + encodeURIComponent(String(nextId)))
          .then(function (body) {
            if (thisGeneration !== generation || currentAssetId !== String(nextId)) return;
            applyFavoriteState((body.favorite_asset_ids || []).map(String).indexOf(String(nextId)) >= 0);
          });
      }
      favoriteButton.onclick = function () {
        if (favoriteButton.disabled || thisGeneration !== generation || currentAssetId !== String(nextId)) return;
        var target = !isFavorite;
        favoriteButton.disabled = true; favoriteButton.textContent = "保存中…";
        favoriteButton.setAttribute("aria-label", "正在保存收藏状态");
        writeRequest("/assets/" + encodeURIComponent(String(nextId)) + "/favorite", target ? "PUT" : "DELETE", {})
          .then(function (body) {
            if (thisGeneration === generation && currentAssetId === String(nextId)) applyFavoriteState(Boolean(body.is_favorite));
            if (typeof options.onFavoriteChanged === "function") options.onFavoriteChanged(String(nextId), body);
          })
          .catch(function () {
            if (thisGeneration !== generation || currentAssetId !== String(nextId)) return;
            favoriteButton.textContent = "重新读取收藏…";
            favoriteButton.setAttribute("aria-label", "收藏写入未确认，正在重新读取状态");
            readFavoriteState().catch(function () {
              if (thisGeneration !== generation || currentAssetId !== String(nextId)) return;
              favoriteButton.disabled = true; favoriteButton.textContent = "收藏状态不可用";
              favoriteButton.setAttribute("aria-label", "收藏状态读取失败");
            });
          });
      };
      photoCollectionButton.onclick = function () {
        if (thisGeneration !== generation || currentAssetId !== String(nextId)) return;
        photoCollectionButton.disabled = true;
        photoCollectionButton.classList.remove("is-ready");
        photoCollectionButton.textContent = "读取合集…";
        request("/photo-collections?limit=50").then(function (body) {
          if (thisGeneration !== generation || currentAssetId !== String(nextId)) return;
          var collections = body.collections || [];
          if (!collections.length) {
            return actionDialog({kind:"text", title:"创建照片合集", message:"还没有照片合集。输入名称并收录这张照片。", label:"合集名称", confirmLabel:"创建并收录"})
              .then(function (name) {
                if (name === null || !name.trim()) return;
                var requestId = window.crypto && window.crypto.randomUUID ? window.crypto.randomUUID()
                  : "pc-" + Date.now() + "-" + Math.random().toString(36).slice(2);
                return writeRequest("/photo-collections", "POST", {name:name, create_request_id:requestId,
                  asset_ids:[Number(nextId)]}).then(function () { photoCollectionButton.textContent = "已加入新合集"; });
              });
          }
          return actionDialog({kind:"select", title:"加入照片合集", message:"选择要收录这张照片的合集。", label:"照片合集",
            options:collections.map(function (item) { return {value:item.collection_id, label:item.name + "（" + item.member_count + " 张）"}; })})
            .then(function (selected) {
              if (selected === null) return;
              var collection = collections.find(function (item) { return String(item.collection_id) === String(selected); });
              if (!collection) return;
              return writeRequest("/photo-collections/" + encodeURIComponent(collection.collection_id) + "/members/batch", "POST", {
                action:"add", asset_ids:[Number(nextId)], instance_token:collection.instance_token,
                expected_revision:Number(collection.revision)
              }).then(function () { photoCollectionButton.textContent = "已加入「" + collection.name + "」"; });
            });
        }).catch(function (error) {
          if (thisGeneration === generation) photoCollectionButton.textContent = "加入失败：" + (error.message || "请重试");
        }).finally(function () {
          if (thisGeneration === generation && currentAssetId === String(nextId)) photoCollectionButton.disabled = false;
        });
      };
      readFavoriteState().catch(function () {
        if (thisGeneration !== generation || currentAssetId !== String(nextId)) return;
        favoriteButton.disabled = true; favoriteButton.textContent = "收藏状态不可用";
        favoriteButton.setAttribute("aria-label", "收藏状态读取失败");
      });
      if (typeof options.onAssetChange === "function") options.onAssetChange(currentAssetId, handle);
      refreshNavigationWindow();
      revealCurrentThumbnail();
    }
    function canClose() { return !(mounted && mounted.isNavigationBlocked && mounted.isNavigationBlocked()) &&
      (typeof options.beforeClose !== "function" || options.beforeClose(currentAssetId, handle) !== false); }
    function canNavigate() { return !navBusy && canClose() && !(mounted && mounted.isNavigationBlocked && mounted.isNavigationBlocked()); }
    function runNavigation(action, id) {
      if (!action || !dialog.open || !canNavigate()) return;
      navBusy = true;
      var result;
      try { result = action(id, currentAssetId, handle); }
      catch (error) { navBusy = false; throw error; }
      Promise.resolve(result).catch(function () { if (dialog.open) imageNote.textContent = "照片切换失败，请重试。"; }).finally(function () { navBusy = false; });
    }
    function dismiss() { if (dialog.open && canClose()) dialog.close(); }
    fullDetails.addEventListener("click", function () {
      if (!dialog.open || !canClose()) return;
      fullDetailsPanel.hidden = !fullDetailsPanel.hidden;
      fullDetails.setAttribute("aria-expanded", String(!fullDetailsPanel.hidden));
      if (!fullDetailsPanel.hidden) paintFullDetails();
    });
    function contextHandoff(data, expectedGeneration, expectedAsset) {
      if (!dialog.open || generation !== expectedGeneration || currentAssetId !== expectedAsset) return;
      data.assetId = expectedAsset; data.returnUrl = window.location.pathname + window.location.search + window.location.hash;
      try {
        if (typeof options.onContextBrowse === "function" && options.onContextBrowse(expectedAsset, handle) === false) { contextMessage.textContent = "无法保存当前浏览位置，请重试。"; return; }
        data.handoffToken = String(Date.now()) + "-" + Math.random().toString(36).slice(2);
        data.issuedAt = Date.now();
        if (window.history && typeof window.history.replaceState === "function") {
          var originState = Object.assign({}, window.history.state || {});
          originState.contextBrowseOriginToken = data.handoffToken;
          if (historyOwned && originState.photoViewerKey === historyKey) delete originState.photoViewerKey;
          window.history.replaceState(originState, "", window.location.href);
        }
        window.sessionStorage.setItem("aisearch.context-browse.v1", JSON.stringify(data));
        if (historyOwned && window.removeEventListener) window.removeEventListener("popstate", onPopState);
        historyOwned = false;
        if (dialog.open) dialog.close();
        window.location.assign("/?context_browse=1&context_token=" + encodeURIComponent(data.handoffToken));
      } catch (_) { contextMessage.textContent = "无法打开关联浏览，请重试。"; }
    }
    contextTimes.forEach(function (button) { button.addEventListener("click", function () {
      var captured = currentDetail && currentDetail.taken_time, effective = currentDetail && currentDetail.effective_time;
      var contextTime = effective ? effective.value : captured && captured.label === "capture" && captured.taken_at;
      var id = String(currentAssetId), stamp = generation;
      if (!dialog.open || !canClose() || !contextTime) return;
      var bounds = contextBounds(contextTime, button.dataset.contextKind);
      if (!bounds) { contextMessage.textContent = "当前照片没有可用的时间"; return; }
      contextHandoff(Object.assign({kind: button.dataset.contextKind, capture_time: contextTime, time_basis: effective ? "effective" : "capture"}, bounds), stamp, id);
    }); });
    contextFolder.addEventListener("click", function () {
      if (!dialog.open || !canClose()) return;
      var id = String(currentAssetId), stamp = generation;
      contextFolder.disabled = true; contextMessage.textContent = "正在读取文件夹…";
      request("/assets/" + encodeURIComponent(id) + "/folders").then(function (body) {
        if (!dialog.open || generation !== stamp || currentAssetId !== id) return null;
        var folders = body.folders || [];
        if (!folders.length) { contextMessage.textContent = "当前照片没有可用的文件位置"; return null; }
        if (folders.length === 1) return folders[0];
        var preferred = preferredContextFolder(folders, options.contextFolder);
        if (preferred) return preferred;
        return actionDialog({kind:"select", title:"选择文件夹", label:"文件夹", options:folders.map(function (folder, index) {
          return {value:String(index), label:folder.source_name + " · " + (folder.path || "根目录")};
        })}).then(function (chosen) { return chosen === null ? null : folders[Number(chosen)]; });
      }).then(function (folder) {
        if (folder) contextHandoff({kind:"folder", sourceId:folder.source_id, path:folder.path}, stamp, id);
      }).catch(function () { if (dialog.open && generation === stamp && currentAssetId === id) contextMessage.textContent = "读取文件夹失败，请重试。"; })
        .finally(function () { if (generation === stamp) contextFolder.disabled = false; });
    });
    similarSearch.addEventListener("click", function () {
      if (navigatingToSimilar || !dialog.open || !canClose()) return;
      var targetAssetId = currentAssetId;
      navigatingToSimilar = true;
      similarSearch.disabled = true;
      if (historyOwned && window.removeEventListener) {
        window.removeEventListener("popstate", onPopState);
        historyOwned = false;
      }
      if (dialog.open) dialog.close();
      try {
        if (typeof options.onFindSimilar === "function") options.onFindSimilar(targetAssetId, handle);
        else window.location.assign("/search?similar_asset=" + encodeURIComponent(targetAssetId));
      } catch (error) {
        navigatingToSimilar = false;
        if (typeof options.onSimilarNavigationError === "function") options.onSimilarNavigationError(error);
      }
    });
    function canReopenHistory() {
      return (!options.navigation || !options.navigation.canReopen || options.navigation.canReopen(currentAssetId)) &&
        (!options.canReopenHistory || options.canReopenHistory());
    }
    var onPopState = function (event) {
      if (!historyOwned) return;
      if (event && event.state && event.state.photoViewerKey === historyKey) {
        if (dialog.open) return;
        if (!canReopenHistory()) return;
        closingFromHistory = false;
        var restoreHandle = null;
        var restoreOptions = Object.assign({}, options, {
          history: false,
          onAssetChange: function (id, activeHandle) {
            currentAssetId = String(id);
            handle.dialog = activeHandle.dialog; handle.image = activeHandle.image; handle.panel = activeHandle.panel;
            handle.extension = activeHandle.extension; handle.controls = activeHandle.controls; handle.title = activeHandle.title;
            handle.close = activeHandle.close; handle.setAsset = activeHandle.setAsset; handle.setPosition = activeHandle.setPosition;
            handle.setNavigationEnabled = activeHandle.setNavigationEnabled; handle.setNote = activeHandle.setNote;
            if (typeof options.onAssetChange === "function") options.onAssetChange(id, handle);
          },
          onClose: function (id) {
            currentAssetId = String(id);
            if (typeof options.onClose === "function") options.onClose(id, handle);
            if (historyOwned && !closingFromHistory && window.history.back) { pendingHistoryClose = true; window.history.back(); }
          },
          onOpenFullDetails: function (id, activeHandle) {
            if (typeof options.onOpenFullDetails === "function") return options.onOpenFullDetails(id, activeHandle);
          },
          onFindSimilar: function (id, activeHandle) {
            if (historyOwned && window.removeEventListener) { window.removeEventListener("popstate", onPopState); historyOwned = false; }
            if (typeof options.onFindSimilar === "function") options.onFindSimilar(id, activeHandle);
          },
        });
        restoreHandle = open(currentAssetId, restoreOptions);
        dialog = restoreHandle.dialog;
        var restoredNavigation = !options.navigation || typeof options.navigation.reopen !== "function" ||
          options.navigation.reopen(handle, currentAssetId);
        var restoredDialog = restoreHandle.dialog, restoredAsset = currentAssetId;
        Promise.resolve(restoredNavigation).then(function (ok) {
          if (ok && dialog === restoredDialog && dialog.open && typeof options.onNavigationReopen === "function") options.onNavigationReopen(restoredAsset, handle);
        }).catch(function () { if (dialog === restoredDialog && dialog.open) restoreHandle.setNote("恢复照片导航失败，请重新打开。"); });
        return;
      }
      if (!dialog.open) return;
      if (!canClose()) { window.history.pushState(viewerHistoryState(), "", window.location.href); return; }
      closingFromHistory = true; dismiss();
    };
    var stripItems = [], stripRequest = null, stripEpoch = 0, stripScrolled = false;
    var stripHasPrevious = false, stripHasNext = false, stripIgnoreScroll = null, stripRetryDirection = 0, stripRetryFollowing = false, stripRetryAnchor = null, stripUserScrollVersion = 0;
    function stripFailure(error, controller, direction) {
      if (error.name === "AbortError" || controller.signal.aborted || !dialog.open || stripRequest !== controller) return;
      if (error.status === 409 || error.status === 404 || error.status === 422) {
        stripRetry.hidden = true; imageNote.textContent = "照片范围已变化，请关闭后重新打开。";
      } else { stripRetryDirection = direction; stripRetryFollowing = Boolean(controller.thumbnailFollowing); stripRetryAnchor = controller.thumbnailAnchor || String(currentAssetId); stripRetry.hidden = false; imageNote.textContent = "缩略图加载失败，请重试。"; }
    }
    if (stripRetry) stripRetry.addEventListener("click", function () {
      stripRetry.hidden = true;
      if (stripRetryDirection) extendStrip(stripRetryDirection, stripRetryFollowing); else refreshNavigationWindow();
    });
    function markStripPosition() { stripIgnoreScroll = strip.scrollLeft; }
    function updateStripHighlight() {
      if (!strip) return;
      Array.prototype.forEach.call(strip.children, function (thumb) {
        thumb.setAttribute("aria-current", String(thumb.dataset.assetId === String(currentAssetId)));
      });
    }
    function ensureCurrentThumbVisible() {
      if (!strip || strip.hidden || !dialog.open || !strip.clientWidth) return;
      var active = Array.prototype.find.call(strip.children, function (thumb) { return thumb.dataset.assetId === String(currentAssetId); });
      if (!active) return;
      var outer = strip.getBoundingClientRect(), rect = active.getBoundingClientRect();
      var margin = Math.min(rect.width * 2, Math.max(0, (outer.width - rect.width) / 2));
      var delta = rect.left < outer.left + margin ? rect.left - outer.left - margin :
        rect.right > outer.right - margin ? rect.right - outer.right + margin : 0;
      if (delta) { strip.scrollLeft += delta; markStripPosition(); }
      return true;
    }
    function revealCurrentThumbnail() {
      if (!strip || strip.hidden || !dialog.open || !strip.clientWidth) return;
      if (!ensureCurrentThumbVisible()) return;
      var index = stripItems.findIndex(function (item) { return String(item.asset_id) === String(currentAssetId); });
      var direction = index >= 0 && index < 2 ? -1 : index >= 0 && stripItems.length - index - 1 < 2 ? 1 : 0;
      if (!direction) return;
      if (typeof options.navigation.extendThumbnailWindow === "function") { extendStrip(direction, true); return; }
      if (typeof options.navigation.getThumbnailWindow === "function") {
        if (direction < 0 ? stripHasPrevious : stripHasNext) refreshNavigationWindow(true);
        return;
      }
      var nearby = (options.navigation.getWindow(currentAssetId) || []).slice(0, 31);
      if (nearby.some(function (item) { return String(item.asset_id) === String(currentAssetId); }) &&
          nearby.map(function (item) { return String(item.asset_id); }).join(",") !== stripItems.map(function (item) { return String(item.asset_id); }).join(","))
        applyStripWindow(nearby, true);
    }
    function stripThumb(item) {
      var id = String(item.asset_id), thumb = node("button", undefined, "photo-viewer-thumb");
      thumb.dataset.assetId = id; thumb.type = "button"; thumb.setAttribute("aria-label", "查看照片 " + id);
      var img = node("img"); img.alt = ""; img.loading = "lazy"; img.decoding = "async";
      var stripUrl = item.thumbnail_url || API + "/assets/" + encodeURIComponent(id) + "/thumbnail";
      img.src = stripUrl + (stripUrl.indexOf("?") < 0 ? "?" : "&") + "verify_original=0";
      thumb.append(img);
      if (item.media_type === "video") {
        var mark = node("span", null, "photo-viewer-thumb-media"); mark.appendChild(svgIcon("play", "media-mark-icon")); mark.setAttribute("aria-label", "视频"); thumb.append(mark);
      } else liveBadge(id, thumb, "photo-viewer-thumb-media");
      thumb.addEventListener("click", function () { if (id !== String(currentAssetId)) runNavigation(options.navigation.select, id); });
      return thumb;
    }
    function stripLimit() {
      // Fit the visible strip and one page on either side, with a fixed resource ceiling.
      return Math.min(96, Math.max(31, Math.ceil((strip && strip.clientWidth || 0) / 56) + 21));
    }
    function applyStripWindow(items, center) {
      stripItems = items.slice(0, stripLimit()); strip.replaceChildren();
      stripItems.forEach(function (item) { strip.append(stripThumb(item)); });
      updateStripHighlight();
      if (center) {
        var active = Array.prototype.find.call(strip.children, function (thumb) { return thumb.dataset.assetId === String(currentAssetId); });
        if (active && typeof active.offsetLeft === "number") strip.scrollLeft = Math.max(0, active.offsetLeft - strip.offsetLeft - (strip.clientWidth - active.offsetWidth) / 2);
        markStripPosition();
      }
    }
    function refreshNavigationWindow(force) {
      if (!strip || !dialog.open || strip.hidden) return;
      if (stripRetryAnchor !== null && stripRetryAnchor !== String(currentAssetId)) {
        stripRetry.hidden = true; stripRetryAnchor = null; stripRetryDirection = 0;
      }
      var contained = stripItems.some(function (item) { return String(item.asset_id) === String(currentAssetId); });
      if (stripRequest && stripRequest.thumbnailAnchor && stripRequest.thumbnailAnchor !== String(currentAssetId)) {
        stripRequest.abort(); stripRequest = null; stripEpoch += 1;
      }
      updateStripHighlight();
      if (contained && !force) return;
      if (typeof options.navigation.getThumbnailWindow !== "function") {
        var items = options.navigation.getWindow(currentAssetId) || [];
        if (!contained || !stripItems.length || (!stripScrolled && items.map(function (x) { return String(x.asset_id); }).join(",") !== stripItems.map(function (x) { return String(x.asset_id); }).join(","))) applyStripWindow(items, !contained);
        return;
      }
      if (stripRequest && stripRequest.thumbnailAnchor === String(currentAssetId)) return;
      if (stripRequest) { stripRequest.abort(); stripRequest = null; }
      var epoch = ++stripEpoch, id = String(currentAssetId), controller = new AbortController(); stripRequest = controller;
      controller.thumbnailAnchor = id;
      Promise.resolve().then(function () { return options.navigation.getThumbnailWindow(id, controller.signal); }).then(function (result) {
        if (stripRequest !== controller || epoch !== stripEpoch || !dialog.open || id !== String(currentAssetId) || !result) return;
        stripHasPrevious = Boolean(result.hasPrevious); stripHasNext = Boolean(result.hasNext); stripScrolled = false;
        stripRetry.hidden = true;
        applyStripWindow(result.items || [], true);
        if (options.navigation.setThumbnailEdges) options.navigation.setThumbnailEdges(stripItems[0], stripItems[stripItems.length - 1]);
      }).catch(function (error) { stripFailure(error, controller, 0); })
        .finally(function () {
          if (stripRequest !== controller) return;
          stripRequest = null;
          if (!stripRetry || stripRetry.hidden) fillVisibleStripTail();
        });
    }
    function fillVisibleStripTail() {
      if (!strip || strip.hidden || !dialog.open || stripRequest || !stripHasNext || (stripRetry && !stripRetry.hidden) ||
          stripItems.length >= stripLimit() || !strip.clientWidth || !strip.lastElementChild ||
          typeof options.navigation.extendThumbnailWindow !== "function") return;
      var outer = strip.getBoundingClientRect(), last = strip.lastElementChild.getBoundingClientRect();
      var thumbWidth = last.width || 56;
      if (last.right < outer.right + 2 * thumbWidth) extendStrip(1, false, true);
    }
    function extendStrip(direction, following, filling) {
      if (!dialog.open || strip.hidden || stripRequest || !stripItems.length || typeof options.navigation.extendThumbnailWindow !== "function" ||
          !(direction < 0 ? stripHasPrevious : stripHasNext)) return;
      var edge = stripItems[direction < 0 ? 0 : stripItems.length - 1], epoch = stripEpoch, userScrollVersion = stripUserScrollVersion, controller = new AbortController();
      var completed = false;
      stripRequest = controller;
      controller.thumbnailAnchor = String(currentAssetId); controller.thumbnailFollowing = Boolean(following);
      Promise.resolve().then(function () { return options.navigation.extendThumbnailWindow(direction, String(edge.asset_id), 10, controller.signal); }).then(function (result) {
        if (!result || stripRequest !== controller || epoch !== stripEpoch || !dialog.open) return;
        var seen = new Set(stripItems.map(function (item) { return String(item.asset_id); }));
        if (!Array.isArray(result.items) || result.items.length > 10) throw new Error("缩略图分页无效");
        var rows = result.items.slice();
        if (!rows.length && result.hasMore) throw new Error("缩略图分页未前进");
        var truncated = false;
        if (following || filling) {
          var activeIndex = stripItems.findIndex(function (item) { return String(item.asset_id) === String(currentAssetId); });
          var removable = direction < 0 ? stripItems.length - activeIndex - 1 : activeIndex;
          var available = Math.max(0, stripLimit() - stripItems.length + removable);
          if (!available) return;
          if (rows.length > available) { truncated = true; rows = direction < 0 ? rows.slice(-available) : rows.slice(0, available); }
        }
        if (rows.some(function (item) { var id = String(item.asset_id); if (seen.has(id)) return true; seen.add(id); return false; }))
          throw new Error("缩略图分页重复");
        var reference = Array.prototype.find.call(strip.children, function (thumb) {
          var rect = thumb.getBoundingClientRect(), outer = strip.getBoundingClientRect(); return rect.right > outer.left && rect.left < outer.right;
        });
        var referenceLeft = reference && reference.getBoundingClientRect().left;
        var excess = Math.max(0, stripItems.length + rows.length - stripLimit());
        if (direction < 0) {
          while (excess-- > 0) { stripItems.pop(); strip.lastChild.remove(); stripHasNext = true; }
          rows.slice().reverse().forEach(function (item) { strip.insertBefore(stripThumb(item), strip.firstChild); });
          stripItems = rows.concat(stripItems);
          stripHasPrevious = truncated || Boolean(result.hasMore);
        } else {
          while (excess-- > 0) { stripItems.shift(); strip.firstChild.remove(); stripHasPrevious = true; }
          rows.forEach(function (item) { strip.append(stripThumb(item)); }); stripItems = stripItems.concat(rows);
          stripHasNext = truncated || Boolean(result.hasMore);
        }
        if (reference && reference.isConnected) strip.scrollLeft += reference.getBoundingClientRect().left - referenceLeft;
        stripRetry.hidden = true;
        markStripPosition(); updateStripHighlight();
        if (options.navigation.setThumbnailEdges) options.navigation.setThumbnailEdges(stripItems[0], stripItems[stripItems.length - 1]);
        completed = true;
      }).catch(function (error) { stripFailure(error, controller, direction); })
        .finally(function () {
          if (stripRequest !== controller) return;
          stripRequest = null;
          if (completed && following && userScrollVersion === stripUserScrollVersion) revealCurrentThumbnail();
          if (completed && filling && userScrollVersion === stripUserScrollVersion) fillVisibleStripTail();
        });
    }
    if (strip) strip.addEventListener("scroll", function () {
      if (stripIgnoreScroll !== null && Math.abs(strip.scrollLeft - stripIgnoreScroll) < 1) { stripIgnoreScroll = null; return; }
      stripIgnoreScroll = null; stripScrolled = true; stripUserScrollVersion += 1;
      var first = strip.firstElementChild, width = first ? first.getBoundingClientRect().width : 0;
      if (!width) return;
      var left = strip.scrollLeft, right = strip.scrollWidth - strip.clientWidth - left;
      if (left <= width * 2 && left <= right) extendStrip(-1);
      else if (right <= width * 2) extendStrip(1);
    }, {passive:true});
    var handle = { dialog: dialog, image: image, panel: panel, extension: extension, controls: controls, title: title,
      close: dismiss, setAsset: setAsset, setPosition: function (value) { if (position) position.textContent = value || ""; },
      setNavigationEnabled: function (previousEnabled, nextEnabled) { if (!options.navigation) return; controls.children[5].disabled = !previousEnabled; controls.children[7].disabled = !nextEnabled; if (!stripScrolled) refreshNavigationWindow(); else updateStripHighlight(); },
      refreshNavigationWindow: refreshNavigationWindow,
      setNote: function (value) { imageNote.textContent = value || ""; } };
    if (options.navigation) { controls.children[5].addEventListener("click", function () { runNavigation(function () { return options.navigation.previous && options.navigation.previous(currentAssetId, handle); }); }); controls.children[7].addEventListener("click", function () { runNavigation(function () { return options.navigation.next && options.navigation.next(currentAssetId, handle); }); }); }
    if (typeof ResizeObserver !== "undefined") { var observer = new ResizeObserver(onWindowResize); observer.observe(stage); observer.observe(panel); dialog.addEventListener("close", function () { observer.disconnect(); }); }
    close.addEventListener("click", dismiss);
    dialog.addEventListener("cancel", function (event) { if (!canClose()) event.preventDefault(); });
    dialog.addEventListener("keydown", function (event) {
      if (event.defaultPrevented || (event.key !== "ArrowLeft" && event.key !== "ArrowRight") || !options.navigation) return;
      var target = event.target;
      if (target && (target.isContentEditable || (target.closest && target.closest(".photo-info-map")) || /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName || ""))) return;
      if (document.querySelector && document.querySelector("dialog[open]") !== dialog) return;
      event.preventDefault();
      var navButton = event.key === "ArrowLeft" ? previous : next;
      if (navButton && !navButton.disabled) navButton.click();
    });
    dialog.addEventListener("close", function () {
      clearDrag(true);
      if (resizeFrame !== null && typeof window.cancelAnimationFrame === "function") window.cancelAnimationFrame(resizeFrame);
      resizeFrame = null;
      generation++;
      releasePhoto();
      if (window.removeEventListener) {
        window.removeEventListener("resize", onWindowResize);
        window.removeEventListener("pointerup", onWindowPointerEnd);
        window.removeEventListener("pointercancel", onWindowPointerEnd);
        window.removeEventListener("blur", onWindowBlur);
      }
      if (historyOwned && !closingFromHistory && !navigatingToDetails && window.history.back) { pendingHistoryClose = true; window.history.back(); }
      stripEpoch += 1; if (stripRequest) { stripRequest.abort(); stripRequest = null; }
      if (options.navigation && options.navigation.setThumbnailEdges) options.navigation.setThumbnailEdges(null, null);
      if (viewerLocationSession) viewerLocationSession.live = false;
      if (mounted) mounted.dispose(); if (typeof video.pause === "function") video.pause(); video.removeAttribute("src");
      if (typeof video.load === "function") video.load(); image.removeAttribute("src"); if (strip) strip.replaceChildren(); dialog.remove();
      if (options.onClose) options.onClose(currentAssetId, handle);
      var returnTarget = typeof options.returnFocus === "function" ? options.returnFocus(currentAssetId) : options.returnFocus;
      if (returnTarget && returnTarget.isConnected) returnTarget.focus();
    });
    dialog.addEventListener("click", function (event) {
      if (event.target !== dialog || !Number.isFinite(event.clientX) || !Number.isFinite(event.clientY)) return;
      var bounds = dialog.getBoundingClientRect();
      if (event.clientX < bounds.left || event.clientX > bounds.right ||
          event.clientY < bounds.top || event.clientY > bounds.bottom) dismiss();
    });
    dialog.addEventListener("keydown", function (event) { if (event.key === "Escape" && dialog.open) { event.preventDefault(); dismiss(); } });
    dialog.showModal();
    if (options.history !== false && window.history && window.history.pushState && window.addEventListener) {
      if (activeHistoryOwner && activeHistoryOwner.listener !== onPopState && !activeHistoryOwner.isOpen()) {
        window.removeEventListener("popstate", activeHistoryOwner.listener);
        activeHistoryOwner = null;
      }
      var currentHistoryState = window.history.state;
      if (!(currentHistoryState && currentHistoryState.photoViewerKey === historyKey)) {
        if (window.history.replaceState) {
          originMarker = historyKey + "-origin";
          var markedOrigin = Object.assign({}, currentHistoryState || {}, {photoViewerOriginKey:originMarker});
          window.history.replaceState(markedOrigin, "", window.location.href);
        }
        window.history.pushState(viewerHistoryState(), "", window.location.href);
      }
      historyOwned = true; window.addEventListener("popstate", onPopState);
      activeHistoryOwner = { listener: onPopState, isOpen: function () { return dialog.open; },
        ownsTransition: function (event) {
          if (!historyOwned || window.location.href !== originUrl) return false;
          var target = event && event.state;
          if (target && target.photoViewerKey === historyKey) return !dialog.open && canReopenHistory();
          var origin = Boolean(originMarker && target && target.photoViewerOriginKey === originMarker);
          if (!origin || (!dialog.open && !pendingHistoryClose)) return false;
          pendingHistoryClose = false; return true;
        } };
    }
    close.focus();
    setAsset(assetId, {mediaType: options.mediaType});
    return handle;
  }
  function wholeCard(card, primary) {
    if (card.classList) card.classList.add("media-card-clickable");
    card.addEventListener("click", function (event) {
      if (event.defaultPrevented || event.button !== 0 || !primary || primary.disabled) return;
      if (event.target.closest && event.target.closest("button, a, input, select, textarea, summary, label")) return;
      if (window.getSelection && String(window.getSelection())) return;
      primary.click();
    });
  }
  window.AIPhotoInfo = { ownsHistoryTransition: function (event) { return Boolean(activeHistoryOwner && activeHistoryOwner.ownsTransition && activeHistoryOwner.ownsTransition(event)); }, contextBounds: contextBounds, render: render, renderAdvanced: renderAdvanced, open: open, navigateToDetails: saveDetailReturn, consumeDetailReturn: consumeDetailReturn, restoreDetailReturn: restoreDetailReturn, wholeCard: wholeCard,
    reverseLocation: { schedule: reverseSchedule, cancel: reverseCancel },
    actionDialog: actionDialog, liveBadge: liveBadge, mediaBadge: mediaBadge, decorateThumbnail: decorateThumbnail, thumbnailFrame: thumbnailFrame };
})();
