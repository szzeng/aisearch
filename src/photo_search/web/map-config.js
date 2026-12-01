/* Public map templates only. The user's key is supplied at runtime in page memory. */
(function () {
  "use strict";
  var baiduPromise = null, baiduKey = null;
  var pendingConversions = new Map(), conversionQueue = [], conversionRunning = false;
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
    var error = new Error(code === "obsolete" ? "地图视野已更新" : "地图坐标转换失败");
    error.code = code; return error;
  }
  function countFailure(code) {
    conversionStats.failures[code] = (conversionStats.failures[code] || 0) + 1;
  }
  function isWanted(entry) {
    return entry.users.some(function (valid) { return !valid || valid(); });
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
      var timeout = setTimeout(function () { expired = true; conversionStats.executionMs += clock() - started; rejectEntries("timeout"); }, 10000);
      function finish(result, failure) {
        if (settled) return;
        settled = true; clearTimeout(timeout);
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
          while (conversionQueue.length && entries.length < conversionBatch) {
            var item = conversionQueue.shift();
            if (!isWanted(item)) {
              pendingConversions.delete(item.key); conversionStats.obsolete++;
              item.reject(conversionError("obsolete"));
            } else entries.push(item);
          }
          if (!entries.length) return;
          var start = clock();
          return runConversion(entries).then(function () {
            return delay(Math.max(0, start + conversionInterval - clock()));
          });
        });
      };
      if (!conversionQueue.length) { conversionRunning = false; return; }
      var locks = window.navigator && window.navigator.locks;
      var operation = Promise.resolve().then(function () {
        return locks && typeof locks.request === "function" ?
          locks.request("aisearch-baidu-convertor-v1", {mode: "exclusive"}, run) : run();
      });
      Promise.resolve(operation).then(step, function () {
        // If the lock service fails, reject queued work rather than silently bypass it.
        conversionQueue.splice(0).forEach(function (item) {
          pendingConversions.delete(item.key); item.reject(conversionError("exception"));
        });
        countFailure("exception"); conversionRunning = false;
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
    var alive = true;
    function wanted() { return alive && (!isCurrent || isCurrent()); }
    var result = points.map(function (point) {
      var key = point[0] + "," + point[1], cached = conversionCache.get(key), item;
      if (cached) {
        conversionStats.cacheHits++; rememberConversion(key, cached);
        return Promise.resolve(cached);
      }
      item = pendingConversions.get(key);
      if (item) { conversionStats.inFlightHits++; item.users.push(wanted); return item.promise; }
      item = { key: key, point: point.slice(), users: [wanted], queued: clock() };
      item.promise = new Promise(function (resolve, reject) { item.resolve = resolve; item.reject = reject; });
      pendingConversions.set(key, item); conversionQueue.push(item);
      return item.promise;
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
      { id: "td-vec-layer", type: "raster", source: "td-vec", minzoom: 0, maxzoom: 18, layout: { visibility: visible.indexOf("td-vec-layer") >= 0 ? "visible" : "none" } },
      { id: "td-cva-layer", type: "raster", source: "td-cva", minzoom: 0, maxzoom: 18, layout: { visibility: visible.indexOf("td-cva-layer") >= 0 ? "visible" : "none" } },
      { id: "td-img-layer", type: "raster", source: "td-img", minzoom: 0, maxzoom: 18, layout: { visibility: visible.indexOf("td-img-layer") >= 0 ? "visible" : "none" } },
      { id: "td-cia-layer", type: "raster", source: "td-cia", minzoom: 0, maxzoom: 18, layout: { visibility: visible.indexOf("td-cia-layer") >= 0 ? "visible" : "none" } }
    ] };
  }
  window.AISEARCH_MAP_CONFIG = Object.freeze({ provider: "tianditu", attribution: ATTRIBUTION,
    sourceTemplates: sources, layerIds: layerIds, buildStyle: buildStyle, testTileUrl: testTileUrl });
})();
