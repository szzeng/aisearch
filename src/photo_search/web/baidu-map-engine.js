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
  function directBounds(map) {
    try {
      var b=map.getBounds(), sw=b.getSouthWest(), ne=b.getNorthEast(), size=map.getSize();
      if (![sw.lng,sw.lat,ne.lng,ne.lat,size.width,size.height].every(Number.isFinite) ||
          size.width <= 0 || size.height <= 0 || sw.lng >= ne.lng || sw.lat >= ne.lat ||
          sw.lng < 73 || ne.lng > 135 || sw.lat < 18 || ne.lat > 54 ||
          (map.getHeading && Math.abs(map.getHeading()) > 0.01) ||
          (map.getTilt && Math.abs(map.getTilt()) > 0.01)) return null;
      var points=[[sw.lng,ne.lat,0,0],[ne.lng,ne.lat,size.width,0],
                  [sw.lng,sw.lat,0,size.height],[ne.lng,sw.lat,size.width,size.height]];
      if (!points.every(function(p) { var v=map.pointToPixel(new window.BMap.Point(p[0],p[1]));
        return Number.isFinite(v.x) && Number.isFinite(v.y) && Math.abs(v.x-p[2])<=2 && Math.abs(v.y-p[3])<=2;
      })) return null;
      return {west:sw.lng,south:sw.lat,east:ne.lng,north:ne.lat,coordinate_mode:"baidu"};
    } catch (_) { return null; }
  }
  // Merge display anchors only; the original world cells remain the member identity.
  function mergeScreenCells(map, features) {
    try {
      if (!directBounds(map)) return features;
      var size=map.getSize(), distance=40, buckets=new Map(), anchors=[];
      if (!size || !(size.width>0 && size.height>0)) return features;
      var sorted=features.slice().sort(function (a,b) {
        var ap=a.properties||{}, bp=b.properties||{};
        return (Number(bp.asset_count)||1)-(Number(ap.asset_count)||1) || String(ap.cell_id||"").localeCompare(String(bp.cell_id||""));
      });
      sorted.forEach(function (f) {
        var p=f.properties||{}, pos=f.geometry.coordinates, xy=map.pointToPixel(new window.BMap.Point(pos[0],pos[1]));
        if (!Number.isFinite(xy.x) || !Number.isFinite(xy.y)) throw new Error("invalid map projection");
        if (xy.x < -20 || xy.y < -20 || xy.x > size.width+20 || xy.y > size.height+20) return;
        var bx=Math.floor(xy.x/distance), by=Math.floor(xy.y/distance), best=null, bestDist=Infinity;
        for (var x=bx-1;x<=bx+1;x++) for (var y=by-1;y<=by+1;y++) {
          (buckets.get(x+":"+y)||[]).forEach(function (anchor) {
            var dx=xy.x-anchor.x,dy=xy.y-anchor.y,d=dx*dx+dy*dy;
            if (Math.abs(dx)<distance && Math.abs(dy)<distance && d<bestDist) { best=anchor; bestDist=d; }
          });
        }
        if (best && best.ids.length && Number.isSafeInteger(Number(p.cover_asset_id)) && Number(p.cover_asset_id)>0 && typeof p.cell_id === "string" && p.cell_id.indexOf("w:")===0) {
          best.ids.push(p.cell_id); best.count+=Number(p.asset_count)||1;
          if (Number(p.cover_asset_id) < best.cover) {
            best.cover=Number(p.cover_asset_id);
            best.coverIsVideo=Number(p.cover_video_asset_id) === best.cover;
          }
        } else {
          var anchor={feature:f,x:xy.x,y:xy.y,ids:typeof p.cell_id === "string" && p.cell_id.indexOf("w:")===0 ? [p.cell_id] : [],count:Number(p.asset_count)||1,cover:Number(p.cover_asset_id),coverIsVideo:Number(p.cover_video_asset_id) === Number(p.cover_asset_id)};
          anchors.push(anchor); var key=bx+":"+by; if (!buckets.has(key)) buckets.set(key,[]); buckets.get(key).push(anchor);
        }
      });
      return anchors.map(function (anchor) {
        if (anchor.ids.length<2) return anchor.feature;
        var properties=Object.assign({},anchor.feature.properties,{cell_ids:anchor.ids.slice().sort(),asset_count:anchor.count,cover_asset_id:anchor.cover});
        if (anchor.coverIsVideo) properties.cover_video_asset_id=anchor.cover;
        else delete properties.cover_video_asset_id;
        delete properties.cell_id; delete properties.asset_id;
        return {type:"Feature",geometry:anchor.feature.geometry,properties:properties};
      });
    } catch (_) { return features; }
  }
  function create(container, onSelect) {
    var map = new window.BMap.Map(container), layer, generation = 0, icons = new Map(), selectable = false;
    var pictures = new Map(), active = new Map(), queue = [], candidates = new Set(), failed = new Set();
    var candidateProperties = new Map(), groupedProperties = new Map();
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
          img.src = "/api/v1/assets/" + encodeURIComponent(item.id) + "/thumbnail?verify_original=0";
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
      var isVideo=Number(properties.cover_video_asset_id) === Number(properties.cover_asset_id || properties.asset_id);
      var key = photo ? photoKey : String(count) + (isVideo ? "-video" : "");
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
        if (Number(properties.cover_video_asset_id) === Number(properties.cover_asset_id || properties.asset_id)) {
          ctx.fillStyle="rgba(0,0,0,.78)"; ctx.beginPath(); ctx.roundRect(4,28,18,16,5); ctx.fill();
          ctx.fillStyle="white"; ctx.beginPath(); ctx.moveTo(11,31); ctx.lineTo(11,41); ctx.lineTo(17,36); ctx.closePath(); ctx.fill();
        }
        var photoIcon = { canvas: canvas, id: "map-photo-" + key };
        icons.set(key, photoIcon); return photoIcon;
        } catch (_) {
          if (picture) { pictures.delete(picture); failed.add(picture); }
          canvas.width = canvas.height = 48;
          key = String(count) + (isVideo ? "-video" : "");
          if (icons.has(key)) return icons.get(key);
        }
      }
      ctx.fillStyle = count === 1 ? "#dc3545" : "#2463eb";
      ctx.beginPath(); ctx.arc(24, 24, count === 1 ? 9 : 20, 0, Math.PI * 2); ctx.fill();
      ctx.strokeStyle = "white"; ctx.lineWidth = 2; ctx.stroke();
      if (count > 1) { ctx.fillStyle = "white"; ctx.font = "bold 13px sans-serif";
        ctx.textAlign = "center"; ctx.textBaseline = "middle"; ctx.fillText(String(count), 24, 24); }
      if (isVideo) {
        ctx.fillStyle="rgba(0,0,0,.78)"; ctx.beginPath(); ctx.roundRect(4,28,18,16,5); ctx.fill();
        ctx.fillStyle="white"; ctx.beginPath(); ctx.moveTo(11,31); ctx.lineTo(11,41); ctx.lineTo(17,36); ctx.closePath(); ctx.fill();
      }
      var image = { canvas: canvas, id: "map-count-" + key };
      icons.set(key, image); return image;
    }
    layer = new window.BMap.PointLayer({ enablePicked: true, icon: icon, iconSize: [40, 40], renderStage: "poi" });
    map.addLayer(layer);
    layer.addEventListener("click", function (event) {
      var properties = event && event.value && event.value.properties;
      if (selectable && properties && properties.__map_generation === generation) {
        var grouped = properties.__map_group != null ? groupedProperties.get(String(properties.__map_group)) : null;
        onSelect(grouped || properties);
      }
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
          var projected = features.map(function (f, index) {
            return { type: "Feature", geometry: { type: "Point", coordinates: points[index] },
              properties: Object.assign({}, f.properties, { __map_generation: token }) };
          });
          converted = { type: "FeatureCollection", features: mergeScreenCells(map, projected) };
          groupedProperties = new Map();
          converted.features.forEach(function (f, index) {
            if (!Array.isArray(f.properties.cell_ids)) return;
            var key=String(index), full=f.properties;
            groupedProperties.set(key,full);
            f.properties=Object.assign({},full,{__map_group:key}); delete f.properties.cell_ids;
          });
          loadPictures(converted.features);
          layer.setData(visibleData());
          selectable = true; pump();
          return true;
        });
    }
    function invalidate() { generation++; selectable = false; groupedProperties.clear(); queue = []; candidates = new Set(); candidateProperties = new Map(); failed = new Set(); converted = null; }
    function clear() {
      invalidate(); layer.clearData(); icons.clear(); pictures.clear();
      active.forEach(function (img) { img.onload = img.onerror = null; img.src = ""; }); active.clear();
    }
    function destroy() { clear(); if (map.destroy) map.destroy(); }
    return { map: map, setData: setData, invalidate: invalidate, clear: clear, destroy: destroy, bounds: function () { return candidateBounds(map); }, directBounds: function () { return directBounds(map); } };
  }
  window.AISEARCH_BAIDU_ENGINE = Object.freeze({ create: create, candidateBounds: candidateBounds });
})();
