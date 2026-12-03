/* Baidu map adapter. GPS input stays WGS84; only visible grid centers are converted. */
(function () {
  "use strict";
  function wrap(value) { return ((value + 180) % 360 + 360) % 360 - 180; }
  function candidateBounds(map) {
    var bounds = map.getBounds(), sw = bounds.getSouthWest(), ne = bounds.getNorthEast();
    if (![sw.lng, sw.lat, ne.lng, ne.lat].every(Number.isFinite)) throw new Error("地图范围不可用");
    var span = ne.lng - sw.lng;
    if (span < 0) span += 360;
    var south = Math.max(-90, sw.lat - 0.1), north = Math.min(90, ne.lat + 0.1);
    if (span + 0.2 >= 360) return { west: -180, south: south, east: 180, north: north };
    return { west: wrap(sw.lng - 0.1), south: south, east: wrap(ne.lng + 0.1), north: north };
  }
  function create(container, onSelect) {
    var map = new window.BMap.Map(container), layer, generation = 0, icons = new Map(), selectable = false;
    var pictures = new Map(), active = new Map(), queue = [], candidates = new Set(), failed = new Set();
    var candidateProperties = new Map();
    var converted = null, version = "", refreshPending = null;
    function pictureKey(properties) {
      var id = properties.cover_asset_id || properties.asset_id;
      return id == null ? null : JSON.stringify([String(id), String(version)]);
    }
    function remember(key, value) {
      pictures.delete(key); pictures.set(key, value);
      while (pictures.size > 128) pictures.delete(pictures.keys().next().value);
    }
    function visibleData() {
      return { type: "FeatureCollection", features: converted.features.filter(function (feature) {
        var key = pictureKey(feature.properties || {});
        if (!key || failed.has(key)) return true;
        var count = Math.max(1, Number(feature.properties.asset_count) || 1);
        return icons.has(JSON.stringify([key, count, "loaded"]));
      }) };
    }
    function refreshIcons() {
      var token = generation;
      if (refreshPending === token) return;
      refreshPending = token;
      window.setTimeout(function () {
        if (refreshPending === token) refreshPending = null;
        if (token === generation && converted && selectable) {
          try { layer.setData(visibleData()); } catch (_) { /* Retain the last usable layer. */ }
        }
      }, 250);
    }
    function pump() {
      while (active.size < 4 && queue.length) {
        var job = queue.shift();
        if (!candidates.has(job.key) || pictures.has(job.key) || active.has(job.key) || failed.has(job.key)) continue;
        if (typeof Image === "undefined") { failed.add(job.key); refreshIcons(); continue; }
        (function (item) {
          var img = new Image(); active.set(item.key, img);
          function finish(ok) {
            img.onload = img.onerror = null; active.delete(item.key);
            try {
              if (candidates.has(item.key) && converted && selectable) {
                if (ok) {
                  remember(item.key, img);
                  (candidateProperties.get(item.key) || []).forEach(icon);
                  refreshIcons();
                } else { failed.add(item.key); refreshIcons(); }
              }
            } catch (_) {
              pictures.delete(item.key); failed.add(item.key); refreshIcons();
            } finally { pump(); }
          }
          img.onload = function () { finish(true); };
          img.onerror = function () { finish(false); };
          img.src = "/api/v1/assets/" + encodeURIComponent(item.id) + "/thumbnail";
        })(job);
      }
    }
    function loadPictures(features) {
      candidates = new Set(); candidateProperties = new Map(); queue = [];
      features.forEach(function (feature) {
        var p = feature.properties || {}, id = p.cover_asset_id || p.asset_id, key = pictureKey(p);
        if (!key) return;
        if (candidates.has(key)) { candidateProperties.get(key).push(p); return; }
        candidates.add(key);
        candidateProperties.set(key, [p]);
        if (pictures.has(key)) { var value = pictures.get(key); remember(key, value); }
        else if (!active.has(key)) queue.push({ key: key, id: id });
      });
      candidateProperties.forEach(function (properties, key) {
        if (!pictures.has(key)) return;
        try { properties.forEach(icon); }
        catch (_) { pictures.delete(key); failed.add(key); }
      });
    }
    function icon(properties) {
      var count = Math.max(1, Number(properties.asset_count) || 1), picture = pictureKey(properties);
      var photo = picture && candidates.has(picture) ? pictures.get(picture) : null;
      var photoKey = picture && candidates.has(picture) ? JSON.stringify([picture, count, "loaded"]) : null;
      if (photoKey && icons.has(photoKey)) return icons.get(photoKey);
      var key = photo ? photoKey : String(count);
      if (icons.has(key)) return icons.get(key);
      var canvas = document.createElement("canvas"), ctx;
      canvas.width = canvas.height = 48; ctx = canvas.getContext("2d");
      if (photo) {
        try {
        ctx.save(); ctx.beginPath();
        ctx.roundRect(2, 2, 44, 44, 7); ctx.clip();
        var width = photo.naturalWidth || photo.width, height = photo.naturalHeight || photo.height;
        var side = Math.min(width, height);
        ctx.drawImage(photo, (width - side) / 2, (height - side) / 2, side, side, 2, 2, 44, 44);
        ctx.restore(); ctx.beginPath(); ctx.roundRect(2, 2, 44, 44, 7);
        ctx.strokeStyle = "white"; ctx.lineWidth = 2; ctx.stroke();
        if (count > 1) {
          var label = String(count); ctx.font = "bold 12px sans-serif";
          var badgeWidth = Math.max(20, ctx.measureText(label).width + 10);
          ctx.fillStyle = "#2463eb"; ctx.beginPath(); ctx.roundRect(48 - badgeWidth, 0, badgeWidth, 20, 9); ctx.fill();
          ctx.fillStyle = "white"; ctx.textAlign = "center"; ctx.textBaseline = "middle";
          ctx.fillText(label, 48 - badgeWidth / 2, 10);
        }
        var photoIcon = { canvas: canvas, id: "map-photo-" + key };
        icons.set(key, photoIcon); return photoIcon;
        } catch (_) {
          if (picture) { pictures.delete(picture); failed.add(picture); }
          canvas.width = canvas.height = 48;
          key = String(count);
          if (icons.has(key)) return icons.get(key);
        }
      }
      ctx.fillStyle = count === 1 ? "#dc3545" : "#2463eb";
      ctx.beginPath(); ctx.arc(24, 24, count === 1 ? 9 : 20, 0, Math.PI * 2); ctx.fill();
      ctx.strokeStyle = "white"; ctx.lineWidth = 2; ctx.stroke();
      if (count > 1) { ctx.fillStyle = "white"; ctx.font = "bold 13px sans-serif";
        ctx.textAlign = "center"; ctx.textBaseline = "middle"; ctx.fillText(key, 24, 24); }
      var image = { canvas: canvas, id: "map-count-" + key };
      icons.set(key, image); return image;
    }
    layer = new window.BMap.PointLayer({ enablePicked: true, icon: icon, iconSize: [48, 48], renderStage: "poi" });
    map.addLayer(layer);
    layer.addEventListener("click", function (event) {
      var properties = event && event.value && event.value.properties;
      if (selectable && properties && properties.__map_generation === generation) onSelect(properties);
    });
    function setData(data) {
      var token = ++generation, features = data.features || [];
      selectable = false; queue = []; candidates = new Set(); candidateProperties = new Map(); failed = new Set(); converted = null;
      if (features.length > 1000) return Promise.reject(new Error("地图网格超出上限"));
      var missing = [], positions = [];
      features.forEach(function (feature, index) {
        var ready = feature.properties && feature.properties.baidu_candidate;
        if (Array.isArray(ready) && ready.length === 2 && ready.every(Number.isFinite)) positions[index] = ready;
        else missing.push(index);
      });
      var conversion = missing.length ? window.AISEARCH_BAIDU.convertPoints(
        missing.map(function (index) { return features[index].geometry.coordinates; }),
        function () { return token === generation; }) : Promise.resolve([]);
      return conversion.then(function (values) {
          missing.forEach(function (index, i) { positions[index] = values[i]; });
          var points = positions;
          if (token !== generation) return false;
          icons.clear(); version = data.member_version == null ? "" : data.member_version;
          converted = { type: "FeatureCollection", features: features.map(function (f, index) {
            return { type: "Feature", geometry: { type: "Point", coordinates: points[index] },
              properties: Object.assign({}, f.properties, { __map_generation: token }) };
          }) };
          loadPictures(features);
          layer.setData(visibleData());
          selectable = true; pump();
          return true;
        });
    }
    function invalidate() { generation++; selectable = false; queue = []; candidates = new Set(); candidateProperties = new Map(); failed = new Set(); converted = null; }
    function clear() {
      invalidate(); layer.clearData(); icons.clear(); pictures.clear();
      active.forEach(function (img) { img.onload = img.onerror = null; img.src = ""; }); active.clear();
    }
    function destroy() { clear(); if (map.destroy) map.destroy(); }
    return { map: map, setData: setData, invalidate: invalidate, clear: clear, destroy: destroy, bounds: function () { return candidateBounds(map); } };
  }
  window.AISEARCH_BAIDU_ENGINE = Object.freeze({ create: create, candidateBounds: candidateBounds });
})();
