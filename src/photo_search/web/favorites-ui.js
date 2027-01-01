/* Bounded, page-local favorite state and photo batch selection controls. */
(function () {
  "use strict";
  var API = "/api/v1";
  var roots = new WeakMap();
  var latestRevision = 0;
  var selectionRoots = new WeakMap();

  function csrfToken() {
    var match = document.cookie.match(/(?:^|;\s*)ps_csrf=([^;]+)/);
    return match ? decodeURIComponent(match[1]) : "";
  }
  function jsonRequest(url, options) {
    options = options || {};
    options.credentials = "same-origin";
    options.headers = Object.assign({ "Content-Type": "application/json" }, options.headers || {});
    return fetch(API + url, options).then(function (response) {
      return response.json().then(function (body) {
        if (!response.ok) { var error = new Error(body.message || body.detail || "请求失败"); error.status = response.status; throw error; }
        return body;
      });
    });
  }
  function starMarkup(favorited) {
    return '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false" class="favorite-star__icon"><use href="/web/assets/icons/sprite.svg#' + (favorited ? 'heart-filled' : 'heart') + '"></use></svg>';
  }
  function paint(button, value, busy) {
    button.favoriteState = value;
    button.dataset.favoriteReady = value === null ? "false" : "true";
    button.disabled = Boolean(busy) || (value === null && !button.favoritePendingFocusable);
    button.innerHTML = starMarkup(value === true);
    button.setAttribute("aria-pressed", value === true ? "true" : "false");
    button.setAttribute("aria-label", value === null ? "正在读取收藏状态" : value ? "取消收藏" : "收藏这张照片");
    button.title = value === true ? "取消收藏" : "收藏这张照片";
  }
  function paintReadFailure(button) {
    button.disabled = false;
    button.title = "收藏状态读取失败，点击重试";
    button.setAttribute("aria-label", button.title);
  }
  function favoriteButton(assetId, options) {
    var button = document.createElement("button");
    button.favoritePendingFocusable = Boolean(options && options.focusablePending);
    button.type = "button"; button.className = "favorite-star"; button.dataset.assetId = String(assetId);
    button.dataset.favoriteId = String(assetId); button.setAttribute("aria-pressed", "false");
    paint(button, null, false);
    button.addEventListener("click", function (event) {
      event.stopPropagation();
      if (button.favoriteState === null) {
        var current = roots.get(button.favoriteRoot);
        if (current) {
          current.failed.delete(button.dataset.favoriteId);
          readStates(current, [button]);
        }
        return;
      }
      if (button.favoriteBusy) return;
      var desired = !button.favoriteState, id = button.dataset.favoriteId;
      var state = roots.get(button.favoriteRoot);
      button.favoriteBusy = true; paint(button, button.favoriteState, true);
      jsonRequest("/assets/" + encodeURIComponent(id) + "/favorite", {
        method: desired ? "PUT" : "DELETE", headers: { "X-CSRF-Token": csrfToken() }, body: "{}"
      }).then(function (body) {
        var revision = Number(body.favorites_revision) || 0;
        latestRevision = Math.max(latestRevision, revision);
        if (state) {
          state.revisions.set(id, revision);
          state.values.set(id, { isFavorite: Boolean(body.is_favorite), revision: revision });
          state.buttons.forEach(function (other) { if (other.dataset.favoriteId === id && other.isConnected) paint(other, body.is_favorite, false); });
          if (typeof state.onChange === "function") state.onChange(body);
        } else paint(button, body.is_favorite, false);
      }).catch(function () {
        if (!state) { button.favoriteBusy = false; paint(button, null, false); return; }
        state.revisions.delete(id);
        state.values.delete(id);
        state.buttons.forEach(function (other) { if (other.dataset.favoriteId === id && other.isConnected) paint(other, null, false); });
        readStates(state, [button]).then(function () { if (typeof state.onError === "function") state.onError(id); });
      }).finally(function () { button.favoriteBusy = false; });
    });
    return button;
  }
  function readStates(state, buttons) {
    var unique = Array.from(new Set(buttons.filter(function (button) { return button.isConnected; }).map(function (button) { return button.dataset.favoriteId; })));
    if (!unique.length) return Promise.resolve();
    var pending = unique.filter(function (id) {
      return !state.revisions.has(id) && !state.inFlight.has(id) && !state.failed.has(id);
    });
    var chunks = [];
    while (pending.length) chunks.push(pending.splice(0, 100));
    return Promise.all(chunks.map(function (ids) {
      var requestEpoch = state.epoch;
      var revisionAtStart = latestRevision;
      var stale = false;
      ids.forEach(function (id) { state.inFlight.add(id); });
      return jsonRequest("/favorites/states?" + ids.map(function (id) { return "asset_ids=" + encodeURIComponent(id); }).join("&"))
        .then(function (body) {
          var revision = Number(body.favorites_revision) || 0;
          if (requestEpoch !== state.epoch) return;
          if (revision < latestRevision) {
            if (latestRevision === revisionAtStart) throw new Error("stale favorite state");
            stale = true; return;
          }
          latestRevision = Math.max(latestRevision, revision);
          var favorites = new Set((body.favorite_asset_ids || []).map(String));
          var visibleIds = new Set(Array.from(state.buttons).filter(function (button) {
            return button.isConnected && state.root.contains(button);
          }).map(function (button) { return button.dataset.favoriteId; }));
          ids.forEach(function (id) {
            if (!visibleIds.has(id)) return;
            var isFavorite = favorites.has(id);
            state.revisions.set(id, revision);
            state.values.set(id, { isFavorite: isFavorite, revision: revision });
            state.buttons.forEach(function (button) {
              if (button.isConnected && button.dataset.favoriteId === id) paint(button, isFavorite, false);
            });
          });
        }).catch(function () {
          if (requestEpoch !== state.epoch) return;
          var failedIds = new Set(ids);
          state.buttons.forEach(function (button) {
            var id = button.dataset.favoriteId;
            if (!failedIds.has(id) || state.revisions.has(id) || !button.isConnected || !state.root.contains(button)) return;
            state.failed.add(id);
            paintReadFailure(button);
          });
        }).finally(function () {
          ids.forEach(function (id) { state.inFlight.delete(id); });
          if (stale || requestEpoch !== state.epoch) schedule(state);
        });
    }));
  }
  function mount(root, onChange, onError, known) {
    if (!root) return;
    var state = roots.get(root);
    if (!state) {
      state = { root: root, buttons: new Set(), revisions: new Map(), values: new Map(), inFlight: new Set(), failed: new Set(), epoch: 0, onChange: onChange, onError: onError, queued: false };
      roots.set(root, state);
      var observer = new MutationObserver(function () { schedule(state); });
      observer.observe(root, { childList: true, subtree: true }); state.observer = observer;
    }
    state.onChange = onChange || state.onChange; state.onError = onError || state.onError;
    Array.from(state.buttons).forEach(function (button) {
      if (!button.isConnected || !root.contains(button)) state.buttons.delete(button);
    });
    var fresh = Array.from(root.querySelectorAll(".favorite-star"));
    fresh.forEach(function (button) {
      button.favoriteRoot = root;
      if (!state.buttons.has(button)) {
        state.buttons.add(button);
        var cached = state.values.get(button.dataset.favoriteId);
        if (cached) paint(button, cached.isFavorite, false); else paint(button, null, false);
        if (state.failed.has(button.dataset.favoriteId)) paintReadFailure(button);
      }
    });
    if (known && Array.isArray(known.ids)) {
      known.ids.forEach(function (rawId) {
        var id = String(rawId), revision = Number(known.revision) || 0;
        state.failed.delete(id);
        state.revisions.set(id, revision);
        state.values.set(id, { isFavorite: Boolean(known.isFavorite), revision: revision });
        state.buttons.forEach(function (button) {
          if (button.isConnected && button.dataset.favoriteId === id) paint(button, Boolean(known.isFavorite), false);
        });
      });
    }
    var activeIds = new Set(fresh.filter(function (button) { return button.isConnected; }).map(function (button) { return button.dataset.favoriteId; }));
    state.failed.forEach(function (id) { if (!activeIds.has(id)) state.failed.delete(id); });
    state.revisions.forEach(function (_revision, id) {
      if (!activeIds.has(id)) {
        state.revisions.delete(id);
        state.values.delete(id);
      }
    });
    readStates(state, fresh);
  }
  function schedule(state) {
    if (state.queued) return;
    state.queued = true;
    Promise.resolve().then(function () { state.queued = false; mount(state.root, state.onChange, state.onError); });
  }
  function invalidate(root) {
    var state = root && roots.get(root);
    if (!state) return;
    state.epoch += 1; state.revisions.clear(); state.values.clear(); state.failed.clear();
    Array.from(state.buttons).forEach(function (button) { if (button.isConnected) paint(button, null, false); });
    mount(root, state.onChange, state.onError);
  }
  function applyChange(root, result) {
    if (!root || !result || result.asset_id == null || typeof result.is_favorite !== "boolean") return;
    var mounted = new Set(), direct = roots.get(root);
    if (direct) mounted.add(direct);
    if (root.querySelectorAll) Array.from(root.querySelectorAll(".favorite-star")).forEach(function (button) {
      var state = roots.get(button.favoriteRoot);
      if (state) mounted.add(state);
    });
    var revision = Number(result.favorites_revision) || 0, id = String(result.asset_id), priorRevision = latestRevision;
    latestRevision = Math.max(latestRevision, revision);
    mounted.forEach(function (state) {
      var visible = Array.from(state.buttons).some(function (button) { return button.isConnected && button.dataset.favoriteId === id; });
      if (!visible) return;
      if (revision < priorRevision || revision < (state.revisions.get(id) || 0)) { invalidate(state.root); return; }
      state.epoch += 1;
      state.failed.delete(id);
      state.revisions.set(id, revision);
      state.values.set(id, {isFavorite:result.is_favorite, revision:revision});
      state.buttons.forEach(function (button) {
        if (button.isConnected && button.dataset.favoriteId === id) paint(button, result.is_favorite, false);
      });
      schedule(state);
    });
  }
  function createBatchSelection(root, controls, onSuccess, options) {
    var selectionEpoch = 0;
    var state = { root: root, controls: controls, ids: new Set(), anchor: null, active: false, busy: false, observer: null, message: "" };
    selectionRoots.set(root, state);
    var tagButton = null;
    if (window.PhotoTags) {
      tagButton = document.createElement("button");
      tagButton.type = "button";
      tagButton.textContent = "编辑标签";
      tagButton.title = "每次可为 1 至 100 项编辑一个标签";
      controls.toolbar.appendChild(tagButton);
      tagButton.addEventListener("click", function () {
        if (!state.active || state.busy || !state.ids.size) return;
        if (state.ids.size > 100) {
          state.message = "一次最多编辑 100 项的标签，已保留全部选择。请减少选择后再试。";
          sync();
          return;
        }
        var epoch = selectionEpoch, ids = Array.from(state.ids);
        window.PhotoTags.edit(ids.map(Number), {
          libraryId: options && options.tagLibraryId ? options.tagLibraryId() : undefined,
          isCurrent: function () {
            return epoch === selectionEpoch && state.active && !state.busy && !root.hidden &&
              root.isConnected !== false && state.ids.size === ids.length && ids.every(function (id) {
                return state.ids.has(id);
              });
          }
        });
      });
    }
    var exportButton = null;
    if (window.PhotoExport) {
      exportButton = document.createElement("button"); exportButton.type = "button";
      exportButton.textContent = "导出原文件"; exportButton.disabled = true;
      controls.toolbar.appendChild(exportButton);
      exportButton.addEventListener("click", function () { if (state.ids.size) window.PhotoExport.open(Array.from(state.ids, Number)); });
      var resumeButton = document.createElement("button"); resumeButton.type = "button";
      resumeButton.textContent = "恢复未完成导出"; resumeButton.hidden = true;
      controls.toggle.parentNode.appendChild(resumeButton);
      resumeButton.addEventListener("click", window.PhotoExport.resume);
      window.PhotoExport.onAvailability(function (available) { resumeButton.hidden = !available; });
    }
    function invalidateSelectionRoots() {
      (options && options.invalidateRoots || [root]).forEach(invalidate);
    }
    function currentItems() {
      if (options && options.currentItems) return options.currentItems();
      return Array.from(root.children || []).flatMap(function (item) {
        if (item.classList && typeof item.classList.contains === "function" && item.classList.contains("photo-window-page")) {
          var list = item.querySelector(".photo-window-items"); return Array.from(list ? list.children : item.children || []);
        }
        return [item];
      }).filter(function (item) { return item.dataset && item.dataset.assetId; });
    }
    function sync() {
      var items = currentItems();
      items.forEach(function (item) {
        var id = String(item.dataset.assetId), box = item.querySelector(".photo-select-checkbox");
        if (!box) {
          box = document.createElement("input"); box.type = "checkbox"; box.className = "photo-select-checkbox";
          box.setAttribute("aria-label", "选择照片 " + id);
          var isTimelineItem = item.classList && typeof item.classList.contains === "function" && item.classList.contains("photo-timeline__item");
          var thumbnailContainer = isTimelineItem ? null : item.querySelector(".thumbnail-container");
          (thumbnailContainer || item).appendChild(box);
          box.addEventListener("click", function (event) {
            if (event.shiftKey) { event.preventDefault(); toggle(id, true); }
          });
          box.addEventListener("change", function () { if (!state.busy) toggle(id, false, box.checked); });
        }
        box.hidden = !state.active; box.checked = state.ids.has(id); box.disabled = !state.active || state.busy;
        item.dataset.selected = String(state.ids.has(id));
      });
      root.classList.toggle("photo-selecting", state.active);
      controls.toggle.setAttribute("aria-pressed", String(state.active));
      controls.toggle.textContent = state.active ? "完成选择" : "选择照片";
      controls.toolbar.hidden = !state.active;
      var scope = "当前 " + items.length + " 项";
      controls.all.textContent = "全选" + scope;
      controls.invert.textContent = "反选" + scope;
      controls.all.title = controls.invert.title = "仅作用于当前列表中的卡片，列表外的已选项保持不变。";
      controls.toggle.title = state.active ? "完成选择会清空已选项" : "选择照片或视频";
      var hint = state.ids.size && options && options.selectionHint ? options.selectionHint() : "";
      controls.count.textContent = state.message || ("已选 " + state.ids.size + " / 500 项" + (hint ? " · " + hint : ""));
      [controls.all, controls.invert, controls.clear, controls.add, controls.remove].forEach(function (button) {
        button.disabled = state.busy || ((button === controls.add || button === controls.remove) && state.ids.size === 0);
      });
      controls.toggle.disabled = state.busy;
      if (tagButton) tagButton.disabled = state.busy || !state.ids.size;
      if (exportButton) exportButton.disabled = state.busy || state.ids.size === 0;
      if (options && typeof options.onSelectionChange === "function") options.onSelectionChange(state.ids.size);
    }
    function toggle(id, shift, explicit) {
      if (!state.active || state.busy) return;
      state.message = "";
      id = String(id);
      var items = currentItems(), index = items.findIndex(function (item) { return String(item.dataset.assetId) === id; });
      if (shift && state.anchor !== null && index >= 0) {
        var anchorIndex = items.findIndex(function (item) { return String(item.dataset.assetId) === state.anchor; });
        if (anchorIndex >= 0) {
          var range = items.slice(Math.min(index, anchorIndex), Math.max(index, anchorIndex) + 1).map(function (item) { return String(item.dataset.assetId); });
          var additions = range.filter(function (assetId) { return !state.ids.has(assetId); });
          if (state.ids.size + additions.length > 500) { state.message = "这次选择会超过 500 项，已有选择未更改。"; sync(); return; }
          additions.forEach(function (assetId) { state.ids.add(assetId); });
        } else if (!state.ids.has(id)) {
          if (state.ids.size >= 500) { state.message = "一次最多选择 500 项，已有选择未更改。"; sync(); return; }
          state.ids.add(id);
        }
      } else {
        var want = typeof explicit === "boolean" ? explicit : !state.ids.has(id);
        if (want && !state.ids.has(id) && state.ids.size >= 500) { state.message = "一次最多选择 500 项，已有选择未更改。"; sync(); return; }
        if (want) state.ids.add(id); else state.ids.delete(id);
      }
      state.anchor = id; sync();
    }
    root.addEventListener("click", function (event) {
      if (!state.active) return;
      if (event.target.closest && event.target.closest(".favorite-star, .photo-select-checkbox")) return;
      var item = event.target.closest ? event.target.closest("[data-asset-id]") : null;
      if (!item || !root.contains(item)) return;
      var timelineItem = item.closest && item.closest(".photo-timeline__item");
      if (timelineItem) {
        if (event.target.closest && event.target.closest("button:not(.photo-timeline__card)")) return;
        event.preventDefault(); event.stopPropagation(); event.stopImmediatePropagation();
        toggle(timelineItem.dataset.assetId, event.shiftKey); return;
      }
      while (item.parentNode && item.parentNode !== root &&
          !(item.parentNode.classList && typeof item.parentNode.classList.contains === "function" && (item.parentNode.classList.contains("photo-window-page") ||
            item.parentNode.classList.contains("photo-window-items")))) item = item.parentNode;
      if (event.target.closest && event.target.closest("button:not(.thumb-frame)")) return;
      event.preventDefault(); event.stopPropagation(); event.stopImmediatePropagation();
      toggle(item.dataset.assetId, event.shiftKey);
    }, true);
    controls.toggle.addEventListener("click", function () {
      if (state.busy) return;
      selectionEpoch += 1;
      state.active = !state.active;
      state.message = "";
      if (!state.active) { state.ids.clear(); state.anchor = null; }
      sync();
    });
    controls.all.addEventListener("click", function () {
      state.message = "";
      var ids = currentItems().map(function (item) { return String(item.dataset.assetId); });
      var additions = ids.filter(function (id) { return !state.ids.has(id); });
      if (state.ids.size + additions.length > 500) { state.message = "全选当前项会超过 500 项，已有选择未更改。"; sync(); return; }
      additions.forEach(function (id) { state.ids.add(id); }); sync();
    });
    controls.invert.addEventListener("click", function () {
      state.message = "";
      var ids = currentItems().map(function (item) { return String(item.dataset.assetId); });
      var next = new Set(state.ids); ids.forEach(function (id) { if (next.has(id)) next.delete(id); else next.add(id); });
      if (next.size > 500) { state.message = "反选当前项会超过 500 项，已有选择未更改。"; sync(); return; }
      state.ids = next; sync();
    });
    controls.clear.addEventListener("click", function () { state.ids.clear(); state.anchor = null; state.message = ""; sync(); });
    function submit(target) {
      if (state.busy || !state.ids.size) return;
      var ids = Array.from(state.ids, Number);
      state.busy = true; sync();
      jsonRequest("/favorites/batch", { method: "POST", headers: { "X-CSRF-Token": csrfToken() }, body: JSON.stringify({ asset_ids: ids, is_favorite: target }) })
        .then(function (body) {
          latestRevision = Math.max(latestRevision, Number(body.favorites_revision) || 0);
          state.ids.clear(); state.anchor = null;
          state.message = (body.is_favorite ? "已加入收藏 " : "已取消收藏 ") + body.changed + " 项，" + body.unchanged + " 项已是目标状态。";
          if (typeof onSuccess === "function") onSuccess(body);
          invalidateSelectionRoots();
        }).catch(function (error) {
          state.message = "批量操作失败，选择已保留，可重试：" + error.message;
          invalidateSelectionRoots();
        }).finally(function () { state.busy = false; sync(); });
    }
    controls.add.addEventListener("click", function () { submit(true); });
    controls.remove.addEventListener("click", function () { submit(false); });
    root.ownerDocument.addEventListener("keydown", function (event) {
      if (!state.active || state.busy || event.key !== "Escape" || root.ownerDocument.querySelector("dialog[open]")) return;
      state.active = false; state.ids.clear(); state.anchor = null; sync();
    });
    var observer = new MutationObserver(function () { sync(); });
    (options && options.observeElements || [root]).forEach(function (node) {
      observer.observe(node, { childList: true, subtree: Boolean(options && options.subtree) });
    });
    state.observer = observer;
    sync();
    return {
      reset: function () { selectionEpoch += 1; state.ids.clear(); state.anchor = null; state.active = false; state.message = ""; sync(); },
      snapshot: function () { return state.active && !state.busy ? Array.from(state.ids) : null; },
      prepareRestore: function (ids, currentAtSave) {
        var epoch = selectionEpoch;
        return function (sameRange) {
          if (epoch !== selectionEpoch || state.busy || state.active || !Array.isArray(ids)) return;
          selectionEpoch += 1;
          state.active = true;
          if (currentAtSave && sameRange && ids.length <= 500 && ids.every(function (id) {
            return typeof id === "string" && Number.isSafeInteger(Number(id)) && Number(id) > 0 && String(Number(id)) === id;
          })) state.ids = new Set(ids);
          else if (ids.length) state.message = "照片范围已变化，未恢复之前的选择。";
          sync();
        };
      },
      submit: submit,
      get selected() { return new Set(state.ids); }
    };
  }
  window.PhotoFavorites = { button: favoriteButton, mount: mount, invalidate: invalidate, applyChange: applyChange };
  window.PhotoBatchSelect = { create: createBatchSelection };
})();
