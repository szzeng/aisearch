/* Personal albums reuse the protected API and its authoritative person operations. */
(function () {
  "use strict";
  const $ = (id) => document.getElementById("pa-" + id);
  const inboxFaceSnapshots = new Map();
  const inboxSelectedFaceGroups = new Map();
  const backdropBoundDialogs = new WeakSet();
  let contextReturnEpoch = 0;
  let positionInputEpoch = 0;
  ["wheel", "touchmove", "pointerdown", "keydown"].forEach(type => window.addEventListener(type, () => { positionInputEpoch++; }, { passive: true }));
  let setSearchScopeAction = function () {};
  const state = { libraryView: "people", lastOrganizeView: "unnamed", ignoredObject: "faces", libraryNavigationReady: false, directorySnapshots: new Map(), peopleRestore: null, organize: false, qualityView: "clean", hiddenView: false, ignoreState: "TEMPORARY", batchMode: false, inboxBatchMode: false, hiddenBatchMode: false, collectionPeopleManage: false, collectionFacesManage: false, collectionPeopleBusy: false, collectionActionBusy: false, collectionRemoveUnknown: false, collectionPeopleStale: false, collectionFacesStale: false, selectedCollectionFaces: new Set(), collectionFaceLoadedIds: [], collectionFaceCursor: null, collectionFaceHasMore: false, selectedPeople: new Set(), selectedPeopleSnapshots: new Map(), pendingWrite: null, collectionSelectedPeople: new Set(), collectionById: new Map(), selectedInboxFaces: new Set(), selectedHiddenFaces: new Set(), selectAnchors: new Map(), visibilityBusy: false, faceVisibilityBusy: false, inboxHiddenVisible: false, inboxHiddenCursor: null, person: null, collection: null, albumHistoryEntryId: null, collectionMode: "photos", collectionCursor: null, collectionPeopleCursor: null, collectionListCursor: null, collectionListSeq: 0, collectionSeq: 0, listCursor: null, inboxCursor: null,
    photoCursor: null, photoHasMore: false, photoPager: null, photoWindow: null, photoWindowViewerTile: null, photoIds: [], photoListSeq: 0, previewAssetId: null, previewListSeq: 0, previewHandle: null, previewUI: null,
    previewMoving: false, listSeq: 0, inboxSeq: 0, inboxFilterSeq: 0, photoSeq: 0, previewSeq: 0, editSeq: 0,
    choiceSeq: 0, choiceCursor: null, choiceQuery: "", rematchAfter: 0, rematchRestartAfter: null, hiddenFaceSeq: 0, edit: null, chosen: null,
    detailBusyAssets: new Set(),
    messageTimer: null, detailBatchTimer: null, detailBatchSeq: 0,
    detailBatch: null, detailControlsLoaded: false, detailControlsPromise: null, writing: false, createPersonIntent: null, coverMode: false, searching: false, searchBody: null, returnCollection: null,
    deepLinked: false, linkSeq: 0, peopleChangeToken: null, inboxConfirmationsPending: false, hiddenConfirmationsPending: false,
    peoplePages: 0, peopleBinding: null, peopleLastLoadedAt: 0, peopleRefreshPending: true,
    peopleLoadPromise: null, peopleLoadBinding: null, inboxPages: 0, inboxBinding: null, inboxSummarySeq: 0,
    collectionListLoaded: false, collectionListDirty: false, collectionListPromise: null, libraryPosition: null, timeline: null, timelineScopeKey: "",
    peoplePager: null, collectionPager: null, collectionPeoplePager: null, peopleHasMore: false, collectionsHasMore: false,
    collectionPeopleHasMore: false, busy: new Set() };
  function node(tag, value, className) {
    const item = document.createElement(tag);
    if (value !== undefined) item.textContent = value;
    if (className) item.className = className;
    return item;
  }
  function svgIcon(name, className) {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 24 24"); svg.setAttribute("aria-hidden", "true"); svg.setAttribute("focusable", "false");
    if (className) svg.setAttribute("class", className);
    const use = document.createElementNS("http://www.w3.org/2000/svg", "use"); use.setAttribute("href", "/web/assets/icons/sprite.svg#" + name); svg.appendChild(use);
    return svg;
  }
  function setBackLabel(label) { $("back").replaceChildren(svgIcon("arrow-left", "pa-inline-icon"), node("span", label)); }
  function contains(root, target) {
    if (!root || !target) return false;
    if (root === target) return true;
    if (typeof root.contains === "function") return root.contains(target);
    for (let item = target.parentNode || target.parent; item; item = item.parentNode || item.parent) if (item === root) return true;
    return false;
  }
  function button(label, action, className) {
    const item = node("button", label, className); item.type = "button";
    item.addEventListener("click", action); return item;
  }
  function closeOnBackdrop(dialog) {
    if (!dialog || backdropBoundDialogs.has(dialog)) return;
    backdropBoundDialogs.add(dialog);
    dialog.addEventListener("click", (event) => { if (event.target === dialog) dialog.close(); });
  }
  function name(person) { return person.name || "未命名的人"; }
  function refreshSearchScopeAction() {
    if ($("album").hidden) { setSearchScopeAction(null, ""); return; }
    if (state.collection) {
      setSearchScopeAction({ kind: "collection", collection_id: Number(state.collection.collection_id),
        instance_token: String(state.collection.instance_token), revision: Number(state.collection.revision),
        name: String(state.collection.name || "人物合集") }, "合集");
    } else if (state.person) {
      setSearchScopeAction({ kind: "person", person_id: Number(state.person.person_id),
        name: String(name(state.person)) }, "相册");
    } else setSearchScopeAction(null, "");
  }
  function photoId(item) { return Number(item.asset_id); }
  function emptySearchNote(page) {
    const channels = page && page.channels || {};
    const vector = channels.vector || {};
    const fts = channels.fts || {};
    const authoritative = channels.authoritative || {};
    if (Number(authoritative.total) > 0 && vector.engaged &&
        Number(vector.engine_blocks) === 0 && Number(fts.candidates) === 0) {
      return "此人物的语义索引尚未就绪，可先查看全部照片。";
    }
    return "没有找到匹配的照片。";
  }
  function photoURL(id, kind) { return "/api/v1/assets/" + id + "/" + kind; }
  function collectionPath(collection, suffix) {
    return "/persons/collections/" + collection.collection_id + "/" + collection.instance_token + (suffix || "");
  }
  // Old responses declared these reusable id URLs immutable for a year. A new
  // URL bypasses those already-fresh browser entries; new responses revalidate.
  function mediaURL(url) { return url + "?v=person-media2" + (/^\/api\/v1\/assets\/\d+\/thumbnail$/.test(url) ? "&verify_original=0" : ""); }
  function picture(url, label, className, priority) {
    const wrap = node("span", undefined, "pa-picture " + (className || ""));
    const fallback = node("span", url ? "正在加载图片…" : "没有可用人脸", "pa-image-fallback");
    wrap.append(fallback);
    if (url && /^\/api\/v1\/(faces\/[a-f0-9]{64}\/thumbnail|assets\/\d+\/(thumbnail|preview)|storage\/library-retention\/assets\/\d+\/cached-thumbnail)$/.test(url)) {
      const img = node("img"); img.alt = label; img.loading = priority ? "eager" : "lazy";
      if (priority) img.fetchPriority = "high";
      img.addEventListener("load", () => wrap.classList.add("pa-image-ready"));
      img.addEventListener("error", () => { img.hidden = true; fallback.textContent = className && className.includes("reference-avatar") ? "暂无参考头像" : className && className.includes("avatar") ? "头像暂时无法加载" : className === "pa-photo" ? "缩略图不可用" : "图片暂时无法加载"; }); img.src = mediaURL(url); wrap.append(img);
    }
    return wrap;
  }
  function requestId() { return "album-" + crypto.randomUUID(); }
  function errorText(error) {
    const requestHint = error.requestId ? "（请求编号 " + String(error.requestId).slice(0, 64) + "）" : "";
    if (error.status === 401) return "本地会话已失效。请完全退出并重启本地图库，再打开启动器新生成的一次性链接。" + requestHint;
    if (error.status === 403) return "本地服务拒绝了此请求" + (error.code ? "（" + error.code + "）" : "（HTTP 403）") + "。请从本机图库页面重试。" + requestHint;
    if (error.code === "NETWORK_ERROR") return "无法连接本地服务，请确认图库程序仍在运行；必要时从启动器重启。" + requestHint;
    if (error.code === "NON_JSON_RESPONSE") return "本地服务返回了无法识别的错误（HTTP " + Number(error.status || 0) + "）。请完全退出并从启动器重新打开。" + requestHint;
    if (error.status === 404 && error.code === "HTTP_404") return "本地服务没有提供此接口（HTTP 404），可能与当前页面版本不匹配。请完全退出并从启动器重新打开。" + requestHint;
    if (error.code === "PENDING_WRITE") return "上次保存结果尚未确认，请先点“重试上次保存”。";
    if (error.status === 409) return "整理状态有更新，请刷新后再试。" + (error.details && error.details.reason ? "（" + error.details.reason + "）" : "");
    if (error.code && /MODEL|RUNTIME|PROFILE|SPACE|GENERATION/.test(error.code)) return "搜索模型尚未就绪，仍可点“全部照片”浏览相册。";
    const diagnostic = error.code || (error.status ? "HTTP_" + Number(error.status) : "CLIENT_ERROR");
    return "这次操作没有完成，请重试。（" + diagnostic + "）" + requestHint;
  }
  async function api(path, body, method, signal) {
    const headers = { Accept: "application/json" };
    if (body) {
      headers["Content-Type"] = "application/json";
      const csrf = document.cookie.split(";").map((part) => part.trim()).find((part) => part.startsWith("ps_csrf="));
      if (!csrf) { const e = new Error(); e.status = 401; throw e; }
      headers["X-CSRF-Token"] = decodeURIComponent(csrf.slice(8));
    }
    let response;
    try {
      response = await fetch("/api/v1" + path, { method: method || (body ? "POST" : "GET"),
        credentials: "same-origin", cache: "no-store", headers, signal, body: body ? JSON.stringify(body) : undefined });
    } catch (error) {
      if (error && error.name === "AbortError") throw error;
      const e = new Error(); e.code = "NETWORK_ERROR"; throw e;
    }
    let result;
    try { result = await response.json(); }
    catch (error) {
      const e = new Error(); e.status = response.status; e.code = "NON_JSON_RESPONSE";
      e.requestId = response.headers && response.headers.get ? response.headers.get("X-Request-ID") : null;
      throw e;
    }
    if (!response.ok) {
      const e = new Error(); e.status = response.status;
      e.code = result.code || "HTTP_" + response.status; e.details = result.details;
      e.requestId = result.request_id || (response.headers && response.headers.get ? response.headers.get("X-Request-ID") : null);
      throw e;
    }
    return result;
  }
  function loadAppMeta() {
    const appMeta = document.getElementById("app-meta");
    if (!appMeta || window.AIPhotoTime.showCachedVersion()) return;
    api("/capabilities/page").then((body) => {
      appMeta.textContent = window.AIPhotoTime.versionLabel(body);
    }).catch(() => { appMeta.textContent = ""; });
  }
  function message(value, transient) {
    clearTimeout(state.messageTimer); state.messageTimer = null;
    $("status").textContent = value; $("status").hidden = !value;
    if (transient) state.messageTimer = setTimeout(() => {
      state.messageTimer = null; $("status").textContent = ""; $("status").hidden = true;
    }, 3000);
  }
  function params(values) { return "?" + new URLSearchParams(values); }
  function readController() { return typeof AbortController === "undefined" ? { abort() {}, signal: undefined } : new AbortController(); }
  // Replay only the pages the user already opened, using fresh revision-bound cursors.
  async function readLoadedPages(path, values, key, count, current, signal, onPage) {
    const items = []; let page, pages = 0;
    for (let index = 0; index < count; index++) {
      page = await api(path + params(values), undefined, undefined, signal);
      if (!current()) return null;
      if (onPage) onPage(page, index);
      items.push(...(page[key] || [])); pages++;
      if (!page.has_more || !page.next_cursor) break;
      values = { ...values, cursor: page.next_cursor };
    }
    return { ...page, [key]: items, loadedPages: pages };
  }
  function libraryItems() {
    if (!state.libraryNavigationReady) return [...$("cards").children, ...$("inbox-cards").children];
    return Array.from($(state.libraryView === "collections" ? "collections" : state.libraryView === "faces" ? "inbox-cards" : state.libraryView === "ignored" && state.ignoredObject === "faces" ? "inbox-hidden-cards" : "cards").children);
  }
  function itemKey(item) { return (item.dataset && item.dataset.collectionId ? "collection:" + item.dataset.collectionId : null) || item.groupKey || (item.personId ? "person:" + item.personId : item.faceId ? "face:" + item.faceId : null); }
  function captureLibraryPosition() {
    if ($("library").hidden) return state.libraryPosition;
    const position = { y: window.scrollY || 0, anchors: [] };
    libraryItems().forEach((item) => {
      if (!item.getBoundingClientRect || !itemKey(item)) return;
      const rect = item.getBoundingClientRect();
      if (rect.bottom > 0 && position.anchors.length < 4) position.anchors.push({ key: itemKey(item), top: rect.top });
    });
    if (state.libraryView === "faces" || (state.libraryView === "ignored" && state.ignoredObject === "faces")) {
      const host = $(state.libraryView === "faces" ? "inbox-cards" : "inbox-hidden-cards");
      const candidates = Array.from(host.children).filter(item => item.groupKey && item.open && item.getBoundingClientRect);
      const visible = candidates.find(item => { const rect = item.getBoundingClientRect(); return rect.top < window.innerHeight && rect.bottom > 0; });
      if (visible) {
        const list = visible.querySelector(".pa-inbox-group-faces");
        const faces = Array.from(list?.children || []).filter(item => item.faceId && item.getBoundingClientRect && item.getBoundingClientRect().bottom > 0 && item.getBoundingClientRect().top < window.innerHeight).slice(0, 4);
        position.group = { key: visible.groupKey, anchors: faces.map(item => ({ key: "face:" + item.faceId, top: item.getBoundingClientRect().top })) };
      }
    }
    return position;
  }
  function restoreLibraryPosition(position) {
    if (!position || $("library").hidden) return;
    for (const anchor of [...(position.group?.anchors || []), ...position.anchors]) {
      const items = libraryItems();
      const item = items.find((entry) => itemKey(entry) === anchor.key) || items.flatMap(entry => Array.from(entry.querySelector?.(".pa-inbox-group-faces")?.children || [])).find(entry => itemKey(entry) === anchor.key);
      if (item && item.getBoundingClientRect && window.scrollBy) {
        window.scrollBy(0, item.getBoundingClientRect().top - anchor.top); return;
      }
    }
    if (window.scrollTo) window.scrollTo(0, state.libraryView === "faces" || (state.libraryView === "ignored" && state.ignoredObject === "faces") ? 0 : position.y);
  }
  async function refreshPeopleViews(position) {
    // DOM events pass an Event, whereas returning from an album passes a saved position.
    position = position && position.anchors ? position : captureLibraryPosition();
    const initialInputEpoch = positionInputEpoch;
    state.peopleRefreshPending = true;
    // A write/explicit refresh takes precedence over a request started before it.
    if (state.peopleLoadPromise) {
      state.listSeq++; state.peopleLoadPromise = null; state.peopleLoadBinding = null; state.busy.delete("people");
    }
    invalidateCollectionDirectory();
    const loads = [loadPeople(false)];
    if (!state.libraryNavigationReady || state.libraryView === "collections") {
      if (!$("collections-panel").hidden || state.collectionListLoaded) loads.push(reloadCollections());
    }
    const openGroups = (host) => Array.from(host.children).filter((item) => item.groupKey && item.open).map((item) => item.groupKey);
    const inboxLoad = state.organize && state.libraryView !== "ignored" && inboxDirectoryActive()
      ? loadInbox(false, openGroups($("inbox-cards"))) : Promise.resolve(true);
    loads.push(inboxLoad);
    const hiddenLoad = state.inboxHiddenVisible && inboxDirectoryActive()
      ? loadHiddenFaces(false, openGroups($("inbox-hidden-cards"))) : Promise.resolve(true);
    if (state.inboxHiddenVisible && inboxDirectoryActive()) loads.push(hiddenLoad);
    // Entering a member album suspends the parent collection rather than closing it.
    const collection = state.collection || state.returnCollection;
    state.collectionSelectedPeople.clear(); updateCollectionSelection();
    if (collection) loads.push(loadCollectionPeople(false, collection));
    if (state.collection && state.collectionMode === "photos") loads.push(loadPhotos(false));
    if ($("edit").open && state.edit && state.edit.mode !== "name") loads.push(loadChoices(false));
    const listSeq = state.listSeq, inboxSeq = state.inboxSeq;
    await Promise.all(loads);
    if (listSeq === state.listSeq && inboxSeq === state.inboxSeq && positionInputEpoch === initialInputEpoch) restoreLibraryPosition(position);
    return { hiddenRefreshed: await hiddenLoad, inboxRefreshed: await inboxLoad };
  }
  function invalidateCollectionDirectory() {
    // Membership and distinct photo counts can change while another category is
    // visible. Retain its DOM until revisited, but reject pre-change responses.
    state.collectionListDirty = true;
    state.collectionListSeq++; state.collectionListPromise = null;
  }
  function notifyPeopleChanged() {
    invalidateCollectionDirectory();
    state.peopleChangeToken = requestId();
    state.peopleRefreshPending = true;
    try { window.localStorage.setItem("aisearch.persons.changed", state.peopleChangeToken); }
    catch (error) { /* Focus/refresh still works if browser storage is unavailable. */ }
  }
  function refreshChangedPeople() {
    if (state.writing) return;
    let changed = false;
    try {
      const token = window.localStorage.getItem("aisearch.persons.changed");
      if (token === state.peopleChangeToken) {
        if (peopleListIsFresh() || (state.busy.has("people") && state.peopleLoadBinding === JSON.stringify(peopleValues()))) return;
      } else changed = true;
      state.peopleChangeToken = token;
    } catch (error) { /* Refresh when returning to a window without browser storage. */ }
    if (!changed && peopleListIsFresh()) return;
    state.peopleRefreshPending = true;
    if (changed && state.person) refreshAlbumPerson();
    refreshPeopleViews();
  }
  function peopleDirectoryActive() {
    return !state.libraryNavigationReady || ["people", "unnamed"].includes(state.libraryView)
      || (state.libraryView === "ignored" && state.ignoredObject === "people");
  }
  function inboxDirectoryActive() {
    return !state.libraryNavigationReady || state.libraryView === "faces"
      || (state.libraryView === "ignored" && state.ignoredObject === "faces");
  }
  function directoryNavigationBusy() {
    return state.writing || Boolean(state.pendingWrite) || state.visibilityBusy || state.faceVisibilityBusy
      || state.collectionActionBusy || state.collectionPeopleBusy;
  }
  function requestedLibraryView() {
    const value = new URLSearchParams(window.location.search).get("person_view");
    return ["people", "collections", "unnamed", "faces", "ignored"].includes(value) ? value : "people";
  }
  function directoryFocusId() {
    return { people: "people", collections: "collections-view", unnamed: "unnamed", faces: "unrecognized", ignored: "ignored" }[state.libraryView];
  }
  function syncLibraryView() {
    if (!state.libraryNavigationReady) return;
    const view = state.libraryView, organizing = view === "unnamed" || view === "faces" || view === "ignored";
    $("people").setAttribute("aria-pressed", String(view === "people"));
    $("collections-view").setAttribute("aria-pressed", String(view === "collections"));
    $("organize").setAttribute("aria-pressed", String(organizing));
    $("unnamed").setAttribute("aria-pressed", String(view === "unnamed"));
    $("unrecognized").setAttribute("aria-pressed", String(view === "faces"));
    $("ignored").setAttribute("aria-pressed", String(view === "ignored"));
    $("ignored-object-faces").setAttribute("aria-pressed", String(state.ignoredObject === "faces"));
    $("ignored-object-people").setAttribute("aria-pressed", String(state.ignoredObject === "people"));
    $("ignored-temporary").setAttribute("aria-pressed", String(state.ignoreState === "TEMPORARY"));
    $("ignored-excluded").setAttribute("aria-pressed", String(state.ignoreState === "EXCLUDED"));
    $("ignored-object-filter").hidden = view !== "ignored";
    $("ignored-state-filter").hidden = view !== "ignored";
    $("ignored-people").hidden = view !== "ignored" || state.ignoredObject !== "people";
    $("ignored-faces").hidden = view !== "ignored" || state.ignoredObject !== "faces";
    $("organize-tabs").hidden = !organizing;
    $("organize-tools").hidden = view !== "faces";
    $("review-summary-row").hidden = view !== "faces";
    $("detail-active").hidden = !state.detailBatch ||
      !["QUEUED", "RUNNING", "PAUSED", "PARTIAL_FAILED"].includes(state.detailBatch.state);
    if (view !== "faces") $("organize-tools").open = false;
    $("quality-tools").hidden = view !== "faces";
    $("people-region").hidden = !peopleDirectoryActive();
    $("collections-section").hidden = view !== "collections";
    $("collections-panel").hidden = view !== "collections";
    $("inbox").hidden = view !== "faces" && view !== "ignored";
    $("inbox-content").hidden = view === "ignored";
    $("ignored-people").hidden = true;
    $("library-title").textContent = view === "collections" ? "人物合集" : view === "ignored" ? "已忽略" : organizing ? "待整理" : "人物";
  }
  function updateDirectoryBackLabel() {
    if (!state.libraryNavigationReady || photoReturnRequested()) return;
    setBackLabel(state.returnCollection || state.libraryView === "collections" ? "返回合集"
      : state.libraryView === "unnamed" ? "未命名人物" : state.libraryView === "faces" ? "未识别人脸" : state.libraryView === "ignored" ? "已忽略" : "所有人物");
  }
  function writeLibraryRoute(replace) {
    const url = new URL(window.location.href);
    if (url.searchParams.get("person_view") === state.libraryView) return;
    url.searchParams.set("person_view", state.libraryView);
    window.history[replace ? "replaceState" : "pushState"](null, "", url.pathname + url.search + url.hash);
  }
  function rememberDirectoryView() {
    if (!state.libraryNavigationReady || $("library").hidden) return;
    const snapshotKey = state.libraryView === "ignored" ? "ignored:" + state.ignoredObject + ":" + state.ignoreState : state.libraryView;
    state.directorySnapshots.set(snapshotKey, {
      query: $("query").value, collectionState: $("collection-state").checked,
      hiddenView: state.hiddenView, ignoreState: state.ignoreState, ignoredObject: state.ignoredObject,
      pages: state.peoplePages, position: captureLibraryPosition(),
    });
  }
  async function loadLibraryView() {
    if (state.libraryView === "collections") {
      if (!state.collectionListLoaded || state.collectionListDirty) return loadCollections(false);
      const snapshot = state.directorySnapshots.get("collections");
      if (snapshot) restoreLibraryPosition(snapshot.position);
      return;
    }
    if (state.libraryView === "faces") {
      state.inboxEntryAuxPending = true;
      await loadInbox(false);
      return;
    }
    if (state.libraryView === "ignored") {
      if (state.ignoredObject === "faces") return loadHiddenFaces(false);
      return loadPeople(false);
    }
    return loadPeople(false);
  }
  function setLibraryView(view, options) {
    options = options || {};
    if (!["people", "collections", "unnamed", "faces", "ignored"].includes(view)) return false;
    if (directoryNavigationBusy()) {
      message(state.pendingWrite ? errorText({ code: "PENDING_WRITE" }) : "正在保存整理结果，请稍后切换分类。");
      if (options.history === false) writeLibraryRoute(true);
      return false;
    }
    if (view === state.libraryView && !options.force) return true;
    if (!options.skipRemember) rememberDirectoryView();
    state.inboxEntryAuxPending = false;
    state.inboxReadController?.abort(); state.inboxSummaryController?.abort(); state.hiddenReadController?.abort();
    state.inboxGroupController?.abort(); state.hiddenGroupController?.abort();
    state.inboxGroupSeq = (state.inboxGroupSeq || 0) + 1; state.hiddenGroupSeq = (state.hiddenGroupSeq || 0) + 1;
    state.listSeq++; state.inboxSeq++; state.inboxFilterSeq++; state.inboxSummarySeq++; state.hiddenFaceSeq++;
    state.collectionListSeq++; state.collectionListPromise = null;
    state.peopleLoadPromise = null; state.peopleLoadBinding = null;
    state.busy.delete("people"); state.busy.delete("inbox"); state.busy.delete("hidden-faces");
    state.selectedPeople.clear(); state.selectedPeopleSnapshots.clear();
    state.selectedInboxFaces.clear(); inboxFaceSnapshots.clear(); inboxSelectedFaceGroups.clear(); state.selectedHiddenFaces.clear();
    state.inboxConfirmationsPending = false; state.hiddenConfirmationsPending = false;
    state.selectAnchors.clear(); state.batchMode = false; state.inboxBatchMode = false; state.hiddenBatchMode = false;
    if (!state.detailBatch || !["QUEUED", "RUNNING", "PAUSED", "PARTIAL_FAILED"].includes(state.detailBatch.state)) {
      state.detailBatchSeq++;
      if (state.detailBatchTimer) { clearTimeout(state.detailBatchTimer); state.detailBatchTimer = null; }
    }
    state.libraryNavigationReady = true; state.libraryView = view;
    state.organize = view === "unnamed" || view === "faces" || view === "ignored";
    if (view === "unnamed" || view === "faces") state.lastOrganizeView = view;
    if (view === "ignored" && options.resetIgnoredState) state.ignoreState = "TEMPORARY";
    const snapshot = state.directorySnapshots.get(view === "ignored" ? "ignored:" + state.ignoredObject + ":" + state.ignoreState : view);
    if (view === "faces" || (view === "ignored" && state.ignoredObject === "faces")) state.inboxRestorePosition = snapshot ? snapshot.position : null;
    if (peopleDirectoryActive()) {
      $("query").value = snapshot ? snapshot.query : "";
      $("collection-state").checked = snapshot ? snapshot.collectionState : false;
      state.hiddenView = view === "ignored" && state.ignoredObject === "people";
      state.ignoreState = snapshot ? snapshot.ignoreState : "TEMPORARY";
      if (view === "ignored" && options.resetIgnoredState) state.ignoreState = "TEMPORARY";
      state.peopleRestore = snapshot ? { pages: Math.min(3, Math.max(1, snapshot.pages)),
        position: snapshot.pages > 3 ? { y: 0, anchors: [] } : snapshot.position } : null;
      state.peopleBinding = null; state.peoplePages = 0; state.listCursor = null; state.peopleHasMore = false;
      $("cards").replaceChildren(); $("list-count").hidden = true; $("more").hidden = true;
    }
    if (view === "ignored" && options.resetIgnoredState) state.ignoreState = "TEMPORARY";
    if (view === "ignored" && state.ignoredObject === "faces") state.hiddenView = false;
    state.inboxHiddenVisible = view === "ignored" && state.ignoredObject === "faces";
    syncLibraryView(); renderPeopleManagement(); renderFaceManagement(); syncDirectoryPagers(true);
    if (options.history !== false) writeLibraryRoute(false);
    loadLibraryView();
    return true;
  }
  function peopleValues() {
    const values = { kind: state.hiddenView ? "all" : (state.organize ? "unnamed" : "named"),
      visibility: state.hiddenView ? "hidden" : "visible", q: $("query").value.trim(), sort: "photos_recent_desc", limit: 40,
      collection_state: $("collection-state").checked ? "none" : "all" };
    if (state.hiddenView) values.ignore_state = state.ignoreState;
    if (state.organize && !state.hiddenView) values.quality_view = state.qualityView;
    return values;
  }
  function peopleListIsFresh() {
    return state.peoplePages > 0 && state.peopleBinding === JSON.stringify(peopleValues()) &&
      !state.peopleRefreshPending && !state.busy.has("people") &&
      Date.now() - state.peopleLastLoadedAt < 60000;
  }
  function syncDirectoryPagers(reset) {
    if (reset) [state.peoplePager, state.collectionPager, state.collectionPeoplePager, state.photoPager].forEach((pager) => { if (pager) pager.reset(); });
    if (state.peoplePager) { state.peoplePager.setEnabled(!$('library').hidden && peopleDirectoryActive()); state.peoplePager.update(); }
    if (state.collectionPager) { state.collectionPager.setEnabled(!$('library').hidden && !$('collections-panel').hidden); state.collectionPager.update(); }
    if (state.collectionPeoplePager) {
      state.collectionPeoplePager.setEnabled(!$('album').hidden && Boolean(state.collection) && state.collectionMode === 'people'
        && !state.collectionPeopleBusy && !state.collectionRemoveUnknown && !state.collectionPeopleStale
        && !state.writing && !state.pendingWrite);
      state.collectionPeoplePager.update();
    }
    if (state.photoPager) {
      const ordinaryGrid = state.searching || state.coverMode || !window.PhotoTimeline;
      state.photoPager.setEnabled(!$('album').hidden && ordinaryGrid && Boolean(state.person || (state.collection && state.collectionMode === 'photos')));
      state.photoPager.update();
    }
  }
  function installDirectoryPagers() {
    if (!window.PhotoScrollPager) return;
    state.peoplePager = window.PhotoScrollPager.create({ sentinel: $('people-sentinel'), button: $('more'),
      load: () => loadPeople(true), canLoad: () => !$('library').hidden && peopleDirectoryActive() && state.peopleHasMore && Boolean(state.listCursor) && !state.busy.has('people') });
    state.collectionPager = window.PhotoScrollPager.create({ sentinel: $('collections-sentinel'), button: $('collections-more'),
      load: () => loadCollections(true), canLoad: () => !$('library').hidden && !$('collections-panel').hidden && state.collectionsHasMore && Boolean(state.collectionListCursor) && !state.collectionListPromise });
    state.collectionPeoplePager = window.PhotoScrollPager.create({ sentinel: $('collection-people-sentinel'), button: $('collection-people-more'),
      load: () => loadCollectionPeople(true), canLoad: () => !$('album').hidden && Boolean(state.collection) && state.collectionMode === 'people'
        && state.collectionPeopleHasMore && Boolean(state.collectionPeopleCursor) && !state.busy.has('collectionPeopleLoad') && !state.collectionPeopleBusy && !state.collectionRemoveUnknown
        && !state.collectionPeopleStale && !state.writing && !state.pendingWrite });
    state.photoPager = window.PhotoScrollPager.create({ sentinel: $('photos-sentinel'), button: $('photos-more'),
      load: () => loadPhotos(true), canLoad: () => !$('album').hidden && (state.searching || state.coverMode || !window.PhotoTimeline)
        && !state.photoWindow && Boolean(state.person || (state.collection && state.collectionMode === 'photos')) && state.photoHasMore && Boolean(state.photoCursor) && !state.busy.has('photos') });
    syncDirectoryPagers();
  }
  function updatePersonCard(card, person, index, refreshAvatar) {
    const personId = Number(person.person_id), thumbnailURL = person.thumbnail_url || null;
    const avatarFaceId = person.avatar_face_id || null;
    const avatarChanged = card.thumbnailURL !== thumbnailURL || card.avatarFaceId !== avatarFaceId;
    if (avatarChanged) {
      const replacement = picture(thumbnailURL, name(person), "pa-avatar", index < 4);
      card.replaceChild(replacement, card.avatarPicture); card.avatarPicture = replacement;
      card.thumbnailURL = thumbnailURL; card.avatarFaceId = avatarFaceId;
    }
    const image = Array.from(card.avatarPicture.children).find((child) => child.tagName === "IMG" || child.tag === "img");
    card.avatarImage = image || null;
    if (refreshAvatar && !avatarChanged && card.avatarImage && thumbnailURL) {
      // The media endpoint revalidates with ETag/304. Reassigning the current URL
      // asks the browser to validate without replacing a successfully loaded img.
      card.avatarImage.src = mediaURL(thumbnailURL);
    }
    if (card.avatarImage) {
      card.avatarImage.loading = index < 4 ? "eager" : "lazy";
      card.avatarImage.fetchPriority = index < 4 ? "high" : "auto";
    }
    card.personId = personId; card.latestPerson = person;
    card.setAttribute("data-person-id", String(personId));
    card.avatarImage && (card.avatarImage.alt = name(person));
    card.personName.textContent = name(person);
    card.personCount.textContent = person.asset_count + " 张照片";
    card.collectionLabels.replaceChildren();
    (Array.isArray(person.collections) ? person.collections : []).forEach((collection) => {
      const label = node("span", collection.name, "pa-person-collection");
      label.setAttribute("aria-label", "所属合集：" + collection.name);
      card.collectionLabels.append(label);
    });
    card.collectionLabels.hidden = !card.collectionLabels.children.length;
  }
  function choosePersonRange(target, event) {
    if (!event || !event.shiftKey || !state.batchMode || state.visibilityBusy || state.writing) return false;
    const cards = Array.from($("cards").children).filter((item) => Number.isSafeInteger(item.personId));
    const key = "people:" + String(state.hiddenView) + ":" + JSON.stringify(peopleValues());
    const from = cards.findIndex((item) => item.personId === state.selectAnchors.get(key)), to = cards.indexOf(target);
    if (from < 0 || to < 0) { state.selectAnchors.set(key, target.personId); return false; }
    const range = cards.slice(Math.min(from, to), Math.max(from, to) + 1);
    if (state.selectedPeople.size + range.filter((item) => !state.selectedPeople.has(item.personId)).length > 500) { message("这次连选会超过 500 个人物，未更改已有选择。"); syncPeopleCards(); return true; }
    range.forEach((card) => { state.selectedPeople.add(card.personId); state.selectedPeopleSnapshots.set(card.personId, { ...card.latestPerson }); });
    state.selectAnchors.set(key, target.personId); renderPeopleManagement(); return true;
  }
  function createPersonCard(person, index) {
    const card = node("div", undefined, "pa-person-card"); card.tabIndex = 0; card.setAttribute("role", "button");
    const activate = (event) => { if (state.visibilityBusy || state.writing) return; if (state.batchMode) { if (!choosePersonRange(card, event)) togglePersonSelection(card.personId); } else openAlbum(card.latestPerson, { pushHistory: true }); };
    card.addEventListener("click", activate);
    card.addEventListener("keydown", (event) => { if (event.target === card && (event.key === "Enter" || event.key === " ")) { event.preventDefault(); activate(); } });
    card.selectionBox = node("input"); card.selectionBox.type = "checkbox"; card.selectionBox.className = "pt-person-checkbox";
    card.selectionBox.setAttribute("aria-label", "选择这个人物"); card.selectionBox.hidden = true;
    card.selectionBox.addEventListener("click", (event) => {
      event.stopPropagation();
      if (event.shiftKey && choosePersonRange(card, event)) {
        card.rangeChangePending = true;
        setTimeout(() => { card.rangeChangePending = false; syncPeopleCards(); }, 0);
      }
    });
    card.selectionBox.addEventListener("change", () => {
      if (card.rangeChangePending) { card.rangeChangePending = false; syncPeopleCards(); return; }
      if (!state.visibilityBusy && !state.writing) togglePersonSelection(card.personId); syncPeopleCards();
    });
    card.avatarPicture = picture(person.thumbnail_url, name(person), "pa-avatar", index < 4);
    card.personName = node("strong", ""); card.personCount = node("span", "", "hint");
    card.collectionLabels = node("span", undefined, "pa-person-collections");
    card.selectionHint = node("span", "", "hint pa-person-selection");
    card.append(card.avatarPicture, card.personName, card.personCount, card.collectionLabels, card.selectionHint, card.selectionBox);
    updatePersonCard(card, person, index, false);
    return card;
  }
  function reconcilePeopleCards(persons, seq) {
    const host = $("cards"), oldCards = new Map();
    Array.from(host.children).forEach((card) => { if (card.personId && !oldCards.has(Number(card.personId))) oldCards.set(Number(card.personId), card); });
    const kept = new Set(), ordered = [];
    persons.forEach((person, index) => {
      const id = Number(person.person_id);
      if (!Number.isSafeInteger(id) || id <= 0 || kept.has(id)) return;
      kept.add(id);
      const card = oldCards.get(id) || createPersonCard(person, index);
      updatePersonCard(card, person, index, Boolean(oldCards.has(id)));
      ordered.push(card);
    });
    if (seq !== state.listSeq) return;
    ordered.forEach((card) => host.append(card));
    Array.from(host.children).forEach((card) => { if (!ordered.includes(card)) card.remove(); });
  }
  function syncPeopleCards() {
    Array.from($("cards").children).forEach((card) => {
      const personId = Number(card.personId);
      const selected = state.batchMode && state.selectedPeople.has(personId);
      card.setAttribute("aria-pressed", String(selected));
      if (card.selectionBox) { card.selectionBox.hidden = !state.batchMode; card.selectionBox.checked = selected; card.selectionBox.disabled = state.visibilityBusy || state.writing; }
      if (card.selectionHint) {
        card.selectionHint.hidden = !state.batchMode;
        card.selectionHint.textContent = selected ? "已选择" : "点按选择";
      }
    });
  }
  function renderPeopleManagement() {
    const openingCollectionChoice = state.batchMode && $("collection-choice").hidden;
    if ($("batch-hint")) $("batch-hint").hidden = !state.batchMode;
    $("batch-toggle").setAttribute("aria-pressed", String(state.batchMode));
    $("batch-toggle").textContent = state.batchMode ? "退出批量管理" : "批量管理";
    $("hidden-toggle").textContent = state.hiddenView ? "返回人物列表" : "查看已忽略";
    $("hidden-toggle").hidden = state.libraryView === "ignored";
    $("ignore-state-filter").hidden = !state.hiddenView;
    if (state.libraryView === "ignored") $("ignore-state-filter").hidden = true;
    $("ignore-temporary").setAttribute("aria-pressed", String(state.ignoreState === "TEMPORARY"));
    $("ignore-excluded").setAttribute("aria-pressed", String(state.ignoreState === "EXCLUDED"));
    $("ignore-state-label").hidden = !state.batchMode || state.hiddenView;
    $("ignore-state").disabled = state.visibilityBusy || state.writing;
    $("selection-count").hidden = !state.batchMode;
    $("selection-count").textContent = "已选 " + state.selectedPeople.size + " 个人物";
    $("batch-merge").hidden = !state.batchMode;
    $("batch-merge").disabled = state.visibilityBusy || state.writing || state.hiddenView || state.selectedPeople.size === 0;
    $("visibility-submit").hidden = !state.batchMode;
    $("visibility-submit").disabled = state.visibilityBusy || state.selectedPeople.size === 0;
    $("visibility-submit").textContent = state.hiddenView ? "恢复所选" : "忽略所选";
    $("collection-add").hidden = !state.batchMode;
    $("collection-add").disabled = state.visibilityBusy || state.selectedPeople.size === 0;
    $("collection-choice").hidden = !state.batchMode;
    $("collection-hide-label").hidden = !state.batchMode;
    $("people-clear").hidden = !state.batchMode; $("people-clear").disabled = state.visibilityBusy || state.writing;
    $("batch-toggle").disabled = state.visibilityBusy || state.faceVisibilityBusy || state.writing || Boolean(state.pendingWrite);
    $("hidden-toggle").disabled = state.visibilityBusy;
    syncPeopleCards();
    renderFaceManagement();
    if (openingCollectionChoice) loadCollectionChoices();
  }
  function clearPeopleSelection() {
    state.selectedPeople.clear(); state.selectedPeopleSnapshots.clear();
    state.selectAnchors.forEach((_, key) => { if (key.startsWith("people:")) state.selectAnchors.delete(key); });
    state.batchMode = false; renderPeopleManagement();
  }
  function clearSelectedPeople() { if (state.visibilityBusy || state.writing) return; state.selectedPeople.clear(); state.selectedPeopleSnapshots.clear(); renderPeopleManagement(); }
  function togglePersonSelection(personId) {
    state.selectAnchors.set("people:" + String(state.hiddenView) + ":" + JSON.stringify(peopleValues()), personId);
    if (state.selectedPeople.has(personId)) state.selectedPeople.delete(personId);
    else if (state.selectedPeople.size >= 500) { message("一次最多选择 500 人，请先提交当前选择。"); return; }
    else {
      state.selectedPeople.add(personId);
      const card = Array.from($("cards").children).find((item) => item.personId === personId);
      if (card) state.selectedPeopleSnapshots.set(personId, { ...card.latestPerson });
    }
    renderPeopleManagement();
  }
  async function submitVisibility() {
    if (state.visibilityBusy || !state.selectedPeople.size) return;
    if (state.selectedPeople.size > 500) { message("一次最多操作 500 人。"); return; }
    const ids = Array.from(state.selectedPeople);
    const ignoreState = $("ignore-state").value;
    const action = state.hiddenView ? "恢复" : ignoreState === "EXCLUDED" ? "明确排除" : "暂时忽略";
    if (!window.confirm("确定" + action + "所选 " + ids.length + " 个人物吗？")) return;
    state.visibilityBusy = true; renderPeopleManagement();
    try {
      const requestBody = { person_ids: ids, hidden: !state.hiddenView };
      if (!state.hiddenView) requestBody.ignore_state = ignoreState;
      const result = await api("/persons/visibility", requestBody);
      state.selectedPeople.clear(); state.listCursor = null; renderPeopleManagement();
      const refreshes = [loadPeople(false)];
      if (state.libraryView === "faces") refreshes.push(loadInbox(false));
      await Promise.all(refreshes);
      message("已" + action + " " + result.changed + " 个人物。", true);
    } catch (error) { message(action + "没有完成：" + errorText(error)); }
    finally { state.visibilityBusy = false; renderPeopleManagement(); }
  }
  function syncInboxFaceCards(container) {
    if (!container) return;
    Array.from(container.children || []).forEach((item) => {
      if (item.faceId && item.selectionButton) {
        const selected = (item.hiddenFace ? state.selectedHiddenFaces : state.selectedInboxFaces).has(item.faceId);
        const managing = item.hiddenFace ? state.hiddenBatchMode : state.inboxBatchMode;
        item.selectionButton.hidden = !managing;
        item.selectionButton.checked = selected;
        item.selectionButton.disabled = !managing || state.writing || state.pendingWrite || state.faceVisibilityBusy || Boolean(state.groupSelectionPending);
        [item.confirmButton, item.otherPersonButton, item.choosePersonButton].filter(Boolean).forEach((action) => {
          action.hidden = managing; action.disabled = Boolean(item.confirmed) || managing || state.writing || Boolean(state.pendingWrite) || Boolean(state.groupSelectionPending);
        });
        item.setAttribute("data-selected", String(selected));
      }
      syncInboxFaceCards(item);
    });
  }
  function candidateGroup(groupKey, candidateName) {
    const match = /^candidate:([1-9]\d*)$/.exec(String(groupKey || ""));
    const personId = match && Number(match[1]);
    return match && Number.isSafeInteger(personId) ? { group_key: match[0], person_id: personId, candidate_name: candidateName || "未命名的人" } : null;
  }
  function rememberInboxGroup(faceId, group) {
    if (group) inboxSelectedFaceGroups.set(faceId, group);
    else inboxSelectedFaceGroups.delete(faceId);
  }
  function selectedCandidateGroup() {
    if (!state.inboxBatchMode || state.libraryView !== "faces" || state.hiddenBatchMode || state.writing || state.pendingWrite || state.faceVisibilityBusy || state.groupSelectionPending || !state.selectedInboxFaces.size || state.selectedInboxFaces.size > 500) return null;
    let group = null;
    for (const id of state.selectedInboxFaces) {
      const entry = inboxSelectedFaceGroups.get(id), face = inboxFaceSnapshots.get(id);
      if (!entry || !candidateGroup(entry.group_key, entry.candidate_name) || !/^[a-f0-9]{64}$/.test(id) || !face || String(face.face_id || "") !== id || !Number.isInteger(face.control_revision) || face.control_revision < 0 || (group && group.group_key !== entry.group_key)) return null;
      group = entry;
    }
    return group;
  }
  async function confirmSelectedCandidateGroup() {
    const group = selectedCandidateGroup();
    if (!group) return;
    const faces = Array.from(state.selectedInboxFaces, id => inboxFaceSnapshots.get(id));
    if (!window.confirm("确定将所选" + faces.length + "张人脸全部归入" + group.candidate_name + "吗？")) return;
    if (!selectedCandidateGroup()) return;
    try {
      await mutate("/face-assignments/batch", { contract_version: "p3-face-correction-contracts.v1", items: faces.map(face => ({ face_id: face.face_id, action: "assign", target_person_id: group.person_id, expected_revision: face.control_revision })) }, "POST", "已更正所选人脸");
    } catch (error) { if (!state.pendingWrite) message(errorText(error)); }
  }
  function renderFaceManagement() {
    const openingCollectionChoice = (state.inboxBatchMode || state.hiddenBatchMode) && $("inbox-collection-choice").hidden;
    const actualBusy = state.faceVisibilityBusy || state.writing || Boolean(state.pendingWrite);
    const busy = actualBusy || Boolean(state.groupSelectionPending);
    $("quality-toggle").disabled = actualBusy;
    $("inbox-kind").disabled = actualBusy;
    const selected = state.selectedInboxFaces.size;
    const candidate = selectedCandidateGroup();
    $("inbox-confirm-candidate").hidden = !candidate;
    $("inbox-confirm-candidate").textContent = candidate ? "确认所选都是" + candidate.candidate_name + "（" + selected + "）" : "";
    const selectedForCollection = new Set([...state.selectedInboxFaces, ...state.selectedHiddenFaces]).size;
    $("inbox-batch-toggle").setAttribute("aria-pressed", String(state.inboxBatchMode));
    $("inbox-batch-toggle").textContent = state.inboxBatchMode ? "完成整理" : "批量整理";
    $("inbox-batch-toggle").disabled = actualBusy;
    $("inbox-hidden-batch-toggle").setAttribute("aria-pressed", String(state.hiddenBatchMode));
    $("inbox-hidden-batch-toggle").textContent = state.hiddenBatchMode ? "完成管理" : "管理已忽略人脸";
    $("inbox-hidden-batch-toggle").hidden = !state.inboxHiddenVisible;
    $("inbox-hidden-batch-toggle").disabled = actualBusy;
    $("inbox-selection-count").hidden = !state.inboxBatchMode;
    $("inbox-selection-count").textContent = "已选 " + selected + " / 500 张脸";
    ["inbox-hide-temporary", "inbox-hide-excluded"].forEach(id => {
      $(id).hidden = !state.inboxBatchMode;
      $(id).disabled = busy || selected === 0 || selected > 500;
    });
    $("inbox-collection-choice").hidden = !state.inboxBatchMode && !state.hiddenBatchMode;
    $("inbox-collection-choice").disabled = busy;
    $("inbox-collection-hide-label").hidden = !state.inboxBatchMode && !state.hiddenBatchMode;
    $("inbox-collection-hide").disabled = busy;
    $("inbox-collection-add").hidden = !state.inboxBatchMode && !state.hiddenBatchMode;
    $("inbox-collection-add").disabled = busy || selectedForCollection === 0 || selectedForCollection > 500;
    $("inbox-collection-add").textContent = "加入所选人脸到合集 (" + selectedForCollection + ")";
    $("inbox-restore-submit").hidden = !state.hiddenBatchMode || !state.inboxHiddenVisible;
    $("inbox-restore-submit").disabled = busy || state.selectedHiddenFaces.size === 0 || state.selectedHiddenFaces.size > 500;
    $("inbox-hidden-selection-count").hidden = !state.hiddenBatchMode || !state.inboxHiddenVisible;
    $("inbox-hidden-selection-count").textContent = "已选 " + state.selectedHiddenFaces.size + " 张已忽略人脸";
    $("inbox-clear").hidden = !state.inboxBatchMode; $("inbox-clear").disabled = actualBusy;
    $("inbox-hidden-clear").hidden = !state.hiddenBatchMode || !state.inboxHiddenVisible; $("inbox-hidden-clear").disabled = actualBusy;
    ["inbox-assign", "inbox-unassign", "inbox-auto"].forEach(id => {
      $(id).hidden = !state.inboxBatchMode;
      $(id).disabled = busy || !selected || selected > 500;
    });
    syncInboxFaceCards($("inbox-cards")); syncInboxFaceCards($("inbox-hidden-cards"));
    if (openingCollectionChoice) loadCollectionChoices();
  }
  function toggleInboxFace(faceId, hidden, face, group) {
    if (!(hidden ? state.hiddenBatchMode : state.inboxBatchMode) || state.writing || state.pendingWrite || state.faceVisibilityBusy || state.groupSelectionPending) { renderFaceManagement(); return; }
    const selected = hidden ? state.selectedHiddenFaces : state.selectedInboxFaces;
    state.selectAnchors.set("faces:" + (hidden ? "hidden:list" : "inbox:list"), faceId);
    if (selected.has(faceId)) { selected.delete(faceId); if (!hidden) { inboxFaceSnapshots.delete(faceId); inboxSelectedFaceGroups.delete(faceId); } }
    else if (selected.size >= 500) { message("一次最多选择 500 张脸，请先提交当前选择。"); renderFaceManagement(); return; }
    else {
      selected.add(faceId);
      if (!hidden) { inboxFaceSnapshots.set(faceId, { ...face }); rememberInboxGroup(faceId, group); }
    }
    renderFaceManagement();
  }
  function loadedInboxCards(hidden) {
    const root = hidden ? $("inbox-hidden-cards") : $("inbox-cards");
    const found = [];
    const isVisible = (item) => { let parent = item.parentNode; while (parent && parent !== root) { if ((parent.tagName === "DETAILS" || parent.tag === "details") && !parent.open) return false; parent = parent.parentNode; } return parent === root; };
    const walk = (item) => { if (item.faceId && item.selectionButton && item.hiddenFace === hidden && isVisible(item)) found.push(item); Array.from(item.children || []).forEach(walk); };
    Array.from(root.children || []).forEach(walk); return found;
  }
  function selectInboxRange(card, event) {
    if (!event.shiftKey || !(card.hiddenFace ? state.hiddenBatchMode : state.inboxBatchMode) || state.writing || state.pendingWrite || state.faceVisibilityBusy || state.groupSelectionPending) return false;
    const hidden = card.hiddenFace, set = hidden ? state.selectedHiddenFaces : state.selectedInboxFaces;
    const cards = loadedInboxCards(hidden);
    const key = "faces:" + (hidden ? "hidden:list" : "inbox:list"), from = cards.findIndex((item) => item.faceId === state.selectAnchors.get(key)), to = cards.indexOf(card);
    if (from < 0 || to < 0) { state.selectAnchors.set(key, card.faceId); return false; }
    const range = cards.slice(Math.min(from, to), Math.max(from, to) + 1);
    if (set.size + range.filter((item) => !set.has(item.faceId)).length > 500) { message("这次连选会超过 500 张脸，未更改已有选择。"); return true; }
    range.forEach((item) => { if (!set.has(item.faceId) && !hidden) { inboxFaceSnapshots.set(item.faceId, { ...item.face }); rememberInboxGroup(item.faceId, item.candidateGroup); } set.add(item.faceId); }); state.selectAnchors.set(key, card.faceId); renderFaceManagement(); return true;
  }
  function clearInboxSelection() {
    const hidden = Boolean(arguments[0]);
    if (!(hidden ? state.hiddenBatchMode : state.inboxBatchMode) || state.writing || state.pendingWrite || state.faceVisibilityBusy) return;
    state.groupSelectionEpoch = (state.groupSelectionEpoch || 0) + 1;
    const selected = hidden ? state.selectedHiddenFaces : state.selectedInboxFaces;
    if (!hidden) { selected.forEach((id) => inboxFaceSnapshots.delete(id)); inboxSelectedFaceGroups.clear(); } selected.clear();
    state.selectAnchors.delete("faces:" + (hidden ? "hidden:list" : "inbox:list")); renderFaceManagement();
  }
  async function editSelectedInbox(action) {
    if (state.writing || state.faceVisibilityBusy) return;
    const faces = Array.from(state.selectedInboxFaces).map(id => inboxFaceSnapshots.get(id));
    if (!faces.length || faces.length > 500 || faces.some(face => !face)) return;
    if (action === "assign") { editBatchFaces(faces); return; }
    if (!window.confirm(action === "unassign" ? "将所选脸移出人物？之后仍需整理。" : "恢复所选脸的自动判断？人工排除保留，不会立即重新检测。")) return;
    try { await mutate("/face-assignments/batch", { contract_version: "p3-face-correction-contracts.v1",
      items: faces.map(face => ({face_id:face.face_id, action, target_person_id:null, expected_revision:face.control_revision})) }, "POST", "已更正所选人脸"); }
    catch (error) { message(errorText(error)); }
  }
  async function submitInboxVisibility(hidden, requestedIgnoreState) {
    if (state.faceVisibilityBusy) return;
    const selected = hidden ? state.selectedInboxFaces : state.selectedHiddenFaces;
    if (!selected.size) return;
    if (selected.size > 500) { message("一次最多操作 500 张脸。"); return; }
    const ids = Array.from(selected), ignoreState = hidden
      ? (requestedIgnoreState === "EXCLUDED" ? "EXCLUDED" : "TEMPORARY") : "TEMPORARY";
    const action = !hidden ? "恢复" : ignoreState === "EXCLUDED" ? "明确排除" : "暂时忽略";
    const consequence = ignoreState === "EXCLUDED" && hidden ? "；这些脸将不再参与任何人物推荐" : "";
    if (!window.confirm("确定" + action + "所选 " + ids.length + " 张人脸吗" + consequence + "？")) return;
    const expanded = Array.from($("inbox-cards").children || []).filter((item) => item.groupKey && item.open).map((item) => item.groupKey);
    const expandedHidden = Array.from($("inbox-hidden-cards").children || []).filter((item) => item.groupKey && item.open).map((item) => item.groupKey);
    state.faceVisibilityBusy = true; renderFaceManagement();
    try {
      const result = await api("/faces/inbox/visibility", { face_ids: ids, hidden, ignore_state: ignoreState });
      selected.clear();
      if (hidden) { inboxFaceSnapshots.clear(); inboxSelectedFaceGroups.clear(); }
      if (state.libraryView === "faces") await loadInbox(false, expanded);
      if (state.inboxHiddenVisible) await loadHiddenFaces(false, expandedHidden);
      message("已" + action + " " + result.changed + " 张人脸。", true);
    } catch (error) { message(action + "人脸没有完成：" + errorText(error)); }
    finally { state.faceVisibilityBusy = false; renderFaceManagement(); }
  }
  function requestedPersonId() {
    const search = typeof window !== "undefined" && window.location ? window.location.search : "";
    const value = new URLSearchParams(search || "").get("person_id");
    if (!value || !/^[1-9]\d*$/.test(value)) return null;
    const id = Number(value);
    return Number.isSafeInteger(id) ? id : null;
  }
  function photoReturnRequested() {
    const search = typeof window !== "undefined" && window.location ? window.location.search : "";
    return new URLSearchParams(search || "").get("from_photo") === "photo";
  }
  async function openPersonById(personId, options) {
    options = options || {};
    const seq = ++state.linkSeq;
    state.deepLinked = !options.historyEntryId;
    $("list-note").textContent = "正在打开这个人的照片……";
    try {
      // Read the existing bounded album projection once: it resolves aliases and
      // supplies the effective display avatar without persisting an automatic cover.
      const page = await api("/persons/" + encodeURIComponent(personId) + "/photos?limit=1");
      if (seq !== state.linkSeq) return;
      if (!page || !page.person || !Number.isSafeInteger(Number(page.person.person_id)) || Number(page.person.person_id) <= 0) {
        throw new Error("人物相册摘要无效");
      }
      openAlbum(page.person, { historyEntryId: options.historyEntryId });
    } catch (error) {
      if (seq !== state.linkSeq) return;
      state.deepLinked = false;
      $("library").hidden = false;
      $("album").hidden = true;
      loadPeople(false);
      message("无法打开人物照片：" + errorText(error));
    }
  }
  function clearPersonRoute() {
    const url = new URL(window.location.href);
    url.searchParams.delete("person_id");
    url.searchParams.delete("from_photo");
    window.history.replaceState(null, "", url.pathname + url.search + url.hash);
  }
  async function loadPeople(more) {
    if (!peopleDirectoryActive()) { state.peopleRefreshPending = true; return false; }
    if (more && state.busy.has("people")) return;
    const values = peopleValues(), binding = JSON.stringify(values);
    if (!more && state.peopleLoadPromise && state.peopleLoadBinding === binding) return state.peopleLoadPromise;
    const seq = ++state.listSeq; state.busy.add("people"); $("more").disabled = true;
    const sameView = binding === state.peopleBinding;
    const append = Boolean(more && state.listCursor && sameView);
    if (!append) state.selectAnchors.delete("people:" + String(state.hiddenView) + ":" + binding);
    const restore = !more ? state.peopleRestore : null;
    if (!more) state.peopleRestore = null;
    const pageCount = restore ? restore.pages : append ? 1 : sameView ? Math.min(3, Math.max(1, state.peoplePages)) : 1;
    const resetDeepPosition = !append && sameView && state.peoplePages > pageCount;
    const position = restore ? restore.position : sameView && !resetDeepPosition ? captureLibraryPosition() : null;
    if (resetDeepPosition && window.scrollTo) window.scrollTo(0, 0);
    if (!append && state.peoplePager) state.peoplePager.reset();
    $("people-retry").hidden = true;
    if (more && state.listCursor) values.cursor = state.listCursor;
    if (!sameView) { delete values.cursor; state.listCursor = null; }
    $("list-note").textContent = "正在找人物……";
    const loading = (async () => { try {
      const page = await readLoadedPages("/persons/browse", values, "persons", pageCount, () => seq === state.listSeq);
      if (!page) return false;
      $("people-retry").hidden = true;
      if (!append) reconcilePeopleCards(page.persons || [], seq);
      else {
        const existing = new Set(Array.from($("cards").children).map((card) => Number(card.personId)));
        page.persons.forEach((person, index) => {
          const id = Number(person.person_id);
          if (!Number.isSafeInteger(id) || id <= 0 || existing.has(id)) return;
          const card = createPersonCard(person, $("cards").children.length + index);
          $("cards").append(card); existing.add(id);
        });
      }
      state.peopleBinding = binding; state.peoplePages = append ? state.peoplePages + page.loadedPages : page.loadedPages;
      state.peopleLastLoadedAt = Date.now(); state.peopleRefreshPending = false;
      if (Number.isSafeInteger(page.total) && page.total >= 0) {
        const label = state.hiddenView ? (state.ignoreState === "EXCLUDED" ? "明确排除" : "暂时忽略") : state.organize ? "未命名人物" : "人物";
        $("list-count").textContent = label + " " + page.total + " 人";
        $("list-count").hidden = false;
      } else {
        $("list-count").textContent = "";
        $("list-count").hidden = true;
      }
      syncPeopleCards();
      state.listCursor = page.next_cursor; state.peopleHasMore = Boolean(page.has_more && page.next_cursor); $("more").hidden = !state.peopleHasMore;
      $("list-note").textContent = $("cards").children.length ? (resetDeepPosition ? "列表已刷新到可信首屏；继续向下滚动浏览后续人物。" : state.hiddenView ? (state.ignoreState === "EXCLUDED" ? "明确排除的人物；不会参与人物推荐，可多选后恢复。" : "暂时忽略的人物；可多选后恢复。") : state.organize ? "未命名的人：点开看看，给熟悉的人取名。" : "点一个人，查看全部照片。") : (values.collection_state === "none" ? "当前没有尚未加入合集的人物" : values.q ? (state.organize ? "当前筛选下没有找到未命名人物。" : "没有找到这个名字；可切换到‘待整理’查看未命名人物。") : state.hiddenView ? (state.ignoreState === "EXCLUDED" ? "没有明确排除的人物。" : "没有暂时忽略的人物。") : state.organize ? "未命名分组已整理完。" : "还没有命名的人。导入照片并完成人脸分析后，可切换到‘待整理’给熟悉的人取名。" );
      restoreLibraryPosition(position); syncDirectoryPagers(); return true;
    } catch (error) { if (seq === state.listSeq) { $("list-note").textContent = "人物列表加载失败：" + errorText(error); $("people-retry").hidden = false; } return false; }
    finally { if (seq === state.listSeq) { state.busy.delete("people"); $("more").disabled = false; }
      syncDirectoryPagers();
      if (state.peopleLoadPromise === loading) { state.peopleLoadPromise = null; state.peopleLoadBinding = null; } }
    })();
    state.peopleLoadPromise = loading; state.peopleLoadBinding = binding;
    return loading;
  }
  async function loadCollections(more, force) {
    if (!more && !force && state.collectionListLoaded && !state.collectionListDirty) return true;
    if (state.collectionListPromise) return state.collectionListPromise;
    if (more && (!state.collectionListCursor || !state.collectionsHasMore)) return true;
    const seq = ++state.collectionListSeq;
    if (!more) {
      state.collectionsHasMore = false; state.collectionListCursor = null;
      if (state.collectionPager) state.collectionPager.reset();
    }
    const values = { limit: 40 }; if (more) values.cursor = state.collectionListCursor;
    $("collections-note").textContent = "正在加载合集……";
    $("collections-retry").hidden = true;
    const loading = (async () => {
      try {
        const page = await api("/persons/collections" + params(values)); if (seq !== state.collectionListSeq) return false;
        const select = $("collection-choice"), faceSelect = $("inbox-collection-choice"), old = select.value || faceSelect.value;
        if (!more) {
          $("collections").replaceChildren();
          select.replaceChildren(Object.assign(node("option", "选择合集"), { value: "" }));
          faceSelect.replaceChildren(Object.assign(node("option", "选择合集"), { value: "" }));
          state.collectionById.clear();
        }
        const existing = new Set(Array.from($("collections").children).map((card) => String(card.dataset.collectionId || "")));
        (page.collections || []).forEach((collection) => {
          const id = String(collection.collection_id);
          state.collectionById.set(String(collection.collection_id), collection);
          if (existing.has(id)) return;
          existing.add(id);
          const option = node("option", collection.name + "（" + collection.member_count + " 个人物 · " + Number(collection.face_member_count || 0) + " 张脸 · " + collection.photo_count + " 张照片）"); option.value = String(collection.collection_id); select.append(option);
          const faceOption = node("option", option.textContent); faceOption.value = option.value; faceSelect.append(faceOption);
          const card = node("article", undefined, "pa-collection-card");
          card.dataset.collectionId = id;
          const open = button(collection.name + " · " + collection.member_count + " 个人物 · " + Number(collection.face_member_count || 0) + " 张脸 · " + collection.photo_count + " 张照片", () => openCollection(collection), "pa-collection-open");
          if (window.AIPhotoInfo && window.AIPhotoInfo.wholeCard) window.AIPhotoInfo.wholeCard(card, open);
          card.append(open);
          card.append(button("改名", () => renameCollection(collection), "pa-collection-action"));
          card.append(button("删除", () => deleteCollection(collection), "pa-collection-action"));
          $("collections").append(card);
        });
        if (old) { select.value = old; faceSelect.value = old; }
        state.collectionListCursor = page.next_cursor; state.collectionsHasMore = Boolean(page.has_more && page.next_cursor);
        state.collectionListLoaded = true; state.collectionListDirty = false;
        $("collections-more").hidden = !state.collectionsHasMore;
        $("collections-note").textContent = "";
        syncDirectoryPagers(); return true;
      } catch (error) {
        if (seq === state.collectionListSeq) {
          $("collections-note").textContent = "合集列表加载失败：" + errorText(error);
          $("collections-retry").hidden = false;
        }
        return false;
      } finally {
        if (state.collectionListPromise === loading) state.collectionListPromise = null;
        syncDirectoryPagers();
      }
    })();
    state.collectionListPromise = loading;
    return loading;
  }
  async function ensureAllCollectionsLoaded() {
    if ((!state.collectionListLoaded || state.collectionListDirty) && !(await loadCollections(false))) return false;
    while (state.collectionListCursor) if (!(await loadCollections(true))) return false;
    return true;
  }
  async function loadCollectionChoices() {
    const view = state.libraryView;
    const loaded = await ensureAllCollectionsLoaded();
    const visible = !$("library").hidden && view === state.libraryView
      && (!$("collection-choice").hidden || !$("inbox-collection-choice").hidden);
    const failed = "合集选项加载失败，请再次点选合集重试。";
    // A navigation-cancelled request is not a failed load. Directory errors also
    // need a visible explanation when only its batch selector is on screen.
    if (!loaded && visible && !$("collections-retry").hidden) message(failed);
    else if (loaded && visible && $("status").textContent === failed) message("合集选项已加载。", true);
    return loaded;
  }
  function reloadCollections() {
    state.collectionListSeq++;
    state.collectionListPromise = null;
    return loadCollections(false, true);
  }
  function refreshCollectionsIfUsed() {
    return state.collectionListLoaded || !$("collections-panel").hidden
      ? reloadCollections()
      : Promise.resolve(true);
  }
  async function createCollection(nameValue) {
    const name = nameValue === undefined ? window.prompt("合集名称（最多 80 个字符）") : nameValue;
    if (name === null || name === undefined) return null;
    try {
      const result = await api("/persons/collections", { name });
      await reloadCollections(); return result.collection;
    } catch (error) { message("新建合集失败：" + errorText(error)); return null; }
  }
  async function renameCollection(collection) {
    if (state.writing || state.pendingWrite || state.collectionPeopleBusy || state.collectionActionBusy) return;
    if (state.collectionPeopleManage && state.collection && collection && state.collection.collection_id === collection.collection_id) finishCollectionPeopleManagement();
    const name = window.prompt("合集名称", collection.name); if (name === null) return;
    state.collectionActionBusy = true; updateCollectionSelection();
    try {
      const result = await api(collectionPath(collection), { name }, "PATCH");
      await refreshCollectionsIfUsed();
      if (state.collection && state.collection.collection_id === collection.collection_id) { state.collection = { ...state.collection, ...result.collection }; collectionHeading(); }
      await loadPeople(false); notifyPeopleChanged();
    } catch (error) { message("改名失败：" + errorText(error)); }
    finally { state.collectionActionBusy = false; updateCollectionSelection(); }
  }
  async function deleteCollection(collection) {
    if (state.writing || state.pendingWrite || state.collectionPeopleBusy || state.collectionActionBusy) return;
    if (state.collectionPeopleManage && state.collection && collection && state.collection.collection_id === collection.collection_id) finishCollectionPeopleManagement();
    if (!window.confirm("删除合集“" + collection.name + "”？只删除合集和成员关系。")) return;
    state.collectionActionBusy = true; updateCollectionSelection();
    try { await api(collectionPath(collection), {}, "DELETE"); await refreshCollectionsIfUsed();
      if (state.collection && state.collection.collection_id === collection.collection_id) backToLibrary();
      else await loadPeople(false);
      notifyPeopleChanged();
    } catch (error) { message("删除合集失败：" + errorText(error)); }
    finally { state.collectionActionBusy = false; updateCollectionSelection(); }
  }
  function collectionHeading() {
    updateDirectoryBackLabel();
    if (typeof window !== "undefined" && window.AIPersonTools) window.AIPersonTools.hideFaces();
    document.getElementById("pt-organize").hidden = true;
    $("person-tools-menu").hidden = true;
    $("title").textContent = state.collection.name;
    $("album-kind").textContent = "人物合集";
    $("album-avatar").replaceChildren(node("span", "人物合集", "pa-collection-badge"));
    $("album-note").textContent = Number(state.collection.member_count || 0) + " 个人物 · " + Number(state.collection.face_member_count || 0) + " 张单独收录的人脸 · " + Number(state.collection.photo_count || 0) + " 张去重照片。人物成员显示在“人物”页；这里仅显示单独选中的人脸。按脸收录只保存这张脸所在的照片。";
    $("name").hidden = true; $("merge").hidden = true; $("cover").hidden = true;
    $("search-photos").hidden = true; $("collection-view-controls").hidden = false;
    refreshSearchScopeAction();
  }
  function finishCollectionPeopleManagement() {
    if (state.collectionPeopleBusy || state.writing || state.pendingWrite) return false;
    if (state.collection) state.selectAnchors.delete("collection:" + state.collection.collection_id + ":" + state.collection.instance_token);
    state.collectionPeopleManage = false; state.collectionSelectedPeople.clear(); updateCollectionSelection(); return true;
  }
  function cancelInboxReadsForAlbum() {
    state.inboxReadController?.abort(); state.hiddenReadController?.abort(); state.inboxSummaryController?.abort(); state.inboxSummarySeq++;
    state.inboxGroupController?.abort(); state.hiddenGroupController?.abort();
    if (state.libraryView === "faces" || (state.libraryView === "ignored" && state.ignoredObject === "faces")) state.peopleRefreshPending = true;
    state.inboxSeq++; state.hiddenFaceSeq++;
    state.inboxGroupSeq = (state.inboxGroupSeq || 0) + 1; state.hiddenGroupSeq = (state.hiddenGroupSeq || 0) + 1;
    state.busy.delete("inbox"); state.busy.delete("hidden-faces");
    $("inbox-more").disabled = false; $("inbox-previous").disabled = false;
    $("inbox-hidden-more").disabled = false; $("inbox-hidden-previous").disabled = false;
  }
  function openCollection(collection) {
    if (state.writing || state.pendingWrite || state.collectionActionBusy || state.collectionPeopleBusy) return;
    state.albumViewSeq = (state.albumViewSeq || 0) + 1;
    if (!$('library').hidden) { state.libraryPosition = captureLibraryPosition(); cancelInboxReadsForAlbum(); }
    resetCollectionFaces();
    state.returnCollection = null; state.collectionSeq++; state.busy.delete("collectionPeopleLoad");
    state.collection = collection; state.person = null; state.collectionMode = "photos"; state.collectionPeopleCursor = null; state.collectionSelectedPeople.clear(); state.collectionPeopleManage = false; state.collectionRemoveUnknown = false; state.collectionPeopleStale = false;
    state.coverMode = false; state.searching = false; $("library").hidden = true; $("album").hidden = false;
    $("collection-people").hidden = true; $("collection-people-actions").hidden = true; $("collection-people-more").hidden = true; $("collection-face-section").hidden = true; $("photos").hidden = false; $("photos-more").hidden = false;
    $("collection-photos-tab").setAttribute("aria-pressed", "true"); $("collection-people-tab").setAttribute("aria-pressed", "false");
    collectionHeading(); loadPhotos(false); syncDirectoryPagers(); $("back").focus();
  }
  function selectCollectionPersonRange(card) {
    if (!state.collection || state.writing || state.pendingWrite || state.collectionPeopleBusy || state.collectionActionBusy || state.collectionRemoveUnknown || state.collectionPeopleStale) return true;
    const collection = state.collection;
    const key = "collection:" + collection.collection_id + ":" + collection.instance_token;
    const cards = Array.from($("collection-people").children).filter((item) => Number.isSafeInteger(item.personId));
    const from = cards.findIndex((item) => item.personId === state.selectAnchors.get(key)), to = cards.indexOf(card);
    if (to < 0) return true;
    const range = from < 0 ? [card] : cards.slice(Math.min(from, to), Math.max(from, to) + 1);
    if (state.collectionSelectedPeople.size + range.filter((item) => !state.collectionSelectedPeople.has(item.personId)).length > 500) {
      updateCollectionSelection(); message("这次连选会超过 500 个人物，未更改已有选择。"); return true;
    }
    range.forEach((item) => state.collectionSelectedPeople.add(item.personId));
    state.selectAnchors.set(key, card.personId); updateCollectionSelection(); return true;
  }
  function activateCollectionPerson(card, collection, event) {
    if (state.collectionPeopleBusy || state.collectionActionBusy || state.collectionRemoveUnknown || state.collectionPeopleStale || state.writing || state.pendingWrite) return;
    if (!state.collectionPeopleManage) { state.returnCollection = collection; openAlbum(card.latestPerson); return; }
    if (event && event.shiftKey) { selectCollectionPersonRange(card); return; }
    if (state.collectionSelectedPeople.has(card.personId)) state.collectionSelectedPeople.delete(card.personId);
    else if (state.collectionSelectedPeople.size >= 500) { message("一次最多选择 500 个人物。"); return; }
    else state.collectionSelectedPeople.add(card.personId);
    state.selectAnchors.set("collection:" + collection.collection_id + ":" + collection.instance_token, card.personId);
    updateCollectionSelection();
  }
  function resetCollectionFaces() {
    // A late response from the previous collection must not repopulate this view.
    state.collectionFaceSeq = (state.collectionFaceSeq || 0) + 1;
    state.busy.delete("collectionFacesLoad");
    state.selectedCollectionFaces.clear(); state.collectionFaceLoadedIds = [];
    state.collectionFaceCursor = null; state.collectionFaceHasMore = false; state.collectionFaceAnchor = null;
    state.collectionFacesManage = false; state.collectionFacesStale = false;
    state.collectionFaceCards = new Map();
    $("collection-face-section").open = false;
    $("collection-faces").replaceChildren(); $("collection-faces-note").textContent = "";
    $("collection-faces-more").hidden = true; $("collection-faces-retry").hidden = true;
    updateCollectionFaceSelection();
  }
  function collectionFaceCard(face) {
    const card = node("article", undefined, "pa-person-card pa-collection-face-card");
    card.faceId = String(face.face_id); card.dataset.faceId = card.faceId; card.dataset.collectionFace = "true";
    const description = face.candidate ? "建议归入 " + face.candidate.name
      : face.assigned_person ? "已归属 " + face.assigned_person.name : "单独收录的人脸";
    card.title = description; card.setAttribute("aria-label", description);
    const image = face.thumbnail_url || null;
    const avatarPicture = picture(image, face.status === "CURRENT" ? "单独收录的人脸" : "原照片，等待人脸重新关联", "pa-avatar");
    avatarPicture.tabIndex = 0; avatarPicture.setAttribute("role", "button"); avatarPicture.setAttribute("aria-label", "打开人脸来源照片");
    avatarPicture.addEventListener("keydown", (event) => {
      if (event.key !== "Enter" && event.key !== " ") return;
      event.preventDefault();
      if (!state.writing && !state.pendingWrite && !state.collectionPeopleBusy && !state.collectionFacesStale) preview(Number(face.asset_id), avatarPicture, face);
    });
    card.avatarPicture = avatarPicture; card.append(avatarPicture);
    if (face.assigned_person) card.append(node("strong", "已归属 " + face.assigned_person.name));
    if (face.status !== "CURRENT") {
      const statusText = face.status === "NEEDS_REASSOCIATION" ? "待重新关联；已保留照片，不会指向其他人脸"
        : face.status === "SOURCE_MISSING" ? "来源不可用；收录锚点仍保留" : "照片内容已变化；收录暂不显示";
      card.append(node("span", statusText, "hint"));
    }
    if (face.ignore_state) card.append(node("span", face.ignore_state === "EXCLUDED" ? "明确排除" : "暂时忽略", "hint"));
    const choose = node("input"); choose.type = "checkbox"; choose.className = "pt-person-checkbox";
    choose.hidden = !state.collectionFacesManage; choose.checked = state.selectedCollectionFaces.has(card.faceId);
    choose.setAttribute("aria-label", "选择单独收录的人脸");
    choose.disabled = !state.collectionFacesManage || state.collectionPeopleBusy || state.collectionFacesStale || state.writing || Boolean(state.pendingWrite);
    choose.addEventListener("click", (event) => {
      event.stopPropagation();
      if (event.shiftKey) { event.preventDefault(); selectCollectionFaceRange(card.faceId); setTimeout(updateCollectionFaceSelection, 0); }
    });
    choose.addEventListener("change", () => {
      if (!state.collectionFacesManage || state.collectionPeopleBusy || state.collectionFacesStale || state.busy.has("collectionFacesLoad") || state.writing || state.pendingWrite) return;
      if (choose.checked) {
        if (!state.selectedCollectionFaces.has(card.faceId) && state.selectedCollectionFaces.size >= 500) {
          message("一次最多选择 500 张脸。"); choose.checked = false; return;
        }
        state.selectedCollectionFaces.add(card.faceId);
      } else state.selectedCollectionFaces.delete(card.faceId);
      state.collectionFaceAnchor = card.faceId; updateCollectionFaceSelection();
    });
    card.selectionBox = choose; card.append(choose);
    card.addEventListener("click", (event) => {
      if (event.target === choose) return;
      if (state.writing || state.pendingWrite || state.collectionPeopleBusy || state.collectionFacesStale) return;
      if (state.collectionFacesManage && contains(avatarPicture, event.target)) { preview(Number(face.asset_id), avatarPicture, face); return; }
      if (state.collectionFacesManage) {
        if (event.shiftKey) selectCollectionFaceRange(card.faceId);
        else toggleCollectionFace(card.faceId);
      } else preview(Number(face.asset_id), event.currentTarget, face);
    });
    return card;
  }
  function toggleCollectionFace(faceId) {
    if (!state.collectionFacesManage || state.collectionFacesStale || state.collectionPeopleBusy || state.busy.has("collectionFacesLoad") || state.writing || state.pendingWrite) return;
    const id = String(faceId);
    if (state.selectedCollectionFaces.has(id)) state.selectedCollectionFaces.delete(id);
    else if (state.selectedCollectionFaces.size >= 500) { message("一次最多选择 500 张脸。"); return; }
    else state.selectedCollectionFaces.add(id);
    state.collectionFaceAnchor = id; updateCollectionFaceSelection();
  }
  function selectCollectionFaceRange(faceId) {
    if (!state.collectionFacesManage || state.collectionFacesStale || state.collectionPeopleBusy || state.busy.has("collectionFacesLoad") || state.writing || state.pendingWrite) return;
    const ids = state.collectionFaceLoadedIds, to = ids.indexOf(String(faceId));
    if (to < 0) return;
    const from = ids.indexOf(String(state.collectionFaceAnchor || ""));
    const range = from < 0 ? [String(faceId)] : ids.slice(Math.min(from, to), Math.max(from, to) + 1);
    if (state.selectedCollectionFaces.size + range.filter((id) => !state.selectedCollectionFaces.has(id)).length > 500) {
      message("Shift 连选会超过 500 张脸，未更改已有选择。"); return;
    }
    range.forEach((id) => state.selectedCollectionFaces.add(id)); state.collectionFaceAnchor = String(faceId);
    updateCollectionFaceSelection();
  }
  async function loadCollectionFaces(more, parentCollection) {
    const collection = parentCollection || state.collection;
    if (!collection || state.busy.has("collectionFacesLoad") || (more && (!state.collectionFaceCursor || !state.collectionFaceHasMore || state.collectionFacesStale))) return false;
    const seq = (state.collectionFaceSeq || 0) + 1; state.collectionFaceSeq = seq;
    if (!more) {
      state.collectionFaceCursor = null; state.collectionFaceHasMore = false; state.collectionFaceLoadedIds = [];
      state.collectionFaceCards = new Map(); state.selectedCollectionFaces.clear(); state.collectionFaceAnchor = null;
      $("collection-faces").replaceChildren(); $("collection-faces-retry").hidden = true;
    }
    const values = { limit: 40 }; if (more) values.cursor = state.collectionFaceCursor;
    state.busy.add("collectionFacesLoad"); updateCollectionFaceSelection(); $("collection-faces-note").textContent = "正在加载单独收录的人脸……";
    try {
      const page = await api(collectionPath(collection, "/faces") + params(values));
      if (seq !== state.collectionFaceSeq || !state.collection || state.collection.instance_token !== collection.instance_token) return false;
      if (Number(state.collection.revision) !== Number(collection.revision)
          || !page.collection || Number(page.collection.collection_id) !== Number(collection.collection_id)
          || page.collection.instance_token !== collection.instance_token || Number(page.collection.revision) !== Number(collection.revision)) {
        state.collectionFacesStale = true; state.collectionFacesManage = false; state.selectedCollectionFaces.clear();
        $("collection-faces").replaceChildren(); $("collection-faces-note").textContent = "合集版本已变化，请刷新后重新选择。";
        updateCollectionFaceSelection(); return false;
      }
      for (const face of page.faces || []) {
        const id = String(face.face_id); if (state.collectionFaceLoadedIds.includes(id)) continue;
        state.collectionFaceLoadedIds.push(id);
        const card = collectionFaceCard(face);
        state.collectionFaceCards.set(id, card);
        $("collection-faces").append(card);

      }
      state.collectionFaceCursor = page.next_cursor; state.collectionFaceHasMore = Boolean(page.has_more && page.next_cursor);
      state.collectionFacesStale = false;
      $("collection-faces-more").hidden = !state.collectionFaceHasMore;
      $("collection-faces-note").textContent = Number(state.collection.face_member_count || 0) + " 张脸 · 建议仅供参考，不会更改人脸归属。";
      updateCollectionFaceSelection(); return true;
    } catch (error) {
      if (seq === state.collectionFaceSeq) {
        if (error.status === 409) { state.collectionFacesStale = true; state.collectionFacesManage = false; state.selectedCollectionFaces.clear(); }
        $("collection-faces-note").textContent = "已收录人脸加载失败：" + errorText(error);
        if (!more) $("collection-faces-retry").hidden = false;
      }
      return false;
    } finally { if (seq === state.collectionFaceSeq) { state.busy.delete("collectionFacesLoad"); updateCollectionFaceSelection(); } }
  }
  async function reloadCollectionSummary(collection, isCurrent) {
    // Read only this collection's authoritative summary, including the distinct
    // photo count; removing two faces need not remove two photos.
    const page = await api(collectionPath(collection));
    if (isCurrent && !isCurrent()) return null;
    let current = page.collection;
    if (!current || Number(current.collection_id) !== Number(collection.collection_id)
        || current.instance_token !== collection.instance_token) throw new Error("合集实例已变化");
    const id = String(collection.collection_id), cached = state.collectionById.get(id);
    // Existing card actions close over this object, so keep that identity current.
    if (cached && cached.instance_token === current.instance_token) { Object.assign(cached, current); current = cached; }
    state.collectionById.set(id, current);
    const counts = current.member_count + " 个人物 · " + Number(current.face_member_count || 0) + " 张脸 · " + current.photo_count + " 张照片";
    const card = Array.from($("collections").children).find(item => item.dataset.collectionId === id);
    if (card) card.children[0].textContent = current.name + " · " + counts;
    ["collection-choice", "inbox-collection-choice"].forEach(selectId => {
      const option = Array.from($(selectId).children).find(item => item.value === id);
      if (option) option.textContent = current.name + "（" + counts + "）";
    });
    return current;
  }
  async function reloadCollectionFaces() {
    if (!state.collection || state.collectionPeopleBusy || state.busy.has("collectionFacesLoad") || state.writing || state.pendingWrite) return false;
    const collection = state.collection;
    state.collectionPeopleBusy = true; state.collectionFacesManage = false; state.selectedCollectionFaces.clear();
    updateCollectionFaceSelection();
    try {
      const current = await reloadCollectionSummary(collection);
      if (!state.collection || state.collection.instance_token !== collection.instance_token) return false;
      state.collection = current; state.collectionById.set(String(current.collection_id), current);
      collectionHeading(); state.collectionFacesStale = false;
      if (!(await loadCollectionFaces(false))) { state.collectionFacesStale = true; return false; }
      return true;
    } catch (error) {
      state.collectionFacesStale = true;
      message("刷新合集人脸失败，请返回合集列表核对后重试：" + errorText(error)); return false;
    } finally { state.collectionPeopleBusy = false; updateCollectionFaceSelection(); }
  }
  function updateCollectionFaceSelection() {
    const managing = state.collectionFacesManage;
    const busy = state.writing || Boolean(state.pendingWrite) || state.collectionPeopleBusy || state.collectionFacesStale || state.busy.has("collectionFacesLoad");
    $("collection-faces-manage").textContent = managing ? "完成管理人脸" : "管理已收录人脸";
    $("collection-faces-manage").setAttribute("aria-pressed", String(managing));
    $("collection-faces-manage").disabled = busy;
    $("collection-faces-selected").hidden = !managing;
    $("collection-faces-selected").textContent = "已选 " + state.selectedCollectionFaces.size + " 张脸";
    ["collection-faces-select-loaded", "collection-faces-clear", "collection-faces-remove"].forEach((id) => { $(id).hidden = !managing; });
    $("collection-faces-reload").hidden = !state.collectionFacesStale;
    $("collection-faces-reload").disabled = state.collectionPeopleBusy || state.busy.has("collectionFacesLoad");
    $("collection-faces-remove").disabled = busy || !state.selectedCollectionFaces.size;
    $("collection-faces-select-loaded").disabled = busy;
    $("collection-faces-clear").disabled = busy;
    Array.from((state.collectionFaceCards || new Map()).values()).forEach((card) => {
      const selected = state.selectedCollectionFaces.has(String(card.faceId));
      card.selectionBox.hidden = !managing; card.selectionBox.checked = selected; card.selectionBox.disabled = !managing || busy;
      card.setAttribute("data-selected", String(selected));
    });
  }
  function selectLoadedCollectionFaces() {
    if (!state.collectionFacesManage || state.collectionFacesStale || state.collectionPeopleBusy || state.busy.has("collectionFacesLoad") || state.writing || state.pendingWrite) return;
    const unselected = state.collectionFaceLoadedIds.filter((id) => !state.selectedCollectionFaces.has(id));
    if (state.selectedCollectionFaces.size + unselected.length > 500) { message("全选已加载的人脸会超过 500 张，未更改已有选择。"); return; }
    unselected.forEach((id) => state.selectedCollectionFaces.add(id)); updateCollectionFaceSelection();
  }
  async function removeCollectionFaceSelection() {
    if (!state.collection || !state.collectionFacesManage || !state.selectedCollectionFaces.size || state.collectionFacesStale || state.collectionPeopleBusy || state.busy.has("collectionFacesLoad") || state.writing || state.pendingWrite) return;
    const ids = Array.from(state.selectedCollectionFaces); if (ids.length > 500) { message("一次最多移出 500 张脸。"); return; }
    if (!window.confirm("只从这个合集移出所选 " + ids.length + " 张脸？人脸归属和忽略状态保持不变。")) return;
    const collection = state.collection; let removed = false;
    state.collectionPeopleBusy = true; updateCollectionFaceSelection();
    try {
      const result = await api(collectionPath(collection, "/faces"), { action: "remove", face_ids: ids, expected_revision: Number(collection.revision) });
      removed = true; state.selectedCollectionFaces.clear();
      state.collection = { ...collection, revision: result.revision };
      state.collection = await reloadCollectionSummary(state.collection); collectionHeading();
      if (!(await loadCollectionFaces(false))) {
        state.collectionFacesStale = true;
        message("人脸已移出，但列表和计数刷新失败，请刷新人脸核对后再操作。"); return;
      }
      message("已移出所选人脸收录；人物归属和忽略状态未改变。", true);
    } catch (error) {
      state.collectionFacesStale = true;
      message((removed ? "人脸已移出，但列表和计数刷新失败，请刷新人脸核对：" : "移出人脸结果未确认，请刷新人脸核对：") + errorText(error));
    }
    finally { state.collectionPeopleBusy = false; updateCollectionFaceSelection(); }
  }
  async function loadCollectionPeople(more, parentCollection) {
    const collection = parentCollection || state.collection;
    if (!collection || state.busy.has("collectionPeopleLoad") || (more && (!state.collectionPeopleCursor || !state.collectionPeopleHasMore))) return false;
    if (!more) state.selectAnchors.delete("collection:" + collection.collection_id + ":" + collection.instance_token);
    const seq = ++state.collectionSeq, requestRevision = Number(collection.revision);
    const values = { limit: 40 }; if (more) values.cursor = state.collectionPeopleCursor;
    else { $("collection-people").replaceChildren(); $("collection-people-retry").hidden = true; state.collectionPeopleCursor = null; state.collectionPeopleHasMore = false; if (state.collectionPeoplePager) state.collectionPeoplePager.reset(); }
    state.busy.add("collectionPeopleLoad"); syncDirectoryPagers();
    try {
      const page = await api(collectionPath(collection, "/people") + params(values));
      const current = state.collection || state.returnCollection;
      if (seq !== state.collectionSeq || !current) return false;
      if (current.collection_id !== collection.collection_id || current.instance_token !== collection.instance_token) {
        state.collectionSelectedPeople.clear(); state.collectionPeopleManage = false; state.collectionPeopleStale = true;
        state.selectAnchors.delete("collection:" + collection.collection_id + ":" + collection.instance_token);
        state.collectionPeopleHasMore = false; updateCollectionSelection(); message("合集实例已变化，请刷新合集人物后重试。"); return false;
      }
      if (Number(current.revision) !== requestRevision) return false;
      const returnedCollection = page.collection;
      if (!returnedCollection || Number(returnedCollection.collection_id) !== Number(collection.collection_id)
          || returnedCollection.instance_token !== collection.instance_token) {
        state.collectionSelectedPeople.clear(); state.collectionPeopleManage = false; state.collectionPeopleStale = true;
        state.selectAnchors.delete("collection:" + collection.collection_id + ":" + collection.instance_token);
        $("collection-people").replaceChildren(); state.collectionPeopleHasMore = false; message("合集实例已变化，请刷新合集人物后重试。"); updateCollectionSelection(); return false;
      }
      if (Number(returnedCollection.revision) !== requestRevision) {
        if (state.collection) state.collection = { ...current, ...returnedCollection };
        else state.returnCollection = { ...current, ...returnedCollection };
        state.collectionSelectedPeople.clear(); state.collectionPeopleManage = false;
        state.selectAnchors.delete("collection:" + collection.collection_id + ":" + collection.instance_token);
        state.collectionPeopleStale = true; state.collectionPeopleCursor = null; state.collectionPeopleHasMore = false;
        $("collection-people").replaceChildren();
        message("合集人物版本已变化，请刷新后重新选择。"); updateCollectionSelection(); return false;
      }
      state.collectionPeopleStale = false;
      const existingPeople = new Set(Array.from($("collection-people").children).map((card) => Number(card.personId)));
      (page.people || []).forEach((person) => {
        const card = node("div", undefined, "pa-person-card"); card.tabIndex = 0; card.setAttribute("role", "button");
        const id = Number(person.person_id), selected = state.collectionSelectedPeople.has(id);
        if (!Number.isSafeInteger(id) || id <= 0 || existingPeople.has(id)) return;
        existingPeople.add(id);
        card.personId = id; card.latestPerson = person;
        const choose = node("input"); choose.type = "checkbox"; choose.className = "pt-person-checkbox";
        choose.setAttribute("aria-label", "选择人物“" + name(person) + "”移出合集");
        choose.checked = selected; choose.hidden = !state.collectionPeopleManage;
        choose.disabled = !state.collectionPeopleManage || state.writing || Boolean(state.pendingWrite) || state.collectionPeopleBusy || state.collectionActionBusy || state.collectionRemoveUnknown || state.collectionPeopleStale;
        choose.addEventListener("click", (event) => {
          event.stopPropagation();
          if (state.writing || state.pendingWrite || state.collectionPeopleBusy || state.collectionActionBusy || state.collectionRemoveUnknown || state.collectionPeopleStale) {
            event.preventDefault(); setTimeout(updateCollectionSelection, 0); return;
          }
          if (event.shiftKey) {
            event.preventDefault(); selectCollectionPersonRange(card); setTimeout(updateCollectionSelection, 0);
          }
        });
        choose.addEventListener("change", () => {
          if (!state.collectionPeopleManage || state.writing || state.pendingWrite || state.collectionPeopleBusy || state.collectionActionBusy || state.collectionRemoveUnknown || state.collectionPeopleStale) { updateCollectionSelection(); return; }
          if (choose.checked) {
            if (!state.collectionSelectedPeople.has(id) && state.collectionSelectedPeople.size >= 500) { message("一次最多选择 500 个人物。"); updateCollectionSelection(); return; }
            state.collectionSelectedPeople.add(id);
          } else state.collectionSelectedPeople.delete(id);
          state.selectAnchors.set("collection:" + collection.collection_id + ":" + collection.instance_token, id); updateCollectionSelection();
        });
        card.selectionBox = choose;
        card.addEventListener("click", (event) => { if (event.target !== choose) activateCollectionPerson(card, collection, event); });
        card.addEventListener("keydown", (event) => {
          if (event.target === card && (event.key === "Enter" || event.key === " ")) { event.preventDefault(); activateCollectionPerson(card, collection, event); }
        });
        card.avatarPicture = picture(person.thumbnail_url, name(person), "pa-avatar");
        card.personName = node("strong", name(person)); card.personCount = node("span", person.asset_count + " 张照片", "hint");
        card.collectionLabels = node("span", undefined, "pa-person-collections");
        card.selectionHint = node("span", state.collectionPeopleManage ? (selected ? "已选择" : "点按选择") : "", "hint pa-person-selection");
        card.selectionHint.hidden = !state.collectionPeopleManage;
        card.append(card.avatarPicture, card.personName, card.personCount, card.collectionLabels, card.selectionHint, choose);
        card.setAttribute("aria-pressed", String(state.collectionPeopleManage && selected));
        card.setAttribute("data-selected", String(selected));
        $("collection-people").append(card);
      });
      const showingPeople = Boolean(state.collection && state.collectionMode === "people");
      $("collection-people-actions").hidden = !showingPeople; updateCollectionSelection();
      state.collectionPeopleCursor = page.next_cursor; state.collectionPeopleHasMore = Boolean(page.has_more && page.next_cursor);
      $("collection-people-more").hidden = !showingPeople || !state.collectionPeopleHasMore; $("collection-people-retry").hidden = true; syncDirectoryPagers(); return true;
    } catch (error) {
      const current = state.collection || state.returnCollection;
      if (seq === state.collectionSeq && current && current.collection_id === collection.collection_id
        && current.instance_token === collection.instance_token) {
        if (error.status === 409 || error.code === "INVALID_CURSOR") {
          state.collectionPeopleStale = true; state.collectionSelectedPeople.clear(); state.collectionPeopleManage = false;
          state.selectAnchors.delete("collection:" + collection.collection_id + ":" + collection.instance_token);
          state.collectionPeopleCursor = null; state.collectionPeopleHasMore = false;
          $("collection-people").replaceChildren(); message("合集人物版本已变化，请刷新后重新选择。"); updateCollectionSelection();
        } else {
          if (!more && state.collectionMode === "people") $("collection-people-retry").hidden = false;
          message("合集人物加载失败：" + errorText(error));
        }
      }
      return false;
    } finally { if (seq === state.collectionSeq) state.busy.delete("collectionPeopleLoad"); syncDirectoryPagers(); }
  }
  function updateCollectionSelection() {
    const managing = state.collectionPeopleManage, busy = state.writing || Boolean(state.pendingWrite) || state.collectionPeopleBusy || state.collectionActionBusy || state.collectionRemoveUnknown || state.collectionPeopleStale;
    $("collection-manage-toggle").textContent = managing ? "完成管理" : "管理合集人物";
    $("collection-manage-toggle").setAttribute("aria-pressed", String(managing));
    $("collection-manage-toggle").disabled = busy;
    $("collection-rename").disabled = busy; $("collection-delete").disabled = busy;
    $("collection-people-selected").hidden = !managing; $("collection-people-selected").textContent = "已选 " + state.collectionSelectedPeople.size + " 人";
    ["collection-people-select-loaded", "collection-people-invert-loaded", "collection-remove", "collection-selection-clear"].forEach((id) => { $(id).hidden = !managing; });
    $("collection-people-reload").hidden = !state.collectionRemoveUnknown && !state.collectionPeopleStale;
    Array.from($("collection-people").children).forEach((card) => {
      if (card.selectionBox) {
        const selected = state.collectionSelectedPeople.has(card.personId);
        card.selectionBox.checked = selected; card.selectionBox.hidden = !managing; card.selectionBox.disabled = !managing || busy;
        card.setAttribute("data-selected", String(selected));
        card.setAttribute("aria-pressed", String(managing && selected));
        if (card.selectionHint) { card.selectionHint.hidden = !managing; card.selectionHint.textContent = selected ? "已选择" : "点按选择"; }
      }
    });
    $("collection-remove").disabled = busy || state.collectionSelectedPeople.size === 0;
    $("collection-people-select-loaded").disabled = busy;
    $("collection-people-invert-loaded").disabled = busy;
    ["collection-selection-clear", "collection-remove"].forEach((id) => { $(id).disabled = busy || (id === "collection-remove" && state.collectionSelectedPeople.size === 0); });
  }
  function selectLoadedCollectionPeople(invert) {
    if (!state.collectionPeopleManage || state.writing || state.pendingWrite || state.collectionPeopleBusy || state.collectionRemoveUnknown || state.collectionPeopleStale) return;
    const cards = Array.from($("collection-people").children).filter((item) => Number.isSafeInteger(item.personId));
    const selectedLoaded = cards.filter((card) => state.collectionSelectedPeople.has(card.personId)).length;
    const unselectedLoaded = cards.length - selectedLoaded;
    const projected = invert ? state.collectionSelectedPeople.size - selectedLoaded + unselectedLoaded : state.collectionSelectedPeople.size + unselectedLoaded;
    if (projected > 500) {
      message("全选已加载会超过 500 个人物，未更改已有选择。"); return;
    }
    cards.forEach((card) => {
      if (invert && state.collectionSelectedPeople.has(card.personId)) state.collectionSelectedPeople.delete(card.personId);
      else state.collectionSelectedPeople.add(card.personId);
    });
    updateCollectionSelection();
  }
  function clearCollectionSelection() {
    if (!state.collectionPeopleManage || state.writing || state.pendingWrite || state.collectionPeopleBusy || state.collectionRemoveUnknown || state.collectionPeopleStale) return;
    state.collectionSelectedPeople.clear(); updateCollectionSelection();
  }
  async function removeCollectionSelection() {
    if (state.writing || state.pendingWrite || state.collectionPeopleBusy || state.collectionRemoveUnknown || state.collectionPeopleStale || !state.collection || !state.collectionPeopleManage || !state.collectionSelectedPeople.size) return;
    if (state.collectionSelectedPeople.size > 500) { message("一次最多移出 500 个人物。"); return; }
    const ids = Array.from(state.collectionSelectedPeople);
    if (!window.confirm("从这个合集中移出所选 " + ids.length + " 人？人物的暂时忽略和明确排除状态会保留。")) return;
    const collection = state.collection;
    state.collectionPeopleBusy = true; updateCollectionSelection();
    try {
      await api(collectionPath(collection, "/members"), { action: "remove", person_ids: ids });
      if (!state.collection || state.collection.collection_id !== collection.collection_id || state.collection.instance_token !== collection.instance_token) return;
      state.collectionSelectedPeople.clear(); state.collectionPeopleManage = false; state.selectAnchors.delete("collection:" + collection.collection_id + ":" + collection.instance_token);
      state.collectionPeopleCursor = null; await loadCollectionPeople(false); await refreshCollectionsIfUsed();
      await loadPeople(false); notifyPeopleChanged();
      message("已从合集中移出；人物忽略状态保持不变。", true);
    } catch (error) {
      if (error.status === 409 || error.code === "INVALID_CURSOR") {
        state.collectionPeopleStale = true; state.collectionPeopleManage = false; state.collectionSelectedPeople.clear();
        state.selectAnchors.delete("collection:" + collection.collection_id + ":" + collection.instance_token);
      } else if (!error.status || error.status >= 500 || error.code === "NETWORK_ERROR") state.collectionRemoveUnknown = true;
      message(state.collectionRemoveUnknown ? "移出结果暂时无法确认，请刷新合集人物核对后再操作。" : "移出合集失败：" + errorText(error));
    } finally { state.collectionPeopleBusy = false; updateCollectionSelection(); }
  }
  async function reloadCollectionPeopleAfterUnknown() {
    if ((!state.collectionRemoveUnknown && !state.collectionPeopleStale) || state.collectionPeopleBusy || !state.collection) return;
    const collection = state.collection; state.collectionPeopleBusy = true; updateCollectionSelection();
    try {
      if (!(await reloadCollections()) || !(await ensureAllCollectionsLoaded())) throw new Error("合集列表刷新失败");
      const current = state.collectionById.get(String(collection.collection_id));
      if (!current || current.instance_token !== collection.instance_token) throw new Error("合集实例已变化，请返回后重新打开");
      state.collection = current; state.collectionRemoveUnknown = false; state.collectionPeopleStale = false; state.collectionPeopleManage = false;
      state.collectionSelectedPeople.clear(); state.collectionPeopleCursor = null;
      state.selectAnchors.delete("collection:" + collection.collection_id + ":" + collection.instance_token);
      await loadCollectionPeople(false, current);
      message("合集人物已刷新，请核对当前成员后再操作。", true);
    } catch (error) { message("刷新合集人物失败：" + errorText(error)); }
    finally { state.collectionPeopleBusy = false; updateCollectionSelection(); }
  }
  async function addSelectionToCollection(fromFaces) {
    const personIds = Array.from(state.selectedPeople);
    const faceIds = Array.from(new Set([...state.selectedInboxFaces, ...state.selectedHiddenFaces]));
    if ((!personIds.length && !faceIds.length) || state.visibilityBusy || state.faceVisibilityBusy || state.groupSelectionPending) return;
    const selectionStillCurrent = () => !state.groupSelectionPending && !state.writing && !state.pendingWrite && !state.visibilityBusy && !state.faceVisibilityBusy &&
      JSON.stringify(personIds.slice().sort()) === JSON.stringify(Array.from(state.selectedPeople).sort()) &&
      JSON.stringify(faceIds.slice().sort()) === JSON.stringify(Array.from(new Set([...state.selectedInboxFaces, ...state.selectedHiddenFaces])).sort());
    if (personIds.length > 500 || faceIds.length > 500) { message("人物和人脸分别最多提交 500 项，请分批处理。"); return; }
    if (!(await ensureAllCollectionsLoaded())) {
      $("list-note").textContent = "合集选项暂不可用，请先重试合集列表。";
      return;
    }
    if (!selectionStillCurrent()) { message("选择已变化，请重新加入合集。"); return; }
    const selected = fromFaces ? $("inbox-collection-choice").value : $("collection-choice").value;
    let collection = selected ? state.collectionById.get(selected) : null;
    if (!selected) {
      state.visibilityBusy = true; state.faceVisibilityBusy = true;
      renderPeopleManagement(); renderFaceManagement();
      try { collection = await createCollection(); }
      finally { state.visibilityBusy = false; state.faceVisibilityBusy = false; renderPeopleManagement(); renderFaceManagement(); }
      if (!collection) return;
      state.collectionById.set(String(collection.collection_id), collection);
    }
    if (!selectionStillCurrent()) { message("选择已变化，请重新加入合集。"); return; }
    if (!collection) { message("合集已变化，请刷新后重试。"); return; }
    const hideAfterAdd = fromFaces ? $("inbox-collection-hide").checked : $("collection-hide").checked;
    const detail = (personIds.length ? personIds.length + " 个人物" : "") + (personIds.length && faceIds.length ? " + " : "") + (faceIds.length ? faceIds.length + " 张脸" : "");
    if (!window.confirm("将所选 " + detail + " 加入“" + collection.name + "”？" + (hideAfterAdd ? "并将本次收录的对象暂时忽略。" : "") + "加入合集不会确认人物身份。")) return;
    state.visibilityBusy = true; state.faceVisibilityBusy = true; renderPeopleManagement(); renderFaceManagement();
    let personAdded = 0, faceAdded = 0; const failures = [];
    try {
      if (personIds.length) {
        try {
          const result = await api(collectionPath(collection, "/members"), { action: "add", person_ids: personIds, hide_after_add: hideAfterAdd });
          personAdded = Number(result.changed || 0); collection = { ...collection, revision: Number(result.revision) };
          state.selectedPeople.clear(); state.selectedPeopleSnapshots.clear(); state.listCursor = null;
        } catch (error) { failures.push("人物：" + errorText(error)); }
      }
      if (faceIds.length) {
        try {
          const result = await api(collectionPath(collection, "/faces"), { action: "add", face_ids: faceIds,
            expected_revision: Number(collection.revision), hide_after_add: hideAfterAdd });
          faceAdded = Number(result.changed || 0); collection = { ...collection, revision: Number(result.revision), face_member_count: Number(collection.face_member_count || 0) + faceAdded };
          state.selectedInboxFaces.clear(); inboxFaceSnapshots.clear(); inboxSelectedFaceGroups.clear(); state.selectedHiddenFaces.clear(); state.inboxCursor = null; state.inboxHiddenCursor = null;
        } catch (error) { failures.push("人脸：" + errorText(error)); }
      }
      state.collectionById.set(String(collection.collection_id), collection);
      if (personAdded || faceAdded) {
        await Promise.all([
          personIds.length ? loadPeople(false) : Promise.resolve(true),
          faceIds.length && state.libraryView === "faces" ? loadInbox(false) : Promise.resolve(true),
          faceIds.length && state.inboxHiddenVisible ? loadHiddenFaces(false) : Promise.resolve(true),
          refreshCollectionsIfUsed(),
        ]);
        notifyPeopleChanged();
      }
      const success = [];
      if (personIds.length && !failures.some((item) => item.startsWith("人物："))) success.push("人物 " + personAdded + "/" + personIds.length);
      if (faceIds.length && !failures.some((item) => item.startsWith("人脸："))) success.push("人脸 " + faceAdded + "/" + faceIds.length);
      message((success.length ? "加入完成：" + success.join("，") + "。" : "没有加入任何对象。") + (failures.length ? " 部分提交失败：" + failures.join("；") : ""), !failures.length);
    } finally { state.visibilityBusy = false; state.faceVisibilityBusy = false; renderPeopleManagement(); renderFaceManagement(); }
  }
  function backToLibrary() {
    if (state.writing || state.pendingWrite || state.collectionPeopleBusy) return;
    if (state.timeline && state.timeline.suspend) state.timeline.suspend();
    if (state.photoWindow) state.photoWindow.dispose();
    state.photoWindow = null; state.photoWindowViewerTile = null;
    state.albumViewSeq = (state.albumViewSeq || 0) + 1;
    if (typeof window !== "undefined" && window.AIPersonTools) window.AIPersonTools.hideFaces();
    if (state.returnCollection) {
      state.collection = state.returnCollection; state.returnCollection = null; state.person = null;
      state.collectionMode = "people"; state.collectionPeopleManage = false; state.collectionSelectedPeople.clear(); state.collectionSeq++; state.busy.delete("collectionPeopleLoad"); state.photoSeq++;
      $("album").hidden = false; $("library").hidden = true; $("collection-view-controls").hidden = false;
      $("collection-people").hidden = false; $("collection-people-actions").hidden = false; $("collection-face-section").hidden = false; $("collection-face-section").open = true; updateCollectionSelection();
      $("collection-photos-tab").setAttribute("aria-pressed", "false"); $("collection-people-tab").setAttribute("aria-pressed", "true");
      $("photos").hidden = true; $("photos-more").hidden = true; collectionHeading(); loadCollectionPeople(false); syncDirectoryPagers(); $("back").focus(); return;
    }
    resetCollectionFaces();
    state.person = null; state.collection = null; state.collectionSeq++; state.busy.delete("collectionPeopleLoad"); state.photoSeq++; state.busy.delete("photos");
    $("library").hidden = false; $("album").hidden = true; $("collection-view-controls").hidden = true;
    refreshSearchScopeAction();
    $("name").hidden = false; $("merge").hidden = false; $("cover").hidden = false; $("search-photos").hidden = false;
    restoreLibraryPosition(state.libraryPosition);
    syncDirectoryPagers();
    if (!peopleListIsFresh() && !(state.busy.has("people") && state.peopleLoadBinding === JSON.stringify(peopleValues()))) {
      refreshPeopleViews(state.libraryPosition);
    }
    $(state.libraryNavigationReady ? directoryFocusId() : "people").focus({ preventScroll: true });
  }
  function organizationText(face) {
    if (face.display_quality_reason === "DISPLAY_LOW_QUALITY") return "疑似低质量，仅整理页自动收起";
    const reason = face.organization_reason || face.quality_reason;
    if (face.mode === "MANUAL_UNASSIGNED") return "已移出人物，等你指定";
    const labels = { SMALL: "脸太小，需确认", BLURRY: "脸有些模糊，需确认",
      LOW_DETECTION_SCORE: "人脸不够明确，需确认", LOW_QUALITY: "清晰度不足，需确认",
      NEAR_TIE: "像多个人，需确认", SAME_IMAGE_CONFLICT: "合照里的人选有冲突，需确认",
      WAITING_INDEX: "人脸索引尚未就绪", MANUAL_DETAIL: "尚未自动匹配，可手动指定", NO_MATCH: "还没有可靠的人物匹配" };
    if (labels[reason]) return labels[reason];
    if (reason === "BORDERLINE" && face.suggestions && face.suggestions.length) {
      return "像“" + name(face.suggestions[0]) + "”，需确认";
    }
    return "还没确定是谁";
  }
  function inboxSummaryText(summary) {
    const reasons = summary.reasons || {};
    const pieces = ["待整理 " + summary.total + " 张脸"];
    const labels = { SMALL: "小脸", BLURRY: "模糊", LOW_DETECTION_SCORE: "人脸不明确",
      LOW_QUALITY: "清晰度不足", BORDERLINE: "相似待确认", NEAR_TIE: "人选相近",
      SAME_IMAGE_CONFLICT: "合照冲突", MANUAL_UNASSIGNED: "已移出", WAITING_INDEX: "索引未就绪", MANUAL_DETAIL: "尚未自动匹配",
      NO_MATCH: "暂无匹配", OTHER_SUGGESTION: "其他建议" };
    Object.keys(labels).forEach((key) => { if (reasons[key]) pieces.push(labels[key] + " " + reasons[key]); });
    if (state.qualityView === "clean" && summary.quality_hidden) pieces.push("另有 " + summary.quality_hidden + " 张疑似低质量脸暂时收起");
    if (summary.held) pieces.push("另有 " + summary.held + " 张脸等待识别更新确认");
    if (summary.index_failed) {
      const hint = summary.index_error === "ARTIFACT_MISSING" ? "部分人脸索引上次处理失败：缺少数据，请检查图库任务" :
        summary.index_error === "SPACE_MISMATCH" ? "部分人脸索引上次处理失败：数据不兼容，请检查图库任务" :
        "部分人脸索引上次处理失败，请检查图库任务";
      pieces.push(hint);
    }
    return pieces.join(" · ");
  }
  function enableReferenceAlbum(reference, person) {
    if (!person || !person.thumbnail_url || !Number.isSafeInteger(Number(person.person_id)) || Number(person.person_id) <= 0) return;
    reference.tabIndex = 0;
    reference.setAttribute("role", "button");
    reference.setAttribute("aria-label", "打开" + name(person) + "的人物相册");
    const open = (event) => {
      event.preventDefault(); event.stopPropagation();
      if (state.writing || state.pendingWrite || state.faceVisibilityBusy) return;
      openAlbum(person, { pushHistory: true });
    };
    reference.addEventListener("click", open);
    reference.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") open(event);
    });
  }
  function renderInboxFace(container, face, hiddenFace, groupDetails) {
    const card = node("div", undefined, "pa-person-card");
    card.faceId = String(face.face_id); card.face = face; card.hiddenFace = Boolean(hiddenFace);
    card.candidateGroup = !hiddenFace && groupDetails ? candidateGroup(groupDetails.groupKey, groupDetails.candidateName) : null;
    card.rangeScope = (hiddenFace ? "hidden:" : "inbox:") + (groupDetails ? "group:" + groupDetails.groupKey : "list");
    const selected = (card.hiddenFace ? state.selectedHiddenFaces : state.selectedInboxFaces).has(card.faceId);
    const selection = node("input"); selection.type = "checkbox"; selection.className = "pt-avatar-checkbox";
    selection.checked = selected; selection.setAttribute("aria-label", hiddenFace ? "选择这张已忽略人脸" : "选择这张待整理人脸");
    selection.addEventListener("click", (event) => {
      event.stopPropagation();
      if (state.writing || state.pendingWrite || state.faceVisibilityBusy) {
        event.preventDefault(); setTimeout(renderFaceManagement, 0); return;
      }
      if (event.shiftKey && selectInboxRange(card, event)) {
        event.preventDefault(); setTimeout(renderFaceManagement, 0);
      }
    });
    selection.addEventListener("change", () => {
      if (!(card.hiddenFace ? state.hiddenBatchMode : state.inboxBatchMode) || state.writing || state.pendingWrite || state.faceVisibilityBusy || state.groupSelectionPending) { renderFaceManagement(); return; }
      const set = card.hiddenFace ? state.selectedHiddenFaces : state.selectedInboxFaces;
      if (selection.checked) {
        if (!set.has(card.faceId) && set.size >= 500) { message("一次最多选择 500 张脸，请先提交当前选择。"); renderFaceManagement(); return; }
        set.add(card.faceId);
        if (!card.hiddenFace) { inboxFaceSnapshots.set(card.faceId, { ...face }); rememberInboxGroup(card.faceId, card.candidateGroup); }
      } else { set.delete(card.faceId); if (!card.hiddenFace) { inboxFaceSnapshots.delete(card.faceId); inboxSelectedFaceGroups.delete(card.faceId); } }
      state.selectAnchors.set("faces:" + (card.hiddenFace ? "hidden:list" : "inbox:list"), card.faceId);
      renderFaceManagement();
    });
    selection.hidden = !(hiddenFace ? state.hiddenBatchMode : state.inboxBatchMode); card.selectionButton = selection;
    const suggestion = face.suggestions && face.suggestions[0];
    const comparison = node("div", undefined, "pa-inbox-face-comparison");
    const left = node("div", undefined, "pa-inbox-compare-side pa-inbox-compare-face");
    const avatar = node("div", undefined, "pt-avatar-select");
    card.avatarWrapper = avatar;
    const faceAvatar = picture(face.thumbnail_url, "待整理人脸", "pa-avatar");
    faceAvatar.tabIndex = 0; faceAvatar.setAttribute("role", "button"); faceAvatar.setAttribute("aria-label", "打开这张人脸对应的照片");
    faceAvatar.addEventListener("keydown", (event) => {
      if (event.key !== "Enter" && event.key !== " ") return;
      event.preventDefault(); if (!state.writing && !state.pendingWrite && !state.faceVisibilityBusy) preview(face.asset_id, faceAvatar);
    });
    avatar.append(faceAvatar);
    selection.disabled = !(hiddenFace ? state.hiddenBatchMode : state.inboxBatchMode) || state.writing || Boolean(state.pendingWrite) || state.faceVisibilityBusy;
    avatar.addEventListener("click", event => {
      event.preventDefault(); event.stopPropagation();
      if (state.writing || state.pendingWrite || state.faceVisibilityBusy) return;
      preview(face.asset_id, event.currentTarget);
    });
    left.append(avatar, node("span", hiddenFace
      ? (face.ignore_state === "EXCLUDED" ? "明确排除" : "暂时忽略")
      : "待整理", "hint"));
    comparison.append(left);
    if (suggestion) {
      const right = node("div", undefined, "pa-inbox-compare-side pa-inbox-compare-reference");
      card.referenceSide = right;
      const reference = picture(suggestion.thumbnail_url, "参考头像：" + name(suggestion), "pa-avatar pa-reference-avatar");
      if (!suggestion.thumbnail_url) reference.children[0].textContent = "暂无参考头像";
      enableReferenceAlbum(reference, suggestion);
      right.append(reference, node("span", "可能是" + name(suggestion), "hint"));
      comparison.append(right);
    }
    card.append(comparison, selection);
    card.append(node("span", organizationText(face), "hint"));
    if (suggestion) {
      card.confirmButton = button("确认是" + name(suggestion), () => confirmSuggestion(face, suggestion, card, groupDetails));
      card.confirmButton.setAttribute("aria-pressed", "false");
      card.otherPersonButton = button("选其他人", () => editFace(face, { allowCreatePerson: true }));
      card.append(card.confirmButton, card.otherPersonButton);
    } else {
      card.choosePersonButton = button(hiddenFace ? "选择人物" : "这是谁？", () => editFace(face, { allowCreatePerson: true }));
      card.append(card.choosePersonButton);
    }
    card.addEventListener("click", event => {
      if ([selection, card.confirmButton, card.otherPersonButton, card.choosePersonButton].some((target) => contains(target, event.target))) return;
      if (contains(card.avatarWrapper, event.target) || contains(card.referenceSide, event.target)) return;
      if (hiddenFace ? state.hiddenBatchMode : state.inboxBatchMode) {
        if (event.shiftKey && selectInboxRange(card, event)) return;
        toggleInboxFace(card.faceId, card.hiddenFace, card.face, card.candidateGroup);
      }
    });
    container.append(card);
  }
  function flushInboxConfirmations(force, hidden) {
    const pendingKey = hidden ? "hiddenConfirmationsPending" : "inboxConfirmationsPending";
    if (!state[pendingKey] || state.writing || state.pendingWrite) return;
    const host = $(hidden ? "inbox-hidden-cards" : "inbox-cards");
    const openConfirmed = Array.from(host.children).some((item) => item.open && item.confirmationDirty);
    if (!openConfirmed || force === true) {
      state[pendingKey] = false;
      refreshPeopleViews().then(result => {
        if ((hidden ? result.hiddenRefreshed : result.inboxRefreshed) === false) {
          state[pendingKey] = true;
          const more = $(hidden ? "inbox-hidden-more" : "inbox-more");
          more.hidden = false; more.disabled = false;
          more.textContent = hidden ? "刷新已忽略人脸列表" : "刷新待整理人脸列表";
          message("归属已保存，但列表刷新失败。请点“刷新”重试查看，不要重复确认。");
        }
      }).catch(() => {
        state[pendingKey] = true;
        const more = $(hidden ? "inbox-hidden-more" : "inbox-more");
        more.hidden = false; more.disabled = false; more.textContent = "刷新人脸列表";
        message("归属已保存，但列表刷新失败。请点“刷新”重试查看，不要重复确认。");
      });
    }
  }
  async function confirmSuggestion(face, person, card, groupDetails, originalBody) {
    if (state.pendingWrite) { message(errorText({code:"PENDING_WRITE"})); return; }
    if (state.writing || state.groupSelectionPending || card.confirmed) return;
    state.writing = true;
    const confirm = card.confirmButton, label = "确认是" + name(person);
    confirm.disabled = true; confirm.textContent = "正在确认……"; card.otherPersonButton.disabled = true;
    card.confirmRequestId = card.confirmRequestId || requestId();
    const path = "/faces/" + encodeURIComponent(face.face_id) + "/assignment";
    const body = originalBody || { contract_version: "p3-face-correction-contracts.v1", request_id: card.confirmRequestId,
      action: "assign", target_person_id: person.person_id, expected_revision: face.control_revision };
    const waitNotice = setTimeout(() => { confirm.textContent = "保存耗时较长，请稍候……"; }, 3000);
    try {
      await api(path, body, "PUT");
      clearTimeout(waitNotice);
      $("write-retry").hidden = true;
      card.confirmed = true; confirm.replaceChildren(svgIcon("check", "pa-inline-icon"), node("span", "已确认是" + name(person))); confirm.setAttribute("aria-pressed", "true");
      notifyPeopleChanged();
      if (card.hiddenFace) {
        state.hiddenConfirmationsPending = true;
        $("inbox-hidden-more").disabled = true; state.hiddenPreviousCursor = null; $("inbox-hidden-previous").hidden = true;
        Array.from($("inbox-hidden-cards").children).filter(item => item.groupKey).forEach(item => {
          item.confirmationVersion = (item.confirmationVersion || 0) + 1;
          item.querySelector(".pa-inbox-group-more").dataset.cursor = ""; item.retryGroup = true; item.restoreAnchors = null;
          const previous = item.querySelector(".pa-inbox-group-previous"); previous.dataset.cursor = ""; previous.hidden = true;
        });
        if (groupDetails) groupDetails.confirmationDirty = true;
        else {
          $("inbox-hidden-more").hidden = false; $("inbox-hidden-more").disabled = false;
          $("inbox-hidden-more").textContent = "刷新已忽略人脸列表";
        }
      } else {
        state.inboxConfirmationsPending = true;
        $("inbox-more").disabled = true; state.inboxPreviousCursor = null; $("inbox-previous").hidden = true;
        // Every group cursor shares the catalog revision changed by this confirmation.
        Array.from($("inbox-cards").children).filter((item) => item.groupKey).forEach((item) => {
          item.confirmationVersion = (item.confirmationVersion || 0) + 1;
          item.querySelector(".pa-inbox-group-more").dataset.cursor = ""; item.retryGroup = true; item.restoreAnchors = null;
          const previous = item.querySelector(".pa-inbox-group-previous"); previous.dataset.cursor = ""; previous.hidden = true;
        });
        if (groupDetails) groupDetails.confirmationDirty = true;
        else {
          $("inbox-more").hidden = false; $("inbox-more").disabled = false;
          $("inbox-more").textContent = "刷新待整理人脸列表";
        }
      }
    } catch (error) {
      if (error.status >= 400 && error.status < 500) {
        card.confirmRequestId = null; $("write-retry").hidden = true; confirm.textContent = label; message(errorText(error));
      } else {
        const payload = { ...body }; delete payload.request_id;
        state.pendingWrite = { key: JSON.stringify([path, "PUT", payload]), path, method: "PUT", label: "已确认人脸", body,
          retry: () => { state.pendingWrite = null; return confirmSuggestion(face, person, card, groupDetails, body); } };
        $("write-retry").hidden = false;
        confirm.textContent = "保存结果尚未确认";
        message("保存结果尚未确认，请重试上次保存以读取实际结果。");
      }
    }
    finally {
      clearTimeout(waitNotice);
      state.writing = false; confirm.disabled = Boolean(card.confirmed || state.pendingWrite); card.otherPersonButton.disabled = Boolean(card.confirmed || state.pendingWrite);
      renderFaceManagement();
      // Closing while the request is in flight also waits for the saved result.
      if (groupDetails && !groupDetails.open) flushInboxConfirmations(false, Boolean(card.hiddenFace));
    }
  }
  async function loadInboxGroup(details, groupKey, kind, cursor, hiddenFace, backwards = false) {
    const list = details.querySelector(".pa-inbox-group-faces");
    const more = details.querySelector(".pa-inbox-group-more");
    const previous = details.querySelector(".pa-inbox-group-previous");
    if (more.disabled) return false;
    const position = captureLibraryPosition();
    const retrying = Boolean(details.retryGroup);
    const initialInputEpoch = positionInputEpoch;
    if (details.retryGroup && !details.restoreAnchors?.length) {
      const visible = position?.group?.key === groupKey ? (position.group.anchors || []).map(item => item.key.slice(5)) : [];
      details.restoreAnchors = visible.length ? visible : Array.from(list.children).map(card => card.faceId).filter(Boolean).slice(0, 4);
    }
    more.disabled = true; previous.disabled = true;
    const filterSeq = state.inboxFilterSeq;
    const listSeq = hiddenFace ? state.hiddenGroupSeq : state.inboxGroupSeq;
    const current = () => hiddenFace ? listSeq === state.hiddenGroupSeq : listSeq === state.inboxGroupSeq && filterSeq === state.inboxFilterSeq;
    const confirmationVersion = details.confirmationVersion || 0;
    try {
      const values = { limit: 30, kind, quality_view: state.qualityView };
      if (hiddenFace) values.ignore_state = state.ignoreState;
      if (cursor) { if (backwards) values.before_cursor = cursor; else values.cursor = cursor; }
      else if (details.restoreAnchors?.length) values.anchor = details.restoreAnchors.length === 1 ? details.restoreAnchors[0] : JSON.stringify(details.restoreAnchors);
      const route = hiddenFace ? "/faces/inbox/hidden/groups/" : "/faces/inbox/groups/";
      const page = await readLoadedPages(route + encodeURIComponent(groupKey), values, "faces",
        1, current,
        (hiddenFace ? state.hiddenGroupController : state.inboxGroupController)?.signal);
      if (!page) return false;
      if (confirmationVersion !== (details.confirmationVersion || 0)) {
        const visible = position?.group?.key === groupKey ? (position.group.anchors || []).map(item => item.key.slice(5)) : [];
        if (visible.length) details.restoreAnchors = visible;
        details.retryGroup = true;
        more.dataset.cursor = ""; more.hidden = false; more.textContent = "重试加载";
        previous.dataset.cursor = ""; previous.hidden = true;
        return false;
      }
      if (details.retryGroup) {
        list.replaceChildren(); details.retryGroup = false;
        if (!hiddenFace && state.inboxReplay?.position?.group?.key === groupKey) state.inboxReplay = null;
      }
      more.textContent = hiddenFace ? "再看一些已忽略人脸" : "再看一些";
      const shown = new Set(Array.from(list.children).map((card) => card.faceId));
      const target = backwards ? node("div") : list;
      page.faces.forEach((face) => {
        if (!shown.has(String(face.face_id))) { renderInboxFace(target, face, Boolean(hiddenFace), details); shown.add(String(face.face_id)); }
      });
      if (backwards) list.prepend(...Array.from(target.children));
      if (!backwards) more.hidden = !page.has_more;
      if (!cursor || backwards) { previous.dataset.cursor = page.previous_cursor || ""; previous.hidden = !page.previous_cursor; }
      if ((backwards || retrying) && position && positionInputEpoch === initialInputEpoch) restoreLibraryPosition(position);
      details.loadedPages = cursor ? (details.loadedPages || 0) + page.loadedPages : Math.max(details.loadedPages || 0, page.loadedPages);
      if (!backwards) more.dataset.cursor = confirmationVersion === (details.confirmationVersion || 0) ? page.next_cursor || "" : "";
      return true;
    } catch (error) {
      if (error.name !== "AbortError" && current()) {
        const visible = position?.group?.key === groupKey ? (position.group.anchors || []).map(item => item.key.slice(5)) : [];
        if (cursor && visible.length) details.restoreAnchors = visible;
        else if (!details.restoreAnchors?.length) details.restoreAnchors = visible.length ? visible : Array.from(list.children).map(card => card.faceId).filter(Boolean).slice(0, 4);
        details.retryGroup = true;
        more.dataset.cursor = ""; more.hidden = false; more.textContent = "重试加载"; previous.hidden = true;
        message(errorText(error));
      }
      return false;
    }
    finally { more.disabled = false; previous.disabled = false; }
  }
  async function selectInboxCandidateGroup(groupKey, kind, hiddenFace, candidateName, control) {
    const match = /^candidate:[1-9]\d*$/.test(String(groupKey || ""));
    if (!match || state.faceVisibilityBusy || state.writing || state.pendingWrite || state.groupSelectionPending) return;
    const selected = hiddenFace ? state.selectedHiddenFaces : state.selectedInboxFaces;
    const seq = hiddenFace ? state.hiddenGroupSeq : state.inboxGroupSeq;
    const signal = (hiddenFace ? state.hiddenGroupController : state.inboxGroupController)?.signal;
    const route = hiddenFace ? "/faces/inbox/hidden/groups/" : "/faces/inbox/groups/";
    const values = hiddenFace ? { ignore_state: state.ignoreState } : { kind, quality_view: state.qualityView };
    const epoch = state.groupSelectionEpoch || 0, filterSeq = state.inboxFilterSeq, albumSeq = state.albumViewSeq;
    const initialSelection = Array.from(selected).sort().join(",");
    const initialMode = hiddenFace ? state.hiddenBatchMode : state.inboxBatchMode;
    state.groupSelectionPending = true;
    if (control) { control.disabled = true; control.textContent = "正在选择……"; }
    renderFaceManagement();
    try {
      const page = await api(route + encodeURIComponent(groupKey) + "/selection" + params(values), undefined, undefined, signal);
      if ((state.groupSelectionEpoch || 0) !== epoch || albumSeq !== state.albumViewSeq || (hiddenFace ? seq !== state.hiddenGroupSeq : seq !== state.inboxGroupSeq || filterSeq !== state.inboxFilterSeq) || initialMode !== (hiddenFace ? state.hiddenBatchMode : state.inboxBatchMode) || initialSelection !== Array.from(selected).sort().join(",")) return;
      if (page.group_key !== groupKey) throw new Error("候选组身份不一致，请刷新后重试。");
      if (page.overflow) throw new Error("本组超过 500 张脸，请在组内分页逐批选择。");
      const faceSnapshots = new Map((page.faces || []).map(face => [String(face.face_id), face]));
      const faces = Array.from(faceSnapshots.keys());
      if (faces.length > 500 || faces.some(id => !/^[a-f0-9]{64}$/.test(id) || !Number.isInteger(faceSnapshots.get(id).control_revision))) throw new Error("候选组数据无效，请刷新后重试。");
      const additions = faces.filter((id) => !selected.has(id));
      if (selected.size + additions.length > 500) { message("加入本组会超过 500 张脸，未更改已有选择。"); return; }
      if (!faces.length) return;
      additions.forEach((id) => { selected.add(id); if (!hiddenFace) { inboxFaceSnapshots.set(id, faceSnapshots.get(id)); rememberInboxGroup(id, candidateGroup(groupKey, candidateName)); } });
      if (hiddenFace) state.hiddenBatchMode = true; else state.inboxBatchMode = true;
      renderFaceManagement();
      message("已选择本组 " + faces.length + " 张脸；可加入合集或继续逐脸整理。", true);
    } catch (error) { if (error.name !== "AbortError") message("选择候选组失败：" + errorText(error)); }
    finally {
      state.groupSelectionPending = false;
      if (control) { control.disabled = false; control.textContent = "选择本组全部人脸"; }
      renderFaceManagement();
    }
  }
  function renderInboxGroup(group, kind, hiddenFace) {
    const details = node("details", undefined, "pa-inbox-group");
    const summary = node("summary", undefined, "pa-person-card");
    const faceSide = node("div", undefined, "pa-inbox-compare-side pa-inbox-compare-face");
    faceSide.append(picture(group.face.thumbnail_url, "待整理人脸", "pa-avatar"), node("span", "待整理", "hint"));
    const keyMatch = /^candidate:([1-9]\d*)$/.exec(String(group.group_key || ""));
    const candidateId = keyMatch ? keyMatch[1] : null;
    const candidate = candidateId && group.face && Array.isArray(group.face.suggestions)
      ? group.face.suggestions.find((item) => String(item.person_id) === candidateId)
      : null;
    const referenceSide = node("div", undefined, "pa-inbox-compare-side pa-inbox-compare-reference");
    const reference = picture(candidate && candidate.thumbnail_url, "参考头像：" + (candidate ? name(candidate) : group.candidate_name || "候选人物"), "pa-avatar pa-reference-avatar");
    if (!candidate || !candidate.thumbnail_url) reference.children[0].textContent = "暂无参考头像";
    enableReferenceAlbum(reference, candidate);
    referenceSide.append(reference, node("span", "参考头像", "hint"));
    const comparison = node("div", undefined, "pa-inbox-face-comparison pa-inbox-group-comparison");
    comparison.append(faceSide, referenceSide);
    summary.append(comparison,
      node("strong", "可能是" + (group.candidate_name || "未命名的人")),
      node("span", group.photo_count + (hiddenFace ? " 张已忽略照片" : " 张待确认照片"), "hint"));
    const selectGroup = button("选择本组全部人脸", () => selectInboxCandidateGroup(group.group_key, kind, hiddenFace, group.candidate_name, selectGroup), "pa-inbox-group-select");
    selectGroup.hidden = !/^candidate:[1-9]\d*$/.test(String(group.group_key || ""));
    const list = node("div", undefined, "pa-people-grid pa-inbox-group-faces");
    const previous = button("查看前面的人脸", () => loadInboxGroup(details, group.group_key, kind, previous.dataset.cursor || null, hiddenFace, true));
    previous.className += " pa-inbox-group-previous"; previous.hidden = true;
    const more = button(hiddenFace ? "再看一些已忽略人脸" : "再看一些", () =>
      loadInboxGroup(details, group.group_key, kind, more.dataset.cursor || null, hiddenFace));
    more.className += " pa-inbox-group-more"; more.hidden = true;
    let loaded = false; details.groupKey = group.group_key; details.candidateName = group.candidate_name;
    details.openGroup = () => {
      if (!loaded) {
        loaded = true;
        return loadInboxGroup(details, group.group_key, kind, null, hiddenFace).then((ok) => {
          if (!ok) loaded = false;
          return ok;
        });
      }
    };
    details.addEventListener("toggle", () => {
      if (details.open) details.openGroup();
      else {
        const anchorKey = "faces:" + (hiddenFace ? "hidden:list" : "inbox:list");
        const anchorFaceId = state.selectAnchors.get(anchorKey);
        const containsAnchor = (item) => String(item.faceId || "") === String(anchorFaceId || "") ||
          Array.from(item.children || []).some(containsAnchor);
        if (anchorFaceId && containsAnchor(details)) state.selectAnchors.delete(anchorKey);
        if (details.confirmationDirty) flushInboxConfirmations(false, Boolean(hiddenFace));
      }
    });
    details.append(summary, selectGroup, previous, list, more);
    return details;
  }
  async function loadInboxSummary() {
    if (!state.organize) return;
    state.inboxSummaryController?.abort();
    const controller = state.inboxSummaryController = readController();
    const seq = ++state.inboxSummarySeq;
    $("inbox-note").textContent = "统计中……";
    $("inbox-summary-retry").hidden = true;
    try {
      const summary = await api("/faces/inbox/summary" + params({ quality_view: state.qualityView }), undefined, undefined, controller.signal);
      if (seq === state.inboxSummarySeq && state.organize) $("inbox-note").textContent = inboxSummaryText(summary);
    } catch (error) {
      if (seq === state.inboxSummarySeq && state.organize) {
        $("inbox-note").textContent = "统计暂不可用。";
        $("inbox-summary-retry").hidden = false;
      }
    }
  }
  function loadInboxEntryAux() {
    if (!state.inboxEntryAuxPending || state.libraryView !== "faces") return;
    state.inboxEntryAuxPending = false;
    if (window.AIPersonTools) window.AIPersonTools.summary();
    loadDetailBatch(false);
  }
  async function loadInbox(more, reopenGroups) {
    if (!inboxDirectoryActive()) return false;
    if (more && (state.busy.has("inbox") || state.inboxConfirmationsPending)) return;
    state.inboxReadController?.abort();
    if (!more) { state.inboxSummaryController?.abort(); state.inboxSummarySeq++; }
    const controller = state.inboxReadController = readController();
    const seq = ++state.inboxSeq; state.busy.add("inbox"); $("inbox-more").disabled = true; $("inbox-previous").disabled = true;
    const values = { limit: 30, kind: $("inbox-kind").value || "all", quality_view: state.qualityView };
    const grouped = values.kind === "all" || values.kind === "suggested";
    const binding = JSON.stringify(values), sameView = binding === state.inboxBinding;
    const backwards = more === "before";
    const append = Boolean(more && (backwards ? state.inboxPreviousCursor : state.inboxCursor) && sameView);
    if (!append) state.selectAnchors.forEach((_, key) => { if (key.startsWith("faces:inbox:")) state.selectAnchors.delete(key); });
    if (!append && !sameView) {
      state.inboxGroupController?.abort();
      state.inboxGroupController = readController();
      state.inboxGroupSeq = (state.inboxGroupSeq || 0) + 1;
    }
    if (!sameView) state.inboxReplay = null;
    if (!append && !state.inboxReplay) {
      const oldGroups = new Map(Array.from($("inbox-cards").children).filter((item) => item.groupKey).map((item) => [item.groupKey, item]));
      state.inboxReplay = {
        binding, target: 1, oldGroups,
        position: state.inboxRestorePosition || (sameView ? captureLibraryPosition() : null),
        expanded: sameView ? reopenGroups || Array.from(oldGroups.values()).filter((item) => item.open).map((item) => item.groupKey) : [],
      };
    }
    const replay = state.inboxReplay;
    const pageCount = append ? 1 : replay.target;
    const position = append ? captureLibraryPosition() : replay.position;
    const initialInputEpoch = positionInputEpoch;
    const oldGroups = append ? new Map() : replay.oldGroups;
    const expanded = append ? [] : replay.expanded;
    if (!more) state.inboxRestorePosition = null;
    if (append) { if (backwards) values.before_cursor = state.inboxPreviousCursor; else values.cursor = state.inboxCursor; }
    if (!append && sameView && position) {
      const outerKeys = (position.anchors || []).map(item => item.key).filter(key => key !== position.group?.key);
      const keys = (position.group ? [position.group.key, ...(position.group.anchors || []).slice(0, 2).map(item => item.key), ...outerKeys] : outerKeys).filter(key => key && (grouped ? key.startsWith("candidate:") || key.startsWith("face:") : key.startsWith("face:")));
      const anchors = Array.from(new Set(keys)).slice(0, 4).map(key => grouped ? key : key.slice(5));
      if (anchors.length) values.anchor = anchors.length === 1 ? anchors[0] : JSON.stringify(anchors);
    }
    if (!sameView) { delete values.cursor; $("inbox-cards").replaceChildren(); state.inboxCursor = null; state.inboxPreviousCursor = null; $("inbox-previous").hidden = true; }
    $("inbox-load-note").textContent = "正在加载待整理人脸……";
    $("inbox-retry").hidden = true;
    try {
      const priorPages = state.inboxPages;
      const page = await readLoadedPages(grouped ? "/faces/inbox/groups" : "/faces/inbox", values, grouped ? "cards" : "faces",
        pageCount, () => seq === state.inboxSeq, controller.signal, (part, index) => {
          if (!append && index === 0) {
            if (sameView) {
              state.inboxGroupController?.abort();
              state.inboxGroupController = readController();
              state.inboxGroupSeq = (state.inboxGroupSeq || 0) + 1;
            }
            state.inboxConfirmationsPending = false;
            $("inbox-cards").replaceChildren();
          }
          state.inboxBinding = binding;
          state.inboxPages = append ? priorPages + index + 1 : index + 1;
          const target = backwards ? node("div") : $("inbox-cards");
          if (grouped) part.cards.forEach((card) => target.append(
            card.type === "candidate_group" ? renderInboxGroup(card, values.kind) : (() => {
              const wrapper = node("div", undefined, "pa-inbox-single"); wrapper.faceId = String(card.face.face_id); renderInboxFace(wrapper, card.face, false); return wrapper;
            })()));
          else part.faces.forEach((face) => renderInboxFace(target, face, false));
          if (backwards) $("inbox-cards").prepend(...Array.from(target.children));
          if (!backwards) { state.inboxCursor = part.next_cursor; $("inbox-more").hidden = !part.has_more; }
          if (!append || backwards) state.inboxPreviousCursor = part.previous_cursor || null;
          $("inbox-previous").hidden = !state.inboxPreviousCursor;
          $("inbox-load-note").textContent = "";
          if (!append && index === 0) {
            loadInboxSummary();
            loadInboxEntryAux();
          }
        });
      if (!page || seq !== state.inboxSeq) return false;
      const groupLoads = [];
      if (!append && position?.group) Array.from($("inbox-cards").children).forEach((item) => {
        if (item.groupKey === position.group.key && expanded.includes(item.groupKey)) {
          item.restoreAnchors = (position.group.anchors || []).map(anchor => anchor.key.slice(5)).slice(0, 4);
          item.open = true; groupLoads.push(item.openGroup());
        }
      });
      if (!backwards) { state.inboxCursor = page.next_cursor; $("inbox-more").hidden = !page.has_more; }
      $("inbox-more").textContent = "再看一些";
      if (!$("inbox-cards").children.length) $("inbox-cards").append(node("p", "暂时没有待归组的人脸。", "hint"));
      const groupResults = await Promise.all(groupLoads);
      if (seq === state.inboxSeq) {
        if (!append && groupResults.every(Boolean) && state.inboxReplay === replay) state.inboxReplay = null;
        if (positionInputEpoch === initialInputEpoch) restoreLibraryPosition(position);
      }
      return groupResults.every(Boolean);
    } catch (error) { if (seq === state.inboxSeq) {
      loadInboxEntryAux();
      $("inbox-load-note").textContent = "待整理人脸加载失败：" + errorText(error); $("inbox-retry").hidden = false;
    } return false; }
    finally { if (seq === state.inboxSeq) { state.busy.delete("inbox"); $("inbox-more").disabled = false; $("inbox-previous").disabled = false; } }
  }
  async function loadHiddenFaces(more, reopenGroups) {
    if (!inboxDirectoryActive()) return false;
    if (state.libraryView !== "ignored" || state.ignoredObject !== "faces") return false;
    if (more && state.busy.has("hidden-faces")) return;
    state.hiddenReadController?.abort();
    if (!more) {
      state.hiddenGroupController?.abort(); state.hiddenGroupController = readController();
      state.hiddenGroupSeq = (state.hiddenGroupSeq || 0) + 1;
    }
    const controller = state.hiddenReadController = readController();
    const seq = (state.hiddenFaceSeq || 0) + 1; state.hiddenFaceSeq = seq;
    const ignoreState = state.ignoreState;
    const backwards = more === "before";
    const savedPosition = !more ? state.inboxRestorePosition : null;
    const sameView = state.hiddenBinding === ignoreState;
    const position = savedPosition || (sameView ? captureLibraryPosition() : null);
    if (!more) state.inboxRestorePosition = null;
    const initialInputEpoch = positionInputEpoch;
    const restorePosition = Boolean(savedPosition || sameView);
    state.busy.add("hidden-faces"); $("inbox-hidden-more").disabled = true; $("inbox-hidden-previous").disabled = true;
    const values = { limit: 30, ignore_state: ignoreState };
    if (more) { if (backwards) values.before_cursor = state.hiddenPreviousCursor; else if (state.inboxHiddenCursor) values.cursor = state.inboxHiddenCursor; }
    if (!more && restorePosition && position) {
      const grouped = ignoreState === "TEMPORARY";
      const outerKeys = (position.anchors || []).map(item => item.key).filter(key => key !== position.group?.key);
      const keys = (position.group ? [position.group.key, ...(position.group.anchors || []).slice(0, 2).map(item => item.key), ...outerKeys] : outerKeys).filter(key => key && (grouped ? key.startsWith("candidate:") || key.startsWith("face:") : key.startsWith("face:")));
      const anchors = Array.from(new Set(keys)).slice(0, 4).map(key => grouped ? key : key.slice(5));
      if (anchors.length) values.anchor = anchors.length === 1 ? anchors[0] : JSON.stringify(anchors);
    }
    if (!more) {
      state.selectAnchors.forEach((_, key) => { if (key.startsWith("faces:hidden:")) state.selectAnchors.delete(key); });
      if (!sameView) { state.hiddenPreviousCursor = null; state.inboxHiddenCursor = null; $("inbox-hidden-previous").hidden = true; $("inbox-hidden-cards").replaceChildren(node("p", "正在加载已忽略人脸……", "hint")); }
    }
    try {
      const grouped = ignoreState === "TEMPORARY";
      const page = await api((grouped ? "/faces/inbox/hidden/groups" : "/faces/inbox/hidden") + params(values), undefined, undefined, controller.signal);
      if (seq !== state.hiddenFaceSeq || ignoreState !== state.ignoreState) return true;
      if (!more) $("inbox-hidden-cards").replaceChildren();
      state.hiddenBinding = ignoreState;
      const cards = grouped ? page.cards.map((card) => card.type === "candidate_group" ? card : ({ type: "single_face", face: card.face }))
        : page.faces.map((face) => ({ type: "single_face", face }));
      const target = backwards ? node("div") : $("inbox-hidden-cards");
      cards.forEach((card) => target.append(
        card.type === "candidate_group" ? renderInboxGroup(card, "all", true) : (() => {
          const wrapper = node("div", undefined, "pa-inbox-single"); wrapper.faceId = String(card.face.face_id);
          renderInboxFace(wrapper, card.face, true); return wrapper;
        })()));
      if (backwards) $("inbox-hidden-cards").prepend(...Array.from(target.children));
      const groupLoads = [];
      if (!more && grouped && position?.group) Array.from($("inbox-hidden-cards").children).forEach((item) => {
        if (item.groupKey === position.group.key && (!reopenGroups || reopenGroups.includes(item.groupKey))) {
          item.restoreAnchors = (position.group.anchors || []).map(anchor => anchor.key.slice(5)).slice(0, 4);
          item.open = true; groupLoads.push(item.openGroup());
        }
      });
      if (!backwards) { state.inboxHiddenCursor = page.next_cursor; $("inbox-hidden-more").hidden = !page.has_more; }
      if (!more || backwards) state.hiddenPreviousCursor = page.previous_cursor || null;
      $("inbox-hidden-previous").hidden = !state.hiddenPreviousCursor;
      const groupResults = await Promise.all(groupLoads);
      if (seq !== state.hiddenFaceSeq || ignoreState !== state.ignoreState) return true;
      if (!groupResults.every(Boolean)) return false;
      if (!more) { state.hiddenConfirmationsPending = false; state.hiddenReadFailed = false; }
      if (restorePosition && position && positionInputEpoch === initialInputEpoch) restoreLibraryPosition(position);
      $("inbox-hidden-more").textContent = "再看一些已忽略的人脸";
      if (!$("inbox-hidden-cards").children.length) $("inbox-hidden-cards").append(node("p", ignoreState === "EXCLUDED" ? "没有明确排除的人脸。" : "没有暂时忽略的人脸。", "hint"));
      return true;
    } catch (error) {
      if (seq === state.hiddenFaceSeq) {
        state.hiddenReadFailed = true;
        if (!sameView) $("inbox-hidden-cards").replaceChildren(node("p", "已忽略人脸加载失败，请重试。", "hint"));
        $("inbox-hidden-more").hidden = false; $("inbox-hidden-more").textContent = "重试加载";
        message(errorText(error)); return false;
      }
      return true;
    }
    finally { if (seq === state.hiddenFaceSeq) { state.busy.delete("hidden-faces"); $("inbox-hidden-more").disabled = false; $("inbox-hidden-previous").disabled = false; } }
  }
  async function rematchFaces(restart) {
    if (state.writing || state.busy.has("rematch")) return;
    state.writing = true; state.busy.add("rematch"); $("rematch").disabled = true; $("rematch-restart").disabled = true;
    message("正在利用已认出的人补匹配，请稍候……");
    try {
      const afterAssetId = restart ? (state.rematchRestartAfter || 0) : state.rematchAfter;
      const result = await api("/faces/rematch", { limit: 20, after_asset_id: afterAssetId });
      if (restart) {
        state.rematchRestartAfter = result.has_more ? (result.next_after_asset_id || 0) : null;
        $("rematch-restart").textContent = state.rematchRestartAfter === null ? "从头重新检查旧照片" : "继续从头检查旧照片";
      } else {
        state.rematchAfter = result.next_after_asset_id || 0;
        $("rematch").textContent = result.has_more ? "继续补匹配剩余人脸" : "补匹配未归类人脸";
      }
      await Promise.all([loadPeople(false), state.libraryView === "faces" ? loadInbox(false) : Promise.resolve(true), refreshCollectionsIfUsed()]);
      message("这批处理了 " + result.processed + " 张照片，归入已有人物 " + result.merged
        + " 张脸，新增未命名人物 " + result.new_groups + " 个。"
        + (result.has_more ? "可继续处理剩余人脸。" : "仍未归类的脸可按原因整理。")
        + (result.deferred ? "有 " + result.deferred + " 张照片还在等待分析结果。" : "")
        + (result.recovery_pending ? "仍有人脸索引或关联待处理，可稍后再试。" : ""));
    } catch (error) {
      const indexError = ["ARTIFACT_MISSING", "INDEX_SUBMISSION_FAILED", "SPACE_MISMATCH"].includes(error.code);
      message(indexError ? "人脸索引重试未完成；请检查图库任务，修复缺失或不兼容的数据后再试。（" + error.code + "）" : "补匹配没有完成：" + errorText(error));
    }
    finally { state.writing = false; state.busy.delete("rematch"); $("rematch").disabled = false; $("rematch-restart").disabled = false; }
  }
  function detailBatchNote(batch) {
    if (!batch || batch.state === "IDLE") return "";
    const labels = { QUEUED: "排队中", RUNNING: "正在处理", PAUSED: "已暂停", COMPLETE: "已完成", PARTIAL_FAILED: "已完成（有失败可重试）" };
    return (labels[batch.state] || batch.state) + " · 照片 " + batch.processed + "/" + batch.total
      + " · 成功 " + batch.succeeded + " · 跳过 " + batch.skipped + " · 失败 " + batch.failed
      + " · 待确认人脸 " + batch.needs_review;
  }
  function updateDetailBatchControls(batch) {
    const previous = state.detailBatch;
    state.detailBatch = batch && batch.batch_id ? batch : null;
    $("detail-batch-note").textContent = detailBatchNote(batch);
    const stateName = batch && batch.state;
    $("detail-active").hidden = !["QUEUED", "RUNNING", "PAUSED", "PARTIAL_FAILED"].includes(stateName);
    const active = stateName === "QUEUED" || stateName === "RUNNING";
    const paused = stateName === "PAUSED";
    $("detail-batch").disabled = active || paused;
    if (previous && ["QUEUED", "RUNNING"].includes(previous.state)
        && ["COMPLETE", "PARTIAL_FAILED"].includes(stateName)) {
      loadPeople(false); if (state.libraryView === "faces") loadInbox(false); refreshCollectionsIfUsed();
    }
    $("detail-pause").hidden = !active;
    $("detail-resume").hidden = stateName !== "PAUSED";
    $("detail-retry").hidden = !(stateName === "PARTIAL_FAILED" && Number(batch.failed) > 0);
    if (active) scheduleDetailBatchPoll();
    else if (state.detailBatchTimer) { clearTimeout(state.detailBatchTimer); state.detailBatchTimer = null; }
  }
  function scheduleDetailBatchPoll() {
    if (state.detailBatchTimer) return;
    state.detailBatchTimer = setTimeout(async () => {
      state.detailBatchTimer = null;
      const seq = state.detailBatchSeq;
      try {
        const result = await api(detailBatchURL());
        if (seq === state.detailBatchSeq) updateDetailBatchControls(result);
      } catch (error) {
        if (seq === state.detailBatchSeq) {
          $("detail-active").hidden = false;
          $("detail-batch-note").textContent = "队列状态暂时无法读取；任务仍保存在本机，正在重试。";
          scheduleDetailBatchPoll();
        }
      }
    }, 1800);
  }
  async function loadDetailBatch(loadPreview) {
    if (loadPreview === undefined) loadPreview = true;
    const seq = ++state.detailBatchSeq;
    try {
      const batch = await api(detailBatchURL());
      if (seq === state.detailBatchSeq) {
        updateDetailBatchControls(batch);
        if (loadPreview && (!batch.batch_id || ["COMPLETE", "PARTIAL_FAILED"].includes(batch.state))) {
          const count = await api("/faces/source-detail-preview" + detailScopeQuery());
          if (seq === state.detailBatchSeq) $("detail-batch").textContent = "原图补识别（" + count.total + " 张）";
        }
      }
    } catch (error) { if (seq === state.detailBatchSeq) { $("detail-active").hidden = false; $("detail-batch-note").textContent = "队列状态暂时无法读取。"; } }
  }
  async function startDetailBatch() {
    await loadDetailControls();
    const seq = ++state.detailBatchSeq;
    $("detail-batch").disabled = true;
    try {
      const source = $("detail-source").value;
      const result = await api("/faces/source-detail-batches", {source_id: source ? Number(source) : null});
      if (seq === state.detailBatchSeq) updateDetailBatchControls(result);
      if (state.detailBatch) scheduleDetailBatchPoll();
    } catch (error) { $("detail-batch").disabled = false; message("原图补识别没有启动：" + errorText(error)); }
  }
  async function changeDetailBatch(action) {
    if (!state.detailBatch || !state.detailBatch.batch_id) return;
    const id = encodeURIComponent(state.detailBatch.batch_id);
    const seq = ++state.detailBatchSeq;
    try {
      const result = await api("/faces/source-detail-batches/" + id + "/" + action, {});
      if (seq === state.detailBatchSeq) updateDetailBatchControls(result);
    } catch (error) { message("队列操作没有完成：" + errorText(error)); }
  }
  function detailScopeQuery() {
    const source = $("detail-source").value;
    return source ? "?source_id=" + encodeURIComponent(source) : "";
  }
  function detailBatchURL() { return "/faces/source-detail-batches/active" + detailScopeQuery(); }
  async function loadDetailSources() {
    try {
      const response = await api("/sources");
      for (const source of response.sources || []) {
        const option = node("option", source.display_name || "图库 " + source.source_id);
        option.value = String(source.source_id); $("detail-source").append(option);
      }
      return true;
    } catch (error) { /* The all-library scope remains available. */ return false; }
  }
  async function loadDetailControls() {
    if (!state.organize) return;
    if (state.detailControlsPromise) return state.detailControlsPromise;
    state.detailControlsPromise = (async () => {
      if (!state.detailControlsLoaded) state.detailControlsLoaded = await loadDetailSources();
      if (state.organize) await loadDetailBatch();
    })().finally(() => { state.detailControlsPromise = null; });
    return state.detailControlsPromise;
  }
  function setQualityView(view) {
    if (!state.organize || !["clean", "all"].includes(view)) return Promise.resolve();
    if (state.faceVisibilityBusy || state.writing || state.pendingWrite) {
      $("quality-toggle").checked = state.qualityView === "all";
      return Promise.resolve();
    }
    if (state.qualityView === view) return Promise.resolve();
    const cleared = state.selectedPeople.size + state.selectedInboxFaces.size;
    state.qualityView = view;
    $("quality-toggle").checked = view === "all";
    state.selectedPeople.clear(); state.selectedInboxFaces.clear(); inboxFaceSnapshots.clear(); inboxSelectedFaceGroups.clear();
    state.inboxSeq++; state.inboxFilterSeq++; state.listSeq++; state.listCursor = null; state.inboxCursor = null;
    renderPeopleManagement(); renderFaceManagement();
    if (cleared) message("切换整理范围，已清除 " + cleared + " 项选择。", true);
    return Promise.all([loadPeople(false), loadInbox(false)]);
  }
  function setIgnoreState(ignoreState) {
    if (state.libraryView !== "ignored" || !["TEMPORARY", "EXCLUDED"].includes(ignoreState) || state.ignoreState === ignoreState) return;
    if (directoryNavigationBusy()) { message("正在保存整理结果，请稍后切换筛选。"); return; }
    state.hiddenReadController?.abort(); state.hiddenGroupController?.abort();
    state.hiddenGroupSeq = (state.hiddenGroupSeq || 0) + 1;
    clearPeopleSelection(); state.selectedHiddenFaces.clear();
    state.selectAnchors.delete("faces:hidden:list"); state.ignoreState = ignoreState;
    state.listSeq++; state.hiddenFaceSeq++; state.listCursor = null; state.inboxHiddenCursor = null;
    state.peoplePages = 0; state.peopleBinding = null; state.peopleHasMore = false;
    $("cards").replaceChildren(); $("list-count").textContent = ""; $("list-count").hidden = true;
    $("more").hidden = true; $("more").disabled = false; $("list-note").textContent = "正在找人物……";
    $("inbox-hidden-cards").replaceChildren(); syncDirectoryPagers(true); syncLibraryView(); renderPeopleManagement(); renderFaceManagement();
    if (state.ignoredObject === "faces") loadHiddenFaces(false); else loadPeople(false);
  }
  function setIgnoredObject(object) {
    if (state.libraryView !== "ignored" || !["faces", "people"].includes(object) || state.ignoredObject === object) return;
    if (directoryNavigationBusy()) { message("正在保存整理结果，请稍后切换对象。"); return; }
    state.hiddenReadController?.abort(); state.hiddenGroupController?.abort();
    state.hiddenGroupSeq = (state.hiddenGroupSeq || 0) + 1;
    rememberDirectoryView(); state.ignoredObject = object; state.hiddenView = object === "people";
    const saved = state.directorySnapshots.get("ignored:" + object + ":" + state.ignoreState);
    if (object === "faces") state.inboxRestorePosition = saved ? saved.position : null;
    state.selectedPeople.clear(); state.selectedPeopleSnapshots.clear(); state.selectedHiddenFaces.clear();
    state.selectAnchors.clear(); state.listSeq++; state.hiddenFaceSeq++; state.listCursor = null; state.inboxHiddenCursor = null;
    state.peoplePages = 0; $("cards").replaceChildren(); $("inbox-hidden-cards").replaceChildren();
    state.inboxHiddenVisible = object === "faces"; state.hiddenBatchMode = false;
    syncLibraryView(); renderPeopleManagement(); renderFaceManagement(); syncDirectoryPagers(true);
    loadLibraryView();
  }
  function enterIgnored(object) {
    if (directoryNavigationBusy()) return setLibraryView("ignored");
    rememberDirectoryView();
    state.ignoredObject = object === "people" ? "people" : "faces";
    state.ignoreState = "TEMPORARY";
    return setLibraryView("ignored", { force: true, resetIgnoredState: true, skipRemember: true });
  }
  function setView(organize) {
    return setLibraryView(organize ? state.lastOrganizeView : "people");
  }
  function applyAlbumPerson(person) {
    const current = state.person;
    if (!current || !person || Number(current.person_id) !== Number(person.person_id)) return false;
    const currentRevision = Number(current.revision), incomingRevision = Number(person.revision);
    if (Number.isFinite(currentRevision) && (!Number.isFinite(incomingRevision) || incomingRevision < currentRevision)) return false;
    state.person = { ...current, ...person }; albumHeading(); return true;
  }
  function refreshAlbumPerson(onError) {
    if (!state.person) return;
    const id = Number(state.person.person_id), albumSeq = state.albumViewSeq;
    api("/persons/" + id).then((person) => {
      // PersonRecord contains the stored cover, not the effective album avatar.
      if (state.albumViewSeq === albumSeq) applyAlbumPerson({
        person_id: person.person_id, name: person.name, revision: person.revision
      });
    }).catch(() => {
      if (onError && state.albumViewSeq === albumSeq && state.person && Number(state.person.person_id) === id) onError();
    });
  }
  function albumHeading() {
    updateDirectoryBackLabel();
    $("collection-view-controls").hidden = true; $("search-photos").hidden = false;
    $("person-tools-menu").hidden = false;
    $("album-kind").textContent = "人物相册";
    document.getElementById("pt-organize").hidden = false;
    $("name").hidden = false; $("merge").hidden = false; $("cover").hidden = false;
    $("album-avatar").replaceChildren(picture(state.person.thumbnail_url, "当前相册的人", "pa-avatar"));
    $("title").textContent = name(state.person); $("name").textContent = state.person.name ? "改名字" : "取名字";
    $("cover").textContent = state.coverMode ? "取消选择封面" : "更换封面";
    refreshSearchScopeAction();
    $("album-note").textContent = state.person.asset_count + " 张照片 · 合照可出现在不同人的相册，下面的小头像标出这次看的是谁";
  }
  function openAlbum(person, options) {
    options = options || {};
    if (state.writing || state.pendingWrite || state.collectionActionBusy || state.collectionPeopleBusy) return;
    if (options.historyEntryId) {
      state.albumHistoryEntryId = options.historyEntryId;
    } else if (options.pushHistory && window.history && window.history.pushState) {
      const entryId = requestId();
      const current = window.history.state && typeof window.history.state === "object" ? Object.assign({}, window.history.state) : {};
      current.personAlbumHistoryEntryId = entryId;
      current.personAlbumPersonId = Number(person.person_id);
      const url = new URL(window.location.href);
      url.searchParams.set("person_id", String(person.person_id));
      url.searchParams.delete("from_photo");
      window.history.pushState(current, "", url.pathname + url.search + url.hash);
      state.albumHistoryEntryId = entryId;
    } else {
      state.albumHistoryEntryId = null;
    }
    state.albumViewSeq = (state.albumViewSeq || 0) + 1;
    if (!$("library").hidden) { state.libraryPosition = captureLibraryPosition(); cancelInboxReadsForAlbum(); }
    if (typeof window !== "undefined" && window.AIPersonTools) window.AIPersonTools.hideFaces();
    resetCollectionFaces(); $("collection-face-section").hidden = true;
    state.collection = null; state.collectionSeq++; state.busy.delete("collectionPeopleLoad"); state.person = person; state.coverMode = false; $("library").hidden = true; $("album").hidden = false;
    $("collection-people").hidden = true; $("collection-face-section").hidden = true; $("photos").hidden = false; $("photos-more").hidden = false;
    $("collection-people-actions").hidden = true; $("collection-people-more").hidden = true;
    $("photo-query").value = ""; state.searching = false; albumHeading();
    const saved = readContextPersonWindow(Number(person.person_id));
    if (saved) restoreContextPersonWindow(saved); else loadPhotos(false);
    syncDirectoryPagers();
    $("back").focus();
    if (window.AIPersonTools && window.location.hash === "#panel-faces") window.AIPersonTools.openFaces(person);
  }
  function appendTimelineFaces(card, item) {
    const members = item.person_faces || [];
    const archived = state.collection && item.archived_faces || [];
    if (!members.length && !archived.length) return;
    const line = node("span", undefined, "pa-photo-person pa-timeline-faces");
    function group(faces, label, limit, more) {
      if (!faces.length) return;
      if (label) line.append(node("span", label));
      let pending = false;
      faces.slice(0, limit).forEach(face => {
        if (face.thumbnail_url) line.append(picture(face.thumbnail_url, label || "本相册人物的人脸", "pa-choice-avatar"));
        else pending = true;
      });
      if (pending) line.append(node("span", "待重新关联", "hint"));
      if (more || faces.length > limit) line.append(node("span", "更多", "hint"));
    }
    const limit = archived.length ? 2 : 3;
    group(members, state.collection ? "成员" : "", limit, item.person_faces_has_more);
    group(archived, "单独收录", 3 - Math.min(members.length, limit), item.archived_faces_has_more);
    card.append(line);
  }

  function buildPersonPhotoCard(item, windowed) {
      const id = photoId(item);
      const card = button("", event => preview(id, event.currentTarget, null, windowed ? item : null, item.media_type), "pa-photo-card");
      card.dataset.assetId = String(id); card.dataset.mediaType = item.media_type || "";
      card.setAttribute("aria-label", "查看照片 " + id);
      const photo = picture(photoURL(id, "thumbnail"), "照片 " + id, "pa-photo", !windowed && state.photoIds.length < 3);
      card.append(photo);
      if (window.AIPhotoInfo && window.AIPhotoInfo.decorateThumbnail)
        window.AIPhotoInfo.decorateThumbnail(photo, photo.querySelector ? photo.querySelector("img") : null, Object.assign({}, item, {asset_id:id}), true);
      const time = item.taken_time;
      const effective = item.effective_time;
      if (effective && effective.value) card.append(node("span", window.AIPhotoTime.format(effective.value, true) + (effective.source === "CAPTURE" ? "" : " · 推定"), "pa-photo-date"));
      else if (!effective && time && time.taken_at) card.append(node("span", (time.label === "capture" ? "" : "文件时间 ") + window.AIPhotoTime.format(time.taken_at, true), "pa-photo-date"));
      if (item.person_faces && item.person_faces.length) {
        const faces = node("span", undefined, "pa-photo-person");
        if (state.collection) faces.append(node("span", "这张照片包含合集成员"));
        item.person_faces.forEach((face) => faces.append(picture(face.thumbnail_url, state.collection ? "合集成员的人脸" : "本相册人物的人脸", "pa-choice-avatar")));
        if (item.person_faces_has_more) faces.append(node("span", "更多人脸请点开查看"));
        card.append(faces);
      }
      if (state.collection && item.archived_faces && item.archived_faces.length) {
        const faces = node("span", undefined, "pa-photo-person pa-archived-photo-faces");
        faces.append(node("span", "单独收录的人脸"));
        item.archived_faces.forEach((face) => {
          if (face.thumbnail_url) faces.append(picture(face.thumbnail_url, "本合集单独收录的人脸", "pa-choice-avatar"));
          else faces.append(node("span", "待重新关联", "hint"));
        });
        if (item.archived_faces_has_more) faces.append(node("span", "另有更多单独收录的人脸，请在人物页查看"));
        card.append(faces);
      }
      if (Object.prototype.hasOwnProperty.call(item, "current_location") && window.PhotoTimeline && window.PhotoTimeline.locationNode)
        card.append(window.PhotoTimeline.locationNode(item, "pa-photo-source pa-photo-location"));
      return card;
  }
  function personPhotoWithFavorite(item, windowed) {
    const card = buildPersonPhotoCard(item, windowed);
    if (!window.PhotoFavorites || state.coverMode) return card;
    const container = node("div", undefined, "pa-photo-cell");
    container.dataset.assetId = card.dataset.assetId; container.dataset.mediaType = card.dataset.mediaType;
    container.append(card, window.PhotoFavorites.button(card.dataset.assetId));
    return container;
  }
  function renderPhotos(items) {
    items.forEach((item) => {
      const id = photoId(item); if (state.photoIds.includes(id)) return;
      state.photoIds.push(id); $("photos").append(personPhotoWithFavorite(item, false));
    });
    if (window.PhotoFavorites) window.PhotoFavorites.mount($("photos"));
  }
  function timelineScope() {
    return state.collection && state.collectionMode === "photos"
      ? { kind: "collection", collection_id: Number(state.collection.collection_id) }
      : { kind: "person", person_id: Number(state.person.person_id) };
  }
  function timelineKey(scope) {
    return scope.kind === "collection"
      ? [scope.kind, scope.collection_id, state.collection.instance_token, state.collection.revision].join(":")
      : [scope.kind, scope.person_id].join(":");
  }
  function rememberTimelineAsset(id) {
    id = Number(id);
    if (!Number.isSafeInteger(id) || id < 1) return;
    if (state.photoIds.includes(id)) return;
    state.photoIds.push(id);
    if (state.photoIds.length > 400) state.photoIds.splice(0, state.photoIds.length - 400);
  }
  function showTimeline(more, preferences, faceRefresh) {
    const scope = timelineScope();
    const wasSuspended = Boolean(state.timeline && state.timeline.snapshot && state.timeline.snapshot().suspended);
    if (state.timeline && state.timeline.resume) state.timeline.resume();
    $("timeline").hidden = false; $("photos").hidden = true; $("photos-more").hidden = true;
    syncDirectoryPagers();
    const key = timelineKey(scope);
    if (more) return state.timeline ? state.timeline.append() : Promise.resolve(null);
    state.photoFaceNavigation = faceRefresh || null;
    if (!state.timeline) {
      let contextView = window.history && window.history.state && window.history.state.__contextPersonView;
      if (contextView && contextView.key === key) {
        const historyState = Object.assign({}, window.history.state); delete historyState.__contextPersonView;
        window.history.replaceState(historyState, "", window.location.href);
        contextView = contextView.view;
      } else contextView = null;
      state.timeline = window.PhotoTimeline.mount({ host: $("timeline"), scope, albumTags: true, restoreView: contextView,
        timeBasis: preferences && preferences.timeBasis, groupBy: preferences && preferences.groupBy,
        adapter: {
        positionNavigation: true,
        fetchPage(values, signal) {
          const albumSeq = state.albumViewSeq;
          const requestCollection = values.kind === "collection" && state.collection ? {
            id:Number(state.collection.collection_id), instance:state.collection.instance_token, revision:Number(state.collection.revision)
          } : null;
          const requestPerson = values.kind === "person" ? Number(values.person_id) : null;
          const query = new URLSearchParams(values);
          return fetch("/api/v1/timeline/assets?" + query.toString(), { credentials: "same-origin", signal,
            headers: { Accept: "application/json" } }).then(async response => {
            const body = await response.json();
            const currentCollection = state.collection;
            const stale = (signal && signal.aborted) || albumSeq !== state.albumViewSeq ||
              (requestCollection ? (!currentCollection || state.collectionMode !== "photos" ||
                Number(currentCollection.collection_id) !== requestCollection.id ||
                currentCollection.instance_token !== requestCollection.instance || Number(currentCollection.revision) !== requestCollection.revision) :
                (!state.person || Number(state.person.person_id) !== requestPerson));
            if (stale) { const error = new Error("时间轴请求已取消"); error.name = "AbortError"; throw error; }
            if (!response.ok) {
              if (values.kind === "collection" && response.status === 409 && body.code === "INVALID_CURSOR") {
                $("timeline").dataset.collectionExpired = "true";
                $("timeline-refresh").hidden = false;
                $("photo-note").textContent = "合集范围或成员版本已变化，旧日期游标已失效。重新加载会读取当前合集，并清除年份、月份和日期分组筛选。";
              } else if (values.kind === "collection" && response.status === 404 && body.code === "PERSON_COLLECTION_NOT_FOUND") {
                $("timeline").dataset.collectionGone = "true";
                $("photo-note").textContent = "这个合集已不存在或已被重建。请返回合集列表后重新打开。";
              }
              const error = new Error(body.message || "时间轴请求失败"); error.code = body.code; error.status = response.status; throw error;
            }
            if (values.kind === "collection") {
              const responseScope = body.scope || {};
              if (Number(responseScope.collection_id) !== requestCollection.id
                  || responseScope.collection_instance !== requestCollection.instance
                  || Number(responseScope.collection_revision) !== requestCollection.revision) {
                $("timeline").dataset.collectionExpired = "true";
                $("timeline-refresh").hidden = false;
                $("photo-note").textContent = "合集范围或成员版本已变化，当前结果未显示。重新加载会读取当前合集，并清除年份、月份和日期分组筛选。";
                const error = new Error("合集范围已变化，请重新加载当前合集。"); error.code = "COLLECTION_SCOPE_CHANGED"; throw error;
              }
              delete $("timeline").dataset.collectionExpired;
              delete $("timeline").dataset.collectionGone;
              $("timeline-refresh").hidden = true;
            }
            return body;
          });
        },
        renderAsset(item) {
          const id = Number(item.asset_id);
          const card = button("", event => preview(id, event.currentTarget, null, item), "pa-photo-card");
          card.setAttribute("aria-label", "查看照片 " + id);
          const cached = "/api/v1/storage/library-retention/assets/" + id + "/cached-thumbnail";
          const photo = picture(item.thumbnail_url === cached ? cached : photoURL(id, "thumbnail"), "照片 " + id, "pa-photo");
          card.append(photo);
          if (window.AIPhotoInfo && window.AIPhotoInfo.decorateThumbnail)
            window.AIPhotoInfo.decorateThumbnail(photo, photo.querySelector ? photo.querySelector("img") : null, Object.assign({}, item, {asset_id:id}), true);
          const sourceLabel = item.time_basis === "effective" ? "" : item.time_basis === "library" ? "加入图库时间"
            : item.time_label === "capture" ? ""
              : item.time_label === "file_time" ? "文件时间" : item.time_label;
          const dateLabel = window.AIPhotoTime.format(item.display_time || (item.date_state === "unknown"
            ? "时间未知" : item.date_state === "pending"
              ? "时间待处理" : item.time_label || "查看照片"), true) + (item.display_time && item.date_state === "estimated" ? " · 推定" : "");
          card.append(node("span", item.display_time && sourceLabel ? sourceLabel + " " + dateLabel : dateLabel, "pa-photo-date"));
          appendTimelineFaces(card, item);
          card.append(window.PhotoTimeline.locationNode(item, "pa-photo-source pa-photo-location"));
          return card;
        },
        onPage(body, page, values) {
          if (!values.cursor) {
            state.photoIds = [];
            (body.assets || []).forEach(item => rememberTimelineAsset(item.asset_id));
            state.photoListSeq++;
          } else (body.assets || []).forEach(item => rememberTimelineAsset(item.asset_id));
          state.photoCursor = body.next_cursor || null;
          if (!values.cursor) restorePreviewAfterFaceRefresh();
          updatePreviewNavigation();
          $("photo-note").textContent = state.collection
            ? "按日期浏览合集照片；同一张照片只显示一次。"
            : "按日期浏览这个人物的照片；合照中的其他人物保持各自归属。";
        },
        onRestoreAsset(card) { if (card) card.scrollIntoView({ block: "center" }); },
      } });
    } else if (key !== state.timelineScopeKey) {
      state.photoIds = []; state.photoListSeq++;
      const scopePage = state.timeline.setScope(scope);
      delete $("timeline").dataset.collectionExpired;
      delete $("timeline").dataset.collectionGone;
      $("timeline-refresh").hidden = true;
      state.timelineScopeKey = key;
      if (faceRefresh) return Promise.resolve(scopePage).then(page => {
        if (!page) throw new Error("人物合集时间轴刷新未完成");
        return true;
      });
    } else {
      if (faceRefresh && state.timeline.refresh) {
        return Promise.resolve(state.timeline.refresh()).then(page => {
          if (!page) throw new Error("人物照片时间轴刷新未完成");
          return true;
        });
      } else if (!wasSuspended) state.timeline.reset();
    }
    state.timelineScopeKey = key;
    return Promise.resolve(true);
  }
  function personWindowNavigation(owner, initialTile, initialId) {
    const albumSeq = state.albumViewSeq, personId = state.person && state.person.person_id;
    const searchMode = state.searching, searchSession = state.searchSession;
    let tile = initialTile, handle = null, busy = false, alive = true, epoch = 0, openedId = String(initialId);
    function valid() { return alive && state.photoWindow === owner && (!owner.isValid || owner.isValid()) && state.albumViewSeq === albumSeq &&
      state.person && state.person.person_id === personId &&
      (searchMode ? state.searching && state.searchSession === searchSession : state.coverMode && !state.searching); }
    function refresh() {
      if (!handle) return;
      const enabled = valid() && handle.dialog.open && !busy && !state.writing && !state.pendingWrite;
      handle.setPosition(enabled ? "人物照片" : "");
      handle.setNavigationEnabled(enabled && owner.canNeighbor(tile, -1), enabled && owner.canNeighbor(tile, 1));
    }
    async function move(step) {
      if (!valid() || !handle || !handle.dialog.open || busy || state.writing || state.pendingWrite) return;
      busy = true; refresh(); const oldEpoch = epoch, oldTile = tile, dialog = handle.dialog;
      try {
        const target = await owner.neighbor(tile, step);
        if (!valid() || oldEpoch !== epoch || tile !== oldTile || !dialog.open || handle.dialog !== dialog) return;
        if (target) { tile = target; state.photoWindowViewerTile = target; await preview(Number(target.dataset.assetId), null, null, null, target.dataset.mediaType); }
        else if (owner.snapshot().blocked) handle.setNote("照片加载失败，请关闭后重试。");
      } finally { if (oldEpoch === epoch) { busy = false; refresh(); } }
    }
    return {
      bind(viewer) { handle = viewer; state.photoWindowViewerTile = tile; refresh(); },
      previous() { return move(-1); }, next() { return move(1); },
      getWindow() { return valid() ? owner.nearby(tile).map(item => ({asset_id:item.dataset.assetId})) : []; },
      async getThumbnailWindow(id, signal) { if (!valid()) throw new Error("照片范围已变化"); const result = await owner.getThumbnailWindow(id, signal); if (!valid()) throw new Error("照片范围已变化"); return result; },
      async extendThumbnailWindow(direction, id, limit, signal) { if (!valid()) throw new Error("照片范围已变化"); const result = await owner.extendThumbnailWindow(direction, id, limit, signal); if (!valid()) throw new Error("照片范围已变化"); return result; },
      setThumbnailEdges(first, last) { owner.setThumbnailEdges(first, last); },
      select(id) { if (!valid() || busy || !handle || !handle.dialog.open) return;
        const target = owner.viewerFocusTarget(id);
        if (target) { tile = target; state.photoWindowViewerTile = tile; return preview(Number(id)); } },
      current() { return tile ? {asset_id:tile.dataset.assetId} : null; },
      owner() { return owner; },
      rebind(nextOwner, nextTile) { owner.setThumbnailEdges(null, null); owner = nextOwner; tile = nextTile; alive = true; epoch += 1; busy = false;
        state.previewTimelineOwner = owner; state.photoWindowViewerTile = tile; refresh(); },
      valid, refresh, needsRestore() { return tile && String(tile.dataset.assetId) !== openedId; },
      dispose() { alive = false; epoch += 1; busy = false; if (state.photoWindow === owner) state.photoWindowViewerTile = null; owner.schedule(); },
      reopen(viewer, id) {
        const target = owner.viewerFocusTarget(id);
        if (state.photoWindow !== owner || state.albumViewSeq !== albumSeq || !target ||
            (searchMode ? !state.searching || state.searchSession !== searchSession : !state.coverMode)) {
          viewer.setNote("照片范围已变化，请关闭后重新打开。"); return false;
        }
        alive = true; epoch += 1; handle = viewer; tile = target; openedId = String(id);
        state.photoWindowViewerTile = tile; refresh(); return true;
      }
    };
  }

  function loadCoverWindow(more, faceRefresh, saved) {
    if (more) return state.photoWindow ? state.photoWindow.loadMore() : Promise.resolve(false);
    const personId = Number(state.person.person_id), albumSeq = state.albumViewSeq, seq = ++state.photoSeq;
    let owner = null, revision = null;
    state.photoIds = []; state.photoListSeq++; state.photoCursor = null; state.photoHasMore = false;
    if (state.timeline && state.timeline.suspend) state.timeline.suspend();
    $("timeline").hidden = true; $("photos").hidden = false; $("photos").classList.remove("pa-photo-grid");
    $("photos-more").hidden = true; $("photo-note").textContent = "正在加载照片……";
    owner = window.PhotoWindow.create({host:$("photos"), pageClass:"pa-photo-grid",
      navigationDateFor:window.PhotoWindow.captureDateGroup,
      isActive:() => state.photoWindow === owner && state.albumViewSeq === albumSeq && state.coverMode &&
        !state.searching && !state.photoWindowViewerTile && !state.writing,
      protectedNode:() => state.photoWindowViewerTile,
      fetchPage:(values, signal) => api("/persons/" + personId + "/photos" + params({...values, include_locations:true, order:"effective_desc"}), undefined, undefined, signal),
      dateNavigation:{
        getRange:signal => api("/persons/" + personId + "/photos" + params({order:"effective_desc",navigation_range:true,position_summary:true}), undefined, undefined, signal),
        seekDate:(value, limit, signal) => api("/persons/" + personId + "/photos" + params({order:"effective_desc",include_locations:true,seek_date:value,limit,position_metadata:true}), undefined, undefined, signal),
        seekPosition:(value, limit, range, signal) => api("/persons/" + personId + "/photos" + params({order:"effective_desc",include_locations:true,seek_position:value,limit,position_revision:range.position_revision,position_read_version:range.read_version}), undefined, undefined, signal),
        previewDate:(value, signal) => api("/persons/" + personId + "/photos" + params({order:"effective_desc",seek_date:value,limit:6}), undefined, undefined, signal)
      },
      validate:page => {
        if (seq !== state.photoSeq || state.albumViewSeq !== albumSeq || !state.person || state.person.person_id !== personId || !state.coverMode || state.searching) return false;
        if (!page.person || Number(page.person.person_id) !== personId) return false;
        if (revision === null) revision = Number(page.catalog_filter_revision);
        return Number(page.catalog_filter_revision) === revision;
      },
      renderAsset:item => { const card = buildPersonPhotoCard(item, true); card.personPhotoData = item; return card; },
      onChanged:() => { if (state.photoWindow === owner) state.photoIds = owner.tiles().map(item => Number(item.dataset.assetId)); },
      onUpdate:page => { if (state.photoWindow !== owner) return;
        if (page.person) applyAlbumPerson(page.person);
        state.photoCursor = page.next_cursor || null; state.photoHasMore = Boolean(page.has_more);
        if (faceRefresh && faceRefresh.albumViewSeq === state.albumViewSeq && faceRefresh.previewSeq === state.previewSeq &&
            faceRefresh.handle === state.previewHandle && state.previewTimelineNavigation && state.previewTimelineNavigation.rebind) {
          const target = owner.viewerFocusTarget(state.previewAssetId);
          if (target) state.previewTimelineNavigation.rebind(owner, target);
          else if (state.previewHandle) { state.previewHandle.setNavigationEnabled(false, false); state.previewHandle.setNote("人物照片范围已变化，请关闭后重新打开。"); }
          state.photoFaceNavigation = null;
        }
        $("photos-more").hidden = true;
        $("photo-note").textContent = page.assets && page.assets.length ? "点一张喜欢的照片，再选这个人的脸设为封面。" : "这个人物还没有照片。";
        updatePreviewNavigation(); syncDirectoryPagers();
      },
      onError:error => { if (state.photoWindow !== owner) return; $("photo-note").textContent = errorText(error);
        $("photos-more").textContent = "重新加载"; $("photos-more").hidden = false; }
    });
    state.photoWindow = owner; syncDirectoryPagers();
    if (!saved) return owner.reset();
    const live = saved.entries.filter(entry => entry.assets);
    return live.reduce((prior, entry) => prior.then(async () => {
      const page = await api("/persons/" + personId + "/photos" + params({anchor:entry.start, limit:entry.assets.length, include_locations:true, order:"effective_desc"}));
      if (state.photoWindow !== owner || seq !== state.photoSeq || !page.person || Number(page.person.person_id) !== personId ||
          (revision !== null && revision !== Number(page.catalog_filter_revision)) || page.start_cursor !== entry.start ||
          page.end_cursor !== entry.end || page.assets.length !== entry.assets.length ||
          page.assets.some((item,index) => String(item.asset_id) !== String(entry.assets[index].asset_id))) throw new Error("人物照片范围已变化");
      revision = Number(page.catalog_filter_revision); entry.assets = page.assets;
    }), Promise.resolve()).then(() => {
      if (state.photoWindow !== owner || !owner.restore(saved)) throw new Error("人物照片窗口无法恢复");
      owner.schedule(); return true;
    }).catch(() => { if (state.photoWindow === owner) $("photo-note").textContent = "原人物照片范围已变化，无法恢复，请重新打开。"; return false; });
  }

  function loadPersonSearchWindow(page, seq, personId, order, saved) {
    const session = page.search_session_id, albumSeq = state.albumViewSeq;
    const timeMode = order === "time";
    let owner = null, revision = Number(page.catalog_filter_revision), rulesVersion = null;
    state.searchSession = session; state.photoIds = []; state.photoCursor = null; state.photoHasMore = false;
    $("photos").classList.remove("pa-photo-grid");
    owner = window.PhotoWindow.create({host:$("photos"), pageClass:"pa-photo-grid",
      groupFor:timeMode ? window.PhotoWindow.captureDateGroup : null,
      isActive:() => state.photoWindow === owner && state.albumViewSeq === albumSeq && state.searching &&
        state.searchSession === session && !state.photoWindowViewerTile && !state.writing,
      protectedNode:() => state.photoWindowViewerTile,
      fetchPage:(values, signal) => api("/search/sessions/" + encodeURIComponent(session) + (timeMode ? "/time" : "/rank-window") +
        params({...values, include_locations:true, ...(timeMode ? {windowed:true, basis:"effective"} : {})}), undefined, undefined, signal),
      dateNavigation:timeMode ? {
        getRange:signal => api("/search/sessions/" + encodeURIComponent(session) + "/time" + params({windowed:true,basis:"effective",navigation_range:true,position_summary:true}), undefined, undefined, signal),
        seekDate:(value, limit, signal) => api("/search/sessions/" + encodeURIComponent(session) + "/time" + params({windowed:true,basis:"effective",include_locations:true,seek_date:value,limit,position_metadata:true}), undefined, undefined, signal),
        seekPosition:(value, limit, range, signal) => api("/search/sessions/" + encodeURIComponent(session) + "/time" + params({windowed:true,basis:"effective",include_locations:true,seek_position:value,limit,position_revision:range.position_revision}), undefined, undefined, signal),
        previewDate:(value, signal) => api("/search/sessions/" + encodeURIComponent(session) + "/time" + params({windowed:true,basis:"effective",seek_date:value,limit:6}), undefined, undefined, signal)
      } : null,
      validate:body => {
        if (!(seq === state.photoSeq && state.albumViewSeq === albumSeq && state.person &&
          Number(state.person.person_id) === Number(personId) && state.searching && state.searchSession === session &&
          body.search_session_id === session && Number(body.catalog_filter_revision) === revision)) return false;
        if (timeMode && rulesVersion === null) rulesVersion = body.taken_time_rules_version;
        return !timeMode || rulesVersion === body.taken_time_rules_version;
      },
      renderAsset:item => { const card = personPhotoWithFavorite(timeMode ? {...item, taken_time:item.capture_time} : item, true);
        card.searchHit = item; return card; },
      onChanged:() => { if (state.photoWindow === owner) state.photoIds = owner.tiles().map(item => Number(item.dataset.assetId)); },
      onUpdate:body => { if (state.photoWindow !== owner) return;
        if (window.PhotoFavorites) window.PhotoFavorites.mount($("photos"));
        state.photoCursor = body.next_cursor || null; state.photoHasMore = Boolean(body.has_more);
        $("photos-more").hidden = true;
        $("photo-note").textContent = body.assets && body.assets.length ? "搜索结果仅包含这个人的照片。点“全部照片”返回相册。" +
          (body.candidates_truncated ? " 搜索结果较多，请缩小查询范围。" : "") : emptySearchNote(page);
        updatePreviewNavigation(); syncDirectoryPagers(); },
      onError:error => { if (state.photoWindow !== owner) return; $("photo-note").textContent = errorText(error);
        $("photos-more").textContent = "重新搜索"; $("photos-more").hidden = false; }
    });
    state.photoWindow = owner; state.personSearchPage = page; state.personSearchOrder = timeMode ? "time" : "rank";
    $("search-time").hidden = false; $("search-time").textContent = timeMode ? "返回相关度排序" : "按时间查看";
    syncDirectoryPagers();
    if (!saved) return owner.reset();
    const live = saved.entries.filter(entry => entry.assets);
    return live.reduce((prior, entry) => prior.then(async () => {
      if (state.photoWindow !== owner || seq !== state.photoSeq) throw new Error("搜索范围已变化");
      const body = await api("/search/sessions/" + encodeURIComponent(session) + (timeMode ? "/time" : "/rank-window") +
        params({anchor:entry.start, limit:entry.assets.length, include_locations:true, ...(timeMode ? {windowed:true, basis:"effective"} : {})}));
      if (state.photoWindow !== owner || Number(body.catalog_filter_revision) !== revision ||
          body.start_cursor !== entry.start || body.end_cursor !== entry.end || body.assets.length !== entry.assets.length ||
          body.assets.some((item, index) => String(item.asset_id) !== String(entry.assets[index].asset_id))) throw new Error("搜索结果已变化，请重新搜索");
      if (timeMode && rulesVersion !== null && rulesVersion !== body.taken_time_rules_version) throw new Error("照片时间已变化，请重新搜索");
      if (timeMode) rulesVersion = body.taken_time_rules_version;
      entry.assets = body.assets;
    }), Promise.resolve()).then(() => {
      if (state.photoWindow !== owner || !owner.restore(saved)) throw new Error("搜索窗口无法恢复，请重新搜索");
      owner.schedule(); updatePreviewNavigation();
    }).catch(error => { if (state.photoWindow === owner) { $("photo-note").textContent = errorText(error); $("photos-more").textContent = "重新搜索"; $("photos-more").hidden = false; } });
  }

  async function loadPhotos(more, faceRefresh) {
    if (!more) { $("search-time").hidden = true; state.personSearchSnapshots = {}; state.personSearchPage = null; }
    if (!more && state.photoWindow) { state.photoWindow.dispose(); state.photoWindow = null; state.photoWindowViewerTile = null; }
    if (!more && $("photos").classList) $("photos").classList.add("pa-photo-grid");
    if ((!state.person && !(state.collection && state.collectionMode === "photos")) || (more && state.busy.has("photos"))) return false;
    if (!more) state.photoFaceNavigation = faceRefresh || null;
    if (more && state.photoWindow) return state.photoWindow.loadMore();
    if (!state.searching && !state.coverMode && window.PhotoTimeline) return showTimeline(more, undefined, faceRefresh);
    if (!state.searching && state.coverMode && state.person && window.PhotoWindow) return loadCoverWindow(more, faceRefresh);
    const seq = ++state.photoSeq; state.busy.add("photos"); $("photos-more").disabled = true;
    if (state.timeline && state.timeline.suspend) state.timeline.suspend();
    $("timeline").hidden = true; $("photos").hidden = false;
    const personId = state.person && state.person.person_id;
    const collectionId = state.collection && state.collectionMode === "photos" ? state.collection.collection_id : null;
    if (!more) {
      $("photos").replaceChildren(); state.photoCursor = null; state.photoIds = []; state.photoListSeq++;
      state.photoHasMore = false; if (state.photoPager) state.photoPager.reset();
      updatePreviewNavigation();
    }
    $("photo-note").textContent = "正在加载照片……";
    try {
      let page;
      if (state.searching) {
        const body = { ...state.searchBody };
        if (more && state.photoCursor) { body.cursor = state.photoCursor; body.search_session_id = state.searchSession; }
        page = await api("/search?include_locations=true", body);
      } else {
        const values = { limit: 60, include_locations: true, order: "effective_desc" }; if (more && state.photoCursor) values.cursor = state.photoCursor;
        page = collectionId
          ? await api(collectionPath(state.collection, "/photos") + params(values))
          : await api("/persons/" + personId + "/photos" + params(values));
      }
      if (seq !== state.photoSeq || (collectionId ? !state.collection || collectionId !== state.collection.collection_id : !state.person || personId !== state.person.person_id)) return false;
      if (state.searching) state.searchSession = page.search_session_id;
      if (!more && state.searching && state.person && window.PhotoWindow && page.query && page.search_session_id && (page.hits || []).length) {
        state.busy.delete("photos"); $("photos-more").disabled = false;
        return await loadPersonSearchWindow(page, seq, personId, "rank", null);
      }
      if (page.person) applyAlbumPerson(page.person);
      if (page.collection) { state.collection = { ...state.collection, ...page.collection }; collectionHeading(); }
      renderPhotos(page.assets || page.hits || []); state.photoCursor = page.next_cursor || null;
      if (!more) restorePreviewAfterFaceRefresh();
      state.photoHasMore = Boolean(page.has_more && page.next_cursor);
      $("photos-more").hidden = !state.photoHasMore; syncDirectoryPagers();
      $("photo-note").textContent = $("photos").children.length ? (collectionId ? "点照片查看大图；合集只把人物放在一起浏览。" : state.coverMode ? "点一张喜欢的照片，再选这个人的脸设为封面。" : state.searching ? "搜索结果仅包含这个人的照片。点“全部照片”返回相册。" + (page.candidates_truncated ? " 搜索结果较多，请缩小查询范围。" : "") : "点照片查看大图；认错了可选择对应的人脸更正。") : (state.searching ? emptySearchNote(page) : collectionId ? "这个合集还没有照片。" : "这个人物还没有照片。");
      return true;
    } catch (error) { if (seq === state.photoSeq) { $("photo-note").textContent = errorText(error); $("photos-more").hidden = !state.photoHasMore; } return false; }
    finally { if (seq === state.photoSeq) { state.busy.delete("photos"); $("photos-more").disabled = false; updatePreviewNavigation(); syncDirectoryPagers(); } }
  }
  function readContextPersonWindow(personId) {
    try {
      const record = window.history && window.history.state && window.history.state.__contextPersonWindow;
      if (!record || Number(record.personId) !== personId || !record.key) return null;
      const saved = JSON.parse(window.sessionStorage.getItem(record.key) || "null");
      return saved && Number(saved.personId) === personId && saved.window ? saved : {mode:"invalid", personId};
    } catch (_) { return {mode:"invalid", personId}; }
  }
  function saveContextPersonWindow(owner, activeId) {
    if (!state.person || !owner || owner !== state.photoWindow || !owner.serialize || (!state.searching && !state.coverMode)) return false;
    const mode = state.searching ? "search" : "cover";
    const saved = owner.serialize(tile => mode === "search" ? tile.searchHit : tile.personPhotoData);
    if (!saved || !saved.entries.some(entry => entry.assets && entry.assets.some(item => item && String(item.asset_id) === String(activeId)))) return false;
    const key = "aisearch.person-context-window." + requestId();
    const page = state.personSearchPage;
    const data = {personId:Number(state.person.person_id), mode, window:saved, assetId:String(activeId),
      searchBody:state.searchBody, order:state.personSearchOrder, query:$("photo-query").value,
      page:page && {search_session_id:page.search_session_id, catalog_filter_revision:page.catalog_filter_revision,
        query:page.query, channels:page.channels, candidates_truncated:page.candidates_truncated}};
    try {
      window.sessionStorage.setItem(key, JSON.stringify(data));
      const historyState = Object.assign({}, window.history.state || {});
      historyState.__contextPersonWindow = {key, personId:data.personId};
      window.history.replaceState(historyState, "", window.location.href); return true;
    } catch (_) { try { window.sessionStorage.removeItem(key); } catch (_) {} return false; }
  }
  async function restoreContextPersonWindow(saved) {
    const personId = Number(state.person.person_id), albumSeq = state.albumViewSeq, returnEpoch = contextReturnEpoch;
    if (state.photoWindow) { state.photoWindow.dispose(); state.photoWindow = null; state.photoWindowViewerTile = null; }
    $("photos").replaceChildren();
    if (saved.mode === "search" && saved.page && saved.page.search_session_id && saved.searchBody) {
      state.searching = true; state.coverMode = false; state.searchBody = saved.searchBody; $("photo-query").value = String(saved.query || "");
      if (state.timeline && state.timeline.suspend) state.timeline.suspend();
      $("timeline").hidden = true; $("photos").hidden = false;
      const seq = ++state.photoSeq; state.photoListSeq++;
      await loadPersonSearchWindow(saved.page, seq, personId, saved.order, saved.window);
    } else if (saved.mode === "cover") {
      state.searching = false; state.coverMode = true; albumHeading(); await loadCoverWindow(false, null, saved.window);
    } else { $("photo-note").textContent = "原人物照片范围无法恢复，请重新打开。"; return; }
    if (state.albumViewSeq !== albumSeq || returnEpoch !== contextReturnEpoch || !state.photoWindow) return;
    const target = state.photoWindow.viewerFocusTarget(saved.assetId);
    if (!target) { $("photo-note").textContent = "原照片不可恢复，请重新打开相册。"; return; }
    if (target.scrollIntoView) target.scrollIntoView({block:"center", inline:"nearest"});
  }

  function previewPosition() {
    if ((!state.person && !state.collection) || state.previewListSeq !== state.photoListSeq) return -1;
    return state.photoIds.indexOf(state.previewAssetId);
  }
  function previewNode(name) { return state.previewUI && state.previewUI[name]; }
  function restorePreviewAfterFaceRefresh() {
    const binding = state.photoFaceNavigation; state.photoFaceNavigation = null;
    if (!binding || binding.albumViewSeq !== state.albumViewSeq || binding.previewSeq !== state.previewSeq
        || binding.handle !== state.previewHandle || !state.previewHandle || !state.previewHandle.dialog.open
        || !state.photoIds.includes(state.previewAssetId)) return;
    state.previewListSeq = state.photoListSeq;
  }
  async function refreshAfterPhotoFaceWrite(albumViewSeq) {
    notifyPeopleChanged();
    if (albumViewSeq !== state.albumViewSeq) return;
    const seq = (state.photoFaceRefreshSeq || 0) + 1; state.photoFaceRefreshSeq = seq;
    const person = state.person, collection = state.collection;
    const binding = { albumViewSeq, previewSeq: state.previewSeq, handle: state.previewHandle };
    const stillCurrent = () => seq === state.photoFaceRefreshSeq && albumViewSeq === state.albumViewSeq;
    if (person) {
      // The album summary resolves the current effective display cover; the raw
      // person record only carries a stored manual cover and has no thumbnail URL.
      const updated = (await api("/persons/" + person.person_id + "/photos?limit=1")).person;
      if (!stillCurrent() || !state.person || state.person.person_id !== person.person_id) return;
      state.person = updated; albumHeading();
      // Reuse the current album/search scope; do not recreate or close the viewer.
      if (!await loadPhotos(false, binding)) throw new Error("人物照片列表刷新未完成");
    } else if (collection) {
      // Supersede reads started before the write, even if their busy guards are set.
      state.collectionSeq++; state.busy.delete("collectionPeopleLoad");
      state.collectionFaceSeq = (state.collectionFaceSeq || 0) + 1; state.busy.delete("collectionFacesLoad");
      const updated = await reloadCollectionSummary(collection, stillCurrent);
      if (!stillCurrent() || state.collection !== collection) return;
      state.collection = updated; collectionHeading();
      if (state.collectionMode === "photos") {
        state.collectionFaceLoadedIds = []; state.collectionFaceCards = new Map();
        $("collection-faces").replaceChildren();
        if (!await loadPhotos(false, binding)) throw new Error("合集照片列表刷新未完成");
      } else {
        const refreshed = await Promise.all([loadCollectionPeople(false, updated), loadCollectionFaces(false, updated)]);
        if (refreshed.some(value => value === false)) throw new Error("人物合集刷新未完成");
      }
    } else if (!$("library").hidden) {
      await refreshPeopleViews();
    }
  }
  function createPreviewUI(assetId, returnFocus, mediaType) {
    const albumViewSeq = state.albumViewSeq;
    const viewerTimelineOwner = state.previewTimelineOwner;
    const viewerTimelineNavigation = state.previewTimelineNavigation;
    const viewerListSeq = state.photoListSeq;
    if (!window.AIPhotoInfo) {
      const dialog = $("preview"), image = $("preview-image");
      state.previewUI = { dialog, image, note: $("preview-note"), faces: $("preview-faces"),
        faceDetail: $("face-detail"), review: $("review"), nav: $("preview-nav"),
        position: $("preview-position"), previous: $("preview-prev"), next: $("preview-next") };
      state.previewHandle = { dialog, image, close: () => dialog.close(),
        setAsset(id) { image.hidden = false; image.src = mediaURL(photoURL(id, "preview")); },
        setPosition(value) { state.previewUI.position.textContent = value; state.previewUI.nav.hidden = !value; },
        setNavigationEnabled(previous, next) { state.previewUI.previous.disabled = !previous; state.previewUI.next.disabled = !next; } };
      image.src = mediaURL(photoURL(assetId, "preview"));
      if (typeof window.AIPhotoInfo === "undefined") state.previewInfoMount = null;
      dialog.showModal(); closeOnBackdrop(dialog);
      $("preview-close").addEventListener("click", () => dialog.close());
      state.previewUI.faceDetail.addEventListener("click", sourceDetail);
      state.previewUI.previous.addEventListener("click", () => movePreview(-1));
      state.previewUI.next.addEventListener("click", () => movePreview(1));
      dialog.addEventListener("close", () => { state.previewSeq++; state.previewAssetId = null; image.removeAttribute("src"); state.previewUI.nav.hidden = true; state.previewHandle = null; state.previewUI = null; updatePreviewNavigation(); });
      return;
    }
    const extension = node("section", undefined, "pa-preview-extension");
    const note = node("p", "正在读取这张照片的人脸……", "hint"); note.setAttribute("role", "status");
    const faces = node("div", undefined, "pa-face-row");
    const faceDetail = button("尝试原图细节识别", sourceDetail); faceDetail.hidden = true;
    const review = button("查看识别更新待确认", () => {
      const id = state.previewAssetId;
      if (state.previewReviewFailed) { loadPreviewReviews(id, state.previewSeq); return; }
      state.previewHandle.close(); if (window.AIPersonTools) window.AIPersonTools.openReview(id);
    }); review.hidden = true;
    extension.append(note, faces, faceDetail, review);
    state.previewUI = { note, faces, faceDetail, review };
    const viewerUI = state.previewUI;
    state.previewHandle = window.AIPhotoInfo.open(assetId, {
      mediaType: mediaType, title: "人物照片", alt: "人物相册照片", extension: extension, returnFocus: id => {
        const owner = viewerTimelineNavigation && viewerTimelineNavigation.owner ? viewerTimelineNavigation.owner() : viewerTimelineOwner;
        const target = owner && owner.viewerFocusTarget ? owner.viewerFocusTarget(id) : returnFocus;
        return target && target.querySelector ? (target.querySelector(".pa-photo-card") || target) : target;
      }, people: false,
      onNavigationReopen: (id, handle) => {
        const reopenOwner = viewerTimelineNavigation && viewerTimelineNavigation.owner ? viewerTimelineNavigation.owner() : viewerTimelineOwner;
        if (state.albumViewSeq !== albumViewSeq || (viewerTimelineNavigation && state.timeline !== reopenOwner && state.photoWindow !== reopenOwner) ||
            (!viewerTimelineNavigation && (state.photoListSeq !== viewerListSeq || !state.photoIds.includes(Number(id))))) {
          handle.setNavigationEnabled(false, false); handle.setNote("照片范围已变化，请关闭后重新打开。"); return;
        }
        state.previewTimelineOwner = reopenOwner; state.previewTimelineNavigation = viewerTimelineNavigation;
        state.previewHandle = handle; state.previewAssetId = Number(id); state.previewListSeq = state.photoListSeq;
        state.previewUI = viewerUI; viewerUI.dialog = handle.dialog; updatePreviewNavigation();
      },
      onContextBrowse: () => {
        const owner = viewerTimelineNavigation && viewerTimelineNavigation.owner ? viewerTimelineNavigation.owner() : viewerTimelineOwner;
        if (owner && owner === state.photoWindow) {
          const active = viewerTimelineNavigation && viewerTimelineNavigation.current && viewerTimelineNavigation.current();
          if (!saveContextPersonWindow(owner, active && active.asset_id || state.previewAssetId))
            throw new Error("当前人物照片范围无法保存，请稍后重试。");
          return;
        }
        if (!owner || !owner.snapshot || !state.timeline || owner !== state.timeline) return;
        const view = owner.snapshot(), active = viewerTimelineNavigation && viewerTimelineNavigation.current && viewerTimelineNavigation.current();
        if (active && active.anchor) { view.anchor = active.anchor; view.assetId = String(active.asset_id); }
        const historyState = Object.assign({}, window.history.state || {});
        historyState.__contextPersonView = {key:timelineKey(timelineScope()), view};
        window.history.replaceState(historyState, "", window.location.href);
      },
      onOpenFullDetails: function (id) { window.AIPhotoInfo.navigateToDetails(id, "persons"); },
      onFavoriteChanged: (_id, result) => { if (window.PhotoFavorites) { window.PhotoFavorites.applyChange($("timeline"), result); window.PhotoFavorites.applyChange($("photos"), result); } },
      onFaces: function (id, page) {
        if (Number(id) !== Number(state.previewAssetId) || !state.previewHandle || !state.previewHandle.dialog.open) return;
        renderPreviewFaces(page, Number(id), state.previewSeq, state.previewFocusFace);
      },
      onFacesError: function (id) {
        if (Number(id) === Number(state.previewAssetId) && state.previewHandle && state.previewHandle.dialog.open) previewNode("note").textContent = "人脸信息暂时无法读取。";
      },
      onFacesChanged: () => refreshAfterPhotoFaceWrite(albumViewSeq),
      beforeClose: () => !state.writing && !state.pendingWrite,
      navigation: state.previewTimelineNavigation || { previous: () => movePreview(-1), next: () => movePreview(1),
        getWindow: () => {
          const index = previewPosition();
          return index < 0 ? [] : state.photoIds.slice(Math.max(0, index - 10), index + 11).map((id) => ({ asset_id: id }));
        },
        getThumbnailWindow: id => {
          if (state.photoListSeq !== viewerListSeq || state.albumViewSeq !== albumViewSeq) throw new Error("人物范围已变化");
          const at = state.photoIds.findIndex(item => String(item) === String(id));
          if (at < 0) throw new Error("缩略图位置不可用");
          const start = Math.max(0, Math.min(at - 10, state.photoIds.length - 21)), end = Math.min(state.photoIds.length, start + 21);
          return {items:state.photoIds.slice(start, end).map(item => ({asset_id:item})),
            hasPrevious:start > 0, hasNext:end < state.photoIds.length};
        },
        extendThumbnailWindow: (direction, id, limit) => {
          if (state.photoListSeq !== viewerListSeq || state.albumViewSeq !== albumViewSeq) throw new Error("人物范围已变化");
          const rows = state.photoIds, at = rows.findIndex(item => String(item) === String(id));
          if (at < 0) throw new Error("缩略图位置不可用");
          const start = direction < 0 ? Math.max(0, at - limit) : at + 1, end = direction < 0 ? at : Math.min(rows.length, at + 1 + limit);
          return {items:rows.slice(start, end).map(item => ({asset_id:item})), hasMore:direction < 0 ? start > 0 : end < rows.length};
        },
        select: (id) => {
          const index = previewPosition(), target = state.photoIds.findIndex((item) => String(item) === id);
          if (index >= 0 && target >= 0) return movePreview(target - index);
        } },
      onClose: () => {
        const navigation = state.previewTimelineNavigation, owner = state.previewTimelineOwner;
        const last = navigation && navigation.current(), valid = navigation && navigation.valid();
        const moved = navigation && (navigation.needsRestore ? navigation.needsRestore() : last && String(last.asset_id) !== String(assetId));
        if (navigation) navigation.dispose();
        state.previewTimelineNavigation = null; state.previewTimelineOwner = null;
        if (valid && last && (moved || state.timeline === owner) && (state.timeline === owner || state.photoWindow === owner) && owner.setReturnAnchor) {
          const restored = (owner.restoreViewerAsset || owner.setReturnAnchor)(last.asset_id, last.anchor);
          if (window.PhotoTimeline && window.PhotoTimeline.recheckReturn) window.PhotoTimeline.recheckReturn(owner, last.asset_id, restored,
            () => (state.timeline === owner || state.photoWindow === owner) && state.albumViewSeq === albumViewSeq && !state.previewHandle);
        }
        state.previewSeq++; state.previewAssetId = null; state.previewHandle = null; state.previewUI = null;
        updatePreviewNavigation();
      }
    });
    state.previewUI.dialog = state.previewHandle.dialog;
  }
  function updatePreviewNavigation() {
    if (!state.previewHandle) return;
    if (state.previewTimelineNavigation) { state.previewTimelineNavigation.refresh(); return; }
    const index = previewPosition(); const enabled = index >= 0 && state.previewHandle.dialog.open;
    state.previewHandle.setPosition(enabled ? "第 " + (index + 1) + " 张" : "");
    state.previewHandle.setNavigationEnabled(enabled && index > 0 && !state.previewMoving && !state.writing,
      enabled && !state.previewMoving && !state.writing && (index < state.photoIds.length - 1 || Boolean(state.photoCursor)));
  }
  async function movePreview(step) {
    if (state.previewMoving || state.writing || state.pendingWrite || !state.previewHandle || !state.previewHandle.dialog.open) return;
    const index = previewPosition(); if (index < 0 || index + step < 0) return;
    const listSeq = state.photoListSeq; const previewSeq = state.previewSeq;
    state.previewMoving = true; updatePreviewNavigation();
    try {
      if (index + step >= state.photoIds.length) {
        if (!state.photoCursor) return;
        const loaded = await loadPhotos(true);
        if (previewSeq !== state.previewSeq || listSeq !== state.photoListSeq || !state.previewHandle || !state.previewHandle.dialog.open) return;
        if (!loaded) { previewNode("note").textContent = "下一批照片没有加载成功，请再点“下一张”重试。"; return; }
      }
      if (listSeq !== state.photoListSeq || !state.previewHandle || !state.previewHandle.dialog.open) return;
      const next = state.photoIds[index + step];
      if (next !== undefined) await preview(next);
    } finally { state.previewMoving = false; updatePreviewNavigation(); }
  }
  function renderPreviewFaces(page, id, seq, focusFace) {
    if (seq !== state.previewSeq || id !== Number(state.previewAssetId) || !state.previewHandle || !state.previewHandle.dialog.open) return;
    previewNode("faces").replaceChildren();
    if (state.collection) {
      previewNode("faceDetail").hidden = true; previewNode("review").hidden = true;
      if (focusFace) {
        const focused = node("div", undefined, "pa-person-card pa-collection-face-focus");
        if (focusFace.thumbnail_url) focused.append(picture(focusFace.thumbnail_url, "本次单独收录的人脸", "pa-avatar"));
        focused.append(node("strong", "本合集单独收录的人脸"));
        focused.append(node("span", focusFace.status === "CURRENT" ? "照片已打开，旁边显示本次收录的对应人脸。" : "照片已打开；原人脸暂不可用，收录锚点仍保留。", "hint"));
        previewNode("faces").append(focused);
      }
      previewNode("note").textContent = focusFace ? "已打开原照片，并标出本次单独收录的人脸。" : "人物合集只用于集中浏览照片。";
      return;
    }
    const faces = (page.faces || []).slice();
    const selectedId = state.person && state.person.person_id;
    faces.sort((a, b) => Number(b.assigned_person_id === selectedId) - Number(a.assigned_person_id === selectedId));
    // Ordinary face actions live in the shared manager. This extension only
    // renders matching faces while the person-specific cover picker is active.
    if (state.coverMode) faces.forEach((face) => {
      if (face.assigned_person_id !== selectedId) return;
      const card = node("div", undefined, "pa-person-card pa-selected-person");
      card.append(node("strong", "本相册的人"));
      card.append(picture(face.thumbnail_url, "选择这张脸", "pa-avatar"), node("span", face.assigned_person_name ? "当前：" + face.assigned_person_name : "当前：未命名的人"));
      const cover = button("设为封面", () => saveCover(face.face_id, cover));
      card.append(cover);
      previewNode("faces").append(card);
    });
    const hasDetail = faces.some((face) => face.source_detail);
    previewNode("faceDetail").hidden = state.coverMode || hasDetail;
    previewNode("faceDetail").disabled = state.detailBusyAssets.has(Number(id));
    previewNode("note").textContent = state.coverMode
      ? (previewNode("faces").children.length ? "选择喜欢的人脸，设为这个人物的封面。" : "这里没有当前人物的可用人脸，请换一张照片。")
      : faces.some((face) => face.automatic_detail) ? "已按原图完成识别；请使用照片信息栏中的“管理人脸”整理单张人脸。"
        : hasDetail ? "原图细节结果只供人工检查；请使用照片信息栏中的“管理人脸”整理单张人脸。"
          : faces.length ? "请使用照片信息栏中的“管理人脸”整理单张人脸。" + (page.has_more ? "此处仅展示前 200 张脸。" : "")
            : "没有可整理的人脸；尚未分析、没有检测到或识别更新待确认时会出现这种情况。";
  }
  async function preview(id, returnFocus, focusFace, timelineItem, mediaType) {
    const seq = ++state.previewSeq;
    state.previewAssetId = id; state.previewListSeq = state.photoListSeq; state.previewFocusFace = focusFace || null;
    if (!state.previewHandle && timelineItem && state.photoWindow && (state.coverMode || state.searching)) {
      state.previewTimelineOwner = state.photoWindow;
      state.previewTimelineNavigation = personWindowNavigation(state.photoWindow, state.photoWindow.viewerFocusTarget(id) || returnFocus, id);
    } else if (!state.previewHandle && timelineItem && state.timeline && state.timeline.viewerNavigation) {
      state.previewTimelineOwner = state.timeline;
      state.previewTimelineNavigation = state.timeline.viewerNavigation(timelineItem, item => { preview(Number(item.asset_id), null, null, null, item.media_type); return true; },
        () => !state.writing && !state.pendingWrite);
    }
    if (!state.previewHandle) {
      createPreviewUI(id, returnFocus, mediaType || (timelineItem && timelineItem.media_type));
      if (state.previewTimelineNavigation) state.previewTimelineNavigation.bind(state.previewHandle);
    } else state.previewHandle.setAsset(id, {mediaType: mediaType || (timelineItem && timelineItem.media_type)});
    previewNode("faces").replaceChildren();
    previewNode("review").hidden = true;
    previewNode("note").textContent = "正在读取这张照片的人脸……";
    updatePreviewNavigation();
    loadPreviewReviews(id, seq);
  }
  async function loadPreviewReviews(id, seq) {
    const reviewSeq = (state.previewReviewSeq || 0) + 1; state.previewReviewSeq = reviewSeq;
    state.previewReviewFailed = false;
    try {
      const page = await api("/assets/" + id + "/face-review?limit=1");
      if (reviewSeq !== state.previewReviewSeq || seq !== state.previewSeq || id !== state.previewAssetId || !state.previewHandle || !state.previewHandle.dialog.open || state.collection) return;
      previewNode("review").hidden = !page.groups.length; previewNode("review").textContent = "查看这张照片的识别更新待确认";
    } catch (error) {
      if (reviewSeq !== state.previewReviewSeq || seq !== state.previewSeq || id !== state.previewAssetId || !state.previewHandle || !state.previewHandle.dialog.open || state.collection) return;
      state.previewReviewFailed = true; previewNode("review").hidden = false; previewNode("review").textContent = "重试读取识别更新提示";
    }
  }
  async function sourceDetail() {
    const assetId = state.previewAssetId;
    const previewSeq = state.previewSeq;
    if (!assetId || state.detailBusyAssets.has(Number(assetId)) || !state.previewHandle || !state.previewHandle.dialog.open) return;
    state.detailBusyAssets.add(Number(assetId));
    const control = previewNode("faceDetail"); control.disabled = true;
    control.textContent = "已排队，等待原图处理……";
    previewNode("note").textContent = "正在排队处理这张照片。原图细节结果会单独显示，需你手动指定人物。";
    const stillCurrent = () => previewSeq === state.previewSeq && assetId === state.previewAssetId && state.previewHandle && state.previewHandle.dialog.open;
    try {
      const queued = await api("/assets/" + assetId + "/face-detail", {}, "POST");
      if (queued.already_available) {
        control.hidden = true;
        previewNode("note").textContent = "这张照片已有原图细节识别结果；结果仅用于人工检查与指定人物。";
        if (queued.job_id && stillCurrent()) await preview(assetId);
        return;
      }
      const deadline = Date.now() + 180000;
      while (stillCurrent() && Date.now() < deadline) {
        await new Promise((resolve) => setTimeout(resolve, 500));
        if (!stillCurrent()) return;
        const job = await api("/jobs/" + encodeURIComponent(queued.job_id));
        if (job.state === "SUCCEEDED") {
          control.hidden = true;
          previewNode("note").textContent = "原图细节识别完成。新结果需你手动指定人物，不会自动归组。";
          await preview(assetId);
          return;
        }
        if (["FAILED", "BLOCKED", "CANCELLED"].includes(job.state)) {
          control.disabled = false; control.textContent = "重试原图细节识别";
          previewNode("note").textContent = "原图细节识别没有完成（" + job.state + "），可重试；已有结果和人物归属未改动。";
          return;
        }
        previewNode("note").textContent = job.state === "RUNNING"
          ? "正在用原图细节处理这张照片……请稍候。"
          : "这张照片已排队等待原图细节处理……";
      }
      if (stillCurrent()) {
        control.disabled = false; control.textContent = "查看原图细节任务";
        previewNode("note").textContent = "任务仍在队列中；关闭照片不会取消它，稍后可重新查看状态。";
      }
    } catch (error) {
      if (stillCurrent()) {
        control.disabled = false; control.textContent = "重试原图细节识别";
        previewNode("note").textContent = "原图细节识别没有排入队列：" + errorText(error);
      }
    } finally {
      state.detailBusyAssets.delete(Number(assetId));
      if (!control.hidden && state.previewAssetId === assetId) control.disabled = false;
    }
  }
  async function saveCover(faceId, control) {
    if (!state.person || state.writing) return;
    const person = state.person; const previewSeq = state.previewSeq;
    state.writing = true; control.disabled = true; updatePreviewNavigation();
    try {
      const result = await api("/persons/" + person.person_id + "/cover",
        { face_id: faceId, expected_revision: person.revision }, "PUT");
      loadPeople(false);
      if (state.person && state.person.person_id === person.person_id) {
        state.person = result.person; state.coverMode = false; albumHeading(); loadPhotos(false);
        if (previewSeq === state.previewSeq) {
          state.writing = false;
          control.disabled = false;
          updatePreviewNavigation();
          state.previewHandle.close();
        }
        message("已更换人物封面。", true);
      }
    } catch (error) { if (previewSeq === state.previewSeq) previewNode("note").textContent = errorText(error); }
    finally { state.writing = false; control.disabled = false; updatePreviewNavigation(); }
  }
  function editBase(edit, title, note) {
    if (state.pendingWrite) { message(errorText({code:"PENDING_WRITE"})); return false; }
    if (state.writing) return false;
    state.edit = edit; state.chosen = null; state.editSeq++; state.choiceSeq++;
    $("edit-title").textContent = title; $("edit-note").textContent = note;
    $("edit-error").textContent = ""; $("choices").replaceChildren(); $("choice-more").hidden = true;
    $("edit-query").value = edit.mode === "name" ? edit.person.name || "" : "";
    $("edit-query").disabled = false;
    $("edit-find").hidden = edit.mode === "name"; $("edit-label").textContent = edit.mode === "name" ? "名字" : "搜索并选择人物";
    $("edit-submit").textContent = edit.mode === "name" ? "保存名字" : (edit.mode === "merge" || edit.mode === "batchMerge") ? "确认并入所选人物" : "归到所选人物";
    $("edit-submit").disabled = edit.mode !== "name";
    $("create-person").hidden = !(edit.mode === "face" && edit.allowCreatePerson && !state.batchMode && !edit.face.assigned_person_id);
    $("create-person").disabled = false;
    $("create-person-note").hidden = $("create-person").hidden;
    $("edit").showModal(); $("edit-query").focus(); return true;
  }
  function editFace(face, options) {
    options = options || {};
    if (editBase({ mode: "face", face }, "这张脸是谁？", "只整理选中的这张脸。合照里的其他人保持原来的归属。")) {
      state.edit.allowCreatePerson = options.allowCreatePerson === true && !state.batchMode;
      $("create-person").hidden = !state.edit.allowCreatePerson || Boolean(face.assigned_person_id);
      $("create-person-note").hidden = $("create-person").hidden;
      const crop = picture(face.thumbnail_url, "正在更正的人脸", "pa-avatar"); $("choices").append(crop);
      if (face.assigned_person_id) $("choices").append(button("不是这个人，移出人物", () => writeFace("unassign")));
      loadChoices(false);
    }
  }
  function editMerge(person) {
    if (editBase({ mode: "merge", person }, "这是同一个人", "选择已有的人物，把这个分组的照片并进去。合并后不可撤销。")) loadChoices(false);
  }
  function editBatchFaces(faces) {
    if (!faces.length || faces.length > 500) return;
    if (editBase({ mode: "batchFaces", faces: faces.map((face) => ({ ...face })) }, "更正所选人脸", "仅修改所选 " + faces.length + " 张脸，不影响合照里的其他人。")) {
      loadChoices(false);
    }
  }
  function editBatchMerge() {
    if (state.hiddenView || state.writing || !state.selectedPeople.size) return;
    const sources = Array.from(state.selectedPeople).map((id) => state.selectedPeopleSnapshots.get(id));
    if (sources.some((person) => !person)) { message("人物选择已失效，请取消后重新选择。"); return; }
    if (editBase({ mode: "batchMerge", sources }, "合并到已有的人物", "来源：" + sources.map(name).join("、") + "。选择目标后一次原子合并，合并后不可撤销。")) loadChoices(false);
  }
  async function loadChoices(more) {
    if (!state.edit || state.edit.mode === "name" || state.writing) return;
    const seq = ++state.choiceSeq; const editSeq = state.editSeq;
    const query = $("edit-query").value.trim(); const values = { kind: "all", q: query, sort: "photos_desc", limit: 20 };
    if (more && state.choiceCursor && query === state.choiceQuery) values.cursor = state.choiceCursor;
    else $("choices").querySelectorAll(".pa-choice").forEach((item) => item.remove());
    state.choiceQuery = query; state.chosen = null; $("edit-submit").disabled = true;
    $("choice-more").disabled = true;
    try {
      const page = await api("/persons/browse" + params(values)); if (seq !== state.choiceSeq || editSeq !== state.editSeq) return;
      page.persons.forEach((person) => {
        if (state.edit.person && person.person_id === state.edit.person.person_id) return;
        if (state.edit.sources && state.edit.sources.some((source) => source.person_id === person.person_id)) return;
        const card = button("", () => {
          state.chosen = person; $("choices").querySelectorAll(".pa-choice").forEach((item) => item.setAttribute("aria-pressed", "false"));
          card.setAttribute("aria-pressed", "true"); $("edit-submit").disabled = false;
          if (state.edit.mode === "batchMerge") $("edit-note").textContent = "将“" + state.edit.sources.map(name).join("、") + "”一次合并到“" + name(person) + "”。合并后不可撤销。";
        }, "pa-choice"); card.setAttribute("aria-pressed", "false");
        card.append(picture(person.thumbnail_url, name(person), "pa-choice-avatar"), node("span", name(person) + " · " + person.asset_count + " 张")); $("choices").append(card);
      });
      state.choiceCursor = page.next_cursor; $("choice-more").hidden = !page.has_more;
      $("edit-error").textContent = page.persons.length ? "" : "没有找到人物，试试其他名字。";
    } catch (error) { if (seq === state.choiceSeq) $("edit-error").textContent = errorText(error); }
    finally { if (seq === state.choiceSeq) $("choice-more").disabled = false; }
  }
  async function createPersonFromFace() {
    if (state.pendingWrite) { message(errorText({code:"PENDING_WRITE"})); return; }
    const face = state.edit && state.edit.mode === "face" ? state.edit.face : null;
    if (!face || state.batchMode || face.assigned_person_id || state.writing) return;
    let intent = state.createPersonIntent;
    if (!intent || intent.face_id !== face.face_id || intent.expected_control_revision !== Number(face.control_revision || 0)) {
      intent = { face_id: face.face_id, expected_control_revision: Number(face.control_revision || 0), request_id: requestId() };
      state.createPersonIntent = intent;
    }
    state.writing = true; $("create-person").disabled = true; $("edit-submit").disabled = true; $("edit-cancel").disabled = true;
    $("edit-error").textContent = "正在新建未命名人物……";
    try {
      await api("/faces/" + encodeURIComponent(intent.face_id) + "/create-person", {
        contract_version: "p4-person-create-from-face.v1",
        request_id: intent.request_id,
        expected_control_revision: intent.expected_control_revision,
      }, "POST");
      state.createPersonIntent = null;
      $("edit").close(); state.editSeq++; state.choiceSeq++;
      notifyPeopleChanged();
      message("已新建未命名人物（1 张脸）", true);
      loadPeople(false);
      if (state.libraryView === "faces") {
        const openGroups = Array.from($("inbox-cards").children)
          .filter((item) => item.open && item.groupKey).map((item) => item.groupKey);
        loadInbox(false, openGroups);
      }
      if (state.inboxHiddenVisible) loadHiddenFaces(false);
    } catch (error) {
      // A transport failure leaves commit status unknown; retain this intent's request_id
      // so clicking retry cannot create a second person. HTTP responses are definitive.
      if (error.status && error.status < 500) state.createPersonIntent = null;
      $("edit-error").textContent = error.status === 409
        ? "整理状态有更新，请刷新后重新选择这张脸。"
        : errorText(error);
      $("create-person").hidden = false;
    } finally {
      state.writing = false; $("create-person").disabled = false; $("edit-cancel").disabled = false;
      if (state.edit && state.edit.mode === "face") $("edit-submit").disabled = !state.chosen;
    }
  }
  async function refreshAfterWrite(result, label) {
    const albumSeq = state.albumViewSeq, personId = state.person && Number(state.person.person_id);
    if (result.operation_type === "FACE_REGROUP") {
      label = "已归组 " + result.grouped_faces + " 张脸 · 新增 " + result.new_persons + " 个人物 · " + result.remaining_faces + " 张仍需整理";
    }
    message(label, result.operation_type !== "FACE_REGROUP");
    if ($("edit").open) $("edit").close(); state.editSeq++; state.choiceSeq++;
    notifyPeopleChanged();
    const refreshed = await refreshPeopleViews().catch(() => ({ hiddenRefreshed: false }));
    if (refreshed.hiddenRefreshed === false) {
      message(label + "；已忽略列表刷新失败。请点“刷新”重试查看，不要重复提交归属。");
    }
    if (typeof window !== "undefined" && window.AIPersonTools) window.AIPersonTools.refreshVisible();
    if (personId && state.albumViewSeq === albumSeq && state.person && Number(state.person.person_id) === personId) {
      try {
        // The detail endpoint does not contain the effective album avatar or its URL.
        const page = await api("/persons/" + personId + "/photos?limit=1");
        if (state.albumViewSeq !== albumSeq || !state.person || Number(state.person.person_id) !== personId) return;
        if (!page.person || !Number.isSafeInteger(Number(page.person.person_id))) throw new Error("人物摘要不可用");
        if (Number(page.person.person_id) === personId) applyAlbumPerson(page.person);
        else { state.person = page.person; albumHeading(); }
        state.searching = false; $("photo-query").value = "";
        if (await loadPhotos(false) === false && state.albumViewSeq === albumSeq) throw new Error("人物照片列表刷新未完成");
      } catch (error) { if (state.albumViewSeq === albumSeq) message(label + "；人物相册刷新失败，请返回人物列表后重新打开。" + errorText(error)); }
    }
  }
  function refreshAfterRename(result, intent) {
    if ($("edit").open) $("edit").close(); state.editSeq++; state.choiceSeq++;
    message(intent.label, true);
    notifyPeopleChanged();
    // Reject a pre-write directory request even while the album is open; otherwise
    // returning to the list can reuse that request and clear its dirty marker.
    if (state.peopleLoadPromise) {
      state.listSeq++; state.peopleLoadPromise = null; state.peopleLoadBinding = null; state.busy.delete("people");
    }
    const id = Number(intent.path.match(/\/persons\/(\d+)\/label$/)[1]);
    const item = (result.items || []).find((entry) => Number(entry.entity_id) === id);
    if (state.person && Number(state.person.person_id) === id) {
      if (item && Number.isSafeInteger(Number(item.revision)) && Number(item.revision) > 0) {
        applyAlbumPerson({ person_id: id, name: intent.body.name, revision: Number(item.revision) });
      }
      // The server is authoritative for normalization; the album and revision
      // guards reject late responses without discarding concurrent photo pages.
      refreshAlbumPerson(() => message(intent.label + "；人物详情刷新失败，请返回列表后刷新。"));
    }
    if (!$("library").hidden) {
      if (peopleDirectoryActive()) loadPeople(false);
      else if (state.libraryView === "faces") loadInbox(false);
      else if (state.libraryView === "ignored" && state.ignoredObject === "faces") loadHiddenFaces(false);
    }
    if (typeof window !== "undefined" && window.AIPersonTools) window.AIPersonTools.refreshVisible();
  }
  async function mutate(path, body, method, label) {
    if (state.writing) throw { code: "WRITE_BUSY" };
    const payload = { ...body }; delete payload.request_id;
    const key = JSON.stringify([path, method || "POST", payload]);
    if (state.pendingWrite && state.pendingWrite.key !== key) throw { code: "PENDING_WRITE" };
    const intent = state.pendingWrite || { key, path, method, label, body: { ...payload, request_id: body.request_id || requestId() } };
    state.pendingWrite = intent; state.writing = true;
    renderPeopleManagement(); renderFaceManagement(); updateCollectionSelection();
    if (typeof window !== "undefined" && window.AIPersonTools) window.AIPersonTools.writeStateChanged();
    $("edit-submit").disabled = true; $("edit-cancel").disabled = true;
    try {
      const result = await api(intent.path, intent.body, intent.method);
      state.pendingWrite = null; $("write-retry").hidden = true;
      if (path === "/face-assignments/batch") { state.selectedInboxFaces.clear(); inboxFaceSnapshots.clear(); inboxSelectedFaceGroups.clear(); state.selectedHiddenFaces.clear(); }
      if (/\/persons\/merge$/.test(path)) { state.selectedPeople.clear(); state.selectedPeopleSnapshots.clear(); renderPeopleManagement(); }
      if (method === "PUT" && /\/persons\/\d+\/label$/.test(intent.path)) refreshAfterRename(result, intent);
      else await refreshAfterWrite(result, label);
      return result;
    } catch (error) {
      if (error.status && error.status < 500) state.pendingWrite = null;
      $("write-retry").hidden = !state.pendingWrite;
      if (state.pendingWrite) message("保存结果尚未确认，请重试上次保存以读取实际结果。");
      throw error;
    } finally {
      state.writing = false; $("edit-submit").disabled = state.edit && state.edit.mode !== "name" && !state.chosen;
      $("edit-cancel").disabled = false;
      renderPeopleManagement();
      renderFaceManagement();
      if (typeof window !== "undefined" && window.AIPersonTools) window.AIPersonTools.writeStateChanged();
    }
  }
  async function write(path, body, method, label) {
    if (state.writing) return;
    $("edit-error").textContent = "正在保存……";
    try { await mutate(path, body, method, label); }
    catch (error) {
      if (error.details && error.details.reason === "NAME_IN_USE" && state.edit && state.edit.mode === "name") {
        const source = state.edit.person;
        try {
          const target = await api("/persons/" + error.details.target_person_id);
          state.edit = { mode: "merge", person: source }; state.chosen = target;
          $("edit-title").textContent = "已有这个名字的人";
          $("edit-note").textContent = "“" + name(target) + "”已经存在。确认后会把这两组照片并成一个人物。";
          $("edit-query").disabled = true; $("edit-submit").disabled = false;
          $("edit-submit").textContent = "确认并入“" + name(target) + "”"; $("edit-error").textContent = "";
        } catch (lookupError) { $("edit-error").textContent = errorText(lookupError); }
      } else $("edit-error").textContent = errorText(error) + (error.status === 409 ? " 关闭窗口，点刷新后重新选择。" : "");
    }
  }
  function writeFace(action) {
    const edit = state.edit; if (!edit || edit.mode !== "face" || (action === "assign" && !state.chosen)) return;
    const body = { contract_version: "p3-face-correction-contracts.v1", request_id: requestId(),
      action, expected_revision: edit.face.control_revision };
    if (action === "assign") body.target_person_id = state.chosen.person_id;
    write("/faces/" + edit.face.face_id + "/assignment", body, "PUT", action === "assign" ? "已归到“" + name(state.chosen) + "”" : "已移出人物，之后可在“整理一下”找到这张脸");
  }
  function submitEdit(event) {
    event.preventDefault(); const edit = state.edit; if (!edit || state.writing) return;
    if (edit.mode === "name") {
      const value = $("edit-query").value.trim(); if (!value) { $("edit-error").textContent = "请填写名字。"; return; }
      write("/persons/" + edit.person.person_id + "/label", { request_id: requestId(), name: value, expected_revision: edit.person.revision }, "PUT", "已保存名字“" + value + "”");
    } else if (!state.chosen) { if (window.SearchHistory) window.SearchHistory.remember("person-picker", $("edit-query").value); loadChoices(false); }
    else if (edit.mode === "face") writeFace("assign");
    else if (edit.mode === "batchFaces") write("/face-assignments/batch", { contract_version: "p3-face-correction-contracts.v1",
      items: edit.faces.map((face) => ({ face_id: face.face_id, action: "assign", target_person_id: state.chosen.person_id, expected_revision: face.control_revision })) }, "POST", "已更正所选人脸归属");
    else if (edit.mode === "batchMerge") write("/persons/merge", { target_person_id: state.chosen.person_id,
      target_expected_revision: state.chosen.revision, sources: edit.sources.map((person) => ({ person_id: person.person_id, expected_revision: person.revision })) }, "POST", "已将所选人物合并到“" + name(state.chosen) + "”");
    else if (state.chosen) write("/persons/merge", { request_id: requestId(), target_person_id: state.chosen.person_id,
      target_expected_revision: state.chosen.revision, sources: [{ person_id: edit.person.person_id, expected_revision: edit.person.revision }] }, "POST", "已并入“" + name(state.chosen) + "”");
  }

  function boot() {
    loadAppMeta();
    state.libraryNavigationReady = true; state.libraryView = requestedLibraryView();
    state.organize = state.libraryView === "unnamed" || state.libraryView === "faces";
    if (state.organize) state.lastOrganizeView = state.libraryView;
    syncLibraryView();
    installDirectoryPagers();
    setSearchScopeAction = window.SearchScopeEntry ? window.SearchScopeEntry.configure({
      button: document.getElementById("global-search-scope"),
      input: document.getElementById("global-search-query"),
      getScope: function () {
        if ($("album").hidden) return null;
        if (state.collection) return { kind: "collection", collection_id: Number(state.collection.collection_id),
          instance_token: String(state.collection.instance_token), revision: Number(state.collection.revision),
          name: String(state.collection.name || "人物合集") };
        if (state.person) return { kind: "person", person_id: Number(state.person.person_id), name: String(name(state.person)) };
        return null;
      },
    }) : function () {};
    refreshSearchScopeAction();
    if (typeof window !== "undefined" && window.AIPersonTools) window.AIPersonTools.install({ api, node, button, picture, errorText, message, mutate, preview, editBatchFaces,
      isWriting: () => state.writing || Boolean(state.pendingWrite), isOrganizing: () => state.organize, currentPerson: () => state.person,
      organizeView: () => setView(true), peopleView: () => { backToLibrary(); setView(false); } });
    renderPeopleManagement();
    $("batch-merge").addEventListener("click", editBatchMerge);
    $("write-retry").addEventListener("click", async () => {
      if (!state.pendingWrite || state.writing) return;
      const intent = state.pendingWrite;
      try { if (intent.retry) await intent.retry(); else await mutate(intent.path, intent.body, intent.method, intent.label); }
      catch (error) { message(errorText(error)); }
    });
    $("people").addEventListener("click", () => setView(false)); $("organize").addEventListener("click", () => setView(true));
    $("collections-view").addEventListener("click", () => setLibraryView("collections"));
    $("unnamed").addEventListener("click", () => setLibraryView("unnamed"));
    $("unrecognized").addEventListener("click", () => setLibraryView("faces"));
    $("ignored").addEventListener("click", () => enterIgnored("faces"));
    $("ignored-object-faces").addEventListener("click", () => setIgnoredObject("faces"));
    $("ignored-object-people").addEventListener("click", () => setIgnoredObject("people"));
    $("ignored-temporary").addEventListener("click", () => setIgnoreState("TEMPORARY"));
    $("ignored-excluded").addEventListener("click", () => setIgnoreState("EXCLUDED"));
    window.addEventListener("popstate", (event) => {
      const target = event && event.state;
      if (target && target.photoViewerKey) return;
      if (target && target.personAlbumHistoryEntryId && Number.isSafeInteger(Number(target.personAlbumPersonId))) {
        if (target.personAlbumHistoryEntryId === state.albumHistoryEntryId && !$("album").hidden) return;
        if (directoryNavigationBusy()) { if (window.history.forward) window.history.forward(); return; }
        openPersonById(Number(target.personAlbumPersonId), { historyEntryId: target.personAlbumHistoryEntryId });
        return;
      }
      // The list entry below an in-page person album owns its pre-album state.
      if (state.albumHistoryEntryId && !$("album").hidden) {
        if (directoryNavigationBusy()) { if (window.history.forward) window.history.forward(); return; }
        state.albumHistoryEntryId = null;
        backToLibrary();
        return;
      }
      if (requestedPersonId()) return;
      // Shared photo viewers own same-URL history entries. Dismissing one must
      // leave its underlying album, filters, timeline and scroll position intact.
      if (requestedLibraryView() === state.libraryView) return;
      if (directoryNavigationBusy()) { writeLibraryRoute(true); return; }
      // Unwind a person opened inside a collection, then that collection if needed.
      if (!$("album").hidden) backToLibrary();
      if (!$("album").hidden) backToLibrary();
      setLibraryView(requestedLibraryView(), { history: false });
    });
    $("batch-toggle").addEventListener("click", () => {
      if (state.visibilityBusy || state.faceVisibilityBusy || state.writing || state.pendingWrite) return;
      state.batchMode = !state.batchMode;
      if (!state.batchMode) clearPeopleSelection();
      else renderPeopleManagement();
    });
    $("inbox-batch-toggle").addEventListener("click", () => {
      if (state.writing || state.pendingWrite || state.faceVisibilityBusy) return;
      state.groupSelectionEpoch = (state.groupSelectionEpoch || 0) + 1;
      if (state.inboxBatchMode) clearInboxSelection(false);
      state.inboxBatchMode = !state.inboxBatchMode; renderFaceManagement();
    });
    $("inbox-hidden-batch-toggle").addEventListener("click", () => {
      if (state.writing || state.pendingWrite || state.faceVisibilityBusy) return;
      state.groupSelectionEpoch = (state.groupSelectionEpoch || 0) + 1;
      if (state.hiddenBatchMode) clearInboxSelection(true);
      state.hiddenBatchMode = !state.hiddenBatchMode; renderFaceManagement();
    });
    $("people-clear").addEventListener("click", clearSelectedPeople);
    $("inbox-clear").addEventListener("click", () => clearInboxSelection(false));
    $("inbox-hidden-clear").addEventListener("click", () => clearInboxSelection(true));
    $("visibility-submit").addEventListener("click", submitVisibility);
    $("hidden-toggle").addEventListener("click", () => {
      if (!state.hiddenView) { enterIgnored("people"); return; }
      setLibraryView("people");
    });
    $("ignore-temporary").addEventListener("click", () => setIgnoreState("TEMPORARY"));
    $("ignore-excluded").addEventListener("click", () => setIgnoreState("EXCLUDED"));
    $("find").addEventListener("submit", (event) => { event.preventDefault(); loadPeople(false); });
    $("query").addEventListener("search", () => loadPeople(false));
    $("people-retry").addEventListener("click", () => loadPeople(false));
    $("inbox-retry").addEventListener("click", () => loadInbox(false));
    $("inbox-summary-retry").addEventListener("click", loadInboxSummary);
    $("collections-retry").addEventListener("click", reloadCollections);
    $("collection-choice").addEventListener("focus", loadCollectionChoices);
    $("inbox-collection-choice").addEventListener("focus", loadCollectionChoices);
    const syncCollectionChoices = (source, target) => { const value = source.value; if (value && Array.from(target.options).some((option) => option.value === value)) target.value = value; };
    $("collection-choice").addEventListener("change", () => syncCollectionChoices($("collection-choice"), $("inbox-collection-choice")));
    $("inbox-collection-choice").addEventListener("change", () => syncCollectionChoices($("inbox-collection-choice"), $("collection-choice")));
    $("collection-state").addEventListener("change", () => {
      const cleared = state.selectedPeople.size;
      state.selectedPeople.clear();
      renderPeopleManagement();
      if (cleared) message("已切换未加入合集筛选，并清除 " + cleared + " 项人物选择。", true);
      loadPeople(false);
    });
    $("refresh").addEventListener("click", refreshPeopleViews);
    $("inbox-previous").addEventListener("click", () => loadInbox("before"));
    $("inbox-hidden-previous").addEventListener("click", () => loadHiddenFaces("before"));
    try { state.peopleChangeToken = window.localStorage.getItem("aisearch.persons.changed"); }
    catch (error) { /* Browser storage is optional. */ }
    window.addEventListener("focus", refreshChangedPeople);
    window.addEventListener("pageshow", (event) => { if (event.persisted) refreshChangedPeople(); });
    window.addEventListener("storage", (event) => {
      if (event.key === "aisearch.persons.changed") refreshChangedPeople();
    });
    if (!state.peoplePager) $("more").addEventListener("click", () => loadPeople(true)); $("inbox-more").addEventListener("click", () => state.inboxConfirmationsPending ? flushInboxConfirmations(true) : loadInbox(true));
    $("inbox-kind").addEventListener("change", () => {
      if (state.faceVisibilityBusy || state.writing || state.pendingWrite) {
        $("inbox-kind").value = state.inboxKind || "all";
        return;
      }
      state.inboxKind = $("inbox-kind").value || "all";
      const cleared = state.selectedInboxFaces.size;
      state.selectedInboxFaces.clear(); inboxFaceSnapshots.clear(); inboxSelectedFaceGroups.clear(); state.inboxCursor = null;
      state.selectAnchors.delete("faces:inbox:list");
      state.inboxSeq++; state.inboxFilterSeq++; renderFaceManagement();
      if (cleared) message("切换待整理原因，已清除 " + cleared + " 项人脸选择。", true);
      loadInbox(false);
    });
    $("quality-toggle").addEventListener("change", () => {
      setQualityView($("quality-toggle").checked ? "all" : "clean");
    });
    $("inbox-hide-temporary").addEventListener("click", () => submitInboxVisibility(true, "TEMPORARY"));
    $("inbox-hide-excluded").addEventListener("click", () => submitInboxVisibility(true, "EXCLUDED"));
    $("inbox-collection-add").addEventListener("click", () => addSelectionToCollection(true));
    $("inbox-confirm-candidate").addEventListener("click", confirmSelectedCandidateGroup);
    $("inbox-assign").addEventListener("click", () => editSelectedInbox("assign"));
    $("inbox-unassign").addEventListener("click", () => editSelectedInbox("unassign"));
    $("inbox-auto").addEventListener("click", () => editSelectedInbox("restore_auto"));
    $("inbox-restore-submit").addEventListener("click", () => submitInboxVisibility(false));
    $("inbox-hidden-more").addEventListener("click", () => state.hiddenConfirmationsPending ? flushInboxConfirmations(true, true) : loadHiddenFaces(state.hiddenReadFailed ? false : true));
    $("rematch").addEventListener("click", () => rematchFaces(false));
    $("rematch-restart").addEventListener("click", () => rematchFaces(true));
    $("detail-batch").addEventListener("click", startDetailBatch);
    $("recognition-tools").addEventListener("toggle", () => { if ($("recognition-tools").open) loadDetailControls(); });
    $("detail-source").addEventListener("change", loadDetailBatch);
    $("detail-pause").addEventListener("click", () => changeDetailBatch("pause"));
    $("detail-resume").addEventListener("click", () => changeDetailBatch("resume"));
    $("detail-retry").addEventListener("click", () => changeDetailBatch("retry"));
    const photoReturn = photoReturnRequested();
    if (photoReturn) setBackLabel("返回查看照片");
    $("back").addEventListener("click", () => {
      const historyState = window.history && window.history.state;
      if (state.albumHistoryEntryId && historyState && historyState.personAlbumHistoryEntryId === state.albumHistoryEntryId) { window.history.back(); return; }
      if (photoReturn && window.history && window.history.length > 1) { window.history.back(); return; }
      const deepLinked = state.deepLinked;
      if (deepLinked) { state.deepLinked = false; state.linkSeq++; clearPersonRoute(); }
      backToLibrary();
    });
    $("collections-toggle").addEventListener("click", () => { $("collections-panel").hidden = !$("collections-panel").hidden; syncDirectoryPagers(); if (!$("collections-panel").hidden) loadCollections(false); });
    $("collection-create").addEventListener("click", async () => { const collection = await createCollection(); if (collection) { $("collections-panel").hidden = false; syncDirectoryPagers(); message("已新建人物合集。", true); } });
    if (!state.collectionPager) $("collections-more").addEventListener("click", () => loadCollections(true));
    $("collection-add").addEventListener("click", () => addSelectionToCollection(false));
    $("collection-photos-tab").addEventListener("click", () => { if (!state.collection || state.collectionPeopleBusy) return; if (state.collectionPeopleManage) finishCollectionPeopleManagement(); state.collectionMode = "photos"; $("collection-photos-tab").setAttribute("aria-pressed", "true"); $("collection-people-tab").setAttribute("aria-pressed", "false"); $("collection-people").hidden = true; $("collection-people-actions").hidden = true; $("collection-people-more").hidden = true; $("collection-people-retry").hidden = true; $("collection-face-section").hidden = true; $("photos").hidden = false; $("photos-more").hidden = false; syncDirectoryPagers(); loadPhotos(false); });
    $("collection-people-tab").addEventListener("click", () => { if (!state.collection || state.collectionPeopleBusy) return; if (state.collectionMode !== "people") { state.collectionPeopleManage = false; state.collectionSelectedPeople.clear(); } state.collectionMode = "people"; if (state.timeline && state.timeline.suspend) state.timeline.suspend(); refreshSearchScopeAction(); $("collection-photos-tab").setAttribute("aria-pressed", "false"); $("collection-people-tab").setAttribute("aria-pressed", "true"); $("photos").hidden = true; $("photos-more").hidden = true; $("timeline").hidden = true; $("collection-people").hidden = false; $("collection-face-section").hidden = false; $("collection-face-section").open = true; updateCollectionSelection(); updateCollectionFaceSelection(); syncDirectoryPagers(); loadCollectionPeople(false); if (!state.collectionFaceLoadedIds.length) loadCollectionFaces(false); });
    $("collection-face-section").addEventListener("toggle", () => { if ($("collection-face-section").open && state.collection && state.collectionMode === "people" && !state.collectionFaceLoadedIds.length) loadCollectionFaces(false); });
    $("collection-faces-manage").addEventListener("click", () => { if (state.collectionPeopleBusy || state.collectionFacesStale) return; state.collectionFacesManage = !state.collectionFacesManage; if (!state.collectionFacesManage) { state.selectedCollectionFaces.clear(); state.collectionFaceAnchor = null; } updateCollectionFaceSelection(); });
    $("collection-faces-select-loaded").addEventListener("click", selectLoadedCollectionFaces);
    $("collection-faces-clear").addEventListener("click", () => { state.selectedCollectionFaces.clear(); updateCollectionFaceSelection(); });
    $("collection-faces-remove").addEventListener("click", removeCollectionFaceSelection);
    $("collection-faces-retry").addEventListener("click", () => loadCollectionFaces(false));
    $("collection-faces-reload").addEventListener("click", reloadCollectionFaces);
    $("collection-faces-more").addEventListener("click", () => loadCollectionFaces(true));
    $("collection-people-retry").addEventListener("click", () => loadCollectionPeople(false));
    if (!state.collectionPeoplePager) $("collection-people-more").addEventListener("click", () => loadCollectionPeople(true));
    $("collection-manage-toggle").addEventListener("click", () => {
      if (state.collectionPeopleBusy || state.collectionRemoveUnknown || state.writing || state.pendingWrite) return;
      if (state.collectionPeopleManage) finishCollectionPeopleManagement();
      else { state.collectionPeopleManage = true; updateCollectionSelection(); }
    });
    $("collection-people-reload").addEventListener("click", reloadCollectionPeopleAfterUnknown);
    $("collection-remove").addEventListener("click", removeCollectionSelection);
    $("collection-selection-clear").addEventListener("click", clearCollectionSelection);
    $("collection-people-select-loaded").addEventListener("click", () => selectLoadedCollectionPeople(false));
    $("collection-people-invert-loaded").addEventListener("click", () => selectLoadedCollectionPeople(true));
    $("collection-rename").addEventListener("click", () => renameCollection(state.collection));
    $("collection-delete").addEventListener("click", () => deleteCollection(state.collection));
    $("name").addEventListener("click", () => editBase({ mode: "name", person: { ...state.person } }, "给这个人取名字", "可用家人的称呼或你习惯的名字。"));
    $("merge").addEventListener("click", () => editMerge({ ...state.person }));
    $("cover").addEventListener("click", () => {
      if (state.writing || !state.person) return;
      state.coverMode = !state.coverMode; state.searching = false; $("photo-query").value = "";
      albumHeading(); loadPhotos(false);
    });
    $("photos-more").addEventListener("click", () => {
      if (state.photoWindow && state.photoWindow.snapshot().blocked) loadPhotos(false);
      else if (!state.photoPager) loadPhotos(true);
    });
    $("timeline-refresh").addEventListener("click", async () => {
      $("timeline-refresh").hidden = true;
      $("photo-note").textContent = "正在读取合集最新版本；年份、月份和日期分组筛选将重置……";
      const preferences = state.timeline && state.timeline.snapshot();
      const collectionId = state.collection && Number(state.collection.collection_id);
      if (!(await reloadCollections()) || !(await ensureAllCollectionsLoaded())) {
        $("photo-note").textContent = "合集列表刷新失败，请返回后重试。";
        $("timeline-refresh").hidden = false;
        return;
      }
      const current = state.collectionById.get(String(collectionId));
      if (!current) {
        $("timeline").dataset.collectionGone = "true";
        $("photo-note").textContent = "这个合集已不存在。请返回合集列表。";
        return;
      }
      state.collection = current; collectionHeading();
      delete $("timeline").dataset.collectionExpired;
      delete $("timeline").dataset.collectionGone;
      if (state.timeline) state.timeline.dispose();
      state.timeline = null; state.timelineScopeKey = "";
      showTimeline(false, preferences);
    });
    $("search-photos").addEventListener("submit", (event) => {
      event.preventDefault(); const text = $("photo-query").value.trim(); if (!text) { state.searching = false; loadPhotos(false); return; }
      state.searching = true; state.searchBody = { contract_version: "p2-contracts.v1", request_id: requestId(), text, person_ids: [state.person.person_id], person_match: "any", page_size: 60, top_k: 5000 }; loadPhotos(false);
    });
    $("all-photos").addEventListener("click", () => { state.searching = false; $("photo-query").value = ""; loadPhotos(false); });
    $("search-time").addEventListener("click", async () => {
      const owner = state.photoWindow, page = state.personSearchPage;
      if (!owner || !page || !state.searching || !state.person || state.previewHandle) return;
      const snapshot = owner.serialize(tile => tile.searchHit, {maxLive:2});
      if (!snapshot || !snapshot.entries.some(entry => entry.assets && entry.assets.length)) return;
      const order = state.personSearchOrder || "rank", next = order === "rank" ? "time" : "rank";
      const snapshots = state.personSearchSnapshots || (state.personSearchSnapshots = {});
      snapshots[order] = {window:snapshot, scrollY:window.scrollY || 0};
      const saved = snapshots[next]; delete snapshots[next];
      owner.dispose(); state.photoWindow = null;
      $("photos").querySelectorAll("img").forEach(image => image.removeAttribute("src"));
      $("photos").replaceChildren();
      $("search-time").disabled = true;
      try {
        await loadPersonSearchWindow(page, state.photoSeq, Number(state.person.person_id), next, saved && saved.window);
        if (saved) window.requestAnimationFrame(() => { window.scrollTo(0, saved.scrollY); if (state.photoWindow) state.photoWindow.schedule(); });
      } finally { $("search-time").disabled = false; }
    });
    closeOnBackdrop($("preview"));
    window.addEventListener("keydown", (event) => {
      if (event.key !== "Escape" || event.repeat || event.defaultPrevented || event.isComposing) return;
      const target = event.target;
      if (document.querySelector && document.querySelector("dialog[open]")) return;
      const checkbox = target && String(target.tagName || "").toUpperCase() === "INPUT" && String(target.type || "").toLowerCase() === "checkbox";
      if (target && (target.isContentEditable || (!checkbox && /^(INPUT|TEXTAREA|SELECT)$/.test(String(target.tagName || "").toUpperCase())))) return;
      if (window.AIPersonTools && window.AIPersonTools.hideFaces()) { event.preventDefault(); return; }
      if (state.collectionPeopleManage && !$("album").hidden) {
        if (finishCollectionPeopleManagement()) event.preventDefault();
        return;
      }
      if (!$("library").hidden && state.organize && state.inboxHiddenVisible && state.hiddenBatchMode) {
        if (state.writing || state.pendingWrite || state.faceVisibilityBusy) return;
        clearInboxSelection(true); state.hiddenBatchMode = false; renderFaceManagement(); event.preventDefault(); return;
      }
      if (!$("library").hidden && state.organize && state.inboxBatchMode) {
        if (state.writing || state.pendingWrite || state.faceVisibilityBusy) return;
        clearInboxSelection(false); state.inboxBatchMode = false; renderFaceManagement(); event.preventDefault(); return;
      }
      if (!$("library").hidden && state.batchMode && !state.visibilityBusy && !state.writing && !state.pendingWrite) {
        clearPeopleSelection(); event.preventDefault();
      }
    });
    $("edit-form").addEventListener("submit", submitEdit);
    $("edit-find").addEventListener("click", () => loadChoices(false)); $("choice-more").addEventListener("click", () => loadChoices(true));
    $("edit-query").addEventListener("input", () => { if (state.edit && state.edit.mode !== "name") { state.chosen = null; state.choiceSeq++; $("edit-submit").disabled = true; } });
    $("edit-cancel").addEventListener("click", () => $("edit").close());
    $("edit").addEventListener("cancel", (event) => { if (state.writing) event.preventDefault(); });
    $("edit").addEventListener("close", () => { state.editSeq++; state.choiceSeq++; });
    $("create-person").addEventListener("click", createPersonFromFace);
    if (typeof window !== "undefined") window.addEventListener("pagehide", () => {
      state.groupSelectionEpoch = (state.groupSelectionEpoch || 0) + 1;
      state.selectedPeople.clear(); state.selectedInboxFaces.clear(); inboxFaceSnapshots.clear(); inboxSelectedFaceGroups.clear(); state.selectedHiddenFaces.clear();
      [state.peoplePager, state.collectionPager, state.collectionPeoplePager, state.photoPager].forEach((pager) => { if (pager) pager.setEnabled(false); });
    });
    ["wheel", "touchstart", "pointerdown", "keydown"].forEach(event => window.addEventListener(event, () => { contextReturnEpoch++; }, {passive:true}));
    window.addEventListener("pageshow", (event) => {
      syncDirectoryPagers();
      if (!event.persisted || !state.person || $("album").hidden) return;
      const saved = readContextPersonWindow(Number(state.person.person_id));
      if (saved) restoreContextPersonWindow(saved);
    });
    const linkedPersonId = requestedPersonId();
    if (linkedPersonId) {
      const historyState = window.history && window.history.state;
      openPersonById(linkedPersonId, { historyEntryId: historyState && historyState.personAlbumHistoryEntryId });
    }
    else { loadLibraryView(); }
    const assetId = Number(new URLSearchParams(typeof window !== "undefined" ? window.location.search : "").get("asset_id"));
    if (Number.isSafeInteger(assetId) && assetId > 0 && window.location.hash !== "#panel-mappings") preview(assetId);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot); else boot();
})();
