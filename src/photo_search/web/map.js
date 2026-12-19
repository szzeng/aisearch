(function () {
  "use strict";
  var API = "/api/v1/map", PAGE = 48, version = null, baiduRevision = null, cursor = null;
  var MAP_RETURN_KEY = "aisearch.map-return.v1";
  var REGION_SEARCH_HISTORY_KEY = "aisearch.map-region-search.v1", REGION_SEARCH_HISTORY_LIMIT = 20;
  var bbox = null, features = [], map = null, engine = null, sequence = 0, timer = null, baiduFallbackReason = "", cameraMoving = false, cameraZooming = false;
  var orderMode = "asset_id_desc", orderGeneration = 0;
  var assetMode = true, sourceMode = null, summaryTotal = 0, gridAssets = [], captureRevision = null, captureRules = null;
  var restoreState = null, clusterPaging = null, pendingCluster = null, cellPaging = null, focusIntent = null, pointSnapshot = null;
  var cellPageFlight = null, snapshotFlight = null, clusterSelectionController = null, gridScope = null, selectionGeneration = 0, mapLifecycle = 0, mapWindow = null, mapPreviewId = null;
  var engineName = "baidu", enginePreferences = null, preferencesUnavailable = false, viewSaveTimer = null, tileStatusTimer = null, preferenceFlight = Promise.resolve();
  var runtimeConfig = null, basemapLayer = "normal", settingsDialog = null, clearArmed = false;
  var hoverMarker = null, hoverMarkerElement = null, mouseHoverOwner = null, focusHoverOwner = null;
  var selectedAsset = null, selectedMarker = null, selectedMarkerElement = null, selectedSerial = 0, pendingFocusScroll = null, mapDragGeneration = 0;
  var regionAutocomplete = null, regionSearchMap = null, regionSearchLifecycle = null;
  var regionSearchHistory = null, regionHistoryUiBound = false, locateRequestGeneration = 0;
  var keyboardFocusMode = false, hoverEventsBound = false, highlightedOwner = null;
  var gridNodes = new Map(), gridStart = -1, gridEnd = -1, gridColumns = 0, gridStride = 0, gridFrame = null;
  function $(id) { return document.getElementById(id); }
  function resolveCurrentDeviceCenter() {
    return new Promise(function (resolve) {
      var geolocation = window.navigator && window.navigator.geolocation;
      if (!geolocation || typeof geolocation.getCurrentPosition !== "function") { resolve(null); return; }
      var settled = false, timeout = setTimeout(function () { finish(null); }, 3000);
      function finish(value) { if (settled) return; settled = true; clearTimeout(timeout); resolve(value); }
      try {
        geolocation.getCurrentPosition(function (position) {
          var coords = position && position.coords, lng = Number(coords && coords.longitude), lat = Number(coords && coords.latitude);
          finish(Number.isFinite(lng) && Number.isFinite(lat) && lng >= -180 && lng <= 180 && lat >= -90 && lat <= 90 ? [lng, lat] : null);
        }, function () { finish(null); }, { enableHighAccuracy: false, maximumAge: 120000, timeout: 2800 });
      } catch (_) { finish(null); }
    });
  }
  function normalizeRegionSearchValue(value) {
    var location = value && value.location;
    if (!location || location.lng == null || location.lat == null || location.lng === "" || location.lat === "") return null;
    var lng = Number(location.lng), lat = Number(location.lat);
    if (!Number.isFinite(lng) || !Number.isFinite(lat) || lng < -180 || lng > 180 || lat < -90 || lat > 90) return null;
    var saved = { location: { lng: lng, lat: lat } };
    ["country", "province", "city", "district", "street", "business", "title", "name", "address"].forEach(function (key) {
      if (typeof value[key] === "string" && value[key].trim()) saved[key] = value[key].trim().slice(0, 240);
    });
    return saved;
  }
  function regionHistoryEntry(value) {
    var saved = normalizeRegionSearchValue(value);
    if (!saved) return null;
    var label = saved.business || saved.title || saved.name || saved.street || saved.district || saved.city || saved.province || saved.address;
    if (!label) label = saved.location.lng.toFixed(5) + ", " + saved.location.lat.toFixed(5);
    var detail = saved.address || [saved.province, saved.city, saved.district, saved.street].filter(Boolean).join(" · ");
    return { label: label.slice(0, 240), detail: detail.slice(0, 360), value: saved };
  }
  var regionHistoryMount = null, regionHistoryStorageFailed = false;
  function loadRegionSearchHistory() {
    if (regionHistoryStorageFailed) return regionSearchHistory || [];
    try {
      var stored = JSON.parse(window.localStorage.getItem(REGION_SEARCH_HISTORY_KEY) || "[]");
      var seen = new Set();
      regionSearchHistory = (Array.isArray(stored) ? stored : []).map(function (entry) { return entry && regionHistoryEntry(entry.value); }).filter(function (entry) {
        if (!entry) return false;
        var id = JSON.stringify([entry.label, entry.value.location.lng, entry.value.location.lat]);
        if (seen.has(id)) return false; seen.add(id); return true;
      }).slice(0, REGION_SEARCH_HISTORY_LIMIT);
    } catch (_) { regionSearchHistory = regionSearchHistory || []; regionHistoryStorageFailed = true; }
    return regionSearchHistory;
  }
  function saveRegionSearchHistory(entries) {
    regionSearchHistory = entries.slice(0, REGION_SEARCH_HISTORY_LIMIT);
    try { window.localStorage.setItem(REGION_SEARCH_HISTORY_KEY, JSON.stringify(regionSearchHistory)); }
    catch (_) { regionHistoryStorageFailed = true; }
  }
  function hideRegionSearchHistory() { if (regionHistoryMount) regionHistoryMount.close(); }
  function rememberRegionSearch(value) {
    var entry = regionHistoryEntry(value);
    if (!entry) return;
    var identity = JSON.stringify([entry.label, entry.value.location.lng, entry.value.location.lat]);
    saveRegionSearchHistory([entry].concat(loadRegionSearchHistory().filter(function (old) {
      return JSON.stringify([old.label, old.value.location.lng, old.value.location.lat]) !== identity;
    })));
  }
  function bindRegionSearchHistoryUi() {
    if (regionHistoryUiBound || !window.SearchHistory) return;
    var input = $("map-region-query");
    if (!input || typeof input.addEventListener !== "function") return;
    regionHistoryUiBound = true;
    regionHistoryMount = window.SearchHistory.mount(input, {
      read: loadRegionSearchHistory,
      label: function (entry) { return entry.label; },
      detail: function (entry) { return entry.detail; },
      select: function (entry) {
        if (!regionSearchMap || !regionAutocomplete || regionSearchMap !== map || regionSearchLifecycle !== mapLifecycle || engineName !== "baidu") return;
        input.value = entry.label;
        if (locateBaiduRegionValue(entry.value, regionSearchMap)) rememberRegionSearch(entry.value);
      },
      remove: function (entry) {
        var id = JSON.stringify([entry.label, entry.value.location.lng, entry.value.location.lat]);
        saveRegionSearchHistory(loadRegionSearchHistory().filter(function (old) { return JSON.stringify([old.label, old.value.location.lng, old.value.location.lat]) !== id; }));
      },
      clear: function () {
        regionSearchHistory = [];
        try { window.localStorage.removeItem(REGION_SEARCH_HISTORY_KEY); } catch (_) { regionHistoryStorageFailed = true; }
      }
    });
  }
  function bindMapCurrentLocationButton() {
    var button = $("map-locate-current");
    if (!button || button.dataset.bound === "true") return;
    button.dataset.bound = "true";
    button.addEventListener("click", function () {
      var targetMap = map, targetEngine = engineName, lifecycle = mapLifecycle, request = ++locateRequestGeneration;
      if (!targetMap) { $("notice").textContent = "地图尚未就绪，暂时无法定位。"; return; }
      button.disabled = true; button.setAttribute("aria-busy", "true");
      $("notice").textContent = "正在获取当前位置…";
      resolveCurrentDeviceCenter().then(function (center) {
        if (request !== locateRequestGeneration || lifecycle !== mapLifecycle || targetMap !== map || targetEngine !== engineName) return;
        if (!center) { $("notice").textContent = "未能获取当前位置，请检查浏览器的位置权限后重试。"; return; }
        try {
          if (targetEngine === "baidu") targetMap.centerAndZoom(new window.BMap.Point(center[0], center[1]), 13);
          else if (typeof targetMap.flyTo === "function") targetMap.flyTo({ center: center, zoom: 13 });
          else targetMap.jumpTo({ center: center, zoom: 13 });
          $("notice").textContent = "";
        } catch (_) { $("notice").textContent = "地图定位失败，请重试。"; }
      }).finally(function () {
        if (request === locateRequestGeneration) { button.disabled = false; button.removeAttribute("aria-busy"); }
      });
    });
  }
  function isTimeOrder() { return orderMode === "capture_time_desc" || orderMode === "capture_time_asc"; }
  var MAP_SLOW_MS = 3000, MAP_REQUEST_MS = 15000, MAP_CYCLE_MS = 20000;
  var viewportController = new AbortController(), lifecycleController = new AbortController(), slowReadTimer = null;
  function cancelLifecycle() { lifecycleController.abort(); lifecycleController = new AbortController(); }
  function cancelViewport() {
    clearPendingClusterNotice();
    pendingCluster = null;
    if (clusterSelectionController) { clusterSelectionController.abort(); clusterSelectionController = null; }
    snapshotFlight = null;
    clearTimeout(slowReadTimer); slowReadTimer = null;
    if (mapWindow) { mapWindow.dispose(); mapWindow = null; var grid = $("grid"); if (grid) grid.classList.remove("map-window-host"); }
    viewportController.abort();
    viewportController = new AbortController();
  }
  function mapJson(url, options, cycle) {
    var parent = options.signal, controller = new AbortController();
    var duration = cycle ? Math.min(MAP_REQUEST_MS, Math.max(0, cycle.deadline - Date.now())) : MAP_REQUEST_MS;
    var timer, parentAbort, timedOut = false, startedAt = Date.now(), responseAt = null;
    var kind = url.indexOf("/points") >= 0 ? "points" : (url.indexOf("/location-summaries") >= 0 ? "members" : "assets");
    var interrupted = new Promise(function (_resolve, reject) {
      function fail(timeout) {
        if (timeout) timedOut = true;
        controller.abort();
        var error = new Error(timeout ? "地图读取超时" : "地图读取已取消");
        error.name = timeout ? "TimeoutError" : "AbortError"; reject(error);
      }
      parentAbort = function () { fail(false); };
      if (parent && parent.aborted) parentAbort();
      else if (parent && parent.addEventListener) parent.addEventListener("abort", parentAbort, {once:true});
      timer = setTimeout(function () { fail(true); }, duration);
    });
    var request = fetch(url, Object.assign({}, options, {signal:controller.signal})).then(function (r) {
      responseAt = Date.now();
      return r.json().then(function (x) {
        if (!r.ok) { var error = new Error(x.message || x.detail || "请求失败"); error.status = r.status; throw error; }
        return x;
      });
    }).catch(function (error) {
      if (timedOut) { var timeout = new Error("地图读取超时"); timeout.name = "TimeoutError"; throw timeout; }
      throw error;
    });
    return Promise.race([request, interrupted]).finally(function () {
      var elapsed = Date.now() - startedAt;
      if (elapsed >= MAP_SLOW_MS && typeof console !== "undefined" && console.warn)
        console.warn("map_read", kind, "total_ms=" + elapsed, "response_ms=" + (responseAt === null ? "pending" : responseAt - startedAt), "timeout=" + timedOut);
      clearTimeout(timer);
      if (parent && parent.removeEventListener) parent.removeEventListener("abort", parentAbort);
    });
  }
  function boundedMapOperation(operation, signal, cycle) {
    var timer, onAbort;
    var stopped = new Promise(function (_resolve, reject) {
      function fail(name) { var error = new Error(name === "TimeoutError" ? "地图读取超时" : "地图读取已取消"); error.name = name; reject(error); }
      onAbort = function () { fail("AbortError"); };
      if (signal && signal.aborted) onAbort();
      else if (signal) signal.addEventListener("abort", onAbort, {once:true});
      timer = setTimeout(function () { fail("TimeoutError"); }, Math.min(MAP_REQUEST_MS, Math.max(0, cycle.deadline - Date.now())));
    });
    return Promise.race([operation, stopped]).finally(function () { clearTimeout(timer); if (signal) signal.removeEventListener("abort", onAbort); });
  }
  function req(url, lifecycleRead, signal, cycle) {
    var mapRead = url.indexOf(API + "/assets?") === 0 || url.indexOf(API + "/points?") === 0 || url === API + "/summary" || url === API + "/points";
    var options = { credentials: "same-origin", signal: signal || (lifecycleRead ? lifecycleController.signal : (mapRead ? viewportController.signal : undefined)) };
    if (mapRead) return mapJson(url, options, cycle);
    return fetch(url, options).then(function (r) { return r.json().then(function (x) {
      if (!r.ok) { var error = new Error(x.message || x.detail || "请求失败"); error.status = r.status; throw error; }
      return x;
    }); });
  }
  function csrfToken() {
    var match = document.cookie.match(/(?:^|;\s*)ps_csrf=([^;]+)/);
    return match ? decodeURIComponent(match[1]) : "";
  }
  function mutateSettings(method, body) {
    return fetch(API + (engineName === "baidu" ? "/baidu/provider-settings" : "/provider-settings") + (method === "DELETE" ? (engineName === "baidu" ? "/ak" : "/key") : ""), {
      method: method, credentials: "same-origin", cache: "no-store",
      headers: Object.assign({ "X-CSRF-Token": csrfToken() }, body ? { "Content-Type": "application/json" } : {}),
      body: body ? JSON.stringify(body) : undefined
    }).then(function (r) { return r.json().then(function (x) { if (!r.ok) throw new Error(x.detail || x.message || "保存失败"); return x; }); });
  }
  function runtime() {
    return fetch(API + (engineName === "baidu" ? "/baidu/provider-runtime" : "/provider-runtime"), { credentials: "same-origin", cache: "no-store" }).then(function (r) {
      return r.json().then(function (x) { if (!r.ok) throw new Error("地图运行配置不可用"); return x; });
    });
  }
  function setBaseLayer(layer) {
    basemapLayer = (engineName === "baidu" ? ["normal", "satellite", "hybrid"] : ["vector", "imagery"]).indexOf(layer) >= 0 ? layer : (engineName === "baidu" ? "normal" : "vector");
    var control = $("map-layer");
    if (control) control.value = basemapLayer;
    if (map && engineName === "maplibre") { ["td-vec-layer","td-cva-layer","td-img-layer","td-cia-layer"].forEach(function (id) { if (map.getLayer(id)) map.setLayoutProperty(id,"visibility", window.AISEARCH_MAP_CONFIG.layerIds(basemapLayer).indexOf(id) >= 0 ? "visible" : "none"); }); return; }
    if (map) map.setMapType(basemapLayer === "satellite" ? BMAP_SATELLITE_MAP :
      basemapLayer === "hybrid" ? BMAP_HYBRID_MAP : BMAP_NORMAL_MAP);
  }
  function setSettingsStatus(message) { $("map-settings-status").textContent = message; }
  function loadSettingsUi() {
    $("map-engine").value = preferencesUnavailable ? "" : engineName;
    return req(API + (engineName === "baidu" ? "/baidu/provider-settings" : "/provider-settings")).then(function (state) {
      $("map-key-clear").disabled = !state.configured;
      $("map-default-layer").innerHTML = engineName === "baidu" ? '<option value="normal">标准地图</option><option value="satellite">卫星影像</option><option value="hybrid">混合地图</option>' : '<option value="vector">标准地图</option><option value="imagery">卫星影像</option>';
      $("map-default-layer").value = state.default_layer || (engineName === "baidu" ? "normal" : "vector");
      $("map-engine").value = preferencesUnavailable ? "" : engineName;
      document.querySelector('label[for="map-key"]').textContent = engineName === "baidu" ? "百度地图浏览器端 AK" : "天地图 Key";
      $("map-key-hint").textContent = engineName === "baidu" ? "打开百度地图后，待准备照片的 GPS 坐标会自动发送给百度；百度地图也会收到 AK 和地图瓦片坐标。请勿在聊天中发送 Key。" : "天地图会收到 Key 和当前瓦片坐标的 HTTPS 请求。请勿在聊天中发送 Key。";
      $("map-key-link").href = engineName === "baidu" ? "https://lbsyun.baidu.com/apiconsole/key" : "https://console.tianditu.gov.cn/";
      $("map-key-link").textContent = engineName === "baidu" ? "百度地图官方 AK 申请入口" : "天地图官方 Key 申请入口";
      setSettingsStatus(state.status === "CONFIGURED" ? "已配置（Key 不回显）" :
        state.status === "CONFIG_UNREADABLE" ? "地图配置无法读取。" : "未配置地图服务，照片列表仍可用。");
      if (state.configured && (!runtimeConfig || runtimeConfig.status !== "CONFIGURED")) {
        return runtime().then(function (current) { runtimeConfig=current; }).catch(function () {
          setSettingsStatus("地图运行配置读取失败，请重试。");
        });
      }
    }).catch(function () { setSettingsStatus("地图设置读取失败。"); });
  }
  var coordinatePreparing = false, coordinateBusy = false, coordinateAutoFailed = false, coordinateAutoTimer = null, coordinateAutoRevision = null, coordinateErrors = 0, coordinatePoll = null, coordinateConfigChanging = false, coordinatePageActive = true, coordinatePageGeneration = 0;
  var coordinateChannel = null;
  function cancelCoordinatePreparation(broadcast) {
    coordinatePreparing=false; coordinateAutoRevision=null;
    var status = $("map-coordinate-status"); if (status) status.textContent = "";
    if (broadcast && coordinateChannel) coordinateChannel.postMessage("cancel");
  }
  function openCoordinateChannel() {
    if (coordinateChannel || typeof window.BroadcastChannel !== "function") return;
    coordinateChannel=new window.BroadcastChannel("aisearch-baidu-coordinate-control-v1");
    coordinateChannel.onmessage=function (event) { if (event.data === "cancel") cancelCoordinatePreparation(false); };
  }
  function disposeRegionSearch() {
    hideRegionSearchHistory();
    var autocomplete = regionAutocomplete;
    regionAutocomplete = null; regionSearchMap = null; regionSearchLifecycle = null;
    if (autocomplete && typeof autocomplete.dispose === "function") {
      try { autocomplete.dispose(); } catch (_) { /* Continue tearing down the map. */ }
    }
    var control = $("map-region-search");
    if (control) control.hidden = true;
  }
  function isBaiduSearchCoordinate(value) {
    var country = String(value && value.country || "").trim();
    if (country) return /^(中国|中华人民共和国|china|people's republic of china)$/i.test(country);
    var province = String(value && value.province || "").trim();
    var city = String(value && value.city || "").trim();
    return /(省|市|自治区|特别行政区)$/.test(province) || /市$/.test(city);
  }
  function locateBaiduRegionValue(value, targetMap) {
    var saved = normalizeRegionSearchValue(value);
    if (!saved) { $("notice").textContent = "未取得有效坐标，请选择更具体的地点。"; return false; }
    var zoom = saved.business || saved.title || saved.name ? 17 : saved.street ? 16 : saved.district ? 13 : saved.city ? 11 : 7;
    var useBaiduCoordinates = isBaiduSearchCoordinate(saved), previousCoordType = window.BMap.coordType;
    if (useBaiduCoordinates && typeof window.BMAP_COORD_BD09 === "undefined") {
      $("notice").textContent = "百度地图未提供 BD-09 坐标模式，无法定位此结果。"; return false;
    }
    try {
      $("notice").textContent = "";
      if (useBaiduCoordinates) window.BMap.coordType = window.BMAP_COORD_BD09;
      targetMap.centerAndZoom(new window.BMap.Point(saved.location.lng, saved.location.lat), zoom);
      return true;
    } catch (_) { $("notice").textContent = "地图定位失败，请重新选择地点。"; return false; }
    finally { if (useBaiduCoordinates) window.BMap.coordType = previousCoordType; }
  }
  function bindBaiduRegionSearch(lifecycle, targetMap) {
    if (regionAutocomplete && regionSearchMap === targetMap && regionSearchLifecycle === lifecycle) return;
    disposeRegionSearch();
    if (engineName !== "baidu" || !targetMap || !window.BMap || typeof window.BMap.Autocomplete !== "function") return;
    var input = $("map-region-query"), control = $("map-region-search");
    if (!input || !control) return;
    var instance;
    try {
      instance = new window.BMap.Autocomplete({ input: input, onConfirm: function (event) {
        if (regionAutocomplete !== instance || regionSearchMap !== targetMap || regionSearchLifecycle !== lifecycle || coordinateConfigChanging ||
            lifecycle !== mapLifecycle || map !== targetMap || engineName !== "baidu") return;
        var item = event && (event.item || event);
        var value = item && item.value;
        hideRegionSearchHistory();
        if (locateBaiduRegionValue(value, targetMap)) rememberRegionSearch(value);
      }});
    } catch (_) {
      $("notice").textContent = "地区联想搜索暂不可用。"; return;
    }
    regionAutocomplete = instance; regionSearchMap = targetMap; regionSearchLifecycle = lifecycle;
    bindRegionSearchHistoryUi();
    control.hidden = false;
  }
  openCoordinateChannel();
  window.addEventListener("pagehide", function () {
    cancelViewport(); cancelLifecycle(); pointSnapshot=null; sequence++; cameraMoving=false; cameraZooming=false;
    coordinatePageActive=false; coordinatePageGeneration++; var wasFailed = coordinateAutoFailed; cancelCoordinatePreparation(false); coordinateAutoFailed=wasFailed;
    clearInterval(coordinateAutoTimer); coordinateAutoTimer=null; coordinatePoll=null;
    if (coordinateChannel) { coordinateChannel.close(); coordinateChannel=null; }
    disposeRegionSearch();
  });
  window.addEventListener("pageshow", function (event) {
    if (!coordinatePageActive) { coordinatePageActive=true; coordinatePageGeneration++; }
    openCoordinateChannel();
    if (map && engineName === "baidu") { bindBaiduRegionSearch(mapLifecycle, map); startCoordinateAutomatic(); }
    if (event && event.persisted) {
      if (map) { refresh(); if (focusIntent && !focusIntent.asset) requestFocusAsset(focusIntent); }
      else if (engineName) init();
    }
  });
  function coordinatePost(path, body) {
    return fetch(API + path, {method:"POST", credentials:"same-origin", cache:"no-store",
      headers:{"X-CSRF-Token":csrfToken(), "Content-Type":"application/json"}, body:JSON.stringify(body)})
      .then(function (r) { if (!r.ok) throw new Error("坐标准备请求失败"); return r.json(); });
  }
  function prepareCoordinates() {
    if (!coordinatePageActive || coordinateConfigChanging || coordinateBusy || engineName !== "baidu" || !map) return;
    coordinatePreparing = true; coordinateBusy = true;
    var status = $("map-coordinate-status"), diagnostic = $("map-coordinate-diagnostics");
    if (status) status.textContent = "正在准备地图照片…";
    if (diagnostic) diagnostic.textContent = "正在准备照片坐标。";
    var lastId = 0, savedCount = 0;
    function step() {
      if (!coordinatePreparing || !coordinatePageActive || engineName !== "baidu") return Promise.resolve();
      return coordinatePost("/baidu/coordinate-batch", {after_asset_id:lastId}).then(function (body) {
        var items = body.items;
        if (!items.length || !coordinatePreparing || !coordinatePageActive) return false;
        lastId = items[items.length - 1].asset_id;
        return window.AISEARCH_BAIDU.convertPoints(items.map(function (item) { return [item.longitude,item.latitude]; }),
          function () { return coordinatePreparing && coordinatePageActive; }).then(function (converted) {
          if (!coordinatePreparing || !coordinatePageActive || engineName !== "baidu") return false;
          var rows = items.map(function (item, i) { return {asset_id:item.asset_id, geo_fact_id:item.geo_fact_id,
            input_revision:item.input_revision, fact_revision:item.fact_revision,
            source_longitude:item.longitude, source_latitude:item.latitude,
            longitude:converted[i][0], latitude:converted[i][1]}; });
          return coordinatePost("/baidu/coordinate-candidates", {items:rows}).then(function (result) {
            savedCount += result.saved;
            if (status) status.textContent = "正在准备地图照片…已处理 " + savedCount + " 项";
            if (diagnostic) diagnostic.textContent = "本次已准备 " + savedCount + " 项照片坐标。";
            return true;
          });
        });
      }).then(function (more) { if (more && coordinatePreparing && coordinatePageActive) return step(); });
    }
    var locks = window.navigator && window.navigator.locks;
    var operation = !locks || typeof locks.request !== "function" ? Promise.reject(new Error("locks unavailable")) :
      locks.request("aisearch-baidu-coordinate-preparation-v1", {mode:"exclusive", ifAvailable:true}, function (lock) {
        if (!lock) throw new Error("another tab is preparing coordinates");
        if (!coordinatePreparing || !coordinatePageActive || engineName !== "baidu") return;
        var key = runtimeConfig && runtimeConfig.ak;
        var loaded = window.BMap ? Promise.resolve() : (key ? window.AISEARCH_BAIDU.load(key) : Promise.reject(new Error("no key")));
        return loaded.then(step);
      });
    operation.then(function () {
      var completed = coordinatePreparing;
      coordinatePreparing = false; coordinateBusy = false; coordinateErrors=0;
      if (status) status.textContent = "";
      if (diagnostic) diagnostic.textContent = completed ? "本次准备完成，共处理 " + savedCount + " 项照片坐标。" : "坐标准备已停止。";
      if (savedCount && coordinatePageActive && map && engineName === "baidu") refresh();
    }).catch(function (error) {
      var wasRunning = coordinatePreparing, busy = error && error.message === "another tab is preparing coordinates";
      if (busy) coordinateAutoRevision=null;
      if (wasRunning && !busy) { coordinateAutoRevision=null; coordinateErrors++; coordinateAutoFailed=coordinateErrors>=3; if (coordinatePageActive) $("notice").textContent = coordinateAutoFailed ? "百度坐标准备暂时停止，请检查网络或 AK 后重新打开地图。" : "百度坐标准备遇到问题，稍后自动重试。"; }
      if (status) status.textContent = "";
      if (diagnostic) diagnostic.textContent = busy ? "另一个页面正在准备照片坐标。" : "坐标准备未完成；详情请查看页面提示。";
      coordinatePreparing = false; coordinateBusy = false;
    });
  }
  function startCoordinateAutomatic() {
    if (!coordinatePageActive || engineName !== "baidu" || !map || coordinateAutoTimer) return;
    coordinateAutoRevision = null;
    function check() {
      if (!coordinatePageActive || coordinateConfigChanging || coordinatePoll || engineName !== "baidu" || !map || coordinateBusy || coordinateAutoFailed) return;
      var pageGeneration = coordinatePageGeneration, mapGeneration = mapLifecycle, poll = {}; coordinatePoll=poll;
      req(API + "/baidu/coordinate-revisions").then(function (state) {
        if (pageGeneration !== coordinatePageGeneration || mapGeneration !== mapLifecycle || !coordinatePageActive || coordinateConfigChanging || engineName !== "baidu" || !map || coordinateBusy || coordinateAutoFailed) return;
        if (coordinateAutoRevision === null || coordinateAutoRevision !== state.member) {
          coordinateAutoRevision = state.member; prepareCoordinates();
        } else { coordinateErrors=0; }
      }).catch(function () { if (pageGeneration === coordinatePageGeneration && mapGeneration === mapLifecycle && !coordinateConfigChanging) { coordinateErrors++; coordinateAutoFailed=coordinateErrors>=3; } }).finally(function () { if (coordinatePoll === poll) coordinatePoll=null; });
    }
    coordinateAutoTimer=setInterval(check,60000); check();
  }
  function connectSettingsUi() {
    settingsDialog = $("map-settings");
    $("map-engine").addEventListener("change", function () {
      var select=this, next=this.value, body={engine:next}, view=currentView();
      if (!next) return;
      coordinateConfigChanging=true; cancelCoordinatePreparation(true);
      clearTimeout(viewSaveTimer); viewSaveTimer=null;
      if (view) { body.view_engine=engineName; body.view=view; }
      select.disabled=true;
      preferenceFlight = preferenceFlight.catch(function () {}).then(function () { return saveEnginePreferences(body); });
      preferenceFlight.then(function () { teardownMap(); location.reload(); }).catch(function () {
        coordinateConfigChanging=false; select.disabled=false; select.value=preferencesUnavailable ? "" : engineName; setSettingsStatus("引擎选择保存失败。");
      });
    });
    $("map-settings-open").addEventListener("click", function () {
      loadSettingsUi().then(function () {
        settingsDialog.showModal(); $("map-key").focus();
      });
    });
    settingsDialog.addEventListener("close", function () { $("map-settings-open").focus(); });
    $("map-default-layer").addEventListener("change", function () {
      var layer = this.value;
      mutateSettings("PUT", {default_layer: layer}).then(function () { setBaseLayer(layer); })
        .catch(function () { setSettingsStatus("默认地图保存失败。"); });
    });
    $("map-key-save").addEventListener("click", function () {
      var input = $("map-key"), key = input.value; input.value = "";
      if (!key) { setSettingsStatus("请输入 AK。" ); return; }
      if (engineName === "baidu") { coordinateConfigChanging=true; cancelCoordinatePreparation(true); }
      mutateSettings("PUT", engineName === "baidu" ? {ak:key} : {key:key}).then(function () {
        $("map-key-clear").disabled = false;
        setSettingsStatus("AK 已保存，正在打开地图。");
        settingsDialog.close();
        if (map) { location.reload(); return; }
        coordinateConfigChanging=false; coordinateAutoFailed=false; coordinateErrors=0; init();
      }).catch(function () { coordinateConfigChanging=false; setSettingsStatus("AK 保存失败，请检查输入和本机存储。"); });
    });
    $("map-key-clear").addEventListener("click", function () {
      if (!clearArmed) { clearArmed = true; this.textContent = "再次点击确认清除";
        setTimeout(function () { clearArmed = false; $("map-key-clear").textContent = "清除 AK"; }, 5000); return; }
      clearArmed = false; coordinateConfigChanging=true; cancelCoordinatePreparation(true);
      mutateSettings("DELETE").then(function () { location.reload(); })
        .catch(function () { coordinateConfigChanging=false; setSettingsStatus("清除失败，原配置保留。"); });
    });
    $("map-key-test").addEventListener("click", function () {
      var key = $("map-key").value || (runtimeConfig && (runtimeConfig.ak || runtimeConfig.key));
      if (!key) { $("map-connection-status").textContent = "请先输入 AK。"; return; }
      $("map-connection-status").textContent = "正在加载 SDK；底图状态待检查。";
      (engineName === "baidu" ? window.AISEARCH_BAIDU.load(key) : window.AISEARCH_MAP_ENGINE.loadLibre()).then(function () {
        $("map-connection-status").textContent = "SDK 已加载；请在地图显示后确认底图是否可用。";
      }).catch(function () { $("map-connection-status").textContent = "SDK 不可用，请检查 AK、来源限制和网络。"; });
    });
    if (new URLSearchParams(location.search).get("settings") === "1" && window.AISEARCH_MAP_ENGINE) {
      var clean = new URLSearchParams(location.search); clean.delete("settings");
      history.replaceState(null, "", location.pathname + (clean.toString() ? "?" + clean.toString() : "") + location.hash);
      loadSettingsUi().then(function () { settingsDialog.showModal(); });
    }
  }
  function bounds() { return engine ? engine.bounds() : null; }
  function sameBounds(left, right) {
    return Boolean(left && right && (left.coordinate_mode || "wgs84") === (right.coordinate_mode || "wgs84") && ["west", "south", "east", "north"].every(function (key) {
      return Number.isFinite(Number(left[key])) && Number(left[key]) === Number(right[key]);
    }));
  }
  function sameCaptureAssets(left, right) {
    function signature(rows) {
      return JSON.stringify((rows || []).map(function (asset) {
        return { asset_id: asset.asset_id, capture_time: asset.capture_time || null };
      }));
    }
    return signature(left) === signature(right);
  }
  function params(b) {
    var q = new URLSearchParams();
    if (b) Object.keys(b).forEach(function (k) { q.set(k, String(b[k])); });
    return q;
  }
  function endpoint(path, b) {
    var q = params(b);
    if (path === "/points") {
      if (map) q.set("zoom", String(Math.round(map.getZoom())));
      q.set("include_display_time", "true");
      if (engineName === "baidu") { q.set("grid", "true"); q.set("baidu_candidates", "true"); }
      else if (isTimeOrder()) q.set("include_capture", "true");
    }
    var query = q.toString(); return API + path + (query ? "?" + query : "");
  }
  function extent() { bbox = engineName === "baidu" && engine && engine.directBounds ? (engine.directBounds() || bounds()) : bounds(); return bbox; }
  function title(total) { $("grid-title").textContent = "附近照片（候选范围） · " + total + " 项"; }
  function validPhotoCoordinates(coordinates) {
    if (!Array.isArray(coordinates) || coordinates.length < 2 || coordinates[0] === null || coordinates[0] === undefined || coordinates[1] === null || coordinates[1] === undefined || coordinates[0] === "" || coordinates[1] === "") return false;
    var longitude = Number(coordinates[0]), latitude = Number(coordinates[1]);
    return Number.isFinite(longitude) && Number.isFinite(latitude) && longitude >= -180 && longitude <= 180 && latitude >= -90 && latitude <= 90;
  }
  function updateSelectedTile() {
    var box = $("grid");
    if (!box || !box.querySelectorAll) return;
    box.querySelectorAll(".tile").forEach(function (tile) {
      tile.classList.toggle("map-photo-selected", Boolean(selectedAsset && String(tile.dataset.assetId) === String(selectedAsset.asset_id)));
    });
    if (pendingFocusScroll && selectedAsset && String(pendingFocusScroll) === String(selectedAsset.asset_id)) {
      var target = mapWindow ? mapWindow.viewerFocusTarget(pendingFocusScroll) : null;
      if (!target) gridNodes.forEach(function (tile) { if (String(tile.dataset.assetId) === String(pendingFocusScroll)) target = tile; });
      if (target) { pendingFocusScroll = null; target.scrollIntoView({block:"nearest", inline:"nearest"}); }
    }
  }
  function selectPhoto(asset, ensureVisible) {
    if (!asset || !validPhotoCoordinates([asset.longitude, asset.latitude]) || !map) return;
    selectedAsset = asset; updateSelectedTile();
    if (selectedMarker) { if (engineName === "baidu") selectedMarker.hide(); else if (selectedMarkerElement) selectedMarkerElement.style.display = "none"; }
    var serial = ++selectedSerial, targetMap = map, targetEngine = engineName, dragGeneration = mapDragGeneration;
    var coords = [Number(asset.longitude), Number(asset.latitude)];
    var conversion = Promise.resolve(coords);
    conversion.then(function (point) {
      if (serial !== selectedSerial || targetMap !== map || targetEngine !== engineName) return;
      if (targetEngine === "baidu") {
        var position = new BMap.Point(point[0], point[1]);
        if (!selectedMarker) { selectedMarker = new BMap.Marker(position); targetMap.addOverlay(selectedMarker); }
        else selectedMarker.setPosition(position);
        selectedMarker.show();
        if (ensureVisible && dragGeneration === mapDragGeneration && targetMap.getBounds && !targetMap.getBounds().containsPoint(position)) targetMap.panTo(position);
      } else {
        if (!selectedMarker) { selectedMarkerElement = document.createElement("div"); selectedMarkerElement.className = "map-photo-hover-marker"; selectedMarker = new maplibregl.Marker({element:selectedMarkerElement,anchor:"center"}).setLngLat(point).addTo(targetMap); }
        else selectedMarker.setLngLat(point);
        selectedMarkerElement.style.display = "block";
        if (ensureVisible && dragGeneration === mapDragGeneration && targetMap.getBounds && !targetMap.getBounds().contains(point)) targetMap.panTo(point);
      }
    }).catch(function () { if (serial === selectedSerial && selectedMarker) { if (targetEngine === "baidu") selectedMarker.hide(); else if (selectedMarkerElement) selectedMarkerElement.style.display = "none"; } });
  }
  function hoverOwner(node) {
    var box = $("grid");
    while (node && node !== box) {
      if (node.__mapPhotoHover) return node;
      node = node.parentNode;
    }
    return null;
  }
  function setHoverMarker(owner) {
    var data = owner && owner.__mapPhotoHover, coordinates = data && data.coordinates;
    if (!map || !data || !validPhotoCoordinates(coordinates)) {
      if (hoverMarker && engineName === "baidu") hoverMarker.hide();
      if (hoverMarkerElement) hoverMarkerElement.style.display = "none";
      return;
    }
    if (engineName === "maplibre") {
      if (!hoverMarker) { hoverMarkerElement = document.createElement("div"); hoverMarkerElement.className = "map-photo-hover-marker"; hoverMarker = new maplibregl.Marker({element:hoverMarkerElement,anchor:"center"}).setLngLat(coordinates).addTo(map); }
      else hoverMarker.setLngLat(coordinates);
      hoverMarkerElement.style.display = "block"; return;
    }
    var point = new BMap.Point(coordinates[0], coordinates[1]);
    if (!hoverMarker) { hoverMarker = new BMap.Marker(point); map.addOverlay(hoverMarker); }
    else hoverMarker.setPosition(point);
    hoverMarker.show();
  }
  function updateHoverMarker() {
    var owner = mouseHoverOwner || focusHoverOwner;
    setHoverMarker(owner);
    if (highlightedOwner !== owner) {
      if (highlightedOwner && highlightedOwner.classList) highlightedOwner.classList.remove("map-photo-hover-active");
      highlightedOwner = owner;
      if (owner && owner.classList) owner.classList.add("map-photo-hover-active");
    }
  }
  var hoverLocationTarget = null;
  function clearHoverLocation() {
    if (hoverLocationTarget && window.AIPhotoInfo && window.AIPhotoInfo.reverseLocation) window.AIPhotoInfo.reverseLocation.cancel(hoverLocationTarget);
    hoverLocationTarget = null;
    var line = $("map-hover-location");
    if (line) { line.textContent = ""; line.hidden = true; }
  }
  function showHoverLocation(owner) {
    clearHoverLocation();
    if (!owner || mapPreviewId !== null) return;
    var data = owner.__mapPhotoHover, line = $("map-hover-location");
    if (!data || !line) return;
    var local = (data.admin_names || []).join(" · ");
    function display(text) {
      line.textContent = text; line.hidden = !text;
    }
    display(local);
    if (!map || engineName !== "baidu" || typeof BMap === "undefined" || typeof BMap.Point !== "function" ||
        !window.AIPhotoInfo || !window.AIPhotoInfo.reverseLocation || !validPhotoCoordinates(data.coordinates)) return;
    var targetMap = map, targetLifecycle = mapLifecycle;
    var target = {point:new BMap.Point(data.coordinates[0], data.coordinates[1]),
      valid:function () { return mouseHoverOwner === owner && mapPreviewId === null && map === targetMap && mapLifecycle === targetLifecycle && engineName === "baidu"; }, started:function () {},
      update:function (text, success) { display(success ? text : [local, text].filter(Boolean).join("；")); }};
    hoverLocationTarget = target; window.AIPhotoInfo.reverseLocation.schedule(target);
  }
  function clearPhotoHover() {
    clearHoverLocation();
    mouseHoverOwner = null; focusHoverOwner = null;
    updateHoverMarker();
  }
  function bindPhotoHover() {
    if (hoverEventsBound) return;
    var box = $("grid");
    if (!box) return;
    hoverEventsBound = true;
    box.addEventListener("pointerover", function (event) {
      if (event.pointerType !== "mouse" && event.pointerType !== "pen") return;
      var owner = hoverOwner(event.target), previous = hoverOwner(event.relatedTarget);
      if (owner && owner !== previous) { mouseHoverOwner = owner; updateHoverMarker(); showHoverLocation(owner); }
    });
    box.addEventListener("pointerout", function (event) {
      if (event.pointerType !== "mouse" && event.pointerType !== "pen") return;
      var owner = hoverOwner(event.target), next = hoverOwner(event.relatedTarget);
      if (owner && owner !== next && mouseHoverOwner === owner) { mouseHoverOwner = null; updateHoverMarker(); clearHoverLocation(); }
    });
    box.addEventListener("focusin", function (event) {
      if (!keyboardFocusMode) return;
      var owner = hoverOwner(event.target);
      if (owner) { focusHoverOwner = owner; updateHoverMarker(); }
    });
    box.addEventListener("focusout", function (event) {
      var owner = hoverOwner(event.target), next = hoverOwner(event.relatedTarget);
      if (owner && owner !== next && focusHoverOwner === owner) { focusHoverOwner = null; updateHoverMarker(); }
    });
    document.addEventListener("keydown", function (event) {
      if (event.key === "Tab") keyboardFocusMode = true;
    });
    document.addEventListener("pointerdown", function (event) {
      keyboardFocusMode = false;
      focusHoverOwner = null;
      if (event.pointerType === "touch") { mouseHoverOwner = null; clearHoverLocation(); }
      updateHoverMarker();
    });
  }
  function addPhotoHoverData(node, assetId, longitude, latitude, adminNames) {
    node.__mapPhotoHover = { asset_id: assetId, coordinates: [longitude, latitude], admin_names: adminNames };
  }
  function syncOrderControls() {
    $("map-order").value = orderMode;
  }
  function setOrderMode(value) {
    if (!["asset_id_desc", "capture_time_desc", "capture_time_asc"].includes(value) || value === orderMode) return;
    orderGeneration++; orderMode = value;
    syncOrderControls(); refreshOrder();
  }
  function saveMapReturnSnapshot() {
    if (!map || version === null || !window.sessionStorage) return false;
    var center = map.getCenter(), zoom = Number(map.getZoom());
    var scroll = Number(window.scrollY || window.pageYOffset || 0);
    var snapshot = {
      version: version,
      engine: engineName,
      center: [Number(center.lng), Number(center.lat)],
      zoom: zoom,
      order: orderMode,
      scroll: Math.max(0, isFinite(scroll) ? scroll : 0),
      viewOnly: true,
    };
    if (!snapshot.center.every(isFinite) || !isFinite(zoom) || zoom < 0 || zoom > 19) return false;
    try { window.sessionStorage.setItem(MAP_RETURN_KEY, JSON.stringify(snapshot)); return true; }
    catch (_) { return false; }
  }
  function makeGridTile(a) {
    var tile = document.createElement("article"), img = document.createElement("img"), imageButton = document.createElement("button");
    addPhotoHoverData(tile, a.asset_id, a.longitude, a.latitude, a.admin_names);
    tile.className = "tile"; if (selectedAsset && String(selectedAsset.asset_id) === String(a.asset_id)) tile.classList.add("map-photo-selected"); tile.dataset.assetId = String(a.asset_id); tile.dataset.mediaType = a.media_type || ""; tile.mapAsset = a;
    if (window.AIPhotoInfo && window.AIPhotoInfo.wholeCard) window.AIPhotoInfo.wholeCard(tile, imageButton);
    img.loading = "lazy"; img.decoding = "async"; img.src = (a.thumbnail || ("/api/v1/assets/" + encodeURIComponent(a.asset_id) + "/thumbnail")) + "?verify_original=0"; img.alt = "照片 " + a.asset_id;
    imageButton.type = "button"; imageButton.className = "map-photo-open"; imageButton.setAttribute("aria-label", "打开媒体 " + a.asset_id); imageButton.onclick = function () { openAsset(a.asset_id); };
    imageButton.appendChild(window.AIPhotoInfo && window.AIPhotoInfo.thumbnailFrame ? window.AIPhotoInfo.thumbnailFrame(img, a) : img);
    tile.appendChild(imageButton);
    if (window.PhotoFavorites) tile.appendChild(window.PhotoFavorites.button(a.asset_id, { focusablePending: true }));
    var date = document.createElement("small"); date.className = "map-photo-date";
    var dateValue = a.display_time || (a.capture_time && a.capture_time.taken_at);
    var datePrefix = a.display_time_source === "capture" ? "" : a.display_time_source === "creation" ? "文件创建时间 " : "时间 ";
    date.textContent = dateValue ? datePrefix + window.AIPhotoTime.format(dateValue, true) : "";
    if (date.textContent) tile.appendChild(date);
    if (window.PhotoTimeline && window.PhotoTimeline.locationLabel && Object.prototype.hasOwnProperty.call(a, "current_location")) {
      var position = document.createElement("small");
      position.className = "location-label";
      position.textContent = window.PhotoTimeline.locationLabel(a);
      tile.appendChild(position);
    }
    return tile;
  }
  function renderGrid() {
    if (mapWindow) return;
    var box = $("grid"), section = box.parentNode;
    if (!gridAssets.length || !box.getBoundingClientRect || !window.getComputedStyle) return;
    var style = window.getComputedStyle(box), columns = style.gridTemplateColumns.split(" ").filter(Boolean).length || 1;
    var gap = parseFloat(style.rowGap) || 0, width = (box.clientWidth - gap * (columns - 1)) / columns;
    if (!(width > 0)) return;
    // All tiles reserve the same date line; measure a real tile rather than guessing font metrics.
    var sample = gridNodes.values().next().value;
    if (!sample) { sample = makeGridTile(gridAssets[0]); sample.__mapGridIndex = 0; box.appendChild(sample); gridNodes.set(0, sample); }
    var height = sample.getBoundingClientRect().height, stride = height + gap;
    if (!(stride > 0)) return;
    var rect = box.getBoundingClientRect(), sectionStyle = window.getComputedStyle(section);
    var internal = sectionStyle.overflowY !== "visible" && sectionStyle.overflowY !== "clip";
    var view = internal ? section.getBoundingClientRect() : { top: 0, bottom: window.innerHeight };
    var firstRow = Math.max(0, Math.floor((view.top - rect.top) / stride) - 3);
    var lastRow = Math.min(Math.ceil(gridAssets.length / columns), Math.ceil((view.bottom - rect.top) / stride) + 3);
    firstRow = Math.min(firstRow, Math.max(0, Math.ceil(gridAssets.length / columns) - 1));
    lastRow = Math.max(firstRow + 1, lastRow);
    var start = firstRow * columns, end = Math.min(gridAssets.length, lastRow * columns);
    if (start === gridStart && end === gridEnd && columns === gridColumns && stride === gridStride) return;
    gridStart = start; gridEnd = end; gridColumns = columns; gridStride = stride;
    gridNodes.forEach(function (node, index) {
      if (index < start || index >= end) {
        // Keep a stable keyboard focus target when scrolling evicts the focused tile.
        if (node.contains(document.activeElement)) box.focus({ preventScroll: true });
        if (node === mouseHoverOwner || node === focusHoverOwner || node === highlightedOwner) clearPhotoHover();
        node.remove(); gridNodes.delete(index);
      }
    });
    var top = box.querySelector(".map-grid-spacer-top"), bottom = box.querySelector(".map-grid-spacer-bottom");
    if (!top) { top = document.createElement("div"); top.className = "map-grid-spacer map-grid-spacer-top"; box.prepend(top); }
    if (!bottom) { bottom = document.createElement("div"); bottom.className = "map-grid-spacer map-grid-spacer-bottom"; box.appendChild(bottom); }
    top.style.height = Math.max(0, firstRow * stride - gap) + "px";
    bottom.style.height = Math.max(0, (Math.ceil(gridAssets.length / columns) - lastRow) * stride - gap) + "px";
    top.hidden = firstRow === 0; bottom.hidden = lastRow >= Math.ceil(gridAssets.length / columns);
    for (var i = end - 1, before = bottom; i >= start; i--) {
      var node = gridNodes.get(i);
      if (!node) { node = makeGridTile(gridAssets[i]); node.__mapGridIndex = i; gridNodes.set(i, node); }
      if (node.nextSibling !== before) box.insertBefore(node, before);
      before = node;
    }
  }
  function moveGridFocus(event) {
    if (event.key !== "Tab" || event.altKey || event.ctrlKey || event.metaKey) return;
    if (mapWindow) {
      var owner = mapWindow, tile = hoverOwner(event.target), step = event.shiftKey ? -1 : 1;
      if (!tile) return;
      var firstButton = tile.querySelector(".map-photo-open"), starButton = tile.querySelector(".favorite-star");
      var lastButton = starButton && !starButton.disabled ? starButton : firstButton;
      if (event.target !== (event.shiftKey ? firstButton : lastButton)) return;
      var nearby = owner.nearby(tile), index = nearby.indexOf(tile);
      if (index < 0 || nearby[index + step] || !owner.canNeighbor(tile, step)) return;
      event.preventDefault();
      owner.neighbor(tile, step).then(function (next) {
        if (!next || owner !== mapWindow || document.activeElement !== event.target) return;
        var star = event.shiftKey && next.querySelector(".favorite-star");
        var focus = star && !star.disabled ? star : next.querySelector(".map-photo-open");
        if (focus) { next.scrollIntoView({block:"nearest", inline:"nearest"}); focus.focus(); }
      });
      return;
    }
    var box = $("grid"), tile = hoverOwner(event.target);
    if (!tile || !Number.isInteger(tile.__mapGridIndex)) return;
    var first = tile.querySelector(".map-photo-open");
    var favorite = tile.querySelector(".favorite-star");
    var last = favorite && !favorite.disabled ? favorite : first;
    if (event.shiftKey ? event.target !== first : event.target !== last) return;
    var next = tile.__mapGridIndex + (event.shiftKey ? -1 : 1);
    if (next < 0 || next >= gridAssets.length || gridNodes.has(next)) return;
    event.preventDefault();
    var section = box.parentNode, rect = box.getBoundingClientRect();
    var internal = window.getComputedStyle(section).overflowY !== "visible" && window.getComputedStyle(section).overflowY !== "clip";
    var top = internal ? section.getBoundingClientRect().top : 0;
    var delta = rect.top + Math.floor(next / gridColumns) * gridStride - top;
    if (internal) section.scrollTop += delta; else window.scrollBy(0, delta);
    renderGrid();
    var target = gridNodes.get(next);
    if (target) {
      var star = event.shiftKey && target.querySelector(".favorite-star");
      var focus = event.shiftKey ? (star && !star.disabled ? star : target.querySelector(".map-photo-open")) : target.querySelector(".map-photo-open");
      if (focus) focus.focus();

    }
  }
  function scheduleGrid() {
    if (gridFrame !== null) return;
    gridFrame = window.requestAnimationFrame(function () { gridFrame = null; renderGrid(); });
  }
  function drawGrid(data, reset) {
    var box = $("grid");
    if (reset && mapWindow) { mapWindow.dispose(); mapWindow = null; box.classList.remove("map-window-host"); }
    if (reset) {
      clearPhotoHover(); box.textContent = ""; gridAssets = []; gridNodes.clear(); gridStart = -1; gridEnd = -1;
      gridScope = { selection: cellPaging, cluster: clusterPaging, bbox: bbox, seq: sequence, version: version, baiduRevision: baiduRevision, order: orderMode, total: data.total };
      if (data.start_cursor && window.PhotoWindow) {
        mountMapWindow(gridScope, data); return;
      }
    }
    (data.assets || []).forEach(function (a) {
      gridAssets.push({ asset_id: a.asset_id, longitude: a.longitude, latitude: a.latitude, thumbnail: a.thumbnail,
        media_type: a.media_type, duration_ms: a.duration_ms,
        current_location: a.current_location, location_count: a.location_count, admin_names: a.admin_names,
        capture_time: a.capture_time && a.capture_time.taken_at ? { taken_at: a.capture_time.taken_at } : null,
        display_time: a.display_time || (a.capture_time && a.capture_time.taken_at) || "", display_time_source: a.display_time_source || "" });
    });
    cursor = data.next_cursor;
    gridEnd = -1;
    renderGrid(); updateSelectedTile();
    $("more").hidden = !cursor && !clusterPaging;
    $("more").disabled = false;
    if (cellPaging) $("grid-title").textContent = "聚合区域 · 共 " + cellPaging.total + " 张，已显示 " + gridAssets.length + " 张";
  }
  function current(id, expectedVersion) {
    return id === sequence && (expectedVersion === null || expectedVersion === undefined || version === expectedVersion);
  }
  function validGridScope(scope) {
    return Boolean(scope && gridScope === scope && cellPaging === scope.selection && clusterPaging === scope.cluster && bbox === scope.bbox &&
      orderMode === scope.order && baiduRevision === scope.baiduRevision && current(scope.seq, scope.version));
  }
  function fetchCellMembers(b, selection, expectedVersion, expectedBaidu, next, signal) {
    var paging = next && typeof next === "object" ? next : (next ? {cursor:next} : {});
    if (selection && Array.isArray(selection.ids)) {
      var body=Object.assign({}, b, {cell_ids:selection.ids, grid_zoom:selection.zoom,
        member_version:expectedVersion, limit:PAGE, order:orderMode});
      if (expectedBaidu !== null) body.baidu_coordinate_revision=expectedBaidu;
      Object.keys(paging).forEach(function (key) { body[key] = paging[key]; });
      return mapJson(API+"/assets/cells", {method:"POST", credentials:"same-origin", cache:"no-store", signal:signal || viewportController.signal,
        headers:{"X-CSRF-Token":csrfToken(),"Content-Type":"application/json"},body:JSON.stringify(body)});
    }
    var q=params(b); q.set("limit",PAGE); Object.keys(paging).forEach(function (key) { q.set(key, paging[key]); });
    if (selection) { q.set("cell_id",selection.id); q.set("grid_zoom",selection.zoom); }
    q.set("order",orderMode);
    return req(API+"/assets?"+q.toString(), false, signal);
  }
  function mountMapWindow(scope, firstPage) {
    var box = $("grid"), owner = null, initialAnchor = firstPage.start_cursor, initialPage = Array.isArray(firstPage.assets) && firstPage.end_cursor ? firstPage : null;
    box.classList.add("map-window-host");
    owner = window.PhotoWindow.create({host:box, scrollContainer:box.parentNode, pageClass:"map-window-grid", pageSize:PAGE, beforeFirst:true,
      isActive:function () { return mapWindow === owner && validGridScope(scope) &&
        !(document.querySelector && document.querySelector("dialog.photo-viewer-dialog[open]")); },
      protectedNode:function () { return mapPreviewId === null ? null : owner.viewerFocusTarget(mapPreviewId); },
      fetchPage:function (values, signal) {
        if (initialPage) { var page = initialPage; initialPage = null; return Promise.resolve(page); }
        if (!values.cursor && !values.before_cursor && !values.anchor && !values.before_anchor) values.anchor = initialAnchor;
        if (scope.cluster) return requestClusterWindow(scope.cluster, values, signal);
        return fetchCellMembers(scope.bbox, scope.selection, scope.version, scope.baiduRevision, values, signal);
      },
      validate:function (body) { return mapWindow === owner && validGridScope(scope) && body.member_version === scope.version &&
        (scope.baiduRevision === null || body.baidu_coordinate_revision === scope.baiduRevision) && body.total === scope.total &&
        (!isTimeOrder() || (body.catalog_filter_revision === firstPage.catalog_filter_revision && body.time_rules_version === firstPage.time_rules_version)); },
      renderAsset:function (asset) { return makeGridTile(asset); },
      onRelease:function (page) { if ((mouseHoverOwner && page.contains(mouseHoverOwner)) ||
        (focusHoverOwner && page.contains(focusHoverOwner)) || (highlightedOwner && page.contains(highlightedOwner))) clearPhotoHover(); },
      onChanged:function () { if (mapWindow === owner) { gridAssets = owner.tiles().map(function (tile) { return tile.mapAsset; }); updateSelectedTile(); } },
      onUpdate:function () { if (mapWindow === owner) { $("more").hidden = true; $("more").disabled = false; } },
      onError:function (error) { if (mapWindow === owner) {
        $("notice").textContent = error && error.name === "TimeoutError" ? "照片读取超时，请重试。" : "照片加载失败，请重试。";
        $("more").hidden = false; $("more").disabled = false; $("more").textContent = owner.isValid() ? "重试" : "重新加载";
      } }
    });
    mapWindow = owner; $("more").hidden = true; owner.reset();
  }
  function requestCellPage(scope, next) {
    if (cellPageFlight && cellPageFlight.scope === scope && cellPageFlight.cursor === next) return cellPageFlight.promise;
    var flight = { scope: scope, cursor: next, promise: fetchCellMembers(scope.bbox, scope.selection, scope.version, scope.baiduRevision, next) };
    cellPageFlight = flight;
    flight.promise.then(function () { if (cellPageFlight === flight) cellPageFlight = null; },
      function () { if (cellPageFlight === flight) cellPageFlight = null; });
    return flight.promise;
  }
  function fallbackGrid(id, b) {
    var target = b || null;
    var url = endpoint("/assets", target) + (target ? "&" : "?") + "limit=" + PAGE;
    url += "&order=" + encodeURIComponent(orderMode);
    req(url).then(function (x) {
      if (id !== sequence) return;
      version = x.member_version; baiduRevision = null;
      if (engineName === "baidu" && engine && engine.clear) { engine.clear(); $("notice").textContent = "地图点暂不可用，当前仅显示附近候选照片。"; }
      summaryTotal = x.total;
      drawGrid(x, true);
      if (target) title(x.total); else $("grid-title").textContent = "全部带位置照片 · " + x.total + " 张";
    }).catch(function () {
      if (id === sequence) { $("grid-title").textContent = "照片读取失败"; $("more").disabled = false; showMapRetry("照片列表暂时无法读取，请重试。"); }
    });
  }
  function requestClusterPage(state, requestedStart, requestedLimit, signal, cycle) {
    cycle = cycle || state.cycle || {deadline:Date.now() + MAP_CYCLE_MS};
    var start = requestedStart == null ? state.offset : requestedStart;
    var limit = requestedLimit || PAGE;
    if (state.flight) {
      if (!signal && state.flightStart === start && state.flightLimit === limit) return state.flight;
      return boundedMapOperation(state.flight.catch(function () {}), signal, cycle).then(function () {
        if (signal && signal.aborted) throw new DOMException("请求已取消", "AbortError");
        return requestClusterPage(state, requestedStart, requestedLimit, signal, cycle);
      });
    }
    var rows = state.items.slice(start, start + limit);
    if (!rows.length) return Promise.resolve({start:start, rows:[]});
    var body = Object.assign({}, bbox || {}, {asset_ids: rows.map(function (row) { return Number(row.asset_id); }), member_version: state.version});
    if (isTimeOrder() && captureRevision !== null) body.catalog_filter_revision = captureRevision;
    if (isTimeOrder() && captureRules !== null) body.time_rules_version = captureRules;
    var flight = mapJson(API + "/assets/location-summaries", {method:"POST", credentials:"same-origin", cache:"no-store",
      signal:signal || viewportController.signal, headers:{"X-CSRF-Token":csrfToken(),"Content-Type":"application/json"},
      body:JSON.stringify(body)}, cycle).then(function (data) {
          if (data.member_version !== state.version || !Array.isArray(data.assets) || data.assets.length !== rows.length ||
              data.assets.some(function (entry, i) { return Number(entry.asset_id) !== Number(rows[i].asset_id); })) {
            var stale = new Error("cluster membership changed"); stale.status = 422; throw stale;
          }
          return {start:start, rows:rows.map(function (row, i) {
            return Object.assign({}, row, {current_location:data.assets[i].current_location, location_count:data.assets[i].location_count,
              duration_ms:data.assets[i].duration_ms, admin_names:data.assets[i].admin_names});
          })};
      });
    state.flight=flight; state.flightStart=start; state.flightLimit=limit;
    flight.then(function () { if (state.flight === flight) state.flight=null; },function () { if (state.flight === flight) state.flight=null; });
    return flight;
  }
  function requestClusterWindow(state, values, signal) {
    var raw = values.cursor || values.before_cursor || values.anchor || values.before_anchor;
    if (!raw || !/^c(?:0|[1-9][0-9]*)$/.test(raw)) return Promise.reject(new Error("聚合游标无效"));
    var boundary = Number(raw.slice(1)), limit = Number(values.limit) || PAGE;
    if (!Number.isSafeInteger(boundary) || boundary >= state.items.length || limit < 1 || limit > PAGE) return Promise.reject(new Error("聚合游标无效"));
    var reverse = Boolean(values.before_cursor || values.before_anchor), start, end;
    if (reverse) { end = boundary + (values.before_anchor ? 1 : 0); start = Math.max(0, end - limit); }
    else { start = boundary + (values.cursor ? 1 : 0); end = Math.min(state.items.length, start + limit); }
    if (end <= start) return Promise.resolve({assets:[], total:state.total, member_version:state.version,
      catalog_filter_revision:captureRevision, time_rules_version:captureRules, start_cursor:null, end_cursor:null,
      next_cursor:null, has_more:false});
    return requestClusterPage(state, start, end - start, signal, {deadline:Date.now() + MAP_CYCLE_MS}).then(function (page) {
      if (page.start !== start) throw new Error("聚合范围已变化，请重新加载。");
      var rows = page.rows, last = start + rows.length - 1;
      return {assets:rows, total:state.total, member_version:state.version,
        catalog_filter_revision:captureRevision, time_rules_version:captureRules,
        start_cursor:rows.length ? "c" + start : null, end_cursor:rows.length ? "c" + last : null,
        next_cursor:!reverse && last + 1 < state.total ? "c" + last : null,
        has_more:reverse ? start > 0 : last + 1 < state.total};
    });
  }
  function applyClusterPage(state,page) {
    if (clusterPaging !== state || state.offset !== page.start || !current(state.seq,state.version)) return false;
    state.offset += page.rows.length;
    drawGrid({assets:page.rows,total:state.total,
      start_cursor:page.rows.length ? "c" + page.start : null,
      end_cursor:page.rows.length ? "c" + (page.start + page.rows.length - 1) : null,
      next_cursor:page.start + page.rows.length < state.total ? "c" + (page.start + page.rows.length - 1) : null,
      has_more:page.start + page.rows.length < state.total, member_version:state.version,
      baidu_coordinate_revision:baiduRevision,
      catalog_filter_revision:captureRevision,time_rules_version:captureRules},page.start === 0);
    $("grid-title").textContent="聚合照片 · 共 "+state.total+" 张，已显示 "+state.offset+" 张";
    $("more").hidden=Boolean(mapWindow) || state.offset >= state.total; $("more").disabled=false; return true;
  }
  function loadClusterLeaves(pending) {
    var state=pending || clusterPaging;
    if (!state || !current(state.seq,state.version) || state.loading ||
        (state.offset === 0 && state.selected != null && state.selected !== selectionGeneration)) return;
    if (state.offset === 0 && state.selected != null && !state.firstController)
      state.firstController = clusterSelectionController = new AbortController();
    state.loading=true; $("more").disabled=true;
    if (state.offset || !state.cycle) state.cycle = {deadline:Date.now() + MAP_CYCLE_MS};
    var firstController = state.offset === 0 ? state.firstController : null;
    requestClusterPage(state, null, null, firstController && firstController.signal).then(function (page) {
      if (state.offset === 0 && state.selected != null && state.selected !== selectionGeneration) return;
      if (pendingCluster === state) { clearPendingClusterNotice(); clusterPaging = state; cellPaging = null; pendingCluster = null; }
      applyClusterPage(state,page);
    }).catch(function (error) {
      if ((clusterPaging !== state && pendingCluster !== state) || (state.offset === 0 && state.selected != null && state.selected !== selectionGeneration) || (error && error.name === "AbortError")) return;
      if (error.status === 422) { clusterPaging=null; $("notice").textContent="照片列表已变化，正在刷新。"; refresh(); }
      else {
        state.cycle=null;
        if (pendingCluster === state) { var retry = showMapRetry("聚合照片读取失败，请重试。", function () { clearPendingClusterNotice(); loadClusterLeaves(state); }); $("notice").__pendingClusterNotice = retry; }
        else { $("more").hidden=false; $("more").disabled=false; $("notice").textContent=error && error.name === "TimeoutError" ? "聚合照片读取超时，请重试。" : "聚合照片读取失败，请重试。"; }
      }
    }).finally(function () {
      state.loading=false;
      if (firstController) {
        firstController.abort(); state.firstController = null;
        if (clusterSelectionController === firstController) clusterSelectionController = null;
      }
    });
  }
  function selectCluster(id, coordinates, total) {
    clearPendingClusterNotice();
    if (clusterSelectionController) clusterSelectionController.abort();
    pendingCluster = null;
    var selectionController = clusterSelectionController = new AbortController();
    $("more").hidden = true; $("more").disabled = true;
    var seq=sequence, expected=version, activeEngine=engine, selected=++selectionGeneration, handedOff=false;
    function selectionCurrent() { return selected === selectionGeneration && current(seq,expected) && engine === activeEngine; }
    function members() {
      if (!selectionCurrent()) return;
      var state={id:id,coordinates:coordinates,offset:0,total:Number(total),seq:seq,version:expected,loading:true,items:[],cycle:{deadline:Date.now() + MAP_CYCLE_MS},selected:selected,firstController:selectionController};
      var checkParams=params(bbox); checkParams.set("limit","1"); checkParams.set("order",orderMode);
      var check=req(API+"/assets?"+checkParams.toString(), false, selectionController.signal, state.cycle);
      Promise.all([boundedMapOperation(Promise.resolve().then(function () { return activeEngine.clusterLeaves(id,state.total,0); }), selectionController.signal, state.cycle),check]).then(function (result) {
        if (!selectionCurrent()) return;
        var leaves=result[0], snapshot=result[1];
        if (leaves.length !== state.total || snapshot.member_version !== expected || (isTimeOrder() && (snapshot.catalog_filter_revision !== captureRevision || snapshot.time_rules_version !== captureRules))) {
          $("notice").textContent="照片列表已变化，正在刷新。"; refresh(); return;
        }
        state.items=leaves.map(function (f) { var p=f.properties || {}; return {asset_id:Number(p.asset_id),longitude:f.geometry.coordinates[0],latitude:f.geometry.coordinates[1],capture_sort:p.capture_sort == null ? null : Number(p.capture_sort),created_sort:p.created_sort == null ? null : Number(p.created_sort),capture_time:p.capture_time ? {taken_at:p.capture_time} : null,display_time:p.display_time || p.capture_time || "",display_time_source:p.display_time_source || "",media_type:p.cover_video_asset_id != null ? "video" : "photo"}; });
        state.items.sort(function (a,b) {
          if (!isTimeOrder()) return b.asset_id - a.asset_id;
          var ak=a.capture_sort == null ? a.created_sort : a.capture_sort, bk=b.capture_sort == null ? b.created_sort : b.capture_sort;
          var direction=orderMode === "capture_time_asc" ? 1 : -1;
          if (ak !== bk) return direction * (ak-bk);
          return direction * (a.asset_id-b.asset_id);
        });
        pendingCluster=state; state.loading=false; handedOff=true; loadClusterLeaves(state);
      }).catch(function (error) { if (selectionCurrent() && (!error || error.name !== "AbortError")) $("notice").__pendingClusterNotice = showMapRetry("聚合照片读取失败，请重试。", function () { selectCluster(id, coordinates, total); }); }).finally(function () {
        if (!handedOff) { selectionController.abort(); if (clusterSelectionController === selectionController) clusterSelectionController = null; }
      });
    }
    members();
  }
  function fetchSnapshot(id, b, attempt, cycle) {
    cycle = cycle || {deadline:Date.now() + MAP_CYCLE_MS};
    var assetUrl = endpoint("/assets", b) + (b ? "&" : "?") + "limit=" + PAGE;
    assetUrl += "&order=" + encodeURIComponent(orderMode);
    var focusing = focusIntent && focusIntent.centered ? focusIntent : null;
    if (focusing) assetUrl += "&focus_asset_id=" + encodeURIComponent(focusing.assetId);
    // Queue the list first. A failed or slow map request must not hold it back.
    var pointController = new AbortController(), parentSignal = viewportController.signal;
    var cancelPoints = function () { pointController.abort(); };
    parentSignal.addEventListener("abort", cancelPoints, {once:true});
    var assetsRequest = req(assetUrl, false, null, cycle).catch(function (error) { pointController.abort(); throw error; });
    var pointsRequest = req(endpoint("/points", b), false, pointController.signal, cycle).then(function (points) {
      return {points:points};
    }, function (error) { return {error:error}; }).finally(function () { parentSignal.removeEventListener("abort", cancelPoints); });
    return assetsRequest.then(function (assets) {
      if (id !== sequence || (focusing && focusIntent !== focusing)) return;
      clearTimeout(slowReadTimer); slowReadTimer = null;
      if (b && b.coordinate_mode === "baidu" && (assets.coordinate_mode !== "baidu" ||
          !Number.isSafeInteger(assets.baidu_coordinate_revision) || assets.baidu_coordinate_revision < 1)) {
        var coordinateError = new Error("百度坐标查询不可用"); coordinateError.coordinate = true; throw coordinateError;
      }
      if (focusing && focusIntent === focusing && focusing.version !== assets.member_version) {
        focusing.centered = false; focusing.asset = null; version = assets.member_version;
        if (focusing.attempts < 3) requestFocusAsset(focusing);
        else { focusIntent = null; $("notice").textContent = "照片位置已变化，请重试。"; }
        return;
      }
      version = assets.member_version;
      baiduRevision = b && b.coordinate_mode === "baidu" ? assets.baidu_coordinate_revision : null;
      captureRevision = assets.catalog_filter_revision; captureRules = assets.time_rules_version;
      cursor = assets.next_cursor;
      var restoreView = restoreState && restoreState.viewOnly && restoreState.version === version;
      var renderStarted = Date.now();
      if (focusing && focusIntent === focusing) {
        var focusedAsset = (assets.assets || []).find(function (asset) { return String(asset.asset_id) === String(focusing.assetId); });
        if (focusedAsset) { pendingFocusScroll = focusing.assetId; selectPhoto(focusedAsset, false); }
        else { focusIntent = null; $("notice").textContent = "目标照片不在当前地图范围。"; }
      }
      drawGrid(assets, true);
      if (Date.now() - renderStarted >= 1000 && typeof console !== "undefined" && console.warn)
        console.warn("map_render", "elapsed_ms=" + (Date.now() - renderStarted));
      if (restoreView) window.scrollTo(0, Number(restoreState.scroll) || 0);
      // Legacy saved cursor validation is optional: do not wait for an old range.
      restoreState = null;
      title(assets.total);
      if (b && b.coordinate_mode === "baidu") $("grid-title").textContent = "地图范围 · " + assets.total + " 项";
      $("notice").textContent = assets.total ? "正在更新地图点位…" : "当前范围没有带位置的照片。";
      applyFocusIntent();
      return pointsRequest.then(function (result) {
        if (id !== sequence) return;
        var points = result.points;
        if (!points) {
          if (result.error && result.error.name === "AbortError") return;
          if (b && b.coordinate_mode === "baidu" && result.error && result.error.status === 409 && result.error.message === "baidu coordinates incomplete") throw result.error;
          if (focusIntent === focusing) focusIntent = null;
          showMapRetry("地图点读取失败，照片列表仍可用。"); return;
        }
        if (b && b.coordinate_mode === "baidu" && (points.coordinate_mode !== "baidu" ||
            !Number.isSafeInteger(points.baidu_coordinate_revision) || points.baidu_coordinate_revision < 1)) {
          var coordinateError = new Error("百度坐标查询不可用"); coordinateError.coordinate = true; throw coordinateError;
        }
        if (points.member_version !== assets.member_version ||
            (b && b.coordinate_mode === "baidu" && points.baidu_coordinate_revision !== assets.baidu_coordinate_revision) ||
            (isTimeOrder() && engineName === "maplibre" && points.mode === "photos" &&
             (points.catalog_filter_revision !== assets.catalog_filter_revision || points.time_rules_version !== assets.time_rules_version))) {
          pointSnapshot = null;
          if (engine) engine.invalidate();
          if (mapWindow) { mapWindow.dispose(); mapWindow = null; $("grid").classList.remove("map-window-host"); }
          gridScope = null; cursor = null; $("more").hidden = true; $("grid").textContent = ""; gridAssets = [];
          $("grid-title").textContent = "正在同步照片列表…";
          if (attempt < 2 && Date.now() < cycle.deadline) return fetchSnapshot(id, b, attempt + 1, cycle);
          $("grid-title").textContent = "照片列表版本已变化";
          showMapRetry("地图点与照片版本不一致，请重新加载。"); return;
        }
        if (focusIntent === focusing) focusIntent = null;
        assetMode = points.mode === "photos"; features = points.features || [];
        var successMessage = points.total ? (engineName === "baidu" && (!b || b.coordinate_mode !== "baidu") ?
          (baiduFallbackReason || "当前显示视野附近的候选照片，边缘范围可能存在偏差。") : "") :
          (summaryTotal > 0 ? "当前范围没有带位置的照片。" : "当前图库没有带位置的照片。");
        if (!engine) { $("notice").textContent = successMessage; return; }
        var activeEngine = engine, activeMap = map, activeZoom = map && Math.round(map.getZoom());
        return boundedMapOperation(Promise.resolve().then(function () { return activeEngine.setData(points); }), viewportController.signal, cycle)
          .then(function (applied) {
            if (applied !== false && id === sequence && engine === activeEngine && map === activeMap) {
              pointSnapshot = { bounds: b, zoom: activeZoom, engine: activeEngine, map: activeMap,
                version: points.member_version, baiduRevision: baiduRevision, mode: points.mode,
                captureRevision: points.catalog_filter_revision, captureRules: points.time_rules_version };
              $("notice").textContent = successMessage;
            }
          }).catch(function (error) {
            if (id !== sequence || (error && error.name === "AbortError")) return;
            if (engine === activeEngine) activeEngine.invalidate();
            showMapRetry("地图点暂时无法显示，照片列表仍可用。");
          });
      });
    }).catch(function (error) { pointController.abort(); throw error; });
  }
  function clearPendingClusterNotice() {
    var notice = $("notice"), button = notice && notice.__pendingClusterNotice;
    if (button && button.parentNode === notice) notice.textContent = "";
    if (notice) notice.__pendingClusterNotice = null;
  }
  function showMapRetry(message, action) {
    var notice = $("notice"); notice.__pendingClusterNotice = null; notice.textContent = message;
    var retry = document.createElement("button"); retry.type = "button"; retry.textContent = "重试";
    retry.addEventListener("click", action || refresh, {once:true}); notice.appendChild(retry); return retry;
  }
  function refreshOrder() {
    if (mapWindow) { mapWindow.dispose(); mapWindow = null; $("grid").classList.remove("map-window-host"); }
    var saved = pointSnapshot, b = extent();
    if (!saved || !engine || !map || saved.engine !== engine || saved.map !== map ||
        !sameBounds(saved.bounds, b) || saved.zoom !== Math.round(map.getZoom()) || cameraMoving || cameraZooming) {
      refresh(); return;
    }
    var selectedCell = cellPaging, selectedCluster = clusterPaging;
    cancelViewport(); selectionGeneration++; clearPhotoHover();
    cellPaging = null; clusterPaging = null; cursor = null;
    var id = ++sequence, selected = selectionGeneration;
    $("more").hidden = true; $("more").disabled = true;
    $("grid-title").textContent = "正在读取照片…";
    slowReadTimer = setTimeout(function () { if (id === sequence) $("grid-title").textContent = "照片较多，正在读取…"; }, MAP_SLOW_MS);
    var url = endpoint("/assets", b) + (b ? "&" : "?") + "limit=" + PAGE + "&order=" + encodeURIComponent(orderMode);
    req(url).then(function (assets) {
      if (id !== sequence || selected !== selectionGeneration || pointSnapshot !== saved) return;
      clearTimeout(slowReadTimer); slowReadTimer = null;
      if (assets.member_version !== saved.version ||
          (saved.baiduRevision !== null && assets.baidu_coordinate_revision !== saved.baiduRevision) ||
          (engineName === "maplibre" && saved.mode === "photos" &&
           (assets.catalog_filter_revision !== saved.captureRevision || assets.time_rules_version !== saved.captureRules))) {
        refresh(); return;
      }
      if (selectedCell) { openCell(selectedCell.ids || selectedCell.id, selectedCell.zoom, selectedCell.total); return; }
      if (selectedCluster) { selectCluster(selectedCluster.id, selectedCluster.coordinates, selectedCluster.total); return; }
      drawGrid(assets, true); title(assets.total);
      if (b.coordinate_mode === "baidu") $("grid-title").textContent = "地图范围 · " + assets.total + " 项";
    }).catch(function (error) {
      if (id !== sequence || (error && error.name === "AbortError")) return;
      clearTimeout(slowReadTimer); slowReadTimer = null;
      $("grid-title").textContent = error && error.name === "TimeoutError" ? "照片读取超时" : "照片读取失败";
      showMapRetry("照片读取失败，请重试。");
      $("more").disabled = false;
    });
  }
  function refresh() {
    if (engineName === "baidu" && (cameraMoving || cameraZooming)) return;
    var previousBounds = bbox, b = extent();
    var flightKey = JSON.stringify([b, orderMode, engineName, map && Math.round(map.getZoom())]);
    if (snapshotFlight && snapshotFlight.key === flightKey && snapshotFlight.id === sequence) { bbox = previousBounds; return; }
    cancelViewport();
    pointSnapshot = null;
    selectionGeneration++;
    clearPhotoHover();
    cellPaging = null; clusterPaging = null;
    if (engine) engine.invalidate();
    baiduFallbackReason = "";
    var id = ++sequence, cycle = {deadline:Date.now() + MAP_CYCLE_MS};
    var flight = snapshotFlight = {key:flightKey, id:id};
    if (engineName === "baidu" && b && b.coordinate_mode !== "baidu") baiduFallbackReason = "当前视野暂不能准确筛选，列表可能包含地图框外的候选照片；请放大地图或调整为正北朝上的平面视图。";
    cursor = null; gridScope = null; $("grid").textContent = ""; gridAssets = [];
    $("more").hidden = true; $("grid-title").textContent = "正在读取照片…";
    $("more").disabled = true;
    slowReadTimer = setTimeout(function () { if (id === sequence) $("grid-title").textContent = "照片较多，正在读取…"; }, MAP_SLOW_MS);
    function failed(error) {
      if (id !== sequence || (error && error.name === "AbortError")) return;
      clearTimeout(slowReadTimer); slowReadTimer = null;
      $("grid-title").textContent = error && error.name === "TimeoutError" ? "照片读取超时" : "照片读取失败";
      $("more").disabled = false;
      if (focusIntent && focusIntent.centered && error && error.status === 404) { focusIntent = null; showMapRetry("目标照片不在当前地图范围，未选择其他照片。", refresh); }
      else showMapRetry(error && error.name === "TimeoutError" ? "照片读取超时，请重试。" : "照片读取失败，请重试。");
    }
    fetchSnapshot(id, b, 0, cycle).catch(function (error) {
      if (id !== sequence || (error && error.name === "AbortError")) return;
      // Only a coordinate-specific refusal can switch coordinate scopes.
      if (b && b.coordinate_mode === "baidu" && engine && error &&
          (error.coordinate || (error.status === 409 && error.message === "baidu coordinates incomplete")) && Date.now() < cycle.deadline) {
        baiduFallbackReason = "百度坐标范围暂不可用，当前列表可能包含地图框外的候选照片。";
        if (mapWindow) { mapWindow.dispose(); mapWindow = null; $("grid").classList.remove("map-window-host"); }
        gridScope = null; cursor = null; $("grid").textContent = ""; gridAssets = [];
        if (engine) engine.invalidate();
        bbox = bounds(); return fetchSnapshot(id, bbox, 0, cycle).catch(failed);
      }
      failed(error);
    }).finally(function () { if (snapshotFlight === flight) snapshotFlight = null; });
  }
  function mapGridReturnTarget(assetId, scope, reposition) {
    if (!validGridScope(scope) || !window.getComputedStyle) return null;
    if (mapWindow) {
      var target = mapWindow.viewerFocusTarget(assetId);
      if (target && reposition) target.scrollIntoView({block:"center", inline:"nearest"});
      return target && (target.querySelector(".map-photo-open") || target);
    }
    var index = gridAssets.findIndex(function (asset) { return String(asset.asset_id) === String(assetId); });
    if (index < 0) return null;
    var box = $("grid"), section = box && box.parentNode;
    if (!box || !section || !box.getBoundingClientRect || !section.getBoundingClientRect) return null;
    renderGrid();
    if (!(gridColumns > 0) || !(gridStride > 0)) return null;
    var sectionStyle = window.getComputedStyle(section);
    var internal = sectionStyle.overflowY !== "visible" && sectionStyle.overflowY !== "clip";
    var view = internal ? section.getBoundingClientRect() : {top:0, bottom:window.innerHeight};
    var node = gridNodes.get(index), rect = node && node.getBoundingClientRect();
    if (reposition && (!rect || rect.bottom <= view.top || rect.top >= view.bottom)) {
      var delta = box.getBoundingClientRect().top + Math.floor(index / gridColumns) * gridStride - view.top;
      if (internal) section.scrollTop += delta; else window.scrollBy(0, delta);
      renderGrid(); node = gridNodes.get(index);
    }
    return node && (node.querySelector(".map-photo-open") || node);
  }

  function openAsset(id) {
    focusIntent = null;
    clearPendingClusterNotice();
    pendingCluster = null;
    if (clusterSelectionController) { clusterSelectionController.abort(); clusterSelectionController = null; }
    selectionGeneration++;
    var previewGeneration = selectionGeneration;
    clearPhotoHover();
    var initialAsset = gridAssets.find(function (asset) { return String(asset.asset_id) === String(id); });
    if (initialAsset) selectPhoto(initialAsset, false);
    else {
      selectedAsset = null; var requestedSerial = ++selectedSerial; updateSelectedTile();
      if (selectedMarker) { if (engineName === "baidu") selectedMarker.hide(); else if (selectedMarkerElement) selectedMarkerElement.style.display = "none"; }
      req(API + "/assets?asset_id=" + encodeURIComponent(id) + "&limit=1", true).then(function (result) {
        var asset = result.assets && result.assets[0];
        if (selectionGeneration === previewGeneration && selectedSerial === requestedSerial && preview && ((preview.alive && preview.handle && preview.handle.dialog.open) || preview.closed) && preview.assetId === String(id) && asset && String(asset.asset_id) === String(id)) selectPhoto(asset, Boolean(preview.closed && preview.closedDrag === mapDragGeneration));
      }).catch(function () {});
    }
    if (window.AIPhotoInfo) {
      var originalFocus = document.activeElement;
      var scope = gridScope, preview = { handle: null, assetId: String(id), moving: false, alive: true, serial: 0, invalid: false, message: "", thumbnailOwner:null };
      function position() { return gridAssets.findIndex(function (asset) { return String(asset.asset_id) === preview.assetId; }); }
      function valid() { return preview.alive && preview.handle && preview.handle.dialog.open && !preview.invalid && (!mapWindow || !mapWindow.isValid || mapWindow.isValid()) &&
        validGridScope(scope); }
      function updateNavigation() {
        if (!preview.handle || !scope) return;
        var index = position(), enabled = valid() && index >= 0 && !preview.moving;
        var tile = mapWindow && mapWindow.viewerFocusTarget(preview.assetId);
        var ordinal = tile ? mapWindow.positionOf(tile) : index + 1;
        preview.handle.setPosition((index >= 0 && ordinal ? "第 " + ordinal + " / " + scope.total + " 张" : "") + (preview.message ? " · " + preview.message : ""));
        if (mapWindow && tile) preview.handle.setNavigationEnabled(enabled && mapWindow.canNeighbor(tile, -1), enabled && mapWindow.canNeighbor(tile, 1));
        else preview.handle.setNavigationEnabled(enabled && index > 0, enabled && (index + 1 < gridAssets.length || Boolean(cursor) || Boolean(clusterPaging && clusterPaging.offset < clusterPaging.total)));
      }
      async function movePreview(step) {
        if (!valid() || preview.moving) return;
        if (mapWindow) {
          var owner = mapWindow, tile = owner.viewerFocusTarget(preview.assetId), windowSerial = preview.serial;
          if (!tile || (step !== -1 && step !== 1)) return;
          preview.moving = true; updateNavigation();
          try {
            var nextTile = await owner.neighbor(tile, step);
            if (nextTile && owner === mapWindow && windowSerial === preview.serial && valid()) {
              preview.message = ""; preview.handle.setAsset(nextTile.dataset.assetId, {mediaType: nextTile.mapAsset && nextTile.mapAsset.media_type});
            }
          } finally { if (windowSerial === preview.serial) { preview.moving = false; updateNavigation(); } }
          return;
        }
        var index = position(), target = index + step, serial = preview.serial;
        if (index < 0 || target < 0) return;
        preview.moving = true; updateNavigation();
        try {
          if (target >= gridAssets.length && (cursor || (clusterPaging && clusterPaging.offset < clusterPaging.total))) {
            if (clusterPaging) {
              var cluster = clusterPaging;
              var page = await requestClusterPage(cluster);
              if (serial !== preview.serial || !valid() || clusterPaging !== cluster) return;
              applyClusterPage(cluster,page);
            } else {
            var next = cursor;
            var result = await requestCellPage(scope, next);
            if (serial !== preview.serial || !valid()) return;
            if (result.member_version !== scope.version || (scope.baiduRevision !== null && result.baidu_coordinate_revision !== scope.baiduRevision) || result.total !== scope.total) {
              preview.invalid = true; preview.message = "照片列表已变化，请关闭后重新选择"; return;
            }
            if (cursor === next) drawGrid(result, false);
            }
          }
          if (serial !== preview.serial || !valid()) return;
          var asset = gridAssets[target];
          if (asset) { preview.message = ""; preview.handle.setAsset(asset.asset_id, {mediaType:asset.media_type}); }
        } catch (error) {
          if (serial === preview.serial && valid()) {
            if (error && (error.status === 422 || ((scope.baiduRevision !== null || (scope.selection && Array.isArray(scope.selection.ids))) && error.status === 409))) { preview.invalid = true; preview.message = "照片列表已变化，请关闭后重新选择"; }
            else preview.message = "加载失败，请点下一张重试";
          }
        } finally {
          if (serial === preview.serial) { preview.moving = false; updateNavigation(); }
        }
      }
      var options = { onClose: function () { preview.alive = false; preview.closed = true; preview.closedDrag = mapDragGeneration; }, mediaType:(gridAssets.find(function (asset) { return String(asset.asset_id) === String(id); }) || {}).media_type, title: "查看地图照片", alt: "地图照片", returnFocus: function () {
          return preview.assetId !== String(id) ? (mapGridReturnTarget(preview.assetId, scope, false) || originalFocus) : originalFocus;
        },
        onOpenFullDetails: function (assetId) {
          saveMapReturnSnapshot();
          window.AIPhotoInfo.navigateToDetails(assetId, "map");
        } };
      if (scope && gridAssets.some(function (asset) { return String(asset.asset_id) === String(id); })) {
        options.navigation = { previous: function () { return movePreview(-1); }, next: function () { return movePreview(1); },
          getWindow: function () { var index = position(), tile = mapWindow && mapWindow.viewerFocusTarget(preview.assetId);
            if (valid() && tile) return mapWindow.nearby(tile).map(function (node) { return node.mapAsset; });
            return valid() && index >= 0 ? gridAssets.slice(Math.max(0, index - 10), index + 11) : []; },
          getThumbnailWindow:async function (id, signal) {
            if (!valid()) throw new Error("地图范围已变化");
            if (mapWindow) { var owner = mapWindow, result = await owner.getThumbnailWindow(id, signal); if (mapWindow !== owner || !valid()) throw new Error("地图范围已变化"); return result; }
            var at = gridAssets.findIndex(function (item) { return String(item.asset_id) === String(id); });
            if (at < 0) throw new Error("缩略图位置不可用");
            var start = Math.max(0, Math.min(at - 10, gridAssets.length - 21)), end = Math.min(gridAssets.length, start + 21);
            return {items:gridAssets.slice(start, end), hasPrevious:start > 0, hasNext:end < gridAssets.length};
          },
          extendThumbnailWindow:async function (direction, id, limit, signal) {
            if (!valid()) throw new Error("地图范围已变化");
            if (mapWindow) { var owner = mapWindow, result = await owner.extendThumbnailWindow(direction, id, limit, signal); if (mapWindow !== owner || !valid()) throw new Error("地图范围已变化"); return result; }
            var at = gridAssets.findIndex(function (item) { return String(item.asset_id) === String(id); });
            if (at < 0) throw new Error("缩略图位置不可用");
            var start = direction < 0 ? Math.max(0, at - limit) : at + 1, end = direction < 0 ? at : Math.min(gridAssets.length, at + 1 + limit);
            return {items:gridAssets.slice(start, end), hasMore:direction < 0 ? start > 0 : end < gridAssets.length};
          },
          setThumbnailEdges:function (first, last) {
            if (preview.thumbnailOwner && (preview.thumbnailOwner !== mapWindow || (!first && !last))) preview.thumbnailOwner.setThumbnailEdges(null, null);
            preview.thumbnailOwner = first || last ? mapWindow : null;
            if (preview.thumbnailOwner) preview.thumbnailOwner.setThumbnailEdges(first, last);
          },
          select: function (id) { var index = position(), target = gridAssets.findIndex(function (asset) { return String(asset.asset_id) === id; });
            if (valid() && !preview.moving && mapWindow && mapWindow.viewerFocusTarget(id)) { preview.handle.setAsset(id, {mediaType: (mapWindow.viewerFocusTarget(id).mapAsset || {}).media_type}); return; }
            if (valid() && index >= 0 && target >= 0) return movePreview(target - index); } };
        options.onAssetChange = function (assetId, handle) {
          preview.handle = handle; preview.assetId = String(assetId); mapPreviewId = preview.assetId; preview.alive = true;
          var currentTile = mapWindow && mapWindow.viewerFocusTarget(assetId);
          var currentAsset = currentTile ? currentTile.mapAsset : gridAssets.find(function (asset) { return String(asset.asset_id) === String(assetId); });
          if (currentAsset) selectPhoto(currentAsset, false);
          updateNavigation();
        };
        options.onFavoriteChanged = function (_id, result) { if (window.PhotoFavorites) window.PhotoFavorites.applyChange($("grid"), result); };
        options.onClose = function () {
          var lastId = preview.assetId, canRestore = !preview.invalid && validGridScope(scope) &&
            selectionGeneration === previewGeneration && lastId !== String(id);
          preview.alive = false; preview.serial++; preview.moving = false; mapPreviewId = null;
          if (selectedAsset && String(selectedAsset.asset_id) === lastId) selectPhoto(selectedAsset, true);
          if (!canRestore) return;
          var target = mapGridReturnTarget(lastId, scope, true);
          if (target && window.PhotoTimeline && window.PhotoTimeline.recheckReturn) {
            var proxy = {viewerFocusTarget:function () {
              var node = mapGridReturnTarget(lastId, scope, false), section = $("grid").parentNode;
              if (!node || !section || !section.getBoundingClientRect) return {getBoundingClientRect:function () { return {top:-1,bottom:0}; },
                scrollIntoView:function () { mapGridReturnTarget(lastId, scope, true); }};
              var rect = node.getBoundingClientRect(), style = window.getComputedStyle(section), view = section.getBoundingClientRect();
              var internal = style.overflowY !== "visible" && style.overflowY !== "clip";
              return {getBoundingClientRect:function () {
                return internal && (rect.bottom <= view.top || rect.top >= view.bottom) ? {top:-1,bottom:0} : rect;
              }, scrollIntoView:function () { mapGridReturnTarget(lastId, scope, true); }};
            }};
            window.PhotoTimeline.recheckReturn(proxy, lastId, target, function () {
              return validGridScope(scope) && selectionGeneration === previewGeneration &&
                !(document.querySelector && document.querySelector("dialog.photo-viewer-dialog[open]"));
            });
          }
        };
      }
      preview.handle = window.AIPhotoInfo.open(id, options); updateNavigation();
      return;
    }
    location.href = "/#/asset/" + encodeURIComponent(id);
  }
  function openCell(cell, z, count) {
    selectionGeneration++;
    clearPhotoHover();
    var id = sequence, b = bbox, expected = version, expectedBaidu = baiduRevision;
    if (!b || !current(id, expected)) return;
    cancelViewport();
    clusterPaging = null; var selection = cellPaging = { id: Array.isArray(cell) ? null : cell, ids: Array.isArray(cell) ? cell : null, zoom: z, bbox: b, seq: id, version: expected, total: null };
    cursor = null; $("grid").textContent = ""; gridAssets = []; gridNodes.clear(); gridStart = -1; gridEnd = -1; $("more").hidden = true;
    $("grid-title").textContent = "正在读取聚合照片…";
    fetchCellMembers(b, selection, expected, expectedBaidu, null).then(function (x) {
      if (cellPaging !== selection || selection.seq !== sequence || !current(id, expected)) return;
      if (x.member_version !== expected || (expectedBaidu !== null && x.baidu_coordinate_revision !== expectedBaidu)) { refresh(); return; }
      if (Number.isSafeInteger(Number(count)) && Number(count) !== x.total) {
        cellPaging = null; $("grid-title").textContent = "聚合数据已变化，正在刷新…"; refresh(); return;
      }
      selection.total = x.total; drawGrid(x, true);
    }).catch(function (error) {
      if (cellPaging !== selection || selection.seq !== sequence) return;
      if ((expectedBaidu !== null || Array.isArray(cell)) && error && (error.status === 409 || error.status === 422)) { refresh(); return; }
      cellPaging = null; $("grid-title").textContent = error && error.name === "TimeoutError" ? "聚合照片读取超时" : "聚合照片读取失败";
      if (!error || error.name !== "AbortError") showMapRetry("聚合照片读取失败，请重试。", function () { openCell(cell, z, count); });
    });
  }
  function currentView() {
    if (!map) return null;
    var center, zoom;
    try { center=map.getCenter(); zoom=Number(map.getZoom()); } catch (_) { return null; }
    var lng=Number(center.lng), lat=Number(center.lat);
    lng=((lng+180)%360+360)%360-180;
    if (![lng,lat,zoom].every(Number.isFinite) || lat < -90 || lat > 90 || zoom < 0 || zoom > 19) return null;
    return {center:[lng,lat],zoom:zoom};
  }
  function saveEnginePreferences(body) {
    return fetch(API+"/engine-preferences",{method:"PUT",credentials:"same-origin",cache:"no-store",
      headers:{"X-CSRF-Token":csrfToken(),"Content-Type":"application/json"},body:JSON.stringify(body)})
      .then(function (r) { if (!r.ok) throw new Error("preferences failed"); return r.json(); });
  }
  function schedule() {
    cancelViewport();
    selectionGeneration++;
    var view=currentView();
    if (view) {
      clearTimeout(viewSaveTimer);
      viewSaveTimer=setTimeout(function () {
        var name=engineName;
        preferenceFlight=preferenceFlight.catch(function () {}).then(function () { return saveEnginePreferences({view_engine:name,view:view}); });
        preferenceFlight.catch(function () { $("notice").textContent="地图视野保存失败。"; });
      },1000);
    }
    clearPhotoHover();
    sequence++; if (engine) engine.invalidate(); clearTimeout(timer); clusterPaging = null; cellPaging = null; cursor = null;
    $("more").hidden = true; $("more").disabled = false;
    timer = setTimeout(refresh, 250);
  }
  function applyFocusIntent() {
    var intent = focusIntent;
    if (!intent || intent.centered || intent.converting || !intent.asset || version === null || !map) return;
    if (intent.version !== version) {
      intent.asset = null;
      if (intent.attempts < 3) requestFocusAsset(intent);
      else { focusIntent = null; $("notice").textContent = "照片位置已变化，请重试。"; }
      return;
    }
    var activeMap = map, activeEngine = engineName, coords = [intent.asset.longitude, intent.asset.latitude];
    intent.converting = true;
    var conversion = Promise.resolve(coords);
    conversion.then(function (point) {
      if (focusIntent !== intent || map !== activeMap || engineName !== activeEngine) return;
      intent.converting = false; intent.centered = true;
      if (activeEngine === "baidu") activeMap.centerAndZoom(new BMap.Point(point[0], point[1]), 16);
      else activeMap.jumpTo({center:point,zoom:16});
      schedule();
    }).catch(function () { if (focusIntent === intent) { focusIntent = null; $("notice").textContent = "照片位置暂时不可用。"; } });
  }
  function requestFocusAsset(intent) {
    intent.attempts++;
    req(API + "/assets?asset_id=" + encodeURIComponent(intent.assetId) + "&limit=1", true).then(function (r) {
      if (focusIntent !== intent || !map) return;
      var a = r.assets && r.assets[0];
      if (!a || String(a.asset_id) !== String(intent.assetId)) { focusIntent = null; $("notice").textContent = "目标照片没有可用位置。"; return; }
      intent.version = r.member_version; intent.asset = a;
      applyFocusIntent();
    }).catch(function (error) { if (focusIntent === intent && (!error || error.name !== "AbortError")) { focusIntent = null; $("notice").textContent = "照片位置读取失败。"; } });
  }
  function loadMore() {
    if (mapWindow) {
      if (!mapWindow.snapshot().blocked) { mapWindow.loadMore(); return; }
      if (mapWindow.isValid()) { var owner = mapWindow; owner.retry().then(function (ok) { if (ok && mapWindow === owner) $("more").hidden = true; }); return; }
      var scope = gridScope;
      if (scope && scope.selection) openCell(scope.selection.ids || scope.selection.id, scope.selection.zoom, scope.selection.total);
      else if (scope && scope.cluster) selectCluster(scope.cluster.id, scope.cluster.coordinates, scope.cluster.total);
      else refresh();
      return;
    }
    if (clusterPaging) { loadClusterLeaves(); return; }
    if (!cursor || !validGridScope(gridScope)) return;
    var next = cursor, scope = gridScope;
    $("more").disabled = true;
    requestCellPage(scope, next).then(function (x) {
      if (cursor !== next || !validGridScope(scope)) return;
      if (x.member_version !== scope.version || (scope.baiduRevision !== null && x.baidu_coordinate_revision !== scope.baiduRevision)) { refresh(); return; }
      drawGrid(x, false);
    }).catch(function (error) {
      if (cursor !== next || !validGridScope(scope)) return;
      $("more").disabled = false;
      if ((scope.baiduRevision !== null || (scope.selection && Array.isArray(scope.selection.ids))) && error && (error.status === 409 || error.status === 422)) { refresh(); return; }
      if (error && error.status === 422) {
        $("more").disabled = true;
        $("notice").textContent = scope.selection ? "聚合照片已变化，请重新选择聚合。" : "照片列表已变化，请刷新地图。";
      } else $("notice").textContent = "照片加载失败，请重试。";
    });
  }
  function onGridScroll() {
    if (mapWindow) { mapWindow.schedule(); return; }
    scheduleGrid();
    var button = $("more"), box = $("grid"), section = box && box.parentNode;
    if (!button || button.hidden || button.disabled || !box || !section || !window.getComputedStyle ||
        !box.getBoundingClientRect || !section.getBoundingClientRect ||
        (document.querySelector && document.querySelector("dialog.photo-viewer-dialog[open]"))) return;
    var style = window.getComputedStyle(section);
    var internal = style.overflowY !== "visible" && style.overflowY !== "clip";
    var bottom = internal ? section.getBoundingClientRect().bottom : window.innerHeight;
    if (box.getBoundingClientRect().bottom <= bottom + Math.max(600, window.innerHeight)) loadMore();
  }

  function teardownMap() {
    if (mapWindow) { mapWindow.dispose(); mapWindow = null; $("grid").classList.remove("map-window-host"); }
    cancelViewport(); cancelLifecycle(); pointSnapshot=null;
    disposeRegionSearch();
    clearInterval(coordinateAutoTimer); coordinateAutoTimer=null; coordinatePoll=null;
    if (coordinateBusy || coordinatePreparing) cancelCoordinatePreparation(false);
    mapLifecycle++; selectionGeneration++; cameraMoving=false; cameraZooming=false; clearTimeout(timer); clearTimeout(viewSaveTimer); clearTimeout(tileStatusTimer); tileStatusTimer=null;
    clearPhotoHover();
    if (hoverMarker) { try { if (engineName === "maplibre") hoverMarker.remove(); else if (map) map.removeOverlay(hoverMarker); } catch (_) {} }
    hoverMarker=null; hoverMarkerElement=null;
    selectedSerial++; if (selectedMarker) { try { if (engineName === "maplibre") selectedMarker.remove(); else if (map) map.removeOverlay(selectedMarker); } catch (_) {} }
    selectedMarker=null; selectedMarkerElement=null;
    if (engine) { try { if (engine.destroy) engine.destroy(); else { engine.clear(); engine.map.destroy(); } } catch (_) {} engine=null; }
    map=null;
  }
  function fallback(id) {
    teardownMap();
    version = null; baiduRevision = null; cursor = null; clusterPaging = null; cellPaging = null;
    map = null; $("notice").textContent = "地图底图暂不可用，仍可通过照片列表浏览。";
    bbox = null; fallbackGrid(id, null);
  }
  function revealPersonsNav(body) {
    var link = $("nav-persons");
    if (!link) return;
    var meta = $("app-meta");
    if (meta) meta.textContent = window.AIPhotoTime.versionLabel(body);
    var version = Number(body && body.schema_version);
    link.hidden = !(isFinite(version) && version >= 13 && String(body && body.schema_status) === "ok");
  }
  function probePageCapabilities() {
    req("/api/v1/capabilities/page").then(revealPersonsNav).catch(function () { revealPersonsNav(null); });
  }
  function init() {
    var lifecycle = ++mapLifecycle, initialOrder = orderGeneration; ++sequence;
    req(API + "/summary", true).then(function (s) {
      if (lifecycle !== mapLifecycle) return;
      summaryTotal = s.total; $("summary").textContent = s.total + " 张带位置照片";
      return runtime().then(function (state) {
        if (lifecycle !== mapLifecycle) return;
        runtimeConfig = state; basemapLayer = state.default_layer || (engineName === "baidu" ? "normal" : "vector");
        var key = engineName === "baidu" ? state.ak : state.key;
        if (state.status !== "CONFIGURED" || !key) { fallback(++sequence); return; }
        var loader = engineName === "baidu" ? window.AISEARCH_BAIDU.load(key) : window.AISEARCH_MAP_ENGINE.loadLibre();
        return loader.then(function () {
          if (lifecycle !== mapLifecycle) return;
          var center = [0,20], zoom = 3, saved = null;
          if (s.bounds) {
            var west=s.bounds.west, east=s.bounds.east, span=east < west ? east + 360 - west : east - west;
            center=[((west+span/2+180)%360+360)%360-180,(s.bounds.south+s.bounds.north)/2];
            zoom=s.total === 1 ? 12 : Math.min(8,Math.max(3,Math.log2(360/Math.max(1,span))-0.7));
          }
          var returnedView = false;
          try { saved=JSON.parse(sessionStorage.getItem(MAP_RETURN_KEY) || "null"); sessionStorage.removeItem(MAP_RETURN_KEY); } catch (_) {}
          if (saved && (!saved.engine || saved.engine === engineName)) returnedView = true;
          else saved = null;
          if (!saved) saved=enginePreferences && enginePreferences.views ? enginePreferences.views[engineName] : null;
          var sc=saved && Array.isArray(saved.center) ? saved.center.map(Number) : null;
          if (sc && sc.length === 2 && sc.every(isFinite) && sc[0]>=-180 && sc[0]<=180 && sc[1]>=-90 && sc[1]<=90 && isFinite(Number(saved.zoom)) && saved.zoom>=0 && saved.zoom<=19) {
            center=sc; zoom=Number(saved.zoom);
            if (saved.version === s.member_version && saved.viewOnly && initialOrder === orderGeneration) { restoreState=saved; orderMode=["capture_time_asc", "capture_time_desc"].includes(saved.order) ? saved.order : "asset_id_desc"; syncOrderControls(); }
          } else returnedView = false;
          function select(p) { if (p.asset_id && (!p.asset_count || Number(p.asset_count)===1)) openAsset(p.asset_id); else if (Array.isArray(p.cell_ids)) openCell(p.cell_ids,p.grid_zoom,p.asset_count); else if (p.cell_id) openCell(p.cell_id,p.grid_zoom,p.asset_count); }
          function createMap() {
          function ready() {
            if (lifecycle !== mapLifecycle) return;
            setBaseLayer(basemapLayer);
            if (engineName === "baidu") bindBaiduRegionSearch(lifecycle, map);
            var focused=new URLSearchParams(location.search).get("asset_id");
            if (focused) focusIntent={assetId:focused,asset:null,version:null,attempts:0};
            refresh();
            if (focused) requestFocusAsset(focusIntent);
            if (engineName === "baidu") startCoordinateAutomatic();
          }
          if (engineName === "baidu") {
            engine=window.AISEARCH_BAIDU_ENGINE.create("map",select); map=engine.map;
            var liveMap=map, tileReady=false;
            map.addEventListener("firsttileload",function () { tileReady=true; $("map-connection-status").textContent="SDK 已加载；底图已加载。"; });
            tileStatusTimer=setTimeout(function () { if (!tileReady && map===liveMap) $("map-connection-status").textContent="SDK 已加载；底图状态未确认，请查看地图。"; },12000);
            map.centerAndZoom(new BMap.Point(center[0],center[1]),Math.max(3,Math.round(zoom)));
            function cameraCurrent() { return map===liveMap && lifecycle===mapLifecycle; }
            function cameraChanging() { pointSnapshot=null; cancelViewport(); selectionGeneration++; sequence++; if (engine) engine.invalidate(); clearTimeout(timer); cursor=null; cellPaging=null; clusterPaging=null; $("more").hidden=true; }
            map.addEventListener("dragstart",function () { if (cameraCurrent()) { mapDragGeneration++; focusIntent = null; } });
            map.addEventListener("movestart",function () { if (!cameraCurrent()) return; cameraMoving=true; cameraChanging(); });
            map.addEventListener("zoomstart",function () { if (!cameraCurrent()) return; cameraZooming=true; cameraChanging(); });
            map.addEventListener("moveend",function () { if (!cameraCurrent()) return; cameraMoving=false; if (!cameraZooming) schedule(); });
            map.addEventListener("zoomend",function () { if (!cameraCurrent()) return; cameraZooming=false; if (!cameraMoving) schedule(); }); ready();
          } else {
            disposeRegionSearch();
            engine=window.AISEARCH_MAPLIBRE_ENGINE.create("map",{center:center,zoom:zoom,key:key,layer:basemapLayer,onSelect:select,onCluster:selectCluster}); map=engine.map;
            map.on("dragstart",function () { mapDragGeneration++; focusIntent = null; });
            map.on("movestart",function () { pointSnapshot=null; cancelViewport(); sequence++; }); map.on("zoomstart",function () { pointSnapshot=null; cancelViewport(); sequence++; });
            map.on("moveend",schedule); map.on("zoomend",schedule); map.once("style.load",ready);
            // A failed or slow tile service must not hold the list hostage.
            bbox=null; fallbackGrid(sequence,null);
            var currentMap = map, tileLoaded = false;
            map.on("sourcedata",function (event) {
              if (event && event.sourceId && /^td-/.test(event.sourceId) && event.tile && event.tile.state === "loaded") tileLoaded = true;
            });
            tileStatusTimer=setTimeout(function () {
              if (map === currentMap && !tileLoaded) {
                $("map-connection-status").textContent="天地图底图未能加载；照片列表仍可用。";
                fallback(++sequence);
              }
            },12000);
            map.on("error",function (event) {
              if (map !== currentMap || !(event && event.sourceId && /^td-/.test(event.sourceId))) return;
              $("map-connection-status").textContent="天地图底图不可用，请检查 Key、来源限制或网络。";
              fallback(++sequence);
            });
          }
          }
          var hasFocusedAsset = Boolean(new URLSearchParams(location.search).get("asset_id"));
          if (!returnedView && !hasFocusedAsset) {
            resolveCurrentDeviceCenter().then(function (deviceCenter) {
              if (lifecycle !== mapLifecycle) return;
              if (deviceCenter) { center=deviceCenter; zoom=13; }
              createMap();
            });
          } else createMap();
        }).catch(function () { if (lifecycle === mapLifecycle) fallback(++sequence); });
      });
    }).catch(function (error) { if ((!error || error.name !== "AbortError") && lifecycle === mapLifecycle) fallback(++sequence); });
  }
  function bindMapDisplayControls() {
    $("map-order").addEventListener("change", function () { setOrderMode(this.value); });
    $("map-layer").addEventListener("change", function () {
      var control = this, layer = control.value;
      if (runtimeConfig && runtimeConfig.status === "CONFIGURED" && layer !== basemapLayer) {
        control.disabled = true;
        mutateSettings("PUT", {default_layer:layer}).then(function (state) { runtimeConfig.default_layer = state.default_layer; setBaseLayer(layer); })
          .catch(function () { control.value = basemapLayer; $("notice").textContent = "底图偏好保存失败，请重试。"; })
          .finally(function () { control.disabled = false; });
      } else if (!runtimeConfig || runtimeConfig.status !== "CONFIGURED") {
        control.value = basemapLayer; $("map-settings-open").click();
      }
    });
  }
  function startMap() {
    bindMapCurrentLocationButton();
    window.addEventListener("aisearch-baidu-auth-error", function () {
      if (engineName !== "baidu") return;
      $("map-connection-status").textContent = "百度地图授权失败，请检查 AK 和来源限制。";
      fallback(++sequence);
    });
    bindPhotoHover();
    $("grid").addEventListener("keydown", moveGridFocus);
    if (window.PhotoFavorites) window.PhotoFavorites.mount($("grid"));
    $("grid").parentNode.addEventListener("scroll", onGridScroll, { passive: true });
    window.addEventListener("scroll", onGridScroll, { passive: true });
    window.addEventListener("resize", function () { if (mapWindow) mapWindow.schedule(); scheduleGrid(); if (engineName === "baidu" && engine) schedule(); });
    probePageCapabilities();
    $("more").onclick = loadMore;
    bindMapDisplayControls();
    window.AISEARCH_MAP_ENGINE.preferences().then(function (preferences) {
      enginePreferences=preferences; var name=preferences.engine; engineName = name;
      connectSettingsUi();
      var controls = $("map-layer");
      if (name === "maplibre") controls.innerHTML = '<option value="vector">标准地图</option><option value="imagery">卫星影像</option>';
      init();
    }).catch(function () { engineName="baidu"; preferencesUnavailable=true; var selector=$("map-engine"); selector.insertAdjacentHTML("afterbegin",'<option value="" disabled>请选择地图服务</option>'); selector.value=""; connectSettingsUi(); fallback(++sequence); $("notice").textContent="地图偏好无法读取；请在地图设置中选择地图服务。"; });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", startMap); else startMap();
})();
