/* Small renderer helpers for the memories view; state and authenticated requests belong to app.js. */
(function () {
  "use strict";
  function element(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = String(text);
    return node;
  }
  function card(item, onOpen, onViewAll, onSave) {
    var card = element("article", "memory-card card-tile");
    card.dataset.memoryKey = item.memory_type + "-" + item.year;
    var button = element("button", "memory-card__open");
    button.type = "button";
    button.setAttribute("aria-label", item.title + "，精选 " + item.selected_count + " 张");
    var image = element("img", "thumbnail");
    image.src = "/api/v1/assets/" + encodeURIComponent(item.cover_asset_id) + "/thumbnail?verify_original=0";
    image.alt = ""; image.loading = "lazy"; image.decoding = "async";
    button.appendChild(image);
    var copy = element("span", "memory-card__copy");
    copy.appendChild(element("strong", "", item.title));
    copy.appendChild(element("small", "", "精选 " + item.selected_count + " 张"));
    button.appendChild(copy);
    button.addEventListener("click", function () { onOpen(item); });
    card.appendChild(button);
    var actions = element("div", "memory-card__actions");
    var all = element("button", "", "查看全部照片"), save = element("button", "", "保存精选 " + item.selected_count + " 张");
    all.type = save.type = "button";
    all.addEventListener("click", function () { onViewAll(item, all); });
    save.addEventListener("click", function () { onSave(item, save); });
    actions.appendChild(all); actions.appendChild(save); card.appendChild(actions);
    return card;
  }
  function tile(asset, onOpen, options) {
    var card = element("article", "card-tile memory-asset");
    card.dataset.assetId = String(asset.asset_id);
    var button = element("button", "collection-asset-open memory-asset__open");
    if (window.AIPhotoInfo && window.AIPhotoInfo.wholeCard) window.AIPhotoInfo.wholeCard(card, button);
    button.type = "button";
    button.setAttribute("aria-label", "查看照片 " + asset.asset_id);
    var image = element("img", "thumbnail");
    if (options && options.cacheOnly) {
      var assetId = String(asset.asset_id);
      var expected = "/api/v1/storage/library-retention/assets/" + assetId + "/cached-thumbnail";
      if (/^[1-9][0-9]*$/.test(assetId) && asset.thumbnail_url === expected) image.src = expected;
    } else image.src = "/api/v1/assets/" + encodeURIComponent(asset.asset_id) + "/thumbnail?verify_original=0";
    image.alt = ""; image.loading = "lazy"; image.decoding = "async";
    image.addEventListener("error", function () { image.alt = "缩略图不可用"; });
    button.appendChild(window.AIPhotoInfo && window.AIPhotoInfo.thumbnailFrame ? window.AIPhotoInfo.thumbnailFrame(image, asset) : image);
    button.appendChild(element("span", "tile-label card-time", window.AIPhotoTime && asset.display_time && asset.display_time.value
      ? window.AIPhotoTime.format(asset.display_time.value, true) + (asset.display_time.source === "capture" ? "" : " · 推定") : "时间未知"));
    if (asset.card_place && window.PhotoTimeline) window.PhotoTimeline.appendPlace(button, asset);
    if (!(options && options.hideLocation) && window.PhotoTimeline)
      button.appendChild(window.PhotoTimeline.locationNode(asset, "location-label"));
    button.addEventListener("click", function () { onOpen(asset); });
    card.appendChild(button);
    if (!(options && options.noFavorites) && window.PhotoFavorites) card.appendChild(window.PhotoFavorites.button(asset.asset_id));
    return card;
  }
  // A temporary, on-demand view. Neither its assets nor its request share the
  // normal memory/event selection or persistence state.
  function themePanel(fold, content) {
    var request, path, valid, navigationFactory, controller = null, epoch = 0, rows = [];
    function clear() {
      epoch += 1;
      if (controller) controller.abort();
      controller = null; rows = []; content.replaceChildren();
    }
    function enabled() { return document.documentElement.getAttribute("data-tags-preview") === "1"; }
    function live() { return Boolean(request && enabled() && fold.open && valid && valid()); }
    function reset() { clear(); fold.open = false; fold.hidden = true; request = null; }
    function start(fn, url, isValid, makeNavigation) {
      reset(); request = fn; path = url; valid = isValid; navigationFactory = makeNavigation;
      fold.hidden = !enabled();
    }
    function openAsset(asset, button) {
      if (!live() || !window.AIPhotoInfo) return;
      var snapshot = rows, navigation = navigationFactory ? navigationFactory(function () { return snapshot; }, function () { return live() && rows === snapshot; }) : null;
      var viewer = window.AIPhotoInfo.open(String(asset.asset_id), {mediaType:asset.media_type || "photo", title:"主题回忆", alt:"主题回忆", navigation:navigation || undefined,
        onAssetChange:function (id, handle) { if (navigation) navigation.changed(id, handle); },
        onOpenFullDetails:function (id) { if (live() && rows === snapshot) return window.AIPhotoInfo.navigateToDetails(id, "home"); },
        returnFocus:function (id) {
          if (!live() || rows !== snapshot || !/^[1-9][0-9]*$/.test(String(id))) return null;
          return content.querySelector('[data-asset-id="' + String(id) + '"] button') || (String(id) === String(asset.asset_id) ? button : null);
        },
        onClose:function () { if (navigation && navigation.dispose) navigation.dispose(); }
      });
      if (navigation && navigation.bind) navigation.bind(viewer);
    }
    function assetTile(asset) {
      return tile(asset, function (item) {
        var card = content.querySelector('[data-asset-id="' + String(item.asset_id).replace(/[^0-9]/g, "") + '"]');
        openAsset(item, card && card.querySelector("button"));
      }, {cacheOnly:true, noFavorites:true, hideLocation:true});
    }
    function load() {
      clear(); if (!live()) return;
      var current = epoch, active = new AbortController(); controller = active;
      content.textContent = "正在读取主题…";
      request(path, {signal:active.signal}).then(function (response) {
        if (current !== epoch || active.signal.aborted || !live()) return;
        var body = response.body || {}, items = body.items || [];
        content.replaceChildren();
        if (body.event_id !== undefined) {
          content.appendChild(element("p", "hint", items.length ? "代表照片中的主题：" + items.map(function (item) { return item.name; }).join("、") : "暂无符合条件的事件主题。"));
          if (body.suggested_cover) {
            content.appendChild(element("p", "hint", "封面建议（仅供参考）"));
            rows = [body.suggested_cover]; var cover = element("div", "grid memories-assets"); cover.appendChild(assetTile(body.suggested_cover)); content.appendChild(cover);
          }
        } else {
          content.appendChild(element("p", "hint", "从有限的跨年照片样本中挑选，每年最多展示一张。"));
          if (!items.length) content.appendChild(element("p", "hint", "暂无符合条件的跨年主题。"));
          items.forEach(function (item) {
            var section = element("section", "memory-theme-group"); section.appendChild(element("h3", "", item.name));
            var grid = element("div", "grid memories-assets");
            (item.assets || []).forEach(function (asset) { rows.push(asset); grid.appendChild(assetTile(asset)); });
            section.appendChild(grid); content.appendChild(section);
          });
        }
      }).catch(function (error) {
        if (current === epoch && !active.signal.aborted && live()) content.textContent = "读取主题失败，请收起后重试。";
      }).finally(function () { if (controller === active) controller = null; });
    }
    fold.addEventListener("toggle", function () { if (fold.open) load(); else clear(); });
    window.addEventListener("photo-tags-changed", function () { if (request) { clear(); fold.open = false; } });
    if (window.MutationObserver) new MutationObserver(function () {
      if (!enabled()) { clear(); fold.open = false; fold.hidden = true; }
      else if (request && valid && valid()) fold.hidden = false;
    }).observe(document.documentElement, {attributes:true, attributeFilter:["data-tags-preview"]});
    return {start:start, reset:reset};
  }
  window.PhotoMemoriesUI = { card: card, tile: tile, element: element, themePanel:themePanel };
})();
