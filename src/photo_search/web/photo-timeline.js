/* Shared, bounded photo timeline. Pages plug in fetchPage/renderAsset/onOpen adapters. */
(function (root) {
  "use strict";

  var PAGE_SIZE = 50;
  var ACTIVE_PAGES = 8;
  var DETAIL_PAGES = 10;
  var ANCHOR_PAGES = 64;
  var API = "/api/v1";
  var PREFERENCE_KEY = "photo-timeline.preferences.v1";
  var VERIFIED_ISSUES_KEY = "photo-display-issues.verified.v1";

  function verifiedIssues() {
    try { var value = JSON.parse(root.localStorage.getItem(VERIFIED_ISSUES_KEY) || "[]");
      return Array.isArray(value) ? value.filter(function (key) { return typeof key === "string"; }).slice(-1000) : [];
    } catch (_) { return []; }
  }

  function rememberVerifiedIssue(key) {
    if (typeof key !== "string" || !/^[0-9a-f]{64}$/.test(key)) return;
    var keys = verifiedIssues().filter(function (value) { return value !== key; });
    keys.push(key);
    try { root.localStorage.setItem(VERIFIED_ISSUES_KEY, JSON.stringify(keys.slice(-1000))); } catch (_) {}
  }

  function locationLabel(item) {
    var location = item && item.current_location;
    var path = location && typeof location.relative_path === "string" ? location.relative_path : "";
    // Only database-relative names belong on cards; malformed absolute paths remain hidden.
    if (!location || !path || /^(?:[a-z]:|[\\/])/i.test(path) || /(?:^|[\\/])\.\.(?:[\\/]|$)/.test(path)) return "位置不可用";
    var label = String(location.source_display_name || "图库") + " · " + path;
    if (location.availability && location.availability !== "PRESENT") label += " · 不可用";
    var count = Number(item.location_count);
    if (Number.isFinite(count) && count > 1) label += " · 另有 " + String(count - 1) + " 个位置";
    return label;
  }

  function locationNode(item, className, folder) {
    var node = document.createElement("small");
    node.className = className + " card-path";
    var full = locationLabel(item);
    node.title = full;
    node.setAttribute("aria-label", full);
    if (full === "位置不可用") { node.textContent = full; return node; }
    var loc = item.current_location, path = loc.relative_path;
    var source = String(loc.source_display_name || "图库") + " · ";
    var suffix = full.slice(source.length + path.length);
    if (folder && String(folder.sourceId) === String(loc.source_id)) {
      var prefix = folder.path ? folder.path.split(/[\\/]/) : [];
      var segments = path.split(/[\\/]/);
      if (prefix.length < segments.length && prefix.every(function (part, i) {
        return part.toLowerCase() === segments[i].toLowerCase();
      })) {
        source = "";
        path = path.slice(segments.slice(0, prefix.length).reduce(function (n, part) { return n + part.length + 1; }, 0));
      }
    }
    // Let the directory shrink first, then the stem. Keep the filename ending visible.
    function part(text, kind) {
      if (!text) return;
      var span = document.createElement("span");
      span.className = "card-path__" + kind;
      span.textContent = text;
      node.appendChild(span);
    }
    var start = Math.max(path.lastIndexOf("\\"), path.lastIndexOf("/")) + 1;
    part(source + path.slice(0, start), "prefix");
    var name = Array.from(path.slice(start));
    part(name.slice(0, -8).join(""), "stem");
    part(name.slice(-8).join(""), "end");
    part(suffix, "status");
    return node;
  }

  function appendPlace(card, item, reserveLine) {
    var place = item.card_place;
    var names = place ? place.label : (item.admin_names || []).join(" · ");
    var source = place ? place.source : item.admin_source;
    var origin = { MANUAL:"手动", GPS_ADMIN:"GPS 行政区", GPS_NEARBY_CITY:"附近城市候选" }[source];
    if (!names && !reserveLine) return;
    var line = document.createElement("small");
    line.className = "card-place";
    if (names) {
      var parts = names.split(" · ");
      line.title = names + (origin ? "（" + origin + "）" : "");
      line.setAttribute("aria-label", line.title);
      var name = document.createElement("span");
      name.textContent = parts.slice(-2).join(" · ");
      line.appendChild(name);
      if (origin) {
        var badge = document.createElement("span");
        badge.textContent = "（" + origin + "）";
        line.appendChild(badge);
      }
    }
    card.appendChild(line);
  }

  function filenameLabel(item) {
    var location = item && item.current_location;
    var path = item && item.filename || location && location.relative_path || "";
    if (typeof path !== "string" || /^(?:[a-z]:|[\\/])/i.test(path) || /(?:^|[\\/])\.\.(?:[\\/]|$)/.test(path)) return "";
    return path.split(/[\\/]/).filter(Boolean).pop() || "";
  }

  function readPreferences() {
    try {
      var value = JSON.parse(root.localStorage.getItem(PREFERENCE_KEY) || "null");
      return {
        timeBasis: value && value.timeBasis === "library" ? "library" : "effective",
        groupBy: value && (value.groupBy === "day" || value.groupBy === "month" || value.groupBy === "year") ? value.groupBy : "day",
      };
    } catch (_) {
      return { timeBasis: "effective", groupBy: "day" };
    }
  }

  function writePreferences(state) {
    try {
      root.localStorage.setItem(PREFERENCE_KEY, JSON.stringify({ timeBasis: state.basis, groupBy: state.group }));
    } catch (_) { /* Storage may be unavailable; this page can continue without persistence. */ }
  }

  function element(tag, className, value) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (value !== undefined) node.textContent = String(value);
    return node;
  }

  function apiFetch(path, signal) {
    var token = "";
    String(document.cookie || "").split(";").forEach(function (part) {
      var piece = part.trim();
      if (piece.indexOf("ps_csrf=") === 0) token = decodeURIComponent(piece.slice(8));
    });
    return fetch(path, { credentials: "same-origin", signal: signal,
      headers: token ? { "X-CSRF-Token": token } : {} }).then(function (response) {
      return response.json().then(function (body) {
        if (!response.ok) {
          var error = new Error(body.message || "时间轴请求失败");
          error.code = body.code || "REQUEST_FAILED";
          error.status = response.status;
          throw error;
        }
        return body;
      });
    });
  }

  function create(options) {
    var host = options.host;
    var adapter = options.adapter || {};
    var positionEnabled = !adapter.fetchPage || adapter.positionNavigation === true;
    var preferences = readPreferences();
    var restore = options.restoreView || {};
    var searchReturn = options.searchReturn;
    var restoreBucket = ["all", "capture", "estimated", "unknown", "pending"].indexOf(restore.bucket) >= 0 ? restore.bucket : "all";
    var state = {
      generation: 0, periodsGeneration: 0, disposed: false, suspended: false, periodsPending: false, initialPending: false, busy: false, failed: false,
      stalePaused: false, staleAnchor: null, lastOpenParams: null, assetsRevision: null, assetsReadVersion: null, periodsRevision: null,
      revisionMismatch: false, timeOrganizing: false,
      issuesMode: false,
      expectedRestoreRevision: options.searchReturn || restore.catalogFilterRevision === null || restore.catalogFilterRevision === undefined
        ? null : String(restore.catalogFilterRevision),
      restoreMessage: "",
      cursor: null, hasMore: true, previousCursor: null, locateEpoch: 0, pageNumber: 0, earliestPageNumber: 1, pages: [], positionFirst:null, positionNext:null,
      active: [], detailCache: [], anchorCache: [],
      basis: options.timeBasis || restore.timeBasis || preferences.timeBasis,
      group: options.groupBy || restore.groupBy || preferences.groupBy,
      bucket: restore.timeBasis && restore.timeBasis !== (options.timeBasis || restore.timeBasis || preferences.timeBasis) ? "all" : restoreBucket,
      year: restore.year === null || restore.year === undefined ? null : Number(restore.year),
      month: restore.month === null || restore.month === undefined ? null : Number(restore.month),
      scope: Object.assign({}, options.scope || { kind: "all" }),
      scopeViews: {},
      seekYear: null, seekMonth: null,
      observer: null, request: null, periodsController: null, pagingPromise: null, localRecovery: null, returnEpoch: 0, returnPosition: null, protectedId: null, viewerRestore: false, restoredAssetId: options.returnAssetId || restore.assetId || null,
    };
    function albumIdentity(scope) {
      if (scope.kind === "person") return JSON.stringify(["person", String(scope.person_id)]);
      if (scope.kind === "place") return JSON.stringify(["place", String(scope.place_kind), String(scope.place_key)]);
      return null;
    }
    var albumTag = null;
    if (options.albumTags === true && restore.albumTag && restore.albumTag.key &&
        restore.albumTag.identity === albumIdentity(state.scope)) {
      albumTag = Object.assign({}, restore.albumTag);
      state.scope.album_tag_key = albumTag.key;
    } else delete state.scope.album_tag_key;
    // A return already has the applied bucket, including "estimated" within
    // a custom date range. Only new ranges need the default bucket.
    if (!searchReturn && (state.scope.capture_from || state.scope.capture_to_exclusive)) {
      state.basis = "capture"; state.bucket = "capture"; state.year = null; state.month = null;
    } else if (!searchReturn && (state.scope.effective_from || state.scope.effective_to_exclusive)) {
      state.basis = "effective"; state.bucket = "all"; state.year = null; state.month = null;
    }
    host.classList.add("photo-timeline");
    var controls = element("div", "photo-timeline__controls");
    var basis = element("select", "photo-timeline__basis");
    [["effective", "时间"], ["capture", "明确拍摄时间"], ["library", "加入图库时间"]].forEach(function (pair) {
      var opt = element("option", "", pair[1]); opt.value = pair[0]; basis.append(opt);
    });
    basis.value = state.basis;
    basis.setAttribute("aria-label", "时间依据");
    var grouping = element("select", "photo-timeline__group");
    [["day", "按日"], ["month", "按月"], ["year", "按年"]].forEach(function (pair) {
      var opt = element("option", "", pair[1]); opt.value = pair[0]; grouping.append(opt);
    });
    grouping.value = state.group;
    grouping.setAttribute("aria-label", "时间分组");
    var bucketGroup = element("div", "photo-timeline__buckets");
    bucketGroup.setAttribute("role", "group");
    bucketGroup.setAttribute("aria-label", "日期范围快捷入口");
    var bucketButtons = {}, bucketCounts = {};
    [["all", "全部照片"], ["capture", "明确拍摄时间"], ["estimated", "推定时间"], ["unknown", "未知时间"], ["pending", "时间待处理"], ["library", "按加入图库时间浏览"]].forEach(function (pair) {
      var button = element("button", "photo-timeline__bucket");
      var label = element("span", "photo-timeline__bucket-label", pair[1]);
      var count = element("span", "photo-timeline__bucket-count");
      count.hidden = true;
      button.append(label, count);
      button.type = "button";
      button.dataset.bucket = pair[0];
      button.setAttribute("aria-pressed", "false");
      bucketButtons[pair[0]] = button;
      bucketCounts[pair[0]] = count;
      bucketGroup.append(button);
    });
    var year = element("select", "photo-timeline__year"); year.setAttribute("aria-label", "筛选年份");
    var month = element("select", "photo-timeline__month"); month.setAttribute("aria-label", "筛选月份");
    var filter = element("button", "photo-timeline__filter"); filter.type = "button";
    var jump = element("button", "photo-timeline__jump"); jump.type = "button";
    filter.title = "按所选年份或月份筛选，选择全部年份可清除日期范围";
    jump.title = "在当前结果中定位，不改变筛选范围";
    function updatePeriodActions() {
      var yearOnly = year.value && !month.value;
      filter.textContent = !year.value ? "查看全部年份" : yearOnly ? "只看该年" : "只看所选年月";
      jump.textContent = yearOnly ? "跳到该年" : "跳到所选年月";
    }
    updatePeriodActions();
    var summaryRetry = element("button", "photo-timeline__summary-retry", "重试日期摘要");
    summaryRetry.type = "button"; summaryRetry.hidden = true;
    var summaryStatus = element("p", "photo-timeline__summary-status");
    summaryStatus.setAttribute("role", "status"); summaryStatus.setAttribute("aria-live", "polite");
    var status = element("p", "photo-timeline__status"); status.setAttribute("role", "status"); status.setAttribute("aria-live", "polite");
    var previous = element("button", "photo-timeline__previous", "加载前面的照片"); previous.type = "button"; previous.hidden = true;
    var groups = element("div", "photo-timeline__groups"); groups.setAttribute("aria-live", "polite");
    var sentinel = element("div", "photo-timeline__sentinel"); sentinel.setAttribute("aria-hidden", "true");
    var retry = element("button", "photo-timeline__retry", "重试加载"); retry.type = "button"; retry.hidden = true;
    var next = element("button", "photo-timeline__next", "加载更多"); next.type = "button"; next.hidden = true;
    var issuesButton = null, issuesPanel = null, issuesStatus = null, issuesPage = null, issuesNext = null;
    var issuesCursor = null, issuesController = null, issuesGeneration = 0, issuesTimer = null, issuesFound = 0, issuesChecked = 0;
    if (options.showDisplayIssues) {
      issuesButton = element("button", "photo-timeline__bucket", "无法浏览");
      issuesButton.type = "button"; issuesButton.setAttribute("aria-pressed", "false");
      issuesButton.dataset.displayIssues = "true";
      bucketGroup.append(issuesButton);
      issuesPanel = element("div", "photo-timeline__issues"); issuesPanel.hidden = true;
      issuesStatus = element("p", "photo-timeline__status"); issuesStatus.setAttribute("role", "status");
      issuesPage = element("section", "photo-timeline__page");
      issuesNext = element("button", "photo-timeline__next", "继续检查"); issuesNext.type = "button";
      issuesPanel.append(issuesStatus, issuesPage, issuesNext);
    }
    controls.append(basis);
    if (options.timeHelp) controls.append(options.timeHelp);
    controls.append(grouping, year, month, filter, jump, summaryRetry);
    var albumTags = null, albumTagSummary = null, albumTagList = null, albumTagStatus = null;
    var albumTagController = null, albumTagGeneration = 0, albumTagStale = Boolean(albumTag && (albumTag.stale ||
      !document.documentElement || !document.documentElement.dataset || document.documentElement.dataset.tagsPreview !== "1"));
    if (albumTagStale && albumTag) albumTag.stale = true;
    if (options.albumTags === true && document.documentElement && document.documentElement.dataset && document.documentElement.dataset.tagsPreview === "1") {
      albumTags = element("details", "photo-timeline__album-tags");
      albumTagSummary = element("summary", "", "筛选主题");
      albumTagStatus = element("p", "photo-timeline__album-tags-status", "按整个相册统计；自动识别覆盖有限。");
      albumTagStatus.setAttribute("role", "status");
      albumTagList = element("div", "photo-timeline__album-tags-list");
      albumTags.append(albumTagSummary, albumTagStatus, albumTagList);
      controls.append(albumTags);
      if (albumTag) albumTagSummary.textContent = "筛选主题：" + albumTag.name;
    }
    host.replaceChildren(controls, bucketGroup, summaryStatus, status, previous, groups, sentinel, retry, next);
    if (issuesPanel) host.append(issuesPanel);
    var positionRange = null;
    function positionRequest(value, limit, signal) {
      if (!positionRange || !positionEnabled) return Promise.reject(new Error("此范围不支持按位置定位。"));
      var generation = state.generation, revision = state.assetsRevision, params = scopeParams();
      params.delete("seek_year"); params.delete("seek_month"); params.set("seek_position", String(value));
      params.set("position_revision", String(positionRange.position_revision));
      params.set("position_read_version", String(positionRange.read_version)); params.set("limit", String(limit));
      var request = pageRequest(params, signal);
      return Promise.resolve(request).then(function (body) {
        if (state.disposed || state.suspended || signal.aborted || generation !== state.generation ||
            revision === null || String(responseRevision(body)) !== String(revision) || !sameReadVersion(body) ||
            document.querySelector("dialog.photo-viewer-dialog[open]")) throw new Error("照片范围已变化，请重新定位。");
        var index = (body.assets || []).findIndex(function (item) { return String(item.asset_id) === String(body.seek_asset_id); });
        if (body.target_status !== "found" || !body.seek_asset_id || index < 0 ||
            !Number.isInteger(body.position_start) || body.position_start + index !== value ||
            body.position_total !== positionRange.position_total || String(body.position_revision) !== String(positionRange.position_revision))
          throw new Error("无法定位此照片位置，原照片列表未改变。");
        return {body:body, params:params};
      });
    }
    var navigation = (!options.simple || options.dateNavigation) && root.PhotoDateNavigation ? root.PhotoDateNavigation.mount({host:host, before:groups,
      seekPosition:function (value, signal) { return positionRequest(value, PAGE_SIZE, signal).then(function (result) { return reset(null, result.params.toString(), false, result.body); }); },
      previewPosition:function (value, signal) { return positionRequest(value, 6, signal).then(function (result) {
        var target = result.body.assets.find(function (item) { return String(item.asset_id) === String(result.body.seek_asset_id); });
        var date = target && target.display_time && String(target.display_time.value || target.display_time).slice(0, 10);
        return {date:date, items:result.body.assets.map(function (item) { return {url:API + "/storage/library-retention/assets/" + encodeURIComponent(item.asset_id) + "/cached-thumbnail"}; })};
      }); },
      seekDate:function (value, signal) {
        var generation = state.generation, revision = state.assetsRevision;
        var params = scopeParams(); params.delete("seek_year"); params.delete("seek_month"); params.set("seek_date", value);
        if (positionEnabled) params.set("position_metadata", "true");
        var request = pageRequest(params, signal);
        return Promise.resolve(request).then(function (body) {
          if (state.disposed || state.suspended || signal.aborted || generation !== state.generation ||
              revision === null || (String(responseRevision(body)) !== String(revision) || !sameReadVersion(body)) || !sameReadVersion(body) ||
              document.querySelector("dialog.photo-viewer-dialog[open]")) return null;
          if (body.target_status !== "found" || !body.seek_asset_id || !(body.assets || []).length) throw new Error("此范围没有可定位的日期照片。");
          return reset(null, params.toString(), false, body);
        });
      }, previewDate:function (value, signal) {
        var generation = state.generation, revision = state.assetsRevision, params = scopeParams();
        params.delete("seek_year"); params.delete("seek_month"); params.set("seek_date", value); params.set("limit", "6");
        var request = pageRequest(params, signal);
        return Promise.resolve(request).then(function (body) {
          if (state.disposed || state.suspended || signal.aborted || generation !== state.generation ||
              revision === null || (String(responseRevision(body)) !== String(revision) || !sameReadVersion(body)) || !sameReadVersion(body)) return [];
          return (body.assets || []).map(function (item) { return {url:API + "/storage/library-retention/assets/" + encodeURIComponent(item.asset_id) + "/cached-thumbnail"}; });
        });
      }, onError:function (error) { if (!albumTagStale) setMessage("日期定位失败：" + error.message, true); }}) : null;
    var navigationRangeController = null;
    if (options.simple) { controls.hidden = true; bucketGroup.hidden = true; summaryStatus.hidden = true; controls.style.display = "none"; bucketGroup.style.display = "none"; }

    function updateContextControls() {
      var locked = Boolean(state.scope.context_time);
      basis.hidden = locked; bucketGroup.hidden = locked || Boolean(options.simple);
      bucketGroup.style.display = locked || options.simple ? "none" : "";
      if (issuesButton) issuesButton.hidden = locked || state.scope.directory_path != null;
      year.hidden = locked; month.hidden = locked; filter.hidden = locked; jump.hidden = locked;
      if (locked) summaryRetry.hidden = true; summaryStatus.hidden = locked || Boolean(options.simple);
      if (albumTags) albumTags.hidden = !albumTagsEnabled();
    }
    updateContextControls();
    if (albumTagStale) setMessage(albumTagsEnabled() ? "主题内容已变化，请重新选择主题或清除筛选。" :
      "主题功能已关闭，请重新开启后选择主题或清除筛选。", true);

    function albumTagsEnabled() {
      return Boolean(albumTags && document.documentElement && document.documentElement.dataset &&
        document.documentElement.dataset.tagsPreview === "1" &&
        (state.scope.kind === "person" || state.scope.kind === "place"));
    }
    function cancelAlbumTags() {
      albumTagGeneration += 1;
      if (albumTagController) albumTagController.abort();
      albumTagController = null;
    }
    function updateAlbumTagSummary(name) {
      if (albumTagSummary) albumTagSummary.textContent = name ? "筛选主题：" + name : "筛选主题";
    }
    function applyAlbumTag(key, name, item, libraryId) {
      cancelAlbumTags(); albumTagStale = false;
      if (key) {
        state.scope.album_tag_key = key;
        albumTag = {key:key, name:name, identity:albumIdentity(state.scope), tagId:item.tag_id, libraryId:libraryId};
      } else { delete state.scope.album_tag_key; albumTag = null; }
      updateAlbumTagSummary(name);
      albumTags.open = false;
      state.seekYear = null; state.seekMonth = null;
      state.restoredAssetId = null;
      reset(); loadPeriodsWithYear();
    }
    function appendAlbumTagClear() {
      if (!state.scope.album_tag_key) return;
      var clear = element("button", "", "清除主题筛选"); clear.type = "button";
      clear.addEventListener("click", function () { applyAlbumTag(null, null); }); albumTagList.append(clear);
    }
    function loadAlbumTags() {
      if (!albumTagsEnabled() || state.disposed || state.suspended) return;
      cancelAlbumTags();
      var generation = albumTagGeneration;
      var controller = typeof AbortController === "function" ? new AbortController() : null;
      albumTagController = controller;
      var params = new URLSearchParams({kind:state.scope.kind});
      if (state.scope.kind === "person") params.set("person_id", String(state.scope.person_id));
      else { params.set("place_kind", String(state.scope.place_kind)); params.set("place_key", String(state.scope.place_key)); }
      albumTagList.replaceChildren(); appendAlbumTagClear();
      albumTagStatus.textContent = "正在按整个相册统计主题…";
      apiFetch(API + "/timeline/album-tags?" + params.toString(), controller && controller.signal).then(function (body) {
        if (state.disposed || state.suspended || generation !== albumTagGeneration || !albumTagsEnabled() || !albumTags.open) return;
        albumTagStatus.textContent = "按整个相册统计；自动识别覆盖有限。";
        var items = Array.isArray(body.items) ? body.items.slice(0, 12) : [];
        items.forEach(function (item) {
          var button = element("button", "", String(item.name) + " · " + String(item.count));
          button.type = "button"; button.setAttribute("aria-pressed", String(item.album_tag_key === state.scope.album_tag_key && !albumTagStale));
          button.addEventListener("click", function () { applyAlbumTag(item.album_tag_key, item.name, item, body.library_id); });
          albumTagList.append(button);
        });
        if (!items.length) albumTagStatus.textContent += " 暂无可选主题。";
      }).catch(function (error) {
        if (state.disposed || generation !== albumTagGeneration) return;
        albumTagStatus.textContent = "主题统计暂不可用：" + error.message + "；关闭后重新展开可重试。";
      }).finally(function () { if (albumTagController === controller) albumTagController = null; });
    }
    if (albumTags) albumTags.addEventListener("toggle", function () {
      if (albumTags.open) loadAlbumTags(); else cancelAlbumTags();
    });
    function invalidateAlbumTag() {
      if (!state.scope.album_tag_key) return;
      albumTagStale = true; if (albumTag) albumTag.stale = true;
      state.generation += 1; state.periodsGeneration += 1; state.returnEpoch += 1;
      if (state.request && state.request.controller) state.request.controller.abort();
      if (state.periodsController) state.periodsController.abort();
      if (navigationRangeController) navigationRangeController.abort();
      if (state.localRecovery && state.localRecovery.controller) state.localRecovery.controller.abort();
      state.request = null; state.periodsController = null; navigationRangeController = null;
      state.localRecovery = null; state.pagingPromise = null; viewerRecovery = null;
      cancelCoarseContinuation();
      positionRange = null; if (navigation) navigation.update(null);
      state.busy = false; state.initialPending = false; state.periodsPending = false;
      state.cursor = null; state.previousCursor = null; state.hasMore = false;
      state.pageNumber = 0; state.earliestPageNumber = 1;
      state.pages = []; state.active = []; state.detailCache = []; state.anchorCache = [];
      state.positionFirst = null; state.positionNext = null;
      state.assetsRevision = null; state.assetsReadVersion = null; state.periodsRevision = null;
      state.returnPosition = null; state.protectedId = null; state.viewerRestore = false;
      groups.replaceChildren(); next.hidden = true; previous.hidden = true; retry.hidden = true; summaryRetry.hidden = true;
      summaryStatus.textContent = "";
      setMessage(albumTagsEnabled() ? "主题内容已变化，请重新选择主题或清除筛选。" :
        "主题功能已关闭，请重新开启后选择主题或清除筛选。", true);
    }
    function tagFilterBlocked() {
      if (state.scope.album_tag_key && !albumTagsEnabled() && !albumTagStale) invalidateAlbumTag();
      return Boolean(state.scope.album_tag_key && albumTagStale);
    }
    function pageRequest(params, signal) {
      if (tagFilterBlocked()) return Promise.reject(new Error("主题筛选已失效，请重新选择或清除。"));
      var generation = state.generation, key = state.scope.album_tag_key;
      var request = adapter.fetchPage ? adapter.fetchPage(Object.fromEntries(params.entries()), signal) :
        apiFetch(API + "/timeline/assets?" + params.toString(), signal);
      if (!key) return request;
      return Promise.resolve(request).catch(function (error) {
        if (!state.disposed && generation === state.generation && state.scope.album_tag_key === key &&
            error && (error.code === "TAG_SCOPE_STALE" || error.code === "TAG_PREVIEW_DISABLED")) invalidateAlbumTag();
        throw error;
      });
    }
    function onAlbumTagsChanged(event) {
      if (!albumTags) return;
      var detail = event && event.detail || {};
      if (albumTag && detail.libraryId != null && albumTag.libraryId != null && String(detail.libraryId) !== String(albumTag.libraryId)) return;
      var affectsSelected = !albumTag || detail.tagId == null || albumTag.tagId == null || String(detail.tagId) === String(albumTag.tagId);
      cancelAlbumTags();
      if (state.scope.album_tag_key && affectsSelected) invalidateAlbumTag();
      if (albumTags.open) loadAlbumTags();
    }
    if (albumTags && window.addEventListener) window.addEventListener("photo-tags-changed", onAlbumTagsChanged);

    function scopeParams() {
      var params = new URLSearchParams({ kind: state.scope.kind || "all", time_basis: state.basis,
        group_by: state.group, bucket: state.bucket, limit: String(PAGE_SIZE) });
      ["source_id", "person_id", "collection_id", "photo_collection_id", "photo_collection_instance", "photo_collection_revision", "place_kind", "place_key", "tag_key", "album_tag_key", "media_type", "memory_range", "capture_from", "capture_to_exclusive", "effective_from", "effective_to_exclusive", "directory_path", "include_descendants", "video_codec", "duration_min_ms", "duration_max_ms", "resolution"].forEach(function (key) {
        if (state.scope[key] !== undefined && state.scope[key] !== null) params.set(key, String(state.scope[key]));
      });
      if (state.year !== null) params.set("year", String(state.year));
      if (state.month !== null) params.set("month", String(state.month));
      if (state.seekYear !== null) params.set("seek_year", String(state.seekYear));
      if (state.seekMonth !== null) params.set("seek_month", String(state.seekMonth));
      return params;
    }

    function setMessage(message, isError) {
      status.textContent = message || "";
      status.classList.toggle("is-error", Boolean(isError));
    }

    function scopeKey(scope) {
      var value = scope || {};
      return JSON.stringify([value.kind || "all", value.source_id || "", value.person_id || "", value.collection_id || "",
        value.photo_collection_id || "", value.photo_collection_instance || "", value.photo_collection_revision || "",
        value.place_kind || "", value.place_key || "", value.tag_key || "", value.album_tag_key || "", value.media_type || "all",
        value.memory_range || "", value.capture_from || "", value.capture_to_exclusive || "", value.effective_from || "", value.effective_to_exclusive || "", value.directory_path == null ? null : value.directory_path, Boolean(value.include_descendants), value.video_codec || "all",
        value.duration_min_ms == null ? "" : value.duration_min_ms,
        value.duration_max_ms == null ? "" : value.duration_max_ms, value.resolution || "all"]);
    }

    function visibleAnchor() {
      var cards = Array.prototype.slice.call(host.querySelectorAll(".photo-timeline__card"));
      var visible = cards.map(function (card) {
        return { card: card, rect: card.getBoundingClientRect() };
      }).filter(function (item) { return item.rect.bottom > 0 && item.rect.top < window.innerHeight; })
        .sort(function (a, b) { return a.rect.top - b.rect.top; })[0];
      return visible ? { anchor: visible.card.dataset.anchor || "", assetId: visible.card.dataset.assetId || "", top: visible.rect.top } : null;
    }

    function saveScopeView() {
      var visible = visibleAnchor();
      state.scopeViews[scopeKey(state.scope)] = {
        basis: state.basis, bucket: state.bucket, year: state.year, month: state.month,
        seekYear: state.seekYear, seekMonth: state.seekMonth,
        anchor: visible && visible.anchor, assetId: visible && visible.assetId,
      };
    }

    function updateBucketButtons(counts) {
      var values = counts || {};
      var totals = {
        all: values.effective_total,
        capture: values.trusted,
        estimated: values.estimated,
        unknown: values.unknown,
        pending: values.pending,
        library: values.effective_total
      };
      Object.keys(bucketButtons).forEach(function (key) {
        var button = bucketButtons[key];
        var count = bucketCounts[key];
        count.hidden = totals[key] === undefined;
        count.textContent = count.hidden ? "" : "· " + totals[key];
        var active = !state.issuesMode && (key === "library" ? state.basis === "library" : state.basis !== "library" && state.bucket === key);
        button.hidden = key === "estimated" && state.basis !== "effective";
        button.disabled = state.timeOrganizing && state.basis === "effective" && (key === "estimated" || key === "unknown");
        button.setAttribute("aria-pressed", active ? "true" : "false");
      });
      if (issuesButton) issuesButton.setAttribute("aria-pressed", state.issuesMode ? "true" : "false");
    }

    function leaveIssues() {
      if (!state.issuesMode) return;
      state.issuesMode = false; issuesGeneration += 1;
      if (issuesTimer !== null) clearTimeout(issuesTimer);
      issuesTimer = null;
      [basis, grouping, year, month, filter, jump].forEach(function (control) { control.disabled = false; });
      if (issuesController) issuesController.abort();
      issuesController = null; issuesPanel.hidden = true;
      summaryStatus.hidden = Boolean(options.simple || state.scope.context_time);
      status.hidden = false; groups.hidden = false; sentinel.hidden = false;
      updateBucketButtons();
    }

    function loadIssues(cursor) {
      var generation = ++issuesGeneration;
      if (issuesController) issuesController.abort();
      issuesController = typeof AbortController === "function" ? new AbortController() : null;
      issuesNext.disabled = true; issuesNext.hidden = true;
      issuesStatus.textContent = "正在检查失败记录：已核对 " + issuesChecked + " 个照片记录（全部图库），当前范围发现 " + issuesFound + " 张待确认…";
      if (state.scope.media_type === "video") {
        issuesPage.replaceChildren(); issuesStatus.textContent = "无法浏览仅检查照片，当前媒体筛选为视频。";
        issuesNext.hidden = true; issuesNext.disabled = false; return;
      }
      var params = new URLSearchParams();
      if (state.scope.source_id) params.set("source_id", String(state.scope.source_id));
      if (cursor) params.set("cursor", cursor);
      apiFetch(API + "/media/display-issues?" + params.toString(), issuesController && issuesController.signal).then(function (body) {
        if (state.disposed || !state.issuesMode || generation !== issuesGeneration) return;
        var verified = verifiedIssues();
        var visibleItems = (body.items || []).filter(function (item) { return verified.indexOf(item.verification_key) < 0; });
        visibleItems.forEach(function (item) {
          issuesFound += 1;
          if (issuesPage.children.length >= 300) return;
          var card = typeof adapter.renderAsset === "function" ? adapter.renderAsset(item) : element("button", "photo-timeline__card", item.time_label);
          card.dataset.assetId = String(item.asset_id);
          var presentation = element("div", "photo-timeline__item");
          card.addEventListener("click", function () {
            if (typeof adapter.openDisplayIssue === "function") adapter.openDisplayIssue(item, card, function () {
              rememberVerifiedIssue(item.verification_key);
              presentation.remove();
              issuesStatus.textContent = "照片已打开，已从此浏览器的列表中移除。";
            });
          });
          presentation.dataset.assetId = String(item.asset_id); presentation.append(card); issuesPage.append(presentation);
        });
        issuesCursor = body.cursor || null;
        issuesChecked = Number.isSafeInteger(body.checked_assets) && body.checked_assets >= 0 ? body.checked_assets : issuesChecked;
        if (body.complete) {
          issuesStatus.textContent = (body.incomplete ? "部分失败记录无法读取，结果可能不完整。" : "已检查完已有失败记录。") +
            "共核对 " + issuesChecked + " 个照片记录（全部图库），" +
            "当前范围发现 " + issuesFound + " 张待确认照片" + (issuesFound > 300 ? "，当前仅显示前 300 张" : "") + "。";
        } else if (issuesCursor) {
          issuesStatus.textContent = "正在检查失败记录：已核对 " + issuesChecked + " 个照片记录（全部图库），当前范围发现 " + issuesFound + " 张待确认…";
          issuesTimer = setTimeout(function () {
            issuesTimer = null;
            if (!state.disposed && state.issuesMode && generation === issuesGeneration) loadIssues(issuesCursor);
          }, 0);
        } else {
          issuesStatus.textContent = "检查中断，请重新检查。"; issuesNext.hidden = false; issuesCursor = null;
        }
      }).catch(function (error) {
        if (!state.disposed && state.issuesMode && generation === issuesGeneration && error.name !== "AbortError") {
          issuesStatus.textContent = "读取失败：" + error.message; issuesNext.hidden = false; issuesNext.textContent = "重新检查"; issuesCursor = null;
        }
      }).finally(function () { if (generation === issuesGeneration) issuesNext.disabled = false; });
    }

    if (issuesButton) {
      issuesButton.addEventListener("click", function () {
        changedRange();
        if (navigationRangeController) navigationRangeController.abort();
        if (navigation) navigation.update(null);
        if (state.request && state.request.controller) state.request.controller.abort();
        if (state.periodsController) state.periodsController.abort();
        state.generation += 1; state.periodsGeneration += 1; state.busy = false;
        state.issuesMode = true; issuesPanel.hidden = false; issuesPage.replaceChildren();
        if (issuesTimer !== null) clearTimeout(issuesTimer);
        issuesTimer = null; issuesFound = 0; issuesChecked = 0;
        [basis, grouping, year, month, filter, jump].forEach(function (control) { control.disabled = true; });
        summaryStatus.hidden = true; status.hidden = true; groups.hidden = true; sentinel.hidden = true;
        previous.hidden = true; next.hidden = true; retry.hidden = true; updateBucketButtons();
        loadIssues(null);
      });
      issuesNext.addEventListener("click", function () { loadIssues(issuesCursor); });
    }

    function clearCaptureRange() {
      if (!state.scope.capture_from && !state.scope.capture_to_exclusive && !state.scope.effective_from && !state.scope.effective_to_exclusive) return;
      delete state.scope.capture_from; delete state.scope.capture_to_exclusive;
      delete state.scope.effective_from; delete state.scope.effective_to_exclusive;
      delete state.scope.memory_range;
      if (typeof adapter.onCaptureRangeCleared === "function") adapter.onCaptureRangeCleared();
    }

    function changedRange() {
      if (typeof adapter.onRangeChange === "function") adapter.onRangeChange();
    }

    function activateBucket(value) {
      leaveIssues();
      if (value === "library" || value === "unknown" || value === "pending") clearCaptureRange();
      changedRange();
      state.year = null; state.month = null; state.seekYear = null; state.seekMonth = null;
      if (value === "library") { state.basis = "library"; state.bucket = "all"; }
      else { state.basis = state.basis === "capture" && value !== "estimated" ? "capture" : "effective"; state.bucket = value; }
      basis.value = state.basis;
      year.value = "";
      month.replaceChildren();
      updatePeriodActions();
      writePreferences(state);
      updateBucketButtons();
      reset();
      loadPeriods(null);
    }

    Object.keys(bucketButtons).forEach(function (key) {
      bucketButtons[key].addEventListener("click", function () { activateBucket(key); });
    });
    updateBucketButtons();

    function updateRevisionStatus() {
      if (state.assetsRevision !== null && state.periodsRevision !== null &&
          String(state.assetsRevision) !== String(state.periodsRevision)) {
        state.revisionMismatch = true;
        updateBucketButtons({});
        summaryStatus.textContent = "日期摘要与照片列表版本不一致，摘要暂不可用。";
        summaryRetry.hidden = false;
        return false;
      }
      state.revisionMismatch = false;
      return true;
    }

    function responseRevision(body) {
      var place = body && body.place_revisions;
      return place ? JSON.stringify([body.catalog_filter_revision, place.suggestion_revision, place.package_revision])
        : String(body && body.catalog_filter_revision);
    }
    function sameReadVersion(body) {
      return state.assetsReadVersion === null || String(body && body.read_version) === state.assetsReadVersion;
    }

    function updateMonths(months) {
      var selected = state.month === null ? "" : String(state.month);
      month.replaceChildren();
      var any = element("option", "", "全部月份"); any.value = ""; month.append(any);
      (months || []).slice().sort(function (a, b) { return Number(b.month) - Number(a.month); }).forEach(function (item) {
        var option = element("option", "", String(item.month).padStart(2, "0") + "月 · " + item.count);
        option.value = String(item.month); month.append(option);
      });
      month.value = selected;
      updatePeriodActions();
    }

    function loadPeriods(selectedYear) {
      if (tagFilterBlocked()) return Promise.resolve();
      if (options.simple) { state.periodsPending = false; return Promise.resolve(); }
      if (state.disposed || state.suspended) { state.periodsPending = true; return Promise.resolve(); }
      state.periodsPending = true;
      if (state.periodsController) state.periodsController.abort();
      var controller = typeof AbortController === "function" ? new AbortController() : null;
      state.periodsController = controller;
      var params = new URLSearchParams({ kind: state.scope.kind || "all", time_basis: state.basis });
      ["source_id", "person_id", "collection_id", "photo_collection_id", "photo_collection_instance", "photo_collection_revision", "place_kind", "place_key", "tag_key", "album_tag_key", "media_type", "memory_range", "capture_from", "capture_to_exclusive", "effective_from", "effective_to_exclusive", "directory_path", "include_descendants", "video_codec", "duration_min_ms", "duration_max_ms", "resolution"].forEach(function (key) {
        if (state.scope[key] !== undefined && state.scope[key] !== null) params.set(key, String(state.scope[key]));
      });
      if (selectedYear) params.set("year", String(selectedYear));
      var generation = ++state.periodsGeneration;
      state.periodsRevision = null;
      summaryRetry.hidden = true;
      summaryStatus.textContent = "正在读取日期摘要…";
      return apiFetch(API + "/timeline/periods?" + params.toString(), controller && controller.signal).then(function (body) {
        if (state.disposed || generation !== state.periodsGeneration) return;
        state.periodsPending = false;
        state.periodsRevision = responseRevision(body);
        var sameRevision = updateRevisionStatus();
        if (!selectedYear) {
          var keep = state.year === null ? "" : String(state.year);
          year.replaceChildren();
          var allYears = element("option", "", "全部年份"); allYears.value = ""; year.append(allYears);
          (body.years || []).forEach(function (item) {
            var option = element("option", "", String(item.year) + "年 · " + item.count);
            option.value = String(item.year); year.append(option);
          });
          year.value = keep;
          updateMonths([]);
        } else updateMonths(body.months || []);
        state.timeOrganizing = Boolean(body.time_organizing);
        updateBucketButtons(sameRevision ? body.counts || {} : {});
        if (sameRevision && body.counts) {
          if (state.timeOrganizing && state.basis === "effective") {
            summaryStatus.textContent = "正在整理照片时间，暂按原有时间规则浏览。";
          } else if (state.basis === "effective") {
            summaryStatus.textContent = "当前范围 " + body.counts.effective_total + " 张 · 拍摄时间 " + body.counts.trusted +
              " · 推定时间 " + body.counts.estimated + " · 未知时间 " + body.counts.unknown + " · 时间待处理 " + body.counts.pending;
          } else if (state.basis === "capture") {
            summaryStatus.textContent = "当前范围 " + body.counts.effective_total + " 张 · 可信拍摄日期 " + body.counts.trusted +
              " · 日期未知 " + body.counts.unknown + " · 日期待就绪 " + body.counts.pending;
          } else {
            summaryStatus.textContent = "当前范围 " + body.counts.effective_total + " 张，按加入图库时间浏览。";
          }
        }
        if (typeof adapter.onPeriods === "function") adapter.onPeriods(body, state.scope);
      }).catch(function (error) {
        if (!state.disposed && generation === state.periodsGeneration && error && (error.code === "TAG_SCOPE_STALE" || error.code === "TAG_PREVIEW_DISABLED") && state.scope.album_tag_key) {
          invalidateAlbumTag(); return;
        }
        if (!state.disposed && generation === state.periodsGeneration) {
          state.periodsPending = false;
          summaryRetry.hidden = false;
          summaryStatus.textContent = "日期摘要暂不可用：" + error.message;
        }
      }).finally(function () {
        if (state.periodsController === controller) state.periodsController = null;
      });
    }

    function loadPeriodsWithYear() {
      var request = loadPeriods(null), periodsGeneration = state.periodsGeneration;
      return request.then(function () {
        if (state.disposed || state.suspended || periodsGeneration !== state.periodsGeneration || state.year === null) return null;
        return loadPeriods(state.year);
      });
    }

    function renderAsset(item) {
      var card;
      if (typeof adapter.renderAsset === "function") {
        card = adapter.renderAsset(item);
      } else {
        card = element("button", "photo-timeline__card"); card.type = "button";
        var image = element("img", "", ""); image.alt = "照片 " + item.asset_id; image.loading = "lazy";
        image.decoding = "async"; if (item.thumbnail_url) image.src = item.thumbnail_url + (item.thumbnail_url.indexOf("?") < 0 ? "?" : "&") + "verify_original=0";
        var label = element("span", "photo-timeline__date", window.AIPhotoTime.format(item.display_time || item.time_label, true));
        var source = element("small", "photo-timeline__source", item.time_label || "");
        var imageFrame = window.AIPhotoInfo && window.AIPhotoInfo.thumbnailFrame ? window.AIPhotoInfo.thumbnailFrame(image, item) : image;
        card.append(imageFrame, label, source);
      }
      if (typeof adapter.onOpen === "function") {
        card.addEventListener("click", function (event) {
          var control = event.target !== card && event.target.closest
            ? event.target.closest("button, a, input, select, textarea, summary, details") : null;
          if (control && control !== card) return;
          adapter.onOpen(item, card);
        });
      }
      return card;
    }

    function groupLabel(item) {
      if (!item.group_key) return state.basis === "capture"
        ? (item.date_state === "unknown" ? "日期未知 · 按加入图库日期" : "日期待就绪 · 按加入图库日期")
        : (item.date_state === "unknown" ? "时间未知" : "时间待处理");
      if (state.group === "year") return item.group_key + "年";
      if (state.group === "month") return item.group_key.replace("-", "年") + "月";
      return item.group_key.slice(0, 4) + "年" + item.group_key.slice(5, 7) + "月" + item.group_key.slice(8, 10) + "日";
    }

    function spacerFor(parts) {
      var spacer = element("div", "photo-timeline__spacer");
      spacer.parts = parts;
      spacer.style.height = parts.reduce(function (sum, part) { return sum + part.height; }, 0) + "px";
      spacer.setAttribute("aria-label", "较早的照片已暂时移除，原照片没有删除");
      var button = element("button", "photo-timeline__restore", "重新定位此时间段");
      button.type = "button";
      button.hidden = !parts.some(function (part) { return part.restoreFailed; });
      button.addEventListener("click", function () {
        var part = spacer.parts.find(function (value) { return value.restoreFailed && (value.firstAnchor || value.coarse); }) ||
          spacer.parts.find(function (value) { return value.firstAnchor || value.coarse; });
        if (part && part.coarse) {
          part.restoreFailed = false; attempted.delete(part);
          if (!direction) direction = -1;
          recoverCoarse(part, direction);
        } else if (part && part.ids && part.ids.length) {
          part.restoreFailed = false;
          timelineApi.restoreViewerAsset(part.ids[0].id, part.ids[0].anchor, "manual");
        } else setMessage("此时间段的定位信息已过期，请使用日期筛选定位。", true);
      });
      spacer.append(button);
      return spacer;
    }

    // A display:contents section has no box. Measure its cards, excluding sticky headings.
    function pageRect(page) {
      if (!page.firstItem) return {top: 0, bottom: 0};
      var top = page.firstItem.getBoundingClientRect().top;
      var bottom = page.lastItem.getBoundingClientRect().bottom;
      return {top: top, bottom: bottom};
    }

    function pageAt(section) {
      return section && state.active.find(function (page) { return page.section === section; });
    }

    function joinPages(left, right) {
      if (!left || !right || !right.firstItem) return;
      right.firstItem.style.gridColumnStart = "";
      if (left.lastGroup === right.firstGroupToken && right.firstHeading) {
        right.firstHeading.remove();
        right.firstHeading = null;
      }
    }

    function restorePageBlock(page, block, before, after) {
      if (before.length) groups.insertBefore(spacerFor(before), block);
      groups.insertBefore(page.section, block);
      if (after.length) groups.insertBefore(spacerFor(after), block);
      block.remove();
      var previousPage = pageAt(page.section.previousElementSibling);
      if (previousPage) joinPages(previousPage, page);
      else if (page.firstItem && page.descriptor.gridWidth === groups.clientWidth && page.descriptor.column) {
        page.firstItem.style.gridColumnStart = String(page.descriptor.column);
      }
      joinPages(page, pageAt(page.section.nextElementSibling));
    }

    // Keep the remaining run in its original columns when recycling part of a row.
    function gridColumn(item, grid, gap) {
      if (!item || !grid.width) return 1;
      var rect = item.getBoundingClientRect();
      return rect.width ? 1 + Math.round((rect.left - grid.left) / (rect.width + gap)) : 1;
    }

    var gridObserver = typeof ResizeObserver === "function" ? new ResizeObserver(function () {
      var width = groups.clientWidth;
      state.active.forEach(function (page) {
        if (page.firstItem && page.descriptor.gridWidth !== width) page.firstItem.style.gridColumnStart = "";
      });
    }) : null;
    if (gridObserver) gridObserver.observe(groups);

    function releasePage(page) {
      if (!page || page.released) return;
      var descriptor = page.descriptor;
      var grid = groups.getBoundingClientRect();
      var style = window.getComputedStyle && window.getComputedStyle(groups);
      var gap = style ? parseFloat(style.columnGap) || 0 : 0;
      var following = pageAt(page.section.nextElementSibling);
      descriptor.gridWidth = groups.clientWidth;
      descriptor.column = gridColumn(page.firstItem, grid, gap);
      if (following && following.firstItem && page.lastGroup === following.firstGroupToken) {
        following.descriptor.gridWidth = groups.clientWidth;
        following.descriptor.column = gridColumn(following.firstItem, grid, gap);
        following.firstItem.style.gridColumnStart = String(following.descriptor.column);
        if (!following.firstHeading && (page.firstHeading || page.firstGroupToken !== page.lastGroup)) {
          var heading = element("h3", "photo-timeline__heading", groupLabel(following.assets[0]));
          heading.dataset.group = following.firstGroupToken;
          following.section.insertBefore(heading, following.section.firstChild);
          following.firstHeading = heading;
        }
      }
      // Shared rows, transferred headings and merged spacers all affect the actual height lost.
      descriptor.height = 1;
      groups.replaceChild(spacerFor([descriptor]), page.section);
      page.released = true; page.assets = null; page.section = null;
      page.firstItem = page.lastItem = page.firstHeading = null;
      state.active = state.active.filter(function (value) { return value !== page; });
      state.pages = state.pages.filter(function (value) { return value !== page; });
      coalesceSpacers(descriptor);
      descriptor.height = Math.max(1, 1 + grid.height - groups.getBoundingClientRect().height);
    }

    function coalesceSpacers(measuring) {
      var blocks = Array.prototype.slice.call(groups.querySelectorAll(".photo-timeline__spacer"));
      var previous = null;
      blocks.forEach(function (current) {
        if (previous && previous.nextElementSibling === current) {
          previous.parts = previous.parts.concat(current.parts);
          current.remove();
          current = previous;
        }
        var compact = current.parts.slice(), protectedPart = state.localRecovery && state.localRecovery.descriptor;
        while (compact.filter(function (part) { return part.coarse; }).length > 4) {
          var index = -1, smallest = Infinity;
          compact.forEach(function (part, i) {
            var next = compact[i + 1];
            if (!part.coarse || !next || !next.coarse || part === protectedPart || next === protectedPart || part === measuring || next === measuring) return;
            if (part.count + next.count < smallest) { smallest = part.count + next.count; index = i; }
          });
          if (index < 0) break;
          var first = compact[index], second = compact[index + 1];
          first.height += second.height; first.count += second.count;
          if (Number.isInteger(first.position_count) && Number.isInteger(second.position_count)) first.position_count += second.position_count;
          else { first.position_start = null; first.position_count = null; }
          first.end = second.end; first.endExclusive = second.endExclusive; first.lastNumber = second.lastNumber;
          compact.splice(index + 1, 1);
        }
        current.parts = compact;
        var button = current.querySelector(".photo-timeline__restore");
        if (button) button.hidden = !compact.some(function (part) { return part.restoreFailed; });
        current.style.height = compact.reduce(function (sum, part) { return sum + part.height; }, 0) + "px";
        previous = current;
      });
    }

    function trimPages(focusPage) {
      while (state.active.length > ACTIVE_PAGES) {
        var focused = document.activeElement;
        var candidates = state.active.filter(function (page) {
          return page !== focusPage && !page.section.contains(focused) &&
            !(state.protectedId && page.descriptor.ids.some(function (entry) { return entry.id === state.protectedId; }));
        });
        if (!candidates.length) candidates = state.active.filter(function (page) { return page !== focusPage; });
        candidates.sort(function (a, b) {
          function distance(page) {
            var rect = pageRect(page);
            if (rect.bottom > 0 && rect.top < window.innerHeight) return 0;
            return rect.bottom <= 0 ? -rect.bottom : rect.top - window.innerHeight;
          }
          return distance(b) - distance(a) || Math.abs(b.number - focusPage.number) - Math.abs(a.number - focusPage.number);
        });
        releasePage(candidates[0] || state.active[0]);
      }
      state.detailCache = state.detailCache.slice(-DETAIL_PAGES);
      while (state.anchorCache.length > ANCHOR_PAGES) {
        var protectedDescriptor = state.localRecovery && state.localRecovery.descriptor;
        var expiredIndex = state.anchorCache.findIndex(function (part) { return part !== protectedDescriptor; });
        var expired = state.anchorCache.splice(expiredIndex, 1)[0];
        expired.coarse = true; expired.count = expired.ids.length;
        expired.start = expired.firstAnchor; expired.end = expired.lastAnchor;
        expired.startExclusive = false; expired.endExclusive = false;
        expired.firstNumber = expired.number; expired.lastNumber = expired.number;
        expired.ids = []; expired.firstAnchor = null; expired.lastAnchor = null;
      }
      coalesceSpacers();
    }

    function renderPage(body, number, previousGroup, descriptor) {
      var section = element("section", "photo-timeline__page");
      section.dataset.page = String(number);
      var page = { number: number, section: section, assets: body.assets || [],
        released: false, firstAnchor: body.assets && body.assets[0] ? body.assets[0].anchor : null,
        lastAnchor: body.assets && body.assets.length ? body.assets[body.assets.length - 1].anchor : null,
        firstGroupToken: null, firstHeading: null, firstItem: null, lastItem: null, cacheAssets: body.assets || [], descriptor: descriptor };
      var lastGroup = previousGroup;
      page.assets.forEach(function (item, index) {
        var groupToken = item.group_key || item.date_state;
        if (index === 0) page.firstGroupToken = groupToken;
        if (groupToken !== lastGroup) {
          var heading = element("h3", "photo-timeline__heading", groupLabel(item));
          heading.dataset.group = groupToken; section.append(heading);
          if (!index) page.firstHeading = heading;
        }
        lastGroup = groupToken;
        var card = renderAsset(item);
        card.dataset.assetId = String(item.asset_id); card.dataset.anchor = String(item.anchor || "");
        var navigationTime = item.display_time && typeof item.display_time === "object" ? item.display_time.value : item.display_time;
        card.dataset.navigationDate = navigationTime ? String(navigationTime).slice(0, 10) : "";
        if (Number.isInteger(descriptor.position_start) && index < descriptor.position_count) card.dataset.navigationPosition = String(descriptor.position_start + index);
        var presentation = element("div", "photo-timeline__item");
        presentation.dataset.assetId = String(item.asset_id); presentation.append(card);
        if (window.PhotoFavorites) presentation.append(window.PhotoFavorites.button(item.asset_id));
        if (typeof adapter.decorateAsset === "function") adapter.decorateAsset(item, card, presentation);
        if (!index) page.firstItem = presentation;
        page.lastItem = presentation;
        section.append(presentation);
      });
      page.lastGroup = lastGroup;
      return page;
    }

    function appendPage(body, generation) {
      if (state.disposed || generation !== state.generation) return;
      var rows = body.assets || [];
      var datedCount = rows.filter(function (item) { return Boolean(item.display_time); }).length;
      var positionStart = Number.isInteger(body.position_start) ? body.position_start : state.positionNext;
      if (!Number.isInteger(positionStart)) positionStart = null;
      var descriptor = { number: state.pageNumber + 1, firstAnchor: rows[0] && rows[0].anchor,
        lastAnchor: rows.length && rows[rows.length - 1].anchor,
        ids: rows.map(function (item) { return { id: String(item.asset_id), anchor: item.anchor }; }), height: 1,
        position_start:positionStart, position_count:datedCount };
      if (positionStart !== null) { if (state.positionFirst === null) state.positionFirst = positionStart; state.positionNext = positionStart + datedCount; }
      var tail = pageAt(groups.children[groups.children.length - 1]);
      var page = renderPage(body, descriptor.number, tail ? tail.lastGroup : null, descriptor);
      groups.append(page.section);
      state.pageNumber += 1;
      state.pages.push(page); state.active.push(page); state.detailCache.push(page); state.anchorCache.push(descriptor);
      state.cursor = body.next_cursor || null; state.hasMore = Boolean(body.next_cursor);
      state.assetsRevision = responseRevision(body);
      if (state.assetsReadVersion === null && body.read_version != null) state.assetsReadVersion = String(body.read_version);
      updateRevisionStatus();
      state.seekYear = null; state.seekMonth = null;
      state.failed = false; retry.hidden = true; next.hidden = true;
      trimPages(page);
      if (window.PhotoFavorites) window.PhotoFavorites.mount(host);
      syncNavigation();
      return page;
    }

    function fetchNext(automatic) {
      if (state.disposed || state.suspended || tagFilterBlocked() || state.issuesMode || state.busy || !state.hasMore || (automatic === true && !continuationAllowed)) return Promise.resolve(null);
      if (automatic === true && state.localRecovery && state.localRecovery.promise) {
        var deferredGeneration = state.generation;
        return state.localRecovery.promise.then(function () {
          return !state.disposed && continuationAllowed && deferredGeneration === state.generation ? fetchNext(true) : null;
        });
      }
      state.busy = true; next.disabled = true; retry.hidden = true;
      var generation = state.generation, pagingRevision = state.assetsRevision;
      var params = scopeParams();
      if (state.cursor) params.set("cursor", state.cursor);
      var controller = typeof AbortController === "function" ? new AbortController() : null;
      state.request = { controller: controller, replacingPage: null };
      if (typeof adapter.onRequest === "function") adapter.onRequest(Object.fromEntries(params.entries()));
      var request = pageRequest(params, controller && controller.signal);
      var paging = Promise.resolve(request).then(function (body) {
        if (!state.disposed && generation === state.generation && pagingRevision !== null &&
            (String(responseRevision(body)) !== String(pagingRevision) || !sameReadVersion(body))) {
          var stale = new Error("照片范围已变化"); stale.code = "CATALOG_FILTER_REVISION_STALE"; throw stale;
        }
        var page = appendPage(body, generation);
        if (page && typeof adapter.onPage === "function") adapter.onPage(body, page, Object.fromEntries(params.entries()));
        return page;
      }).catch(function (error) {
        if (state.disposed || generation !== state.generation || (error && error.name === "AbortError")) return null;
        if (state.scope.directory_path != null && error &&
            (error.code === "FOLDER_SCAN_IN_PROGRESS" || error.code === "INVALID_CURSOR")) {
          state.cursor = null; state.hasMore = false; state.previousCursor = null; previous.hidden = true;
          state.stalePaused = true; state.staleAnchor = null; state.failed = false;
          next.hidden = true; retry.hidden = false; retry.textContent = "重新打开文件夹";
          setMessage(error.code === "FOLDER_SCAN_IN_PROGRESS" ? error.message : "图库已同步，请重新打开文件夹。", true);
        } else if (error && error.code === "CATALOG_FILTER_REVISION_STALE") {
          state.cursor = null; state.hasMore = false; state.stalePaused = true;
          var lastPage = state.active.slice().sort(function (a, b) { return a.number - b.number; }).pop();
          state.staleAnchor = !options.simple && lastPage ? lastPage.lastAnchor : null;
          state.failed = false; next.hidden = true; retry.hidden = false;
          retry.textContent = "重新定位时间轴";
          setMessage("照片日期或成员已更新。已暂停续页；点击“重新定位时间轴”重新打开当前范围。", true);
        } else {
          state.failed = true; retry.hidden = false; setMessage("加载失败：" + error.message, true);
        }
        return null;
      }).finally(function () {
        if (generation === state.generation) {
          state.busy = false; next.disabled = false; state.request = null;
        }
        if (state.pagingPromise === paging) state.pagingPromise = null;
        if (!state.disposed && generation === state.generation) { scheduleCheck(); maybeFetchVisibleSentinel(); }
      });
      state.pagingPromise = paging;
      return paging;
    }

    function reset(keepAnchor, openingParams, viewerRestore, preparedBody) {
      if (state.disposed || state.suspended || tagFilterBlocked()) return Promise.resolve(null);
      // Only a retry of the same initial request can inherit a pending return.
      if (searchReturn && state.generation && (!state.initialPending || openingParams !== state.lastOpenParams)) {
        searchReturn = null;
        state.restoredAssetId = null;
      }
      var keepPositionRange = Boolean(preparedBody && positionRange &&
        String(preparedBody.position_revision) === String(positionRange.position_revision) &&
        String(preparedBody.read_version) === String(positionRange.read_version));
      if (navigationRangeController) navigationRangeController.abort();
      navigationRangeController = null;
      if (!keepPositionRange) positionRange = null;
      state.positionFirst = null; state.positionNext = null;
      if (navigation && !keepPositionRange) navigation.update(null);
      if (state.localRecovery && state.localRecovery.controller) state.localRecovery.controller.abort();
      state.localRecovery = null; state.returnEpoch += 1; state.returnPosition = null; state.protectedId = null;
      state.viewerRestore = viewerRestore === true;
      var oldAnchor = keepAnchor || null;
      state.generation += 1;
      if (state.request && state.request.controller) state.request.controller.abort();
      state.busy = false; state.pagingPromise = null; state.failed = false; state.stalePaused = false; state.staleAnchor = null;
      state.revisionMismatch = false;
      state.cursor = null; state.hasMore = true; state.previousCursor = null; previous.hidden = true;
      state.pageNumber = 0; state.earliestPageNumber = 1; state.pages = []; state.active = []; state.detailCache = []; state.anchorCache = [];
      attempted.clear(); coarseAttempts = 0; cancelCoarseContinuation(); continuationAllowed = true;
      state.assetsRevision = null; state.assetsReadVersion = null;
      groups.replaceChildren(); next.hidden = true; retry.hidden = true;
      retry.textContent = "重试加载";
      setMessage(options.simple ? "正在加载回忆…" : "", false);
      state.request = { controller: null, replacingPage: null };
      var params = openingParams ? new URLSearchParams(openingParams) : scopeParams();
      if (params.has("target_asset_id")) state.restoredAssetId = params.get("target_asset_id");
      if (oldAnchor) params.set("anchor", oldAnchor);
      else params.delete("anchor");
      var openingFirst = positionEnabled && !preparedBody && !["anchor", "target_asset_id", "seek_date", "seek_position", "seek_year", "seek_month"].some(function (key) { return params.has(key); });
      if (positionEnabled && !preparedBody && !openingFirst) params.set("position_metadata", "true");
      if (openingFirst) params.delete("position_metadata");
      state.lastOpenParams = params.toString();
      state.initialPending = true;
      var generation = state.generation, locateEpoch = state.locateEpoch;
      var controller = typeof AbortController === "function" ? new AbortController() : null;
      state.request.controller = controller;
      state.busy = true;
      if (typeof adapter.onRequest === "function") adapter.onRequest(Object.fromEntries(params.entries()));
      var request = preparedBody ? Promise.resolve(preparedBody) : pageRequest(params, controller && controller.signal);
      return Promise.resolve(request).then(function (body) {
        if (state.disposed || state.suspended || generation !== state.generation) return null;
        state.initialPending = false;
        if (state.expectedRestoreRevision !== null &&
            String(responseRevision(body)) !== state.expectedRestoreRevision) {
          // A cross-mount snapshot is only a hint. If its catalog revision is
          // stale, discard its filters and anchor and reopen the authoritative
          // first page for this scope instead of silently replaying old state.
          state.expectedRestoreRevision = null;
          state.bucket = "all"; state.year = null; state.month = null;
          state.seekYear = null; state.seekMonth = null; state.restoredAssetId = null;
          year.value = ""; month.value = "";
          updatePeriodActions();
          updateBucketButtons();
          state.restoreMessage = "当前地点相册已更新，已重新读取最新照片范围。";
          loadPeriods(null);
          return reset(null);
        }
        // The snapshot revision only guards the initial cross-mount restore.
        // Later resets belong to the user's current view and must not be
        // mistaken for another attempt to replay the old snapshot.
        state.expectedRestoreRevision = null;
        if (openingFirst) body.position_start = 0;
        if (params.has("seek_date") || params.has("seek_position")) state.restoredAssetId = body.seek_asset_id;
        var page = appendPage(body, generation);
        if (params.has("target_asset_id") || params.has("seek_date") || params.has("seek_position")) {
          state.previousCursor = body.previous_cursor || null; previous.hidden = !state.previousCursor;
          if (body.target_status === "excluded") setMessage("当前照片不在所选范围。", false);
          else if (body.target_status === "invalid") setMessage("当前照片已失效。", true);
        }
        if (viewerRestore && params.has("anchor") && !state.previousCursor && (body.assets || []).length) {
          state.previousCursor = body.assets[0].anchor || null; previous.hidden = !state.previousCursor;
        }
        if (searchReturn && page) {
          var sameRange = restore.readVersion && restore.readVersion === state.assetsReadVersion &&
            restore.catalogFilterRevision === state.assetsRevision && body.catalog_filter_revision != null;
          var card = restore.assetId && page.section.querySelector('.photo-timeline__card[data-asset-id="' + CSS.escape(String(restore.assetId)) + '"]');
          var found = !restore.assetId || (body.target_status === "found" && Boolean(card));
          if (searchReturn.restoreSelection) searchReturn.restoreSelection(sameRange && found);
          searchReturn = null;
          if (found && card && Number.isFinite(restore.assetTop)) window.requestAnimationFrame(function () {
            if (!state.disposed && !state.suspended && generation === state.generation && card.isConnected !== false)
              scrollByAmount(card.getBoundingClientRect().top - restore.assetTop);
          });
          state.restoredAssetId = null;
        } else if (state.restoredAssetId && page) {
          var target = page.section.querySelector('[data-asset-id="' + CSS.escape(String(state.restoredAssetId)) + '"]');
          if (state.viewerRestore) {
            var focusTarget = viewerFocusTarget(state.restoredAssetId);
            if (focusTarget && typeof focusTarget.focus === "function") focusTarget.focus();
            else if (target && typeof target.scrollIntoView === "function") target.scrollIntoView({block:"nearest"});
          } else if (params.has("target_asset_id") || params.has("seek_date") || params.has("seek_position")) {
            if (body.target_status === "found" && target && locateEpoch === state.locateEpoch) {
              target.style.outline = "2px solid var(--accent, #377dff)"; target.style.outlineOffset = "-2px";
              target.scrollIntoView({block:"center"});
            }
          } else if (typeof adapter.onRestoreAsset === "function") adapter.onRestoreAsset(target || null, state.restoredAssetId);
          else if (target) target.scrollIntoView({ block: "center" });
          state.restoredAssetId = null; state.viewerRestore = false;
        }
        updateRevisionStatus();
        if (!params.has("target_asset_id") && !status.classList.contains("is-error")) setMessage(options.simple && !(body.assets || []).length ? "没有符合条件的回忆照片。" : state.restoreMessage, false);
        if (page && typeof adapter.onPage === "function") adapter.onPage(body, page, Object.fromEntries(params.entries()));
        if (navigation && !keepPositionRange && ((body.assets || []).length >= (positionEnabled ? 1 : 8) || body.next_cursor || body.previous_cursor) && !state.issuesMode) {
          var rangeParams = scopeParams(); rangeParams.delete("seek_year"); rangeParams.delete("seek_month"); rangeParams.set("navigation_range", "true");
          if (positionEnabled) rangeParams.set("position_summary", "true");
          var rangeController = new AbortController(); navigationRangeController = rangeController;
          var rangeRequest = pageRequest(rangeParams, rangeController.signal);
          Promise.resolve(rangeRequest).then(function (range) {
            if (!state.disposed && !state.suspended && generation === state.generation && !rangeController.signal.aborted &&
                String(responseRevision(range)) === String(state.assetsRevision) && sameReadVersion(range)) { positionRange = range.position_months ? range : null; navigation.update(range); onScroll(); }
          }).catch(function () {}).finally(function () { if (navigationRangeController === rangeController) navigationRangeController = null; });
        }
        return page;
      }).catch(function (error) {
        if (!state.disposed && generation === state.generation) { state.viewerRestore = false; state.failed = true; retry.hidden = false; setMessage("无法打开时间轴：" + error.message, true); }
        return null;
      }).finally(function () {
        if (generation === state.generation) { state.busy = false; state.request = null; next.disabled = false; maybeFetchVisibleSentinel(); }
      });
    }

    function selectedYear() { return year.value ? Number(year.value) : null; }
    function selectedMonth() { return month.value ? Number(month.value) : null; }
    function reloadForFilters() {
      leaveIssues();
      clearCaptureRange();
      changedRange();
      state.year = selectedYear(); state.month = selectedMonth();
      if (state.basis === "capture" && state.year !== null) state.bucket = "capture";
      if (state.basis === "effective" && state.year !== null && (state.bucket === "unknown" || state.bucket === "pending")) state.bucket = "all";
      updateBucketButtons();
      saveScopeView();
      reset();
      loadPeriods(state.year);
    }

    var resizeFrame = null;
    function preserveVisibleAssetOnResize() {
      var cards = Array.prototype.slice.call(host.querySelectorAll(".photo-timeline__card"));
      var reference = cards.map(function (card) { return { card: card, rect: card.getBoundingClientRect() }; })
        .filter(function (entry) { return entry.rect.bottom > 0 && entry.rect.top < window.innerHeight; })
        .sort(function (a, b) { return Math.abs(a.rect.top) - Math.abs(b.rect.top); })[0];
      if (!reference) return;
      var id = reference.card.dataset.assetId;
      var oldTop = reference.rect.top;
      if (resizeFrame !== null && typeof window.cancelAnimationFrame === "function") window.cancelAnimationFrame(resizeFrame);
      var resizeGeneration = state.generation;
      resizeFrame = window.requestAnimationFrame(function () {
        resizeFrame = null;
        if (state.disposed || state.suspended || resizeGeneration !== state.generation) return;
        var current = host.querySelector('.photo-timeline__card[data-asset-id="' + CSS.escape(id) + '"]');
        if (!current || state.disposed) return;
        var delta = current.getBoundingClientRect().top - oldTop;
        if (Math.abs(delta) > 1) window.scrollBy(0, delta);
      });
    }

    basis.addEventListener("change", function () {
      leaveIssues();
      if (basis.value === "library") clearCaptureRange();
      changedRange();
      state.basis = basis.value; state.bucket = "all";
      state.year = null; state.month = null; state.seekYear = null; state.seekMonth = null;
      writePreferences(state);
      updateBucketButtons();
      reset();
      loadPeriods(null);
    });
    grouping.addEventListener("change", function () { leaveIssues(); state.group = grouping.value; if (!state.scope.context_time) writePreferences(state); reset(); });
    year.addEventListener("change", function () { month.value = ""; updatePeriodActions(); loadPeriods(selectedYear()); });
    month.addEventListener("change", updatePeriodActions);
    filter.addEventListener("click", reloadForFilters);
    jump.addEventListener("click", function () {
      var targetYear = selectedYear();
      var targetMonth = selectedMonth();
      if (targetYear === null) { setMessage("先选择要定位的年份。", true); return; }
      if (state.basis !== "library" && (state.bucket === "unknown" || state.bucket === "pending")) {
        setMessage("当前日期状态无法按年月定位，请先选择可信拍摄日期。", true); return;
      }
      state.seekYear = targetYear; state.seekMonth = targetMonth;
      updateBucketButtons();
      reset();
      loadPeriods(targetYear);
    });
    summaryRetry.addEventListener("click", function () {
      if (!state.revisionMismatch) return loadPeriods(state.year);
      var anchor = visibleAnchor();
      var page = reset(anchor && anchor.anchor);
      var periods = loadPeriodsWithYear();
      return Promise.all([periods, page]).then(function (results) { return results[1]; });
    });
    retry.addEventListener("click", function () {
      if (state.stalePaused) {
        var recovery = state.scope.directory_path != null && visibleAnchor();
        var reopen = new URLSearchParams(state.lastOpenParams || scopeParams());
        if (reopen.has("seek_position")) {
          ["seek_position", "position_revision", "position_read_version", "seek_date", "seek_year", "seek_month"].forEach(function (key) { reopen.delete(key); });
        }
        if (recovery && recovery.assetId) reopen.set("target_asset_id", recovery.assetId);
        var page = reset(recovery && recovery.assetId ? null : state.staleAnchor, reopen.toString());
        var periods = state.scope.directory_path != null ? Promise.resolve() : loadPeriodsWithYear();
        return Promise.all([periods, page]).then(function (results) { return results[1]; });
      }
      if (state.initialPending && state.lastOpenParams) return reset(null, state.lastOpenParams);
      return fetchNext();
    });
    next.addEventListener("click", fetchNext);
    sentinel.addEventListener("click", function () { if (state.hasMore && !state.busy) fetchNext(); });
    function connectObserver() {
      if (state.observer || typeof IntersectionObserver !== "function") return;
      state.observer = new IntersectionObserver(function (entries) {
        if (state.suspended || state.disposed) return;
        sentinelVisible = entries.some(function (entry) { return entry.isIntersecting; });
        if (sentinelVisible) fetchNext(true);
      }, { root: options.scrollRoot || null, rootMargin: "900px 0px" });
      state.observer.observe(sentinel);
    }
    var scrollRoot = options.scrollRoot || window;
    var scrollFrame = null, direction = 0, lastScroll = scrollPosition(), attempted = new Set(), coarseAttempts = 0, sentinelVisible = false;
    var continuationTimer = null, rearmTimer = null, continuationEpoch = 0, burstStartDistance = null, continuationAllowed = true;
    function cancelCoarseContinuation() {
      continuationEpoch += 1;
      if (continuationTimer !== null) window.clearTimeout(continuationTimer);
      if (rearmTimer !== null) window.clearTimeout(rearmTimer);
      rearmTimer = null; continuationTimer = null; burstStartDistance = null; continuationAllowed = false;
    }
    function cancelAutomaticRecovery() {
      var local = state.localRecovery;
      if (!local || !local.automatic) return;
      local.cancelled = true;
      if (local.controller) local.controller.abort();
    }
    function onUserInput() {
      state.locateEpoch += 1;
      var stopping = continuationTimer !== null || (state.localRecovery && state.localRecovery.automatic);
      if (stopping || rearmTimer !== null || !continuationAllowed) {
        cancelCoarseContinuation(); cancelAutomaticRecovery();
        var idleEpoch = continuationEpoch;
        rearmTimer = window.setTimeout(function () {
          if (idleEpoch !== continuationEpoch) return;
          rearmTimer = null;
          if (!state.disposed) {
            continuationAllowed = true; attempted.clear(); coarseAttempts = 0; scheduleCheck();
            maybeFetchVisibleSentinel();
          }
        }, 600);
      } else { continuationAllowed = true; attempted.clear(); coarseAttempts = 0; scheduleCheck(); }
    }
    function scrollPosition() { return scrollRoot === window ? (window.scrollY || window.pageYOffset || 0) : scrollRoot.scrollTop; }
    function viewport() {
      if (scrollRoot === window) return { top: 0, bottom: window.innerHeight };
      var rect = scrollRoot.getBoundingClientRect();
      return { top: rect.top, bottom: rect.bottom };
    }
    function maybeFetchVisibleSentinel() {
      if (state.disposed || state.suspended || tagFilterBlocked() || state.issuesMode || state.busy || !state.cursor ||
          !continuationAllowed || state.failed || state.stalePaused || !state.hasMore ||
          !sentinel.getBoundingClientRect || (sentinel.getClientRects && !sentinel.getClientRects().length)) return;
      var rect = sentinel.getBoundingClientRect(), view = viewport();
      if (![rect.top, rect.bottom, rect.left, rect.right].every(Number.isFinite) ||
          rect.bottom <= rect.top || rect.right <= rect.left) return;
      if (rect.bottom >= view.top - 900 && rect.top <= view.bottom + 900) fetchNext(true);
    }
    function scrollByAmount(delta) {
      if (scrollRoot === window) window.scrollBy(0, delta);
      else scrollRoot.scrollTop += delta;
      lastScroll = scrollPosition();
    }
    function candidate() {
      if (!direction) return null;
      var view = viewport(), edge = direction < 0 ? view.top : view.bottom;
      var distance = Math.max(900, view.bottom - view.top), best = null;
      Array.prototype.slice.call(groups.querySelectorAll(".photo-timeline__spacer")).forEach(function (block) {
        var rect = block.getBoundingClientRect(), offset = 0;
        block.parts.forEach(function (part) {
          var top = rect.top + offset, bottom = top + part.height; offset += part.height;
          if ((!part.coarse && (!part.firstAnchor || !part.ids || !part.ids.length)) ||
              part.restoreFailed || attempted.has(part)) return;
          if (direction < 0 && top > view.bottom || direction > 0 && bottom < view.top) return;
          var gap = edge < top ? top - edge : edge > bottom ? edge - bottom : 0;
          if (gap <= distance && (!best || gap < best.gap)) best = { part: part, gap: gap };
        });
      });
      return best && best.part;
    }
    function coarseViewportDistance(part) {
      var block = Array.prototype.slice.call(groups.querySelectorAll(".photo-timeline__spacer"))
        .find(function (node) { return node.parts.indexOf(part) >= 0; });
      if (!block) return null;
      var rect = block.getBoundingClientRect(), view = viewport(), index = block.parts.indexOf(part);
      var top = rect.top + block.parts.slice(0, index).reduce(function (sum, item) { return sum + item.height; }, 0);
      var bottom = top + part.height, middle = (view.top + view.bottom) / 2;
      return top <= view.top && bottom >= view.bottom ? Math.min(middle - top, bottom - middle) : null;
    }
    function scheduleCheck() {
      if (state.disposed || state.suspended || scrollFrame !== null) return;
      scrollFrame = window.requestAnimationFrame(function () {
        scrollFrame = null;
        if (state.disposed || state.suspended || state.busy || state.localRecovery || viewerRecovery || state.stalePaused || state.protectedId || !continuationAllowed) return;
        var part = candidate(), distance = part && part.coarse ? coarseViewportDistance(part) : null;
        if (distance !== null && burstStartDistance === null) burstStartDistance = distance;
        if (part && part.coarse && (attempted.size >= ACTIVE_PAGES || coarseAttempts >= ACTIVE_PAGES)) {
          if (distance !== null && distance + 1 < burstStartDistance && continuationTimer === null) {
            burstStartDistance = distance;
            var timerEpoch = continuationEpoch;
            continuationTimer = window.setTimeout(function () {
              if (timerEpoch !== continuationEpoch) return;
              continuationTimer = null;
              if (!state.disposed && continuationAllowed) { attempted.clear(); coarseAttempts = 0; scheduleCheck(); }
            }, 250);
          } else if (distance !== null && continuationTimer === null) {
            setMessage("照片定位暂未推进，请稍微滚动后重试。", true);
          }
          return;
        }
        if (part && attempted.size < ACTIVE_PAGES) {
          attempted.add(part);
          if (part.coarse) { coarseAttempts += 1; recoverCoarse(part, direction); }
          else timelineApi.restoreViewerAsset(part.ids[0].id, part.ids[0].anchor, true);
        }
      });
    }
    function recoverCoarse(part, travel) {
      if (state.localRecovery || state.stalePaused || !part.count) return;
      var generation = state.generation, epoch = state.returnEpoch, revision = state.assetsRevision;
      var backwards = travel < 0;
      var containingBlock = Array.prototype.slice.call(groups.querySelectorAll(".photo-timeline__spacer"))
        .find(function (node) { return node.parts.indexOf(part) >= 0; });
      if (containingBlock && part.count > PAGE_SIZE) {
        var rect = containingBlock.getBoundingClientRect(), view = viewport();
        var index = containingBlock.parts.indexOf(part);
        var top = rect.top + containingBlock.parts.slice(0, index).reduce(function (sum, item) { return sum + item.height; }, 0);
        var bottom = top + part.height;
        if (top <= view.top && bottom >= view.bottom) {
          var middle = (view.top + view.bottom) / 2;
          backwards = middle - top > bottom - middle;
        }
      }
      var boundary = backwards ? part.end : part.start;
      var exclusive = backwards ? part.endExclusive : part.startExclusive;
      var params = scopeParams(); params.delete("seek_year"); params.delete("seek_month");
      params.set("limit", String(Math.min(PAGE_SIZE, part.count)));
      params.set(backwards ? (exclusive ? "before_cursor" : "before_anchor") : (exclusive ? "cursor" : "anchor"), boundary);
      var controller = typeof AbortController === "function" ? new AbortController() : null;
      var local = { controller: controller, descriptor: part, promise: null, automatic: true };
      state.localRecovery = local;
      var request = pageRequest(params, controller && controller.signal);
      local.promise = Promise.resolve(request).then(function (body) {
        if (state.disposed || local.cancelled || generation !== state.generation || epoch !== state.returnEpoch || state.localRecovery !== local || state.stalePaused) return;
        var rows = body.assets || [];
        if (String(state.assetsRevision) !== String(revision) || (String(responseRevision(body)) !== String(revision) || !sameReadVersion(body)) ||
            rows.length !== Math.min(PAGE_SIZE, part.count) ||
            (!exclusive && rows.length && (backwards ? rows[rows.length - 1].anchor : rows[0].anchor) !== boundary)) {
          state.stalePaused = true; state.hasMore = false; retry.hidden = false; next.hidden = true;
          state.staleAnchor = boundary; retry.textContent = "重新定位时间轴";
          setMessage("照片范围已变化，请重新定位时间轴。", true); return;
        }
        var block = Array.prototype.slice.call(groups.querySelectorAll(".photo-timeline__spacer"))
          .find(function (node) { return node.parts.indexOf(part) >= 0; });
        if (!block || direction !== travel) return;
        attempted.delete(part); var stillCandidate = candidate() === part; attempted.add(part);
        if (!stillCandidate) return;
        var view = viewport(), oldRect = block.getBoundingClientRect(), gridHeight = groups.getBoundingClientRect().height;
        var stable = Array.prototype.slice.call(host.querySelectorAll(".photo-timeline__card")).find(function (card) {
          var rect = card.getBoundingClientRect(); return rect.bottom > view.top && rect.top < view.bottom;
        });
        var stableTop = stable && stable.getBoundingClientRect().top, beforeScroll = scrollPosition();
        var index = block.parts.indexOf(part), before = block.parts.slice(0, index), after = block.parts.slice(index + 1);
        var oldHeight = part.height, restoredHeight = oldHeight * rows.length / part.count;
        var targetBottom = oldRect.top + before.reduce(function (sum, item) { return sum + item.height; }, 0) +
          (backwards ? oldHeight : restoredHeight);
        var descriptor = { number: backwards ? part.lastNumber : part.firstNumber,
          firstAnchor: rows[0].anchor, lastAnchor: rows[rows.length - 1].anchor,
          ids: rows.map(function (item) { return { id: String(item.asset_id), anchor: item.anchor }; }),
          height: restoredHeight, position_count:rows.filter(function (item) { return Boolean(item.display_time); }).length };
        descriptor.position_start = Number.isInteger(part.position_start) && Number.isInteger(part.position_count) ?
          part.position_start + (backwards ? part.position_count - descriptor.position_count : 0) : null;
        if (Number.isInteger(part.position_count)) { part.position_count -= descriptor.position_count; if (!backwards && Number.isInteger(part.position_start)) part.position_start += descriptor.position_count; }
        part.count -= rows.length; part.height = Math.max(1, oldHeight - restoredHeight);
        if (backwards) { part.end = rows[0].anchor; part.endExclusive = true; part.lastNumber -= 1; }
        else { part.start = rows[rows.length - 1].anchor; part.startExclusive = true; part.firstNumber += 1; }
        if (part.count) (backwards ? before : after)[backwards ? "push" : "unshift"](part);
        var page = renderPage(body, descriptor.number, null, descriptor);
        restorePageBlock(page, block, before, after);
        state.pages.push(page); state.active.push(page); state.detailCache.push(page); state.anchorCache.push(descriptor);
        trimPages(page);
        var heightDelta = groups.getBoundingClientRect().height - gridHeight;
        window.requestAnimationFrame(function () {
          if (state.disposed || generation !== state.generation || epoch !== state.returnEpoch || scrollPosition() !== beforeScroll) return;
          var delta = stable && stable.isConnected !== false ? stable.getBoundingClientRect().top - stableTop :
            (targetBottom <= view.top ? heightDelta : 0);
          if (Math.abs(delta) > 1) scrollByAmount(delta);
        });
        if (window.PhotoFavorites) window.PhotoFavorites.mount(host);
        local.remainingCount = part.count;
      }).catch(function (error) {
        if (!local.cancelled && generation === state.generation && epoch === state.returnEpoch && error.name !== "AbortError") {
          if (error.status === 409 || error.code === "CATALOG_FILTER_REVISION_STALE") {
            state.stalePaused = true; state.hasMore = false; next.hidden = true; retry.hidden = false;
            state.staleAnchor = boundary; retry.textContent = "重新定位时间轴";
          }
          part.restoreFailed = true; local.failed = true; setMessage("恢复照片失败：" + error.message, true);
        }
      }).finally(function () {
        if (state.localRecovery === local) state.localRecovery = null;
        coalesceSpacers();
        if (local.remainingCount > 0 && part.count === local.remainingCount) attempted.delete(part);
        if (!local.failed) scheduleCheck();
      });
    }
    function syncNavigation() {
      if (navigation) {
        var view = viewport(), firstVisible = null, firstTop = Infinity, lastVisible = null;
        var scroller = scrollRoot === window ? (document.scrollingElement || document.documentElement) : scrollRoot;
        var atEnd = positionRange && !state.hasMore && !state.stalePaused && root.PhotoDateNavigation.atScrollEnd && root.PhotoDateNavigation.atScrollEnd(scroller);
        Array.prototype.forEach.call(groups.querySelectorAll(".photo-timeline__item"), function (item) {
          var rect = item.getBoundingClientRect();
          if (rect.bottom > view.top && rect.top < view.bottom && rect.top < firstTop) { firstVisible = item; firstTop = rect.top; }
          var card = item.firstElementChild;
          if (atEnd && card && rect.bottom > view.top && rect.top < view.bottom &&
              Number(card.dataset.navigationPosition) === positionRange.position_total - 1 && card.dataset.navigationPosition !== undefined) lastVisible = item;
        });
        var visibleCard = (lastVisible || firstVisible) && (lastVisible || firstVisible).firstElementChild;
        if (visibleCard) navigation.sync(visibleCard.dataset.navigationDate, visibleCard.dataset.navigationPosition === undefined ? null : Number(visibleCard.dataset.navigationPosition));
      }
    }
    function onScroll() {
      var current = scrollPosition();
      syncNavigation();
      if (current !== lastScroll) {
        cancelCoarseContinuation(); cancelAutomaticRecovery(); continuationAllowed = true;
        direction = current > lastScroll ? 1 : -1; attempted.clear(); coarseAttempts = 0;
      }
      lastScroll = current;
      if (!tagFilterBlocked() && direction < 0 && state.previousCursor && !state.busy && groups.getBoundingClientRect().top >= viewport().top - 900) previous.click();
      if (!state.busy && typeof adapter.onScroll === "function") adapter.onScroll({ host: host, state: state, reset: reset });
      scheduleCheck();
      maybeFetchVisibleSentinel();
    }
    function onResize() { preserveVisibleAssetOnResize(); scheduleCheck(); }
    function attachListeners() {
      ["wheel", "touchstart", "pointerdown", "keydown"].forEach(function (name) { window.addEventListener(name, onUserInput, {passive:true}); });
      window.addEventListener("resize", onResize, { passive: true });
      scrollRoot.addEventListener("scroll", onScroll, { passive: true });
      connectObserver();
    }
    function detachListeners() {
      ["wheel", "touchstart", "pointerdown", "keydown"].forEach(function (name) { window.removeEventListener(name, onUserInput); });
      window.removeEventListener("resize", onResize);
      scrollRoot.removeEventListener("scroll", onScroll);
      if (state.observer) state.observer.disconnect();
      state.observer = null; sentinelVisible = false;
      if (scrollFrame !== null && typeof window.cancelAnimationFrame === "function") window.cancelAnimationFrame(scrollFrame);
      scrollFrame = null;
      if (resizeFrame !== null && typeof window.cancelAnimationFrame === "function") window.cancelAnimationFrame(resizeFrame);
      resizeFrame = null;
    }
    var albumTagSwitchObserver = null;
    if (albumTags && typeof MutationObserver === "function") {
      albumTagSwitchObserver = new MutationObserver(function () {
        updateContextControls();
        if (!albumTagsEnabled() && state.scope.album_tag_key && !albumTagStale) invalidateAlbumTag();
      });
      albumTagSwitchObserver.observe(document.documentElement, {attributes:true, attributeFilter:["data-tags-preview"]});
    }
    attachListeners();
    if (!options.deferInitialLoad) {
      if (options.searchReturn) {
        // Locate in the current catalog. A saved cursor may no longer match its
        // rules, and opening on an anchor alone loses the previous page.
        var opening = scopeParams();
        if (restore.assetId) opening.set("target_asset_id", String(restore.assetId));
        reset(null, opening);
      } else reset(options.returnAnchor || restore.anchor || null);
      if (state.scope.directory_path != null) deferPeriodSummary();
      else loadPeriodsWithYear();
    }

    var viewerRecovery = null;
    function viewerFocusTarget(assetId) {
      var id = String(assetId || "");
      if (!/^\d+$/.test(id)) return null;
      var item = host.querySelector('.photo-timeline__item[data-asset-id="' + id + '"]');
      var card = item && (item.firstElementChild || item);
      if (!card) return null;
      if (String(card.tagName || "").toUpperCase() === "BUTTON") return card;
      return card.querySelector ? card.querySelector("button") : null;
    }

    // A viewer keeps only a small neighborhood; the timeline owns scope and revision.
    function viewerNavigation(opened, onChange, canMove) {
      state.returnEpoch += 1;
      state.viewerSessionEpoch = (state.viewerSessionEpoch || 0) + 1;
      var generation = state.generation, revision = state.assetsRevision, readVersion = state.assetsReadVersion, distanceFromOpen = 0;
      var sessionOpenedId = String(opened.asset_id);
      var returnSession = {generation:generation}; state.returnSession = returnSession;
      function capturePosition(item) {
        var id = String(item.asset_id);
        var node = host.querySelector('.photo-timeline__item[data-asset-id="' + id + '"]');
        var rect = node && node.getBoundingClientRect();
        var top = rect && Number.isFinite(rect.top) && Number.isFinite(rect.bottom) &&
          rect.bottom > 0 && rect.top < window.innerHeight ? rect.top : null;
        state.returnPosition = { id: id, anchor: item.anchor, top: top,
          width: window.innerWidth, height: window.innerHeight, generation: generation, revision: revision,
          forward: distanceFromOpen > 0 };
        state.protectedId = id;
      }
      capturePosition(opened);
      function binding() { var params = scopeParams(); params.delete("seek_year"); params.delete("seek_month"); return params.toString(); }
      var originalBinding = binding(), saved = null;
      var entries = [opened], index = 0, previousMore = true, nextMore = true;
      var handle = null, busy = false, alive = true, controller = null, invalid = false, lifecycle = 0;
      var thumbnailRows = [];
      function validScope() { return alive && !invalid && !state.disposed && generation === state.generation &&
        String(state.assetsRevision) === String(revision) && String(state.assetsReadVersion) === String(readVersion); }
      function valid() { return validScope() && handle && handle.dialog.open; }
      function update() {
        if (!handle) return;
        var enabled = valid() && (!canMove || canMove());
        handle.setPosition("照片浏览");
        handle.setNavigationEnabled(enabled && (index > 0 || (!busy && previousMore)),
          enabled && (index + 1 < entries.length || (!busy && nextMore)));
      }
      function trim() {
        if (entries.length <= 151) return;
        var start = Math.max(0, index - 70), end = Math.min(entries.length, index + 71);
        if (start) previousMore = true;
        if (end < entries.length) nextMore = true;
        entries = entries.slice(start, end); index -= start;
      }
      function setIndex(target) {
        if (!valid() || (canMove && !canMove()) || target < 0 || target >= entries.length || target === index) return;
        distanceFromOpen += target - index;
        index = target; trim();
        capturePosition(entries[index]);
        var handled = onChange && onChange(entries[index]);
        if (!handled) handle.setAsset(entries[index].asset_id, {mediaType: entries[index].media_type}); update();
        prefetch();
      }
      function prefetch() {
        if (!valid() || busy || (canMove && !canMove())) return;
        if (entries.length - 1 - index <= 10 && nextMore) load(1);
        else if (index <= 10 && previousMore) load(-1);
      }
      async function load(step) {
        if (!valid() || busy) return;
        busy = true; update();
        var requestLifecycle = lifecycle;
        var params = scopeParams(); params.delete("seek_year"); params.delete("seek_month");
        params.set(step < 0 ? "before_cursor" : "cursor", entries[step < 0 ? 0 : entries.length - 1].anchor);
        controller = typeof AbortController === "function" ? new AbortController() : null;
        try {
          var data = await pageRequest(params, controller && controller.signal);
          if (requestLifecycle !== lifecycle || !valid()) return;
          if ((String(responseRevision(data)) !== String(revision) || !sameReadVersion(data))) { var stale = new Error("照片范围已变化"); stale.status = 409; throw stale; }
          var rows = data.assets || [];
          if (step < 0) { entries = rows.concat(entries); index += rows.length; previousMore = Boolean(data.previous_cursor); }
          else { entries = entries.concat(rows); nextMore = Boolean(data.next_cursor); }
          trim();
        } catch (error) {
          if (requestLifecycle !== lifecycle || !alive || (error && error.name === "AbortError")) return;
          if (error && (error.status === 409 || error.status === 404 || error.status === 422)) {
            invalid = true; handle.setNote("照片范围或日期已变化，请关闭并重新定位时间轴。");
          } else handle.setNote("照片加载失败，请重试。");
        } finally { if (requestLifecycle === lifecycle) { busy = false; controller = null; update(); } }
      }
      async function move(step) {
        if (!valid() || (canMove && !canMove())) return;
        var moveLifecycle = lifecycle;
        if ((step < 0 && index === 0 && previousMore) || (step > 0 && index === entries.length - 1 && nextMore)) {
          if (busy) return;
          await load(step);
        }
        if (moveLifecycle === lifecycle && valid()) setIndex(index + step);
      }
      async function thumbnailPage(step, anchor, limit, signal) {
        function staleThumbnailScope() { var error = new Error("照片范围已变化"); error.status = 409; return error; }
        if (!valid() || !anchor || binding() !== originalBinding) throw staleThumbnailScope();
        var requestLifecycle = lifecycle, params = scopeParams();
        params.delete("seek_year"); params.delete("seek_month"); params.set("limit", String(limit));
        params.set(step < 0 ? "before_cursor" : "cursor", anchor);
        var data;
        try {
          data = await pageRequest(params, signal);
        } catch (error) {
          if (!signal.aborted && (invalid || (requestLifecycle === lifecycle && (!valid() || binding() !== originalBinding)))) throw staleThumbnailScope();
          if (!signal.aborted && requestLifecycle === lifecycle && valid() && error &&
              (error.status === 409 || error.status === 404 || error.status === 422)) {
            invalid = true; handle.setNote("照片范围或日期已变化，请关闭并重新定位时间轴。"); update();
          }
          throw error;
        }
        if (!signal.aborted && (invalid || (requestLifecycle === lifecycle && (!valid() || binding() !== originalBinding)))) throw staleThumbnailScope();
        if (signal.aborted || requestLifecycle !== lifecycle) throw new Error("照片范围已变化");
        if (binding() !== originalBinding || (String(responseRevision(data)) !== String(revision) || !sameReadVersion(data))) {
          invalid = true; handle.setNote("照片范围或日期已变化，请关闭并重新定位时间轴。"); update();
          throw staleThumbnailScope();
        }
        return {items:data.assets || [], hasMore:Boolean(step < 0 ? data.previous_cursor : data.next_cursor)};
      }
      async function thumbnailWindow(id, signal) {
        var anchor = entries.concat(thumbnailRows).find(function (item) { return String(item.asset_id) === String(id); });
        if (!anchor || !anchor.anchor) throw new Error("缩略图位置不可用");
        var before = await thumbnailPage(-1, anchor.anchor, 10, signal);
        var after = await thumbnailPage(1, anchor.anchor, 10, signal);
        if (before.items.length < 10 && after.hasMore && after.items.length) {
          var extraAfter = await thumbnailPage(1, after.items[after.items.length - 1].anchor, 10 - before.items.length, signal);
          after.items = after.items.concat(extraAfter.items); after.hasMore = extraAfter.hasMore;
        } else if (after.items.length < 10 && before.hasMore && before.items.length) {
          var extraBefore = await thumbnailPage(-1, before.items[0].anchor, 10 - after.items.length, signal);
          before.items = extraBefore.items.concat(before.items); before.hasMore = extraBefore.hasMore;
        }
        thumbnailRows = before.items.concat([anchor], after.items);
        return {items:thumbnailRows.slice(), hasPrevious:before.hasMore, hasNext:after.hasMore};
      }
      async function extendThumbnails(step, id, limit, signal) {
        var anchor = thumbnailRows.find(function (item) { return String(item.asset_id) === String(id); });
        if (!anchor) throw new Error("缩略图位置已失效");
        var page = await thumbnailPage(step, anchor.anchor, Math.min(10, limit), signal);
        thumbnailRows = step < 0 ? page.items.concat(thumbnailRows).slice(0, 96) : thumbnailRows.concat(page.items).slice(-96);
        return page;
      }
      return {
        previous: function () { return move(-1); }, next: function () { return move(1); },
        getWindow: function () { return valid() ? entries.slice(Math.max(0, index - 10), index + 11) : []; },
        getThumbnailWindow: thumbnailWindow, extendThumbnailWindow: extendThumbnails,
        select: function (id) {
          if (!valid() || (canMove && !canMove())) return;
          var target = entries.findIndex(function (entry) { return String(entry.asset_id) === String(id); });
          if (target >= 0) { setIndex(target); return; }
          var item = thumbnailRows.find(function (row) { return String(row.asset_id) === String(id); });
          if (!item) return;
          lifecycle += 1; if (controller) controller.abort(); controller = null; busy = false;
          entries = [item]; index = 0; previousMore = nextMore = true; distanceFromOpen = 1;
          capturePosition(item); var handled = onChange && onChange(item);
          if (!handled) handle.setAsset(item.asset_id, {mediaType: item.media_type}); update(); prefetch();
        },
        bind: function (viewer) { handle = viewer; update();
          // Fill each side serially, never issuing more than one page request.
          var bindLifecycle = lifecycle;
          load(-1).then(function () { if (bindLifecycle === lifecycle && valid()) return load(1); }); },
        refresh: update,
        dispose: function () { if (entries[index]) saved = entries[index];
          if (!validScope()) state.returnPosition = null;
          state.protectedId = null; lifecycle += 1; alive = false; if (controller) controller.abort(); entries = []; thumbnailRows = []; handle = null; },
        canReopen: function (id) { return Boolean(saved && String(saved.asset_id) === String(id) && saved.anchor &&
          !state.disposed && !state.suspended && returnSession === state.returnSession && returnSession.generation === state.generation &&
          ((String(state.assetsRevision) === String(revision) && String(state.assetsReadVersion) === String(readVersion)) || (viewerRecovery && viewerRecovery.session === returnSession &&
            viewerRecovery.generation === state.generation && viewerRecovery.id === String(id))) && binding() === originalBinding); },
        reopen: function (viewer, id) {
          state.viewerSessionEpoch = (state.viewerSessionEpoch || 0) + 1;
          lifecycle += 1; var reopenLifecycle = lifecycle, recovery = viewerRecovery;
          var recoveryGeneration = recovery && recovery.generation;
          viewer.setNavigationEnabled(false, false);
          function finish() {
            if (reopenLifecycle !== lifecycle || !viewer.dialog.open) return false;
            if (!saved || String(saved.asset_id) !== String(id) || !saved.anchor || state.disposed ||
                (recovery && state.generation !== recoveryGeneration) ||
                String(state.assetsRevision) !== String(revision) || String(state.assetsReadVersion) !== String(readVersion) || binding() !== originalBinding) {
              viewer.setNote("照片范围已变化，请关闭后重新定位时间轴。"); return false;
            }
            generation = state.generation; entries = [saved]; index = 0; previousMore = true; nextMore = true;
            state.returnEpoch += 1;
            distanceFromOpen = 0; sessionOpenedId = String(saved.asset_id); capturePosition(saved);
            alive = true; invalid = false; busy = false; handle = viewer; update();
            load(-1).then(function () { if (reopenLifecycle === lifecycle && valid()) return load(1); });
            return true;
          }
          return recovery && recovery.generation === state.generation ? recovery.promise.then(finish, finish) : finish();
        },
        current: function () { return entries[index] || null; },
        needsRestore: function () { return Boolean(entries[index] && String(entries[index].asset_id) !== sessionOpenedId); },
        valid: validScope,
      };
    }

    previous.addEventListener("click", function () {
      if (!state.previousCursor || state.busy || state.disposed || state.suspended || tagFilterBlocked()) return;
      var generation = state.generation, revision = state.assetsRevision;
      var params = scopeParams(); params.delete("seek_year"); params.delete("seek_month");
      params.set("before_cursor", state.previousCursor);
      state.busy = true; previous.disabled = true;
      var controller = typeof AbortController === "function" ? new AbortController() : null;
      state.request = {controller:controller};
      var request = pageRequest(params, controller && controller.signal);
      Promise.resolve(request).then(function (body) {
        if (state.disposed || generation !== state.generation) return;
        if ((String(responseRevision(body)) !== String(revision) || !sameReadVersion(body))) throw new Error("照片范围已变化，请重新定位。");
        var rows = body.assets || [], first = state.active.slice().sort(function(a,b){return a.number-b.number;})[0];
        var stable = first && first.firstItem, oldTop = stable && stable.getBoundingClientRect().top;
        var number = state.earliestPageNumber - 1;
        var descriptor = {number:number, firstAnchor:rows[0] && rows[0].anchor, lastAnchor:rows.length && rows[rows.length-1].anchor,
          ids:rows.map(function(item){return {id:String(item.asset_id),anchor:item.anchor};}), height:1,
          position_count:rows.filter(function(item){return Boolean(item.display_time);}).length};
        descriptor.position_start = Number.isInteger(state.positionFirst) ? state.positionFirst - descriptor.position_count :
          positionRange && descriptor.position_count > 0 ? positionRange.position_total - descriptor.position_count : null;
        if (descriptor.position_start !== null) state.positionFirst = descriptor.position_start;
        var page = renderPage(body, number, null, descriptor);
        groups.insertBefore(page.section, groups.firstChild);
        joinPages(page, pageAt(page.section.nextElementSibling));
        state.earliestPageNumber = number;
        state.pages.push(page); state.active.push(page); state.detailCache.push(page); state.anchorCache.push(descriptor);
        state.previousCursor = body.previous_cursor || null; previous.hidden = !state.previousCursor;
        trimPages(page);
        if (stable && stable.isConnected !== false) scrollByAmount(stable.getBoundingClientRect().top - oldTop);
        if (window.PhotoFavorites) window.PhotoFavorites.mount(host);
      }).catch(function(error) {
        if (generation !== state.generation || error.name === "AbortError") return;
        if (state.scope.directory_path != null && (error.code === "FOLDER_SCAN_IN_PROGRESS" || error.code === "INVALID_CURSOR")) {
          state.previousCursor = null; previous.hidden = true; state.cursor = null; state.hasMore = false;
          state.stalePaused = true; state.staleAnchor = null; retry.hidden = false; retry.textContent = "重新打开文件夹";
          setMessage(error.code === "FOLDER_SCAN_IN_PROGRESS" ? error.message : "图库已同步，请重新打开文件夹。", true);
        } else setMessage("向前加载失败：" + error.message, true);
      })
        .finally(function(){ if (generation === state.generation) {state.busy=false; state.request=null; previous.disabled=false;} });
    });

    function deferPeriodSummary() {
      if (state.periodsController) state.periodsController.abort();
      state.periodsController = null; state.periodsGeneration += 1;
      state.periodsPending = false; state.periodsRevision = null; state.revisionMismatch = false;
      year.replaceChildren(); var allYears = element("option", "", "全部年份"); allYears.value = ""; year.append(allYears);
      year.value = ""; updateMonths([]);
      summaryStatus.textContent = "日期摘要按需读取。"; summaryRetry.textContent = "读取日期摘要"; summaryRetry.hidden = false;
    }

    var timelineApi = {
      locateScope: function(scope, assetId, restoreView) {
        saveScopeView(); cancelAlbumTags(); albumTagStale = false; albumTag = null; if (albumTags) albumTags.open = false; updateAlbumTagSummary(null); state.scope = Object.assign({}, scope || {kind:"all"}); updateContextControls();
        if (options.albumTags === true && restoreView && restoreView.albumTag && restoreView.albumTag.key &&
            restoreView.albumTag.identity === albumIdentity(state.scope)) {
          albumTag = Object.assign({}, restoreView.albumTag);
          state.scope.album_tag_key = albumTag.key; albumTagStale = Boolean(albumTag.stale); updateAlbumTagSummary(albumTag.name);
          if (albumTagStale || !albumTagsEnabled()) invalidateAlbumTag();
        } else delete state.scope.album_tag_key;
        var validView = restoreView && ["capture", "effective", "library"].indexOf(restoreView.timeBasis) >= 0;
        state.basis = validView ? restoreView.timeBasis : "effective"; basis.value = state.basis;
        state.group = validView && ["day", "month", "year"].indexOf(restoreView.groupBy) >= 0 ? restoreView.groupBy : state.group;
        grouping.value = state.group;
        state.bucket = validView && ["all", "capture", "estimated", "unknown", "pending"].indexOf(restoreView.bucket) >= 0 ? restoreView.bucket : "all";
        if (state.scope.capture_from || state.scope.capture_to_exclusive) { state.basis = "capture"; basis.value = "capture"; state.bucket = "capture"; }
        else if (state.scope.effective_from || state.scope.effective_to_exclusive) { state.basis = "effective"; basis.value = "effective"; state.bucket = "all"; }
        state.year = validView && Number.isInteger(restoreView.year) ? restoreView.year : null;
        state.month = validView && Number.isInteger(restoreView.month) ? restoreView.month : null;
        state.seekYear = null; state.seekMonth = null;
        // This request validates the actual target in the current snapshot; an
        // older saved revision only applies to reusing an old anchor.
        state.expectedRestoreRevision = null;
        state.restoredAssetId = assetId; updateBucketButtons({});
        deferPeriodSummary(); updateContextControls();
        if (state.year !== null) { var savedYear = element("option", "", String(state.year)); savedYear.value = String(state.year); year.append(savedYear); year.value = savedYear.value; }
        if (state.month !== null) { var savedMonth = element("option", "", String(state.month)); savedMonth.value = String(state.month); month.append(savedMonth); month.value = savedMonth.value; }
        updatePeriodActions();
        var params = scopeParams(); params.set("target_asset_id", String(assetId));
        return reset(null, params.toString());
      },
      viewerNavigation: viewerNavigation,
      render: reset,
      append: fetchNext,
      reset: reset,
      refresh: function () {
        // A membership write changes both photos and their date counts.
        // Keep the chosen filters while replacing both revision snapshots.
        var page = reset();
        var periods = loadPeriodsWithYear();
        return Promise.all([periods, page]).then(function (results) { return results[1]; });
      },
      setScope: function (scope, anchor, assetId) {
        leaveIssues();
        saveScopeView();
        cancelAlbumTags(); albumTagStale = false; albumTag = null; if (albumTags) albumTags.open = false; updateAlbumTagSummary(null);
        var wasContextTime = Boolean(state.scope.context_time);
        state.scope = Object.assign({}, scope || { kind: "all" });
        delete state.scope.album_tag_key;
        if (wasContextTime && !state.scope.context_time) { var prefs = readPreferences(); state.basis = prefs.timeBasis; state.group = prefs.groupBy; basis.value = state.basis; grouping.value = state.group; }
        updateContextControls();
        if (state.scope.capture_from || state.scope.capture_to_exclusive) {
          state.basis = "capture"; basis.value = "capture";
        } else if (state.scope.effective_from || state.scope.effective_to_exclusive) {
          state.basis = "effective"; basis.value = "effective";
        }
        var saved = state.scope.directory_path == null ? state.scopeViews[scopeKey(state.scope)] : null;
        var sameBasis = Boolean(saved && saved.basis === state.basis);
        state.bucket = state.basis !== "library" && sameBasis && ["all", "capture", "estimated", "unknown", "pending"].indexOf(saved.bucket) >= 0
          ? saved.bucket : "all";
        state.year = sameBasis ? saved.year : null;
        state.month = sameBasis ? saved.month : null;
        if (state.scope.capture_from || state.scope.capture_to_exclusive) {
          state.bucket = "capture"; state.year = null; state.month = null;
        }
        state.seekYear = sameBasis ? saved.seekYear : null;
        state.seekMonth = sameBasis ? saved.seekMonth : null;
        year.value = state.year === null ? "" : String(state.year);
        month.value = state.month === null ? "" : String(state.month);
        updatePeriodActions();
        state.restoredAssetId = assetId || (sameBasis && saved.assetId ? saved.assetId : null);
        updateBucketButtons();
        var page = reset(anchor || (sameBasis ? saved.anchor : null));
        var periods = state.scope.directory_path != null ? (deferPeriodSummary(), Promise.resolve()) : loadPeriodsWithYear();
        return Promise.all([periods, page]).then(function (results) { return results[1]; });
      },
      setReturnAnchor: function (assetId, anchor) { state.viewerRestore = false; state.restoredAssetId = assetId || null; return reset(anchor); },
      viewerFocusTarget: viewerFocusTarget,
      restoreViewerAsset: function restoreViewerAsset(assetId, anchor, automatic) {
        if (state.disposed || state.suspended || tagFilterBlocked()) return Promise.resolve(null);
        var id = String(assetId || "");
        if (!/^\d+$/.test(id)) return Promise.resolve(null);
        var previousRecovery = viewerRecovery;
        if (automatic && (previousRecovery || state.localRecovery)) return Promise.resolve(null);
        if (!automatic && state.localRecovery && !previousRecovery) {
          var waitingGeneration = state.generation, waitingEpoch = ++state.returnEpoch;
          return state.localRecovery.promise.then(function () {
            if (state.disposed || waitingGeneration !== state.generation || waitingEpoch !== state.returnEpoch) return null;
            return restoreViewerAsset(assetId, anchor);
          });
        }
        if (previousRecovery && previousRecovery.generation === state.generation && previousRecovery.id === id &&
            previousRecovery.epoch === state.returnEpoch) return previousRecovery.promise;
        var restoreEpoch = automatic ? state.returnEpoch : ++state.returnEpoch;
        var position = state.returnPosition;
        function positionCard(card) {
          if (!card || restoreEpoch !== state.returnEpoch || state.disposed) return null;
          if (automatic) return card;
          if (position && position.generation === state.generation && String(position.revision) === String(state.assetsRevision) &&
              position.id === id && Number.isFinite(position.top) && position.width === window.innerWidth && position.height === window.innerHeight &&
              typeof card.getBoundingClientRect === "function") {
            window.scrollBy(0, card.getBoundingClientRect().top - position.top);
          } else if (typeof card.scrollIntoView === "function") card.scrollIntoView({block:"nearest"});
          state.returnPosition = null; state.protectedId = null;
          return card;
        }
        var item = host.querySelector('.photo-timeline__item[data-asset-id="' + id + '"]');
        if (item) return Promise.resolve(positionCard(item.firstElementChild || item));
        if (previousRecovery && previousRecovery.generation === state.generation && previousRecovery.promise) {
          var queued = { generation: state.generation, epoch: restoreEpoch, id: id, promise: null };
          viewerRecovery = queued;
          queued.promise = previousRecovery.promise.catch(function () {}).then(function () {
            if (state.disposed || queued.generation !== state.generation || restoreEpoch !== state.returnEpoch) return null;
            if (viewerRecovery === queued) viewerRecovery = null;
            return restoreViewerAsset(assetId, anchor);
          }).finally(function () { if (viewerRecovery === queued) viewerRecovery = null; });
          return queued.promise;
        }
        var descriptor = state.anchorCache.find(function (part) {
          return part.firstAnchor && part.ids.some(function (entry) { return entry.id === id && (!anchor || entry.anchor === anchor); });
        });
        var blocks = Array.prototype.slice.call(groups.querySelectorAll(".photo-timeline__spacer"));
        var block = blocks.find(function (node) { return node.parts.indexOf(descriptor) >= 0; });
        if (descriptor && block && !state.stalePaused && state.assetsRevision !== null) {
          if (state.localRecovery) return state.localRecovery.id === id ? state.localRecovery.promise : Promise.resolve(null);
          var generation = state.generation, revision = state.assetsRevision;
          var params = scopeParams(); params.delete("seek_year"); params.delete("seek_month"); params.set("anchor", descriptor.firstAnchor);
          var controller = typeof AbortController === "function" ? new AbortController() : null;
          var local = { controller: controller, promise: null, id: id, descriptor: descriptor };
          state.localRecovery = local;
          var request = pageRequest(params, controller && controller.signal);
          local.promise = Promise.resolve(request).then(function (body) {
            if (state.disposed || generation !== state.generation || restoreEpoch !== state.returnEpoch || state.localRecovery !== local || state.stalePaused) return null;
            var rows = body.assets || [];
            if (String(state.assetsRevision) !== String(revision) || (String(responseRevision(body)) !== String(revision) || !sameReadVersion(body)) || rows.length !== descriptor.ids.length ||
                rows.some(function (row, i) { return String(row.asset_id) !== descriptor.ids[i].id || row.anchor !== descriptor.ids[i].anchor; })) {
              state.stalePaused = true; state.hasMore = false; retry.hidden = false; next.hidden = true;
              state.staleAnchor = anchor; retry.textContent = "重新定位时间轴";
              setMessage("照片范围已变化，请重新定位时间轴。", true); return null;
            }
            // Normal paging can merge or replace spacers while this request is in flight.
            var currentBlocks = Array.prototype.slice.call(groups.querySelectorAll(".photo-timeline__spacer"));
            block = currentBlocks.find(function (node) { return node.parts.indexOf(descriptor) >= 0; });
            if (!block) return null;
            if (automatic === true) {
              attempted.delete(descriptor);
              var stillCandidate = candidate() === descriptor;
              attempted.add(descriptor);
              if (!stillCandidate) return null;
            }
            var view = viewport(), oldRect = block.getBoundingClientRect(), gridHeight = groups.getBoundingClientRect().height;
            var stable = Array.prototype.slice.call(host.querySelectorAll(".photo-timeline__card")).find(function (card) {
              var rect = card.getBoundingClientRect(); return rect.bottom > view.top && rect.top < view.bottom;
            });
            var stableTop = stable && stable.getBoundingClientRect().top;
            var targetBottom = oldRect.top;
            for (var partIndex = 0; partIndex <= block.parts.indexOf(descriptor); partIndex += 1) targetBottom += block.parts[partIndex].height;
            var beforeScroll = scrollPosition();
            var page = renderPage(body, descriptor.number, null, descriptor);
            var index = block.parts.indexOf(descriptor), before = block.parts.slice(0, index), after = block.parts.slice(index + 1);
            restorePageBlock(page, block, before, after);
            state.pages.push(page); state.active.push(page); state.detailCache.push(page);
            trimPages(page);
            if (automatic) {
              var heightDelta = groups.getBoundingClientRect().height - gridHeight;
              window.requestAnimationFrame(function () {
                if (state.disposed || generation !== state.generation || restoreEpoch !== state.returnEpoch || scrollPosition() !== beforeScroll) return;
                var delta = stable && stable.isConnected !== false ? stable.getBoundingClientRect().top - stableTop :
                  (targetBottom <= view.top ? heightDelta : 0);
                if (Math.abs(delta) > 1) scrollByAmount(delta);
              });
            }
            if (window.PhotoFavorites) window.PhotoFavorites.mount(host);
            var found = page.section.querySelector('.photo-timeline__item[data-asset-id="' + id + '"]');
            return positionCard(found && (found.firstElementChild || found));
          }).catch(function (error) {
            if (generation === state.generation && restoreEpoch === state.returnEpoch && error.name !== "AbortError") {
              if (error.status === 409 || error.code === "CATALOG_FILTER_REVISION_STALE") {
                state.stalePaused = true; state.hasMore = false; next.hidden = true; retry.hidden = false;
                state.staleAnchor = anchor; retry.textContent = "重新定位时间轴";
              }
              if (automatic) { descriptor.restoreFailed = true; local.failed = true; coalesceSpacers(); }
              setMessage("恢复照片失败：" + error.message, true);
            }
            return null;
          }).finally(function () { if (state.localRecovery === local) state.localRecovery = null; if (automatic && !local.failed) scheduleCheck(); });
          if (automatic) return local.promise;
          var recovery = { promise: local.promise, generation: generation, epoch: restoreEpoch, id: id }; viewerRecovery = recovery;
          recovery.promise.finally(function () { if (viewerRecovery === recovery) viewerRecovery = null; });
          return local.promise;
        }
        if (automatic) return Promise.resolve(null);
        if (position && position.id === id && position.forward && anchor && !state.stalePaused &&
            position.generation === state.generation && String(position.revision) === String(state.assetsRevision)) {
          var bridgeGeneration = state.generation;
          var bridge = { promise: null, generation: bridgeGeneration, epoch: restoreEpoch, id: id };
          viewerRecovery = bridge;
          bridge.promise = (async function () {
            if (state.busy && state.pagingPromise) await state.pagingPromise;
            for (var count = 0; count < ANCHOR_PAGES; count += 1) {
              if (state.disposed || bridgeGeneration !== state.generation || restoreEpoch !== state.returnEpoch || state.stalePaused) return null;
              var existing = host.querySelector('.photo-timeline__item[data-asset-id="' + id + '"]');
              if (existing) return positionCard(existing.firstElementChild || existing);
              if (!state.hasMore || state.busy) break;
              var loaded = await fetchNext();
              if (!loaded) return null;
            }
            if (!state.disposed && bridgeGeneration === state.generation && restoreEpoch === state.returnEpoch) {
              var target = host.querySelector('.photo-timeline__item[data-asset-id="' + id + '"]');
              if (target) return positionCard(target.firstElementChild || target);
              setMessage("已保留原有时间轴，暂时无法定位到最后浏览的照片。", true);
            }
            return null;
          })().finally(function () { if (viewerRecovery === bridge) viewerRecovery = null; });
          return bridge.promise;
        }
        state.restoredAssetId = id;
        var recovery = { promise: null, generation: 0, id: id, epoch: 0 };
        var recoverySession = state.returnSession;
        recovery.promise = reset(anchor, null, true); recovery.generation = state.generation; recovery.epoch = state.returnEpoch; recovery.session = recoverySession; viewerRecovery = recovery;
        if (recoverySession && recoverySession === state.returnSession) recoverySession.generation = state.generation;
        recovery.promise.finally(function () { if (viewerRecovery === recovery) viewerRecovery = null; });
        return recovery.promise;
      },
      suspend: function () {
        if (state.disposed || state.suspended) return;
        leaveIssues();
        cancelAlbumTags(); if (albumTags) albumTags.open = false;
        state.suspended = true; state.generation += 1; state.periodsGeneration += 1; state.returnEpoch += 1;
        if (state.returnPosition) state.returnPosition.generation = state.generation;
        if (state.periodsController) state.periodsController.abort();
        if (navigationRangeController) navigationRangeController.abort();
        if (navigation) navigation.update(null);
        state.periodsController = null;
        if (state.localRecovery && state.localRecovery.controller) state.localRecovery.controller.abort();
        if (state.request && state.request.controller) state.request.controller.abort();
        state.localRecovery = null; state.request = null; state.pagingPromise = null; state.busy = false; next.disabled = false;
        viewerRecovery = null; cancelCoarseContinuation(); detachListeners();
      },
      resume: function (deferLoad) {
        if (state.disposed || !state.suspended) return;
        state.suspended = false; continuationAllowed = true; attempted.clear(); coarseAttempts = 0;
        lastScroll = scrollPosition(); attachListeners();
        if (tagFilterBlocked()) return;
        if (!deferLoad && state.initialPending) reset(new URLSearchParams(state.lastOpenParams).get("anchor"), state.lastOpenParams);
        if (!deferLoad && state.periodsPending) loadPeriodsWithYear();
        if (!deferLoad && !state.initialPending && navigation && state.assetsRevision !== null) {
          var resumeGeneration = state.generation, resumeParams = scopeParams();
          resumeParams.delete("seek_year"); resumeParams.delete("seek_month"); resumeParams.set("navigation_range", "true");
          if (positionEnabled) resumeParams.set("position_summary", "true");
          var resumeController = new AbortController(); navigationRangeController = resumeController;
          var resumeRequest = pageRequest(resumeParams, resumeController.signal);
          Promise.resolve(resumeRequest).then(function (range) {
            if (!state.disposed && !state.suspended && resumeGeneration === state.generation && !resumeController.signal.aborted &&
                String(responseRevision(range)) === String(state.assetsRevision) && sameReadVersion(range)) { positionRange = range.position_months ? range : null; navigation.update(range); onScroll(); }
          }).catch(function () {}).finally(function () { if (navigationRangeController === resumeController) navigationRangeController = null; });
        }
        scheduleCheck(); if (!deferLoad) maybeFetchVisibleSentinel();
      },
      dispose: function () {
        if (state.disposed) return;
        if (issuesTimer !== null) clearTimeout(issuesTimer);
        if (issuesController) issuesController.abort();
        cancelAlbumTags(); if (albumTagSwitchObserver) albumTagSwitchObserver.disconnect();
        if (albumTags && window.removeEventListener) window.removeEventListener("photo-tags-changed", onAlbumTagsChanged);
        state.disposed = true; state.periodsGeneration += 1; state.generation += 1;
        if (state.periodsController) state.periodsController.abort();
        if (navigationRangeController) navigationRangeController.abort();
        if (navigation) navigation.dispose();
        state.periodsController = null;
        if (state.localRecovery && state.localRecovery.controller) state.localRecovery.controller.abort();
        if (state.request && state.request.controller) state.request.controller.abort();
        cancelCoarseContinuation(); detachListeners();
        if (gridObserver) gridObserver.disconnect();
        state.pages = []; state.active = []; state.detailCache = []; state.anchorCache = [];
        host.replaceChildren(); host.classList.remove("photo-timeline");
      },
      returnStamp: function () { return {generation:state.generation, returnEpoch:state.returnEpoch, viewerSessionEpoch:state.viewerSessionEpoch}; },
      get catalogFilterRevision() { return state.assetsRevision; },
      snapshot: function () { var visible = visibleAnchor(); return { generation: state.generation, returnEpoch:state.returnEpoch, suspended: state.suspended, inFlight: state.busy ? 1 : 0,
        timeBasis: state.basis, groupBy: state.group, bucket: state.bucket, year: state.year, month: state.month,
        catalogFilterRevision: state.assetsRevision, readVersion: state.assetsReadVersion,
        assetTop: visible && visible.top, issuesMode: state.issuesMode,
        albumTag: albumTag && Object.assign({}, albumTag),
        scope: Object.assign({}, state.scope),
        anchor: visible && visible.anchor || null, assetId: visible && visible.assetId || null,
        activePages: state.active.length, detailPages: state.detailCache.length,
        anchorPages: state.anchorCache.length, loadedPages: state.pageNumber }; },
    };
    return timelineApi;
  }

  function recheckReturn(owner, assetId, result, stillCurrent) {
    if (!owner || typeof root.setTimeout !== "function" || typeof root.clearTimeout !== "function" ||
        typeof root.addEventListener !== "function" || typeof root.removeEventListener !== "function") return;
    var cancelled = false, timer = null, events = ["wheel", "touchstart", "pointerdown", "keydown"];
    var initialStamp = owner.returnStamp ? owner.returnStamp() : null;
    var sessionEpoch = initialStamp ? initialStamp.viewerSessionEpoch : null;
    function cancel() {
      if (cancelled) return;
      cancelled = true; if (timer !== null) root.clearTimeout(timer);
      events.forEach(function (name) { root.removeEventListener(name, cancel, true); });
    }
    events.forEach(function (name) { root.addEventListener(name, cancel, {capture:true, passive:true}); });
    timer = root.setTimeout(cancel, 5000);
    Promise.resolve(result).then(function (restored) {
      if (cancelled || !restored) { cancel(); return; }
      root.clearTimeout(timer);
      var snapshot = owner.returnStamp ? owner.returnStamp() : owner.snapshot ? owner.snapshot() : null;
      if (initialStamp && snapshot && snapshot.viewerSessionEpoch !== sessionEpoch) { cancel(); return; }
      var generation = snapshot ? snapshot.generation : null, epoch = snapshot ? snapshot.returnEpoch : null;
      if (!initialStamp) sessionEpoch = snapshot ? snapshot.viewerSessionEpoch : null;
      var initialRect = restored.getBoundingClientRect ? restored.getBoundingClientRect() : null;
      var initialTop = initialRect && initialRect.top, initialWidth = root.innerWidth, initialHeight = root.innerHeight;
      timer = root.setTimeout(function () {
        var currentSnapshot = owner.returnStamp ? owner.returnStamp() : owner.snapshot ? owner.snapshot() : null;
        if (cancelled || !stillCurrent() || (generation !== null && currentSnapshot &&
            (currentSnapshot.generation !== generation || currentSnapshot.returnEpoch !== epoch || currentSnapshot.viewerSessionEpoch !== sessionEpoch))) { cancel(); return; }
        var card = owner.viewerFocusTarget && owner.viewerFocusTarget(assetId);
        var rect = card && card.getBoundingClientRect ? card.getBoundingClientRect() : null;
        if (rect && Number.isFinite(initialTop) && initialWidth === root.innerWidth && initialHeight === root.innerHeight &&
            typeof root.scrollBy === "function" && Math.abs(rect.top - initialTop) > 1)
          root.scrollBy(0, rect.top - initialTop);
        else if (rect && (rect.bottom <= 0 || rect.top >= root.innerHeight) && typeof card.scrollIntoView === "function")
          card.scrollIntoView({block:"center", inline:"nearest"});
        cancel();
      }, 120);
    }, cancel);
  }

  root.PhotoTimeline = { mount: create, locationLabel: locationLabel, locationNode: locationNode, appendPlace: appendPlace, filenameLabel: filenameLabel, recheckReturn: recheckReturn, PAGE_SIZE: PAGE_SIZE,
    limits: { activePages: ACTIVE_PAGES, detailPages: DETAIL_PAGES, anchorPages: ANCHOR_PAGES } };
})(window);
