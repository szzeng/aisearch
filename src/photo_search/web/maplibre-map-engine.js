/* MapLibre adapter: bounded GeoJSON layers and native photo clustering. */
(function () {
  "use strict";
  function wrap(x) { return ((x + 180) % 360 + 360) % 360 - 180; }
  function create(container, options) {
    var map = new window.maplibregl.Map({container: container, center: options.center, zoom: options.zoom,
      maxZoom: 19, style: window.AISEARCH_MAP_CONFIG.buildStyle(options.key, options.layer)});
    var generation = 0, destroyed = false, selectable = false, mode = null, active = new Set(), queue = [], images = new Set(), badges = new Set(), failed = new Set(), iconTimer = null, filterKey = "[]";
    map.addControl(new window.maplibregl.NavigationControl());
    function updateIconFilter() {
      if (destroyed || !map.getLayer("photo-image")) return;
      var ids=Array.from(images).map(function (id) { return id.slice("map-photo-".length); }).sort();
      var nextKey=JSON.stringify(ids); if (nextKey === filterKey) return; filterKey=nextKey;
      map.setFilter("photo-image",["in",["to-string",["get","cover_asset_id"]],["literal",ids]]);
    }
    function scheduleIconFilter() {
      if (iconTimer !== null) return;
      iconTimer=window.setTimeout(function () { iconTimer=null; updateIconFilter(); },250);
    }
    function clearImages() {
      if (iconTimer !== null) { window.clearTimeout(iconTimer); iconTimer=null; }
      if (!destroyed && map.getLayer("photo-image") && filterKey !== "[]") map.setFilter("photo-image",["in",["to-string",["get","cover_asset_id"]],["literal",[]]]);
      filterKey="[]";
      queue = []; failed.clear(); active.forEach(function (img) { img.onload = img.onerror = null; img.src = ""; }); active.clear();
      images.forEach(function (id) { if (map.hasImage(id)) map.removeImage(id); }); images.clear();
    }
    function pump(token) {
      while (!destroyed && token === generation && active.size < 4 && queue.length && images.size + active.size < 128) {
        (function (asset) {
          var img = new Image(); img.__asset=asset; active.add(img);
          function finish(ok) {
            active.delete(img); img.onload = img.onerror = null;
            if (!ok && token === generation) failed.add(asset);
            if (ok && !destroyed && token === generation) {
              var c = document.createElement("canvas"), ctx = c.getContext("2d"); c.width = c.height = 48;
              var side = Math.min(img.naturalWidth, img.naturalHeight);
              if (side) {
                ctx.save(); ctx.beginPath(); ctx.roundRect(2,2,44,44,7); ctx.clip();
                ctx.drawImage(img, (img.naturalWidth-side)/2, (img.naturalHeight-side)/2, side, side, 2, 2, 44, 44);
                ctx.restore(); ctx.beginPath(); ctx.roundRect(2,2,44,44,7); ctx.strokeStyle="white"; ctx.lineWidth=2; ctx.stroke();
                var id = "map-photo-" + asset;
                try { if (!map.hasImage(id)) map.addImage(id, ctx.getImageData(0, 0, 48, 48)); images.add(id); scheduleIconFilter(); } catch (_) {}
              }
            }
            pump(token);
          }
          img.onload = function () { finish(true); }; img.onerror = function () { finish(false); };
          img.src = "/api/v1/assets/" + encodeURIComponent(asset) + "/thumbnail?verify_original=0";
        })(queue.shift());
      }
    }
    map.on("styleimagemissing", function (event) {
      var id=event && event.id, match=typeof id === "string" && /^map-count-([2-9][0-9]*|1[0-9]+)$/.exec(id);
      if (id === "map-video-icon") {
        var videoCanvas=document.createElement("canvas"), videoCtx=videoCanvas.getContext("2d");
        videoCanvas.width=videoCanvas.height=20;
        videoCtx.fillStyle="rgba(0,0,0,.78)"; videoCtx.beginPath(); videoCtx.roundRect(1,1,18,18,5); videoCtx.fill();
        videoCtx.fillStyle="#fff"; videoCtx.beginPath(); videoCtx.moveTo(8,5); videoCtx.lineTo(8,15); videoCtx.lineTo(15,10); videoCtx.closePath(); videoCtx.fill();
        try { map.addImage(id,videoCtx.getImageData(0,0,20,20)); } catch (_) {}
        return;
      }
      if (!match || badges.has(id) || badges.size >= 1000) return;
      var c=document.createElement("canvas"), ctx=c.getContext("2d"); c.width=Math.max(20,match[1].length*8+10); c.height=20;
      ctx.fillStyle="#2463eb"; ctx.beginPath(); ctx.roundRect(0,0,c.width,20,9); ctx.fill();
      ctx.fillStyle="#fff"; ctx.font="bold 12px sans-serif"; ctx.textAlign="center"; ctx.textBaseline="middle";
      ctx.fillText(match[1],c.width/2,10,c.width-4);
      try { map.addImage(id,ctx.getImageData(0,0,c.width,20)); badges.add(id); } catch (_) {}
    });
    function removeSource() {
      ["photo-count", "photo-video", "photo-image", "photo-circle"].forEach(function (id) { if (map.getLayer(id)) map.removeLayer(id); });
      if (map.getSource("photos")) map.removeSource("photos");
    }
    function setData(data) {
      var token = ++generation, features = data.features || [], cluster = data.mode === "photos";
      if (features.length > 5000 || (!cluster && features.length > 1000)) return Promise.reject(new Error("地图点超出上限"));
      selectable = false;
      removeSource(); clearImages();
      badges.forEach(function (id) { if (map.hasImage(id)) map.removeImage(id); }); badges.clear();
      mode = cluster;

      var source = map.getSource("photos");
      if (source) source.setData(data);
      else {
        map.addSource("photos", {type:"geojson", data:data, cluster:cluster, maxzoom:20, clusterRadius:40, clusterMaxZoom:19,
          clusterProperties:{cover_asset_id:["min",["get","cover_asset_id"]],
            cover_video_asset_id:["min",["coalesce",["get","cover_video_asset_id"],9007199254740991]]}});
        map.addLayer({id:"photo-circle",type:"circle",source:"photos",paint:{"circle-radius":20,"circle-color":"#2463eb","circle-stroke-color":"#fff","circle-stroke-width":2}});
        map.addLayer({id:"photo-image",type:"symbol",source:"photos",
          filter:["in",["to-string",["get","cover_asset_id"]],["literal",[]]],
          layout:{"icon-image":["concat","map-photo-",["to-string",["get","cover_asset_id"]]],"icon-allow-overlap":true,"icon-size":40/48}});
        map.addLayer({id:"photo-video",type:"symbol",source:"photos",
          filter:["==",["to-number",["get","cover_video_asset_id"]],["to-number",["get","cover_asset_id"]]],
          layout:{"icon-image":"map-video-icon","icon-allow-overlap":true,"icon-ignore-placement":true,"icon-size":0.9,"icon-offset":[-15,15]}});
        map.addLayer({id:"photo-count",type:"symbol",source:"photos",
          filter:[">",["coalesce",["get","point_count"],["get","asset_count"],1],1],
          layout:{"icon-image":["concat","map-count-",["to-string",["coalesce",["get","point_count"],["get","asset_count"],1]]],
            "icon-allow-overlap":true,"icon-ignore-placement":true,"icon-offset":[15,-15]}});
      }
      var ids = new Set(); features.forEach(function (f) { var id = (f.properties || {}).cover_asset_id; if (id != null) ids.add(String(id)); });
      queue = Array.from(ids).slice(0,128); selectable = true; pump(token); return Promise.resolve(true);
    }
    // Prioritize icons actually rendered in this viewport, including native
    // cluster representatives. Keep the image atlas bounded to 128 entries.
    map.on("idle", function () {
      if (!selectable || destroyed || !map.getLayer("photo-circle")) return;
      var visible=map.queryRenderedFeatures({layers:["photo-circle"]}), desired=[];
      var seen=new Set();
      visible.forEach(function (feature) {
        var asset=(feature.properties || {}).cover_asset_id;
        if (asset != null && !seen.has(String(asset)) && desired.length < 128) { seen.add(String(asset)); desired.push(String(asset)); }
      });
      if (!desired.length) return;
      images.forEach(function (id) {
        if (!seen.has(id.slice("map-photo-".length))) { if (map.hasImage(id)) map.removeImage(id); images.delete(id); }
      });
      active.forEach(function (img) {
        if (!seen.has(img.__asset)) { img.onload=img.onerror=null; img.src=""; active.delete(img); }
      });
      scheduleIconFilter();
      var running=new Set(Array.from(active).map(function (img) { return img.__asset; }));
      queue=desired.filter(function (asset) { return !images.has("map-photo-"+asset) && !running.has(asset) && !failed.has(asset); });
      pump(generation);
    });
    map.on("click", function (event) {
      if (!selectable || !map.getLayer("photo-circle")) return;
      var hitLayers = ["photo-count", "photo-video", "photo-image", "photo-circle"].filter(function (id) { return Boolean(map.getLayer(id)); });
      var f = map.queryRenderedFeatures(event.point,{layers:hitLayers})[0]; if (!f) return;
      var p = f.properties || {};
      if (p.cluster) options.onCluster(p.cluster_id, f.geometry.coordinates, p.point_count);
      else options.onSelect(p);
    });
    function bounds() {
      var b = map.getBounds(), west = b.getWest(), east = b.getEast();
      var south = Math.max(-90,b.getSouth()), north = Math.min(90,b.getNorth());
      return east - west >= 360 ? {west:-180,south:south,east:180,north:north} :
        {west:wrap(west),south:south,east:wrap(east),north:north};
    }
    function invalidate() { generation++; selectable = false; clearImages(); }
    function destroy() { invalidate(); destroyed = true; badges.clear(); map.remove(); }
    return {map:map, setData:setData, invalidate:invalidate, clear:invalidate, destroy:destroy, bounds:bounds,
      clusterLeaves:function (id, limit, offset) { return map.getSource("photos").getClusterLeaves(id,limit,offset); }};
  }
  window.AISEARCH_MAPLIBRE_ENGINE = Object.freeze({create:create});
})();
