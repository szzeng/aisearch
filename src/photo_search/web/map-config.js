/* Public map templates only. The user's key is supplied at runtime in page memory. */
(function () {
  "use strict";
  var baiduPromise = null, baiduKey = null;
  var pendingConversions = new Map(), conversionQueue = [], conversionHead = 0, conversionRunning = false;
  var conversionStalled = false, queueLimit = 2000, subscriberLimit = 4000;
  // Count every result slot until all conversions for that request settle, including
  // obsolete callers and repeated/cached points retained by a pending Promise.all.
  var liveSubscriptions = 0;
  var lastConversionStart = -Infinity, conversionStarts = [];
  function clock() { return window.performance && window.performance.now ? window.performance.now() : Date.now(); }
  var conversionStats = { calls: 0, maxQps: 0, batchSizes: {}, cacheHits: 0, inFlightHits: 0,
    obsolete: 0, waitMs: 0, executionMs: 0, failures: {} };
  var conversionInterval = 600, conversionBatch = 100;
  // In-memory only; exact inputs avoid approximation and repeated service calls.
  var conversionCache = new Map(), conversionCacheLimit = 2000;
  function rememberConversion(key, value) {
    conversionCache.delete(key); conversionCache.set(key, value);
    if (conversionCache.size > conversionCacheLimit) conversionCache.delete(conversionCache.keys().next().value);
  }
  function loadBaidu(ak) {
    if (!ak) return Promise.reject(new Error("地图 AK 未配置"));
    if (baiduPromise) {
      if (baiduKey !== ak) return Promise.reject(new Error("地图 AK 已更改，请重新打开页面"));
      return baiduPromise;
    }
    baiduKey = ak;
    baiduPromise = new Promise(function (resolve, reject) {
      var script = document.createElement("script"), settled = false;
      var timeout = setTimeout(function () { finish(false); }, 15000);
      function finish(ok) {
        if (settled) return;
        settled = true; clearTimeout(timeout); delete window.__aisearchBaiduReady;
        script.onerror = null;
        if (ok && window.BMap && window.BMAP_COORD_WGS84) {
          window.BMap.coordType = window.BMAP_COORD_WGS84;
          resolve(window.BMap);
        } else {
          script.remove(); baiduPromise = null; baiduKey = null;
          reject(new Error("百度地图 SDK 不可用"));
        }
      }
      window.__aisearchBaiduReady = function () { finish(true); };
      window.BMap_authError = function () {
        if (!settled) finish(false);
        if (typeof window.dispatchEvent === "function" && typeof Event === "function") {
          window.dispatchEvent(new Event("aisearch-baidu-auth-error"));
        }
      };
      script.onerror = function () { finish(false); };
      script.src = "https://api.map.baidu.com/api?v=4.0&ak=" + encodeURIComponent(ak) + "&callback=__aisearchBaiduReady";
      document.head.appendChild(script);
    });
    return baiduPromise;
  }
  function conversionError(code) {
    var message = code === "obsolete" ? "地图视野已更新" :
      code === "queue_full" ? "地图转换请求过多，请稍后重试" :
      code === "timeout" ? "地图转换超时，请稍后重试" : "地图坐标转换失败";
    var error = new Error(message);
    error.code = code; return error;
  }
  function countFailure(code) {
    conversionStats.failures[code] = (conversionStats.failures[code] || 0) + 1;
  }
  function isWanted(entry) {
    return entry.users.some(function (valid) { return !valid || valid(); });
  }
  function pruneConversions() {
    pendingConversions.forEach(function (item) {
      item.users = item.users.filter(function (valid) { return !valid || valid(); });
    });
    conversionQueue = conversionQueue.slice(conversionHead).filter(function (item) {
      if (item.users.length) return true;
      if (pendingConversions.get(item.key) === item) pendingConversions.delete(item.key);
      conversionStats.obsolete++; item.reject(conversionError("obsolete")); return false;
    });
    conversionHead = 0;
  }
  function rejectQueued(code) {
    conversionQueue.slice(conversionHead).forEach(function (item) {
      if (pendingConversions.get(item.key) === item) pendingConversions.delete(item.key);
      item.reject(conversionError(code));
    });
    conversionQueue = []; conversionHead = 0;
  }
  function delay(ms) { return new Promise(function (resolve) { setTimeout(resolve, ms); }); }
  function runConversion(entries, retry) {
    var started = clock();
    conversionStats.waitMs += started - Math.min.apply(null, entries.map(function (item) { return item.queued; }));
    lastConversionStart = started;
    conversionStarts = conversionStarts.filter(function (time) { return started - time < 1000; });
    conversionStarts.push(started);
    conversionStats.maxQps = Math.max(conversionStats.maxQps, conversionStarts.length);
    conversionStats.calls++;
    conversionStats.batchSizes[entries.length] = (conversionStats.batchSizes[entries.length] || 0) + 1;
    var points;
    return new Promise(function (release) {
      var expired = false, settled = false;
      function rejectEntries(code) {
        countFailure(code);
        entries.forEach(function (item) {
          if (pendingConversions.get(item.key) === item) pendingConversions.delete(item.key);
          item.reject(conversionError(code));
        });
      }
      // A timed-out SDK request cannot be cancelled. Keep the lane/lock until its callback
      // arrives so a late request cannot overlap a subsequent one.
      var timeout = setTimeout(function () {
        expired = true; conversionStalled = true;
        conversionStats.executionMs += clock() - started;
        rejectEntries("timeout"); rejectQueued("timeout");
      }, 10000);
      function finish(result, failure) {
        if (settled) return;
        settled = true; clearTimeout(timeout);
        if (expired) conversionStalled = false;
        if (!expired) conversionStats.executionMs += clock() - started;
        if (!expired) {
          var code = failure;
          if (!code && !result) code = "invalid_result_empty";
          else if (!code && result.status !== 0) code = Number.isInteger(result.status) ? "status_" + result.status : "invalid_result_status";
          else if (!code && !Array.isArray(result.points)) code = "invalid_result_points";
          else if (!code && result.points.length !== points.length) code = "invalid_result_count";
          else if (!code && result.points.some(function (p) {
            return !p || !Number.isFinite(p.lng) || !Number.isFinite(p.lat) || Math.abs(p.lng) > 180 || Math.abs(p.lat) > 90;
          })) code = "invalid_result_coordinate";
          if (code && !retry && /^(exception|invalid_result_(points|count|coordinate))$/.test(code)) {
            countFailure(code);
            delay(conversionInterval).then(function () {
              var wanted = entries.filter(function (item) {
                if (isWanted(item)) return true;
                if (pendingConversions.get(item.key) === item) pendingConversions.delete(item.key);
                conversionStats.obsolete++; item.reject(conversionError("obsolete")); return false;
              });
              if (!wanted.length) return;
              return runConversion(wanted, true);
            }).then(release);
            return;
          }
          if (code) rejectEntries(code);
          else entries.forEach(function (item, index) {
            var value = [result.points[index].lng, result.points[index].lat];
            rememberConversion(item.key, value);
            if (pendingConversions.get(item.key) === item) pendingConversions.delete(item.key);
            item.resolve(value);
          });
        }
        release();
      }
      try {
        points = entries.map(function (item) { return new window.BMap.Point(item.point[0], item.point[1]); });
        new window.BMap.Convertor().translate(points, 1, 5, finish);
      } catch (_) { finish(null, "exception"); }
    });
  }
  function pumpConversions() {
    if (conversionRunning) return;
    conversionRunning = true;
    function step() {
      var run = function () {
        return delay(Math.max(0, lastConversionStart + conversionInterval - clock())).then(function () {
          var entries = [];
          while (conversionHead < conversionQueue.length && entries.length < conversionBatch) {
            var item = conversionQueue[conversionHead++];
            if (!isWanted(item)) {
              pendingConversions.delete(item.key); conversionStats.obsolete++;
              item.reject(conversionError("obsolete"));
            } else entries.push(item);
          }
          if (conversionHead === conversionQueue.length) { conversionQueue = []; conversionHead = 0; }
          else if (conversionHead >= 1000) { conversionQueue = conversionQueue.slice(conversionHead); conversionHead = 0; }
          if (!entries.length) return;
          var start = clock();
          return runConversion(entries).then(function () {
            return delay(Math.max(0, start + conversionInterval - clock()));
          });
        });
      };
      if (conversionHead >= conversionQueue.length) { conversionRunning = false; return; }
      var locks = window.navigator && window.navigator.locks;
      var lockTimedOut = false;
      var operation = Promise.resolve().then(function () {
        if (!locks || typeof locks.request !== "function") return run();
        var Controller = window.AbortController || (typeof AbortController === "function" && AbortController);
        if (!Controller) throw conversionError("exception");
        var controller = new Controller();
        var waitTimer = setTimeout(function () { lockTimedOut = true; controller.abort(); }, 10000);
        try {
          return Promise.resolve(locks.request("aisearch-baidu-convertor-v1", {
            mode: "exclusive", signal: controller.signal,
          }, function () {
            clearTimeout(waitTimer);
            if (lockTimedOut) throw conversionError("timeout");
            return run();
          })).finally(function () { clearTimeout(waitTimer); });
        } catch (error) { clearTimeout(waitTimer); throw error; }
      });
      Promise.resolve(operation).then(step, function () {
        // If the lock service fails, reject queued work rather than silently bypass it.
        var code = lockTimedOut ? "timeout" : "exception";
        rejectQueued(code);
        countFailure(code); conversionRunning = false;
      });
    }
    Promise.resolve().then(step);
  }
  function convertBaiduPoints(points, isCurrent) {
    if (!window.BMap || !Array.isArray(points) || points.length > 1000) return Promise.reject(conversionError("exception"));
    if (points.some(function (p) {
      return !Array.isArray(p) || p.length !== 2 || !Number.isFinite(p[0]) ||
        !Number.isFinite(p[1]) || Math.abs(p[0]) > 180 || Math.abs(p[1]) > 90;
    })) return Promise.reject(conversionError("invalid_result_coordinate"));
    if (isCurrent && !isCurrent()) return Promise.reject(conversionError("obsolete"));
    if (conversionStalled) return Promise.reject(conversionError("timeout"));
    pruneConversions();
    var unique = new Set(), newItems = 0;
    points.forEach(function (point) {
      var key = point[0] + "," + point[1];
      if (unique.has(key) || conversionCache.has(key)) return;
      unique.add(key);
      if (!pendingConversions.has(key)) newItems++;
    });
    var reserved = unique.size ? points.length : 0;
    if (conversionQueue.length - conversionHead + newItems > queueLimit || liveSubscriptions + reserved > subscriberLimit) {
      return Promise.reject(conversionError("queue_full"));
    }
    var alive = true;
    function wanted() { return alive && (!isCurrent || isCurrent()); }
    var subscribed = new Map();
    var remaining = unique.size;
    liveSubscriptions += reserved;
    function settledSubscription() {
      remaining--;
      if (!remaining) liveSubscriptions -= reserved;
    }
    var result = points.map(function (point) {
      var key = point[0] + "," + point[1], cached = conversionCache.get(key), item;
      if (cached) {
        conversionStats.cacheHits++; rememberConversion(key, cached);
        return Promise.resolve(cached);
      }
      item = pendingConversions.get(key);
      if (item) {
        conversionStats.inFlightHits++;
        if (subscribed.has(key)) return subscribed.get(key);
        item.users.push(wanted);
      } else {
        item = { key: key, point: point.slice(), users: [wanted], queued: clock() };
        item.promise = new Promise(function (resolve, reject) { item.resolve = resolve; item.reject = reject; });
        pendingConversions.set(key, item); conversionQueue.push(item);
      }
      var subscription = item.promise.then(function (value) {
        settledSubscription(); return value;
      }, function (error) {
        settledSubscription(); throw error;
      });
      subscribed.set(key, subscription);
      return subscription;
    });
    pumpConversions();
    return Promise.all(result).then(function (values) {
      if (!wanted()) throw conversionError("obsolete");
      alive = false;
      return values.map(function (value) { return value.slice(); });
    }, function (error) { alive = false; throw error; });
  }
  function getConversionStats() { return JSON.parse(JSON.stringify(conversionStats)); }
  window.AISEARCH_BAIDU = Object.freeze({ load: loadBaidu, convertPoints: convertBaiduPoints,
    conversionStats: getConversionStats });
  var librePromise = null;
  function loadLibre() {
    if (window.maplibregl) return Promise.resolve(window.maplibregl);
    if (!document.querySelector('link[data-maplibre-css]')) {
      var css = document.createElement("link"); css.rel="stylesheet"; css.href="/web/vendor/maplibre-4.7.1/dist/maplibre-gl.css"; css.dataset.maplibreCss="true"; document.head.appendChild(css);
    }
    if (!librePromise) librePromise = new Promise(function (resolve, reject) {
      var script = document.createElement("script");
      script.src = "/web/vendor/maplibre-4.7.1/dist/maplibre-gl.js";
      script.onload = function () { resolve(window.maplibregl); };
      script.onerror = function () { script.remove(); librePromise = null; reject(new Error("地图组件不可用")); };
      document.head.appendChild(script);
    });
    return librePromise;
  }
  function preferences() {
    return fetch("/api/v1/map/engine-preferences", {credentials:"same-origin",cache:"no-store"}).then(function (r) {
      if (!r.ok) throw new Error("地图偏好不可用"); return r.json();
    });
  }
  function preferredEngine() { return preferences().then(function (state) { return state.engine; }); }
  window.AISEARCH_MAP_ENGINE = Object.freeze({loadLibre:loadLibre, preferred:preferredEngine, preferences:preferences});
  var HOST = "https://t0.tianditu.gov.cn/DataServer";
  var ATTRIBUTION = '© <a href="https://www.tianditu.gov.cn/">天地图</a> 国家地理信息公共服务平台 · 审图号：GS（2025）1508号';
  function tileUrl(layer, key) {
    return HOST + "?T=" + layer + "&x={x}&y={y}&l={z}&tk=" + encodeURIComponent(key);
  }
  function sources(key) {
    return {
      "td-vec": { type: "raster", tiles: [tileUrl("vec_w", key)], tileSize: 256, maxzoom: 18, attribution: ATTRIBUTION },
      "td-cva": { type: "raster", tiles: [tileUrl("cva_w", key)], tileSize: 256, maxzoom: 18, attribution: ATTRIBUTION },
      "td-img": { type: "raster", tiles: [tileUrl("img_w", key)], tileSize: 256, maxzoom: 18, attribution: ATTRIBUTION },
      "td-cia": { type: "raster", tiles: [tileUrl("cia_w", key)], tileSize: 256, maxzoom: 18, attribution: ATTRIBUTION }
    };
  }
  function layerIds(layer) { return layer === "imagery" ? ["td-img-layer", "td-cia-layer"] : ["td-vec-layer", "td-cva-layer"]; }
  function testTileUrl(key) { return HOST + "?T=vec_w&x=0&y=0&l=1&tk=" + encodeURIComponent(key); }
  function buildStyle(key, layer) {
    if (!key) return { version: 8, sources: {}, layers: [] };
    var src = sources(key), visible = layerIds(layer);
    return { version: 8, sources: src, layers: [
      { id: "td-vec-layer", type: "raster", source: "td-vec", minzoom: 0, layout: { visibility: visible.indexOf("td-vec-layer") >= 0 ? "visible" : "none" } },
      { id: "td-cva-layer", type: "raster", source: "td-cva", minzoom: 0, layout: { visibility: visible.indexOf("td-cva-layer") >= 0 ? "visible" : "none" } },
      { id: "td-img-layer", type: "raster", source: "td-img", minzoom: 0, layout: { visibility: visible.indexOf("td-img-layer") >= 0 ? "visible" : "none" } },
      { id: "td-cia-layer", type: "raster", source: "td-cia", minzoom: 0, layout: { visibility: visible.indexOf("td-cia-layer") >= 0 ? "visible" : "none" } }
    ] };
  }
  window.AISEARCH_MAP_CONFIG = Object.freeze({ provider: "tianditu", attribution: ATTRIBUTION,
    sourceTemplates: sources, layerIds: layerIds, buildStyle: buildStyle, testTileUrl: testTileUrl });
})();
