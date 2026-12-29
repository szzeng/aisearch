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
    image.src = "/api/v1/assets/" + encodeURIComponent(asset.asset_id) + "/thumbnail?verify_original=0";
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
    if (window.PhotoFavorites) card.appendChild(window.PhotoFavorites.button(asset.asset_id));
    return card;
  }
  window.PhotoMemoriesUI = { card: card, tile: tile, element: element };
})();
