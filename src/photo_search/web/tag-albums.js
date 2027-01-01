/* All album reads use a server-bound snapshot. Edits invalidate the affected scope. */
(function () {
  "use strict";
  if (document.documentElement.dataset.tagsPreview !== "1") return;

  const el = id => document.getElementById("themes-" + id);
  let config, timeline, selection, library, timer, controller, progressController;
  let items = [], pinned = [], cursor, query = "", loaded = false, selected, origin, scroll = 0;
  let viewerSession = null;
  let recognitionController, recognitionTimer, recognitionEpoch = 0, recognitionBusy = false, wasRunning = false;
  const expanded = new Set();

  function node(tag, className, text) {
    const result = document.createElement(tag);
    if (className) result.className = className;
    if (text != null) result.textContent = text;
    return result;
  }

  async function api(params, owner) {
    const response = await fetch("/api/v1/tags?" + new URLSearchParams(params), {
      credentials: "same-origin", cache: "no-store", signal: owner.signal
    });
    const body = await response.json();
    if (owner.signal.aborted || !config.isActive()) return null;
    if (!response.ok) throw new Error(body.message || "暂时无法读取主题");
    if (library && library !== body.library_id) throw new Error("图库已切换，请重新打开主题");
    library = body.library_id;
    return body;
  }

  function stopRecognition() {
    recognitionEpoch++;
    clearTimeout(recognitionTimer);
    if (recognitionController) recognitionController.abort();
    recognitionController = null;
    el("recognition-status").textContent = "";
    el("recognition-actions").replaceChildren();
  }

  function cancel() {
    stopRecognition();
    clearTimeout(timer);
    if (controller) controller.abort();
    if (progressController) progressController.abort();
  }

  function disposeDetail() {
    if (viewerSession) viewerSession.navigation.dispose();
    viewerSession = null;
    if (timeline) timeline.dispose();
    timeline = null;
    if (selection) selection.reset();
    el("timeline").replaceChildren();
  }

  async function progress() {
    if (progressController) progressController.abort();
    if (!el("progress").open || el("directory").hidden) { stopRecognition(); return; }
    recognition();
    const owner = progressController = new AbortController();
    el("progress-detail").textContent = "正在统计覆盖情况…";
    try {
      const body = await api({progress_only: true}, owner);
      if (!body) return;
      const p = body.progress;
      el("progress-detail").textContent = [
        "至少完成一个主题的照片 " + p.covered + " / " + p.confirmed,
        "未索引 " + (p.total - p.confirmed), "增量等待 " + p.waiting, "增量失败 " + p.failed,
        "上次任务缺少向量 " + p.run_missing, "上次任务失败 " + p.run_failed
      ].join(" · ");
    } catch (error) {
      if (!owner.signal.aborted) el("progress-detail").textContent = error.message;
    }
  }

  const recognitionActions = [
    ["start", "首次整理"], ["rebuild", "重新整理"], ["pause", "暂停整理"],
    ["resume", "继续整理"], ["retry", "重试整理"], ["cancel", "取消整理"],
    ["enable", "开启自动补标"], ["disable", "关闭自动补标"],
    ["pause_incremental", "暂停自动补标"], ["resume_incremental", "继续自动补标"],
    ["retry_incremental", "重试自动补标"]
  ];
  const runStates = {READY:"等待整理", RUNNING:"整理中", RETRY:"等待重试", BLOCKED:"整理受阻",
    PAUSED:"整理已暂停", CANCELLED:"整理已取消", PUBLISHED:"整理已完成", FAILED:"整理失败"};

  function recognitionVisible(epoch) {
    return epoch === recognitionEpoch && config.isActive() && el("progress").open && !el("directory").hidden;
  }

  function recognitionMessage(error) {
    return error && error.message || "暂时无法读取自动识别状态，请重新展开重试。";
  }

  function progressSummary(status, run) {
    const stage = status.indexed ? (runStates[run.state] || "尚未识别") + " · 已处理 " + run.processed + " 项" :
      "尚未建立可用的千问索引";
    el("progress-summary").textContent = stage + " · " +
      (status.enabled ? (status.paused ? "增量已暂停" : "增量已开启") : "增量未开启") + " · 查看覆盖与管理自动识别";
  }

  async function recognition() {
    if (!config.request || !library || !el("progress").open || el("directory").hidden) return;
    if (recognitionController) recognitionController.abort();
    clearTimeout(recognitionTimer);
    const epoch = ++recognitionEpoch;
    const owner = recognitionController = new AbortController();
    try {
      const response = await config.request("/tags/recognition", {signal:owner.signal});
      if (!recognitionVisible(epoch) || owner.signal.aborted) return;
      const body = response.body;
      if (!body || body.library_id !== library) throw new Error("图库已切换，请重新打开主题。");
      const run = body.run;
      if (run) progressSummary(body, run);
      const info = [body.enabled ? (body.paused ? "自动补标已暂停" : "自动补标已开启") : "自动补标未开启",
        body.indexed ? "已有可用索引" : "没有可用索引", "可用规则 " + body.approved_count + " 项",
        "已发布主题 " + body.published_count + " 项"];
      if (run) info.push((runStates[run.state] || run.state) + " · 阶段 " + ({PREPARE:"准备", SCAN:"识别", VERIFY:"校验"}[run.phase] || run.phase) +
        " · 已处理 " + run.processed + " 项 · 缺少向量 " + run.missing + " 项 · 失败 " + run.failed +
        " 项 · 本次规则 " + run.rule_count + " 项");
      if (body.reason) info.push(body.reason);
      el("recognition-status").textContent = info.join("；");
      const available = new Set(body.actions || []);
      const manual = ["start", "rebuild", "pause", "resume", "retry", "cancel"];
      const manualAllowed = manual.filter(action => available.has(action) &&
        !(action === "rebuild" && !body.published_count && available.has("start")));
      const shown = new Set(manualAllowed.length ? manualAllowed : [body.published_count ? "rebuild" : "start"]);
      if (body.enabled) {
        shown.add("disable");
        for (const action of ["pause_incremental", "resume_incremental", "retry_incremental"]) {
          if (available.has(action)) shown.add(action);
        }
      } else shown.add("enable");
      const buttons = recognitionActions.filter(([action]) => shown.has(action)).map(([action, label]) => {
        const button = node("button", "", action === "start" && body.published_count ? "补充整理" : label);
        button.type = "button";
        button.disabled = recognitionBusy || !available.has(action);
        if (button.disabled) button.title = body.reason || "当前状态不可执行此操作";
        button.addEventListener("click", () => controlRecognition(action, body, epoch));
        return button;
      });
      const actions = el("recognition-actions");
      const focused = Array.from(actions.children).find(button => button === document.activeElement);
      actions.replaceChildren(...buttons);
      if (focused) {
        const next = buttons.find(button => button.textContent === focused.textContent && !button.disabled);
        (next || el("progress-summary")).focus({preventScroll:true});
      }
      const running = Boolean(run && ["READY", "RUNNING", "RETRY"].includes(run.state));
      if (wasRunning && !running) {
        wasRunning = false;
        await load(false);
        return;
      }
      wasRunning = running;
      if (running) {
        recognitionTimer = setTimeout(() => { if (recognitionVisible(epoch)) recognition(); }, 10000);
      }
    } catch (error) {
      if (recognitionVisible(epoch) && !owner.signal.aborted) {
        el("recognition-status").textContent = recognitionMessage(error);
        const retry = node("button", "", "重新读取状态");
        retry.type = "button";
        retry.addEventListener("click", recognition);
        el("recognition-actions").replaceChildren(retry);
      }
    }
  }

  async function controlRecognition(action, body, epoch) {
    if (recognitionBusy || !recognitionVisible(epoch) || !(body.actions || []).includes(action)) return;
    const confirmations = {start:body.published_count ? "确认整理本图库中新增或有变化的识别规则？" :
      "确认首次整理本图库中已有可用索引的照片？", rebuild:"确认重新整理？已有人工标签和已发布结果会保留。",
      enable:"确认开启日常自动补标？"};
    if (confirmations[action] && !window.confirm(confirmations[action])) return;
    recognitionBusy = true;
    for (const button of el("recognition-actions").children) button.disabled = true;
    clearTimeout(recognitionTimer);
    const payload = {library_id:body.library_id, revision:body.revision,
      request_id:window.crypto && window.crypto.randomUUID ? window.crypto.randomUUID() :
        Date.now().toString(36) + "-" + Math.random().toString(36).slice(2), action};
    if (["pause", "resume", "retry", "cancel"].includes(action)) {
      if (!body.run || !body.run.batch_id) { recognitionBusy = false; return recognition(); }
      payload.batch_id = body.run.batch_id;
    }
    await sendRecognition(payload, epoch);
  }

  async function sendRecognition(payload, epoch) {
    try {
      await config.request("/tags/recognition", {method:"POST", body:payload});
      recognitionBusy = false;
      if (recognitionVisible(epoch)) {
        wasRunning = false;
        await load(false);
      } else if (recognitionVisible(recognitionEpoch)) await recognition();
    } catch (error) {
      recognitionBusy = false;
      if (recognitionVisible(epoch)) {
        el("recognition-status").textContent = recognitionMessage(error);
        const refresh = node("button", "", "重新读取状态");
        refresh.type = "button";
        refresh.addEventListener("click", recognition);
        const retry = node("button", "", "重试刚才的操作");
        retry.type = "button";
        retry.addEventListener("click", () => {
          if (recognitionBusy || !recognitionVisible(epoch)) return;
          recognitionBusy = true;
          retry.disabled = true;
          refresh.disabled = true;
          sendRecognition(payload, epoch);
        });
        if (error && error.status === 409) el("recognition-actions").replaceChildren(refresh);
        else el("recognition-actions").replaceChildren(refresh, retry);
      } else if (recognitionVisible(recognitionEpoch)) {
        // A reopened panel may have rendered disabled buttons during the old POST.
        await recognition();
      }
    }
  }

  function card(item, groupName) {
    const button = node("button", "themes-card");
    button.type = "button";
    button.dataset.tagId = String(item.tag_id);
    button.dataset.group = groupName;
    button.title = item.name;
    const cover = node("span", "themes-cover");
    cover.setAttribute("aria-hidden", "true");
    const isDocument = item.category === "截图与资料";
    const icon = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    const use = document.createElementNS(icon.namespaceURI, "use");
    use.setAttribute("href", "/web/assets/icons/sprite.svg#" + (isDocument ? "themes" : "photos"));
    icon.append(use);
    cover.append(icon);
    if (item.cover_asset_id && !isDocument) {
      const image = node("img");
      image.alt = "";
      image.loading = "lazy";
      image.decoding = "async";
      image.addEventListener("error", () => image.remove());
      image.src = "/api/v1/storage/library-retention/assets/" + item.cover_asset_id + "/cached-thumbnail";
      cover.append(image);
    }
    button.append(cover, node("strong", "themes-card-name", item.name), node("span", "hint", item.count + " 项"));
    button.addEventListener("click", () => {
      origin = button;
      scroll = window.scrollY;
      const url = new URL(location.href);
      url.searchParams.set("tag", item.tag_id);
      url.searchParams.set("library", library);
      history.pushState({fromThemes: true}, "", url);
      show(item);
    });
    return button;
  }

  function group(name, rows, limited) {
    const section = node("section", "themes-group");
    const heading = node("div", "themes-heading");
    heading.append(node("h3", "", name));
    const grid = node("div", "themes-grid");
    const populated = rows.filter(i => i.count);
    const toggle = node("button", "themes-all");
    function draw() {
      const all = expanded.has(name);
      const visible = !limited || all ? rows : populated.slice(0, 6);
      grid.replaceChildren(...visible.map(item => card(item, name)));
      toggle.textContent = all ? "收起" : "查看全部（" + rows.length + "）";
      toggle.setAttribute("aria-expanded", String(all));
      grid.hidden = !visible.length;
    }
    if (limited && (populated.length < rows.length || rows.length > 6)) {
      toggle.type = "button";
      toggle.addEventListener("click", () => {
        if (expanded.has(name)) expanded.delete(name);
        else expanded.add(name);
        draw();
      });
      heading.append(toggle);
    }
    draw();
    section.append(heading, grid);
    el("groups").append(section);
  }

  function render() {
    const root = el("groups");
    root.replaceChildren();
    const system = items.filter(i => i.kind === "SYSTEM");
    const common = pinned.concat(system.filter(i => i.count && !i.pinned)
      .sort((a,b) => b.count - a.count)).slice(0, 6);
    if (!query && common.length) group("常用", common);
    const personal = items.filter(i => i.kind === "PERSONAL");
    if (personal.length) group("我的标签", personal);
    for (const name of new Set(system.map(i => i.category))) {
      group(name, system.filter(i => i.category === name), !query);
    }
    el("status").textContent = !items.length ? "没有找到主题，试试其他名称。" :
      !query && !items.some(i => i.count) ? "暂时没有已加入主题的照片，可展开分类查看主题。" : "";
    el("more").textContent = "加载更多个人标签";
    el("more").hidden = !cursor;
  }

  async function load(append, updateProgress = true) {
    cancel();
    const owner = controller = new AbortController();
    if (!append) {
      loaded = false;
      cursor = null;
      query = el("query").value.trim();
      el("groups").replaceChildren();
      el("status").textContent = "正在读取主题…";
    }
    el("more").disabled = true;
    try {
      const body = await api(cursor ? {query, cursor} : {query}, owner);
      if (!body) return;
      items = append ? items.concat(body.items) : body.items;
      if (!append) pinned = body.pinned_items || [];
      cursor = body.next_cursor;
      loaded = true;
      el("library").textContent = body.library_name || "当前图库";
      el("manage").disabled = false;
      progressSummary(body.progress, body.progress);
      render();
      if (updateProgress && el("progress").open) progress();
    } catch (error) {
      if (owner.signal.aborted) return;
      el("status").textContent = error.message;
      el("more").hidden = false;
      el("more").textContent = "重试";
    } finally {
      if (!owner.signal.aborted) el("more").disabled = false;
    }
  }

  function returnPosition(change) {
    let saved = viewerSession && viewerSession.restore;
    if (!saved) {
      const view = timeline.snapshot();
      const navigation = viewerSession && viewerSession.navigation;
      const current = navigation && navigation.current();
      const id = String(current ? current.asset_id : view.assetId);
      const cards = Array.from(el("timeline").querySelectorAll(".photo-timeline__item[data-asset-id]"),
        card => String(card.dataset.assetId));
      const neighbors = navigation ? navigation.getWindow().map(item => String(item.asset_id)) : [];
      function nearby(ids) {
        const index = ids.indexOf(id);
        return ids.slice(index + 1).concat(ids.slice(0, Math.max(0, index)).reverse());
      }
      saved = {view, id, candidates: [...new Set([...nearby(neighbors), ...nearby(cards)])],
        removed: new Set()};
    }
    const removed = change.action === "EXCLUDE" ||
      (change.action === "RESTORE" && (selected.manual_only || selected.kind === "PERSONAL"));
    for (const id of change.assetIds.map(String)) {
      if (removed) saved.removed.add(id);
      else saved.removed.delete(id);
    }
    const targets = [saved.id, ...saved.candidates].filter(id => !saved.removed.has(id) && /^\d+$/.test(id));
    saved.target = targets[0];
    saved.fallback = targets[1];
    return saved;
  }

  function onChange(event) {
    const change = event.detail;
    if (!change || change.libraryId !== library) return;
    if (change.stale) { loaded = false; return; }
    // For membership edits to this album, enter() refreshes its card in place.
    if (!selected || selected.tag_id !== change.tagId || !change.assetIds.length) loaded = false;
    if (!config.isActive()) return;
    if (!el("directory").hidden) {
      load(false);
      return;
    }
    if (!selected || selected.tag_id !== change.tagId || !timeline) return;
    const restore = returnPosition(change);
    if (viewerSession) {
      if (viewerSession.restore) return;
      // Keep the open image, but never step through a now obsolete window.
      viewerSession.restore = restore;
      viewerSession.navigation.dispose();
      viewerSession.viewer.setNavigationEnabled(false, false);
      viewerSession.viewer.setNote("主题已更新，关闭后返回最新照片列表。");
    } else resolve(selected.manual_only, restore);
  }

  function openViewer(asset) {
    const owner = timeline;
    const navigation = owner.viewerNavigation(asset);
    const viewer = window.AIPhotoInfo.open(String(asset.asset_id), {
      mediaType: asset.media_type, title: "查看主题照片", alt: "照片 #" + asset.asset_id,
      navigation: navigation || undefined,
      returnFocus: id => owner.viewerFocusTarget(id),
      onFavoriteChanged: (_id, result) => window.PhotoFavorites.applyChange(el("timeline"), result),
      onClose() {
        const session = viewerSession;
        if (session && session.navigation === navigation) viewerSession = null;
        if (session && session.navigation === navigation && session.restore && timeline === owner && config.isActive()) {
          resolve(selected.manual_only, session.restore);
          return;
        }
        const last = navigation && navigation.current();
        const valid = navigation && navigation.valid();
        if (navigation) navigation.dispose();
        if (!valid || !last || timeline !== owner || !config.isActive()) return;
        const restored = owner.restoreViewerAsset(last.asset_id, last.anchor);
        window.PhotoTimeline.recheckReturn(owner, last.asset_id, restored, () =>
          timeline === owner && config.isActive() && !document.querySelector("dialog.photo-viewer-dialog[open]"));
      }
    });
    if (navigation) {
      viewerSession = {viewer, navigation};
      navigation.bind(viewer);
    }
  }

  function show(item, restore) {
    cancel();
    disposeDetail();
    selected = item;
    el("directory").hidden = true;
    el("detail").hidden = false;
    el("detail-title").textContent = item.name + " · " + item.count + " 项";
    el("detail-scope").textContent = item.manual_only || item.kind === "PERSONAL" ? "仅含人工加入的照片" :
      item.automatic_unavailable ? "当前模型与已发布的结果不兼容，自动结果暂不可用。当前仅显示人工加入的照片。" :
      item.searchable === false ? "该主题暂无自动识别结果，当前仅显示人工加入的照片。" :
      "包含自动识别和人工加入的照片，识别可能尚未覆盖全部照片。";
    el("manual").hidden = item.kind !== "SYSTEM";
    const search = el("search");
    search.hidden = Boolean(item.manual_only || item.automatic_unavailable || item.searchable === false);
    if (!search.hidden) {
      const url = new URL("/search", location.href);
      url.searchParams.set("tag_id", item.tag_id);
      url.searchParams.set("tag_library", library);
      const generation = new URLSearchParams(location.search).get("mws_generation");
      if (generation) url.searchParams.set("mws_generation", generation);
      search.href = url.pathname + url.search;
    }
    el("manual").textContent = item.manual_only ? "查看完整主题" : "仅看人工加入";
    el("detail").querySelector(".photo-selection").hidden = !item.count;
    if (item.count) {
      const scope = {kind:"tag", tag_key:item.tag_key};
      const view = restore && restore.view;
      const filters = view && {timeBasis:view.timeBasis, groupBy:view.groupBy,
        year:view.year, month:view.month, bucket:view.bucket};
      timeline = window.PhotoTimeline.mount({
        host: el("timeline"), scope, dateNavigation: true, restoreView: filters,
        deferInitialLoad: Boolean(restore && restore.target),
        adapter: {renderAsset: config.renderAsset, onOpen: openViewer, onRangeChange: () => selection.reset()}
      });
      if (restore && restore.target) {
        const owner = timeline;
        const locate = async (target, fallback) => {
          const page = await owner.locateScope(scope, target, filters);
          if (!page || owner !== timeline || !config.isActive()) return;
          const card = owner.viewerFocusTarget(target);
          if (card) card.focus({preventScroll:true});
          else if (fallback) await locate(fallback, null);
        };
        locate(restore.target, restore.fallback);
        return;
      }
    } else el("timeline").textContent = "当前范围暂无照片。";
    window.scrollTo(0, 0);
    el("detail-title").focus({preventScroll:true});
  }

  async function resolve(manual, restore) {
    cancel();
    disposeDetail();
    const params = new URLSearchParams(location.search);
    const owner = controller = new AbortController();
    el("directory").hidden = true;
    el("detail").hidden = false;
    el("detail-title").textContent = "";
    el("search").hidden = true;
    el("manual").hidden = true;
    el("detail").querySelector(".photo-selection").hidden = true;
    el("detail-scope").textContent = "正在刷新主题范围…";
    try {
      const body = await api({tag_id:params.get("tag"), manual_only:manual}, owner);
      if (!body) return;
      if (params.get("library") !== library) throw new Error("主题来自其他图库，请返回主题重新选择。");
      const item = body.items[0];
      const url = new URL(location.href);
      if (manual) url.searchParams.set("manual","1");
      else url.searchParams.delete("manual");
      history.replaceState(history.state, "", url);
      show(item, restore);
    } catch (error) {
      if (!owner.signal.aborted) el("detail-scope").textContent = error.message;
    }
  }

  async function enter() {
    const params = new URLSearchParams(location.search);
    if (params.has("tag")) return resolve(params.get("manual") === "1");
    cancel();
    disposeDetail();
    const previous = selected;
    selected = null;
    el("directory").hidden = false;
    el("detail").hidden = true;
    if (!loaded) {
      await load(false, false);
    } else if (previous) {
      // Keep the paged directory and revalidate only the album we left.
      const owner = controller = new AbortController();
      try {
        const body = await api({tag_id:previous.tag_id}, owner);
        if (!body) return;
        const index = items.findIndex(i => i.tag_id === previous.tag_id);
        const pinIndex = pinned.findIndex(i => i.tag_id === previous.tag_id);
        if (pinIndex !== -1) pinned[pinIndex] = body.items[0];
        if (index !== -1 && items[index].tag_key !== body.items[0].tag_key) {
          items[index] = body.items[0];
          render();
        } else if (pinIndex !== -1) render();
      } catch (error) {
        if (owner.signal.aborted) return;
        await load(false, false);
      }
    }
    if (!loaded || !config.isActive() || el("directory").hidden) return;
    if (el("progress").open) progress();
    requestAnimationFrame(() => {
      if (!config.isActive() || el("directory").hidden) return;
      window.scrollTo(0, scroll);
      if (!origin) return;
      const same = Array.from(el("groups").querySelectorAll("[data-tag-id]"))
        .filter(button => button.dataset.tagId === origin.dataset.tagId);
      const target = same.find(button => button.dataset.group === origin.dataset.group) || same[0];
      if (target) target.focus({preventScroll:true});
      else el("query").focus();
    });
  }

  function init(options) {
    config = options;
    selection = window.PhotoBatchSelect.create(el("detail"), {
      toggle: el("select-toggle"), toolbar: el("selection-toolbar"), count: el("selection-count"),
      all: el("select-all"), invert: el("select-invert"), clear: el("select-clear"),
      add: el("select-add"), remove: el("select-remove")
    }, null, {
      subtree:true, tagLibraryId:() => library, observeElements:[el("timeline")], invalidateRoots:[el("timeline")],
      currentItems: () => Array.from(el("timeline").querySelectorAll(".photo-timeline__item[data-asset-id]"))
    });
    window.addEventListener("pagehide", () => { if (config.isActive()) leave(); });
    window.addEventListener("photo-tags-changed", onChange);
    el("manage").addEventListener("click", () => window.PhotoTags.manage(library));
    window.addEventListener("pageshow", e => { if (e.persisted && config.isActive()) enter(); });
    el("progress").addEventListener("toggle", progress);
    el("query").addEventListener("input", () => {
      cancel();
      origin = null;
      scroll = 0;
      loaded = false;
      el("more").hidden = true;
      el("groups").replaceChildren();
      timer = setTimeout(() => load(false), 250);
    });
    el("more").addEventListener("click", () => load(Boolean(cursor)));
    el("back").addEventListener("click", () => {
      if (history.state && history.state.fromThemes) history.back();
      else {
        const url = new URL(location.href);
        for (const key of ["tag", "library", "manual"]) url.searchParams.delete(key);
        history.replaceState(history.state, "", url);
        enter();
      }
    });
    el("manual").addEventListener("click", () => resolve(!selected.manual_only));
    el("refresh").addEventListener("click", () => resolve(new URLSearchParams(location.search).get("manual") === "1"));
  }

  function leave() {
    cancel();
    disposeDetail();
    loaded = false;
    wasRunning = false;
  }
  window.TagAlbums = {init, enter, leave};
})();
