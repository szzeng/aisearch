/* Local front end for the read-only photo-search API.
 *
 * Ground rules this file keeps (P1-05):
 *  - every piece of data comes from the session-protected /api/v1 endpoints;
 *  - the CSRF token is read from the ps_csrf cookie and sent in X-CSRF-Token only;
 *    it is never stored, never logged and never put in a URL;
 *  - only source display names and source-relative paths are rendered; an absolute
 *    local path appears only in the input box the user typed it into;
 *  - nothing is loaded from the network except this same origin;
 *  - a failed thumbnail shows its structured code instead of a broken image.
 */
(function () {
  "use strict";

  var photoReturnCheckSeq = 0;
  function recheckPhotoReturn(owner, assetId, result, stillCurrent) {
    var cancelled = false, timer = null;
    var events = ["wheel", "touchstart", "pointerdown", "keydown"];
    function cancel() {
      if (cancelled) return;
      cancelled = true;
      if (timer !== null) window.clearTimeout(timer);
      events.forEach(function (name) { window.removeEventListener(name, cancel, true); });
    }
    events.forEach(function (name) { window.addEventListener(name, cancel, {capture:true, passive:true}); });
    timer = window.setTimeout(cancel, 5000);
    Promise.resolve(result).then(function (restored) {
      if (cancelled || !restored) { cancel(); return; }
      window.clearTimeout(timer);
      timer = window.setTimeout(function () {
        if (cancelled || !stillCurrent()) { cancel(); return; }
        var card = owner.viewerFocusTarget && owner.viewerFocusTarget(assetId);
        var rect = card && card.getBoundingClientRect ? card.getBoundingClientRect() : null;
        var outside = Boolean(rect && (rect.bottom <= 0 || rect.top >= window.innerHeight));
        if (outside && typeof card.scrollIntoView === "function") card.scrollIntoView({block:"center", inline:"nearest"});
        cancel();
      }, 120);
    }, cancel);
    return function () { return !cancelled; };
  }

  var API = "/api/v1";
  var SEARCH_RETURN_SOURCE_KEY = "aisearch.search-return-source.v1";
  var BROWSE_RETURN_KEY = "aisearch.home-browse-return.v1";
  var RANDOM_BROWSE_KEY = "aisearch.home-random-browse.v1";
  var PAGE_SIZE = 50;
  var POLL_INTERVAL_MS = 700;
  var TERMINAL_JOB_STATES = {
    SUCCEEDED: true,
    FAILED: true,
    BLOCKED: true,
    CANCELLED: true,
  };
  var MEDIA_STATE_TEXT = {
    ready: "已生成",
    pending: "待生成",
    source_missing: "原文件不可用",
    failed: "生成失败",
    unsupported: "格式暂不支持",
  };
  var SOURCE_STATUS_TEXT = {
    ONLINE: "在线",
    OFFLINE: "离线",
  };
  var TIME_SOURCE_TEXT = {
    EXIF_ORIGINAL: "EXIF 原始时间",
    EXIF_DIGITIZED: "EXIF 数字化时间",
    EXIF_ROOT: "EXIF 根时间（文件时间）",
    FILE_MTIME: "文件修改时间",
  };
  var SESSION_HINT = "请使用启动器打印的一次性链接建立会话。";
  //: A drive-absolute or UNC spelling inside server-side text is never rendered.
  var PATH_LIKE = /(?:[A-Za-z]:[\\/])|(?:\\\\[^\s'"])/;
  var PATH_NOTE = "错误详情包含本机路径，已省略。";

  var state = {
    sessionMissing: false,
    sources: [],
    sourcesLoaded: false,
    sourcesLoading: false,
    sourcesLoadFailed: false,
    sourceDetails: {},
    sourceBuildProgress: {},
    sourceBuildStatusBatch: null,
    sourceBuildStatusError: null,
    buildStatusCheckRequested: false,
    buildContinueSourceIds: [],
    globalClassification: null,
    sourceClassifications: {},
    buildContinueSubmitting: false,
    sourceStatisticsSnapshots: {},
    sourceStatisticsRestoreSeq: 0,
    sourceStatisticsStaleEpoch: 0,
    sourceBuildRevision: 0,
    sourceStatisticsBatch: null,
    sourceStatisticsBatchId: null,
    sourceStatisticsBatchError: null,
    sourceStatisticsRestoreReady: false,
    sourceStatisticsRetryTimer: null,
    sourceStatisticsRetries: {},
    sourceStatisticsErrors: {},
    sourceStatisticsController: null,
    sourceStatisticsStartPending: 0,
    sourceStatisticsStatusKnown: false,
    sourceStatisticsActive: false,
    sourceDetailRequests: {},
    sourceDetailFailures: {},
    sourceDetailQueue: [],
    sourceDetailActive: null,
    sourceDetailGeneration: 0,
    sourceDetailRefreshId: null,
    sourcePathsById: {},
    sourcePathsLoaded: false,
    sourcePathsError: false,
    sourcePathsPromise: null,
    sourceAdvancedOpen: {},
    sourcesRequestVersion: 0,
    detailPreviewFit: null,
    browse: {
      scope: "all",
      favoritesRevision: null, favoritesWindow: null, favoritesViewerTile: null,
      favoritesOrder: "recent",
      sourceId: "",
      folder: {path:"", recursive:false, cursor:null, generation:0},
      captureFrom: "",
      captureTo: "",
      advanced: {},
      dateDraftDirty: false,
      //: The condition fingerprint this page-load is bound to; a changed control must not
      //: continue an old cursor (the server would refuse it, and the page would look broken).
      binding: null,
      cursor: null,
      hasMore: false,
      loading: false,
      loaded: false,
      count: 0,
      recycledCount: 0,
      pager: null,
      //: Per-asset taken-time projections, fetched lazily for the visible tiles.
      requestVersion: 0,
      returnScrollY: 0,
      returnAssetId: "",
      returnAssetTop: null,
      returnContext: null,
      returnPending: false,
      returnTargetCount: 0,
      returnTruncated: false,
      // The shared date timeline is primary; keep list mode as a recovery path.
      mode: "timeline",
      timelineMount: null,
      timelineScope: "",
      timelineReturnAnchor: "",
      random: { sourceId: "", batchIds: [], recentIds: [], batchSize: 300, loadedPages: 0,
        hasMore: false, loading: false, requestVersion: 0, nextInFlight: false,
        pendingBatch: null, assets: [], skippedCount: 0, scrollY: 0, statusError: "" },
    },
    photoCollections: { cursor: null, hasMore: false, revision: null, requestVersion: 0,
      collectionId: null, collection: null, memberCursor: null, memberHasMore: false,
      timelineMount: null, timelineScope: null, detailMode: "list", windowMount: null, windowViewerTile: null },
    memories: { cards: null, cursor: null, hasMore: false, requestVersion: 0, preview: null, previewTarget: null, previewRequestVersion: 0,
      scrollY: 0, loading: false, revision: null, today: null,
      section: "day", status: "IDLE", error: "", renderedSection: null, renderedRevision: null },
    photoCollectionKind: "ordinary",
    photoSmart: { cursor: null, hasMore: false, requestVersion: 0, viewEpoch: 0, entryEpoch: 0, smartId: null,
      collection: null, rule: null, assetCursor: null, assetHasMore: false,
      exclusionCursor: null, exclusionHasMore: false, view: "results", order: "rank",
      pageInFlight: false, pageRequestVersion: 0, pendingReload: false, pageNeedsReload: false, mutationInFlight: false, autoRefreshKeys: Object.create(null),
      pager: null, windowMount: null, windowViewerTile: null,
      refreshTimer: null, refreshRequest: null, refreshObserverKey: null },
    detailRouteActive: false,
    detailRouteTransition: false,
    detailAssetId: null,
    detailReturnIntent: null,
    detailReturnWarning: false,
    pollTimer: null,
    pollGeneration: 0,
    scanStartGeneration: 0,
    scanAcceptedGeneration: 0,
    pollController: null,
    //: P4-02Y: the polling timer of the one-click library refresh (one at a time).
    refreshTimer: null,
    refreshPollInFlight: false,
    refreshStatusRevision: 0,
    refreshRenderKey: null,
    refreshPollImmediate: false,
    // One active run; other source builds can wait in its queue.
    refreshRunning: false,
    refreshStatus: {},
    thumbnailUrls: null,
    detailUrls: null,
    observer: null,
    storageBackupLoaded: false,
    storageOverviewCatalog: null,
    storageOverviewScan: null,
    storageQuickDetails: "",
    storageDeepDetails: "",
      libraryRetention: { cursor: 0, overview: null, items: [] },
      libraryRetentionRunId: null,
  };

  var els = {};

  // ------------------------------------------------------------------ utilities
  function cookieValue(name) {
    var parts = String(document.cookie || "").split(";");
    for (var index = 0; index < parts.length; index += 1) {
      var piece = parts[index].trim();
      if (piece.indexOf(name + "=") === 0) {
        return decodeURIComponent(piece.slice(name.length + 1));
      }
    }
    return "";
  }

  function text(node, value) {
    node.textContent = value === null || value === undefined ? "" : String(value);
    return node;
  }

  function semanticStateValue(value) {
    var label = String(value == null ? "" : value);
    var holder = element("span", "semantic-state-value");
    if (label.charAt(0) !== "✓") return text(holder, label);
    var icon = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    icon.setAttribute("viewBox", "0 0 24 24"); icon.setAttribute("aria-hidden", "true"); icon.setAttribute("focusable", "false"); icon.setAttribute("class", "semantic-state-icon");
    var use = document.createElementNS("http://www.w3.org/2000/svg", "use"); use.setAttribute("href", "/web/assets/icons/sprite.svg#check"); icon.appendChild(use);
    holder.append(icon, element("span", null, label.slice(1).trimStart()));
    return holder;
  }

  function element(tag, className, value) {
    var node = document.createElement(tag);
    if (className) {
      node.className = className;
    }
    if (value !== undefined) {
      text(node, value);
    }
    return node;
  }

  function formatMoment(milliseconds) {
    var value = Number(milliseconds);
    if (!isFinite(value) || value <= 0) {
      return "未知";
    }
    var moment = new Date(value);
    if (isNaN(moment.getTime())) {
      return "未知";
    }
    return moment.toLocaleString("zh-CN", { hour12: false });
  }

  function formatBytes(value) {
    var size = Number(value);
    if (!isFinite(size) || size < 0) {
      return "未知";
    }
    var units = ["B", "KiB", "MiB", "GiB"];
    var index = 0;
    while (size >= 1024 && index < units.length - 1) {
      size = size / 1024;
      index += 1;
    }
    return (index === 0 ? size : size.toFixed(1)) + " " + units[index];
  }

  function describe(failure) {
    var base = "[" + failure.code + "] " + failure.message;
    return failure.request_id ? base + "（请求编号 " + failure.request_id + "）" : base;
  }

  // The failure records of the media pipeline can embed a path in a repr-escaped form
  // that the server-side redactor does not recognise (see the P1-05 report, §8). The page
  // never renders a local absolute path, so such a message is replaced by a short note
  // instead of being trusted; the structured ``code`` is shown either way.
  function safeText(value) {
    if (value === null || value === undefined) {
      return "";
    }
    return PATH_LIKE.test(String(value)) ? PATH_NOTE : String(value);
  }

  function showNotice(message) {
    text(els.notice, message);
    els.notice.hidden = false;
  }

  function clearNotice() {
    els.notice.hidden = true;
    text(els.notice, "");
  }

  function showCollectionFailure(failure, target) {
    var message = describe(failure);
    if (target) setStatus(target, message, "error");
    else showNotice(message);
  }

  function noteSessionMissing() {
    if (state.sessionMissing) {
      return;
    }
    state.sessionMissing = true;
    showNotice(SESSION_HINT + "本页面不会自动重试；请重新打开启动器给出的链接。");
  }

  function setStatus(node, message, kind) {
    if (node === els.refreshStatus) state.refreshRenderKey = null;
    node.className = "state-block" + (kind ? " " + kind : "");
    text(node, message);
    node.hidden = !message;
  }

  function failureFrom(response, payload) {
    var body = payload && typeof payload === "object" ? payload : {};
    return {
      status: response.status,
      code: body.code || "HTTP_" + response.status,
      message: body.message || "请求未成功",
      request_id: body.request_id || "",
      details: body.details,
    };
  }

  function request(path, options) {
    var settings = options || {};
    var method = String(settings.method || "GET").toUpperCase();
    var headers = {};
    if (settings.body !== undefined) {
      headers["Content-Type"] = "application/json";
    }
    if (method !== "GET" && method !== "HEAD") {
      var csrf = cookieValue("ps_csrf");
      if (csrf) {
        headers["X-CSRF-Token"] = csrf;
      }
    }
    var init = {
      method: method,
      headers: headers,
      credentials: "same-origin",
      cache: "no-store",
    };
    if (settings.signal) init.signal = settings.signal;
    if (settings.body !== undefined) {
      init.body = JSON.stringify(settings.body);
    }
    return fetch(API + path, init).then(function (response) {
      var status = response.status;
      var contentType = response.headers.get("Content-Type") || "";
      if (status === 204 || contentType.indexOf("application/json") < 0) {
        if (response.ok) {
          return { status: status, body: null };
        }
        var plain = {
          status: status,
          code: "HTTP_" + status,
          message: "请求未成功",
          request_id: "",
        };
        if (status === 401) {
          noteSessionMissing();
        }
        throw plain;
      }
      return response
        .json()
        .catch(function () {
          return null;
        })
        .then(function (payload) {
          if (response.ok) {
            return { status: status, body: payload };
          }
          var failure = failureFrom(response, payload);
          if (status === 401) {
            noteSessionMissing();
          }
          throw failure;
        });
    });
  }

  function releaseObjectUrls() {
    if (state.thumbnailUrls) state.thumbnailUrls.releaseAll();
  }

  function objectUrlStore(detail) {
    var key = detail ? "detailUrls" : "thumbnailUrls";
    if (!state[key]) state[key] = window.PhotoScrollPager.createObjectUrlStore();
    return state[key];
  }

  // --------------------------------------------------------------------- images
  function fetchArtifact(path, owner, detail) {
    var store = objectUrlStore(detail), token = store.token();
    // Revalidate responses: the default availability header is a live fact, while
    // explicit ordinary-browse requests omit it when the source was not checked.
    return fetch(API + path, { credentials: "same-origin", cache: "no-cache" }).then(function (
      response
    ) {
      var available = response.headers.get("X-Original-Available");
      if (response.ok) {
        return response.blob().then(function (blob) {
          var url = store.create(owner, token, blob);
          if (!url) return { cancelled: true };
          return { ok: true, url: url, originalAvailable: available, displayKind: response.headers.get("X-Photo-Display") };
        });
      }
      return response
        .json()
        .catch(function () {
          return null;
        })
        .then(function (payload) {
          if (!store.alive(owner, token)) return { cancelled: true };
          return {
            ok: false,
            status: response.status,
            originalAvailable: available,
            code: (payload && payload.code) || "HTTP_" + response.status,
            message: (payload && payload.message) || "产物不可用",
            request_id: (payload && payload.request_id) || "",
          };
        });
    });
  }

  function clearFrame(frame) {
    while (frame.firstChild) {
      frame.removeChild(frame.firstChild);
    }
  }

  function noteInFrame(frame, className, message) {
    var note = element("p", className || "tile-note", message);
    frame.appendChild(note);
    return note;
  }

  function relativeLabel(asset) {
    if (asset && asset.current_location && asset.current_location.relative_path) {
      return asset.current_location.relative_path;
    }
    return "位置不可用";
  }

  function availabilityBadge(frame, originalAvailable) {
    var missing = originalAvailable === "false" || frame.dataset.originalMissing === "true";
    if (!missing) {
      return;
    }
    addBadge(frame, "badge badge-original-missing", "原文件离线");
  }

  function paintThumbnail(frame) {
    if (frame.dataset.state) {
      return;
    }
    frame.dataset.state = "loading";
    var assetId = frame.dataset.assetId;
    var label = frame.dataset.relativeLabel || "资产 #" + assetId;
    noteInFrame(frame, "tile-note", "缩略图加载中…");
    fetchArtifact("/assets/" + assetId + "/thumbnail?verify_original=0", frame, false)
      .then(function (result) {
        if (result.cancelled) return;
        clearFrame(frame);
        frame.dataset.state = result.ok ? "ready" : "failed";
        if (result.ok) {
          var image = document.createElement("img");
          image.alt = "缩略图：" + label;
          image.loading = "lazy";
          image.decoding = "async";
          image.addEventListener("error", function () {
            objectUrlStore(false).release(frame);
            clearFrame(frame);
            frame.dataset.state = "failed";
            frame.dataset.thumbnailError = "IMAGE_UNREADABLE";
            noteInFrame(frame, "tile-note", "缩略图不可用");
          });
          image.src = result.url;
          frame.appendChild(image);
          availabilityBadge(frame, result.originalAvailable);
          return false;
        }
        frame.dataset.thumbnailError = result.code || "";
        frame.dataset.thumbnailRequestId = result.request_id || "";
        noteInFrame(frame, "tile-note", "缩略图不可用");
      })
      .catch(function () {
        if (frame.isConnected === false) return;
        clearFrame(frame);
        frame.dataset.state = "failed";
        frame.dataset.thumbnailError = "NETWORK_ERROR";
        noteInFrame(frame, "tile-note", "缩略图不可用");
      });
  }

  function addBadge(frame, className, label) {
    var badges = frame.querySelector(".badges");
    if (!badges) {
      badges = element("div", "badges");
      frame.appendChild(badges);
    }
    badges.appendChild(element("span", className, label));
  }

  function observeThumbnail(frame) {
    if (!state.observer) {
      paintThumbnail(frame);
      return;
    }
    state.observer.observe(frame);
  }

  function buildObserver() {
    if (typeof IntersectionObserver !== "function") {
      return null;
    }
    return new IntersectionObserver(
      function (entries) {
        entries.forEach(function (entry) {
          if (!entry.isIntersecting) {
            return;
          }
          var frame = entry.target;
          state.observer.unobserve(frame);
          paintThumbnail(frame);
        });
      },
      { rootMargin: "200px" }
    );
  }

  // -------------------------------------------------------------------- sources
  function syncBrowseDateControls() {
    var from = state.browse.captureFrom, to = state.browse.captureTo;
    els.browseCaptureFrom.value = /^\d{4}-\d{2}-\d{2}T00:00:00(?:\.000)?$/.test(from) ? from.slice(0, 10) : "";
    els.browseCaptureTo.value = "";
    if (/^\d{4}-\d{2}-\d{2}T00:00:00(?:\.000)?$/.test(to)) {
      var endDay = new Date(to.slice(0, 10) + "T00:00:00Z");
      if (Number.isFinite(endDay.getTime()) && endDay.toISOString().slice(0, 10) === to.slice(0, 10)) {
        endDay.setUTCDate(endDay.getUTCDate() - 1); els.browseCaptureTo.value = endDay.toISOString().slice(0, 10);
      }
    }
  }

  function loadSources() {
    state.sourcesRequestVersion += 1;
    var requestVersion = state.sourcesRequestVersion;
    // A new source list can reuse an ID for a different root. Requests and
    // pathless session snapshots cannot be carried across that boundary.
    state.sourcesLoading = true;
    state.sourceBuildRevision += 1;
    if (state.sourceStatisticsController) state.sourceStatisticsController.abort();
    state.sourceBuildProgress = {};
    state.sourceClassifications = {};
    state.globalClassification = null;
    updateGlobalRefreshActions();
    invalidateSourceDetails(new Set([...Object.keys(state.sourceDetails), ...Object.keys(state.sourceDetailRequests)]));
    state.sourcePathsLoaded = false;
    state.sourceStatisticsRestoreReady = false;
    setStatus(els.sourcesStatus, "正在读取照片来源…");
    return request("/sources/summary")
      .then(function (result) {
        if (requestVersion !== state.sourcesRequestVersion) {
          return;
        }
        state.sourcesLoading = false;
        state.globalClassification = (result.body && result.body.classification) || null;
        state.sourceClassifications = (result.body && result.body.source_classifications) || {};
        var sources = (result.body && result.body.sources) || [];
        reconcileSourceDetails(sources);
        state.sources = sources;
        state.sourcesLoaded = true;
        state.sourcesLoadFailed = false;
        updateFirstUseGuide();
        updateGlobalRefreshActions();
        if (
          state.browse.sourceId &&
          !state.sources.some(function (source) {
            return String(source.source_id) === String(state.browse.sourceId);
          })
        ) {
          if (state.browse.contextIntent) {
            state.browse.folder.path = ""; state.browse.folder.cursor = null;
            if (state.browse.timelineMount) state.browse.timelineMount.suspend();
            if (els.browseTimeline) els.browseTimeline.hidden = true;
            if (state.browse.mode === "folder") renderFolders(false);
          } else state.browse.sourceId = "";
          state.browse.loaded = false;
          if (!els.views.browse.hidden) {
            loadBrowse(true);
          }
        }
        renderSources();
        restoreSourceStatistics(requestVersion);
        renderSourceOptions();
        if (state.currentView === "browse" && state.browse.mode === "folder" && !state.browse.sourceId) renderFolders(false);
        updateSearchScopeAction();
        if (!els.views.sources.hidden && !sourcePathsCoverSources()) loadSourcePaths(true);
        if (state.browse.timelineEmptyParams) showTimelineEmptyMessage(state.browse.timelineEmptyParams);
        els.browseSource.value = state.browse.sourceId;
        if (!state.browse.dateDraftDirty) syncBrowseDateControls();
        setStatus(els.sourcesStatus, "已登记 " + state.sources.length + " 个照片来源。");
      })
      .catch(function (failure) {
        if (requestVersion !== state.sourcesRequestVersion) {
          return;
        }
        state.sourcesLoading = false;
        state.sourceStatisticsRestoreReady = true;
        setStatus(els.sourcesStatus, "读取来源失败：" + describe(failure) + "。请点“检查建库状态”重试。", "error");
        state.sourcesLoaded = true;
        state.sourcesLoadFailed = true;
        if (!els.views.sources.hidden) renderSources();
        if (state.currentView === "browse" && state.browse.mode === "folder" && !state.browse.sourceId) renderFolders(false);
        updateFirstUseGuide();
        if (state.browse.timelineEmptyParams) showTimelineEmptyMessage(state.browse.timelineEmptyParams);
        updateGlobalRefreshActions();
      });
  }

  function sourcePathsCoverSources() {
    return state.sourcePathsLoaded && state.sources.every(function (source) {
      return Object.prototype.hasOwnProperty.call(state.sourcePathsById, String(source.source_id));
    });
  }

  function loadSourcePaths(force) {
    if (!force && sourcePathsCoverSources()) return Promise.resolve();
    if (state.sourcePathsPromise) return state.sourcePathsPromise;
    var requestVersion = state.sourcesRequestVersion;
    state.sourcePathsLoaded = false;
    state.sourcePathsError = false;
    state.sourcePathsPromise = request("/sources/paths")
      .then(function (result) {
        if (requestVersion !== state.sourcesRequestVersion) return;
        var paths = (result.body && result.body.sources) || [];
        state.sourcePathsById = paths.reduce(function (byId, source) {
          byId[String(source.source_id)] = String(source.root_path || "");
          return byId;
        }, {});
        state.sourcePathsLoaded = true;
        Object.entries(state.sourceStatisticsSnapshots).forEach(function (pair) {
          if (pair[1].sourceVersion === requestVersion) pair[1].identityPath = state.sourcePathsById[pair[0]] || null;
        });
        if (state.sourcesLoaded) renderSources();
      })
      .catch(function (failure) {
        if (requestVersion !== state.sourcesRequestVersion) return;
        state.sourcePathsError = true;
        if (state.sourcesLoaded) renderSources();
        if (!els.views.sources.hidden) {
          setStatus(els.sourcesStatus, "读取来源路径失败：" + describe(failure), "error");
        }
      })
      .then(function () {
        state.sourcePathsPromise = null;
        // A source may have been added while this request was in flight. Its
        // summary refresh coalesced with us, so fetch the current paths now.
        if (requestVersion !== state.sourcesRequestVersion && !els.views.sources.hidden) {
          return loadSourcePaths(false);
        }
      });
    return state.sourcePathsPromise;
  }

  function restoreSourceStatistics(requestVersion) {
    var restoreSeq = ++state.sourceStatisticsRestoreSeq;
    var epoch = state.sourceStatisticsStaleEpoch;
    var previous = state.sourceStatisticsSnapshots;
    request("/source-statistics").then(function (result) {
      if (requestVersion !== state.sourcesRequestVersion || restoreSeq !== state.sourceStatisticsRestoreSeq) return;
      var next = {};
      ((result.body && result.body.snapshots) || []).forEach(function (item) {
        var detail = item.detail || {}, id = String(item.source_id);
        if (!state.sources.some(function (source) { return String(source.source_id) === id; })) return;
        next[id] = {counts: detail.counts || {}, detail_rows: statisticsRows(detail),
          fetched_at: item.fetched_at, stale: Boolean(item.stale), model_changed: Boolean(item.model_changed),
          sourceVersion: requestVersion, identityPath: state.sourcePathsLoaded ? state.sourcePathsById[id] : null};
      });
      if (epoch !== state.sourceStatisticsStaleEpoch) Object.values(next).forEach(function (item) { item.stale = true; });
      state.sourceStatisticsSnapshots = next;
      state.sourceStatisticsRestoreReady = true;
      state.sourceStatisticsBatchError = null;
      if (!els.views.sources.hidden) renderSources();
      maybeRefreshSourceStatistics();
    }).catch(function (failure) {
      if (requestVersion !== state.sourcesRequestVersion || restoreSeq !== state.sourceStatisticsRestoreSeq) return;
      state.sourceStatisticsBatchError = "历史统计读取失败：" + safeText(describe(failure));
      if (els.views.sources.hidden) {
        state.sourceStatisticsSnapshots = {};
        state.sourceStatisticsRestoreReady = true;
        return;
      }
      loadSourcePaths(false).then(function () {
        if (requestVersion !== state.sourcesRequestVersion || restoreSeq !== state.sourceStatisticsRestoreSeq) return;
        var next = {};
        state.sources.forEach(function (source) {
          var id = String(source.source_id), item = previous[id];
          if (item && item.identityPath && state.sourcePathsLoaded && item.identityPath === state.sourcePathsById[id]) {
            next[id] = Object.assign({}, item, {stale: true, sourceVersion: requestVersion});
          }
        });
        state.sourceStatisticsSnapshots = next;
        state.sourceStatisticsRestoreReady = true;
        if (!els.views.sources.hidden) renderSources();
        maybeRefreshSourceStatistics();
      });
    });
  }

  function markSourceStatisticsStale() {
    state.sourceBuildProgress = {};
    state.sourceBuildRevision += 1;
    state.sourceStatisticsStaleEpoch += 1;
    Object.values(state.sourceStatisticsSnapshots).forEach(function (snapshot) { snapshot.stale = true; });
    if (state.sourceStatisticsRetryTimer !== null) clearTimeout(state.sourceStatisticsRetryTimer);
    state.sourceStatisticsRetryTimer = null;
    state.sourceStatisticsRetries = {};
    state.sourceStatisticsErrors = {};
    invalidateSourceDetails(new Set([...Object.keys(state.sourceDetails), ...Object.keys(state.sourceDetailRequests), ...Object.keys(state.sourceDetailFailures)]));
    if (state.sourcesLoaded && els.views && els.views.sources && !els.views.sources.hidden) renderSources();
  }

  function maybeRefreshSourceStatistics() {
    if (!state.sourcesLoaded || state.sourcesLoading || !state.sourceStatisticsRestoreReady || state.sourceStatisticsStartPending || state.sourceStatisticsActive || state.refreshRunning || state.sourceStatisticsBatch || state.sourceDetailActive || state.sourceStatisticsRetryTimer !== null || !els.views.sources || els.views.sources.hidden) return;
    var source = state.sources.find(function (item) {
      var id = String(item.source_id), snapshot = visibleSourceStatistics(id);
      return (!snapshot || snapshot.stale) && (state.sourceStatisticsRetries[id] || 0) < 3 && !state.sourceDetailRequests[id];
    });
    if (!source) return;
    var id = String(source.source_id), epoch = state.sourceStatisticsStaleEpoch, version = state.sourcesRequestVersion;
    state.sourceStatisticsBatchError = null;
    var controller = typeof window.AbortController === "function" ? new window.AbortController() : null;
    state.sourceStatisticsBatchId = id;
    state.sourceStatisticsController = controller;
    state.sourceStatisticsBatch = request("/source-statistics/" + encodeURIComponent(id), {method: "POST", body: {}, signal: controller && controller.signal})
      .then(function (result) {
        if (version !== state.sourcesRequestVersion || epoch !== state.sourceStatisticsStaleEpoch) return;
        var payload = result.body || {}, detail = payload.detail;
        if (!detail || !detail.counts || !detail.progress) throw new Error("统计结果不完整");
        state.sourceStatisticsRestoreSeq += 1;
        state.sourceStatisticsSnapshots[id] = {counts: detail.counts, detail_rows: statisticsRows(detail),
          fetched_at: payload.fetched_at || new Date().toISOString(), stale: !payload.saved, save_failed: !payload.saved,
          sourceVersion: version, identityPath: state.sourcePathsLoaded ? state.sourcePathsById[id] : null};
        state.sourceDetails[id] = detail;
        delete state.sourceDetailFailures[id];
        delete state.sourceStatisticsErrors[id];
        delete state.sourceStatisticsRetries[id];
        if (!payload.saved) {
          state.sourceStatisticsBatchError = "统计已读取，但持久化未完成";
          state.sourceStatisticsRetries[id] = 3;
        }
      }).catch(function (failure) {
        if (version !== state.sourcesRequestVersion || epoch !== state.sourceStatisticsStaleEpoch) return;
        var attempts = (state.sourceStatisticsRetries[id] || 0) + 1;
        state.sourceStatisticsRetries[id] = attempts;
        state.sourceStatisticsErrors[id] = "统计读取失败：" + safeText(describe(failure));
        state.sourceStatisticsBatchError = state.sourceStatisticsErrors[id];
        if (failure && Number(failure.status) >= 400 && Number(failure.status) < 500 && Number(failure.status) !== 429) attempts = state.sourceStatisticsRetries[id] = 3;
        if (attempts < 3 && !els.views.sources.hidden) {
          state.sourceStatisticsRetryTimer = setTimeout(function () {
            state.sourceStatisticsRetryTimer = null; maybeRefreshSourceStatistics();
          }, attempts === 1 ? 2000 : 5000);
        }
      }).finally(function () {
        state.sourceStatisticsBatch = null;
        state.sourceStatisticsBatchId = null;
        if (state.sourceStatisticsController === controller) state.sourceStatisticsController = null;
        if (!els.views.sources.hidden) renderSources();
        updateGlobalRefreshActions();
        if (state.sourceStatisticsRetryTimer === null) maybeRefreshSourceStatistics();
      });
    if (!els.views.sources.hidden) renderSources();
    updateGlobalRefreshActions();
  }

  function statisticsRows(detail) {
    var progress = detail.progress || null, rows = [];
    var times = detail.counts && detail.counts.effective_time;
    if (times) rows.push(["时间覆盖", times.complete ? "拍摄 " + times.capture + " · 推定 " + times.estimated + " · 未知 " + times.unknown + " · 待处理 " + times.pending : "时间整理中，统计尚未完整"]);
    if (progress && progress.scan) rows.push(["扫描", String(progress.scan.files) + " 个文件（可显示 " + String(progress.scan.present) + "）"]);
    rows.push(["语义索引", semanticProgressText(progress)], ["语义状态", semanticStateText(progress)]);
    ENRICHMENT_LABELS.forEach(function (pair) {
      var stage = progress && progress.stages ? progress.stages[pair[0]] : null;
      rows.push([pair[1], stage && stage.state ? (pair[0] === "ocr" ? ocrProgressText(stage) : (STAGE_STATE_TEXT[stage.state] || String(stage.state))) : "未知"]);
    });
    rows.push(["最近成功扫描", detail.last_successful_scan == null ? "尚无成功扫描" : "扫描 #" + detail.last_successful_scan]);
    return rows.map(function (row) { return [row[0], safeText(row[1])]; });
  }

  function storageOverview(catalog, scan) {
    var lines = ["总占用：无法确定（不主动扫描所有数据）", "图库数据库：" + (catalog && catalog.physical_bytes != null && catalog.exists !== false ? formatBytes(catalog.physical_bytes) : "尚未创建或无法确定")];
    var dirs = scan && scan.directories;
    var labels = [["vectors", "搜索索引"], ["thumbnails", "缩略图"], ["previews", "预览缓存"], ["cache", "其他缓存"]];
    labels.forEach(function (pair) {
      var item = dirs && dirs[pair[0]];
      var bytes = item && (item.bytes != null ? item.bytes : item.total_bytes);
      lines.push(pair[1] + "：" + (bytes == null ? "尚无检查结果" : formatBytes(bytes)));
    });
    if (scan) lines.push("以上分类来自" + (scan.completed_at_ms ? new Date(scan.completed_at_ms).toLocaleString() : "最近一次检查") + (scan.partial ? "（部分结果）" : "") + "，可能已变化。");
    else lines.push("分类占用需要手动执行深度检查。");
    return lines.join("\n");
  }

  function loadStorageSummary() {
    setStatus(els.storageSummary, "正在读取数据库页统计…");
    return request("/storage/summary")
      .then(function (result) {
        var payload = result.body || {};
        var catalog = payload.catalog || {};
        state.storageOverviewCatalog = catalog;
        var previousScan = state.storageOverviewScan;
        var incomingScan = payload.last_deep_scan;
        if (incomingScan && (!previousScan || Number(incomingScan.completed_at_ms || 0) >= Number(previousScan.completed_at_ms || 0))) state.storageOverviewScan = incomingScan;
        var rows = [
          "目录数据库：" + (catalog.exists ? formatBytes(catalog.physical_bytes || 0) : "尚未创建"),
        ];
        if (catalog.page_count !== undefined) {
          rows.push("数据库页：" + catalog.page_count + " × " + formatBytes(catalog.page_size || 0));
          rows.push("可复用空闲页：" + catalog.freelist_count + "（逻辑 " + formatBytes(catalog.freelist_reusable_bytes || 0) + "，不会立即缩小数据库文件）");
        }
        if (catalog.counts) {
          rows.push("记录概览：" + Object.keys(catalog.counts).map(function (key) {
            return key + " " + catalog.counts[key];
          }).join("；"));
        }
        if (catalog.logical_blob_breakdown && Object.keys(catalog.logical_blob_breakdown).length) {
          rows.push("人脸向量 BLOB 为数据库内部逻辑分解，不重复计入目录空间。");
        }
        state.storageQuickDetails = rows.join("\n") + (catalog.partial ? "\n数据库细项读取不完整。" : "");
        var scanStart = rows.length;
        var lastScan = state.storageOverviewScan;
        if (lastScan && lastScan.completed_at_ms) {
          rows.push("最近深度扫描：" + new Date(lastScan.completed_at_ms).toLocaleString() + (lastScan.partial ? "（部分结果）" : ""));
          Object.keys(lastScan.directories || {}).forEach(function (key) {
            var item = lastScan.directories[key] || {};
            rows.push(key + "：" + formatBytes(item.bytes || 0) + "，" + (item.files || 0) + " 个文件");
          });
        } else {
          rows.push("尚无深度扫描记录。");
        }
        state.storageDeepDetails = rows.slice(scanStart).join("\n");
        text(document.getElementById("storage-summary-details"), state.storageQuickDetails + "\n" + state.storageDeepDetails);
        setStatus(els.storageSummary, storageOverview(catalog, state.storageOverviewScan) + (catalog.partial ? "\n数据库细项读取不完整。" : ""));
      })
      .catch(function (failure) {
        setStatus(els.storageSummary, "读取空间概览失败：" + describe(failure), "error");
      });
  }

  function storageStatusText(value) {
    if (!value) return "未知";
    if (value.status === "ok") return "正常";
    if (value.status === "preview") {
      if (value.eligible_files !== undefined) {
        var estimate = value.eligible_files ? "可优化：约 " + formatBytes(value.eligible_bytes || 0) + "，最多本次检查 " + (value.preview_batch_files || 0) + " 个文件" : "正常：没有符合条件的文件";
        return estimate + (value.partial ? "（扫描部分结果）" : "");
      }
      if (value.recommended === "vacuum") return "可优化：SQLite 完整性检查通过";
      if (value.recommended === "skip") return "正常：无需 VACUUM（" + (value.reason || "") + "）";
      var actions = (value.actions || []).filter(function (item) { return item.state === "would_run"; });
      return actions.length ? "可优化：" + actions.map(function (item) { return item.action; }).join("、") : "正常：无需向量维护";
    }
    if (value.status === "busy") return "无法维护：扫描正在运行";
    if (value.status === "skipped") return "无法维护：" + (value.reason || "条件不满足");
    return "无法维护：" + (value.code || value.reason || value.status || "状态未知");
  }

  function selectedStorageMaintenanceOperations() {
    return Array.prototype.slice.call(document.querySelectorAll('input[name="storage-maintenance-operation"]:checked')).map(function (input) { return input.value; });
  }

  function storageMaintenanceOperationLabel(operation) {
    var labels = {
      "clean:artifacts": "孤立产物",
      "clean:media-cache": "旧媒体缓存",
      "clean:previews": "预览缓存",
      "clean:face-crops": "人脸裁剪缓存",
      "optimize-vectors": "向量索引",
      vacuum: "SQLite VACUUM"
    };
    return labels[operation] || operation;
  }

  function storageMaintenanceItemDetails(item) {
    var details = [];
    if (item.deleted_files !== undefined) details.push("删除 " + item.deleted_files + " 个文件");
    var reclaimedBytes;
    if (item.freed_bytes !== undefined) reclaimedBytes = item.freed_bytes;
    else if (item.actual_bytes_freed !== undefined) reclaimedBytes = item.actual_bytes_freed;
    else if (item.actual_reclaimed_bytes !== undefined) reclaimedBytes = item.actual_reclaimed_bytes;
    if (reclaimedBytes !== undefined) {
      details.push("实际释放 " + formatBytes(reclaimedBytes));
    } else if (Array.isArray(item.stages)) {
      var reclaimedStages = item.stages.filter(function (stage) {
        return stage && typeof stage.actual_reclaimed_bytes === "number";
      });
      if (reclaimedStages.length) {
        var stageBytes = reclaimedStages.reduce(function (total, stage) { return total + stage.actual_reclaimed_bytes; }, 0);
        details.push("阶段实际释放 " + formatBytes(stageBytes));
      }
    }
    return details;
  }

  function updateStorageMaintenanceConfirm() {
    var button = document.getElementById("storage-maintenance-confirm");
    if (!button) return;
    var count = selectedStorageMaintenanceOperations().length;
    var countElement = document.getElementById("storage-maintenance-selected-count");
    var label = document.getElementById("storage-maintenance-selected-label");
    if (countElement) countElement.textContent = String(count);
    if (label) label.textContent = count ? "已选择 " + count + " 项维护" : "尚未选择项目";
    button.disabled = button.dataset.executionEnabled !== "true" || button.dataset.requestPending === "true" || count === 0;
  }

  function activateStorageTab(name) {
    Array.prototype.slice.call(document.querySelectorAll("[data-storage-tab]")).forEach(function (button) {
      var active = button.dataset.storageTab === name;
      button.setAttribute("aria-selected", active ? "true" : "false");
      button.tabIndex = active ? 0 : -1;
    });
    Array.prototype.slice.call(document.querySelectorAll(".storage-tab-panel")).forEach(function (panel) {
      panel.hidden = panel.id !== "storage-panel-" + name;
    });
    if (name === "retention" && !state.libraryRetention.overview) loadLibraryRetention(true);
    if (name === "backup" && !state.storageBackupLoaded) {
      state.storageBackupLoaded = true;
      loadStorageBackup();
    }
  }

  function renderMaintenance(payload) {
    var labels = { artifacts: "孤立产物", "media-cache": "旧媒体缓存", previews: "预览缓存", "face-crops": "人脸裁剪缓存", vectors: "向量索引", vacuum: "SQLite VACUUM" };
    var rows = Object.keys(labels).map(function (key) { return labels[key] + "：" + storageStatusText((payload.items || {})[key]); });
    if (payload.pending) rows.push("待执行：" + (payload.pending.operations || [payload.pending.operation]).filter(Boolean).map(storageMaintenanceOperationLabel).join("、") + "；请正常关闭相册后重新启动。有效期至 " + new Date(payload.pending.expires_at_ms).toLocaleString());
    else rows.push("待执行维护：无");
    var confirmButton = document.getElementById("storage-maintenance-confirm");
    var gate = document.getElementById("storage-maintenance-review-gate");
    confirmButton.dataset.executionEnabled = payload.execution_enabled === true ? "true" : "false";
    confirmButton.dataset.requestPending = payload.pending ? "true" : "false";
    updateStorageMaintenanceConfirm();
    text(gate, payload.review_required || "自动维护入口已通过独立窄审。");
    if (payload.last_result) {
      var last = payload.last_result;
      var details = [];
      if (last.deleted_files !== undefined) details.push("删除 " + last.deleted_files + " 个文件");
      if (last.freed_bytes !== undefined) details.push("释放 " + formatBytes(last.freed_bytes));
      if (last.actual_bytes_freed !== undefined) details.push("释放 " + formatBytes(last.actual_bytes_freed));
      if (last.status === "running") details.push("上次启动时操作中断，已完成部分不自动重试");
      var itemResults = (last.items || []).map(function (item) {
        var itemDetails = storageMaintenanceItemDetails(item);
        return storageMaintenanceOperationLabel(item.operation) + "：" + item.status + (item.partial ? "（部分结果）" : "") + (item.reason ? "（" + item.reason + "）" : "") + (itemDetails.length ? "；" + itemDetails.join("，") : "");
      });
      rows.push("上次启动结果：" + last.status + "（" + (last.operations || [last.operation]).filter(Boolean).map(storageMaintenanceOperationLabel).join("、") + (last.reason ? "；" + last.reason : "") + "）" + (itemResults.length ? "；" + itemResults.join("；") : "") + (details.length ? "；" + details.join("；") : ""));
    }
    setStatus(els.storageMaintenancePreview, rows.join("\n"));
  }

  function loadStorageMaintenance() {
    setStatus(els.storageMaintenancePreview, "正在读取维护预览…");
    return request("/storage/maintenance/preview").then(function (result) { renderMaintenance(result.body || {}); })
      .catch(function (failure) { setStatus(els.storageMaintenancePreview, "读取维护预览失败：" + describe(failure), "error"); });
  }

  function loadStorageBackup() {
    return request("/storage/backup").then(function (result) {
      var value = result.body || {};
      els.storageBackupDirectory.value = value.directory || "";
      var last = value.last_backup;
      setStatus(els.storageBackupStatus, last ? "最近手动备份：" + last.created_at + "\n文件：" + last.path + "\n状态：" + last.status + "；大小：" + formatBytes(last.bytes || 0) : "尚无手动备份记录。");
    }).catch(function (failure) { setStatus(els.storageBackupStatus, "读取备份设置失败：" + describe(failure), "error"); });
  }

  function renderDeepStorage(result) {
    var rows = ["深度扫描状态：" + (result.status || "unknown")];
    if (result.completed_at_ms) rows.push("检查时间：" + new Date(result.completed_at_ms).toLocaleString());
    if (result.status === "busy") rows.push("已有扫描占用检查锁，请稍后再试。");
    if (result.partial !== undefined) rows.push("扫描结果：" + (result.partial ? "部分结果" : "完整结果"));
    if (result.directories) Object.keys(result.directories).forEach(function (key) {
      var item = result.directories[key] || {};
      rows.push(key + "：" + formatBytes(item.bytes || item.total_bytes || 0) + (item.files !== undefined ? "，" + item.files + " 个文件" : ""));
    });
    var catalog = result.catalog || {};
    if (catalog.physical_bytes !== undefined) rows.push("数据库及 WAL：" + formatBytes(catalog.physical_bytes));
    if (result.status === "ok" && result.directories && (!state.storageOverviewScan || Number(result.completed_at_ms || 0) >= Number(state.storageOverviewScan.completed_at_ms || 0))) {
      state.storageOverviewScan = result;
      state.storageDeepDetails = rows.join("\n");
    }
    var details = [state.storageQuickDetails, state.storageDeepDetails];
    if (result.status !== "ok") details.push(rows.join("\n"));
    text(document.getElementById("storage-summary-details"), details.filter(Boolean).join("\n\n"));
    setStatus(els.storageSummary, storageOverview(state.storageOverviewCatalog, state.storageOverviewScan) + "\n" + rows[0] + (result.status === "busy" ? "；已有扫描占用检查锁，请稍后再试。" : ""));
  }

  function runStorageDeepCheck() {
    setStatus(els.storageSummary, "正在后台进行有界深度扫描…HTTP 页面仍可响应。");
    return request("/storage/inspect", { method: "POST", body: {} }).then(function (result) { renderDeepStorage(result.body || {}); })
      .catch(function (failure) { setStatus(els.storageSummary, "深度扫描失败：" + describe(failure), "error"); });
  }

  function renderLibraryRetention() {
    var model = state.libraryRetention, overview = model.overview || {};
    var counts = overview.unavailable_media_counts || {};
    var countText = function (value) { return value == null ? "无法确定" : String(value); };
    var lines = ["失效记录 " + countText(counts.total) + "；照片 " + countText(counts.photo) + "；视频 " + countText(counts.video) + "；类型未知 " + countText(counts.unknown) + "。",
      "全库当前可清理数量：无法确定；受保护数量：无法确定。以下已加载记录的数量不代表全库，执行时重新核验。"];
    if (overview.unresolved_source_anomalies) lines.push("有 " + overview.unresolved_source_anomalies + " 个来源扫描异常待核查，相关记录受保护；详情见高级诊断。");
    if (overview.unknown_reference_schema) lines.push("数据库兼容性异常，请检查应用版本；清理已保护停止。");
    var states = overview.retention_counts || {}, zero = overview.zero_location_preview || {};
    lines.push("观察中记录（已有保留状态）：" + countText(states.OBSERVING) + "；数字与其他分类可能重叠，缺少可信证据时请同步相关来源。");
    lines.push("已加载记录：可手动清理 " + model.items.filter(function (item) { return item.manual_candidate; }).length + "，暂不可清理 " + model.items.filter(function (item) { return !item.manual_candidate; }).length + "；观察期内 " + model.items.filter(function (item) { return item.retention_state === "OBSERVING"; }).length + "（可与手动清理重叠）。数量仅供参考，执行时重新核验。自动清理" + ((overview.automatic || {}).automatic_enabled ? "已开启" : "未开启") + "。");
    if (overview.latest_run && overview.latest_run.run) lines.push(renderRetentionRunLine(overview.latest_run));
    text(els.libraryRetentionStatus, lines.join("\n"));
    if (els.libraryRetentionAutomatic) els.libraryRetentionAutomatic.checked = Boolean((overview.automatic || {}).automatic_enabled);
    var list = document.getElementById("library-retention-items");
    list.replaceChildren();
    model.items.forEach(function (item) {
      var row = document.createElement("div"), label = document.createElement("span");
      var type = item.media_type === "VIDEO" ? "视频" : item.media_type === "PHOTO" ? "照片" : "类型未知";
      var thumb = document.createElement("img");
      thumb.width = 48; thumb.height = 48; thumb.loading = "lazy"; thumb.alt = "";
      thumb.onerror = function () { thumb.hidden = true; };
      thumb.src = "/api/v1/storage/library-retention/assets/" + encodeURIComponent(item.asset_id) + "/cached-thumbnail";
      row.appendChild(thumb);
      label.textContent = (item.relative_path || "原位置未知") + "（" + type + "）：" + item.reason + "；" + item.retention_eligibility + " ";
      row.appendChild(label);
      if (item.manual_candidate) {
        var button = document.createElement("button"); button.type = "button"; button.dataset.retentionAsset = String(item.asset_id); button.textContent = "清理此失效记录"; row.appendChild(button);
      } else if (!overview.unknown_reference_schema && !item.has_present_copy && !item.has_human_or_protected_references && (item.source_ids || []).length) {
        var sync = document.createElement("button"); sync.type = "button"; sync.dataset.retentionSync = item.source_ids.join(","); sync.textContent = "同步相关来源"; row.appendChild(sync);
      }
      list.appendChild(row);
    });
    if (!model.items.length) list.textContent = "当前没有失效媒体明细。";
    text(document.getElementById("library-retention-diagnostics"), JSON.stringify({counts: overview.counts, retention: states, zero_location_preview: zero, storage: overview.storage, unknown_reference_schema: overview.unknown_reference_schema, unknown_reference_detail: overview.unknown_reference_detail, latest_run: overview.latest_run}, null, 2));
    els.libraryRetentionAnomalies.replaceChildren();
    (overview.source_anomalies || []).forEach(function (anomaly) {
      var row = document.createElement("div"), detail = document.createElement("span"), button = document.createElement("button");
      detail.textContent = "来源 " + anomaly.source_id + " 的扫描 " + anomaly.scan_id + " 存在批量失效异常，请先核查。";
      button.type = "button"; button.dataset.retentionAnomaly = "resolve"; button.dataset.sourceId = String(anomaly.source_id); button.dataset.scanId = String(anomaly.scan_id); button.textContent = "已核查，解除本批保护";
      row.append(detail, button); els.libraryRetentionAnomalies.appendChild(row);
    });
    els.libraryRetentionMore.hidden = model.cursor == null;
    els.libraryRetentionMore.disabled = state.libraryRetentionLoading === true;
  }

  function renderRetentionRunLine(progress) {
    var run = progress.run || {};
    return "最近清理：已检查 " + (run.checked_assets || 0) + "，清理 " + (run.completed_assets || 0) + "，跳过 " + (run.skipped_assets || 0) + "（其中来源或扫描待确认 " + (run.skipped_source_assets || 0) + "），失败 " + (run.failed_assets || 0) + (progress.has_unsettled_work ? "；正在处理或等待安全恢复。" : "；本次检查结束，可在高级诊断查看最近一批原因。") + " 受管缓存需停止应用后另行回收。";
  }

  function pollLibraryRetentionRun(runId) {
    return request("/storage/library-retention/runs/" + encodeURIComponent(runId)).then(function (result) {
      var progress = result.body || {};
      var run = progress.run || {};
      setStatus(els.libraryRetentionStatus, renderRetentionRunLine(progress));
      if (run.state === "QUEUED" || run.state === "RUNNING") {
        window.setTimeout(function () { pollLibraryRetentionRun(runId); }, 1200);
      } else {
        state.libraryRetentionRunId = null;
        els.libraryRetentionCleanup.disabled = false;
        loadLibraryRetention(true);
      }
    }).catch(function (failure) {
      state.libraryRetentionRunId = null;
      els.libraryRetentionCleanup.disabled = false;
      setStatus(els.libraryRetentionStatus, "读取清理进度失败：" + describe(failure), "error");
    });
  }

  function startLibraryRetentionCleanup(assetId) {
    var single = Number.isSafeInteger(assetId) && assetId > 0;
    var message = "将永久清理已确认失效的照片和视频记录，包括对应的收藏、人工分类、合集成员关系、人物和地点关联、识别结果及搜索索引。不会删除原始文件，也不会删除其他正常照片。此操作不可撤销。" + (single ? "\n仅清理当前记录。" : "\n也会清理本次授权范围内符合条件的零位置记录。");
    if (!window.confirm(message)) return;
    els.libraryRetentionCleanup.disabled = true;
    setStatus(els.libraryRetentionStatus, "正在创建清理任务…");
    var body = {confirmed: true, scope: single ? "SINGLE" : "UNIFIED"};
    if (single) body.asset_id = assetId;
    request("/storage/library-retention/cleanup", {method: "POST", body: body}).then(function (result) {
      var run = result.body || {}; state.libraryRetentionRunId = run.run_id || null;
      if (run.run_id) return pollLibraryRetentionRun(run.run_id);
      els.libraryRetentionCleanup.disabled = false; return loadLibraryRetention(true);
    }).catch(function (failure) { els.libraryRetentionCleanup.disabled = false; setStatus(els.libraryRetentionStatus, "启动清理失败：" + describe(failure), "error"); });
  }

  function setLibraryRetentionAutomatic() {
    var enabled = els.libraryRetentionAutomatic.checked;
    if (enabled && !window.confirm("已确认失效满30天并重新核验的照片和视频，将自动清理其图库记录及相关数据，包括收藏和人工整理关联。不会删除原始文件。")) {
      els.libraryRetentionAutomatic.checked = false;
      return;
    }
    els.libraryRetentionAutomatic.disabled = true;
    request("/storage/library-retention/automatic", { method: "POST", body: { enabled: enabled, confirmed: enabled } }).then(function (result) {
      var conflict = result.body && result.body.run_conflict;
      if (conflict) {
        setStatus(els.libraryRetentionStatus, "另一授权模式的清理任务仍在执行（" + conflict.mode + " / " + conflict.state + "），本次未启动新的自动任务。", "error");
        return loadLibraryRetention(true);
      }
      var run = result.body && result.body.run && result.body.run.run;
      if (run && (run.state === "QUEUED" || run.state === "RUNNING")) {
        state.libraryRetentionRunId = run.run_id;
        pollLibraryRetentionRun(run.run_id);
      } else {
        return loadLibraryRetention(true);
      }
    }).catch(function (failure) {
      els.libraryRetentionAutomatic.checked = !enabled;
      setStatus(els.libraryRetentionStatus, "更新自动清理设置失败：" + describe(failure), "error");
    }).then(function () { els.libraryRetentionAutomatic.disabled = false; });
  }

  function loadLibraryRetention(reset) {
    if (state.libraryRetentionLoading) return Promise.resolve();
    if (reset) state.libraryRetention = { cursor: 0, overview: null, items: [] };
    var cursor = state.libraryRetention.cursor || 0;
    state.libraryRetentionLoading = true;
    els.libraryRetentionMore.disabled = true;
    setStatus(els.libraryRetentionStatus, "正在读取只读统计…");
    var suffix = cursor ? "?after_asset_id=" + encodeURIComponent(cursor) : "";
    return request("/storage/library-retention" + suffix).then(function (result) {
      var page = result.body || {};
      if (!state.libraryRetention.overview) state.libraryRetention.overview = page;
      state.libraryRetention.items = page.items || [];
      state.libraryRetention.cursor = page.next_cursor;
      renderLibraryRetention();
    }).catch(function (failure) {
      setStatus(els.libraryRetentionStatus, "读取失效照片预览失败：" + describe(failure), "error");
    }).then(function () {
      state.libraryRetentionLoading = false;
      els.libraryRetentionMore.disabled = false;
    });
  }

  function saveStorageBackupDirectory() {
    return request("/storage/backup", { method: "PUT", body: { directory: els.storageBackupDirectory.value } }).then(function (result) {
      var body = result.body || {};
      if (body.status !== "ok") throw { code: "BACKUP_DIRECTORY_INVALID", message: body.message || "目录不可用" };
      setStatus(els.storageBackupStatus, "备份目录已保存并检查可写，剩余 " + formatBytes(body.free_bytes || 0) + "。\n" + body.directory);
    }).catch(function (failure) { setStatus(els.storageBackupStatus, "保存备份目录失败：" + (failure.message || describe(failure)), "error"); });
  }

  function createManualStorageBackup() {
    setStatus(els.storageBackupStatus, "正在后台备份并校验图库数据库…");
    return request("/storage/backup", { method: "POST", body: {} }).then(function (result) {
      var body = result.body || {};
      if (body.status !== "ok") throw { code: "BACKUP_FAILED", message: body.message || "快照创建失败" };
      setStatus(els.storageBackupStatus, "图库数据库备份已完成：" + body.created_at + "\n文件：" + body.path + "\n大小：" + formatBytes(body.bytes || 0) + "。包含人工整理数据，不含原图、外部向量库、人脸外部文件或模型。");
    }).catch(function (failure) { setStatus(els.storageBackupStatus, "手动备份失败：" + (failure.message || describe(failure)), "error"); });
  }

  function confirmStorageMaintenance() {
    var operations = selectedStorageMaintenanceOperations();
    if (!operations.length) return;
    var labels = operations.map(storageMaintenanceOperationLabel);
    if (!window.confirm("确认安排“" + labels.join("、") + "”在相册下次启动时依次执行？请先按需手动备份人工整理数据。确认后只需关闭并重新启动一次；系统不会自动备份。")) return;
    request("/storage/maintenance/request", { method: "POST", body: { operations: operations, confirmed: true } }).then(function (result) {
      var body = result.body || {};
      if (body.status === "error") throw { code: "MAINTENANCE_REQUEST_FAILED", message: body.message || "无法安排维护" };
      setStatus(els.storageMaintenancePreview, "已确认 " + operations.length + " 项一次性维护。请关闭相册后重新启动一次；有效期一小时。没有执行自动备份。", "success");
      loadStorageMaintenance();
    }).catch(function (failure) { setStatus(els.storageMaintenancePreview, "安排维护失败：" + (failure.message || describe(failure)), "error"); });
  }

  function cancelStorageMaintenance() {
    request("/storage/maintenance/request", { method: "DELETE" }).then(function (result) {
      setStatus(els.storageMaintenancePreview, result.body && result.body.status === "cancelled" ? "待执行维护已取消。" : "没有待执行维护。");
      loadStorageMaintenance();
    }).catch(function (failure) { setStatus(els.storageMaintenancePreview, "取消维护失败：" + describe(failure), "error"); });
  }

  function sourceStatisticsStaleNote() {
    if (state.sourceStatisticsStartPending) return "任务请求正在确认";
    if (state.refreshRunning) return "建库或同步正在进行";
    if (state.sourceStatisticsActive) return "任务结果尚待确认";
    if (state.refreshStatusReadFailed) return "任务状态读取失败";
    if (!state.sourceStatisticsStatusKnown) return "任务状态尚未读取";
    if (state.sourceStatisticsBatch) return "正在更新图库统计";
    if (state.sourceStatisticsBatchError) return "批量统计读取失败";
    return "上次检查或任务后尚未更新";
  }

  function renderSources() {
    // Native details toggle events can arrive after a refresh has replaced the card.
    // Capture the actual open state before removing the current nodes.
    Array.prototype.forEach.call(els.sourcesList.querySelectorAll("[data-source-advanced]"), function (advanced) {
      var id = advanced.getAttribute("data-source-advanced");
      if (state.sources.some(function (source) { return String(source.source_id) === id; })) {
        state.sourceAdvancedOpen[id] = advanced.open;
      }
    });
    var renameForms = new Map();
    var renameFocus = null, renameSelection = null;
    Array.prototype.forEach.call(els.sourcesList.querySelectorAll("[data-source-rename]"), function (form) {
      renameForms.set(String(form.getAttribute("data-source-rename")), form);
      if (document.activeElement && form.contains && form.contains(document.activeElement)) {
        renameFocus = document.activeElement;
        if (typeof renameFocus.selectionStart === "number") renameSelection = [renameFocus.selectionStart, renameFocus.selectionEnd];
      }
    });
    var generation = ++state.sourceDetailGeneration;
    els.sourcesList.textContent = "";
    if (!state.sources.length) {
      updateGlobalRefreshActions();
      els.sourcesList.appendChild(
        element("li", "hint", state.sourcesLoadFailed ? "暂时无法确认已登记的照片来源。" :
          !state.sourcesLoaded || state.sourcesLoading ? "正在读取照片来源…" :
          "还没有照片来源。展开“添加照片文件夹”，填写来源名称和文件夹路径。")
      );
      return;
    }
    state.sources.forEach(function (source) {
      var card = element("li", "source-card");
      var heading = element("div", "source-card-heading");
      var identityBlock = element("div", "source-identity");
      var title = element("h3", null, source.display_name);
      title.setAttribute("data-source-title", String(source.source_id));
      identityBlock.appendChild(title);
      identityBlock.appendChild(element("span", "source-id", "来源 #" + source.source_id));
      heading.appendChild(identityBlock);
      heading.appendChild(element("span", "source-record-status", SOURCE_STATUS_TEXT[source.status] || source.status || "已登记"));
      card.appendChild(heading);
      var rootPath = state.sourcePathsById[String(source.source_id)];
      var pathNode = element("code", "source-path", rootPath || (state.sourcePathsError || state.sourcePathsLoaded ? "来源路径暂不可用" : "正在读取来源路径…"));
      if (rootPath) pathNode.title = rootPath;
      card.appendChild(pathNode);
      var key = String(source.source_id);
      var snapshot = visibleSourceStatistics(key);
      var statistics = element("p", "source-meta source-statistics");
      if (snapshot) {
        var c = snapshot.counts || {};
        var count = function (value) { return value == null ? "未知" : String(value); };
        statistics.textContent = count(c.assets) + " 张资产 · 在库位置：" + count(c.locations_present) + " · 缺失位置：" + count(c.locations_missing) + " · 上次读取：" + formatMoment(Date.parse(snapshot.fetched_at)) + (snapshot.stale ? " · 可能已过期（" + sourceStatisticsStaleNote() + "）" : " · 历史统计");
      } else statistics.textContent = state.sourceStatisticsErrors[key] || state.sourceDetailFailures[key] ? "统计读取失败，请点击刷新统计重试。" : "正在读取统计…";
      if (state.sourceStatisticsBatchId === key) statistics.textContent += " · 正在更新统计";
      if (state.sourceStatisticsErrors[key]) statistics.textContent += " · " + state.sourceStatisticsErrors[key];
      if (snapshot && snapshot.save_failed) statistics.textContent += " · 统计已读取，但持久化未完成";
      if (state.sourceDetailRequests[key]) statistics.textContent += state.sourceDetailActive === state.sourceDetailRequests[key] ? " · 正在读取统计…" : " · 统计读取正在排队…";
      if (state.sourceDetailFailures[key]) statistics.textContent += " · 读取失败：" + safeText(describe(state.sourceDetailFailures[key])) + "；请重试";
      statistics.setAttribute("role", "status");
      card.appendChild(statistics);
      var overview = element("dl", "source-overview");
      var overviewLabels = ["语义索引", "语义状态"].concat(ENRICHMENT_LABELS.map(function (pair) { return pair[1]; }));
      overviewLabels.forEach(function (label) {
        var row = snapshot && (snapshot.detail_rows || []).find(function (item) { return item[0] === label; });
        if (row && snapshot.model_changed && (label === "语义索引" || label === "语义状态")) row = [row[0], row[1] + "（旧模型历史状态）"];
        overview.appendChild(element("dt", null, label === "语义索引" ? "画面搜索索引" : label));
        if (row && label === "语义状态") {
          var semanticValue = element("dd"); semanticValue.appendChild(semanticStateValue(row[1])); overview.appendChild(semanticValue);
        } else overview.appendChild(element("dd", null, row ? row[1] : "未知"));
      });
      overview.appendChild(element("dt", null, "分类检查"));
      overview.appendChild(element("dd", null, classificationProgressText(state.sourceClassifications[key])));
      card.appendChild(overview);
      var actions = element("div", "source-card-actions");
      var open = element("button", "view-source source-primary", "看照片");
      open.type = "button";
      open.addEventListener("click", function () {
        state.browse.sourceId = String(source.source_id);
        els.browseSource.value = state.browse.sourceId;
        state.browse.loaded = false;
        showView("browse");
      });
      var summaryActions = element("p", "source-actions source-primary-actions");
      var sourceProgress = state.sourceBuildProgress[key] ? Object.assign({}, state.sourceBuildProgress[key]) : null;
      if (sourceProgress && state.sourceClassifications[key]) sourceProgress.classification = state.sourceClassifications[key];
      var actionMode = sourceProgress ? sourceActionMode(sourceProgress) : "unknown";
      if (state.sourceClassifications[key] && ["PARTIAL", "RECHECK_REQUIRED"].indexOf(state.sourceClassifications[key].state) >= 0) actionMode = "continue";
      var buildAction = element("button", "source-primary", actionMode === "build"
        ? "开始建库" : (actionMode === "continue" ? "继续建库" : "建库/补齐"));
      buildAction.type = "button";
      buildAction.setAttribute("data-build", String(source.source_id));
      buildAction.setAttribute("data-primary-build", String(source.source_id));
      buildAction.setAttribute("data-build-label", buildAction.textContent);
      buildAction.addEventListener("click", function () {
        refreshLibrary([Number(source.source_id)], "build");
      });
      summaryActions.appendChild(buildAction);
      var pauseAction = element("button", null, "暂停建库");
      pauseAction.type = "button";
      pauseAction.hidden = true;
      pauseAction.setAttribute("data-pause-source", String(source.source_id));
      pauseAction.addEventListener("click", function () {
        changeBuildPause(Number(source.source_id));
      });
      summaryActions.appendChild(pauseAction);
      var refreshAction = element("button", null, "同步变化");
      refreshAction.type = "button";
      refreshAction.setAttribute("data-refresh", String(source.source_id));
      refreshAction.setAttribute("data-primary-refresh", String(source.source_id));
      refreshAction.addEventListener("click", function () {
        refreshLibrary([Number(source.source_id)], "refresh");
      });
      summaryActions.appendChild(refreshAction);
      var statisticsRefresh = element("button", null, "刷新统计");
      statisticsRefresh.type = "button";
      statisticsRefresh.title = "只重新读取数据库统计，不扫描照片文件夹，不启动建库。";
      statisticsRefresh.setAttribute("data-statistics-refresh", key);
      statisticsRefresh.disabled = state.sourcesLoading || !state.sourceStatisticsRestoreReady || Boolean(state.sourceDetailRequests[key]) || Boolean(state.sourceStatisticsBatch);
      statisticsRefresh.addEventListener("click", function () {
        if (state.sourcesLoading || !state.sourceStatisticsRestoreReady) return;
        delete state.sourceStatisticsRetries[key];
        delete state.sourceStatisticsErrors[key];
        delete state.sourceDetailFailures[key];
        loadSourceDetail(source, detailContent, generation, false, true, true);
        statisticsRefresh.disabled = true;
        statistics.textContent += state.sourceDetailActive === state.sourceDetailRequests[key] ? " · 正在读取统计…" : " · 统计读取正在排队…";
      });
      actions.appendChild(statisticsRefresh);
      actions.appendChild(open);
      actions.appendChild(summaryActions);
      card.appendChild(actions);
      addSourceRename(card, source, title, actions, renameForms.get(key));

      var detailContent = element("div", "source-detail-content");
      card.appendChild(detailContent);
      els.sourcesList.appendChild(card);
      showSourceStatistics(source, detailContent);
      var pending = state.sourceDetailRequests[key];
      if (pending) pending.consumers.set(detailContent, { source: source, generation: generation, actionsOnly: true });
    });
    if (renameFocus && renameFocus.isConnected && !renameFocus.disabled) {
      renameFocus.focus({ preventScroll: true });
      if (renameSelection && renameFocus.setSelectionRange) renameFocus.setSelectionRange(renameSelection[0], renameSelection[1]);
    }
    pruneSourceDetailConsumers(generation);
    updateSourceActions(els.sourcesList);
    updateGlobalRefreshActions();
  }

  function visibleSourceStatistics(key) {
    var snapshot = state.sourceStatisticsSnapshots[key];
    if (!snapshot || state.sourcesLoading || !state.sourceStatisticsRestoreReady) return null;
    return snapshot;
  }

  function showSourceStatistics(source, container) {
    var key = String(source.source_id), snapshot = visibleSourceStatistics(key);
    if (snapshot) renderSourceDetail(source, snapshot, container, true, true);
    else renderSourceDetail(source, {counts: {}, detail_rows: []}, container, true, true);
    if (state.sourceDetailRequests[key]) container.appendChild(element("p", "hint", state.sourceDetailActive === state.sourceDetailRequests[key] ? "正在读取统计…" : "统计读取正在排队…"));
    if (state.sourceDetailFailures[key]) container.appendChild(element("p", "hint", "统计读取失败：" + safeText(describe(state.sourceDetailFailures[key])) + "。请点击刷新统计重试。"));
  }

  function addSourceRename(card, source, title, actionContainer, existingForm) {
    // Preserve the actual controls and request handlers while the same source
    // is re-rendered, including an in-flight rename and its eventual feedback.
    if (existingForm && existingForm.sourceRenameOwner === source) {
      (actionContainer || card).appendChild(existingForm.sourceRenameEdit);
      card.appendChild(existingForm);
      return;
    }
    var edit = element("button", null, "修改名称");
    edit.type = "button";
    var form = element("form", "source-rename");
    form.setAttribute("data-source-rename", String(source.source_id));
    form.sourceRenameOwner = source;
    form.sourceRenameEdit = edit;
    form.hidden = true;
    var label = element("label", null, "来源名称 ");
    var input = element("input");
    input.type = "text";
    input.maxLength = 200;
    input.required = true;
    input.value = source.display_name;
    label.appendChild(input);
    var save = element("button", null, "保存");
    save.type = "submit";
    var cancel = element("button", null, "取消");
    cancel.type = "button";
    var feedback = element("p", "hint", "");
    feedback.setAttribute("role", "status");
    feedback.setAttribute("aria-live", "polite");
    form.appendChild(label);
    form.appendChild(save);
    form.appendChild(cancel);
    form.appendChild(feedback);
    edit.addEventListener("click", function () {
      input.value = source.display_name;
      text(feedback, "");
      edit.hidden = true;
      form.hidden = false;
      input.focus();
      input.select();
    });
    cancel.addEventListener("click", function () {
      form.hidden = true;
      edit.hidden = false;
      edit.focus();
    });
    form.addEventListener("submit", function (event) {
      event.preventDefault();
      if (save.disabled) {
        return;
      }
      var name = input.value.trim();
      if (!name || name.length > 200) {
        text(feedback, "来源名称不能为空，最多200个字。");
        input.focus();
        return;
      }
      save.disabled = true;
      cancel.disabled = true;
      input.disabled = true;
      text(feedback, "正在保存…");
      request("/sources/" + encodeURIComponent(source.source_id), {
        method: "PATCH",
        body: { display_name: name },
      })
        .then(function (result) {
          source.display_name = result.body.display_name;
          state.sources.forEach(function (item) {
            if (String(item.source_id) === String(source.source_id)) {
              item.display_name = source.display_name;
            }
          });
          var cached = state.sourceDetails[String(source.source_id)];
          if (cached) {
            cached.display_name = source.display_name;
          }
          text(title, source.display_name);
          Array.prototype.forEach.call(
            els.sourcesList.querySelectorAll('[data-source-title="' + source.source_id + '"]'),
            function (node) { text(node, source.display_name); }
          );
          renderSourceOptions();
          state.browse.loaded = false;
          form.hidden = true;
          edit.hidden = false;
          edit.focus();
          setStatus(els.sourcesStatus, "来源名称已修改。");
        })
        .catch(function (failure) {
          text(feedback, "保存失败：" + describe(failure));
        })
        .finally(function () {
          save.disabled = false;
          cancel.disabled = false;
          input.disabled = false;
        });
    });
    (actionContainer || card).appendChild(edit);
    card.appendChild(form);
  }

  function invalidateSourceDetails(sourceIds) {
    sourceIds.forEach(function (id) {
      var key = String(id);
      delete state.sourceDetails[key];
      delete state.sourceDetailFailures[key];
      var entry = state.sourceDetailRequests[key];
      if (entry) stopSourceDetailRequest(entry);
    });
    startNextSourceDetail();
  }

  function reconcileSourceDetails(sources) {
    var incoming = new Map(sources.map(function (source) { return [String(source.source_id), source]; }));
    var changed = [];
    state.sources.forEach(function (old) {
      var key = String(old.source_id);
      var current = incoming.get(key);
      if (!current) delete state.sourceAdvancedOpen[key];
      if (!current || current.last_successful_scan !== old.last_successful_scan ||
          current.status !== old.status) changed.push(key);
    });
    invalidateSourceDetails(changed);
  }

  function stopSourceDetailRequest(entry) {
    delete state.sourceDetailRequests[entry.key];
    state.sourceDetailQueue = state.sourceDetailQueue.filter(function (queued) { return queued !== entry; });
    if (state.sourceDetailActive === entry) state.sourceDetailActive = null;
    if (entry.controller) entry.controller.abort();
  }

  function releaseSourceDetail(id, container) {
    var entry = state.sourceDetailRequests[String(id)];
    if (!entry) return false;
    entry.consumers.delete(container);
    if (entry.consumers.size === 0) stopSourceDetailRequest(entry);
    startNextSourceDetail();
    return true;
  }

  function pruneSourceDetailConsumers(generation) {
    Object.values(state.sourceDetailRequests).forEach(function (entry) {
      entry.consumers.forEach(function (consumer, container) {
        if (consumer.generation !== generation) entry.consumers.delete(container);
      });
      if (entry.consumers.size === 0) stopSourceDetailRequest(entry);
    });
    startNextSourceDetail();
  }

  function sourceDetailError(source, container, generation, failure) {
    container.textContent = "明细读取失败：" + describe(failure) + " ";
    var retry = element("button", null, "重试读取明细");
    retry.type = "button";
    retry.addEventListener("click", function () {
      if (generation !== state.sourceDetailGeneration) return;
      delete state.sourceDetailFailures[String(source.source_id)];
      loadSourceDetail(source, container, generation);
    });
    container.appendChild(retry);
  }

  function loadSourceDetail(source, container, generation, rendering, force, actionsOnly) {
    if (generation !== state.sourceDetailGeneration) return;
    var key = String(source.source_id);
    var cached = state.sourceDetails[key];
    if (cached && !force) {
      renderSourceDetail(source, Object.assign({}, cached, {detail_rows: statisticsRows(cached)}), container, true, actionsOnly);
      return;
    }
    if (state.sourceDetailFailures[key]) {
      sourceDetailError(source, container, generation, state.sourceDetailFailures[key]);
      return;
    }
    var entry = state.sourceDetailRequests[key];
    if (!entry) {
      entry = { key: key, consumers: new Map(), controller: null };
      state.sourceDetailRequests[key] = entry;
      state.sourceDetailQueue.push(entry);
    }
    entry.consumers.set(container, { source: source, generation: generation, actionsOnly: actionsOnly });
    if (!actionsOnly) container.textContent = state.sourceDetailActive === entry ?
      "正在读取这个来源的统计与任务状态…" : "明细正在排队…";
    if (!rendering) startNextSourceDetail();
  }

  function startNextSourceDetail() {
    if (state.sourceDetailActive || !state.sourceDetailQueue.length) return;
    var entry = state.sourceDetailQueue.shift();
    state.sourceDetailActive = entry;
    if (typeof window.AbortController === "function") entry.controller = new window.AbortController();
    entry.consumers.forEach(function (_consumer, container) {
      if (!_consumer.actionsOnly) container.textContent = "正在读取这个来源的统计与任务状态…";
    });
    request("/source-statistics/" + encodeURIComponent(entry.key), {method: "POST", body: {}, signal: entry.controller && entry.controller.signal })
      .then(function (result) {
        if (state.sourceDetailRequests[entry.key] !== entry) return;
        var payload = result.body || {}, full = payload.detail;
        if (!full || !full.counts || !full.progress) throw new Error("统计结果不完整");
        delete state.sourceStatisticsRetries[entry.key];
        delete state.sourceStatisticsErrors[entry.key];
        state.sourceStatisticsBatchError = null;
        state.sourceStatisticsStaleEpoch += 1;
        state.sourceStatisticsRestoreSeq += 1;
        state.sourceDetails[entry.key] = full;
        state.sourceStatisticsSnapshots[entry.key] = {fetched_at: payload.fetched_at || new Date().toISOString(), counts: full.counts, detail_rows: statisticsRows(full), save_failed: !payload.saved, sourceVersion: state.sourcesRequestVersion, identityPath: state.sourcePathsLoaded ? state.sourcePathsById[entry.key] : null, stale: !payload.saved || Boolean(state.refreshRunning || state.sourceStatisticsStartPending || state.sourceStatisticsActive || !state.sourceStatisticsStatusKnown || state.refreshStatusReadFailed)};
        if (!payload.saved) state.sourceStatisticsBatchError = "统计已读取，但持久化未完成";
        entry.consumers.forEach(function (consumer, container) {
          if (consumer.generation === state.sourceDetailGeneration) {
            renderSourceDetail(consumer.source, Object.assign({}, full, {detail_rows: statisticsRows(full)}), container, true, consumer.actionsOnly);
          }
        });
      })
      .catch(function (failure) {
        if (state.sourceDetailRequests[entry.key] !== entry) return;
        state.sourceDetailFailures[entry.key] = failure;
        updateGlobalRefreshActions();
        entry.consumers.forEach(function (consumer, container) {
          if (consumer.generation === state.sourceDetailGeneration) {
            sourceDetailError(consumer.source, container, consumer.generation, failure);
          }
        });
      })
      .finally(function () {
        if (state.sourceDetailRequests[entry.key] === entry) delete state.sourceDetailRequests[entry.key];
        if (state.sourceDetailActive === entry) state.sourceDetailActive = null;
        startNextSourceDetail();
        maybeRefreshSourceStatistics();
        if (els.views && els.views.sources && !els.views.sources.hidden) renderSources();
      });
  }

  function classificationProgressText(value) {
    if (!value || value.state === "NOT_STARTED") return "尚未开始";
    if (value.state === "UNAVAILABLE") return "模型状态不可用";
    var labels = {PARTIAL: "可继续", RECHECK_REQUIRED: "需要重新核对", COMPLETE: "分类完成"};
    return (labels[value.state] || "状态未知") + "（已检查 " + String(value.checked || 0) + "，已登记候选 " + String(value.classified || 0) + "，已排除 " + String(value.excluded || 0) + "）";
  }

  function renderSourceDetail(source, detail, container, historical, actionsOnly) {
    var counts = detail.counts || {};
    var progress = detail.progress || null;
    source = Object.assign({}, detail, source);
    container.textContent = "";
    if (!actionsOnly && counts.assets === 0 && counts.locations_present === 0) {
      container.appendChild(element("p", "source-meta", "暂无可统计的照片。"));
    }
      if (!actionsOnly) {
      var list = element("dl");
      var rows = [];
      if (historical) {
        rows = (detail.detail_rows || []).slice();
      } else if (progress && progress.scan) {
        rows.push(["扫描", String(progress.scan.files) + " 个文件（可显示 " + String(progress.scan.present) + "）"]);
      }
      if (!historical) rows.push(
        ["资产", String(counts.assets === undefined ? "未知" : counts.assets)],
        [
          "在库位置",
          String(counts.locations_present === undefined ? "未知" : counts.locations_present),
        ],
        [
          "缺失位置",
          String(counts.locations_missing === undefined ? "未知" : counts.locations_missing),
        ],
        ["画面搜索索引", semanticProgressText(progress)],
        ["语义状态", semanticStateText(progress)],
        ["分类检查", classificationProgressText(progress && progress.classification)],
      );
      if (!historical) ENRICHMENT_LABELS.forEach(function (pair) {
        var stage = progress && progress.stages ? progress.stages[pair[0]] : null;
        if (stage) {
          rows.push([pair[1], pair[0] === "ocr" ? ocrProgressText(stage) :
            (STAGE_STATE_TEXT[stage.state] || String(stage.state))]);
        }
      });
      if (!historical) rows.push(
        [
          "最近成功扫描",
          detail.last_successful_scan === null || detail.last_successful_scan === undefined
            ? "尚无成功扫描"
            : "扫描 #" + detail.last_successful_scan,
        ],
      );
      rows.forEach(function (pair) {
        list.appendChild(element("dt", null, pair[0] === "语义索引" ? "画面搜索索引" : pair[0]));
        if (pair[0] === "语义状态") {
          var semanticValue = element("dd"); semanticValue.appendChild(semanticStateValue(pair[1])); list.appendChild(semanticValue);
        } else list.appendChild(element("dd", null, pair[1]));
      });
      container.appendChild(list);
      }
      if (!historical) updatePrimarySourceActions(source.source_id, progress);
      var mode = historical ? "unknown" : sourceActionMode(progress);
      var advanced = element("details", "source-advanced");
      advanced.setAttribute("data-source-advanced", String(source.source_id));
      advanced.open = Boolean(state.sourceAdvancedOpen[source.source_id]);
      var advancedGeneration = state.sourceDetailGeneration;
      advanced.addEventListener("toggle", function () {
        if (advancedGeneration === state.sourceDetailGeneration) state.sourceAdvancedOpen[source.source_id] = advanced.open;
      });
      var advancedSummary = element("summary", null, "更多操作（完整校验扫描、删除来源）");
      advanced.appendChild(advancedSummary);
      var actions = element("p", "source-actions");
      if (!actionsOnly && (mode === "build" || mode === "continue")) {
        // §1/§2: a source that was never built, or one whose durable backlog still holds work
        // (semantic index incomplete, or an enrichment stage with unfinished jobs), gets the
        // one entry that keeps building it.
        var build = element("button", null, mode === "continue" ? "继续建库" : "开始建库");
        build.type = "button";
        build.setAttribute("data-build", String(source.source_id));
        build.setAttribute("data-build-label", build.textContent);
        build.addEventListener("click", function () {
          refreshLibrary([Number(source.source_id)], "build");
        });
        actions.appendChild(build);
      } else if (!actionsOnly) {
        // Keep a manual build repair entry after the source is searchable.
        var buildCheck = element("button", null, historical ? "建库/补齐" : "检查并补齐建库");
        buildCheck.type = "button";
        buildCheck.setAttribute("data-build", String(source.source_id));
        buildCheck.setAttribute("data-build-label", buildCheck.textContent);
        buildCheck.addEventListener("click", function () {
          refreshLibrary([Number(source.source_id)], "build");
        });
        actions.appendChild(buildCheck);
      }
      var scan = element("button", null, "完整校验扫描");
      scan.type = "button";
      scan.setAttribute("data-scan", String(source.source_id));
      scan.addEventListener("click", function () { startScan(source.source_id); });
      actions.appendChild(scan);
      var remove = element("button", "danger", "删除来源");
      remove.type = "button";
      remove.setAttribute("data-delete", String(source.source_id));
      remove.addEventListener("click", function () {
        deleteSource(source);
      });
      actions.appendChild(remove);
      updateSourceActions(actions);
      advanced.appendChild(actions);
      container.appendChild(advanced);
      var progressLine = element("p", "hint", "");
      progressLine.setAttribute("data-progress", String(source.source_id));
      progressLine.setAttribute("role", "status");
      progressLine.setAttribute("aria-live", "polite");
      container.appendChild(progressLine);
  }

  function updatePrimarySourceActions(sourceId, progress) {
    var authoritative = state.sourceClassifications[String(sourceId)];
    if (progress && authoritative) progress = Object.assign({}, progress, {classification: authoritative});
    var mode = sourceActionMode(progress);
    if (authoritative && ["PARTIAL", "RECHECK_REQUIRED"].indexOf(authoritative.state) >= 0) mode = "continue";
    Array.prototype.forEach.call(els.sourcesList.querySelectorAll("[data-primary-build]"), function (button) {
      if (Number(button.getAttribute("data-primary-build")) !== Number(sourceId)) return;
      button.hidden = false;
      var label = mode === "build" ? "开始建库" : (mode === "continue" ? "继续建库" : "建库/补齐");
      button.setAttribute("data-build-label", label);
      button.textContent = label;
    });
  }

  function updateManagementOverview() {
    var target = typeof document.getElementById === "function" ? document.getElementById("management-overview-status") : null;
    if (!target) return;
    var sources = !state.sourcesLoaded || state.sourcesLoadFailed ? "照片来源数量：无法确定" : "照片来源：" + state.sources.length;
    var job = "建库任务状态：未核验";
    if (state.refreshStatusReadFailed) job = "建库任务状态读取失败";
    else if (state.sourceStatisticsStatusKnown) {
      var status = state.refreshStatus || {};
      job = "最近任务：" + (REFRESH_STATE_TEXT[status.state] || "未知");
      if (Number((status.counters || {}).sources_failed) > 0) job += "（部分来源失败）";
      if ((status.failed_stages || []).length) job += "（存在失败或未完成阶段）";
    }
    target.textContent = sources + "；照片及视频总数：无法确定（不同来源可能包含相同内容）。整体运行状态未全面核验；" + job + "。";
  }

  function updateGlobalRefreshActions() {
    updateManagementOverview();
    if (!els.buildAllLibrary || !els.refreshLibrary) return;
    var noSources = state.sourcesLoaded && !state.sourcesLoadFailed && !state.sources.length;
    var refresh = state.refreshStatus || {};
    var known = state.sourcesLoaded && !state.sourcesLoading && !state.sourcesLoadFailed && state.sourceStatisticsStatusKnown && !state.refreshStatusReadFailed && !state.refreshRunning && !state.sourceStatisticsActive && !state.sourceStatisticsStartPending && !state.sourceBuildStatusBatch && !state.refreshPollInFlight;
    var statusUsable = state.sourcesLoaded && !state.sourcesLoading && !state.sourcesLoadFailed && state.sourceStatisticsStatusKnown && !state.refreshStatusReadFailed;
    var unknownReasons = [];
    if (state.sourcesLoading || !state.sourcesLoaded) unknownReasons.push("正在读取来源列表");
    else if (state.sourcesLoadFailed) unknownReasons.push("来源列表读取失败");
    if (state.sourcePathsError) unknownReasons.push("来源路径信息读取失败");
    if (state.sourceBuildStatusBatch) unknownReasons.push("正在读取各来源的建库进度，请稍候");
    else if (state.sourceBuildStatusError) unknownReasons.push("来源建库进度读取失败：" + state.sourceBuildStatusError);
    if (state.refreshPollInFlight) unknownReasons.push("正在检查任务状态，请稍候");
    if (state.refreshStatusReadFailed) unknownReasons.push("任务状态读取失败");
    else if (!state.sourceStatisticsStatusKnown) unknownReasons.push("任务状态尚未读取");
    if (state.refreshRunning || state.sourceStatisticsActive || state.sourceStatisticsStartPending) unknownReasons.push("建库或同步任务正在进行");
    var progressUsable = statusUsable && !state.refreshRunning && !state.sourceStatisticsActive && !state.sourceStatisticsStartPending && !state.sourceBuildStatusBatch && !state.sourceBuildStatusError && !state.refreshPollInFlight;
    // A previous failed run is history, not proof that the current durable backlog still exists.
    var unfinishedIds = [];
    state.sources.forEach(function (source) {
      var progress = progressUsable ? state.sourceBuildProgress[String(source.source_id)] : null;
      var semantic = progress && progress.stages && progress.stages.semantic;
      var sourceName = source.display_name || "来源 #" + source.source_id;
      if (!semantic || !semantic.state || semantic.state === "UNAVAILABLE") {
        known = false;
        if (progressUsable) unknownReasons.push("来源「" + sourceName + "」" + (semantic && semantic.state === "UNAVAILABLE" ? "画面搜索索引不可用" : "建库进度尚未读到"));
        return;
      }
      if (semantic.state === "UNINDEXABLE") { known = false; unknownReasons.push("来源「" + sourceName + "」画面搜索索引无法建立"); }
      if (semantic.state === "BUILDING" || (progress.built && Object.keys(progress.stages).some(function (key) {
        var stage = progress.stages[key];
        return stage && (stage.state === "IN_PROGRESS" || stage.state === "PENDING" ||
          (stage.state === "NOT_STARTED" && stage.total != null && Number(stage.total) > 0));
      }))) {
        var id = Number(source.source_id);
        if (Number.isSafeInteger(id) && id > 0) unfinishedIds.push(id);
        else { known = false; unknownReasons.push("来源「" + sourceName + "」身份无效，请重新检查"); }
      }
      if (progress.built) {
        var stageNames = {taken_time:"拍摄时间", gps:"定位信息", place:"地点识别", face:"人物识别", ocr:"文字识别"};
        Object.keys(progress.stages).forEach(function (key) {
          if (key === "semantic") return;
          var stage = progress.stages[key];
          var uncertain = !stage || !stage.state || ["BLOCKED", "UNAVAILABLE"].indexOf(stage.state) >= 0 || (stage.state === "NOT_STARTED" && stage.total == null);
          if (!uncertain) return;
          known = false;
          var reason = stage && stage.state === "UNAVAILABLE" ? "不可用" : stage && stage.state === "BLOCKED" ? "受阻" : stage && stage.state === "NOT_STARTED" ? "尚未开始" : stage && stage.state === "PENDING" ? "尚未完成" : "状态未确认";
          unknownReasons.push("来源「" + sourceName + "」" + (stageNames[key] || key) + reason);
        });
      }
      if (["UNBUILT", "NO_IMAGES", "UNINDEXABLE", "BUILDING", "SEARCHABLE"].indexOf(semantic.state) < 0) { known = false; unknownReasons.push("来源「" + sourceName + "」索引状态未识别"); }
    });
    var globalPending = state.globalClassification && ["PARTIAL", "RECHECK_REQUIRED"].indexOf(state.globalClassification.state) >= 0;
    var sourcesRead = state.sources.every(function (source) {
      var progress = state.sourceBuildProgress[String(source.source_id)];
      return Boolean(progress && progress.stages && progress.stages.semantic && progress.stages.semantic.state);
    });
    var checked = state.buildStatusCheckRequested && progressUsable && sourcePathsCoverSources() && sourcesRead;
    state.buildContinueSourceIds = checked ? unfinishedIds : [];
    els.buildAllLibrary.hidden = noSources || !checked || !unfinishedIds.length;
    els.buildAllLibrary.disabled = noSources || !checked || state.buildContinueSubmitting;
    if (els.buildGlobalLibrary) {
      els.buildGlobalLibrary.disabled = noSources || state.sourcesLoading || !state.sourcesLoaded || state.sourcesLoadFailed || state.refreshRunning || state.sourceStatisticsActive || state.sourceStatisticsStartPending;
      els.buildGlobalLibrary.textContent = globalPending ? "继续全部建库" : "全部建库";
    }
    var retry = typeof document.getElementById === "function" ? document.getElementById("build-status-retry") : null;
    var unknown = typeof document.getElementById === "function" ? document.getElementById("build-status-unknown") : null;
    if (retry) {
      retry.hidden = false;
      retry.disabled = noSources || Boolean(state.buildStatusCheckRequested && (state.sourcesLoading || state.sourceBuildStatusBatch || state.refreshPollInFlight));
    }
    if (unknown) {
      unknown.hidden = !state.buildStatusCheckRequested || noSources;
      unknown.textContent = unknownReasons.length
        ? "状态尚未确认：" + unknownReasons.slice(0, 5).join("；") + (unknownReasons.length > 5 ? "；另有 " + (unknownReasons.length - 5) + " 项" : "") + "。"
        : (checked && unfinishedIds.length ? "按最近检查结果，有 " + unfinishedIds.length + " 个来源可继续建库。" :
          (checked && known ? "已检查，未发现需要继续的建库任务。新来源可在对应卡片点“开始建库”。" : "建库状态尚未确认，请检查后重试。"));
    }
    els.refreshLibrary.disabled = !state.sources.length || state.refreshRunning;
  }

  function retryBuildStatus() {
    if (state.sourceBuildStatusBatch) return;
    state.buildStatusCheckRequested = true;
    if (state.sourcesLoadFailed || !state.sourcesLoaded) {
      loadSources().then(function () { if (!state.sourcesLoadFailed) retryBuildStatus(); });
      return;
    }
    state.sourceBuildStatusError = null;
    var version = state.sourcesRequestVersion, epoch = state.sourceBuildRevision;
    var paths = sourcePathsCoverSources() ? Promise.resolve() : loadSourcePaths(true);
    state.sourceBuildStatusBatch = paths.then(function () {
      if (!sourcePathsCoverSources()) throw new Error("来源路径信息不可用");
      return request("/sources");
    }).then(function (result) {
      if (version !== state.sourcesRequestVersion || epoch !== state.sourceBuildRevision) return;
      var rows = result.body && result.body.sources;
      if (!Array.isArray(rows) || !state.sources.every(function (source) {
        var row = rows.find(function (item) { return String(item.source_id) === String(source.source_id); });
        return row && row.root_path === state.sourcePathsById[String(source.source_id)] && row.progress;
      })) throw new Error("来源列表或进度已变化");
      rows.forEach(function (row) { state.sourceBuildProgress[String(row.source_id)] = row.progress; });
      if (els.sourcesList && els.views && els.views.sources && !els.views.sources.hidden) {
        rows.forEach(function (row) { updatePrimarySourceActions(row.source_id, row.progress); });
      }
    }).catch(function (failure) {
      if (version === state.sourcesRequestVersion && epoch === state.sourceBuildRevision) state.sourceBuildStatusError = safeText(describe(failure));
    }).finally(function () {
      state.sourceBuildStatusBatch = null;
      updateGlobalRefreshActions();
    });
    pollRefresh();
    updateGlobalRefreshActions();
  }

  function continueCheckedBuild() {
    if (state.buildContinueSubmitting) return;
    var feedback = document.getElementById("build-continue-error");
    if (feedback) { feedback.hidden = true; feedback.textContent = ""; }
    updateGlobalRefreshActions();
    var ids = state.buildContinueSourceIds.slice();
    if (els.buildAllLibrary.hidden || els.buildAllLibrary.disabled || !ids.length) {
      setStatus(els.refreshStatus, "建库范围尚未确认，请先检查建库状态。", "error");
      return;
    }
    var version = state.sourcesRequestVersion;
    var paths = {};
    ids.forEach(function (id) { paths[String(id)] = state.sourcePathsById[String(id)]; });
    var offset = 0;
    state.buildContinueSubmitting = true;
    els.buildAllLibrary.disabled = true;
    function submitNext() {
      if (offset >= ids.length) {
        state.buildContinueSubmitting = false;
        updateGlobalRefreshActions();
        return;
      }
      var remainingValid = state.sourcesRequestVersion === version && state.sourcePathsLoaded && ids.slice(offset).every(function (id) {
        return state.sources.some(function (source) { return Number(source.source_id) === id; }) &&
          state.sourcePathsById[String(id)] === paths[String(id)];
      });
      if (!remainingValid) {
        state.buildContinueSubmitting = false;
        updateGlobalRefreshActions();
        var changedMessage = "来源列表已变化，已提交 " + offset + " 个来源；其余来源请重新检查后再继续。";
        if (feedback) { feedback.textContent = changedMessage; feedback.hidden = false; }
        else setStatus(els.refreshStatus, changedMessage, "error");
        return;
      }
      var batch = ids.slice(offset, offset + 64);
      refreshLibrary(batch, "build", function (ok) {
        if (!ok) {
          state.buildContinueSubmitting = false;
          updateGlobalRefreshActions();
          var failureMessage = "本批提交结果尚未确认，之前已确认提交 " + offset + " 个来源；请先核对任务状态，避免重复提交。";
          if (feedback) { feedback.textContent = failureMessage; feedback.hidden = false; }
          else setStatus(els.refreshStatus, failureMessage, "error");
          return;
        }
        offset += batch.length;
        Promise.resolve().then(submitNext);
      });
    }
    submitNext();
  }

  function updateSourceActions(container) {
    var status = state.refreshStatus;
    Array.prototype.forEach.call(container.querySelectorAll("[data-pause-source]"), function (button) {
      if (!button.hasAttribute("data-pause-source")) return;
      var sourceId = Number(button.getAttribute("data-pause-source"));
      var active = state.refreshRunning && status.mode === "build" &&
        ["COMPLETE", "PARTIAL_FAILED", "FAILED"].indexOf(status.state) < 0 &&
        Array.isArray(status.source_ids) && status.source_ids.length === 1 &&
        Number(status.source_ids[0]) === sourceId;
      button.hidden = !active;
      var pauseState = status.pause_state || "RUNNING";
      button.disabled = !active || pauseState === "PAUSING" || Boolean(state.refreshPausePending);
      button.textContent = pauseState === "PAUSED" ? "继续建库" :
        (pauseState === "PAUSING" ? "正在暂停…" : "暂停建库");
    });
    Array.prototype.forEach.call(
      container.querySelectorAll("[data-build], [data-refresh], [data-scan], [data-delete]"),
      function (button) {
        var sourceId = Number(button.getAttribute("data-build"));
        if (!button.hasAttribute("data-build")) {
          button.disabled = state.refreshRunning;
          return;
        }
        var queued = (status.pending_builds || []).some(function (ids) {
          return ids.indexOf(sourceId) >= 0;
        });
        var active = state.refreshRunning && status.mode === "build" &&
          (!status.source_ids || status.source_ids.indexOf(sourceId) >= 0);
        button.disabled = active || queued;
        button.textContent = queued ? "已排队" : (active ? "正在建库" :
          button.getAttribute("data-build-label"));
      }
    );
  }

  //: P4-02Y-I §3: the enrichment rows of a source card and their three honest words.
  var ENRICHMENT_LABELS = [
    ["taken_time", "拍摄时间"],
    ["gps", "定位信息"],
    ["place", "地点"],
    ["face", "人物"],
    ["ocr", "文字识别"],
  ];
  var STAGE_STATE_TEXT = {
    NOT_STARTED: "未开始",
    PENDING: "待处理",
    IN_PROGRESS: "处理中",
    COMPLETE: "完成",
    BLOCKED: "受阻",
    UNAVAILABLE: "不可用",
  };
  var SEMANTIC_STATE_TEXT = {
    UNBUILT: "未建库",
    NO_IMAGES: "已扫描，无可索引图片",
    UNINDEXABLE: "无法建立画面搜索索引",
    BUILDING: "正在建立画面搜索索引",
    SEARCHABLE: "✓ 可以语义搜索",
    UNAVAILABLE: "语义通道不可用",
  };

  function ocrProgressText(stage) {
    var notes = [];
    if (Number(stage.succeeded) > 0) {
      notes.push("已识别 " + String(stage.succeeded) + " 张");
    }
    if (Number(stage.failed) > 0) {
      notes.push(String(stage.failed) + " 张识别失败");
    }
    if (Number(stage.blocked) > 0) {
      notes.push(String(stage.blocked) + " 张受阻");
    }
    if (stage.running != null && stage.queued != null && stage.retry_wait != null) {
      if (Number(stage.running) > 0) notes.push(String(stage.running) + " 张正在识别");
      if (Number(stage.queued) > 0) notes.push(String(stage.queued) + " 张排队中");
      if (Number(stage.retry_wait) > 0) notes.push(String(stage.retry_wait) + " 张等待重试");
    } else if (Number(stage.pending) > 0) {
      notes.push(String(stage.pending) + " 张等待处理或执行");
    }
    if (Number(stage.unattempted) > 0) {
      notes.push(String(stage.unattempted) + " 张待处理");
    }
    if (Number(stage.fallback_ordered) > 0) {
      notes.push("可能 GPU 故障转 CPU " + String(stage.fallback_ordered) + " 张（按任务时间推测）");
    }
    if (Number(stage.fallback_uncertain) > 0) {
      notes.push("存在 GPU 故障和 CPU 任务，无法确认是否兜底");
    }
    var label = stage.state === "IN_PROGRESS" ? "进行中" :
      (stage.state === "PENDING" ? "待处理" :
        (stage.state === "BLOCKED" ? "受阻" :
          (stage.state === "COMPLETE" ? "已处理" :
            (STAGE_STATE_TEXT[stage.state] || String(stage.state)))));
    return notes.length ? label + "（" + notes.join("，") + "）" : label;
  }

  function semanticProgressText(progress) {
    var semantic = progress && progress.stages ? progress.stages.semantic : null;
    if (!semantic) {
      return "未知";
    }
    if (semantic.total === 0 && semantic.confirmed === 0) {
      return semantic.state === "NO_IMAGES" ? "0 / 0（无可索引图片）" : "尚未开始";
    }
    var text = (semantic.confirmed == null ? "未知" : String(semantic.confirmed)) + " / " + (semantic.total == null ? "未知" : String(semantic.total));
    var notes = [];
    if (Number(semantic.failed) > 0) {
      notes.push(String(semantic.failed) + " 张当前有效照片编码失败");
    }
    if (Number(semantic.queued) > 0) {
      notes.push(String(semantic.queued) + " 项排队中");
    }
    return notes.length ? text + "（" + notes.join("，") + "）" : text;
  }

  function semanticStateText(progress) {
    var semantic = progress && progress.stages ? progress.stages.semantic : null;
    if (!semantic || !semantic.state) {
      return "未知";
    }
    if (semantic.reason) {
      return (SEMANTIC_STATE_TEXT[semantic.state] || String(semantic.state)) +
        "（" + String(semantic.reason) + "）";
    }
    // A refused image never becomes searchable and never blocks the rest (P4-02Y's own rule),
    // but the card must not promise a bare "可以搜索" while hiding it (review F1).
    if (semantic.state === "SEARCHABLE" && Number(semantic.failed) > 0) {
      return "✓ 可以搜索，" + String(semantic.failed) + " 张当前有效照片编码失败";
    }
    if (semantic.state === "UNINDEXABLE") {
      return (
        "无法建立画面搜索索引：" + String(semantic.total) +
        " 张当前有效照片编码失败（检查文件或模型后重试）"
      );
    }
    return SEMANTIC_STATE_TEXT[semantic.state] || String(semantic.state);
  }

  //: Which action a source card offers. ``build`` never-built, ``continue`` durable backlog
  //: left (semantic incomplete or an enrichment stage with unfinished jobs), ``refresh`` the
  //: daily incremental pass of an already built source.
  function sourceActionMode(progress) {
    if (!progress || !progress.stages) {
      return "build";
    }
    var semantic = progress.stages.semantic || {};
    if (progress.classification && ["PARTIAL", "RECHECK_REQUIRED"].indexOf(progress.classification.state) >= 0) return "continue";
    if (!progress.built || semantic.state === "UNBUILT" || semantic.state === "UNAVAILABLE") {
      return "build";
    }
    if (semantic.state === "BUILDING") {
      return "continue";
    }
    var names = Object.keys(progress.stages);
    for (var index = 0; index < names.length; index += 1) {
      var stage = progress.stages[names[index]];
      if (stage && stage.state === "IN_PROGRESS") {
        return "continue";
      }
      if (names[index] === "ocr" && stage && stage.state === "PENDING" &&
          stage.runtime_available !== false && Number(stage.unattempted) > 0) {
        return "continue";
      }
    }
    return "refresh";
  }

  function renderSourceOptions() {
    var current = String(state.browse.sourceId || "");
    els.browseSource.textContent = "";
    var all = element("option", null, "全部来源");
    all.value = "";
    els.browseSource.appendChild(all);
    state.sources.forEach(function (source) {
      var label = source.display_name + " · #" + source.source_id;
      if (source.volume_hint) {
        label += " · " + safeText(source.volume_hint);
      }
      var option = element("option", null, label);
      option.value = String(source.source_id);
      els.browseSource.appendChild(option);
    });
    if (current && state.sourcesLoaded && !state.sourcesLoadFailed && !state.sources.some(function (source) { return String(source.source_id) === current; })) {
      var missing = element("option", null, "来源不可用 · #" + current); missing.value = current; els.browseSource.appendChild(missing);
      var folderStatus = document.getElementById("browse-folder-status"); if (folderStatus && state.browse.mode === "folder") folderStatus.textContent = "当前来源不可用，请选择其他来源。";
    }
    els.browseSource.value = current;
    updateBrowseScope();
  }

  function updateSearchScopeAction() {
    if (!els.searchScopeAction || !els.views || state.detailRouteActive) {
      if (els.setSearchScopeAction) els.setSearchScopeAction(null, "");
      return;
    }
    if (els.views.photoCollection && !els.views.photoCollection.hidden && state.photoCollections.collection) {
      var collection = state.photoCollections.collection;
      els.setSearchScopeAction({kind:"photo_collection", photo_collection_id:Number(collection.collection_id),
        instance_token:String(collection.instance_token), revision:Number(collection.revision), name:String(collection.name)}, "照片合集");
      return;
    }
    if (!state.sourcesLoaded || els.views.browse.hidden) {
      if (els.setSearchScopeAction) els.setSearchScopeAction(null, "");
      return;
    }
    if (state.browse.scope === "favorites") {
      els.setSearchScopeAction({ kind: "favorites" }, "收藏");
      return;
    }
    var source = state.sources.find(function (item) {
      return String(item.source_id) === String(state.browse.sourceId);
    });
    els.setSearchScopeAction(source ? { kind: "source", source_id: Number(source.source_id), name: String(source.display_name || "来源") } : null, "来源");
  }

  function updateBrowseScope() {
    if (!els.browseScope) {
      return;
    }
    var selected = state.sources.find(function (source) {
      return String(source.source_id) === String(state.browse.sourceId);
    });
    els.browseScope.hidden = !selected;
    text(
      els.browseScopeName,
      selected ? "当前仅查看「" + selected.display_name + " · #" + selected.source_id + "」" : ""
    );
  }

  function setBrowseScope(scope) {
    var next = scope === "favorites" ? "favorites" : "all";
    if (state.browse.scope === next) return;
    if (state.browse.photoSelection) state.browse.photoSelection.reset();
    state.browse.scope = next;
    state.browse.sourceId = "";
    state.browse.captureFrom = "";
    state.browse.captureTo = "";
    state.browse.advanced = {};
    state.browse.dateDraftDirty = false;
    state.browse.favoritesRevision = null;
    state.browse.loaded = false;
    state.browse.cursor = null;
    state.browse.hasMore = false;
    state.browse.returnContext = null;
    state.browse.returnPending = false;
    if (els.browseSource) els.browseSource.value = "";
    if (els.browseCaptureFrom) els.browseCaptureFrom.value = "";
    if (els.browseCaptureTo) els.browseCaptureTo.value = "";
    ["video-codec", "resolution"].forEach(function (name) { var control = document.getElementById("browse-" + name); if (control) control.value = "all"; });
    ["duration-min", "duration-max"].forEach(function (name) { var control = document.getElementById("browse-" + name); if (control) control.value = ""; });
    updateAdvancedSummary();
    var favorites = next === "favorites";
    if (els.browseTitle) text(els.browseTitle, favorites ? "我的收藏" : "全部照片");
    if (els.browseTimePolicy) els.browseTimePolicy.hidden = favorites || state.browse.mode === "random";
    if (els.browseModeControls) els.browseModeControls.hidden = favorites;
    if (els.favoritesOrderLabel) els.favoritesOrderLabel.hidden = !favorites;
    if (els.favoritesOrder) { els.favoritesOrder.hidden = !favorites; els.favoritesOrder.value = state.browse.favoritesOrder; }
    if (els.photoSelectionWrap) els.photoSelectionWrap.hidden = !favorites && state.browse.mode === "random";
    if (els.favoritesReload) els.favoritesReload.hidden = !favorites;
    if (els.browseControls) els.browseControls.hidden = favorites;
    if (els.browseScope) els.browseScope.hidden = favorites;
    if (els.browseTimelineNote) els.browseTimelineNote.hidden = favorites || state.browse.mode !== "timeline";
    if (els.browseTimeline) els.browseTimeline.hidden = favorites || state.browse.mode !== "timeline";
    if (els.browseListView) els.browseListView.hidden = false;
    if (state.browse.pager) state.browse.pager.setEnabled(!favorites && state.browse.mode === "random");
    updateSearchScopeAction();
  }

  function startScan(sourceId) {
    var scanGeneration = ++state.scanStartGeneration;
    setStatus(els.sourcesStatus, "正在请求扫描…");
    request("/sources/" + encodeURIComponent(sourceId) + "/scan", { method: "POST" })
      .then(function (result) {
        if (scanGeneration < state.scanAcceptedGeneration) return;
        state.scanAcceptedGeneration = scanGeneration;
        var body = result.body || {};
        setStatus(
          els.sourcesStatus,
          "完整校验扫描已排队（scan #" + body.scan_id + "，job #" + body.job_id + "）"
        );
        pollJob(sourceId, body.job_id);
      })
      .catch(function (failure) {
        if (scanGeneration !== state.scanStartGeneration) return;
        setStatus(els.sourcesStatus, "扫描请求失败：" + describe(failure), "error");
      });
  }

  function updateFirstUseGuide() {
    var guide = document.getElementById("first-use-guide");
    if (!guide) return;
    // A registered source indicates the initial setup has already begun, even
    // when optional models are missing or a different search model is active.
    if (state.sourcesLoaded && !state.sourcesLoadFailed && !state.firstUseGuideInitialized) {
      if (state.sources.length === 0) guide.open = true;
      state.firstUseGuideInitialized = true;
    }
    if (!state.embeddingManagementStatus) return;
    var setup = state.embeddingManagementStatus.first_run_models;
    if (!state.firstUseModelGuideInitialized && setup) {
      var qwen = setup.components && setup.components.qwen;
      if (!state.embeddingManagementStatus.active_profile && qwen && qwen.state === "missing") guide.open = true;
      state.firstUseModelGuideInitialized = true;
    }
    var components = setup && setup.components || {};
    var states = [components.qwen && components.qwen.state, components.ocr && components.ocr.state, components.face && components.face.state];
    var status = document.getElementById("first-use-model-status");
    if (status) {
      var labels = {missing: "缺失", present_unverified: "存在但待校验", installed_unverified: "已安装，运行环境未验证", weights_validated_at_install: "权重安装时校验通过，运行环境未验证"};
      status.textContent = "模型状态：Qwen " + (labels[states[0]] || "待确认") + "；OCR " + (labels[states[1]] || "待确认") + "；Face " + (labels[states[2]] || "待确认") + "。在解压目录运行 Setup-AI-Models.cmd 可准备缺失项。";
    }
  }

  // -------------------------------------------------------------------- refresh
  // P4-02Y: the one-click fast refresh of the whole library (or of the named sources).
  // It is an additive entry next to "扫描": the status text distinguishes the stage the
  // server reports, so "可搜索" is shown as soon as the new content is really searchable.
  var REFRESH_STATE_TEXT = {
    IDLE: "尚未刷新",
    SCANNING: "正在扫描照片",
    INDEXING: "正在建立画面搜索索引",
    SEARCH_READY: "可搜索：新增内容已进入搜索",
    ENRICHING: "正在整理照片信息",
    COMPLETE: "建库完成",
    PARTIAL_FAILED: "建库部分完成（部分增强未完成）",
    FAILED: "建库失败",
  };
  //: P4-02Y-I §1/§2: the first build of one source. The card calls it "开始建库"; the server
  //: runs the same additive refresh entry in its ``build`` mode.
  var REFRESH_MODE_TEXT = {
    build: "开始建库",
    refresh: "刷新图库",
  };
  //: Why a refresh could not call itself search ready (``search_ready_basis``). A terminal
  //: "刷新失败" without a reason is exactly the kind of state the source card was fixed to
  //: avoid, so the run line names the gate it stopped at (review F3 of the P4-02Y-I
  //: re-review).
  var SEARCH_GATE_TEXT = {
    "semantic-backlog": "还有画面搜索索引项待处理",
    "semantic-confirmed-nothing": "没有图片能建立画面搜索索引",
    "semantic-nothing-to-index": "无需建立画面搜索索引（没有可索引图片）",
    "semantic-pending": "画面搜索索引尚未确认完成",
    GENERATION_NOT_PUBLISHED: "该向量空间还没有任何已发布的图像索引",
    MANIFEST_UNCONFIGURED: "未配置语义模型",
    MODEL_UNAVAILABLE: "无法加载图像编码器",
    MODEL_LOAD_FAILED: "图像编码器加载失败",
    EMBEDDING_MODEL_UNAVAILABLE: "语义模型尚未准备好",
    MODEL_RESOURCE_RELEASE_FAILED: "模型资源尚未安全释放，后续识别已暂停",
    ACTIVE_PROFILE_SPACE_MISMATCH: "活动搜索档案与本模型的向量空间不一致",
    "projection-lagging": "搜索投影尚未追赶完成",
  };
  var REFRESH_ACTIVITY_TITLE = {
    scanning: "正在扫描照片",
    semantic: "正在建立画面搜索索引",
    face: "正在人脸识别",
    ocr: "正在识别照片文字",
    enrichment: "正在整理照片信息",
  };
  var REFRESH_DETAIL_TEXT = {
    preparing_scan: "准备扫描",
    listing_files: "检查照片文件",
    hashing_files: "确认照片内容",
    preparing_index: "同步搜索索引",
    processing_live_photos: "处理实况照片",
    processing_video: "处理视频",
    final_checks: "最终检查",
    classifying_images: "整理待建库照片",
    rechecking_images: "复核待编码照片",
    loading_model: "加载模型",
    waiting_model: "等待模型资源",
    encoding_images: "图片编码",
    processing_faces: "检测和识别人脸",
    recognizing_text: "识别照片文字",
    generating_thumbnails: "生成缩略图",
    organizing_taken_time: "整理拍摄时间",
    organizing_places: "整理地点信息",
    processing_images: "整理照片信息",
    preparing_enrichment: "准备整理照片信息",
  };

  function refreshAgeText(status) {
    var observed = Number(
      status && status.progress_updated_at_ms
    );
    if (!isFinite(observed) || observed <= 0) return "暂未报告";
    var age = Math.max(0, Date.now() - observed);
    if (age < 10000) return "刚刚更新";
    if (age < 60000) return Math.floor(age / 1000) + " 秒前";
    if (age < 3600000) return Math.floor(age / 60000) + " 分钟前";
    return Math.floor(age / 3600000) + " 小时前";
  }

  function classificationInvalidationText(progress) {
    return progress.save_failed ? "保存分类进度失败，当前进度需要重新确认。" : "图库内容已变化，当前分类进度需要重新确认，可继续建库。";
  }

  function refreshActivityText(status) {
    var activity = status && status.activity;
    if (status && status.running && status.worker_alive === false) {
      return ["后台线程已退出，但状态仍标记为运行中，状态异常"];
    }
    if (!activity || typeof activity !== "object") {
      if (!status || !status.running) return null;
      var fallbackTitle = status.pause_state === "PAUSED" ? "已暂停" :
        (status.pause_state === "PAUSING" ? "正在暂停…" : (REFRESH_STATE_TEXT[status.state] || "正在运行"));
      var fallback = [fallbackTitle, "最近进度：" + refreshAgeText(status)];
      if (status.pause_state === "PAUSING") fallback.push("正在等待当前建库操作到达安全暂停点。");
      if (status.pause_state !== "PAUSED" && status.pause_state !== "PAUSING" &&
          Number(status.progress_updated_at_ms) > 0 && Date.now() - Number(status.progress_updated_at_ms) >= 30000) {
        fallback.push("暂未报告新的处理进度，请检查运行状态。");
      }
      return fallback;
    }
    var waiting = activity.waiting_reason === "MODEL_RESOURCE";
    var title = status.pause_state === "PAUSED" ? "已暂停" :
      (status.pause_state === "PAUSING" ? "正在暂停…" :
        (waiting ? "正在等待模型资源" : (REFRESH_ACTIVITY_TITLE[activity.phase] || "")));
    if (!title) return null;
    var lines = [title];
    var currentOperation = "";
    if (status.pause_state === "PAUSING" || (!waiting && status.pause_state !== "PAUSED" &&
        (activity.phase === "face" || (status.mode === "build" && activity.phase === "semantic" && activity.current_operation)))) {
      var operationText = {
        reading_candidate_page: "正在读取当前批次的候选照片。",
        checking_image_format: "正在检查当前照片格式。",
        checking_video_poster: "正在检查视频封面。",
        checking_alternate_location: "正在检查照片副本。",
        registering_candidates: "正在登记当前批次的待编码任务。",
        marking_source_built: "正在记录来源的建库状态。",
        counting_backlog: "正在统计画面索引覆盖和待处理任务。",
        resolving_source: "正在确认照片位置。", hashing_source: "正在校验照片内容。",
        decoding_image: "正在解码原图。", loading_model: "正在加载人脸模型。",
        detecting_faces: "正在检测人脸。", aligning_face: "正在人脸对齐。",
        recognizing_face: "正在提取人脸特征。", building_result: "正在整理识别结果。",
        submitting_result: "正在提交识别结果。"
      };
      currentOperation = operationText[activity.current_operation];
      if (currentOperation) lines.push("当前操作：" + currentOperation);
      else if (status.pause_state === "PAUSING") lines.push("正在等待当前建库操作到达安全暂停点。");
      var operationStarted = Number(activity.operation_started_at_ms);
      if (currentOperation && isFinite(operationStarted) && operationStarted > 0) {
        var operationSeconds = Math.max(0, Math.floor((Date.now() - operationStarted) / 1000));
        lines.push("当前操作已持续：" + (operationSeconds >= 60 ? Math.floor(operationSeconds / 60) + " 分 " : "") + (operationSeconds % 60) + " 秒");
      }
    }
    var faceWork = activity.phase === "face" && ({
      checking_faces: "核对已有人脸识别结果",
      publishing_faces: "写入人脸索引",
      associating_faces: "匹配人物归属",
      republishing_faces: "更新归组后的人脸索引"
    })[activity.work_state];
    var detail = faceWork || REFRESH_DETAIL_TEXT[activity.detail] || "";
    if (!waiting && detail) lines.push("当前阶段：" + detail);
    var cp = status.mode === "build" && activity.phase === "semantic" && activity.detail === "classifying_images" && activity.classification_progress && typeof activity.classification_progress === "object" ? activity.classification_progress : null;
    if (cp && cp.invalidated) {
      lines.push(classificationInvalidationText(cp));
    } else if (cp) {
      lines.push("累计已检查：" + Number(cp.checked_total));
      lines.push("本轮检查：" + Number(cp.checked_this_run));
      lines.push("已保存进度：" + Number(cp.checked_saved));
      lines.push("已登记候选：" + Number(cp.registered_total));
      if (Number(cp.pending_registration) > 0) lines.push("待登记候选：" + Number(cp.pending_registration));
      if (Number(cp.excluded_total) > 0) lines.push("不支持或异常：" + Number(cp.excluded_total));
      if (cp.recheck_required) lines.push("检测到图库内容变化，正在重新核对必要范围。");
      else if (cp.resumed) lines.push("已恢复上次建库进度。");
    }
    var completed = Number(activity.completed);
    var total = Number(activity.total);
    if (!cp && isFinite(completed) && activity.completed !== null && activity.completed !== undefined) {
      var countLabel = faceWork && activity.metric === "visited" ? "已检查照片：" :
        activity.metric === "visited" ? "已遍历资产：" :
        (activity.detail === "preparing_index" ? "已处理索引队列：" :
        (activity.detail === "processing_live_photos" ? "已检查位置：" :
        ((activity.detail === "classifying_images" || activity.detail === "rechecking_images") ? "已检查：" :
        (activity.detail === "encoding_images" ? "画面索引覆盖：" : (activity.phase === "face" ? "本轮已执行：" : "已完成：")))));
      lines.push(countLabel + completed + (activity.phase !== "face" && isFinite(total) && total > 0 ? " / " + total : ""));
      if (activity.phase === "face" && isFinite(total) && total > 0) lines.push("候选照片：" + total);
      if (activity.phase === "face" && activity.current_task > 0) lines.push("当前任务：第 " + Number(activity.current_task) + " 个执行任务");
      if (activity.phase === "face" && activity.succeeded != null) lines.push("任务状态（该类型，最近统计）：成功 " + Number(activity.succeeded) + "，失败 " + Number(activity.failed || 0) + "，受阻 " + Number(activity.blocked || 0) + "，重试 " + Number(activity.retrying || 0) + "，待处理 " + Number(activity.pending || 0));
      if (activity.detail === "classifying_images") {
        if (activity.candidates != null) lines.push("待编码：" + Number(activity.candidates));
        if (activity.excluded != null) lines.push("不支持或异常：" + Number(activity.excluded));
      }
    }
    if (activity.detail === "encoding_images") {
      if (activity.run_confirmed != null) lines.push("本轮目标已确认" + (activity.confirmed_incomplete ? "（统计不完整）" : "") + "：" + Number(activity.run_confirmed));
      if (activity.processed != null) lines.push("本轮已处理任务：" + Number(activity.processed));
      if (activity.current_task > 0) lines.push("正在处理本批第 " + Number(activity.current_task) + " 项" +
        (activity.batch_total > 0 ? " / " + Number(activity.batch_total) : ""));
      if (activity.work_state === "confirming" && !currentOperation && !waiting && status.pause_state !== "PAUSED") lines.push("正在写入和确认索引");
      if (activity.pending != null) lines.push("待处理（最近统计）：" + Number(activity.pending));
      if (activity.failed != null && Number(activity.failed) > 0) lines.push("失败或受阻（最近统计）：" + Number(activity.failed));
    }
    if (activity.phase === "scanning" && activity.source_id != null) {
      var currentSource = state.sources.find(function (source) { return String(source.source_id) === String(activity.source_id); });
      var currentName = currentSource && currentSource.display_name ? safeText(currentSource.display_name) : "来源 #" + String(activity.source_id);
      lines.push("当前扫描来源：" + currentName);
    }
    if (cp && activity.source_total > 1 && activity.source_id != null) {
      var currentClassificationSource = state.sources.find(function (source) { return String(source.source_id) === String(activity.source_id); });
      lines.push("当前分类来源：" + (currentClassificationSource && currentClassificationSource.display_name ? safeText(currentClassificationSource.display_name) : "来源 #" + String(activity.source_id)));
    }
    if (activity.source_index && activity.source_total) {
      lines.push("来源进度：" + activity.source_index + " / " + activity.source_total);
    }
    var stageStart = Number(activity.started_at_ms);
    if (isFinite(stageStart) && stageStart > 0) {
      var stageSeconds = Math.max(0, Math.floor((Date.now() - stageStart) / 1000));
      lines.push("阶段耗时：" + (stageSeconds >= 60 ? Math.floor(stageSeconds / 60) + " 分 " : "") + (stageSeconds % 60) + " 秒");
    }
    var rate = Number(activity.rate_per_second), rateAt = Number(activity.rate_at_ms);
    if (!waiting && !(cp && cp.invalidated) && activity.work_state !== "confirming" && status.running && status.pause_state !== "PAUSED" && status.pause_state !== "PAUSING" &&
        isFinite(rate) && rate > 0 && rateAt > 0 && Date.now() - rateAt < 30000) {
      lines.push((activity.detail === "encoding_images" ? "任务处理速度：" : "速度：") + (rate < 10 ? rate.toFixed(1) : Math.round(rate)) + (activity.metric === "visited" || activity.detail === "encoding_images" || activity.detail === "preparing_index" ? " 项/秒" : (activity.detail === "processing_video" ? " 个/秒" : " 张/秒")));
    }
    lines.push("最近进度：" + refreshAgeText(status));
    if (waiting && status.pause_state !== "PAUSING" && status.pause_state !== "PAUSED") {
      lines.push("后台任务暂时让出资源，等待后继续。");
    } else if (
      status.running && status.pause_state !== "PAUSED" && status.pause_state !== "PAUSING" &&
      Number(status.progress_updated_at_ms) > 0 &&
      Date.now() - Number(status.progress_updated_at_ms) >= 30000
    ) {
      if (currentOperation && operationStarted > 0 && Date.now() - operationStarted < 30000) {
        return lines;
      } else if (currentOperation) {
        lines.push("当前操作尚未返回，暂未报告新的处理进度。");
        if (activity.phase === "face" && Number(activity.task_started_at_ms) > 0 && Date.now() - Number(activity.task_started_at_ms) >= 120000)
          lines.push("任务可能超时，或原生调用尚未返回。");
      } else if (faceWork || activity.work_state === "confirming") {
        lines.push("当前步骤超过 30 秒未报告新进度，尚未收到等待原因。");
      } else lines.push("暂未报告新的处理进度，请检查运行状态。");
    }
    return lines;
  }

  function refreshLibrary(sourceIds, mode, onResult) {
    if (!sourceIds && !state.sources.length) {
      setStatus(els.refreshStatus, "还没有照片来源。请先展开“添加照片文件夹”登记来源，再建库或同步。", "error");
      updateGlobalRefreshActions();
      if (onResult) onResult(false);
      return;
    }
    var timer = state.refreshTimer;
    if (timer !== null) {
      clearTimeout(timer);
      state.refreshTimer = null;
    }
    state.refreshStatusRevision += 1;
    var requested = mode === "build" ? "build" : "refresh";
    state.refreshRenderKey = null;
    setStatus(els.refreshStatus, "正在请求" + REFRESH_MODE_TEXT[requested] + "…");
    var body = {
      mode: requested,
      face_profile: "source_detail",
    };
    if (sourceIds) {
      body.source_ids = sourceIds;
    }
    state.sourceStatisticsStartPending += 1;
    markSourceStatisticsStale();
    request("/library/refresh", { method: "POST", body: body })
      .then(function (result) {
        state.sourceStatisticsStartPending -= 1;
        state.refreshStatusRevision += 1;
        var status = result.body || {};
        var sameActiveBuild = status.running && status.mode === "build" &&
          (sourceIds
            ? Array.isArray(status.source_ids) && sourceIds.every(function (id) {
              return status.source_ids.indexOf(id) >= 0;
            })
            : status.source_ids === null);
        if (!status.accepted && !status.queued && !sameActiveBuild) {
          setStatus(els.refreshStatus, "有任务执行中，请结束后重试。", "error");
          if (onResult) onResult(false);
          if (status.running) pollRefresh();
          return;
        }
        // The task may finish before its first poll; remember the accepted work.
        if (status.accepted || status.queued || status.running) state.sourceStatisticsActive = true;
        if (onResult) onResult(true);
        renderRefresh(status);
        pollRefresh();
      })
      .catch(function (failure) {
        state.sourceStatisticsStartPending -= 1;
        setStatus(els.refreshStatus, "请求失败：" + describe(failure), "error");
        if (onResult) onResult(false);
        // The server may have accepted the task before the response was lost.
        state.sourceStatisticsActive = true;
        pollRefresh();
      });
  }

  function changeBuildPause(sourceId) {
    if (state.refreshPausePending) return;
    var paused = state.refreshStatus.pause_state === "PAUSED";
    state.refreshPausePending = true;
    state.refreshStatusRevision += 1;
    updateSourceActions(els.sourcesList);
    request("/library/refresh/" + (paused ? "resume" : "pause"), {
      method: "POST", body: { source_id: sourceId },
    }).then(function (result) {
      state.refreshPausePending = false;
      state.refreshStatusRevision += 1;
      renderRefresh(result.body || {});
      if (state.refreshRunning) {
        if (state.refreshTimer !== null) clearTimeout(state.refreshTimer);
        state.refreshTimer = null;
        if (state.refreshPollInFlight) state.refreshPollImmediate = true;
        else pollRefresh();
      }
    }).catch(function (failure) {
      state.refreshPausePending = false;
      state.refreshStatusRevision += 1;
      updateSourceActions(els.sourcesList);
      setStatus(els.refreshStatus, (paused ? "继续建库失败：" : "暂停建库失败：") + describe(failure), "error");
      if (state.refreshRunning && state.refreshTimer === null) scheduleRefreshPoll();
    });
  }

  function scheduleRefreshPoll() {
    if (state.refreshTimer !== null) clearTimeout(state.refreshTimer);
    state.refreshTimer = setTimeout(function () {
      state.refreshTimer = null;
      pollRefresh();
    }, state.refreshStatus.pause_state === "PAUSED" ? 5000 :
       (document.hidden || state.currentView !== "sources" ? 3000 : 1000));
  }

  function pollRefresh() {
    if (state.refreshPollInFlight) return;
    state.refreshPollInFlight = true;
    var revision = state.refreshStatusRevision;
    request("/library/refresh")
      .then(function (result) {
        state.refreshPollInFlight = false;
        if (revision !== state.refreshStatusRevision || state.refreshPausePending) {
          if (state.refreshPollImmediate && !state.refreshPausePending) {
            state.refreshPollImmediate = false;
            pollRefresh();
          } else if (state.refreshRunning || state.sourceStatisticsActive) scheduleRefreshPoll();
          return;
        }
        state.refreshPollImmediate = false;
        var body = result.body || {};
        var wasActive = state.sourceStatisticsActive;
        state.sourceStatisticsStatusKnown = true;
        state.refreshStatusReadFailed = false;
        if (body.running && !wasActive) markSourceStatisticsStale();
        state.sourceStatisticsActive = Boolean(body.running);
        renderRefresh(body);
        var finished = body.state === "COMPLETE" ||
          body.state === "PARTIAL_FAILED" ||
          body.state === "FAILED";
        if (body.running) {
          scheduleRefreshPoll();
          return;
        }
        if (state.refreshTimer !== null) clearTimeout(state.refreshTimer);
        state.refreshTimer = null;
        if (finished && state.retentionSyncPending) {
          state.retentionSyncPending = false;
          loadLibraryRetention(true);
        }
        if (finished && (wasActive || Object.keys(state.sourceDetails).length || Object.keys(state.sourceDetailRequests).length || (state.sourceDetailRefreshId && body.refresh_id !== state.sourceDetailRefreshId)) && (!body.refresh_id || body.refresh_id !== state.sourceDetailRefreshId)) {
          state.sourceDetailRefreshId = body.refresh_id || null;
          state.browse.loaded = false;
          // Progress for shared assets can change in any source.
          markSourceStatisticsStale();
          loadSources();
        } else {
          maybeRefreshSourceStatistics();
        }
      })
      .catch(function (failure) {
        state.refreshPollInFlight = false;
        if (revision === state.refreshStatusRevision && !state.refreshPausePending) {
          state.refreshStatusReadFailed = true;
          state.refreshRenderKey = null;
          markSourceStatisticsStale();
          updateGlobalRefreshActions();
          setStatus(els.refreshStatus, "读取刷新进度失败：" + describe(failure), "error");
        }
        // An action or page return may have requested an immediate replacement.
        if (state.refreshPollImmediate && !state.refreshPausePending) {
          state.refreshPollImmediate = false;
          pollRefresh();
        } else if (state.refreshRunning || state.sourceStatisticsActive || !state.sourceStatisticsStatusKnown) scheduleRefreshPoll();
      });
  }

  function refreshBuildScopeText(status) {
    if (status.source_ids === null) return "建库范围：全部来源";
    if (!Array.isArray(status.source_ids) || !status.source_ids.length) return "建库范围：未知";
    var names = status.source_ids.slice(0, 3).map(function (id) {
      var source = state.sources.find(function (item) { return String(item.source_id) === String(id); });
      return source && source.display_name ? safeText(source.display_name) : "来源 #" + String(id);
    });
    return "建库范围：" + names.join("、") + (status.source_ids.length > 3 ? " 等 " + status.source_ids.length + " 个来源" : "");
  }

  function renderRefresh(status) {
    var counters = status.counters || {};
    var sourceRows = Array.isArray(status.sources) ? status.sources : [];
    var sourcesFailed = Number(counters.sources_failed || 0);
    var failedStages = status.failed_stages || [];
    var unfinished = failedStages.indexOf("semantic-backlog") >= 0;
    var refusedAll = failedStages.indexOf("semantic-confirmed-nothing") >= 0;
    var stateText = sourcesFailed > 0
      ? (status.running
        ? "部分来源扫描失败，本轮仍在进行"
        : "部分来源扫描失败（可重试）")
      : (unfinished
        ? "尚未完成建立画面搜索索引（可再次点击继续）"
        : (refusedAll
          ? "当前有效照片编码失败（检查文件或模型后重试）"
          : (REFRESH_STATE_TEXT[status.state] || String(status.state || ""))));
    var activityLines = status.running ? refreshActivityText(status) : null;
    var parts = [];
    var endedActivity = !status.running && status.mode === "build" && status.activity;
    var endedClassification = endedActivity && endedActivity.phase === "semantic" && endedActivity.detail === "classifying_images" && endedActivity.classification_progress;
    var endedSemantic = !status.running && status.mode === "build" && status.stages && status.stages.semantic;
    if (endedClassification && endedClassification.invalidated) parts.push(classificationInvalidationText(endedClassification));
    else if (endedSemantic && endedSemantic.classification_invalidated) parts.push(classificationInvalidationText({}));
    if (status.mode === "build") {
      parts.push("开始建库");
      if (status.running) {
        if (activityLines) activityLines.splice(1, 0, refreshBuildScopeText(status));
        else parts.push(refreshBuildScopeText(status));
      }
    }
    var stateNote = sourcesFailed > 0
      ? (status.running ? "部分来源扫描失败，本轮仍在进行" : "部分来源扫描失败（可重试）")
      : (unfinished
        ? "尚未完成建立画面搜索索引（可再次点击继续）"
        : (refusedAll
          ? "当前有效照片编码失败（检查文件或模型后重试）"
          : ""));
    if (stateNote) {
      parts.push(stateNote);
    } else if (!activityLines) {
      parts.push(stateText);
    }
    state.refreshRunning = Boolean(status.running);
    state.refreshStatus = status;
    updateSourceActions(els.sourcesList);
    updateGlobalRefreshActions();
    if (!status.running && failedStages.length) {
      var failureLabels = {thumbnail:"缩略图", taken_time:"拍摄时间", gps:"定位信息", cn_admin:"地点数据", place_resolver:"地点识别", face:"人物识别", ocr:"文字识别", video:"视频处理", live_photo:"动态照片", semantic:"画面搜索索引", "semantic-content":"照片编码", "semantic-backlog":"画面搜索索引尚未完成", "semantic-confirmed-nothing":"照片编码未成功", cancelled:"任务已取消"};
      parts.push("未完成或失败阶段：" + failedStages.map(function (key) {
        var stage = (status.stages || {})[key] || {};
        var reason = stage.reason ? "（" + safeText(stage.reason) + "）" : "";
        return (failureLabels[key] || safeText(key)) + reason;
      }).join("、"));
    }
    if (status.queued) {
      parts.push("已加入建库队列，当前任务结束后自动开始");
    }
    if ((status.pending_builds || []).length) {
      parts.push("等待建库 " + status.pending_builds.length + " 项");
    }
    if (status.pending_all_build) {
      parts.push("全部建库已排队（执行时包含当时登记的所有来源）");
    }
    var semantic = status.stages && status.stages.semantic ? status.stages.semantic : null;
    if (!activityLines && semantic && semantic.backlog_total !== undefined) {
      parts.push(
        "画面搜索索引 " + String(semantic.backlog_confirmed) + " / " + String(semantic.backlog_total) +
        "（待处理 " + String(semantic.backlog_pending) + "）"
      );
    }
    if (!status.search_ready && status.search_ready_basis) {
      var gate = String(status.search_ready_basis);
      parts.push("原因：" + (SEARCH_GATE_TEXT[gate] || gate));
    }
    var terminal = !status.running &&
      ["COMPLETE", "PARTIAL_FAILED", "FAILED"].indexOf(status.state) >= 0 &&
      Number(counters.sources_requested || 0) > 0;
    if (terminal) {
      parts.push(refreshOutcomeSummary(counters, sourcesFailed, status.mode === "build"));
    }
    var kind = status.state === "FAILED" || sourcesFailed > 0
      ? "error"
      : (status.state === "PARTIAL_FAILED" ? "error" : "");
    var renderKey = JSON.stringify([activityLines, parts, kind, terminal ? sourceRows : null,
      terminal ? counters : null]);
    if (state.refreshRenderKey === renderKey) return;
    setStatus(els.refreshStatus, "", kind);
    state.refreshRenderKey = renderKey;
    if (activityLines || parts.length) {
      els.refreshStatus.hidden = false;
      if (activityLines) {
        var activity = element("div", "refresh-progress");
        activity.appendChild(element("strong", "refresh-progress-title", activityLines[0]));
        activityLines.slice(1).forEach(function (line) {
          activity.appendChild(element("p", "hint", line));
        });
        els.refreshStatus.appendChild(activity);
      }
      if (parts.length) {
        els.refreshStatus.appendChild(element("p", null, parts.join("；")));
      }
    }
    if (terminal && sourceRows.length) {
      var details = element("details", "refresh-details");
      details.appendChild(element("summary", null, "按来源查看明细"));
      if (counters.scan_ms !== undefined) {
        details.appendChild(element("p", "hint", "本轮扫描累计耗时 " + String(counters.scan_ms) + " ms。"));
      }
      var list = element("ul", "refresh-source-results");
      sourceRows.forEach(function (source) {
        list.appendChild(renderRefreshSource(source, counters));
      });
      details.appendChild(list);
      els.refreshStatus.appendChild(details);
    }
  }

  function refreshOutcomeSummary(counters, sourcesFailed, isBuild) {
    var requested = Number(counters.sources_requested || 0);
    var scanned = Number(counters.sources_scanned || 0);
    var added = Number(counters.locations_added || 0);
    var missing = Number(counters.locations_missing || 0);
    var hashed = Number(counters.hash_targets || 0);
    var newAssets = Number(counters.new_assets || 0);
    var rebound = Number(counters.rebound_assets || 0);
    var unchanged = Number(counters.unchanged_reused || 0);
    var changed = added + missing + hashed + newAssets + rebound > 0;
    var action = isBuild ? "扫描" : "同步";
    var line = sourcesFailed
      ? (isBuild ? "已扫描 " : "已同步成功 ") + scanned + "/" + requested +
        " 个来源，另有 " + sourcesFailed + " 个来源" + action + "失败"
      : "已" + action + " " + scanned + "/" + requested + " 个来源";
    if (!changed) {
      line += sourcesFailed
        ? "；已成功" + action + "的来源未发现文件变化"
        : "；未发现文件变化";
      if (counters.enumerated !== undefined) {
        line += "，检查了 " + String(counters.enumerated) + " 个文件位置";
      }
      return line + "。";
    }
    var changes = [];
    if (added) changes.push("新增文件位置 " + added + " 个");
    if (missing) changes.push("变为缺失的位置 " + missing + " 个");
    if (hashed) changes.push("重新校验文件内容 " + hashed + " 个位置");
    if (newAssets) changes.push("真正新内容 " + newAssets + " 个");
    if (rebound) changes.push("重新关联已有内容 " + rebound + " 个");
    line += "；" + changes.slice(0, 5).join("、");
    return line + "。";
  }

  function renderRefreshSource(source, aggregate) {
    var sourceId = Number(source.source_id);
    var identity = state.sources.find(function (item) {
      return Number(item.source_id) === sourceId;
    });
    var name = identity ? safeText(identity.display_name) : "来源 #" + sourceId;
    var failed = String(source.state || "").toUpperCase() === "FAILED";
    var row = element("li", failed ? "error" : "");
    row.appendChild(element("strong", null, String(name)));
    row.appendChild(element("span", null, failed
      ? "：扫描失败（" + refreshFailureLabel(source.code) + "，可重试）"
      : "：扫描完成"));
    var keys = [
      ["enumerated", "检查文件位置"],
      ["unchanged_reused", "未变化并跳过内容校验的位置"],
      ["hash_targets", "重新校验文件内容的位置"],
      ["new_assets", "真正新内容"],
      ["rebound_assets", "重新关联已有内容"],
      ["locations_added", "新增文件位置"],
      ["locations_missing", "本轮新确认缺失的位置"],
      ["content_delta_count", "涉及的内容记录数"],
      ["location_delta_count", "位置状态变化记录数"],
    ];
    if (source.elapsed_ms !== undefined) keys.push(["elapsed_ms", "扫描耗时 ms"]);
    var metrics = [];
    keys.forEach(function (entry) {
      var value = source[entry[0]];
      if (value !== undefined && value !== null) {
        metrics.push(entry[1] + " " + String(value));
      }
    });
    if (!failed && metrics.length === 0) {
      keys.forEach(function (entry) {
        var value = aggregate[entry[0]];
        if (value !== undefined && value !== null) metrics.push(entry[1] + " " + String(value));
      });
    }
    if (metrics.length) row.appendChild(element("span", "hint", "（" + metrics.join("；") + "）"));
    if (source.delta_overflow) {
      row.appendChild(element("span", "hint", "变化明细达到记录上限，实际数量可能更多。"));
    }
    return row;
  }

  function refreshFailureLabel(code) {
    var labels = {
      SOURCE_OFFLINE: "来源暂时不可用",
      ACCESS_DENIED: "访问被拒绝",
      FILE_READ_ERROR: "读取文件失败",
      SOURCE_NOT_FOUND: "来源不存在",
      SCAN_INTERRUPTED: "扫描中断",
    };
    var safeCode = /^[A-Z0-9_]+$/.test(String(code || "")) ? String(code) : "未知错误";
    return labels[safeCode] || "扫描未完成（" + safeCode + "）";
  }

  function deleteSource(source) {
    // P1-05 keeps every absolute local path out of the page: the confirmation names the
    // display name only, exactly like the source list does. The registered root stays in the
    // catalog (and in the input box the user typed it into) and is never read back here.
    var message =
      "删除来源只会移除 PhotoSearch 中的记录，不会删除文件夹中的照片。\n\n" +
      "来源：" + String(source.display_name) + "\n" +
      "确认删除这个来源吗？";
    if (typeof window.confirm !== "function" || !window.confirm(message)) {
      return;
    }
    setStatus(els.sourcesStatus, "正在删除来源…");
    request("/sources/" + encodeURIComponent(source.source_id), { method: "DELETE" })
      .then(function (result) {
        var body = result.body || {};
        state.browse.loaded = false;
        setStatus(
          els.sourcesStatus,
          "已删除来源「" + String(body.display_name || source.display_name) + "」：移除 " +
            String(body.locations_removed === undefined ? 0 : body.locations_removed) +
            " 个位置记录、共享之外 " +
            String(body.assets_orphaned === undefined ? 0 : body.assets_orphaned) +
            " 个仅存于该来源的资产；原始照片 0 修改 / 0 删除。"
        );
        invalidateSourceDetails([source.source_id]);
        delete state.sourceAdvancedOpen[String(source.source_id)];
        return loadSources();
      })
      .catch(function (failure) {
        setStatus(els.sourcesStatus, "删除来源失败：" + describe(failure), "error");
      });
  }

  function progressNode(sourceId) {
    return els.sourcesList.querySelector('[data-progress="' + sourceId + '"]');
  }

  function stopPolling() {
    state.pollGeneration += 1;
    if (state.pollController) state.pollController.abort();
    state.pollController = null;
    if (state.pollTimer !== null) {
      clearTimeout(state.pollTimer);
      state.pollTimer = null;
    }
  }

  function pollJob(sourceId, jobId) {
    stopPolling();
    var generation = state.pollGeneration;
    var url = "/jobs/" + encodeURIComponent(jobId);

    function describeJob(job) {
      var line =
        "扫描状态 " +
        job.state +
        " · 尝试 " +
        job.attempts +
        "/" +
        job.max_attempts +
        " · 进度 " +
        Math.round(Number(job.progress) * 100) +
        "%";
      if (job.last_error_code) {
        line += " · 最近错误 " + job.last_error_code;
      }
      return line;
    }

    function tick() {
      if (generation !== state.pollGeneration) return;
      var controller = new window.AbortController();
      state.pollController = controller;
      request(url, { signal: controller.signal })
        .then(function (result) {
          if (generation !== state.pollGeneration) return;
          state.pollController = null;
          var job = result.body;
          if (!job || Number(job.job_id) !== Number(jobId) || !job.scan ||
              Number(job.scan.source_id) !== Number(sourceId) || job.subject_type !== "scan_run" ||
              job.task_type !== "catalog_scan") {
            throw { code: "JOB_IDENTITY_MISMATCH", message: "扫描任务身份或图库不匹配" };
          }
          var node = progressNode(sourceId);
          if (node && job) {
            text(node, describeJob(job));
          }
          if (job && TERMINAL_JOB_STATES[job.state]) {
            state.pollTimer = null;
            state.browse.loaded = false;
            var summary = "扫描已结束。" + describeJob(job);
            // The refreshed list rebuilds the cards, so the final summary is written
            // back afterwards instead of disappearing with the old progress line.
            markSourceStatisticsStale();
            loadSources().then(function () {
              if (generation !== state.pollGeneration) return;
              var refreshed = progressNode(sourceId);
              if (refreshed) {
                text(refreshed, summary);
              }
            });
            return;
          }
          state.pollTimer = setTimeout(tick, POLL_INTERVAL_MS);
        })
        .catch(function (failure) {
          if (generation !== state.pollGeneration) return;
          state.pollController = null;
          state.pollTimer = null;
          setStatus(els.sourcesStatus, "读取扫描进度失败：" + describe(failure), "error");
        });
    }
    tick();
  }

  function submitSource(event) {
    event.preventDefault();
    var name = els.sourceName.value.trim();
    var root = els.sourceRoot.value.trim();
    els.sourceFormError.hidden = true;
    if (!name || !root) {
      text(els.sourceFormError, "来源名称和照片文件夹都不能为空。");
      els.sourceFormError.hidden = false;
      return;
    }
    setStatus(els.sourcesStatus, "正在添加照片文件夹…");
    request("/sources", {
      method: "POST",
      body: { display_name: name, root_path: root },
    })
      .then(function () {
        els.sourceForm.reset();
        setStatus(
          els.sourcesStatus,
          "照片文件夹已添加。请在新来源卡片点“开始建库”或“建库/补齐”。画面搜索需要可用的模型和已发布的索引。"
        );
        return loadSources();
      })
      .catch(function (failure) {
        var hint = "";
        if (failure.code === "SOURCE_OVERLAP") {
          hint = "该目录与已登记来源重叠；请合并使用，或改用其他照片文件夹。";
        } else if (failure.code === "DATA_ROOT_INSIDE_SOURCE") {
          hint = "程序数据目录位于这个来源内部，请选择别的目录。";
        }
        text(els.sourceFormError, "添加失败：" + describe(failure) + (hint ? "\n" + hint : ""));
        els.sourceFormError.hidden = false;
        setStatus(els.sourcesStatus, "");
      });
  }

  // --------------------------------------------------------------------- browse
  function browseFingerprint() {
    return JSON.stringify({
      source: state.browse.sourceId,
      captureFrom: state.browse.captureFrom,
      captureTo: state.browse.captureTo,
      advanced: Object.assign({}, state.browse.advanced),
      mediaFilters: ["media-type", "video-codec", "duration-min", "duration-max", "resolution"].map(function (name) {
        var control = document.getElementById("browse-" + name); return control ? control.value : "";
      }),
    });
  }

  function persistRandomBrowse() {
    var random = state.browse.random;
    if (!random.batchIds.length && !random.recentIds.length) {
      try { window.sessionStorage.removeItem(RANDOM_BROWSE_KEY); } catch (_error) {}
      return;
    }
    var saved = {
      sourceId: random.sourceId,
      mediaType: document.getElementById("browse-media-type").value,
      batchSize: random.batchSize,
      batchIds: random.batchIds.slice(0, 1000),
      recentIds: random.recentIds.slice(0, 1200),
      loadedPages: Math.min(20, random.loadedPages),
      scrollY: random.scrollY,
      pendingBatch: random.pendingBatch ? {
        sourceId: random.pendingBatch.sourceId,
        requestedCount: random.pendingBatch.requestedCount,
        underfilled: Boolean(random.pendingBatch.underfilled),
        assetIds: random.pendingBatch.assetIds.slice(0, 1000),
      } : null,
      savedAt: Date.now(),
    };
    try { window.sessionStorage.setItem(RANDOM_BROWSE_KEY, JSON.stringify(saved)); } catch (_error) {}
  }

  function readRandomBrowse() {
    try {
      var saved = JSON.parse(window.sessionStorage.getItem(RANDOM_BROWSE_KEY) || "null");
      if (!saved || Date.now() - Number(saved.savedAt || 0) > 30 * 60 * 1000 ||
          !Array.isArray(saved.batchIds) || saved.batchIds.length > 1000 ||
          !Array.isArray(saved.recentIds) || saved.recentIds.length > 1200) return null;
      return saved;
    } catch (_error) { return null; }
  }

  function restoreRandomSnapshot(saved) {
    if (!saved || !Array.isArray(saved.batchIds) || !Array.isArray(saved.recentIds)) return false;
    if ((saved.mediaType || "all") !== document.getElementById("browse-media-type").value) return false;
    var random = state.browse.random;
    random.sourceId = String(saved.sourceId || "");
    random.batchSize = Math.max(1, Math.min(1000, Number(saved.batchSize) || 300));
    random.batchIds = saved.batchIds.map(Number).filter(function (id) { return Number.isSafeInteger(id) && id > 0; }).slice(0, 1000);
    random.recentIds = saved.recentIds.map(Number).filter(function (id) { return Number.isSafeInteger(id) && id > 0; }).slice(0, 1200);
    random.loadedPages = Math.min(20, Math.max(0, Number(saved.loadedPages) || 0));
    random.scrollY = Math.max(0, Number(saved.scrollY) || 0);
    random.pendingBatch = saved.pendingBatch && Array.isArray(saved.pendingBatch.assetIds) &&
      saved.pendingBatch.assetIds.length <= 1000 ? {
        sourceId: String(saved.pendingBatch.sourceId || ""),
        requestedCount: Math.max(1, Math.min(1000, Number(saved.pendingBatch.requestedCount) || random.batchSize)),
        underfilled: Boolean(saved.pendingBatch.underfilled),
        assetIds: saved.pendingBatch.assetIds.map(Number).filter(function (id) { return Number.isSafeInteger(id) && id > 0; }),
      } : null;
    if (random.pendingBatch && !random.pendingBatch.assetIds.length) random.pendingBatch = null;
    random.assets = [];
    random.restorePagesTarget = 0; random.returnAssetId = null;
    random.hasMore = random.loadedPages * PAGE_SIZE < random.batchIds.length;
    state.browse.sourceId = random.sourceId;
    if (els && els.browseSource) els.browseSource.value = random.sourceId;
    return true;
  }

  function updateRandomStatus(message, isError) {
    var random = state.browse.random;
    if (message) {
      random.statusError = isError ? message : "";
      random.emptyNote = "";
    }
    var count = random.batchIds.length;
    text(els.browseRandomCount, count ? "本批抽取 " + count + " 项" +
      (random.skippedCount ? "，已跳过 " + random.skippedCount + " 项" : "") : "");
    var status = random.statusError || message || random.emptyNote || (count
      ? ""
      : "当前范围没有抽取到可浏览的照片或视频。");
    text(els.browseRandomState, status);
    els.browseRandomState.hidden = !status;
    els.browseRandomState.classList.toggle("is-error", Boolean(random.statusError));
    els.browseRandomNext.disabled = random.loading || random.nextInFlight;
    els.browseRandomNext.textContent = random.pendingBatch && !random.loading ? "重试加载" : "换一批";
    els.browseRandomSize.disabled = random.loading || random.nextInFlight || Boolean(random.pendingBatch);
  }

  function activateRandomBrowse() {
    var random = state.browse.random;
    els.browseRandomSize.value = String(random.batchSize || 300);
    if (String(random.sourceId || "") !== String(state.browse.sourceId || "")) {
      resetRandomForSource();
      startRandomBatch(false);
      return;
    }
    if (!random.batchIds.length) {
      els.assetGrid.textContent = "";
      if (window.PhotoScrollPager) window.PhotoScrollPager.setSpacerHeight(els.assetGrid, 0);
      startRandomBatch(false);
      return;
    }
    if (random.assets.length) {
      renderRandomAssets();
      updateRandomStatus();
      if (random.scrollY) window.requestAnimationFrame(function () { window.scrollTo(0, random.scrollY); });
      if (state.browse.pager) state.browse.pager.update();
      return;
    }
    random.restorePagesTarget = Math.max(1, random.loadedPages || 1);
    random.loadedPages = 0;
    random.hasMore = true;
    loadRandomPage(true);
  }

  function resetRandomForSource() {
    var random = state.browse.random;
    random.requestVersion += 1;
    random.sourceId = String(state.browse.sourceId || "");
    random.batchIds = [];
    random.recentIds = [];
    random.loadedPages = 0;
    random.hasMore = false;
    random.assets = [];
    random.skippedCount = 0;
    random.pendingBatch = null;
    random.restorePagesTarget = 0; random.returnAssetId = null;
    random.statusError = "";
    random.emptyNote = "";
    random.loading = false;
    random.nextInFlight = false;
    random.scrollY = 0;
    els.assetGrid.textContent = "";
    if (window.PhotoScrollPager) window.PhotoScrollPager.setSpacerHeight(els.assetGrid, 0);
    persistRandomBrowse();
  }

  function startRandomBatch(_explicitRestart) {
    var random = state.browse.random;
    if (random.loading || random.nextInFlight) return Promise.resolve(false);
    var version = ++random.requestVersion;
    state.browse.requestVersion += 1;
    random.sourceId = String(state.browse.sourceId || "");
    random.batchSize = Math.max(1, Math.min(1000, Math.floor(Number(els.browseRandomSize.value) || 300)));
    var requestedCount = random.batchSize;
    random.loading = true;
    random.nextInFlight = true;
    updateRandomStatus("正在抽取照片…");
    return request("/photo-random-sample", { method: "POST", body: {
      source_id: random.sourceId ? Number(random.sourceId) : null,
      count: requestedCount,
      media_type: document.getElementById("browse-media-type").value,
      recent_ids: random.recentIds.slice(0, 1200),
    } }).then(function (result) {
      if (version !== random.requestVersion || state.browse.mode !== "random") return false;
      var body = result.body || {};
      var ids = Array.isArray(body.asset_ids) ? body.asset_ids.map(Number).filter(function (id) {
        return Number.isSafeInteger(id) && id > 0;
      }) : [];
      ids = Array.from(new Set(ids)).slice(0, 1000);
      random.pendingBatch = { sourceId: random.sourceId, requestedCount: requestedCount,
        underfilled: Boolean(body.underfilled), assetIds: ids };
      if (!ids.length) {
        random.restorePagesTarget = 0; random.returnAssetId = null;
        random.batchIds = [];
        random.assets = [];
        random.loadedPages = 0;
        random.hasMore = false;
        random.skippedCount = 0;
        random.pendingBatch = null;
        els.assetGrid.textContent = "";
        random.loading = false;
        random.nextInFlight = false;
        updateRandomStatus("当前范围没有抽取到可浏览的照片或视频。");
        persistRandomBrowse();
        return true;
      }
      return readRandomPage(0, true, version);
    }).catch(function (failure) {
      if (version !== random.requestVersion || state.browse.mode !== "random") return false;
      random.loading = false;
      random.nextInFlight = false;
      updateRandomStatus("抽取失败：" + describe(failure) + "。点“换一批”重新抽取。", true);
      return false;
    }).finally(function () {
      if (version === random.requestVersion) {
        random.loading = false;
        random.nextInFlight = false;
        updateRandomStatus();
      }
    });
  }

  function renderRandomAssets(visibleThrough) {
    var random = state.browse.random;
    random.visibleThrough = Math.min(random.assets.length, visibleThrough == null ? random.assets.length : visibleThrough);
    els.assetGrid.textContent = "";
    random.assets.slice(0, random.visibleThrough).forEach(function (asset) { els.assetGrid.appendChild(buildTile(asset)); });
    if (window.PhotoFavorites) window.PhotoFavorites.mount(els.assetGrid);
    if (window.PhotoScrollPager) state.browse.recycledCount += window.PhotoScrollPager.trimGrid(els.assetGrid, 500);
    random.hasMore = random.visibleThrough < random.assets.length || random.loadedPages * PAGE_SIZE < random.batchIds.length;
    els.loadMore.hidden = !random.hasMore;
    els.gridSentinel.hidden = !random.hasMore;
  }

  function readRandomPage(pageIndex, replaceBatch, requestVersion) {
    var random = state.browse.random;
    var version = requestVersion == null ? random.requestVersion : requestVersion;
    if (version !== random.requestVersion || random.loading && !replaceBatch) return Promise.resolve(false);
    var ids = replaceBatch && random.pendingBatch ? random.pendingBatch.assetIds : random.batchIds;
    var scope = replaceBatch && random.pendingBatch ? random.pendingBatch.sourceId : random.sourceId;
    var start = Math.max(0, pageIndex) * PAGE_SIZE;
    var pageIds = ids.slice(start, start + PAGE_SIZE);
    if (!pageIds.length) return Promise.resolve(false);
    random.loading = true;
    state.browse.loading = true;
    updateRandomStatus("正在读取照片…");
    return request("/photo-random-summaries", { method: "POST", body: {
      source_id: scope ? Number(scope) : null, asset_ids: pageIds,
    } }).then(function (result) {
      if (version !== random.requestVersion || state.browse.mode !== "random") return false;
      var body = result.body || {};
      var assets = Array.isArray(body.assets) ? body.assets : [];
      if (replaceBatch) {
        // A failed or stale first page never clears the old visible batch.
        random.batchIds = ids.slice(0, 1000);
        random.restorePagesTarget = 0; random.returnAssetId = null;
        random.sourceId = scope;
        random.assets = [];
        random.loadedPages = 0;
        random.skippedCount = 0;
        random.pendingBatch = null;
        random.scrollY = 0;
        state.browse.returnScrollY = 0;
        els.assetGrid.textContent = "";
        if (window.PhotoScrollPager) window.PhotoScrollPager.setSpacerHeight(els.assetGrid, 0);
        random.recentIds = Array.from(new Set(random.batchIds.concat(random.recentIds))).slice(0, 1200);
        window.scrollTo(0, 0);
      }
      var existing = new Set(random.assets.map(function (asset) { return Number(asset.asset_id); }));
      assets.forEach(function (asset) {
        var id = Number(asset.asset_id);
        if (!existing.has(id)) { existing.add(id); random.assets.push(asset); }
      });
      random.skippedCount += Math.max(0, pageIds.length - assets.length);
      random.loadedPages = pageIndex + 1;
      random.loading = false;
      state.browse.loading = false;
      renderRandomAssets();
      updateRandomStatus();
      persistRandomBrowse();
      random.restorePagesTarget = Number(random.restorePagesTarget) || 0;
      if (random.restorePagesTarget > random.loadedPages && random.hasMore) return loadRandomPage(true);
      if (random.restorePagesTarget && random.loadedPages >= random.restorePagesTarget) {
        random.restorePagesTarget = 0;
        var restoreId = random.returnAssetId;
        random.returnAssetId = null;
        window.requestAnimationFrame(function () {
          if (state.currentView !== "browse" || state.browse.mode !== "random" || version !== random.requestVersion || state.detailViewer) return;
          if (!restoreId || !focusRandomAsset(restoreId)) { if (random.scrollY) window.scrollTo(0, random.scrollY); }
        });
      }
      if (state.browse.pager) state.browse.pager.update();
      return true;
    }).catch(function (failure) {
      if (version !== random.requestVersion) return false;
      random.loading = false;
      state.browse.loading = false;
      updateRandomStatus("读取失败：" + describe(failure) + (random.pendingBatch
        ? "。点“重试加载”读取刚抽取的这一批。" : "。当前批次已保留，可重试加载。"), true);
      if (state.browse.pager) state.browse.pager.update();
      return false;
    }).finally(function () {
      if (version === random.requestVersion) {
        random.loading = false;
        state.browse.loading = false;
        if (random.nextInFlight) random.nextInFlight = false;
        if (state.browse.mode === "random") updateRandomStatus();
      }
    });
  }

  function loadRandomPage(_fromRestore) {
    var random = state.browse.random;
    if (!random.hasMore || random.loading) return Promise.resolve(false);
    if (random.visibleThrough < random.assets.length) {
      renderRandomAssets(Math.min(random.assets.length, random.visibleThrough + PAGE_SIZE));
      if (state.browse.pager) state.browse.pager.update();
      return Promise.resolve(true);
    }
    return readRandomPage(random.loadedPages, false, random.requestVersion);
  }

  function focusRandomAsset(id) {
    var random = state.browse.random;
    var target = els.assetGrid.querySelector('.thumb-frame[data-asset-id="' + String(id) + '"]');
    if (!target) {
      var index = random.assets.findIndex(function (item) { return String(item.asset_id) === String(id); });
      if (index < 0) return false;
      renderRandomAssets(Math.min(random.assets.length, index + 251));
      target = els.assetGrid.querySelector('.thumb-frame[data-asset-id="' + String(id) + '"]');
    }
    if (!target) return false;
    target.scrollIntoView({block:"center", inline:"nearest"});
    target.focus({preventScroll:true});
    return true;
  }

  function requestNextRandomBatch() {
    var random = state.browse.random;
    if (random.loading || random.nextInFlight) return Promise.resolve(false);
    random.nextInFlight = true;
    random.batchSize = Math.max(1, Math.min(1000, Math.floor(Number(els.browseRandomSize.value) || 300)));
    var requestedCount = random.batchSize;
    var version = ++random.requestVersion;
    updateRandomStatus(random.pendingBatch ? "正在重新加载这批照片…" : "正在抽取下一批…");
    var sampled = random.pendingBatch ? Promise.resolve(null) : request("/photo-random-sample", {
      method: "POST", body: {
        source_id: random.sourceId ? Number(random.sourceId) : null,
        count: requestedCount,
        media_type: document.getElementById("browse-media-type").value,
        recent_ids: random.recentIds.slice(0, 1200),
      },
    });
    return sampled.then(function (result) {
      if (version !== random.requestVersion || state.browse.mode !== "random") return false;
      if (result) {
        var body = result.body || {};
        var ids = Array.isArray(body.asset_ids) ? body.asset_ids.map(Number).filter(function (id) {
          return Number.isSafeInteger(id) && id > 0;
        }) : [];
        random.pendingBatch = { sourceId: random.sourceId, requestedCount: requestedCount,
          underfilled: Boolean(body.underfilled), assetIds: Array.from(new Set(ids)).slice(0, 1000) };
      }
      if (!random.pendingBatch || !random.pendingBatch.assetIds.length) {
        random.pendingBatch = null;
        random.nextInFlight = false;
        random.loading = false;
        random.emptyNote = "当前范围没有抽取到新的照片或视频。" + (random.batchIds.length ? "仍显示上一批。" : "");
        updateRandomStatus();
        return false;
      }
      persistRandomBrowse();
      return readRandomPage(0, true, version);
    }).catch(function (failure) {
      if (version !== random.requestVersion || state.browse.mode !== "random") return false;
      random.loading = false;
      random.nextInFlight = false;
      updateRandomStatus("换批失败：" + describe(failure) + (random.batchIds.length ? "。仍显示上一批。" : "。") + "点“换一批”重新抽取。", true);
      return false;
    }).finally(function () {
      if (version === random.requestVersion) {
        random.loading = false;
        random.nextInFlight = false;
        updateRandomStatus();
      }
    });
  }

  function timelineRenderAsset(item) {
    var card = element("button", "photo-timeline__card");
    card.type = "button";
    card.setAttribute("aria-label", "打开照片 " + item.asset_id + "，" + window.AIPhotoTime.format(item.display_time || item.time_label, true));
    var image = element("img", null, "");
    image.alt = "照片 " + item.asset_id;
    image.loading = "lazy";
    image.decoding = "async";
    if (item.thumbnail_url) image.src = item.thumbnail_url + (item.thumbnail_url.indexOf("?") < 0 ? "?" : "&") + "verify_original=0";
    var folder = state.currentView === "browse" && state.browse.mode === "folder"
      ? { sourceId:state.browse.sourceId, path:state.browse.folder.path } : null;
    var imageFrame;
    if (item.display_issue) {
      imageFrame = element("span", "media-thumbnail-frame");
      imageFrame.append(element("span", "media-thumbnail-placeholder", "缩略图暂不可用"));
    } else {
      imageFrame = window.AIPhotoInfo && window.AIPhotoInfo.thumbnailFrame ? window.AIPhotoInfo.thumbnailFrame(image, item) : image;
    }
    card.append(imageFrame);
    var dateText = item.display_time ? (item.time_basis === "library" ? "加入图库时间 " : "") + window.AIPhotoTime.format(item.display_time, true) + (item.date_state === "estimated" ? " · 推定" : "") : (item.time_label || "时间未知");
    card.append(element("span", "photo-timeline__date", dateText));
    card.dataset.assetId = String(item.asset_id);
    card.append(window.PhotoTimeline.locationNode(item, "photo-timeline__directory", folder));
    return card;
  }

  function updateAdvancedSummary() {
    var parts = [], a = state.browse.advanced;
    if (state.browse.captureFrom || state.browse.captureTo) {
      var from = state.browse.captureFrom, to = state.browse.captureTo;
      var wholeDays = (!from || /T00:00:00$/.test(from)) && (!to || /T00:00:00$/.test(to));
      if (wholeDays) {
        var inclusive = "不限";
        if (to) { var date = new Date(to + "Z"); if (Number.isFinite(date.getTime())) { date.setUTCDate(date.getUTCDate() - 1); inclusive = date.toISOString().slice(0, 10); } else inclusive = null; }
        if (inclusive === null) parts.push("拍摄日期范围无效");
        else parts.push("拍摄 " + (from ? from.slice(0, 10) : "不限") + " 至 " + inclusive + "（含当天）");
      } else parts.push("拍摄 " + (from || "不限") + " 至 " + (to || "不限") + "（不含结束）");
    }
    if (a.video_codec) parts.push(a.video_codec === "hevc" ? "H.265" : "H.264");
    if (a.duration_min_ms != null || a.duration_max_ms != null)
      parts.push("时长 " + (a.duration_min_ms == null ? "不限" : a.duration_min_ms / 1000 + "秒") + "–" + (a.duration_max_ms == null ? "不限" : a.duration_max_ms / 1000 + "秒"));
    if (a.resolution) parts.push(({sd:"低于高清",hd:"高清",fhd:"全高清","4k":"4K及以上"})[a.resolution]);
    var summary = document.getElementById("browse-filter-summary");
    if (summary) summary.textContent = parts.length ? "· " + parts.join(" · ") : "";
    var clear = document.getElementById("browse-filter-clear");
    var media = document.getElementById("browse-media-type");
    if (clear) clear.hidden = Boolean(state.browse.contextIntent && state.browse.contextIntent.kind !== "folder") || !(parts.length || state.browse.sourceId || (media && media.value !== "all"));
  }

  var advancedFilterTimer = null;
  function cancelAdvancedFilterTimer() {
    if (advancedFilterTimer !== null) window.clearTimeout(advancedFilterTimer);
    advancedFilterTimer = null;
  }

  function applyAdvancedFilters(clear) {
    if (state.browse.contextIntent && state.browse.contextIntent.kind !== "folder") return;
    cancelAdvancedFilterTimer();
    var previous = JSON.stringify([state.browse.captureFrom, state.browse.captureTo, state.browse.advanced,
      document.getElementById("browse-media-type").value]);
    var error = document.getElementById("browse-filter-error");
    var from = els.browseCaptureFrom.value, to = els.browseCaptureTo.value;
    var codec = document.getElementById("browse-video-codec"), resolution = document.getElementById("browse-resolution");
    var min = document.getElementById("browse-duration-min"), max = document.getElementById("browse-duration-max");
    var preserveExact = !clear && !state.browse.dateDraftDirty && Boolean(state.browse.captureFrom || state.browse.captureTo);
    if (clear) {
      from = to = ""; codec.value = resolution.value = "all"; min.value = max.value = "";
      els.browseCaptureFrom.value = els.browseCaptureTo.value = "";
    }
    var low = min.value === "" ? null : Number(min.value), high = max.value === "" ? null : Number(max.value);
    if (!els.browseCaptureFrom.validity.valid || !els.browseCaptureTo.validity.valid || !min.validity.valid || !max.validity.valid) {
      error.textContent = "日期或时长范围无效，请检查后重试。"; return;
    }
    if ((from && !/^\d{4}-\d{2}-\d{2}$/.test(from)) || (to && !/^\d{4}-\d{2}-\d{2}$/.test(to)) ||
        (from && to && from > to) || (low !== null && (!Number.isFinite(low) || low < 0)) ||
        (high !== null && (!Number.isFinite(high) || high < 0)) || (low !== null && high !== null && low > high) ||
        (low !== null && low * 1000 > Number.MAX_SAFE_INTEGER) || (high !== null && high * 1000 > Number.MAX_SAFE_INTEGER)) {
      error.textContent = "日期或时长范围无效，请检查后重试。"; return;
    }
    var end = "";
    if (to) {
      var next = new Date(to + "T00:00:00Z"); next.setUTCDate(next.getUTCDate() + 1);
      if (!Number.isFinite(next.getTime()) || next.getUTCFullYear() > 9999) {
        error.textContent = "结束日期超出可支持范围。"; return;
      }
      end = next.toISOString().slice(0, 10) + "T00:00:00";
    }
    var advanced = {};
    if (codec.value !== "all") advanced.video_codec = codec.value;
    if (resolution.value !== "all") advanced.resolution = resolution.value;
    if (low !== null) advanced.duration_min_ms = Math.round(low * 1000);
    if (high !== null) advanced.duration_max_ms = Math.round(high * 1000);
    if (Object.keys(advanced).length && document.getElementById("browse-media-type").value !== "video") {
      document.getElementById("browse-media-type").value = "video";
    }
    state.browse.advanced = advanced;
    if (!preserveExact) {
      state.browse.captureFrom = from ? from + "T00:00:00" : "";
      state.browse.captureTo = end;
    }
    state.browse.dateDraftDirty = false;
    error.textContent = ""; updateAdvancedSummary();
    if (previous === JSON.stringify([state.browse.captureFrom, state.browse.captureTo, state.browse.advanced,
      document.getElementById("browse-media-type").value])) return;
    state.browse.returnPending = false; state.browse.timelineReturnAnchor = "";
    if (state.browse.photoSelection) state.browse.photoSelection.reset();
    error.textContent = ""; updateAdvancedSummary(); showBrowseMode("timeline");
  }

  function showTimelineEmptyMessage(params) {
    if (!params || !state.browse.timelineMount || !state.sourcesLoaded) return;
    var status = els.browseTimeline.querySelector(".photo-timeline__status");
    if (!status || status.classList.contains("is-error")) return;
    var sourceId = params.source_id;
    var source = sourceId ? state.sources.find(function (item) {
      return String(item.source_id) === String(sourceId);
    }) : null;
    var message;
    if (state.sourcesLoadFailed) {
      message = "来源列表读取失败，无法判断照片是否已建库。请在“图库管理”点“检查建库状态”重试。";
    } else if (!state.sources.length) {
      message = "还没有照片来源。请打开“图库管理”，展开“添加照片文件夹”，登记后在来源卡片点“开始建库”或“建库/补齐”。";
    } else if (
      state.refreshRunning &&
      (!sourceId || !Array.isArray(state.refreshStatus.source_ids) ||
        state.refreshStatus.source_ids.indexOf(Number(sourceId)) >= 0)
    ) {
      message = state.refreshStatus.mode === "build"
        ? "正在为图库建库，完成后即可查看扫描结果。"
        : "图库正在刷新，完成后即可查看最新结果。";
    } else if (source && source.last_successful_scan == null) {
      message = "这个来源暂无可浏览的扫描结果。若正在建库，请等待完成。否则请在“图库管理”查看该来源的建库状态。";
    } else if (state.browse.mode === "folder" && !state.browse.folder.recursive) {
      message = "当前文件夹这一层没有符合条件的照片或视频。若有子文件夹，可进入查看或勾选“包含子文件夹”。";
    } else if (params.capture_from || params.capture_to_exclusive || params.effective_from || params.effective_to_exclusive || params.video_codec ||
        params.duration_min_ms !== undefined || params.duration_max_ms !== undefined || params.resolution) {
      message = "当前高级筛选下没有匹配照片或视频。没有可用时间的媒体不会参与日期范围筛选，可调整或清除条件后查看。";
    } else if (params.year || params.month || params.seek_year || params.seek_month) {
      message = "这个年月在当前图库范围内没有匹配照片。可以清除年月筛选或直接定位其他年月。";
    } else if (params.bucket === "unknown") {
      message = "当前范围内没有时间未知的照片。";
    } else if (params.bucket === "pending") {
      message = "当前范围内没有时间待处理的照片。";
    } else if (params.time_basis === "capture" && params.bucket !== "all") {
      message = "当前没有明确拍摄时间的照片。可切换到“加入图库时间”浏览。";
    } else {
      message = "当前图库范围还没有可浏览的照片。若来源尚未完成扫描，可在图库管理中建库或同步变化。";
    }
    status.textContent = message;
  }

  function restoreBrowseTimelinePosition(tile) {
    var owner = state.browse.timelineMount;
    var generation = owner && owner.snapshot().generation;
    window.requestAnimationFrame(function () {
      if (!owner || state.browse.timelineMount !== owner || state.currentView !== "browse" ||
          state.browse.mode !== "timeline") return;
      var snapshot = owner.snapshot();
      if (snapshot.suspended || snapshot.generation !== generation) return;
      var scrollY = state.browse.returnScrollY;
      if (tile && state.browse.returnAssetTop !== null) {
        scrollY = (window.scrollY || window.pageYOffset || 0) +
          tile.getBoundingClientRect().top - state.browse.returnAssetTop;
      }
      window.scrollTo(0, Math.max(0, scrollY));
    });
  }

  function leaveContextBrowse() {
    if (!state.browse.contextIntent) return;
    var intent = state.browse.contextIntent; state.browse.contextIntent = null;
    if (intent.kind !== "folder") { state.browse.captureFrom = ""; state.browse.captureTo = ""; }
    if (state.browse.folder) state.browse.folder.generation += 1;
    var toolbar = document.getElementById("context-browse-toolbar");
    if (toolbar) toolbar.hidden = true;
    try {
      var current = Object.assign({}, window.history.state || {}, {contextBrowseClosed:true});
      window.history.replaceState(current, "", window.location.href);
    } catch (_) {}
  }

  function validContextBack(intent) {
    try {
      var historyState = window.history.state || {};
      if (!intent.handoffToken || historyState.contextBrowseClosed || window.history.length < 2) return false;
      if (historyState.contextBrowseToken === intent.handoffToken) return true;
      var source = new URL(intent.returnUrl, window.location.origin), referrer = new URL(document.referrer);
      if (source.origin !== window.location.origin || referrer.origin !== source.origin ||
          referrer.pathname !== source.pathname || referrer.search !== source.search ||
          !Number.isFinite(Number(intent.issuedAt)) || Date.now() - Number(intent.issuedAt) > 60000 || Number(intent.issuedAt) > Date.now()) return false;
      historyState = Object.assign({}, historyState, {contextBrowseToken:intent.handoffToken});
      window.history.replaceState(historyState, "", window.location.href);
      return true;
    } catch (_) { return false; }
  }

  function contextBackLabel(path) {
    // The label never supplies a navigation target. Only validContextBack authorizes back().
    var fallback = "返回原浏览页面";
    if (!path) return fallback;
    try {
      var url = new URL(path, window.location.origin);
      if (url.origin !== window.location.origin) return fallback;
      switch (url.pathname) {
        case "/search": return "返回搜索结果";
        case "/persons": return "返回人物相册";
        case "/places": return "返回地点相册";
        case "/map": return "返回地图相册";
        case "/":
          switch (url.searchParams.get("view")) {
            case "favorites": return "返回收藏";
            case "memories-all": return "返回回忆的全部照片";
            case "memories": return url.searchParams.get("section") === "events" ? "返回精彩事件" : "返回回忆";
            case "photo-collection": return "返回照片合集";
            case "photo-smart-collection": return "返回智能合集";
          }
      }
    } catch (_) { return fallback; }
    return fallback;
  }

  function formatContextTime(value) {
    return String(value || "").replace("T", " ").replace(/\.\d+(?=$)/, "");
  }

  function consumeContextBrowse() {
    var query = new URLSearchParams(location.search), token = query.get("context_token");
    if (query.get("context_browse") !== "1" || !token || !/^[a-z0-9-]{1,128}$/.test(token)) return;
    var intent;
    try {
      var savedState = window.history.state || {};
      intent = savedState.contextBrowseIntent || JSON.parse(window.sessionStorage.getItem("aisearch.context-browse.v1") || "null");
      if (!intent || intent.handoffToken !== token) return;
    }
    catch (_) { return; }
    if ((window.history.state || {}).contextBrowseClosed || !intent || !/^\d+$/.test(String(intent.assetId || "")) ||
        ["folder", "30m", "2h", "day"].indexOf(intent.kind) < 0) return;
    state.browse.contextIntent = intent;
    state.browse.scope = "all"; state.browse.advanced = {};
    state.browse.sourceId = String(intent.activeSourceId || ""); els.browseSource.value = state.browse.sourceId;
    document.getElementById("browse-media-type").value = ["all","photo","video"].indexOf(intent.mediaType) >= 0 ? intent.mediaType : "all";
    var toolbar = document.getElementById("context-browse-toolbar"); toolbar.hidden = false;
    document.getElementById("context-browse-range").textContent = intent.kind === "folder" ? "同一文件夹" :
      "关联时间：" + formatContextTime(intent.capture_from) + " 至 " + formatContextTime(intent.capture_to_exclusive);
    var backAvailable = validContextBack(intent);
    persistContextIntent(intent);
    var returnButton = document.getElementById("context-browse-return");
    returnButton.textContent = backAvailable ? contextBackLabel(intent.returnUrl) : "返回原浏览页面";
    returnButton.title = "";
    returnButton.disabled = !backAvailable;
    if (!backAvailable) {
      returnButton.title = "原浏览页面不可安全恢复，请手动返回。";
      document.getElementById("context-browse-range").textContent += " · 原浏览页面不可安全恢复，请手动返回。";
    }
    returnButton.onclick = function () { if (backAvailable) window.history.back(); };
    toolbar.querySelectorAll("[data-context-range]").forEach(function (button) {
      button.hidden = intent.kind === "folder";
      button.onclick = function () {
        if (state.browse.contextIntent !== intent || state.browse.mode !== "timeline" || !window.AIPhotoInfo || !window.AIPhotoInfo.contextBounds) return;
        if (intent.kind === button.dataset.contextRange) return;
        var bounds = window.AIPhotoInfo.contextBounds(intent.capture_time, button.dataset.contextRange);
        if (!bounds) return;
        intent.kind = button.dataset.contextRange; intent.capture_from = bounds.capture_from; intent.capture_to_exclusive = bounds.capture_to_exclusive;
        state.browse.captureFrom = bounds.capture_from || ""; state.browse.captureTo = bounds.capture_to_exclusive || "";
        document.getElementById("context-browse-range").textContent = "关联时间：" + formatContextTime(state.browse.captureFrom) + " 至 " + formatContextTime(state.browse.captureTo) + (backAvailable ? "" : " · 原浏览页面不可安全恢复，请手动返回。");
        persistContextIntent(intent);
        locateContextBrowse();
      };
    });
    state.browse.contextStarting = true;
    if (intent.kind === "folder") {
      var savedSource = intent.activeSourceId === undefined ? intent.sourceId : intent.activeSourceId, savedPath = intent.currentPath === undefined ? intent.path : intent.currentPath, savedRecursive = Boolean(intent.recursive);
      showView("browse"); window.openPhotoFolderBrowse(savedSource, savedPath, intent.assetId, savedRecursive);
    } else {
      state.browse.captureFrom = String(intent.capture_from || ""); state.browse.captureTo = String(intent.capture_to_exclusive || "");
      state.browse.mode = "timeline"; showView("browse");
      locateContextBrowse();
    }
    state.browse.contextStarting = false;
    return true;
  }

  function persistContextIntent(intent) {
    try {
      var current = Object.assign({}, window.history.state || {}, {contextBrowseIntent:intent});
      window.history.replaceState(current, "", window.location.href);
    } catch (_) { /* The current page remains usable; refresh recovery is unavailable. */ }
  }

  function saveContextBrowse() {
    var intent = state.browse.contextIntent;
    if (!intent) return;
    intent.activeSourceId = state.browse.sourceId;
    intent.mediaType = document.getElementById("browse-media-type").value;
    if (intent.kind === "folder" && state.browse.mode === "folder") { intent.currentPath = state.browse.folder.path; intent.recursive = state.browse.folder.recursive; }
    persistContextIntent(intent);
  }

  function locateContextBrowse() {
    var intent = state.browse.contextIntent, mount = state.browse.timelineMount;
    if (!intent || state.currentView !== "browse" || !mount || !mount.locateScope ||
        (intent.kind === "folder" ? state.browse.mode !== "folder" : state.browse.mode !== "timeline")) return;
    if (state.browse.sourceId && state.sourcesLoaded && !state.sourcesLoadFailed && !state.sources.some(function (source) { return String(source.source_id) === String(state.browse.sourceId); })) return;
    var scope;
    if (intent.kind === "folder") {
      if (!state.browse.sourceId) return;
      scope = folderScope();
    } else {
      scope = state.browse.sourceId ? {kind:"source", source_id:Number(state.browse.sourceId)} : {kind:"all"};
      scope.media_type = document.getElementById("browse-media-type").value;
      scope.context_time = true;
      if (state.browse.captureFrom) scope[intent.time_basis === "effective" ? "effective_from" : "capture_from"] = state.browse.captureFrom;
      if (state.browse.captureTo) scope[intent.time_basis === "effective" ? "effective_to_exclusive" : "capture_to_exclusive"] = state.browse.captureTo;
    }
    state.browse.timelineScope = JSON.stringify(scope);
    return mount.locateScope(scope, intent.assetId);
  }

  function folderScope() {
    return {kind:"source", source_id:Number(state.browse.sourceId), directory_path:state.browse.folder.path,
      include_descendants:state.browse.folder.recursive, media_type:document.getElementById("browse-media-type").value};
  }
  function renderFolders(append) {
    var folder = state.browse.folder, host = document.getElementById("browse-folder-children");
    var status = document.getElementById("browse-folder-status"), more = document.getElementById("browse-folder-more");
    var path = document.getElementById("browse-folder-path"), source = state.browse.sourceId;
    var generation = ++folder.generation;
    if (!append) { host.replaceChildren(); folder.cursor = null; }
    path.replaceChildren();
    var parts = folder.path ? folder.path.split("\\") : [];
    ["来源根目录"].concat(parts).forEach(function (label, index) {
      var button = document.createElement("button"); button.type = "button"; button.textContent = label;
      button.addEventListener("click", function () { folder.path = parts.slice(0, index).join("\\"); showBrowseMode("folder"); });
      path.appendChild(button);
    });
    document.getElementById("browse-folder-up").disabled = !source || !parts.length;
    more.hidden = true;
    if (!source) {
      status.textContent = state.sourcesLoadFailed ? "来源列表读取失败，请在“图库管理”点“检查建库状态”重试。" :
        !state.sourcesLoaded || state.sourcesLoading ? "正在读取照片来源…" :
        state.sources.length ? "请选择照片来源" : "请先在图库管理中添加照片文件夹。";
      state.sources.forEach(function (item) {
        var button = document.createElement("button"); button.type = "button"; button.textContent = item.display_name;
        button.addEventListener("click", function () { els.browseSource.value = String(item.source_id); els.browseSource.dispatchEvent(new Event("change", {bubbles:true})); });
        host.appendChild(button);
      });
      return;
    }
    if (state.sourcesLoaded && !state.sourcesLoadFailed && !state.sources.some(function (item) { return String(item.source_id) === String(source); })) {
      folder.cursor = null; status.textContent = "当前来源不可用，请选择其他来源。"; return;
    }
    status.textContent = "正在读取文件夹…";
    var params = new URLSearchParams({source_id:source, path:folder.path, limit:"50"});
    if (append && folder.cursor) params.set("cursor", folder.cursor);
    request("/folders?" + params.toString()).then(function (result) {
      if (generation !== folder.generation || state.browse.mode !== "folder") return;
      var body = result.body || {}; folder.cursor = body.next_cursor || null;
      (body.folders || []).forEach(function (entry) {
        var button = document.createElement("button"); button.type = "button"; button.textContent = "📁 " + entry.name;
        button.addEventListener("click", function () { folder.path = entry.path; showBrowseMode("folder"); });
        host.appendChild(button);
      });
      status.textContent = ""; more.hidden = !folder.cursor;
    }).catch(function (error) {
      if (generation !== folder.generation || state.browse.mode !== "folder") return;
      if (error && error.status === 409) { folder.cursor = null; host.replaceChildren(); }
      status.textContent = "读取文件夹失败：" + describe(error); more.hidden = false; more.textContent = "重试";
    });
  }
  // The viewer handoff can use this entry after restoring its own origin state.
  window.openPhotoFolderBrowse = function (sourceId, path, assetId, recursive) {
    state.browse.scope = "all"; state.browse.sourceId = String(sourceId); els.browseSource.value = String(sourceId);
    state.browse.folder.path = String(path || ""); state.browse.folder.recursive = Boolean(recursive);
    document.getElementById("browse-folder-recursive").checked = Boolean(recursive);
    var wasStarting = state.browse.contextStarting; if (assetId) state.browse.contextStarting = true;
    showBrowseMode("folder");
    state.browse.contextStarting = wasStarting;
    if (assetId && state.browse.sourceId && !(state.sourcesLoaded && !state.sourcesLoadFailed && !state.sources.some(function (source) { return String(source.source_id) === String(state.browse.sourceId); })) && state.browse.timelineMount && state.browse.timelineMount.locateScope)
      return state.browse.timelineMount.locateScope(folderScope(), assetId);
    return Promise.resolve(null);
  };

  function showBrowseMode(mode) {
    cancelAdvancedFilterTimer();
    if (state.browse.scope === "favorites") mode = "list";
    else if (mode !== "random" && mode !== "folder") mode = "timeline";
    var previousMode = state.browse.mode;
    if (state.browse.contextIntent && !state.browse.contextStarting && previousMode !== mode) leaveContextBrowse();
    var useFolder = mode === "folder";
    var useTimeline = mode === "timeline" || useFolder;
    var useRandom = mode === "random";
    if (useRandom) { els.assetGrid.classList.add("grid"); els.assetGrid.classList.remove("photo-window-list"); }
    if (previousMode !== mode && state.browse.photoSelection) state.browse.photoSelection.reset();
    if (state.browse.mode === "random" && !useRandom) {
      state.browse.random.requestVersion += 1;
      state.browse.random.loading = false;
      state.browse.random.nextInFlight = false;
      state.browse.loading = false;
      state.browse.random.scrollY = Math.max(0, Number(window.scrollY || window.pageYOffset) || 0);
      persistRandomBrowse();
    }
    state.browse.mode = mode;
    var folderPanel = document.getElementById("browse-folder"); if (folderPanel) folderPanel.hidden = !useFolder;
    var folderButton = document.getElementById("browse-show-folder"); if (folderButton) { folderButton.hidden = state.browse.scope === "favorites"; folderButton.setAttribute("aria-pressed", String(useFolder)); }
    if (useFolder) renderFolders(false); else if (state.browse.folder) state.browse.folder.generation += 1;
    if (state.browse.contextIntent) saveContextBrowse();
    updateAdvancedSummary();
    if (els.browseStatus) els.browseStatus.hidden = useRandom;
    if (els.browseTimePolicy) els.browseTimePolicy.hidden = useRandom || state.browse.scope === "favorites";
    if (els.assetGrid) els.assetGrid.setAttribute("aria-label", useRandom ? "随机照片" : "按加入时间排列的图片");
    els.browseTimeline.hidden = !useTimeline || (useFolder && !state.browse.sourceId);
    els.browseListView.hidden = useTimeline;
    els.browseShowTimeline.hidden = state.browse.scope === "favorites";
    els.browseShowRandom.hidden = state.browse.scope === "favorites";
    els.browseShowTimeline.setAttribute("aria-pressed", mode === "timeline" ? "true" : "false");
    els.browseShowRandom.setAttribute("aria-pressed", useRandom ? "true" : "false");
    els.browseListFilters.hidden = mode !== "timeline" || state.browse.scope === "favorites" || Boolean(state.browse.contextIntent && state.browse.contextIntent.kind !== "folder");
    els.browseRandomControls.hidden = !useRandom;
    els.browseRandomState.hidden = !useRandom;
    if (els.photoSelectionWrap) els.photoSelectionWrap.hidden = state.browse.scope !== "favorites" && useRandom;
    els.browseTimelineNote.hidden = !useTimeline;
    if (!useTimeline) {
      if (state.browse.timelineMount) state.browse.timelineMount.suspend();
      if (state.browse.pager) state.browse.pager.setEnabled(useRandom);
      if (useRandom) {
        activateRandomBrowse();
        return;
      }
      if (previousMode === "random" || !state.browse.loaded || state.browse.binding !== browseFingerprint()) loadBrowse(true);
      return;
    }
    if (state.browse.pager) state.browse.pager.setEnabled(false);
    var missingSource = state.browse.sourceId && state.sourcesLoaded && !state.sourcesLoadFailed && !state.sources.some(function (source) { return String(source.source_id) === String(state.browse.sourceId); });
    if (!missingSource && state.browse.missingSourceStatus && els.browseStatus) { setStatus(els.browseStatus, ""); state.browse.missingSourceStatus = false; }
    if ((useFolder && !state.browse.sourceId) || (state.browse.contextIntent && missingSource) || (useFolder && missingSource)) {
      if (state.browse.timelineMount) state.browse.timelineMount.suspend(); els.browseTimeline.hidden = true;
      if (missingSource && els.browseStatus) { setStatus(els.browseStatus, "当前来源不可用，请选择其他来源。", "error"); state.browse.missingSourceStatus = true; }
      return;
    }
    if (!window.PhotoTimeline) {
      els.browseListView.hidden = false; els.browseStatus.hidden = false;
      document.getElementById("browse-timeline-retry").hidden = false;
      setStatus(els.browseStatus, "时间轴组件暂不可用，请刷新页面后重试。", "error");
      return;
    }
    document.getElementById("browse-timeline-retry").hidden = true;
    var scope = state.browse.sourceId
      ? { kind: "source", source_id: Number(state.browse.sourceId) }
      : { kind: "all" };
    scope.media_type = document.getElementById("browse-media-type").value;
    if (useFolder) scope = folderScope();
    else Object.assign(scope, state.browse.advanced);
    if (!useFolder && state.browse.contextIntent && state.browse.contextIntent.kind !== "folder") scope.context_time = true;
    var strictRange = (state.browse.memoryRange && !state.browse.memoryEffective) || (state.browse.contextIntent && state.browse.contextIntent.kind !== "folder" && state.browse.contextIntent.time_basis !== "effective");
    if (!useFolder && state.browse.captureFrom) scope[strictRange ? "capture_from" : "effective_from"] = state.browse.captureFrom;
    if (!useFolder && state.browse.captureTo) scope[strictRange ? "capture_to_exclusive" : "effective_to_exclusive"] = state.browse.captureTo;
    if (!useFolder && state.browse.memoryRange && state.browse.captureFrom && state.browse.captureTo) scope.memory_range = true;
    if (state.browse.timelineMount) state.browse.timelineMount.resume(Boolean(state.browse.contextStarting || state.browse.timelineScope !== JSON.stringify(scope)));
    if (!state.browse.timelineMount) {
      state.browse.timelineMount = window.PhotoTimeline.mount({
        host: els.browseTimeline,
        showDisplayIssues: true,
        deferInitialLoad: Boolean(state.browse.contextStarting),
        timeHelp: els.browseTimePolicy,
        scope: scope,
        restoreView: state.browse.returnPending && state.browse.returnContext ? state.browse.returnContext.timelineView : null,
        searchReturn: state.browse.returnPending && state.browse.returnContext && state.browse.returnContext.searchReturn,
        returnAnchor: state.browse.returnPending ? state.browse.timelineReturnAnchor : null,
        returnAssetId: state.browse.returnPending ? state.browse.returnAssetId : null,
        adapter: {
          renderAsset: timelineRenderAsset,
          openDisplayIssue: function (item, card, onSuccess) {
            showDetail(item.asset_id, null, onSuccess, card);
          },
          onRangeChange: function () { cancelAdvancedFilterTimer(); if (state.browse.photoSelection) state.browse.photoSelection.reset(); },
          onCaptureRangeCleared: function () {
            state.browse.captureFrom = ""; state.browse.captureTo = "";
            state.browse.memoryRange = false;
            state.browse.timelineScope = "";
            state.browse.dateDraftDirty = false;
            els.browseCaptureFrom.value = ""; els.browseCaptureTo.value = "";
            updateAdvancedSummary();
          },
          onRequest: function () {
            state.browse.timelineEmptyParams = null;
          },
          onPage: function (body, _page, params) {
            if (body.assets && body.assets.length) {
              state.browse.timelineEmptyParams = null;
              return;
            }
            state.browse.timelineEmptyParams = params;
            showTimelineEmptyMessage(params);
          },
          onOpen: function (item) {
            state.browse.timelineReturnAnchor = item.anchor || "";
            showDetail(item.asset_id, item);
          },
          onRestoreAsset: restoreBrowseTimelinePosition,
        },
      });
      state.browse.timelineScope = JSON.stringify(scope);
    } else if (state.browse.timelineScope !== JSON.stringify(scope)) {
      state.browse.timelineScope = JSON.stringify(scope);
      var restoreAnchor = state.browse.returnPending ? state.browse.timelineReturnAnchor : null;
      var restoreAssetId = state.browse.returnPending ? state.browse.returnAssetId : null;
      if (!state.browse.contextStarting) state.browse.timelineMount.setScope(scope, restoreAnchor, restoreAssetId);
    } else if (state.browse.returnPending && state.browse.timelineReturnAnchor) {
      state.browse.timelineMount.setReturnAnchor(state.browse.returnAssetId, state.browse.timelineReturnAnchor);
    }
  }

  function loadBrowse(reset, viewerRequest) {
    if (state.browse.scope !== "favorites") return Promise.resolve(false);
    if (reset) {
      if (state.browse.favoritesWindow) state.browse.favoritesWindow.dispose();
      state.browse.favoritesWindow = null; state.browse.favoritesViewerTile = null;
      els.assetGrid.classList.remove("grid"); els.assetGrid.classList.add("photo-window-list");
      if (state.browse.photoSelection) state.browse.photoSelection.reset();
      state.browse.requestVersion += 1; releaseObjectUrls();
      state.browse.cursor = null; state.browse.hasMore = false; state.browse.count = 0;
      state.browse.recycledCount = 0; if (state.browse.pager) state.browse.pager.reset();
      els.assetGrid.textContent = ""; els.loadMore.hidden = true; els.gridSentinel.hidden = true;
      state.browse.loading = false;
    }
    return loadFavorites(reset, viewerRequest);
  }

  function loadFavorites(reset, viewerRequest) {
    if (!reset) return state.browse.favoritesWindow ? state.browse.favoritesWindow.loadMore() : Promise.resolve(false);
    var version = state.browse.requestVersion, order = state.browse.favoritesOrder, revision = null, catalogRevision = null, owner;
    state.browse.binding = browseFingerprint();
    if (!window.PhotoWindow) { setStatus(els.browseStatus, "照片浏览组件未加载，请刷新页面。", "error"); return Promise.resolve(false); }
    owner = window.PhotoWindow.create({host:els.assetGrid, itemTag:"li",
      groupFor:order === "recent" ? window.PhotoWindow.favoriteDateGroup : window.PhotoWindow.captureDateGroup,
      positionUsesGroup:order === "recent",
      isActive:function () { return state.currentView === "browse" && state.browse.scope === "favorites" &&
        !state.detailRouteActive && !state.browse.favoritesViewerTile; },
      protectedNode:function () { return state.browse.favoritesViewerTile; },
      fetchPage:function (params, signal) {
        var query = new URLSearchParams(params); query.set("order", order);
        return request("/favorites?" + query.toString(), {signal:signal}).then(function (result) { return result.body; });
      },
      dateNavigation:{
        getRange:function (signal) { return request("/favorites?" + new URLSearchParams({order:order,navigation_range:"true",position_summary:"true"}), {signal:signal}).then(function (result) { return result.body; }); },
        seekDate:function (value, limit, signal) { return request("/favorites?" + new URLSearchParams({order:order,seek_date:value,limit:String(limit),position_metadata:"true"}), {signal:signal}).then(function (result) { return result.body; }); },
        seekPosition:function (value, limit, range, signal) { return request("/favorites?" + new URLSearchParams({order:order,seek_position:String(value),limit:String(limit),position_revision:range.position_revision}), {signal:signal}).then(function (result) { return result.body; }); },
        previewDate:function (value, signal) { return request("/favorites?" + new URLSearchParams({order:order,seek_date:value,limit:"6"}), {signal:signal}).then(function (result) { return result.body; }); }
      },
      validate:function (body) {
        if (version !== state.browse.requestVersion || state.browse.scope !== "favorites" || body.order !== order) return false;
        if (revision === null) revision = Number(body.favorites_revision);
        if (catalogRevision === null) catalogRevision = Number(body.catalog_filter_revision);
        return Number(body.favorites_revision) === revision && Number(body.catalog_filter_revision) === catalogRevision;
      },
      onNavigate:function () { state.browse.count = 0; if (state.browse.photoSelection) state.browse.photoSelection.reset(); },
      renderAsset:buildTile,
      onRelease:function (page) { Array.prototype.forEach.call(page.querySelectorAll(".thumb-frame"), function (frame) {
        if (state.observer) state.observer.unobserve(frame);
        if (state.thumbnailUrls) state.thumbnailUrls.release(frame);
      }); },
      onPage:function (body, page) {
        if (window.PhotoFavorites) window.PhotoFavorites.mount(page, function (favoriteResult) {
          if (state.browse.scope === "favorites" && !favoriteResult.is_favorite) loadBrowse(true);
        }, null, {ids:(body.assets || []).map(function (asset) { return asset.asset_id; }), isFavorite:true, revision:body.favorites_revision});
      },
      onUpdate:function (body) {
        if (version !== state.browse.requestVersion) return;
        state.browse.count += (body.assets || []).length; state.browse.cursor = body.next_cursor || null;
        state.browse.hasMore = Boolean(body.has_more); state.browse.favoritesRevision = Number(body.favorites_revision);
        state.browse.loaded = true; state.browse.loading = false;
        restoreBrowsePosition();
        setStatus(els.browseStatus, state.browse.count ? "" : "还没有收藏照片。点照片卡片或大图上的爱心即可收藏。");
        if (els.favoritesReload) els.favoritesReload.hidden = true;
        els.loadMore.hidden = true; els.gridSentinel.hidden = true;
      },
      onError:function (failure) {
        if (version !== state.browse.requestVersion) return;
        state.browse.loading = false;
        setStatus(els.browseStatus, "读取收藏失败：" + (failure.code ? describe(failure) : failure.message || "请重试。"), "error");
        if (els.favoritesReload) els.favoritesReload.hidden = false;
      }
    });
    state.browse.favoritesWindow = owner; return owner.reset();
  }

  function browseSummary() {
    return state.browse.count ? "已加载 " + state.browse.count + " 张收藏。" : "暂时没有收藏照片。";
  }

  function offsetText(minutes) {
    if (minutes === null || minutes === undefined) {
      return "";
    }
    var value = Number(minutes);
    if (!isFinite(value)) {
      return "";
    }
    var sign = value < 0 ? "-" : "+";
    var absolute = Math.abs(value);
    var hours = Math.floor(absolute / 60);
    var rest = Math.round(absolute % 60);
    var pad = function (part) {
      return (part < 10 ? "0" : "") + part;
    };
    return "（" + sign + pad(hours) + ":" + pad(rest) + "）";
  }

  function cardPhotoTime(asset) {
    var time = asset.effective_time;
    if (time) {
      if (time.state === "PENDING") return "时间待处理";
      if (!time.value) return "时间未知";
      return window.AIPhotoTime.format(time.value, true) + (time.source === "CAPTURE" ? "" : " · 推定");
    }
    if (asset.time_pending) return "时间待处理";
    var taken = asset.taken_time;
    if (taken && taken.label === "capture" && taken.taken_at) return window.AIPhotoTime.format(taken.taken_at, true);
    return asset.time_pending === false ? "时间未知" : "时间待处理";
  }

  function buildTile(asset) {
    var tile = element("li", "card-tile");
    tile.dataset.assetId = String(asset.asset_id); tile.dataset.mediaType = asset.media_type || "";
    var frame = element("button", "thumb-frame");
    frame.type = "button";
    frame.setAttribute("aria-label", state.browse.mode === "random" ? "查看照片" : "查看照片 " + asset.asset_id);
    frame.addEventListener("click", function () { showDetail(asset.asset_id, asset); });
    frame.dataset.assetId = String(asset.asset_id); frame.dataset.mediaType = asset.media_type || "";
    frame.dataset.relativeLabel = relativeLabel(asset);
    if (asset.availability === "missing" && Number(asset.location_count) > 0) {
      frame.dataset.originalMissing = "true";
    }
    observeThumbnail(frame);
    var thumbWrap = element("div", "thumbnail-container"); thumbWrap.appendChild(frame); tile.appendChild(thumbWrap);
    if (window.PhotoFavorites) tile.appendChild(window.PhotoFavorites.button(asset.asset_id));

    var caption = element("div", "tile-caption");
    if (window.AIPhotoInfo && window.AIPhotoInfo.mediaBadge) window.AIPhotoInfo.mediaBadge(asset, tile);
    var currentSource = asset.current_location
      ? state.sources.find(function (source) {
          return String(source.source_id) === String(asset.current_location.source_id);
        })
      : null;
    var located = currentSource && !asset.current_location.source_display_name
      ? Object.assign({}, asset, {current_location:Object.assign({}, asset.current_location, {source_display_name:currentSource.display_name})})
      : asset;
    var meta = element("span", "meta card-time", state.browse.mode === "random"
      ? (asset.display_time && asset.display_time.value
        ? window.AIPhotoTime.format(asset.display_time.value, true) + (asset.display_time.source === "capture" ? "" : " · 推定")
        : (asset.display_time && asset.display_time.source === "pending" ? "时间待处理" : "时间未知"))
      : cardPhotoTime(asset));
    caption.appendChild(meta);
    if (state.browse.mode !== "random" && state.browse.favoritesOrder === "recent") {
      caption.appendChild(element("span", "meta", "收藏于 " + formatMoment(asset.favorited_at_ms)));
    }
    if (window.PhotoTimeline) caption.appendChild(window.PhotoTimeline.locationNode(located, "location-label"));
    tile.appendChild(caption);
    if (window.AIPhotoInfo && window.AIPhotoInfo.wholeCard) window.AIPhotoInfo.wholeCard(tile, frame);
    return tile;
  }

  // --------------------------------------------------------------------- detail
  function browseSnapshot(assetId) {
    return {
      assetId: String(assetId),
      scope: state.browse.scope,
      sourceId: state.browse.sourceId,
      captureFrom: state.browse.captureFrom,
      captureTo: state.browse.captureTo,
      advanced: Object.assign({}, state.browse.advanced),
      mediaFilters: ["media-type", "video-codec", "duration-min", "duration-max", "resolution"].map(function (name) {
        var control = document.getElementById("browse-" + name); return control ? control.value : "";
      }),
      scrollY: state.browse.returnScrollY,
      returnAssetId: state.browse.returnAssetId,
      returnAssetTop: state.browse.returnAssetTop,
      count: state.browse.count,
      savedAt: Date.now(),
      mode: state.browse.mode,
      folder: state.browse.mode === "folder" ? {path:state.browse.folder.path, recursive:state.browse.folder.recursive} : null,
      timelineReturnAnchor: state.browse.timelineReturnAnchor,
      timelineView: (state.browse.mode === "timeline" || state.browse.mode === "folder") && state.browse.timelineMount && state.browse.timelineMount.snapshot
        ? state.browse.timelineMount.snapshot() : null,
      random: state.browse.mode === "random" ? readRandomBrowse() : null,
    };
  }

  function saveBrowseReturn(assetId) {
    if (state.browse.mode === "random") {
      state.browse.random.scrollY = Math.max(0, Number(window.scrollY || window.pageYOffset) || 0);
      persistRandomBrowse();
    }
    var snapshot = browseSnapshot(assetId);
    state.browse.returnContext = snapshot;
    try { window.sessionStorage.setItem(BROWSE_RETURN_KEY, JSON.stringify(snapshot)); } catch (_error) {}
    return snapshot;
  }

  function bindBrowseSearch() {
    if (window.SearchHistory) window.SearchHistory.beforeGlobalSearch = saveSearchBrowse;
    els.setSearchScopeAction = window.SearchScopeEntry && window.SearchScopeEntry.configure({
      beforeNavigate: saveSearchBrowse,
      button: els.searchScopeAction,
      input: document.getElementById("global-search-query"),
      getScope: function () {
        if (!els.views.photoCollection.hidden && state.photoCollections.collection) {
          var collection = state.photoCollections.collection;
          return {kind:"photo_collection", photo_collection_id:Number(collection.collection_id),
            instance_token:String(collection.instance_token), revision:Number(collection.revision), name:String(collection.name)};
        }
        if (els.views.browse.hidden || state.detailRouteActive || !state.sourcesLoaded) return null;
        if (state.browse.scope === "favorites") return { kind: "favorites" };
        var source = state.sources.find(function (item) {
          return String(item.source_id) === String(state.browse.sourceId);
        });
        return source ? { kind: "source", source_id: Number(source.source_id), name: String(source.display_name || "图库") } : null;
      },
    });
  }

  function trackBrowseSelection(count) {
    var browse = state.browse;
    if (!count) browse.selectionRevision = null;
    else if (browse.selectionRevision == null && browse.timelineMount)
      browse.selectionRevision = browse.timelineMount.catalogFilterRevision;
  }

  function saveSearchBrowse() {
    var browse = state.browse;
    if (state.currentView !== "browse" || state.detailRouteActive || browse.contextIntent || browse.memoryRange ||
        browse.scope !== "all" || browse.mode !== "timeline" || !browse.timelineMount) return;
    try {
      var snapshot = browseSnapshot("");
      var view = snapshot.timelineView;
      if (!view || view.suspended || view.issuesMode || !view.readVersion || !view.catalogFilterRevision) return;
      snapshot.assetId = snapshot.returnAssetId = view.assetId || "";
      snapshot.returnAssetTop = view.assetTop;
      snapshot.timelineReturnAnchor = "";
      snapshot.scrollY = window.scrollY || 0;
      // The form may still contain debounced or invalid draft values.
      var applied = view.scope;
      snapshot.mediaFilters = [applied.media_type || "all", applied.video_codec || "all",
        applied.duration_min_ms == null ? "" : String(applied.duration_min_ms / 1000),
        applied.duration_max_ms == null ? "" : String(applied.duration_max_ms / 1000), applied.resolution || "all"];
      snapshot.selection = browse.photoSelection ? browse.photoSelection.snapshot() : null;
      snapshot.selectionRevision = browse.selectionRevision;
      snapshot.searchOrigin = window.location.href;
      var entry = Object.assign({}, window.history.state, { searchBrowse: snapshot });
      window.history.replaceState(entry, "", window.location.href);
    } catch (_error) { /* Search still works when the browser refuses a history write. */ }
  }

  function restoreSearchBrowse(persisted) {
    var history = window.history, snapshot = history && history.state && history.state.searchBrowse;
    if (!snapshot) return false;
    var entry = Object.assign({}, history.state);
    delete entry.searchBrowse;
    try { history.replaceState(entry, "", window.location.href); } catch (_error) { return false; }
    var navigation = window.performance && window.performance.getEntriesByType && window.performance.getEntriesByType("navigation")[0];
    if ((!persisted && (!navigation || navigation.type !== "back_forward")) ||
        snapshot.searchOrigin !== window.location.href || snapshot.mode !== "timeline" ||
        snapshot.scope !== "all" || !snapshot.timelineView) return false;

    // A page restored from the back/forward cache still has its old DOM and
    // selection. Revalidate it just like a newly loaded history entry.
    var browse = state.browse;
    if (browse.timelineMount) {
      browse.timelineMount.dispose();
      browse.timelineMount = null;
      browse.timelineScope = "";
    }
    if (browse.photoSelection) browse.photoSelection.reset();
    if (!restoreBrowseReturn(snapshot.assetId, snapshot)) return false;
    snapshot.searchReturn = {
      restoreSelection: browse.photoSelection && browse.photoSelection.prepareRestore(snapshot.selection,
        snapshot.selectionRevision === snapshot.timelineView.catalogFilterRevision),
    };
    showView("browse");
    browse.returnContext = null;
    browse.returnPending = false;
    return true;
  }

  function restoreBrowseReturn(assetId, snapshot) {
    if (!snapshot) try { snapshot = JSON.parse(window.sessionStorage.getItem(BROWSE_RETURN_KEY) || "null"); } catch (_error) {}
    if (!snapshot || String(snapshot.assetId) !== String(assetId)) return false;
    setBrowseScope(snapshot.scope === "favorites" ? "favorites" : "all");
    state.browse.sourceId = String(snapshot.sourceId || "");
    state.browse.captureFrom = String(snapshot.captureFrom || "");
    state.browse.captureTo = String(snapshot.captureTo || "");
    state.browse.advanced = Object.assign({}, snapshot.advanced || {});
    if (!snapshot.advanced && snapshot.mode === "list" && Array.isArray(snapshot.mediaFilters)) {
      var old = snapshot.mediaFilters, oldMin = old[2] === "" ? null : Number(old[2]), oldMax = old[3] === "" ? null : Number(old[3]);
      if (["h264", "hevc"].indexOf(old[1]) >= 0) state.browse.advanced.video_codec = old[1];
      if (["sd", "hd", "fhd", "4k"].indexOf(old[4]) >= 0) state.browse.advanced.resolution = old[4];
      if ((oldMin === null || Number.isFinite(oldMin) && oldMin >= 0 && oldMin * 1000 <= Number.MAX_SAFE_INTEGER) &&
          (oldMax === null || Number.isFinite(oldMax) && oldMax >= 0 && oldMax * 1000 <= Number.MAX_SAFE_INTEGER) &&
          (oldMin === null || oldMax === null || oldMin <= oldMax)) {
        if (oldMin !== null) state.browse.advanced.duration_min_ms = Math.round(oldMin * 1000);
        if (oldMax !== null) state.browse.advanced.duration_max_ms = Math.round(oldMax * 1000);
      }
    }
    state.browse.dateDraftDirty = false;
    state.browse.mode = snapshot.mode === "random" ? "random" : (state.browse.scope === "favorites" ? "list" : (snapshot.mode === "folder" ? "folder" : "timeline"));
    if (snapshot.mode === "folder" && snapshot.folder) {
      state.browse.folder.path = String(snapshot.folder.path || ""); state.browse.folder.recursive = Boolean(snapshot.folder.recursive);
      document.getElementById("browse-folder-recursive").checked = state.browse.folder.recursive;
    }
    state.browse.timelineReturnAnchor = snapshot.mode === "timeline" || snapshot.mode === "folder" ? String(snapshot.timelineReturnAnchor || "") : "";
    state.browse.returnScrollY = Math.max(0, Number(snapshot.scrollY) || 0);
    state.browse.returnAssetId = String(snapshot.returnAssetId || assetId);
    state.browse.returnAssetTop = Number.isFinite(Number(snapshot.returnAssetTop)) ? Number(snapshot.returnAssetTop) : null;
    var targetCount = Math.max(0, Number(snapshot.count) || 0);
    state.browse.returnTruncated = targetCount > PAGE_SIZE * 5;
    state.browse.returnTargetCount = Math.min(targetCount, PAGE_SIZE * 5);
    state.browse.returnContext = snapshot;
    state.browse.returnPending = true;
    state.browse.loaded = false;
    // Sources may have finished loading while the full details page was open.
    // Restore visible filters now; loadSources repeats this if options arrive later.
    els.browseSource.value = state.browse.sourceId;
    syncBrowseDateControls();
    ["media-type", "video-codec", "duration-min", "duration-max", "resolution"].forEach(function (name, index) {
      var control = document.getElementById("browse-" + name); if (control && snapshot.mediaFilters) control.value = snapshot.mediaFilters[index] || (name === "duration-min" || name === "duration-max" ? "" : "all");
    });
    if (document.getElementById("browse-media-type").value === "photo") state.browse.advanced = {};
    else if (Object.keys(state.browse.advanced).length) document.getElementById("browse-media-type").value = "video";
    if (snapshot.random) restoreRandomSnapshot(snapshot.random);
    updateAdvancedSummary();
    if (!snapshot.searchOrigin) try { window.sessionStorage.removeItem(BROWSE_RETURN_KEY); } catch (_error) {}
    return true;
  }

  function clearBrowseReturn() {
    state.browse.returnContext = null;
    try { window.sessionStorage.removeItem(BROWSE_RETURN_KEY); } catch (_error) {}
  }

  function restoreHomeContextOrigin() {
    var snapshot = window.history && window.history.state && window.history.state.contextHomeOrigin;
    if (!snapshot || !snapshot.assetId) return false;
    state.browse.contextStarting = true;
    try {
      if (!restoreBrowseReturn(snapshot.assetId, snapshot)) return false;
      showView("browse"); showBrowseMode(state.browse.mode);
      if ((state.browse.mode === "timeline" || state.browse.mode === "folder") && state.browse.timelineMount) {
        var scope = state.browse.mode === "folder" ? folderScope() :
          (state.browse.sourceId ? {kind:"source", source_id:Number(state.browse.sourceId)} : {kind:"all"});
        if (state.browse.mode !== "folder") {
          scope.media_type = document.getElementById("browse-media-type").value;
          Object.assign(scope, state.browse.advanced);
          if (state.browse.captureFrom) scope.effective_from = state.browse.captureFrom;
          if (state.browse.captureTo) scope.effective_to_exclusive = state.browse.captureTo;
        }
        state.browse.timelineScope = JSON.stringify(scope);
        state.browse.timelineMount.locateScope(scope, snapshot.assetId, snapshot.timelineView);
      } else restoreBrowsePosition();
      return true;
    } finally { state.browse.contextStarting = false; }
  }

  function restoreBrowsePosition() {
    if (!state.browse.returnPending) return;
    if (state.browse.mode === "random") {
      var random = state.browse.random;
      if (!random.batchIds.length) {
        state.browse.returnPending = false;
        return;
      }
      random.restorePagesTarget = Math.max(1, random.loadedPages || 1);
      random.returnAssetId = state.browse.returnAssetId;
      random.loadedPages = 0;
      random.assets = [];
      random.hasMore = true;
      state.browse.returnPending = false;
      loadRandomPage(true);
      return;
    }
    if (state.browse.mode === "timeline") {
      state.browse.returnTargetCount = 0;
      state.browse.returnPending = false;
      return;
    }
    if (!state.browse.loaded) return;
    if (state.browse.returnTruncated) {
      state.browse.returnTargetCount = 0;
      state.browse.returnPending = false;
      state.browse.returnTruncated = false;
      setStatus(els.browseStatus, browseSummary() + " 先返回首屏：原位置过深，已按预算限制恢复页数。", "error");
      window.requestAnimationFrame(function () { window.scrollTo(0, 0); });
      return;
    }
    if (state.browse.count < state.browse.returnTargetCount && state.browse.hasMore) {
      loadBrowse(false);
      return;
    }
    state.browse.returnTargetCount = 0;
    state.browse.returnPending = false;
    window.requestAnimationFrame(function () {
      var scrollY = state.browse.returnScrollY;
      var returnTile = els.assetGrid.querySelector('[data-asset-id="' + state.browse.returnAssetId + '"]');
      if (returnTile && state.browse.returnAssetTop !== null) {
        scrollY += returnTile.getBoundingClientRect().top - state.browse.returnAssetTop;
      }
      window.scrollTo(0, Math.max(0, scrollY));
    });
  }

  function loadedViewerNavigation(getItems, isValid, canLoadMore, loadMore) {
    var handle = null, current = null, busy = false, invalid = false, activeDialog = null, viewerEpoch = 0;
    function index() { return getItems().findIndex(function (item) { return String(item.asset_id) === String(current); }); }
    function update() {
      if (!handle) return;
      var rows = getItems(), at = index(), valid = !invalid && isValid() && handle.dialog.open && at >= 0 && !busy;
      handle.setPosition(valid ? "第 " + (at + 1) + " / " + rows.length + " 张" : "");
      handle.setNavigationEnabled(valid && at > 0, valid && (at + 1 < rows.length || Boolean(canLoadMore && canLoadMore())));
    }
    function select(id) {
      if (!handle || !handle.dialog.open || invalid || !isValid() || busy || index() < 0) return;
      var item = getItems().find(function (row) { return String(row.asset_id) === String(id); });
      if (item) handle.setAsset(item.asset_id, {mediaType: item.media_type});
    }
    return {
      previous: function () { var rows = getItems(), at = index(); if (at > 0) select(rows[at - 1].asset_id); },
      next: async function () {
        var rows = getItems(), at = index();
        if (!handle || !handle.dialog.open || invalid || !isValid() || busy || at < 0) return;
        if (at + 1 >= rows.length && canLoadMore && canLoadMore() && loadMore) {
          busy = true; update();
          var requestEpoch = viewerEpoch, requestDialog = handle.dialog, requestAsset = current;
          try {
            var outcome = await loadMore();
            if (requestEpoch !== viewerEpoch || handle.dialog !== requestDialog || current !== requestAsset || !requestDialog.open) return;
            if (outcome && outcome.viewerInvalid) invalid = true;
            else if (outcome === false && handle.dialog.open) handle.setNote("加载失败，请重试。");
          } catch (error) {
            if (requestEpoch !== viewerEpoch || handle.dialog !== requestDialog || current !== requestAsset || !requestDialog.open) return;
            if (error && (error.status === 409 || error.status === 404)) invalid = true;
            else if (handle.dialog.open) handle.setNote("加载失败，请重试。");
          } finally { if (requestEpoch === viewerEpoch) { busy = false; update(); } }
          if (requestEpoch !== viewerEpoch || handle.dialog !== requestDialog || current !== requestAsset || !requestDialog.open) return;
          if (handle.dialog.open && (invalid || !isValid())) handle.setNote("照片范围已变化，请关闭后重新打开。");
          if (!handle.dialog.open || invalid || !isValid()) return;
          rows = getItems(); at = index();
        }
        if (at >= 0 && at + 1 < rows.length) select(rows[at + 1].asset_id);
      },
      getWindow: function () { var at = index(); return !invalid && isValid() && at >= 0 ? getItems().slice(Math.max(0, at - 10), at + 11) : []; },
      getThumbnailWindow: function (id) {
        if (invalid || !isValid()) throw new Error("照片范围已变化");
        var rows = getItems(), at = rows.findIndex(function (row) { return String(row.asset_id) === String(id); });
        if (at < 0) throw new Error("缩略图位置不可用");
        var start = Math.max(0, Math.min(at - 10, rows.length - 21)), end = Math.min(rows.length, start + 21);
        return {items:rows.slice(start, end), hasPrevious:start > 0, hasNext:end < rows.length};
      },
      extendThumbnailWindow: function (direction, id, limit) {
        if (invalid || !isValid()) throw new Error("照片范围已变化");
        var rows = getItems(), at = rows.findIndex(function (row) { return String(row.asset_id) === String(id); });
        if (at < 0) throw new Error("缩略图位置不可用");
        var start = direction < 0 ? Math.max(0, at - limit) : at + 1, end = direction < 0 ? at : Math.min(rows.length, at + 1 + limit);
        return {items:rows.slice(start, end), hasMore:direction < 0 ? start > 0 : end < rows.length};
      },
      select: select,
      changed: function (id, viewer) {
        if (activeDialog !== viewer.dialog) { activeDialog = viewer.dialog; viewerEpoch += 1; busy = false; }
        handle = viewer; current = String(id); update();
      },
    };
  }

  // Collection grids already own their ordered DOM; keep a single card reference
  // and inspect at most the adjacent thumbnail window on each navigation.
  function domViewerNavigation(initialTile, container, isValid, canLoadMore, loadMore) {
    var tile = initialTile, pending = null, handle = null, activeDialog = null, epoch = 0, busy = false, invalid = false;
    function live() { return !invalid && isValid() && tile && tile.parentElement === container; }
    function neighbor(from, direction) {
      var next = from && (direction < 0 ? from.previousElementSibling : from.nextElementSibling);
      return next && next.dataset && next.dataset.assetId ? next : null;
    }
    function windowTiles() {
      if (!live()) return [];
      var before = [], after = [], node = tile;
      for (var i = 0; i < 10 && (node = neighbor(node, -1)); i++) before.unshift(node);
      node = tile;
      for (var j = 0; j < 10 && (node = neighbor(node, 1)); j++) after.push(node);
      return before.concat([tile], after);
    }
    function update() {
      if (!handle) return;
      var enabled = live() && handle.dialog.open && !busy;
      handle.setPosition(enabled ? "照片浏览" : "");
      handle.setNavigationEnabled(enabled && Boolean(neighbor(tile, -1)),
        enabled && (Boolean(neighbor(tile, 1)) || Boolean(canLoadMore && canLoadMore())));
    }
    function choose(target) {
      if (!handle || !handle.dialog.open || !live() || busy || !target || target.parentElement !== container) return;
      pending = target; handle.setAsset(target.dataset.assetId, {mediaType: target.dataset.mediaType});
    }
    return {
      previous: function () { choose(neighbor(tile, -1)); },
      next: async function () {
        if (!handle || !handle.dialog.open || !live() || busy) return;
        var target = neighbor(tile, 1);
        if (!target && canLoadMore && canLoadMore() && loadMore) {
          busy = true; update();
          var requestEpoch = epoch, requestDialog = handle.dialog, requestTile = tile;
          try {
            var outcome = await loadMore();
            if (requestEpoch !== epoch || handle.dialog !== requestDialog || tile !== requestTile || !requestDialog.open) return;
            if (outcome && outcome.viewerInvalid) invalid = true;
            else if (outcome === false) handle.setNote("加载失败，请重试。");
          } catch (error) {
            if (requestEpoch !== epoch || handle.dialog !== requestDialog || tile !== requestTile || !requestDialog.open) return;
            if (error && (error.status === 409 || error.status === 404)) invalid = true;
            else handle.setNote("加载失败，请重试。");
          } finally { if (requestEpoch === epoch) { busy = false; update(); } }
          if (requestEpoch !== epoch || handle.dialog !== requestDialog || tile !== requestTile || !requestDialog.open) return;
          if (invalid || !isValid()) { handle.setNote("照片范围已变化，请关闭后重新打开。"); return; }
          target = neighbor(tile, 1);
        }
        choose(target);
      },
      getWindow: function () { return windowTiles().map(function (entry) { return {asset_id:entry.dataset.assetId}; }); },
      getThumbnailWindow: function (id) {
        if (!live()) throw new Error("照片范围已变化");
        var rows = Array.prototype.filter.call(container.children, function (entry) { return entry.dataset && entry.dataset.assetId; });
        var at = rows.findIndex(function (entry) { return String(entry.dataset.assetId) === String(id); });
        if (at < 0) throw new Error("缩略图位置不可用");
        var start = Math.max(0, Math.min(at - 10, rows.length - 21)), end = Math.min(rows.length, start + 21);
        return {items:rows.slice(start, end).map(function (entry) { return {asset_id:entry.dataset.assetId}; }),
          hasPrevious:start > 0, hasNext:end < rows.length};
      },
      extendThumbnailWindow: function (direction, id, limit) {
        if (!live()) throw new Error("照片范围已变化");
        var rows = Array.prototype.filter.call(container.children, function (entry) { return entry.dataset && entry.dataset.assetId; });
        var at = rows.findIndex(function (entry) { return String(entry.dataset.assetId) === String(id); });
        if (at < 0) throw new Error("缩略图位置不可用");
        var start = direction < 0 ? Math.max(0, at - limit) : at + 1, end = direction < 0 ? at : Math.min(rows.length, at + 1 + limit);
        return {items:rows.slice(start, end).map(function (entry) { return {asset_id:entry.dataset.assetId}; }), hasMore:direction < 0 ? start > 0 : end < rows.length};
      },
      select: function (id) { var target = Array.prototype.find.call(container.children, function (entry) { return entry.dataset && String(entry.dataset.assetId) === String(id); }); choose(target); },
      changed: function (id, viewer) {
        if (activeDialog !== viewer.dialog) { activeDialog = viewer.dialog; epoch += 1; busy = false; }
        handle = viewer;
        if (pending && String(pending.dataset.assetId) === String(id)) { tile = pending; pending = null; }
        else if (!tile || String(tile.dataset.assetId) !== String(id)) invalid = true;
        update();
      },
    };
  }

  function showDetail(assetId) {
    photoReturnCheckSeq += 1;
    var timelineItem = arguments[1];
    var onPhotoLoaded = arguments[2];
    var issueCard = arguments[3];
    if (state.browse.mode === "random") {
      state.browse.random.scrollY = Math.max(0, Number(window.scrollY || window.pageYOffset) || 0);
      persistRandomBrowse();
    }
    var returnTile = issueCard ? issueCard.parentElement :
      (state.browse.mode === "timeline" || state.browse.mode === "folder" ? els.browseTimeline : els.assetGrid)
        .querySelector('[data-asset-id="' + String(assetId) + '"]');
    if (!window.AIPhotoInfo) { location.hash = "#/asset/" + encodeURIComponent(assetId); return; }
    if (state.detailViewer && state.detailViewer.dialog.open) state.detailViewer.close();
    var timelineMount = timelineItem && (state.browse.mode === "timeline" || state.browse.mode === "folder") ? state.browse.timelineMount : null;
    var randomState = state.browse.random, randomBatch = state.browse.mode === "random" ? randomState.batchIds : null;
    var randomNavigation = randomBatch && randomState.assets.some(function (item) { return String(item.asset_id) === String(assetId); })
      ? loadedViewerNavigation(function () { return randomState.assets; }, function () { return state.browse.mode === "random" && randomState.batchIds === randomBatch; },
        function () { return randomState.hasMore && !randomState.loading; }, function () { return loadRandomPage(false); }) : null;
    var listVersion = state.browse.requestVersion;
    var favoritesOwner = state.browse.scope === "favorites" ? state.browse.favoritesWindow : null;
    var favoritesValid = function () { return state.browse.requestVersion === listVersion && state.browse.scope === "favorites" &&
      state.browse.favoritesWindow === favoritesOwner; };
    var favoritesNavigation = favoritesOwner && returnTile ? collectionWindowNavigation(favoritesOwner, returnTile, favoritesValid,
      function (node) { if (state.browse.favoritesWindow === favoritesOwner) state.browse.favoritesViewerTile = node; }) : null;
    if (favoritesNavigation) state.browse.favoritesViewerTile = returnTile;
    var timelineNavigation = timelineMount && timelineMount.viewerNavigation ? timelineMount.viewerNavigation(timelineItem, function (item) {
      state.browse.timelineReturnAnchor = item.anchor || "";
      state.browse.returnAssetId = String(item.asset_id);
    }) : null;
    state.detailViewer = window.AIPhotoInfo.open(assetId, {
      contextFolder: state.browse.mode === "folder" && !state.browse.folder.recursive ? {sourceId: state.browse.sourceId, path: state.browse.folder.path} : null,
      mediaType: (timelineItem && timelineItem.media_type) || (returnTile && returnTile.dataset.mediaType),
      navigation: timelineNavigation || randomNavigation || favoritesNavigation || undefined,
      onAssetChange: function (id, viewer) { if (randomNavigation) randomNavigation.changed(id, viewer);
        if (favoritesNavigation) favoritesNavigation.changed(id, viewer); },
      title: "查看照片", alt: state.browse.mode === "random" ? "照片" : "照片 #" + assetId,
      onPhotoLoaded: onPhotoLoaded,
      returnFocus: function (id) {
        if (timelineNavigation && timelineMount && timelineMount.viewerFocusTarget) return timelineMount.viewerFocusTarget(id);
        if (state.browse.mode !== "timeline") {
          var frame = els.assetGrid.querySelector('.thumb-frame[data-asset-id="' + String(id) + '"]');
          if (frame) return frame;
        }
        if (returnTile && returnTile.isConnected === false && onPhotoLoaded) {
          return els.browseTimeline.querySelector('[data-display-issues="true"]');
        }
        return returnTile && returnTile.querySelector("button");
      },
      onContextBrowse: function (id) {
        var current = timelineNavigation && timelineNavigation.current && timelineNavigation.current();
        if (current && current.anchor) state.browse.timelineReturnAnchor = current.anchor;
        state.browse.returnScrollY = Math.max(0, Number(window.scrollY || window.pageYOffset) || 0);
        state.browse.returnAssetId = String(id);
        state.browse.returnAssetTop = returnTile ? returnTile.getBoundingClientRect().top : null;
        var snapshot = saveBrowseReturn(id);
        var historyState = Object.assign({}, window.history.state || {}, {contextHomeOrigin:snapshot});
        window.history.replaceState(historyState, "", window.location.href);
      },
      onOpenFullDetails: function (id) {
        state.browse.returnScrollY = Math.max(0, Number(window.scrollY || window.pageYOffset) || 0);
        state.browse.returnAssetId = String(id);
        state.browse.returnAssetTop = returnTile ? returnTile.getBoundingClientRect().top : null;
        saveBrowseReturn(id);
        return window.AIPhotoInfo.navigateToDetails(id, "home");
      },
      onFavoriteChanged: function (id, result) {
        if (state.currentView !== "browse") return;
        if (state.browse.scope !== "favorites" && window.PhotoFavorites) {
          window.PhotoFavorites.applyChange(els.assetGrid, result);
          window.PhotoFavorites.applyChange(els.browseTimeline, result);
        }
        if (state.browse.scope !== "favorites" || result.is_favorite) return;
        var scrollY = Math.max(0, Number(window.scrollY || window.pageYOffset) || 0);
        var tile = els.assetGrid.querySelector('[data-asset-id="' + String(id) + '"]');
        if (tile) tile.remove();
        state.browse.count = Math.max(0, state.browse.count - 1);
        state.browse.cursor = null;
        state.browse.hasMore = false;
        state.browse.favoritesRevision = Number(result.favorites_revision);
        state.browse.loaded = false;
        state.browse.requestVersion += 1;
        state.browse.loading = false;
        loadBrowse(true).then(function () {
          window.requestAnimationFrame(function () { window.scrollTo(0, scrollY); });
        });
      },
      onClose: function (lastAssetId) {
        var randomVersion = randomState.requestVersion;
        var randomReturnSequence = ++photoReturnCheckSeq;
        if (randomNavigation && String(lastAssetId) !== String(assetId) && !state.detailRouteTransition) {
          var randomReturnValid = function () {
            return state.currentView === "browse" && state.browse.mode === "random" && !state.detailViewer &&
              !document.querySelector("dialog.photo-viewer-dialog[open]") &&
              randomState.batchIds === randomBatch && randomState.requestVersion === randomVersion &&
              photoReturnCheckSeq === randomReturnSequence;
          };
          var finishRandomRestore;
          var randomRestore = new Promise(function (resolve) { finishRandomRestore = resolve; });
          var randomRestoreWanted = recheckPhotoReturn({viewerFocusTarget:function (id) {
            return els.assetGrid.querySelector('.thumb-frame[data-asset-id="' + String(id) + '"]');
          }}, lastAssetId, randomRestore, randomReturnValid);
          window.requestAnimationFrame(function () {
            finishRandomRestore(randomRestoreWanted() && randomReturnValid() && focusRandomAsset(lastAssetId));
          });
        }
        var lastTimelineItem = timelineNavigation && timelineNavigation.current();
        var timelineStillValid = timelineNavigation && timelineNavigation.valid();
        var traceId = lastTimelineItem && String(lastTimelineItem.asset_id);
        if (timelineNavigation) timelineNavigation.dispose();
        var lastFavorite = favoritesNavigation && favoritesNavigation.current(), favoriteStillValid = favoritesNavigation && favoritesValid();
        if (favoritesNavigation) favoritesNavigation.dispose();
        if (state.browse.favoritesWindow === favoritesOwner) state.browse.favoritesViewerTile = null;
        state.detailViewer = null;
        if (favoriteStillValid && lastFavorite && lastFavorite.isConnected !== false && String(lastFavorite.dataset.assetId) !== String(assetId)) {
          lastFavorite.scrollIntoView({block:"center", inline:"nearest"});
          recheckPhotoReturn({viewerFocusTarget:function () { return lastFavorite; }}, lastFavorite.dataset.assetId, true, favoritesValid);
        }
        if (favoritesOwner) favoritesOwner.schedule();
        if (timelineStillValid && lastTimelineItem &&
            state.browse.timelineMount === timelineMount && (state.browse.mode === "timeline" || state.browse.mode === "folder")) {
          var returnResult = (timelineMount.restoreViewerAsset || timelineMount.setReturnAnchor)(lastTimelineItem.asset_id, lastTimelineItem.anchor);
          var returnCheckSeq = ++photoReturnCheckSeq;
          window.PhotoTimeline.recheckReturn(timelineMount, traceId, returnResult, function () {
            if (state.detailViewer || state.browse.timelineMount !== timelineMount ||
                (state.browse.mode !== "timeline" && state.browse.mode !== "folder") || photoReturnCheckSeq !== returnCheckSeq) return false;
            return true;
          });
        }
        if (state.detailRouteTransition) { state.detailRouteTransition = false; return; }
        if (state.browse.scope === "favorites" && returnTile && !returnTile.isConnected) {
          var nextTile = els.assetGrid.querySelector(".thumb-frame");
          if (nextTile) nextTile.focus();
          else els.browseStatus.focus();
        }
      }
    });
    if (timelineNavigation) timelineNavigation.bind(state.detailViewer);
  }

  function renderDetail(assetId) {
    showView("detail");
    if (state.detailUrls) state.detailUrls.releaseAll();
    window.scrollTo(0, 0);
    state.detailPreviewFit = null;
    if (state.detailInfoMount) state.detailInfoMount.dispose();
    var detailSeq = state.detailSeq = (state.detailSeq || 0) + 1;
    els.detailBody.textContent = "";
    els.detailBody.appendChild(element("p", "state-block", "正在读取图片详情…"));
    request("/assets/" + encodeURIComponent(assetId))
      .then(function (result) {
        if (state.detailSeq === detailSeq) drawDetail(result.body || {}, assetId);
      })
      .catch(function (failure) {
        if (state.detailSeq !== detailSeq) return;
        els.detailBody.textContent = "";
        els.detailBody.appendChild(
          element("p", "error", "读取图片详情失败：" + describe(failure))
        );
      });
  }

  function drawDetail(body, assetId) {
    els.detailBody.textContent = "";
    var mapReturn = null;
    try { mapReturn = JSON.parse(sessionStorage.getItem("aisearch.map-return.v1") || "null"); } catch (_) {}
    var mapReturnCenter = mapReturn && Array.isArray(mapReturn.center) ? mapReturn.center.map(Number) : [];
    var hasValidMapReturn = Boolean(mapReturn && mapReturn.viewOnly === true && mapReturn.version !== undefined &&
      mapReturn.version !== null && isFinite(Number(mapReturn.version)) &&
      mapReturnCenter.length >= 2 && mapReturnCenter.every(isFinite) &&
      mapReturnCenter[0] >= -180 && mapReturnCenter[0] <= 180 && mapReturnCenter[1] >= -90 && mapReturnCenter[1] <= 90 &&
      isFinite(Number(mapReturn.zoom)) && Number(mapReturn.zoom) >= 0 && Number(mapReturn.zoom) <= 19);
    if (hasValidMapReturn) {
      var mapBack = element("a", "nav-link", "返回地图相册");
      mapBack.href = "/map";
      els.detailBody.appendChild(mapBack);
    }
    var label = detailLabel(body, assetId);
    var figure = element("figure", "detail-figure");
    var controls = element("div", "detail-preview-controls");
    var zoomOut = element("button", null, "−");
    zoomOut.type = "button";
    zoomOut.disabled = true;
    zoomOut.setAttribute("aria-label", "缩小预览");
    var fit = element("button", null, "适合窗口");
    fit.type = "button";
    fit.disabled = true;
    var actual = element("button", null, "实际大小");
    actual.type = "button";
    actual.disabled = true;
    var zoomIn = element("button", null, "+");
    zoomIn.type = "button";
    zoomIn.disabled = true;
    zoomIn.setAttribute("aria-label", "放大预览");
    var zoomLabel = element("span", "hint", "读取尺寸中…");
    [zoomOut, fit, actual, zoomIn, zoomLabel].forEach(function (control) {
      controls.appendChild(control);
    });
    figure.appendChild(controls);
    var holder = element("div", "thumb-frame detail-preview-frame");
    figure.appendChild(holder);
    var caption = element("figcaption", "hint", "正在加载预览…");
    figure.appendChild(caption);
    var viewer = element("div", "detail-viewer-layout");
    viewer.appendChild(figure);
    var infoHost = element("aside", "photo-info-panel", "");
    viewer.appendChild(infoHost);
    els.detailBody.appendChild(viewer);
    if (window.AIPhotoInfo) {
      state.detailInfoMount = window.AIPhotoInfo.render(infoHost, assetId, { detail: body });
    }
    var advanced = element("details", "detail-advanced");
    var advancedTitle = element("summary", null, "更多信息与位置记录");
    advanced.appendChild(advancedTitle);
    els.detailBody.appendChild(advanced);

    var preview = { image: null, naturalWidth: 0, naturalHeight: 0, scale: 1, mode: "fit" };
    function applyScale(scale) {
      if (!preview.image || !preview.naturalWidth || !preview.naturalHeight) {
        return;
      }
      preview.scale = Math.max(0.1, Math.min(8, scale));
      preview.image.style.width = Math.round(preview.naturalWidth * preview.scale) + "px";
      preview.image.style.height = Math.round(preview.naturalHeight * preview.scale) + "px";
      zoomLabel.textContent = Math.round(preview.scale * 100) + "%";
      zoomOut.disabled = preview.scale <= 0.1;
      zoomIn.disabled = preview.scale >= 8;
    }
    function fitPreview() {
      if (!preview.image || !preview.naturalWidth || !preview.naturalHeight) {
        return;
      }
      preview.mode = "fit";
      var availableWidth = Math.max(1, holder.clientWidth - 16);
      var availableHeight = Math.max(1, holder.clientHeight - 16);
      applyScale(Math.min(availableWidth / preview.naturalWidth, availableHeight / preview.naturalHeight));
    }
    zoomOut.addEventListener("click", function () {
      preview.mode = "zoom";
      applyScale(preview.scale / 1.25);
    });
    zoomIn.addEventListener("click", function () {
      preview.mode = "zoom";
      applyScale(preview.scale * 1.25);
    });
    fit.addEventListener("click", fitPreview);
    actual.addEventListener("click", function () {
      preview.mode = "actual";
      applyScale(1);
    });
    state.detailPreviewFit = function () {
      if (preview.mode === "fit") {
        fitPreview();
      }
    };
    [zoomOut, fit, actual, zoomIn].forEach(function (control) {
      control.disabled = true;
    });
    function showPreviewArtifact(artifact, description, onError) {
      var image = placeImage(holder, artifact.url, description, function (loaded) {
        preview.image = loaded;
        preview.naturalWidth = loaded.naturalWidth;
        preview.naturalHeight = loaded.naturalHeight;
        [zoomOut, fit, actual, zoomIn].forEach(function (control) {
          control.disabled = false;
        });
        fitPreview();
      });
      image.className = "detail-preview-image";
      if (onError) image.addEventListener("error", onError, { once: true });
    }

    fetchArtifact("/assets/" + assetId + "/preview", holder, true).then(function (preview) {
      if (preview.cancelled) return;
      if (preview.ok) {
        showPreviewArtifact(preview, "预览：" + label, function () {
          if (preview.displayKind !== "original") return;
          fetchArtifact("/assets/" + assetId + "/preview?converted=1", holder, true).then(function (fallback) {
            if (fallback.ok) {
              showPreviewArtifact(fallback, "缩放图：" + label);
              text(caption, fallback.displayKind === "thumbnail" ? "缩略图" : fallback.displayKind === "cached" ? "缓存预览" : "缩放图");
            }
          });
        });
        var displayText = { original: "原图", scaled: "缩放图", cached: "缓存预览", thumbnail: "缩略图" }[preview.displayKind] || "预览";
        text(caption, preview.originalAvailable === "false" ? displayText + "可用；原文件当前不可用。" : displayText);
        if (preview.originalAvailable === "false") {
          addBadge(holder, "badge badge-original-missing", "原文件不可用");
        }
        return;
      }
      caption.textContent = "预览不可用（" + preview.code + "），正在回退缩略图…";
      return fetchArtifact("/assets/" + assetId + "/thumbnail", holder, true).then(function (thumb) {
        if (thumb.cancelled) return;
        if (thumb.ok) {
          showPreviewArtifact(thumb, "缩略图：" + label);
          text(
            caption,
            "预览不可用（" + preview.code + "），已回退显示缩略图" +
              (thumb.originalAvailable === "false" ? "；原文件当前不可用。" : "。")
          );
          if (thumb.originalAvailable === "false") {
            addBadge(holder, "badge badge-original-missing", "原文件不可用");
          }
          return;
        }
        clearFrame(holder);
        zoomLabel.textContent = "预览不可用";
        noteInFrame(holder, "error", "没有任何可用产物：" + thumb.code);
        text(
          caption,
          "原文件不可用（" +
            thumb.code +
            "，请求编号 " +
            (thumb.request_id || "无") +
            "），也没有已生成的缩略图。"
        );
      });
    });

    if (window.AIPhotoInfo) window.AIPhotoInfo.renderAdvanced(body, assetId, advanced);
  }

  function placeImage(holder, url, altText, onLoaded) {
    clearFrame(holder);
    var image = document.createElement("img");
    image.alt = altText;
    image.addEventListener("error", function () {
      if (state.detailUrls) state.detailUrls.release(holder);
      clearFrame(holder);
      noteInFrame(holder, "error", "图片无法显示（IMAGE_UNREADABLE）");
    });
    if (typeof onLoaded === "function") {
      image.addEventListener("load", function () {
        onLoaded(image);
      });
    }
    image.src = url;
    holder.appendChild(image);
    return image;
  }

  //: The detail payload carries ``locations`` (not ``current_location``), so the first
  //: registered position names the image instead of the bare asset id.
  function detailLabel(body, assetId) {
    var locations = body.locations || [];
    for (var index = 0; index < locations.length; index += 1) {
      var location = locations[index];
      if (location && location.relative_path) {
        return location.relative_path;
      }
    }
    return "资产 #" + assetId;
  }

  function buildLocationTable(locations) {
    var table = element("table");
    var head = element("thead");
    var headRow = element("tr");
    ["来源", "相对路径", "可用性（最近扫描）", "大小", "修改时间"].forEach(function (label) {
      var cell = element("th", null, label);
      cell.scope = "col";
      headRow.appendChild(cell);
    });
    head.appendChild(headRow);
    table.appendChild(head);
    var body = element("tbody");
    if (!locations.length) {
      var empty = element("tr");
      var cell = element("td", null, "没有登记任何位置。");
      cell.colSpan = 5;
      empty.appendChild(cell);
      body.appendChild(empty);
    }
    locations.forEach(function (location) {
      var row = element("tr");
      row.appendChild(
        element("td", null, location.source_display_name || "#" + location.source_id)
      );
      row.appendChild(element("td", null, location.relative_path));
      row.appendChild(
        element(
          "td",
          null,
          location.availability === "PRESENT"
            ? "在库"
            : location.availability === "MISSING"
              ? "缺失"
              : location.availability
        )
      );
      row.appendChild(element("td", null, formatBytes(location.size)));
      row.appendChild(element("td", null, formatMoment(Number(location.mtime_ns) / 1000000)));
      body.appendChild(row);
    });
    table.appendChild(body);
    return table;
  }

  // ------------------------------------------------------------------ navigation
  function clearHash() {
    if (location.hash) {
      // ``replaceState`` does not fire ``hashchange``, so the view switch stays in charge.
      var path = location.pathname + location.search;
      if (path === "/" && state.browse.scope === "favorites") path = "/?view=favorites";
      history.replaceState(null, "", path);
    }
  }

  var memoryThemePanel = null;
  function cancelMemoryRequests() {
    if (memoryThemePanel) memoryThemePanel.reset();
    if (window.PhotoEventsUI) window.PhotoEventsUI.stop();
    clearTimeout(state.memories.nextTimer);
    state.memories.nextTimer = null;
    if (state.memories.cardController) state.memories.cardController.abort();
    if (state.memories.previewController) state.memories.previewController.abort();
    if (state.memories.actionController) state.memories.actionController.abort();
    state.memories.cardController = null;
    state.memories.previewController = null;
    state.memories.actionController = null;
  }

  function showView(name) {
    var previousView = state.currentView;
    if (previousView === "themes" && name !== "themes" && window.TagAlbums) window.TagAlbums.leave();
    if (previousView === "browse" && name !== "browse" && name !== "detail") leaveContextBrowse();
    if (previousView === "browse" && name !== "browse") cancelAdvancedFilterTimer();
    if (name !== "browse" && name !== "detail" && state.browse.timelineMount) state.browse.timelineMount.suspend();
    if (previousView === "detail" && name !== "detail") {
      state.detailSeq = (state.detailSeq || 0) + 1;
      if (state.detailUrls) state.detailUrls.releaseAll();
    }
    if (previousView === "sources" && name !== "sources") {
      state.sourceStatisticsRestoreSeq += 1;
      pruneSourceDetailConsumers(++state.sourceDetailGeneration);
      if (state.sourceStatisticsRetryTimer !== null) clearTimeout(state.sourceStatisticsRetryTimer);
      state.sourceStatisticsRetryTimer = null;
      if (state.sourceStatisticsController) state.sourceStatisticsController.abort();
      state.sourceStatisticsStaleEpoch += 1;
    }
    if (previousView === "photoCollection" && name !== "photoCollection") {
      if (state.photoCollections.timelineMount) state.photoCollections.timelineMount.suspend();
      state.photoCollections.requestVersion += 1;
      if (state.photoCollections.windowMount) state.photoCollections.windowMount.dispose();
      state.photoCollections.windowMount = null; state.photoCollections.windowViewerTile = null;
    }
    if (previousView === "photoSmartCollection" && name !== "photoSmartCollection") {
      if (state.photoSmart.windowMount) state.photoSmart.windowMount.dispose();
      state.photoSmart.windowMount = null; state.photoSmart.windowViewerTile = null;
      if (els.photoSmartAssets && els.photoSmartAssets.classList) els.photoSmartAssets.classList.add("grid");
      state.photoSmart.viewEpoch += 1;
      state.photoSmart.requestVersion += 1;
      state.photoSmart.entryEpoch += 1;
      stopPhotoSmartRefreshObserver();
      if (state.photoSmart.pager) state.photoSmart.pager.setEnabled(false);
    }
    if (previousView === "memories" && name !== "memories") {
      state.memories.requestVersion += 1;
      state.memories.previewRequestVersion += 1;
      state.memories.loading = false;
      if (state.memories.timelineMount) state.memories.timelineMount.dispose();
      state.memories.timelineMount = null;
      cancelMemoryRequests();
    }
    if (name === "sources") enterEmbeddingManagementView(previousView);
    state.currentView = name;
    if (name === "sources" && previousView !== "sources" && state.refreshRunning) {
      if (state.refreshTimer !== null) clearTimeout(state.refreshTimer);
      state.refreshTimer = null;
      if (state.refreshPollInFlight) state.refreshPollImmediate = true;
      else pollRefresh();
    }
    if (name !== "sources") stopEmbeddingTaskPoll();
    if (name !== "detail" && state.detailInfoMount) {
      state.detailInfoMount.dispose();
      state.detailInfoMount = null;
    }
    ["sources", "browse", "detail", "photoCollections", "photoCollection", "photoSmartCollection", "memories", "themes"].forEach(function (view) {
      var section = els.views[view];
      if (!section) return;
      var active = view === name;
      section.hidden = !active;
    });
    Array.prototype.forEach.call(els.navButtons, function (button) {
      button.setAttribute("aria-current", button.dataset.view === name ? "true" : "false");
    });
    var shellLinks = document.querySelectorAll ? document.querySelectorAll("[data-shell-page]") : [];
    Array.prototype.forEach.call(shellLinks, function (link) {
      var activePage = name === "sources" ? "management" :
        (name === "themes" ? "themes" : (name === "memories" ? "memories" :
        (name === "photoCollections" || name === "photoCollection" || name === "photoSmartCollection" ? "photo-collections" :
          (name === "browse" && state.browse.scope === "favorites" ? "favorites" : "photos"))));
      if (link.dataset.shellPage === activePage) {
        link.setAttribute("aria-current", "page");
      } else {
        link.removeAttribute("aria-current");
      }
    });
    els.main.focus({ preventScroll: true });
    if (name === "browse") showBrowseMode(state.browse.mode);
    if (name === "sources") {
      if (previousView !== "sources") state.sourceStatisticsRetries = {};
      if (previousView !== "sources" && state.sourcesLoaded) renderSources();
      if (previousView !== "sources" && state.sourcesLoaded) restoreSourceStatistics(state.sourcesRequestVersion);
      loadSourcePaths(false);
      maybeRefreshSourceStatistics();
      loadEmbeddingManagementStatus();
    }
    if (name === "photoCollections") {
      if (state.photoCollectionKind === "smart") loadPhotoSmartCollections(false);
      else loadPhotoCollections(false);
    }
    if (name === "photoCollection") loadPhotoCollectionAssets(false);
    if (name === "photoSmartCollection") loadPhotoSmartAssets(false);
    if (name === "memories") loadMemoriesRoute();
    if (name === "themes" && window.TagAlbums) window.TagAlbums.enter();
    updateSearchScopeAction();
  }

  var embeddingStatusRequest = null;
  var embeddingStatusEpoch = 0;
  var embeddingCandidateRefreshPending = false;
  var embeddingTaskPollTimer = null;
  var embeddingTaskPollRequest = null;
  var embeddingChecks = Object.create(null);
  var embeddingCheckSequence = 0;
  var embeddingTaskSignature = null;
  function embeddingProviderSnapshot(provider) {
    var generation = provider.generation || {};
    return {
      provider_id: String(provider.provider_id || ""),
      processor_id: String(provider.processor_id || ""),
      space_id: String(provider.space_id || ""),
      generation_id: String((generation.generation_id || provider.generation_id) || ""),
      profile_id: String((generation.profile_id || provider.profile_id) || ""),
      is_active: Boolean(provider.is_active),
    };
  }
  function sameEmbeddingSnapshot(left, right) {
    return Boolean(left && right && left.provider_id === right.provider_id &&
      left.processor_id === right.processor_id && left.space_id === right.space_id &&
      left.generation_id === right.generation_id && left.profile_id === right.profile_id &&
      left.is_active === right.is_active);
  }
  function clearEmbeddingChecks(providerId) {
    var keys = providerId ? [providerId] : Object.keys(embeddingChecks);
    keys.forEach(function (key) {
      var check = embeddingChecks[key];
      if (check && check.state === "checking") check.obsolete = true;
      else delete embeddingChecks[key];
    });
  }
  function enterEmbeddingManagementView(previousView) {
    if (previousView !== "sources") clearEmbeddingChecks();
  }
  function observeEmbeddingTask(task) {
    var taskSignature = task
      ? [task.task_id || "", task.provider_id || "", task.status || ""].join("|")
      : "none";
    var changed = embeddingTaskSignature !== null && embeddingTaskSignature !== taskSignature;
    if (changed) clearEmbeddingChecks();
    embeddingTaskSignature = taskSignature;
    return changed;
  }
  function safeEmbeddingCode(value) {
    var code = String(value || "");
    return /^[A-Za-z0-9_.:-]{1,80}$/.test(code) ? code : "检查详情";
  }
  function embeddingCoverageText(coverage) {
    if (!coverage || typeof coverage !== "object") return "";
    if (coverage.covered === null || coverage.covered === undefined || coverage.required === null || coverage.required === undefined) return "";
    var covered = Number(coverage.covered);
    var required = Number(coverage.required);
    if (!isFinite(covered) || !isFinite(required)) return "";
    var summary = "；在线可索引图片覆盖：" + covered + "/" + required;
    if (required > 0) {
      var percent = coverage.percent === null || coverage.percent === undefined || coverage.percent === ""
        ? NaN : Number(coverage.percent);
      if (!isFinite(percent)) percent = covered * 100 / required;
      summary += "（" + percent.toFixed(1) + "%）";
    }
    var labels = {missing: "缺失", pending_outbox: "待提交", pending_repair: "待修复",
      stale_entries: "过期条目", unreadable_artifacts: "不可读产物"};
    Object.keys(labels).forEach(function (key) {
      var count = Number(coverage[key]);
      if (isFinite(count) && count > 0) summary += "；" + labels[key] + " " + count;
    });
    return summary;
  }
  function embeddingOfflineWarning(coverage) {
    var count = Number(coverage && coverage.offline_assets);
    if (!isFinite(count) || count <= 0) return "";
    return "；另有 " + count + " 条资产当前没有可用位置，不计入上述在线覆盖率；切换后它们可能缺少新模型语义结果，恢复原图后需增量建库";
  }
  function embeddingCheckMessage(check) {
    if (!check || check.state === "idle") return "点击检查以核验索引覆盖和切换资格。";
    if (check.state === "checking" && check.obsolete) return "模型或建库状态已变化；本次结果将作废，正在等待检查请求结束…";
    if (check.state === "checking") return "正在检查索引…（可能需要一些时间）";
    if (check.state === "error") return "检查失败：" + String(check.message || "请求失败") + "（可重新检查）";
    var body = check.body || {};
    if (body.status === "not_ready" || body.reason === "NO_GENERATION") return "尚无可检查的索引，请先建库。";
    var coverage = embeddingCoverageText(body.coverage);
    if (check.state === "passed") return "最近一次检查通过，可以安排切换" + coverage +
      embeddingOfflineWarning(body.coverage) + "。";
    var selection = body.selection_error;
    var code = selection && selection.code;
    var reason = selection && selection.details && selection.details.reason;
    code = code || reason || body.reason;
    var message = "检查完成，暂不能切换" + coverage + embeddingOfflineWarning(body.coverage);
    if (code) message += "；原因：" + safeEmbeddingCode(code);
    if (body.coverage && Number(body.coverage.required) === 0) message += "；当前没有可核验资产，不能据此确认切换资格";
    return message + "。可重新检查。";
  }
  function embeddingCheckIsCurrent(check, provider) {
    if (!check || !sameEmbeddingSnapshot(check.snapshot, embeddingProviderSnapshot(provider))) return false;
    if (check.state !== "passed") return true;
    var body = check.body || {};
    var snapshot = embeddingProviderSnapshot(provider);
    return body.status === "ok" && body.switch_eligible === true && Boolean(body.profile_id) &&
      body.provider_id === provider.provider_id && body.generation_id === snapshot.generation_id &&
      body.profile_id === snapshot.profile_id;
  }
  function stopEmbeddingTaskPoll() {
    if (embeddingTaskPollTimer !== null) window.clearTimeout(embeddingTaskPollTimer);
    embeddingTaskPollTimer = null;
  }
  function scheduleEmbeddingTaskPoll() {
    stopEmbeddingTaskPoll();
    if (state.currentView !== "sources" || document.hidden) return;
    embeddingTaskPollTimer = window.setTimeout(pollEmbeddingTaskProgress, 1500);
  }
  function candidateBuildResultText(task) {
    var progress = task.job_progress || {};
    var parts = ["新模型建库结果：" + task.status];
    if (task.last_error) parts.push(String(task.last_error.code || "未知错误"));
    if (Number(progress.failed) > 0) {
      parts.push("当前有效照片编码失败 " + Number(progress.failed) + " 张");
    }
    if (Number(progress.pending) > 0) {
      parts.push("等待编码或确认 " + Number(progress.pending) + " 张");
    }
    if (Number(progress.historical_failed) > 0) {
      parts.push("历史失效任务 " + Number(progress.historical_failed) + " 条");
    }
    var labels = {
      SOURCE_FILE_MISSING: "源文件缺失",
      INPUT_UNSTABLE: "源文件已变化，需重新扫描",
      RUNTIME_CAPABILITY_UNAVAILABLE: "模型运行时不可用",
      RUNTIME_RESOLUTION_MISMATCH: "编码器或向量规格异常",
    };
    Object.keys(progress.errors || {}).forEach(function (code) {
      parts.push((labels[code] || code) + " " + Number(progress.errors[code]) + " 项");
    });
    return parts.join("，");
  }
  function refreshEmbeddingAfterMutation() {
    // A status request already in flight may predate the mutation.
    embeddingStatusEpoch += 1;
    embeddingCandidateRefreshPending = true;
    var pending = embeddingStatusRequest || Promise.resolve();
    return pending.then(function () { return loadEmbeddingManagementStatus(true); });
  }
  function showCandidateActionError(provider, actionKey, failure) {
    var area = document.getElementById("candidate-task-" + encodeURIComponent(provider.provider_id));
    if (area && area._candidateKey === actionKey && area._candidateError) {
      area._candidateError.textContent = describe(failure);
    }
  }
  function renderCandidateTaskArea(provider, task, targetArea) {
    var area = targetArea || document.getElementById("candidate-task-" + encodeURIComponent(provider.provider_id));
    if (!area) return;
    var activeTask = task && ["RUNNING", "PAUSE_REQUESTED", "PAUSED", "INTERRUPTED", "FAILED"].indexOf(task.status) >= 0;
    var ownTask = task && task.provider_id === provider.provider_id;
    var actionKey = [ownTask ? task.task_id : "", ownTask ? task.status : "", Boolean(activeTask), provider.installed, provider.index_state].join("|");
    if (area._candidateKey === actionKey) {
      area._candidateMessage.textContent = ownTask ? candidateBuildResultText(task) + "，已确认向量 " + Number(task.confirmed_entries || 0) : "";
      return;
    }
    area.replaceChildren();
    area._candidateKey = actionKey;
    var message = document.createElement("p");
    message.className = "hint";
    if (ownTask) message.textContent = candidateBuildResultText(task) + "，已确认向量 " + Number(task.confirmed_entries || 0);
    area._candidateMessage = message;
    area.appendChild(message);
    var errorMessage = document.createElement("p");
    errorMessage.className = "hint";
    area._candidateError = errorMessage;
    area.appendChild(errorMessage);
    if (!provider.installed || provider.index_state === "ORPHAN_TABLE") return;
    var button = document.createElement("button");
    button.type = "button";
    if (ownTask && (task.status === "RUNNING" || task.status === "PAUSE_REQUESTED")) {
      button.textContent = task.status === "RUNNING" ? "暂停" : "正在暂停…";
      button.disabled = task.status === "PAUSE_REQUESTED";
      button.addEventListener("click", function () {
        request("/embedding-management/tasks/" + encodeURIComponent(task.task_id) + "/pause", {method:"POST"})
          .then(refreshEmbeddingAfterMutation).catch(function (failure) { showCandidateActionError(provider, actionKey, failure); });
      });
    } else if (ownTask && ["PAUSED", "INTERRUPTED", "FAILED"].indexOf(task.status) >= 0) {
      button.textContent = "继续建库";
      button.addEventListener("click", function () {
        request("/embedding-management/tasks/" + encodeURIComponent(task.task_id) + "/resume", {method:"POST"})
          .then(refreshEmbeddingAfterMutation).catch(function (failure) { showCandidateActionError(provider, actionKey, failure); });
      });
    } else if (!activeTask) {
      button.textContent = "开始建库";
      button.addEventListener("click", function () {
        if (!window.confirm("新模型建库将临时独占模型资源；语义搜索可能等待或返回繁忙。确认开始？")) return;
        var requestId = window.crypto && window.crypto.randomUUID ? window.crypto.randomUUID() : String(Date.now()) + "-" + Math.random().toString(16).slice(2);
        request("/embedding-management/providers/" + encodeURIComponent(provider.provider_id) + "/candidate-build", {
          method:"POST", body:{request_id:requestId,exclusive_model_use_confirmed:true},
        }).then(refreshEmbeddingAfterMutation).catch(function (failure) { showCandidateActionError(provider, actionKey, failure); });
      });
    } else return;
    area.appendChild(button);
  }
  function pollEmbeddingTaskProgress() {
    embeddingTaskPollTimer = null;
    if (state.currentView !== "sources" || document.hidden || embeddingTaskPollRequest) return;
    var statusEpoch = embeddingStatusEpoch;
    embeddingTaskPollRequest = request("/embedding-management/task-progress")
      .then(function (result) {
        if (statusEpoch !== embeddingStatusEpoch) return;
        var task = (result.body || {}).candidate_task;
        var changed = observeEmbeddingTask(task);
        var body = state.embeddingManagementStatus || {};
        (body.providers || []).forEach(function (provider) { renderCandidateTaskArea(provider, task); });
        body.candidate_task = task || null;
        if (changed || embeddingCandidateRefreshPending) {
          embeddingCandidateRefreshPending = true;
          Array.prototype.forEach.call(document.querySelectorAll(".embedding-switch-action"), function (button) { button.disabled = true; });
          var pendingStatus = embeddingStatusRequest || Promise.resolve();
          pendingStatus.finally(function () { return loadEmbeddingManagementStatus(true); });
        }
        if (task && ["RUNNING", "PAUSE_REQUESTED"].indexOf(task.status) >= 0) scheduleEmbeddingTaskPoll();
      })
      .catch(function () { scheduleEmbeddingTaskPoll(); })
      .finally(function () {
        embeddingTaskPollRequest = null;
        var task = state.embeddingManagementStatus && state.embeddingManagementStatus.candidate_task;
        if (embeddingCandidateRefreshPending || (task && ["RUNNING", "PAUSE_REQUESTED"].indexOf(task.status) >= 0)) {
          scheduleEmbeddingTaskPoll();
        }
      });
  }
  document.addEventListener("visibilitychange", function () {
    if (document.hidden) stopEmbeddingTaskPoll();
    else if (state.currentView === "sources") {
      loadEmbeddingManagementStatus();
      if (state.refreshRunning) {
        if (state.refreshTimer !== null) clearTimeout(state.refreshTimer);
        state.refreshTimer = null;
        if (state.refreshPollInFlight) state.refreshPollImmediate = true;
        else pollRefresh();
      }
    }
  });
  function loadEmbeddingManagementStatus(candidateRefresh) {
    if (embeddingStatusRequest) return embeddingStatusRequest;
    var activeEl = document.getElementById("active-search-model");
    var listEl = document.getElementById("embedding-provider-list");
    var otherListEl = document.getElementById("embedding-provider-other-list");
    if (!activeEl || !listEl) return Promise.resolve();
    embeddingStatusEpoch += 1;
    embeddingStatusRequest = request("/embedding-management/status")
      .then(function (result) {
        var body = result.body || {};
        if (candidateRefresh === true) embeddingCandidateRefreshPending = false;
        state.embeddingManagementStatus = body;
        updateFirstUseGuide();
        observeEmbeddingTask(body.candidate_task || null);
        var active = body.active_profile;
        var activeProvider = (body.providers || []).find(function (provider) {
          return active && provider.processor_id === active.processor_id &&
            provider.space_id === active.space_id && provider.generation &&
            provider.generation.generation_id === active.generation_id;
        });
        function indexedCount(generation) {
          if (!generation) return "0";
          return Number.isSafeInteger(generation.confirmed) && generation.confirmed >= 0 ? String(generation.confirmed) : "未知";
        }
        if (candidateRefresh !== true) {
        activeEl.textContent = active
          ? "当前搜索模型：" + String(activeProvider ? activeProvider.display_name : active.provider_id)
          : "当前没有活动搜索模型";
        if (active && activeProvider) {
          var indexLabels = {CHECK_REQUIRED: "待检查", PARTIAL: "部分完成或待修复", NO_GENERATION: "未建索引", ORPHAN_TABLE: "旧索引残留"};
          activeEl.textContent += "；索引状态：" + (indexLabels[activeProvider.index_state] || "未知") +
            "；已建立索引的数量：" + indexedCount(activeProvider.generation);
        }
        }
        function renderProviders(target, providers) {
          target.replaceChildren();
          providers.forEach(function (provider) {
          var card = document.createElement("article");
          card.className = "embedding-provider-card";
          var title = document.createElement("p");
          var strong = document.createElement("strong");
          strong.textContent = String(provider.display_name || provider.provider_id);
          title.appendChild(strong);
          if (provider.provider_id === "qwen3-vl-embedding-2b-1024d-exif-v2") {
            var trial = document.createElement("span");
            trial.className = "hint embedding-trial-label";
            trial.textContent = "（试用配置）";
            title.appendChild(trial);
          }
          var state = document.createElement("p");
          var indexStatus = {ORPHAN_TABLE:"发现旧索引残留，需要处理", NO_GENERATION:"未建索引",
            PARTIAL:"索引部分完成或待修复", CHECK_REQUIRED:"索引待检查"};
          state.textContent = (provider.installed ? "模型文件已准备" : "模型未安装或不可用") +
            (provider.is_active ? " · 当前已启用" : " · 未启用") +
            " · " + (indexStatus[provider.index_state] || "索引状态未知");
          var detail = document.createElement("p");
          detail.className = "hint";
          var generation = provider.generation;
          detail.textContent = "已建立索引的数量：" + indexedCount(generation) +
            "；图库覆盖：待检查；切换资格：未核验";
          var checked = embeddingChecks[provider.provider_id];
          if (checked && !embeddingCheckIsCurrent(checked, provider)) {
            clearEmbeddingChecks(provider.provider_id);
            checked = checked.state === "checking" ? embeddingChecks[provider.provider_id] : null;
          }
          if (checked && checked.state !== "idle" && checked.state !== "checking") {
            detail.textContent = "已建立索引的数量：" + indexedCount(generation) +
              (checked.body ? embeddingCoverageText(checked.body.coverage) : "；图库覆盖：待检查");
          }
          var checkStatus = document.createElement("p");
          checkStatus.className = "hint embedding-check-status";
          checkStatus.setAttribute("role", "status");
          checkStatus.setAttribute("aria-live", "polite");
          checkStatus.textContent = checked && checked.state === "passed" && provider.is_active
            ? "最近一次检查通过；当前模型正在使用" + embeddingCoverageText(checked.body && checked.body.coverage) + "。"
            : embeddingCheckMessage(checked);
          var technical = document.createElement("details");
          var technicalSummary = document.createElement("summary");
          technicalSummary.textContent = "索引校验详情";
          technical.append(technicalSummary, detail);
          card.append(title, state, checkStatus, technical);
          var task = body.candidate_task;
          var taskArea = document.createElement("div");
          taskArea.id = "candidate-task-" + encodeURIComponent(provider.provider_id);
          card.appendChild(taskArea);
          if (provider.installed && provider.index_state !== "ORPHAN_TABLE") {
            var check = document.createElement("button");
            check.type = "button";
            check.textContent = checked && checked.state === "checking" ? "检查中…" :
              (checked && checked.state !== "idle" ? "重新检查索引" : "检查索引");
            check.disabled = Boolean(checked && checked.state === "checking");
            check.addEventListener("click", function () {
              var current = embeddingChecks[provider.provider_id];
              if (current && current.state === "checking") return;
              var requestId = ++embeddingCheckSequence;
              var snapshot = embeddingProviderSnapshot(provider);
              embeddingChecks[provider.provider_id] = {id: requestId, state: "checking", snapshot: snapshot};
              check.disabled = true;
              check.textContent = "检查中…";
              checkStatus.textContent = embeddingCheckMessage(embeddingChecks[provider.provider_id]);
              request("/embedding-management/providers/" + encodeURIComponent(provider.provider_id) + "/check", {method:"POST"})
                .then(function (result) {
                  var currentCheck = embeddingChecks[provider.provider_id];
                  if (!currentCheck || currentCheck.id !== requestId ||
                      !sameEmbeddingSnapshot(currentCheck.snapshot, snapshot)) return;
                  if (currentCheck.obsolete) {
                    delete embeddingChecks[provider.provider_id];
                    return loadEmbeddingManagementStatus();
                  }
                  var response = result.body || {};
                  var required = response.coverage && Number(response.coverage.required);
                  var eligible = response.status === "ok" && response.switch_eligible === true &&
                    response.provider_id === snapshot.provider_id &&
                    response.generation_id === snapshot.generation_id &&
                    Boolean(snapshot.profile_id) && response.profile_id === snapshot.profile_id &&
                    isFinite(required) && required > 0;
                  embeddingChecks[provider.provider_id] = {
                    id: requestId, state: eligible ? "passed" : "blocked", snapshot: snapshot, body: response,
                  };
                  return loadEmbeddingManagementStatus();
                })
                .catch(function (failure) {
                  var currentCheck = embeddingChecks[provider.provider_id];
                  if (!currentCheck || currentCheck.id !== requestId) return;
                  if (currentCheck.obsolete) {
                    delete embeddingChecks[provider.provider_id];
                    return loadEmbeddingManagementStatus();
                  }
                  embeddingChecks[provider.provider_id] = {
                    id: requestId, state: "error", snapshot: snapshot,
                    message: "[" + safeEmbeddingCode(failure && failure.code || "NETWORK_ERROR") + "] 请求失败，请重试",
                  };
                  checkStatus.textContent = embeddingCheckMessage(embeddingChecks[provider.provider_id]);
                  check.disabled = false;
                  check.textContent = "重新检查索引";
                  return loadEmbeddingManagementStatus();
                });
            });
            card.appendChild(check);
            if (checked && checked.state === "passed" && !provider.is_active) {
              var arrange = document.createElement("button");
              arrange.type = "button";
              arrange.className = "embedding-switch-action";
              arrange.textContent = "安排切换";
              arrange.addEventListener("click", function () {
                var offlineWarning = embeddingOfflineWarning(checked.body && checked.body.coverage);
                var message = "切换将在正常退出并重新打开应用时执行。" +
                  (offlineWarning ? "\n\n注意：" + offlineWarning.slice(2) + "。" : "") + "\n\n确认安排？";
                if (!window.confirm(message)) return;
                var requestId = window.crypto && window.crypto.randomUUID ? window.crypto.randomUUID() : String(Date.now()) + "-" + Math.random().toString(16).slice(2);
                request("/embedding-management/providers/" + encodeURIComponent(provider.provider_id) + "/switch", {
                  method:"POST", body:{profile_id:provider.profile_id,request_id:requestId,confirmed:true},
                }).then(loadEmbeddingManagementStatus).catch(function (failure) { activeEl.textContent = describe(failure); });
              });
              card.appendChild(arrange);
            }
          }
          if (!provider.installed || provider.index_state === "ORPHAN_TABLE") {
            var disabled = document.createElement("button");
            disabled.type = "button";
            disabled.textContent = provider.index_state === "ORPHAN_TABLE" ? "安排隔离旧索引" : "模型未安装";
            if (provider.index_state === "ORPHAN_TABLE") {
              disabled.addEventListener("click", function () {
                if (!window.confirm("将先在 vectors 同一文件系统内复制并校验旧索引，再隔离原表。空间不足或校验失败时原表会保留。确认安排？")) return;
                var requestId = window.crypto && window.crypto.randomUUID ? window.crypto.randomUUID() : String(Date.now()) + "-" + Math.random().toString(16).slice(2);
                request("/embedding-management/providers/" + encodeURIComponent(provider.provider_id) + "/isolate-orphan", {
                  method:"POST", body:{request_id:requestId,confirmed:true},
                }).then(loadEmbeddingManagementStatus).catch(function (failure) { activeEl.textContent = describe(failure); });
              });
            } else {
              disabled.disabled = true;
            }
            card.appendChild(disabled);
          }
          target.appendChild(card);
          renderCandidateTaskArea(provider, task, taskArea);
          });
        }
        var providers = body.providers || [];
        var easyToFindQwen = ["qwen3-vl-embedding-2b-exif-v2", "qwen3-vl-embedding-2b-1024d-exif-v2"];
        renderProviders(listEl, providers.filter(function (item) {
          return !/EXIF v2/i.test(String(item.display_name || "")) || easyToFindQwen.indexOf(item.provider_id) >= 0;
        }));
        if (otherListEl) renderProviders(otherListEl, providers.filter(function (item) {
          return /EXIF v2/i.test(String(item.display_name || "")) && easyToFindQwen.indexOf(item.provider_id) < 0;
        }));
        var transition = body.offline_transition || {};
        var pendingTransition = transition.pending;
        if (pendingTransition) {
          if (candidateRefresh !== true) activeEl.textContent += "；已安排停机操作：" + String(pendingTransition.kind || "未知") + "（退出并重新打开应用后执行）";
          var cancel = document.createElement("button");
          cancel.type = "button";
          cancel.textContent = "取消待执行操作";
          cancel.addEventListener("click", function () {
            request("/embedding-management/offline-transition", {method:"DELETE"})
              .then(loadEmbeddingManagementStatus).catch(function (failure) { activeEl.textContent = describe(failure); });
          });
          listEl.appendChild(cancel);
        } else if (candidateRefresh !== true && transition.last_result && transition.last_result.status) {
          activeEl.textContent += "；最近停机操作：" + String(transition.last_result.status);
        }
        var task = body.candidate_task;
        if (task && ["RUNNING", "PAUSE_REQUESTED"].indexOf(task.status) >= 0) {
          scheduleEmbeddingTaskPoll();
        } else if (task) {
          stopEmbeddingTaskPoll();
        } else stopEmbeddingTaskPoll();
      })
      .catch(function (failure) {
        if (candidateRefresh !== true) {
          activeEl.textContent = "读取模型状态失败：" + describe(failure);
          var firstUseStatus = document.getElementById("first-use-model-status");
          if (firstUseStatus) firstUseStatus.textContent = "模型状态读取失败：" + describe(failure) + "；请重新打开图库管理重试。";
        } else {
          embeddingCandidateRefreshPending = true;
          (state.embeddingManagementStatus && state.embeddingManagementStatus.providers || []).forEach(function (provider) {
            var area = document.getElementById("candidate-task-" + encodeURIComponent(provider.provider_id));
            if (area && area._candidateMessage) area._candidateMessage.textContent += "；模型状态更新失败，正在重试";
          });
          scheduleEmbeddingTaskPoll();
        }
      })
      .finally(function () { embeddingStatusRequest = null; });
    return embeddingStatusRequest;
  }

  function renderMemorySection() {
    var memory = state.memories;
    var section = memory.section === "month" ? "month" : "day";
    var month = section === "month";
    var items = memory.cards && memory.cards[section] ? memory.cards[section] : [];
    els.memoriesSectionDay.setAttribute("aria-pressed", month ? "false" : "true");
    els.memoriesSectionMonth.setAttribute("aria-pressed", month ? "true" : "false");
    els.memoriesSectionDescription.textContent = month
      ? "回看过去同一个月拍摄的照片，按年份浏览。"
      : "回看过去同一天拍摄的照片，按年份浏览。";
    els.memoriesList.setAttribute("aria-label", month ? "那年这个月回忆卡片" : "往年今日回忆卡片");
    els.memoriesBack.href = "/?view=memories&section=" + section;
    if (memory.renderedSection !== section || memory.renderedRevision !== memory.revision) {
      els.memoriesList.replaceChildren();
      memory.renderedSection = section;
      memory.renderedRevision = memory.revision;
    }
    var rendered = new Set(Array.prototype.map.call(els.memoriesList.children, function (node) {
      return node.dataset.memoryKey || "";
    }));
    items.forEach(function (item) {
      var key = item.memory_type + "-" + item.year;
      if (!rendered.has(key)) {
        els.memoriesList.appendChild(window.PhotoMemoriesUI.card(item, openMemoryPreview, memoryCardViewAll, memoryCardSave));
        rendered.add(key);
      }
    });
    var count = items.length;
    els.memoriesRetry.hidden = memory.status !== "ERROR";
    if (memory.actionMessage && memory.status !== "ERROR") return;
    els.memoriesStatus.textContent = memory.status === "ERROR"
      ? "加载失败，请重试。" : memory.loading ? "正在加载回忆…"
      : memory.hasMore ? (count ? "已找到 " + count + " 组，" : "") + "正在查找更早年份…"
      : count ? "已找到 " + count + " 组回忆。" : "没有符合条件的回忆。";
  }

  function renderMemoryCards(body, append) {
    var memory = state.memories, section = memory.section;
    var revision = [body.today, body.catalog_filter_revision, body.favorites_revision, body.taken_time_rules_version].join(":");
    // Revalidate page one before resuming a section. The server binds cursors
    // to the same date, revisions and category. Never rewind a completed list.
    if (!memory.pages || memory.pages.revision !== revision) {
      memory.pages = {revision:revision};
    }
    var page = memory.pages[section];
    if (append && (!page || memory.revision !== revision)) {
      throw Object.assign(new Error("回忆已变化"), {status:409});
    }
    if (!page || append) {
      if (!page) page = memory.pages[section] = {items:[], cursors:new Set()};
      if (body.next_cursor && page.cursors.has(body.next_cursor)) throw new Error("回忆分页未前进");
      if (body.next_cursor) page.cursors.add(body.next_cursor);
      var existing = new Set(page.items.map(function (item) { return item.year; }));
      ((body.cards || {})[section] || []).forEach(function (item) {
        if (!existing.has(item.year)) page.items.push(item);
        existing.add(item.year);
      });
      page.cursor = body.next_cursor || null;
    }
    memory.cards = {day:[], month:[]};
    memory.cards[section] = page.items;
    memory.revision = revision;
    memory.today = body.today || null;
    memory.cursor = page.cursor;
    memory.hasMore = Boolean(page.cursor);
    memory.status = memory.hasMore ? "MORE" : "COMPLETE";
    renderMemorySection();
  }

  function loadMemoryCards(append) {
    var memory = state.memories;
    if (memory.loading || (append && !memory.cursor)) return Promise.resolve();
    var controller = new AbortController();
    memory.cardController = controller;
    var version = ++memory.requestVersion;
    var retryWithoutCursor = false;
    memory.loading = true;
    els.memoriesRetry.hidden = true;
    if (!append) {
      memory.status = "LOADING";
      memory.actionMessage = false;
      renderMemorySection();
    }
    var query = "?memory_type=" + encodeURIComponent(memory.section);
    if (append) query += "&cursor=" + encodeURIComponent(memory.cursor);
    function current() {
      return !controller.signal.aborted && version === memory.requestVersion && state.currentView === "memories" && !memory.previewTarget;
    }
    return request("/memories/cards" + query, {signal:controller.signal}).then(function (result) {
      if (!current()) return;
      memory.loading = false;
      memory.retryAppend = false;
      renderMemoryCards(result.body, append);
    }).catch(function (failure) {
      if (!current()) return;
      memory.loading = false;
      memory.retryAppend = Boolean(append);
      if (!append || failure.status === 409) {
        if (failure.status === 409) memory.pages = null;
        memory.cards = null;
        memory.cursor = null;
        memory.hasMore = false;
        memory.revision = null;
        memory.today = null;
        memory.renderedSection = null;
        memory.retryAppend = false;
        retryWithoutCursor = append && !memory.restarted;
        memory.restarted = true;
      }
      memory.status = retryWithoutCursor ? "LOADING" : "ERROR";
      memory.error = failure.message || "请刷新重试";
      renderMemorySection();
    }).finally(function () {
      if (!current()) return;
      memory.loading = false;
      memory.cardController = null;
      if (retryWithoutCursor) return loadMemoryCards(false);
      if (memory.status === "MORE" && memory.activeMode === "cards") {
        // Yield to painting and foreground interactions, including on empty pages.
        memory.nextTimer = setTimeout(function () {
          memory.nextTimer = null;
          if (current()) loadMemoryCards(true);
        }, 80);
      }
    });
  }

  function renderMemoryPreview(body) {
    if (body.status !== "READY") return;
    state.memories.preview = body;
    state.memories.previewTarget = {memory_type:body.memory_type, year:body.year};
    els.memoriesCards.hidden = true;
    document.getElementById("memories-mode-controls").hidden = true;
    document.getElementById("memories-timeline").hidden = true;
    els.memoriesSwitcher.hidden = true;
    els.memoriesSectionDescription.hidden = true;
    els.memoriesPreview.hidden = false;
    els.memoriesBack.hidden = false;
    els.memoriesPreviewTitle.textContent = body.title + " · 精选 " + body.selected_count + " 张" + (body.estimated_count ? " · 推定时间 " + body.estimated_count + " 张" : "");
    els.memoriesStatus.textContent = "";
    els.memoriesViewAll.hidden = false;
    els.memoriesSave.textContent = "保存精选 " + body.assets.length + " 张";
    els.memoriesSave.hidden = false;
    els.memoriesAssets.replaceChildren();
    body.assets.forEach(function (asset) {
      els.memoriesAssets.appendChild(window.PhotoMemoriesUI.tile(asset, function (item) { openMemoryAsset(item); }));
    });
    var returnAnchor = state.memories.returnAnchor;
    state.memories.returnAnchor = null;
    if (returnAnchor && returnAnchor.memoryType === body.memory_type && Number(returnAnchor.year) === Number(body.year)) window.requestAnimationFrame(function () {
      if (state.currentView !== "memories" || state.memories.preview !== body) return;
      var card = Array.prototype.find.call(els.memoriesAssets.children, function (item) { return item.dataset.assetId === String(returnAnchor.assetId); });
      if (card && card.scrollIntoView) card.scrollIntoView({block:"center", inline:"nearest"});
    });
    if (window.PhotoFavorites) window.PhotoFavorites.mount(els.memoriesAssets, function () {
      if (state.memories.preview !== body || state.currentView !== "memories") return;
      var scrollY = window.scrollY || 0;
      var pending = loadMemoryPreview(body.memory_type, body.year, true), version = state.memories.previewRequestVersion;
      pending.then(function (ready) {
        if (ready && state.currentView === "memories" && state.memories.previewRequestVersion === version && state.memories.preview === ready)
          window.scrollTo(0, scrollY);
      });
    });
  }

  function memoryCardPreview(card, button, action) {
    var memory = state.memories, revision = memory.revision, routeVersion = memory.previewRequestVersion;
    var key = card.memory_type + "-" + card.year;
    function current() {
      return memory.actionController === controller && state.currentView === "memories" && !memory.previewTarget && memory.section === card.memory_type && memory.previewRequestVersion === routeVersion && memory.revision === revision && Array.prototype.some.call(els.memoriesList.children, function (item) {
          return item.dataset.memoryKey === key;
        });
    }
    button.disabled = true;
    if (memory.actionController) memory.actionController.abort();
    var controller = new AbortController();
    memory.actionController = controller;
    memory.actionMessage = true;
    els.memoriesStatus.textContent = "正在寻找回忆…";
    return request("/memories/preview?memory_type=" + encodeURIComponent(card.memory_type) + "&year=" + encodeURIComponent(card.year), {signal:controller.signal}).then(function (result) {
      if (current() && result.body && result.body.status === "READY") return action(result.body, current);
    }).catch(function (failure) {
      if (current()) els.memoriesStatus.textContent = "回忆读取失败：" + (failure.message || "请重试");
    }).finally(function () {
      if (memory.actionController === controller) {
        var currentAction = current();
        memory.actionController = null;
        if (currentAction && els.memoriesStatus.textContent === "正在寻找回忆…") {
          memory.actionMessage = false;
          renderMemorySection();
        }
      }
      button.disabled = false;
    });
  }

  function navigateMemoryRange(preview) {
    var target = new URL("/", window.location.origin);
    target.searchParams.set("view", "memories-all");
    target.searchParams.set("capture_from", preview.all_range.capture_from);
    target.searchParams.set("capture_to_exclusive", preview.all_range.capture_to_exclusive);
    if (preview.effective_time_ready) target.searchParams.set("effective_time", "1");
    target.searchParams.set("memory_title", preview.title);
    window.location.assign(target.pathname + target.search);
  }

  function saveMemoryCollection(preview, current) {
    if (!preview || !preview.assets.length || !window.AIPhotoInfo) return Promise.resolve();
    return window.AIPhotoInfo.actionDialog({kind:"text", title:"保存精选为普通合集", message:"只会保存当前精选的 " + preview.assets.length + " 张照片。", label:"合集名称", value:preview.title})
      .then(function (name) {
        if (!name || !current()) return;
        return request("/photo-collections", {method:"POST", body:{name:name, create_request_id:window.crypto.randomUUID(),
          require_present:true, asset_ids:preview.assets.map(function (asset) { return Number(asset.asset_id); })}})
          .then(function () { if (current()) els.memoriesStatus.textContent = "已将精选 " + preview.assets.length + " 张保存为普通照片合集。"; });
      }).catch(function (failure) { if (current()) els.memoriesStatus.textContent = "保存失败，未创建不完整合集：" + (failure.message || "请重试"); });
  }

  function memoryCardViewAll(card, button) {
    memoryCardPreview(card, button, function (preview) { navigateMemoryRange(preview); });
  }
  function memoryCardSave(card, button) {
    memoryCardPreview(card, button, saveMemoryCollection);
  }

  function openMemoryPreview(card) {
    cancelMemoryRequests();
    // Any in-flight list response belongs to the route being left. Invalidate
    // it so Back can always request a fresh server state before reusing cards.
    state.memories.requestVersion += 1;
    state.memories.loading = false;
    state.memories.section = card.memory_type === "month" ? "month" : "day";
    state.memories.scrollY = Math.max(0, Number(window.scrollY || window.pageYOffset) || 0);
    var url = new URL(window.location.href);
    url.searchParams.set("view", "memories"); url.searchParams.set("section", state.memories.section); url.searchParams.set("type", card.memory_type);
    url.searchParams.set("year", String(card.year));
    window.history.pushState({ memoryPreview: true }, "", url.pathname + url.search);
    loadMemoryPreview(card.memory_type, Number(card.year));
  }

  function setMemorySection(section) {
    if (section !== "day" && section !== "month" && section !== "events") return;
    var memory = state.memories;
    if (memory.section === section && !memory.preview) return;
    cancelMemoryRequests();
    memory.requestVersion += 1;
    memory.previewRequestVersion += 1;
    memory.loading = false;
    memory.cards = null; memory.cursor = null; memory.hasMore = false; memory.revision = null;
    memory.section = section;
    memory.preview = null;
    memory.previewTarget = null;
    var url = new URL(window.location.href);
    url.searchParams.set("view", "memories");
    url.searchParams.set("section", section);
    url.searchParams.delete("type");
    url.searchParams.delete("year");
    url.searchParams.delete("event");
    url.searchParams.delete("ignored");
    url.searchParams.delete("ignored_event");
    url.searchParams.delete("suppressed_event");
    window.history.pushState({memorySection: section}, "", url.pathname + url.search);
    loadMemoriesRoute();
  }

  function loadMemoryPreview(memoryType, year) {
    var memory = state.memories;
    if (memory.previewController) memory.previewController.abort();
    var controller = new AbortController();
    memory.previewController = controller;
    var version = ++memory.previewRequestVersion;
    var monthLabel = String(new Date().getMonth() + 1) + "月";
    var targetLabel = String(year) + (memoryType === "month" ? "年" + monthLabel : "年往年今日");
    memory.preview = null;
    memory.previewTarget = {memory_type:memoryType, year:year};
    els.memoriesCards.hidden = true;
    document.getElementById("memories-mode-controls").hidden = true;
    document.getElementById("memories-timeline").hidden = true;
    els.memoriesSwitcher.hidden = true;
    els.memoriesSectionDescription.hidden = true;
    els.memoriesPreview.hidden = false;
    els.memoriesBack.hidden = false;
    els.memoriesBack.href = "/?view=memories&section=" + (memoryType === "month" ? "month" : "day");
    els.memoriesPreviewTitle.textContent = targetLabel + " · 正在加载精选…";
    els.memoriesAssets.replaceChildren();
    els.memoriesViewAll.hidden = true;
    els.memoriesSave.hidden = true;
    els.memoriesStatus.textContent = "正在读取这组回忆的精选照片…";
    els.memoriesRetry.hidden = true;
    return request("/memories/preview?memory_type=" + encodeURIComponent(memoryType) + "&year=" + encodeURIComponent(year), {signal:controller.signal})
      .then(function (result) {
        if (version !== state.memories.previewRequestVersion || state.currentView !== "memories") return;
        if (result.body.status === "READY") { renderMemoryPreview(result.body); return result.body; }
        else throw new Error("精选读取失败，请重试");
      }).catch(function (failure) {
        if (version !== state.memories.previewRequestVersion || state.currentView !== "memories") return;
        els.memoriesPreviewTitle.textContent = targetLabel + " · 精选读取失败";
        els.memoriesStatus.textContent = "读取精选失败：" + (failure.message || "请刷新重试");
        els.memoriesRetry.hidden = false;
      });
  }

  function memoryModePreference() {
    try { return localStorage.getItem("memories.mode.v1") === "timeline" ? "timeline" : "cards"; }
    catch (_) { return "cards"; }
  }

  function setMemoryMode(mode) {
    mode = mode === "timeline" ? "timeline" : "cards";
    if (state.memories.activeMode === mode) return;
    try { localStorage.setItem("memories.mode.v1", mode); } catch (_) {}
    var url = new URL(window.location.href);
    if (!url.searchParams.has("mode")) {
      var previous = new URL(window.location.href); previous.searchParams.set("mode", state.memories.activeMode || "cards");
      window.history.replaceState(window.history.state, "", previous.pathname + previous.search);
    }
    url.searchParams.set("mode", mode);
    window.history.pushState({memoryMode: mode}, "", url.pathname + url.search);
    loadMemoriesRoute();
  }

  function mountMemoryTimeline(section) {
    var memory = state.memories, host = document.getElementById("memories-timeline");
    if (memory.timelineMount) memory.timelineMount.dispose();
    memory.timelineMount = null;
    if (!window.PhotoTimeline) { els.memoriesStatus.textContent = "时间轴暂不可用，请刷新重试。"; return; }
    var owner = window.PhotoTimeline.mount({host:host, simple:true, dateNavigation:true, timeBasis:"capture", groupBy:"day",
      scope:{kind:"all"}, adapter:{
        fetchPage:function (params, signal) {
          var query = new URLSearchParams(params); query.set("memory_type", section);
          var reverse = query.has("before_cursor") || query.has("before_anchor");
          function read() {
            return request("/timeline/assets?" + query.toString(), {signal:signal}).then(function (result) {
              var body = result.body, next = reverse ? body.previous_cursor : body.next_cursor;
              if (!(body.assets || []).length && next) {
                query.delete("anchor"); query.delete("before_anchor");
                query.set(reverse ? "before_cursor" : "cursor", next);
                return read();
              }
              return body;
            });
          }
          return read().catch(function (error) {
            if (error && error.status === 409) error.code = "CATALOG_FILTER_REVISION_STALE";
            throw error;
          });
        },
        renderAsset:timelineRenderAsset,
        onPage:function (body) { els.memoriesStatus.textContent = (body.assets || []).length && !body.next_cursor ? "已浏览全部回忆。" : ""; },
        onOpen:function (item) {
          if (!window.AIPhotoInfo) return;
          var navigation = owner.viewerNavigation(item);
          var viewer = window.AIPhotoInfo.open(String(item.asset_id), {
            mediaType:item.media_type, title:"查看回忆照片", alt:"照片 #" + item.asset_id, navigation:navigation,
            returnFocus:function (id) { return owner.viewerFocusTarget(id); },
            onFavoriteChanged:function (_id, result) { if (window.PhotoFavorites) window.PhotoFavorites.applyChange(host, result); },
            onClose:function () {
              var last = navigation && navigation.current(), valid = navigation && navigation.valid();
              if (navigation) navigation.dispose();
              if (valid && last && memory.timelineMount === owner) {
                var restored = owner.restoreViewerAsset(last.asset_id, last.anchor);
                if (window.PhotoTimeline.recheckReturn) window.PhotoTimeline.recheckReturn(owner, last.asset_id, restored, function () {
                  return memory.timelineMount === owner && state.currentView === "memories" &&
                    !(document.querySelector && document.querySelector("dialog.photo-viewer-dialog[open]"));
                });
              }
            }
          });
          if (navigation) navigation.bind(viewer);
        }
      }});
    memory.timelineMount = owner;
  }

  function loadMemoriesRoute() {
    cancelMemoryRequests();
    state.memories.requestVersion += 1;
    state.memories.previewRequestVersion += 1;
    state.memories.loading = false;
    var params = new URLSearchParams(String(location.search || ""));
    var type = params.get("type"), year = Number(params.get("year"));
    var validPreview = (type === "day" || type === "month") && Number.isInteger(year);
    var section = params.get("section") || (validPreview ? type : "day");
    if (section === "events") {
      state.memories.section = "events"; state.memories.loadedSection = "events";
      els.memoriesSwitcher.hidden = false; els.memoriesCards.hidden = true; els.memoriesPreview.hidden = true;
      els.memoriesBack.hidden = true; els.memoriesRetry.hidden = true; els.memoriesStatus.hidden = true;
      document.getElementById("memories-mode-controls").hidden = true;
      document.getElementById("memories-timeline").hidden = true;
      if (state.memories.timelineMount) state.memories.timelineMount.dispose(); state.memories.timelineMount = null;
      els.memoriesSectionDay.setAttribute("aria-pressed", "false");
      els.memoriesSectionMonth.setAttribute("aria-pressed", "false");
      document.getElementById("memories-section-events").setAttribute("aria-pressed", "true");
      if (window.PhotoEventsUI) window.PhotoEventsUI.enter(request, function () {
        return state.currentView === "memories" && state.memories.section === "events";
      }, params.get("event"), loadedViewerNavigation);
      return;
    }
    document.getElementById("photo-events-panel").hidden = true;
    document.getElementById("memories-section-events").setAttribute("aria-pressed", "false");
    els.memoriesStatus.hidden = false;
    section = section === "month" ? "month" : "day";
    if (state.memories.loadedSection && state.memories.loadedSection !== section) {
      state.memories.requestVersion += 1; state.memories.loading = false;
      state.memories.cards = null; state.memories.cursor = null; state.memories.hasMore = false;
      state.memories.revision = null;
    }
    state.memories.loadedSection = section;
    state.memories.section = section;
    els.memoriesBack.href = "/?view=memories&section=" + state.memories.section;
    els.memoriesSwitcher.hidden = Boolean(validPreview);
    els.memoriesSectionDescription.hidden = true;
    els.memoriesCards.hidden = Boolean(validPreview);
    els.memoriesPreview.hidden = !validPreview;
    els.memoriesBack.hidden = !validPreview;
    var mode = params.get("mode");
    if (mode !== "cards" && mode !== "timeline") mode = memoryModePreference();
    state.memories.activeMode = mode;
    var modeControls = document.getElementById("memories-mode-controls");
    var timelineHost = document.getElementById("memories-timeline");
    modeControls.hidden = Boolean(validPreview);
    timelineHost.hidden = Boolean(validPreview) || mode !== "timeline";
    document.getElementById("memories-mode-cards").setAttribute("aria-pressed", String(mode === "cards"));
    document.getElementById("memories-mode-timeline").setAttribute("aria-pressed", String(mode === "timeline"));
    if (validPreview || mode !== "timeline") {
      if (state.memories.timelineMount) state.memories.timelineMount.dispose();
      state.memories.timelineMount = null;
    }
    if (!validPreview && mode === "timeline") {
      state.memories.requestVersion += 1;
      state.memories.previewRequestVersion += 1;
      state.memories.loading = false; state.memories.preview = null; state.memories.previewTarget = null;
      els.memoriesCards.hidden = true; els.memoriesPreview.hidden = true; els.memoriesRetry.hidden = true;
      els.memoriesStatus.textContent = "";
      els.memoriesSectionDay.setAttribute("aria-pressed", String(state.memories.section === "day"));
      els.memoriesSectionMonth.setAttribute("aria-pressed", String(state.memories.section === "month"));
      mountMemoryTimeline(state.memories.section);
      return;
    }
    if (validPreview) {
      state.memories.requestVersion += 1;
      state.memories.loading = false;
      loadMemoryPreview(type, year);
    }
    else {
      if (memoryThemePanel) memoryThemePanel.start(request, "/memories/themes", function () {
        return state.currentView === "memories" && state.memories.section !== "events" && state.memories.activeMode === "cards" && !state.memories.previewTarget;
      }, loadedViewerNavigation);
      state.memories.previewRequestVersion += 1;
      state.memories.preview = null;
      state.memories.previewTarget = null;
      state.memories.restarted = false;
      if (!state.memories.loading) loadMemoryCards(false);
    }
  }

  function openMemoryAsset(asset) {
    if (!window.AIPhotoInfo) return;
    var memory = state.memories.preview, dirty = false, closed = false, lastId = String(asset.asset_id);
    var navigation = memory && memory.assets ? loadedViewerNavigation(function () { return memory.assets; },
      function () { return state.memories.preview === memory && state.currentView === "memories"; }) : null;
    function target(id) {
      return Array.prototype.find.call(els.memoriesAssets.children, function (card) {
        return card.dataset && card.dataset.assetId === String(id);
      });
    }
    function restore(id, moved) {
      var card = target(id), button = card && card.querySelector(".memory-asset__open");
      if (moved && card && card.scrollIntoView) card.scrollIntoView({block:"center", inline:"nearest"});
      if (button && button.focus) button.focus();
      return button;
    }
    function refreshAfterFavorite(id) {
      if (!memory || state.currentView !== "memories" || !state.memories.previewTarget ||
          state.memories.previewTarget.memory_type !== memory.memory_type || Number(state.memories.previewTarget.year) !== Number(memory.year)) return;
      var moved = String(id) !== String(asset.asset_id);
      var pending = loadMemoryPreview(memory.memory_type, memory.year, true), version = state.memories.previewRequestVersion;
      pending.then(function (ready) {
        if (ready && state.currentView === "memories" && state.memories.previewRequestVersion === version && state.memories.preview === ready)
          restore(id, moved);
      });
    }
    window.AIPhotoInfo.open(String(asset.asset_id), {mediaType:asset.media_type,
      navigation: navigation || undefined,
      onAssetChange: function (id, viewer) { if (navigation) navigation.changed(id, viewer); },
      title: "回忆照片", alt: "回忆照片",
      returnFocus: function (id) {
        if (state.currentView !== "memories" || state.memories.preview !== memory) return null;
        var card = target(id); return card && card.querySelector(".memory-asset__open");
      },
      onOpenFullDetails: function (id) { return window.AIPhotoInfo.navigateToDetails(id, "home"); },
      onFavoriteChanged: function (_id, result) {
        dirty = true;
        if (window.PhotoFavorites && window.PhotoFavorites.applyChange) window.PhotoFavorites.applyChange(els.memoriesAssets, result);
        if (closed) refreshAfterFavorite(lastId);
      },
      onClose: function (id) {
        closed = true; lastId = String(id);
        if (!memory || state.currentView !== "memories" || state.memories.preview !== memory) return;
        var moved = String(id) !== String(asset.asset_id);
        if (!dirty) { if (moved) restore(id, true); return; }
        refreshAfterFavorite(id);
      }
    });
  }

  function loadPhotoCollections(append) {
    state.photoCollectionKind = "ordinary";
    if (els.views && els.views.photoCollections) els.views.photoCollections.classList.remove("smart-collections-active");
    if (els.photoSmartCollectionsPanel) els.photoSmartCollectionsPanel.hidden = true;
    if (els.photoCollectionCreate) els.photoCollectionCreate.hidden = false;
    if (els.photoCollectionsList) els.photoCollectionsList.hidden = false;
    if (els.photoCollectionsMore) els.photoCollectionsMore.hidden = false;
    if (els.photoCollectionsTabOrdinary) els.photoCollectionsTabOrdinary.setAttribute("aria-pressed", "true");
    if (els.photoCollectionsTabSmart) els.photoCollectionsTabSmart.setAttribute("aria-pressed", "false");
    var version = ++state.photoCollections.requestVersion;
    var path = "/photo-collections?limit=20" + (append && state.photoCollections.cursor
      ? "&cursor=" + encodeURIComponent(state.photoCollections.cursor) : "");
    request(path).then(function (result) {
      if (version !== state.photoCollections.requestVersion) return;
      var body = result.body || {};
      state.photoCollections.cursor = body.next_cursor || null;
      state.photoCollections.hasMore = Boolean(body.has_more);
      state.photoCollections.revision = Number(body.photo_collections_revision);
      if (!append) els.photoCollectionsList.replaceChildren();
      (body.collections || []).forEach(function (item) {
        var row = element("li", "source-card collection-directory-card");
        if (item.cover_asset_id) {
          var cover = element("img", "collection-cover");
          cover.src = API + "/assets/" + encodeURIComponent(item.cover_asset_id) + "/thumbnail?verify_original=0";
          cover.alt = "";
          row.appendChild(cover);
        }
        var open = element("a", null, item.name + " · " + item.member_count + " 项");
        open.href = "/?view=photo-collection&id=" + encodeURIComponent(item.collection_id);
        if (window.AIPhotoInfo && window.AIPhotoInfo.wholeCard) window.AIPhotoInfo.wholeCard(row, open);
        row.appendChild(open);
        var actions = element("details", "collection-actions");
        actions.appendChild(element("summary", null, "更多操作"));
        var rename = element("button", null, "改名");
        rename.type = "button";
        rename.addEventListener("click", function () {
          window.AIPhotoInfo.actionDialog({kind:"text", title:"重命名照片合集", message:"请输入新名称。", label:"合集名称", value:item.name})
            .then(function (next) {
              if (next === null) return;
              return request("/photo-collections/" + encodeURIComponent(item.collection_id), {method:"PATCH", body:{
                instance_token:item.instance_token, expected_revision:item.revision, name:next
              }}).then(function () { loadPhotoCollections(false); });
            }).catch(function (failure) { showCollectionFailure(failure, els.photoCollectionsStatus); });
        });
        actions.appendChild(rename);
        var remove = element("button", null, "删除");
        remove.type = "button";
        remove.addEventListener("click", function () {
          window.AIPhotoInfo.actionDialog({kind:"confirm", title:"删除照片合集", message:"删除“" + item.name + "”及其中的收录关系？照片文件不会删除。", confirmLabel:"删除"})
            .then(function (confirmed) {
              if (!confirmed) return;
              return request("/photo-collections/" + encodeURIComponent(item.collection_id), {method:"DELETE", body:{
                instance_token:item.instance_token, expected_revision:item.revision
              }}).then(function () { loadPhotoCollections(false); });
            }).catch(function (failure) { showCollectionFailure(failure, els.photoCollectionsStatus); });
        });
        actions.appendChild(remove);
        row.appendChild(actions);
        els.photoCollectionsList.appendChild(row);
      });
      els.photoCollectionsMore.hidden = !state.photoCollections.hasMore;
      els.photoCollectionsStatus.textContent = body.collections && body.collections.length
        ? "共显示 " + els.photoCollectionsList.children.length + " 个照片合集。" : "还没有照片合集；可以创建空合集，或从搜索结果保存照片。";
    }).catch(function (failure) { showCollectionFailure(failure, els.photoCollectionsStatus); });
  }

  function loadPhotoSmartCollections(append) {
    state.photoCollectionKind = "smart";
    if (els.views && els.views.photoCollections) els.views.photoCollections.classList.add("smart-collections-active");
    if (els.photoSmartCollectionsPanel) els.photoSmartCollectionsPanel.hidden = false;
    if (els.photoCollectionCreate) els.photoCollectionCreate.hidden = true;
    if (els.photoCollectionsList) els.photoCollectionsList.hidden = true;
    if (els.photoCollectionsMore) els.photoCollectionsMore.hidden = true;
    if (els.photoCollectionsTabOrdinary) els.photoCollectionsTabOrdinary.setAttribute("aria-pressed", "false");
    if (els.photoCollectionsTabSmart) els.photoCollectionsTabSmart.setAttribute("aria-pressed", "true");
    var version = ++state.photoSmart.requestVersion;
    var path = "/photo-smart-collections?limit=20" + (append && state.photoSmart.cursor
      ? "&cursor=" + encodeURIComponent(state.photoSmart.cursor) : "");
    request(path).then(function (result) {
      if (version !== state.photoSmart.requestVersion || state.currentView !== "photoCollections" ||
          state.photoCollectionKind !== "smart") return;
      var body = result.body || {};
      state.photoSmart.cursor = body.next_cursor || null;
      state.photoSmart.hasMore = Boolean(body.has_more);
      if (!append) els.photoSmartCollectionsList.replaceChildren();
      (body.collections || []).forEach(function (item) {
        var row = element("li", "smart-collection-card collection-directory-card");
        if (item.cover_asset_id) {
          var cover = element("img", "collection-cover");
          cover.src = API + "/assets/" + encodeURIComponent(item.cover_asset_id) + "/thumbnail?verify_original=0";
          cover.alt = "缓存封面"; cover.loading = "lazy"; row.appendChild(cover);
        }
        var open = element("a", null, item.name);
        open.href = "/?view=photo-smart-collection&id=" + encodeURIComponent(item.smart_id);
        if (window.AIPhotoInfo && window.AIPhotoInfo.wholeCard) window.AIPhotoInfo.wholeCard(row, open);
        var heading = element("h3"); heading.appendChild(open); row.appendChild(heading);
        var kind = ({FILTER:"条件筛选", TEXT:"文字检索", COMBINED:"综合搜索"})[item.execution_kind] || "智能合集";
        var freshness = "";
        if (item.last_error_code && item.freshness !== "STRONG_MATCH_REBUILD_REQUIRED") freshness = "更新失败";
        else if (item.freshness === "REFRESHING") freshness = "更新中";
        else if (item.freshness === "STALE") freshness = "结果已过期";
        else if (item.freshness === "STRONG_MATCH_REBUILD_REQUIRED") freshness = "需要重新生成高度匹配结果";
        else if (item.freshness === "MODEL_REBIND_REQUIRED") freshness = "模型需重新绑定";
        else if (item.freshness === "NO_CACHE" && item.execution_kind !== "FILTER") freshness = "尚未生成";
        else if (item.execution_kind !== "FILTER" && Number(item.refreshed_at_ms) > 0) freshness = "最近更新：" + formatMoment(item.refreshed_at_ms);
        if (item.execution_kind === "COMBINED") kind += " · 仅高度匹配";
        row.appendChild(element("p", "smart-collection-meta", kind + (freshness ? " · " + freshness : "")));
        if (item.rule_summary) row.appendChild(element("p", "smart-collection-meta", "匹配规则：" + item.rule_summary));
        if (item.last_error_code && item.freshness !== "STRONG_MATCH_REBUILD_REQUIRED") {
          var diagnostic = element("details", "smart-collection-meta");
          diagnostic.appendChild(element("summary", null, "错误详情"));
          diagnostic.appendChild(element("p", null, String(item.last_error_code)));
          row.appendChild(diagnostic);
        }
        var candidateCount = Number(item.candidate_count);
        if (item.candidate_count !== null && item.candidate_count !== undefined && Number.isFinite(candidateCount) &&
            (candidateCount > 0 || ["CURRENT", "STALE", "REFRESHING", "CHECK_ON_OPEN"].indexOf(item.freshness) >= 0)) {
          row.appendChild(element("p", "smart-collection-meta", "规则候选照片：" + candidateCount + " 张"));
        }
        var actions = element("details", "smart-collection-actions");
        actions.appendChild(element("summary", null, "更多操作"));
        var listIsCurrent = function () { return version === state.photoSmart.requestVersion &&
          state.currentView === "photoCollections" && state.photoCollectionKind === "smart"; };
        var rename = element("button", null, "改名");
        rename.type = "button";
        rename.addEventListener("click", function () {
          window.AIPhotoInfo.actionDialog({kind:"text", title:"重命名智能合集", message:"请输入新名称。", label:"合集名称", value:item.name})
            .then(function (next) {
              if (next === null || !listIsCurrent()) return;
              return request("/photo-smart-collections/" + encodeURIComponent(item.smart_id), {method:"PATCH", body:{
                instance_token:item.instance_token, expected_revision:item.revision, name:next
              }}).then(function () { if (listIsCurrent()) loadPhotoSmartCollections(false); });
            }).catch(function (failure) { if (listIsCurrent()) showCollectionFailure(failure, els.photoSmartCollectionsStatus); });
        });
        actions.appendChild(rename);
        var remove = element("button", null, "删除");
        remove.type = "button";
        remove.addEventListener("click", function () {
          window.AIPhotoInfo.actionDialog({kind:"confirm", title:"删除智能合集", message:"删除“" + item.name + "”的规则、排除与候选缓存？照片文件不会删除。", confirmLabel:"删除"})
            .then(function (confirmed) {
              if (!confirmed || !listIsCurrent()) return;
              return request("/photo-smart-collections/" + encodeURIComponent(item.smart_id), {method:"DELETE", body:{
                instance_token:item.instance_token, expected_revision:item.revision
              }}).then(function () { if (listIsCurrent()) loadPhotoSmartCollections(false); });
            }).catch(function (failure) { if (listIsCurrent()) showCollectionFailure(failure, els.photoSmartCollectionsStatus); });
        });
        actions.appendChild(remove);
        row.appendChild(actions);
        els.photoSmartCollectionsList.appendChild(row);
      });
      els.photoSmartCollectionsMore.hidden = !state.photoSmart.hasMore;
      els.photoSmartCollectionsStatus.textContent = body.collections && body.collections.length
        ? "共显示 " + els.photoSmartCollectionsList.children.length + " 个智能合集。规则候选照片经排除项复核后，实际可浏览数量可能不同。"
        : "还没有智能合集；请从已完成的搜索结果保存规则。";
    }).catch(function (failure) {
      if (version === state.photoSmart.requestVersion && state.currentView === "photoCollections" && state.photoCollectionKind === "smart")
        showCollectionFailure(failure, els.photoSmartCollectionsStatus);
    });
  }

  function photoSmartKindLabel(kind) {
    return ({FILTER:"条件筛选", TEXT:"文字检索", COMBINED:"综合搜索"})[kind] || "智能合集";
  }

  function photoSmartCollectionStateLabel(collection) {
    var value = collection || {};
    if (value.freshness === "TAG_UNAVAILABLE") return "标签不可用";
    if (value.freshness === "STRONG_MATCH_REBUILD_REQUIRED") return "需要重新生成高度匹配结果";
    if (value.last_error_code) return "更新失败（" + value.last_error_code + "），可重试";
    return ({CHECK_ON_OPEN:"打开后检查", CURRENT:"已缓存", STALE:"待更新", REFRESHING:"更新中",
      NO_CACHE:"尚无缓存", MODEL_REBIND_REQUIRED:"模型需重新绑定",
      STRONG_MATCH_REBUILD_REQUIRED:"需要重新生成高度匹配结果"})[value.freshness] || "状态待检查";
  }

  function photoSmartTagSummary(rule) {
    var filter = rule && rule.request && rule.request.tag_filter;
    if (!filter) return "";
    var names = Object.create(null);
    (rule.tag_items || []).forEach(function (item) { names[String(item.tag_id)] = item.name; });
    function label(id) { return names[String(id)] || "标签 #" + id; }
    var parts = [];
    if (filter.fixed_id != null) parts.push("固定范围：" + label(filter.fixed_id));
    if ((filter.include_ids || []).length) parts.push("包含" + (filter.match === "all" ? "全部" : "任一") + "：" + filter.include_ids.map(label).join("、"));
    if ((filter.exclude_ids || []).length) parts.push("排除：" + filter.exclude_ids.map(label).join("、"));
    parts.push("仅按当前有效标签筛选，自动识别可能未覆盖全部照片");
    return " · " + parts.join(" · ");
  }

  function photoSmartTagsChanged(event) {
    var smart = state.photoSmart, filter = smart.rule && smart.rule.request && smart.rule.request.tag_filter;
    var change = event && event.detail || {};
    if (state.currentView !== "photoSmartCollection" || !filter || change.libraryId !== filter.library_id) return;
    var ids = (filter.include_ids || []).concat(filter.exclude_ids || []);
    if (filter.fixed_id != null) ids.push(filter.fixed_id);
    if (change.tagId != null && !ids.some(function (id) { return String(id) === String(change.tagId); })) return;
    stopPhotoSmartRefreshObserver();
    smart.autoRefreshKeys = Object.create(null);
    resetPhotoSmartView(smart.view, smart.order);
    loadPhotoSmartAssets(false, true);
  }

  function photoSmartThumbUrl(path, assetId) {
    var url;
    if (typeof path === "string" && path) {
      if (/^https?:\/\//i.test(path)) return path;
      url = path.indexOf("/api/v1/") === 0 ? path : (API + (path.charAt(0) === "/" ? path : "/" + path));
    } else url = API + "/assets/" + encodeURIComponent(assetId) + "/thumbnail";
    return url + (url.indexOf("?") < 0 ? "?" : "&") + "verify_original=0";
  }

  function photoSmartContextKey() {
    return [state.photoSmart.viewEpoch, state.photoSmart.smartId, state.photoSmart.view].join("|");
  }

  function photoSmartAuthorityKey(collection) {
    var value = collection || state.photoSmart.collection || {};
    return [state.photoSmart.entryEpoch, state.photoSmart.smartId, value.instance_token || "",
      value.rule_revision || ""].join("|");
  }

  function enterPhotoSmartCollection(smartId) {
    var smart = state.photoSmart;
    if (smart.windowMount) smart.windowMount.dispose();
    smart.windowMount = null; smart.windowViewerTile = null;
    if (els.photoSmartAssets && els.photoSmartAssets.classList) els.photoSmartAssets.classList.add("grid");
    smart.viewEpoch += 1;
    smart.entryEpoch += 1;
    smart.requestVersion += 1;
    stopPhotoSmartRefreshObserver();
    smart.autoRefreshKeys = Object.create(null);
    smart.smartId = smartId;
    smart.collection = null;
    smart.rule = null;
    smart.pageInFlight = false;
    smart.pageRequestVersion = 0;
    smart.pendingReload = false;
    smart.assetCursor = null;
    smart.exclusionCursor = null;
    smart.assetHasMore = smart.exclusionHasMore = false;
    smart.pageNeedsReload = false;
    smart.view = "results";
    smart.order = "rank";
    syncSmartOrder();
    els.photoSmartAssets.replaceChildren();
    els.photoSmartMore.hidden = true;
    els.photoSmartReloadResults.hidden = true;
  }

  function photoSmartPageKey(collection, epoch, view, order) {
    var value = collection || {};
    return [epoch, state.photoSmart.smartId, value.instance_token || "", view, order,
      value.revision || "", value.rule_revision || "", value.exclusions_revision || "", value.build_id || ""].join("|");
  }

  function stopPhotoSmartRefreshObserver() {
    if (state.photoSmart.refreshTimer !== null) window.clearTimeout(state.photoSmart.refreshTimer);
    state.photoSmart.refreshTimer = null;
    var refreshRequest = state.photoSmart.refreshRequest;
    state.photoSmart.refreshRequest = null;
    if (refreshRequest) {
      if (refreshRequest.timer !== null) window.clearTimeout(refreshRequest.timer);
      if (refreshRequest.cancel) refreshRequest.cancel({status:0, code:"PHOTO_SMART_REFRESH_STATUS_CANCELLED"});
      if (refreshRequest.controller) refreshRequest.controller.abort();
    }
    state.photoSmart.refreshObserverKey = null;
    if (els.photoSmartRefresh) els.photoSmartRefresh.disabled = false;
  }

  function photoSmartPageAvailable(allowViewer) {
    var smart = state.photoSmart;
    var hasMore = smart.view === "excluded" ? smart.exclusionHasMore : smart.assetHasMore;
    var cursor = smart.view === "excluded" ? smart.exclusionCursor : smart.assetCursor;
    var viewerOpen = document.querySelector && document.querySelector("dialog.photo-viewer-dialog[open]");
    return !smart.windowMount && state.currentView === "photoSmartCollection" && !state.detailRouteActive && !smart.pageNeedsReload &&
      (!viewerOpen || allowViewer === true) && !smart.mutationInFlight && !smart.pageInFlight && Boolean(smart.collection) && hasMore && Boolean(cursor);
  }

  function updatePhotoSmartPager() {
    if (!state.photoSmart.pager) return;
    state.photoSmart.pager.setEnabled(!state.photoSmart.windowMount && state.currentView === "photoSmartCollection" && !state.detailRouteActive);
    state.photoSmart.pager.update();
  }

  function syncSmartOrder(collection) {
    var smart = state.photoSmart, excluded = smart.view === "excluded";
    collection = collection || smart.collection;
    els.photoSmartOrder.disabled = excluded;
    Array.prototype.forEach.call(els.photoSmartOrder.options, function (option) {
      option.hidden = option.value === "excluded_desc" ? !excluded :
        excluded || (option.value === "rank" && Boolean(collection && collection.execution_kind === "FILTER"));
    });
    els.photoSmartOrder.value = excluded ? "excluded_desc" : smart.order;
  }

  function resetPhotoSmartView(view, order) {
    var smart = state.photoSmart;
    if (smart.windowMount) smart.windowMount.dispose();
    smart.windowMount = null; smart.windowViewerTile = null;
    if (els.photoSmartAssets && els.photoSmartAssets.classList) els.photoSmartAssets.classList.add("grid");
    smart.viewEpoch += 1;
    smart.requestVersion += 1;
    smart.pageInFlight = false;
    smart.pageRequestVersion = 0;
    smart.pendingReload = false;
    smart.view = view || smart.view;
    if (order) smart.order = order;
    syncSmartOrder();
    smart.assetCursor = null;
    smart.assetHasMore = false;
    smart.exclusionCursor = null;
    smart.exclusionHasMore = false;
    smart.pageNeedsReload = false;
    if (smart.pager) smart.pager.reset();
    els.photoSmartAssets.replaceChildren();
    els.photoSmartMore.hidden = true;
    els.photoSmartReloadResults.hidden = true;
    els.photoSmartDetailStatus.textContent = smart.view === "excluded" ? "正在加载已排除照片…" : "正在加载匹配结果…";
    updatePhotoSmartPager();
  }

  function photoSmartFavoriteChanged(result) {
    if (window.PhotoFavorites) window.PhotoFavorites.applyChange(els.photoSmartAssets, result);
    var smart = state.photoSmart;
    if (state.currentView !== "photoSmartCollection" || !smart.rule || !smart.rule.request ||
        !smart.rule.request.favorites_only || !result || !result.changed || smart.view === "excluded") return;
    var viewer = document.querySelector && document.querySelector("dialog.photo-viewer-dialog[open]");
    if (viewer || smart.mutationInFlight) {
      smart.pageNeedsReload = true; smart.pendingReload = true;
      els.photoSmartDetailStatus.textContent = "收藏范围已变化，关闭照片后更新结果。";
      return;
    }
    resetPhotoSmartView(smart.view, smart.order); loadPhotoSmartAssets(false);
  }

  function renderPhotoSmartTile(asset, excluded, pageKey) {
    var tile = element("div", "card-tile smart-collection-tile");
    tile.dataset.assetId = String(asset.asset_id); tile.dataset.mediaType = asset.media_type || "";
    var open = element("button", "collection-asset-open");
    if (window.AIPhotoInfo && window.AIPhotoInfo.wholeCard) window.AIPhotoInfo.wholeCard(tile, open);
    open.type = "button";
    open.setAttribute("aria-label", (excluded ? "查看已排除照片 #" : "查看照片 #") + asset.asset_id);
    var frame = element("span", "smart-thumbnail-frame");
    var placeholder = element("span", "smart-thumbnail-placeholder", excluded && !asset.thumbnail_url
      ? "缩略图不可用" : "缩略图加载中…");
    placeholder.setAttribute("role", "img");
    placeholder.setAttribute("aria-label", placeholder.textContent);
    frame.appendChild(placeholder);
    if (!excluded || asset.thumbnail_url) {
      var thumb = element("img", "thumbnail");
      thumb.src = photoSmartThumbUrl(excluded ? asset.thumbnail_url : null, asset.asset_id);
      thumb.alt = "";
      thumb.loading = "lazy";
      thumb.decoding = "async";
      thumb.addEventListener("load", function () { placeholder.hidden = true; });
      thumb.addEventListener("error", function () {
        thumb.hidden = true;
        placeholder.hidden = false;
        placeholder.textContent = "缩略图不可用";
        placeholder.setAttribute("aria-label", placeholder.textContent);
      });
      frame.appendChild(thumb);
      placeholder.textContent = "缩略图加载中…";
    }
    if (window.AIPhotoInfo && window.AIPhotoInfo.decorateThumbnail) window.AIPhotoInfo.decorateThumbnail(frame, thumb || null, asset, true);
    open.appendChild(frame);
    open.appendChild(element("span", "tile-label card-time", excluded
      ? "排除于 " + formatMoment(asset.created_at_ms) : cardPhotoTime(asset)));
    if (!excluded && state.photoSmart.order === "rank" && asset.smart_rank)
      frame.appendChild(element("span", "photo-rank", "相关度第 " + asset.smart_rank + " 位"));
    if (window.PhotoTimeline) open.appendChild(window.PhotoTimeline.locationNode(asset, "collection-location"));
    open.addEventListener("click", function () {
      if (photoSmartPageKey(state.photoSmart.collection, state.photoSmart.viewEpoch, state.photoSmart.view, state.photoSmart.order) !== pageKey) return;
      if (window.AIPhotoInfo) {
        var valid = function () { return state.currentView === "photoSmartCollection" && !state.photoSmart.pageNeedsReload && !state.photoSmart.mutationInFlight &&
          photoSmartPageKey(state.photoSmart.collection, state.photoSmart.viewEpoch, state.photoSmart.view, state.photoSmart.order) === pageKey; };
        var owner = state.photoSmart.windowMount;
        var navigation = owner ? collectionWindowNavigation(owner, tile, valid, function (node) {
          if (state.photoSmart.windowMount === owner) state.photoSmart.windowViewerTile = node;
        }) : domViewerNavigation(tile, els.photoSmartAssets, valid,
          function () { return photoSmartPageAvailable(true); }, function () { return loadPhotoSmartAssets(true, false, true); });
        if (owner) state.photoSmart.windowViewerTile = tile;
        window.AIPhotoInfo.open(String(asset.asset_id), {mediaType:asset.media_type,title:excluded ? "已排除照片" : "智能合集照片", alt:"照片 #" + asset.asset_id,
          navigation:navigation, onAssetChange:function (id, viewer) { navigation.changed(id, viewer); },
          onFavoriteChanged:function (_id, result) { photoSmartFavoriteChanged(result); },
          onClose:function () {
            if (owner) {
              var last = navigation.current(), stillValid = valid() && state.photoSmart.windowMount === owner;
              navigation.dispose(); if (state.photoSmart.windowMount === owner) state.photoSmart.windowViewerTile = null;
              if (stillValid && last && last.isConnected !== false && String(last.dataset.assetId) !== String(asset.asset_id)) {
                last.scrollIntoView({block:"center", inline:"nearest"});
                recheckPhotoReturn({viewerFocusTarget:function () { return last; }}, last.dataset.assetId, true, valid);
              }
              owner.schedule();
            }
            if (state.currentView === "photoSmartCollection" && state.photoSmart.pendingReload && !state.photoSmart.mutationInFlight) {
              resetPhotoSmartView(state.photoSmart.view, state.photoSmart.order); loadPhotoSmartAssets(false);
            }
          }});
      }
    });
    tile.appendChild(open);
    var action = element("button", "collection-asset-remove", excluded ? "恢复按规则匹配" : "从智能合集排除");
    action.type = "button";
    action.setAttribute("aria-label", action.textContent + "（照片 #" + asset.asset_id + "）");
    action.disabled = false;
    action.addEventListener("click", function () {
      var smart = state.photoSmart;
      if (smart.mutationInFlight || photoSmartPageKey(smart.collection, smart.viewEpoch, smart.view, smart.order) !== pageKey) return;
      var collection = smart.collection;
      var contextKey = photoSmartContextKey();
      smart.mutationInFlight = true;
      updatePhotoSmartPager();
      request("/photo-smart-collections/" + encodeURIComponent(smart.smartId) + "/exclusions/" + encodeURIComponent(asset.asset_id), {
        method:excluded ? "DELETE" : "PUT", body:{instance_token:collection.instance_token, expected_revision:Number(collection.revision)}
      }).then(function (change) {
        if (contextKey !== photoSmartContextKey()) return;
        collection.revision = change.body.revision;
        collection.exclusions_revision = change.body.exclusions_revision;
        resetPhotoSmartView(smart.view, smart.order);
        loadPhotoSmartAssets(false);
      }).catch(function (failure) {
        if (contextKey !== photoSmartContextKey()) return;
        if (failure.status === 409) els.photoSmartDetailStatus.textContent = "合集已变化，请重新读取后再操作。";
        else showCollectionFailure(failure, els.photoSmartDetailStatus);
      }).then(function () {
        smart.mutationInFlight = false;
        updatePhotoSmartPager();
        if (contextKey === photoSmartContextKey() && smart.pendingReload) {
          smart.pendingReload = false;
          window.setTimeout(function () {
            if (state.currentView === "photoSmartCollection") loadPhotoSmartAssets(false);
          }, 0);
        }
      });
    });
    tile.appendChild(action);
    if (window.PhotoFavorites) tile.appendChild(window.PhotoFavorites.button(asset.asset_id));
    return tile;
  }

  function observePhotoSmartRefresh(collection, contextKey, attempts) {
    if (state.photoSmart.refreshObserverKey === contextKey) return;
    stopPhotoSmartRefreshObserver();
    state.photoSmart.refreshObserverKey = contextKey;
    if (els.photoSmartRefresh) els.photoSmartRefresh.disabled = true;
    var count = attempts || 0;
    var initialBuildId = collection.build_id || null;
    var maxAttempts = 60;
    var statusTimeoutMs = 8000;
    function currentAuthorityKey() {
      return photoSmartAuthorityKey(state.photoSmart.collection || collection);
    }
    function requestStatus(path) {
      var controller = typeof window.AbortController === "function" ? new window.AbortController() : null;
      var rejectTimeout;
      var timeoutPromise = new Promise(function (_, reject) { rejectTimeout = reject; });
      var active = {controller:controller, timer:null, cancel:function (reason) { rejectTimeout(reason); }};
      function clearActive() {
        if (active.timer !== null) window.clearTimeout(active.timer);
        active.timer = null;
        if (state.photoSmart.refreshRequest === active) state.photoSmart.refreshRequest = null;
      }
      state.photoSmart.refreshRequest = active;
      active.timer = window.setTimeout(function () {
        if (state.photoSmart.refreshRequest !== active) return;
        active.timer = null;
        state.photoSmart.refreshRequest = null;
        rejectTimeout({status:0, code:"PHOTO_SMART_REFRESH_STATUS_TIMEOUT"});
        if (controller) controller.abort();
      }, statusTimeoutMs);
      var operation;
      try {
        operation = request(path, controller ? {signal:controller.signal} : undefined);
      } catch (failure) {
        operation = Promise.reject(failure);
      }
      return Promise.race([operation, timeoutPromise]).then(function (result) {
        clearActive();
        return result;
      }, function (failure) {
        clearActive();
        throw failure;
      });
    }
    function finish(message) {
      if (state.photoSmart.refreshObserverKey !== contextKey) return;
      stopPhotoSmartRefreshObserver();
      if (contextKey === currentAuthorityKey() && state.currentView === "photoSmartCollection" && message) {
        els.photoSmartDetailStatus.textContent = message;
      }
    }
    function schedule(delay) {
      if (count >= maxAttempts) {
        finish("刷新状态暂时无法确认，已保留当前照片；可手动重试或重新读取。");
        return;
      }
      state.photoSmart.refreshTimer = window.setTimeout(check, delay);
    }
    function check() {
      if (state.photoSmart.refreshObserverKey !== contextKey) return;
      state.photoSmart.refreshTimer = null;
      if (contextKey !== currentAuthorityKey() || state.currentView !== "photoSmartCollection") {
        stopPhotoSmartRefreshObserver();
        return;
      }
      if (count >= maxAttempts) {
        finish("刷新状态暂时无法确认，已保留当前照片；可手动重试或重新读取。");
        return;
      }
      count += 1;
      requestStatus("/photo-smart-collections/" + encodeURIComponent(collection.smart_id) +
        "?instance_token=" + encodeURIComponent(collection.instance_token)).then(function (detail) {
        if (state.photoSmart.refreshObserverKey !== contextKey) return;
        if (contextKey !== currentAuthorityKey() || state.currentView !== "photoSmartCollection") {
          stopPhotoSmartRefreshObserver();
          return;
        }
        var current = detail && detail.body && detail.body.collection;
        var status = current && current.refresh_status;
        if (!current || typeof status !== "string") {
          finish("刷新状态无法确认，已保留当前照片；可手动重试或重新读取。");
          return;
        }
        if (status === "RUNNING" || status === "QUEUED" || current.freshness === "REFRESHING") {
          schedule(1000);
          return;
        }
        if (status === "FAILED" || current.last_error_code) {
          finish("上次刷新失败（" + String(current.last_error_code || "PHOTO_SMART_REFRESH_FAILED") +
            "），已保留当前照片；可手动重试。");
          return;
        }
        var currentBuildId = detail.body.build_id || current.build_id || null;
        var hasPublishedCache = status === "NO_CACHE" && Boolean(currentBuildId) && currentBuildId !== initialBuildId;
        if (hasPublishedCache) {
          stopPhotoSmartRefreshObserver();
          var nearTop = (document.documentElement && document.documentElement.scrollTop || window.scrollY || 0) < 400;
          if (nearTop) {
            loadPhotoSmartAssets(false, true);
          } else {
            state.photoSmart.pageNeedsReload = true;
            els.photoSmartReloadResults.hidden = false;
            els.photoSmartDetailStatus.textContent = "新缓存已发布，点击更新；当前浏览位置已保留。";
            updatePhotoSmartPager();
          }
          return;
        }
        finish("刷新状态无法确认（" + status + "），已保留当前照片；可手动重试或重新读取。");
      }).catch(function () {
        if (state.photoSmart.refreshObserverKey !== contextKey) return;
        if (contextKey !== currentAuthorityKey() || state.currentView !== "photoSmartCollection") {
          stopPhotoSmartRefreshObserver();
          return;
        }
        schedule(1200);
      });
    }
    schedule(800);
  }

  function requestPhotoSmartRefresh(collection, manual, contextKey) {
    var smart = state.photoSmart;
    var authorityKey = photoSmartAuthorityKey(collection);
    var key = [collection.smart_id, collection.instance_token, collection.rule_revision || ""].join("|");
    if (!manual && smart.autoRefreshKeys[key]) return Promise.resolve(false);
    if (!manual) smart.autoRefreshKeys[key] = true;
    function isAuthorityLive() {
      return authorityKey === photoSmartAuthorityKey(smart.collection || collection);
    }
    return request("/photo-smart-collections/" + encodeURIComponent(collection.smart_id) + "/refresh", {
      method:"POST", body:{instance_token:collection.instance_token, manual:Boolean(manual)}
    }).then(function (result) {
      if (!isAuthorityLive() || state.currentView !== "photoSmartCollection") return false;
      var body = result.body || {};
      if (body.status === "ALREADY_CURRENT" && collection.freshness !== "CURRENT" &&
          smart.rule && smart.rule.request && smart.rule.request.tag_filter) {
        return loadPhotoSmartAssets(false, true);
      }
      if (body.status === "QUEUED" || body.status === "RUNNING") {
        els.photoSmartDetailStatus.textContent = smart.rule && smart.rule.request && smart.rule.request.tag_filter
          ? "正在更新排名结果，完成后显示照片。" : "正在更新排名候选；完成前保留已发布结果。";
        observePhotoSmartRefresh(collection, authorityKey, 0);
      } else {
        els.photoSmartDetailStatus.textContent = body.reason === "MODEL_REBIND_REQUIRED"
          ? "搜索模型需重新绑定，请用新搜索替换规则。"
          : (body.status === "ALREADY_CURRENT" ? "排名缓存已是最新。"
            : (body.status === "BUSY" ? "刷新队列已满，请稍后重试。" : "排名缓存暂不可更新：" + (body.reason || body.status || "未知状态")));
      }
      if (body.status !== "QUEUED" && body.status !== "RUNNING" && els.photoSmartRefresh) {
        els.photoSmartRefresh.disabled = false;
      }
      return true;
    }).catch(function (failure) {
      if (isAuthorityLive() && state.currentView === "photoSmartCollection") {
        showCollectionFailure(failure, els.photoSmartDetailStatus);
        if (els.photoSmartRefresh) els.photoSmartRefresh.disabled = false;
      }
      return false;
    });
  }

  function photoSmartRefreshStatus(collection, body) {
    var refreshFailure = collection.last_error_code
      ? "上次刷新失败（" + collection.last_error_code + "），可重试。 " : "";
    var resultStatus;
    if (collection.freshness === "STRONG_MATCH_REBUILD_REQUIRED") resultStatus = "需要重新生成高度匹配结果；旧缓存不可浏览或另存。";
    else if (body.stale_label) resultStatus = body.stale_label +
      (body.assets && body.assets.length ? "；照片已按当前范围和排除条件复核。" : "；当前没有可验证的旧候选。");
    else if (body.coverage === "INDEXING") resultStatus = "索引处理中；已发布候选仍可浏览并标记为待更新。";
    else if (body.coverage === "TRUNCATED") resultStatus = "候选已截断，当前仅显示已发布的最多 5000 个候选。";
    else if (collection.freshness === "MODEL_REBIND_REQUIRED") resultStatus = "搜索模型需重新绑定，请用新搜索替换规则。";
    else if (collection.freshness === "NO_CACHE") resultStatus = "尚无排名缓存，正在检查是否可以生成。";
    else if (collection.freshness === "REFRESHING") resultStatus = "正在更新高度匹配照片。";
    else resultStatus = body.assets && body.assets.length ? "显示当前动态筛选或已发布排名候选。"
      : (collection.execution_kind === "COMBINED" ? "暂无高度匹配照片。 可手动刷新高度匹配结果。"
        : "当前没有匹配结果。" + (collection.execution_kind === "FILTER" ? "" : " 可手动刷新排名缓存。"));
    return refreshFailure + resultStatus;
  }

  function loadPhotoSmartAssets(append, forceDetail, allowViewer) {
    var smartId = Number(state.photoSmart.smartId);
    var smart = state.photoSmart;
    if (!Number.isSafeInteger(smartId) || smartId < 1 || (append && !photoSmartPageAvailable(allowViewer))) return Promise.resolve(false);
    if (smart.pageInFlight) {
      if (!append) smart.pendingReload = true;
      return Promise.resolve(false);
    }
    if (!append && smart.windowMount) { smart.windowMount.dispose(); smart.windowMount = null; smart.windowViewerTile = null; }
    var version = ++smart.requestVersion, epoch = smart.viewEpoch, view = smart.view, order = smart.order;
    var contextKey = photoSmartContextKey(), pageKey = null;
    var isContextLive = function () { return version === smart.requestVersion && contextKey === photoSmartContextKey() &&
      state.currentView === "photoSmartCollection" && !state.detailRouteActive && order === smart.order; };
    smart.pageInFlight = true;
    smart.pageRequestVersion = version;
    var ready = append || (smart.collection && !forceDetail)
      ? Promise.resolve({body:{collection:smart.collection, rule:smart.rule || {}}})
      : request("/photo-smart-collections/" + smartId + (forceDetail && smart.collection
        ? "?instance_token=" + encodeURIComponent(smart.collection.instance_token) : ""));
    return ready.then(function (detail) {
      if (!isContextLive()) return false;
      var collection = detail.body.collection;
      if (detail.body.build_id) collection.build_id = detail.body.build_id;
      if (!append && smart.collection &&
          photoSmartPageKey(smart.collection, epoch, view, order) !== photoSmartPageKey(collection, epoch, view, order)) {
        els.photoSmartAssets.replaceChildren();
        smart.assetCursor = smart.exclusionCursor = null;
        smart.assetHasMore = smart.exclusionHasMore = false;
        smart.pageNeedsReload = false;
        smart.collection = collection;
        smart.rule = detail.body.rule || smart.rule;
      }
      if (append && photoSmartPageKey(collection, epoch, view, order) !== photoSmartPageKey(smart.collection, epoch, view, order)) {
        smart.pageNeedsReload = true;
        smart.assetCursor = smart.exclusionCursor = null;
        els.photoSmartReloadResults.hidden = false;
        els.photoSmartDetailStatus.textContent = "合集结果已变化，点击重新加载。";
        updatePhotoSmartPager();
        return false;
      }
      var countLabel = collection.execution_kind === "COMBINED" && collection.candidate_count !== null &&
        collection.candidate_count !== undefined ? " · 高度匹配 · " + Number(collection.candidate_count) + " 张" : "";
      els.photoSmartDetailTitle.textContent = collection.name + " · " + photoSmartKindLabel(collection.execution_kind) + countLabel;
      var freshnessLabel = photoSmartCollectionStateLabel(collection);
      els.photoSmartRuleSummary.textContent = ((detail.body.rule && detail.body.rule.display_query) || "纯条件筛选") +
        photoSmartTagSummary(detail.body.rule || smart.rule) + " · " + freshnessLabel + (detail.body.indexing || collection.indexing ? " · 索引处理中" : "") +
        (collection.truncated ? " · 候选已截断（最多 5000 个候选）" : "") +
        (collection.freshness === "TAG_UNAVAILABLE" ? " · " + (collection.tag_notice || "请恢复标签或重新搜索后替换规则") : "");
      var isFilter = collection.execution_kind === "FILTER";
      if (isFilter && smart.order !== "effective_desc") { smart.order = "effective_desc"; order = "effective_desc"; }
      if (!isFilter && smart.order !== "rank" && smart.order !== "effective_desc") { smart.order = "rank"; order = "rank"; }
      syncSmartOrder(collection);
      pageKey = photoSmartPageKey(collection, epoch, view, order);
      smart.rule = detail.body.rule || smart.rule;
      var tagRule = Boolean(smart.rule && smart.rule.request && smart.rule.request.tag_filter);
      var tagUnavailable = collection.freshness === "TAG_UNAVAILABLE";
      var tagPending = tagRule && !isFilter && collection.freshness !== "CURRENT";
      if (els.photoSmartSaveStatic) els.photoSmartSaveStatic.disabled = tagUnavailable || tagPending;
      if (els.photoSmartRefresh) els.photoSmartRefresh.disabled = tagUnavailable;
      if (!append && view === "results" && collection.execution_kind !== "FILTER" && !tagUnavailable) {
        if (collection.refresh_status === "QUEUED" || collection.refresh_status === "RUNNING" || collection.freshness === "REFRESHING") {
          observePhotoSmartRefresh(collection, photoSmartAuthorityKey(collection), 0);
        } else if (["CURRENT", "MODEL_REBIND_REQUIRED"].indexOf(collection.freshness) < 0) {
          requestPhotoSmartRefresh(collection, false, contextKey);
        }
      }
      if (view === "results" && (tagUnavailable || (tagPending &&
          (collection.freshness === "STALE" || collection.freshness === "REFRESHING")))) {
        smart.collection = collection; smart.rule = detail.body.rule || smart.rule;
        els.photoSmartAssets.replaceChildren();
        smart.assetCursor = null; smart.assetHasMore = false;
        els.photoSmartMore.hidden = true;
        els.photoSmartDetailStatus.textContent = tagUnavailable ? (collection.tag_notice || "标签不可用，请恢复标签或重新搜索后替换规则。") : "排名结果待更新，刷新完成后显示照片。";
        updatePhotoSmartPager();
        return true;
      }
      if (!append && window.PhotoWindow) {
        smart.collection = collection; smart.rule = detail.body.rule || smart.rule;
        var exclusionRevision = Number(collection.exclusions_revision), windowFreshness = null, windowScope = null, owner = null;
        els.photoSmartAssets.classList.remove("grid");
        owner = window.PhotoWindow.create({host:els.photoSmartAssets,
          groupFor:order === "effective_desc" && view !== "excluded" ? window.PhotoWindow.captureDateGroup : null,
          isActive:function () { return isContextLive() && !smart.windowViewerTile && !smart.mutationInFlight; },
          protectedNode:function () { return smart.windowViewerTile; },
          fetchPage:function (params, signal) { var query = new URLSearchParams(params); query.set("instance_token", collection.instance_token);
            if (view !== "excluded") query.set("order", order);
            var path = "/photo-smart-collections/" + smartId + (view === "excluded" ? "/exclusions?" : "/assets?");
            return request(path + query.toString(), {signal:signal}).then(function (result) { return result.body; }); },
          dateNavigation:view === "results" && order === "effective_desc" && (collection.execution_kind === "FILTER" || collection.freshness === "CURRENT") ? {
            getRange:function (signal) { var query = new URLSearchParams({instance_token:collection.instance_token,order:order,navigation_range:"true"});
              query.set("position_summary", "true");
              return request("/photo-smart-collections/" + smartId + "/assets?" + query.toString(), {signal:signal}).then(function (result) { return result.body; }); },
            seekDate:function (value, limit, signal) { var query = new URLSearchParams({instance_token:collection.instance_token,order:order,seek_date:value,limit:String(limit)});
              query.set("position_metadata", "true");
              return request("/photo-smart-collections/" + smartId + "/assets?" + query.toString(), {signal:signal}).then(function (result) { return result.body; }); },
            seekPosition:function (value, limit, range, signal) { var query = new URLSearchParams({instance_token:collection.instance_token,order:order,seek_position:String(value),limit:String(limit),position_revision:range.position_revision});
              return request("/photo-smart-collections/" + smartId + "/assets?" + query.toString(), {signal:signal}).then(function (result) { return result.body; }); },
            previewDate:function (value, signal) { var query = new URLSearchParams({instance_token:collection.instance_token,order:order,seek_date:value,limit:"6"});
              return request("/photo-smart-collections/" + smartId + "/assets?" + query.toString(), {signal:signal}).then(function (result) { return result.body; }); }
          } : null,
          validate:function (body) {
            if (!isContextLive() || photoSmartPageKey(smart.collection, epoch, view, order) !== pageKey) return false;
            if (view === "excluded") return Number(body.exclusions_revision) === exclusionRevision;
            var responseCollection = body.collection || collection;
            if (collection.build_id && !responseCollection.build_id) responseCollection = Object.assign({}, responseCollection, {build_id:collection.build_id});
            if (photoSmartPageKey(responseCollection, epoch, view, order) !== pageKey) return false;
            if (collection.execution_kind === "FILTER") {
              if (!body.navigation_scope) return false;
              if (windowScope === null) windowScope = body.navigation_scope;
              if (windowScope !== body.navigation_scope) return false;
            }
            if (windowFreshness === null) windowFreshness = body.freshness || "";
            return (body.freshness || "") === windowFreshness;
          },
          renderAsset:function (asset) { return renderPhotoSmartTile(asset, view === "excluded", pageKey); },
          onUpdate:function (body) { if (!isContextLive()) return;
            if (window.PhotoFavorites) window.PhotoFavorites.mount(els.photoSmartAssets, photoSmartFavoriteChanged);
            if (view === "excluded") { smart.exclusionCursor = body.next_cursor || null; smart.exclusionHasMore = Boolean(body.has_more); }
            else { smart.assetCursor = body.next_cursor || null; smart.assetHasMore = Boolean(body.has_more); }
            smart.pageNeedsReload = false;
            els.photoSmartMore.hidden = true; els.photoSmartReloadResults.hidden = true;
            els.photoSmartDetailStatus.textContent = view === "excluded" ?
              (body.assets && body.assets.length ? "这些排除记录会保留，直到你逐项恢复。" : "没有已排除照片。") : photoSmartRefreshStatus(collection, body); },
          onError:function (failure) { if (!isContextLive()) return;
            smart.pageNeedsReload = true; els.photoSmartReloadResults.hidden = false;
            els.photoSmartReloadResults.textContent = "当前列表加载失败，点击重试";
            if (failure.code) showCollectionFailure(failure, els.photoSmartDetailStatus);
            else setStatus(els.photoSmartDetailStatus, failure.message || "照片加载失败，请重试。", "error"); }
        });
        smart.windowMount = owner; updatePhotoSmartPager(); return owner.reset();
      }
      var cursor = view === "excluded" ? smart.exclusionCursor : smart.assetCursor;
      var endpoint = view === "excluded" ? "/photo-smart-collections/" + smartId + "/exclusions?limit=50&instance_token="
        : "/photo-smart-collections/" + smartId + "/assets?limit=50&instance_token=";
      var path = endpoint + encodeURIComponent(collection.instance_token);
      if (view !== "excluded") path += "&order=" + encodeURIComponent(order);
      if (append && cursor) path += "&cursor=" + encodeURIComponent(cursor);
      return request(path).then(function (result) {
        if (!isContextLive() || (append && photoSmartPageKey(smart.collection, epoch, view, order) !== pageKey)) return false;
        var body = result.body || {}, assets = body.assets || [];
        var nextCursor = body.next_cursor || null, hasMore = Boolean(body.has_more);
        if (hasMore && (!nextCursor || (append && nextCursor === cursor))) {
          smart.pageNeedsReload = true;
          smart.assetCursor = smart.exclusionCursor = null;
          els.photoSmartDetailStatus.textContent = "分页游标无效或未前进，请重新读取合集。";
          els.photoSmartReloadResults.textContent = "合集结果已变化，点击重新加载";
          els.photoSmartReloadResults.hidden = false;
          return false;
        }
        if (body.freshness && body.freshness !== collection.freshness && body.freshness === "STALE" && append) {
          smart.pageNeedsReload = true;
          els.photoSmartDetailStatus.textContent = "合集结果已变化，点击重新加载。";
          els.photoSmartReloadResults.hidden = false;
          return false;
        }
        var responseCollection = body.collection || collection;
        if (collection.build_id && !responseCollection.build_id) {
          responseCollection = Object.assign({}, responseCollection, {build_id:collection.build_id});
        }
        if (photoSmartPageKey(responseCollection, epoch, view, order) !== pageKey) {
          if (!append) {
            els.photoSmartAssets.replaceChildren();
            smart.assetCursor = smart.exclusionCursor = null;
            smart.assetHasMore = smart.exclusionHasMore = false;
            smart.collection = responseCollection;
          }
          smart.pageNeedsReload = true;
          smart.assetCursor = smart.exclusionCursor = null;
          els.photoSmartReloadResults.hidden = false;
          els.photoSmartReloadResults.textContent = "合集结果已变化，点击重新加载";
          els.photoSmartDetailStatus.textContent = "合集结果已变化，点击重新加载。已显示的照片仍保留。";
          return false;
        }
        if (append) {
          var seen = Object.create(null);
          Array.prototype.forEach.call(els.photoSmartAssets.querySelectorAll("[data-asset-id]"), function (tile) {
            seen[tile.dataset.assetId] = true;
          });
          var duplicate = assets.some(function (asset) {
            var id = String(asset.asset_id);
            if (seen[id]) return true;
            seen[id] = true;
            return false;
          });
          if (duplicate) {
            smart.pageNeedsReload = true;
            smart.assetCursor = smart.exclusionCursor = null;
            els.photoSmartDetailStatus.textContent = "续页与已显示照片重复，已停止自动拼接；请重新读取合集。";
            els.photoSmartReloadResults.hidden = false;
            els.photoSmartReloadResults.textContent = "合集结果已变化，点击重新加载";
            return false;
          }
        }
        if (!append) els.photoSmartAssets.replaceChildren();
        smart.collection = responseCollection;
        smart.rule = detail.body.rule || smart.rule;
        if (!append) {
          smart.pageNeedsReload = false;
          els.photoSmartReloadResults.hidden = true;
          els.photoSmartReloadResults.textContent = "合集结果已变化，点击重新加载";
        }
        if (view === "excluded") { smart.exclusionCursor = nextCursor; smart.exclusionHasMore = hasMore; }
        else { smart.assetCursor = nextCursor; smart.assetHasMore = hasMore; }
        assets.forEach(function (asset) { els.photoSmartAssets.appendChild(renderPhotoSmartTile(asset, view === "excluded", pageKey)); });
        if (window.PhotoFavorites) window.PhotoFavorites.mount(els.photoSmartAssets, photoSmartFavoriteChanged);
        if (view === "excluded") {
          els.photoSmartDetailStatus.textContent = assets.length ? "这些排除记录会保留，直到你逐项恢复。" : "没有已排除照片。";
        } else els.photoSmartDetailStatus.textContent = photoSmartRefreshStatus(collection, body);
        els.photoSmartMore.hidden = !(view === "excluded" ? smart.exclusionHasMore : smart.assetHasMore);
        updatePhotoSmartPager();
        return true;
      });
    }).catch(function (failure) {
      if (!isContextLive()) return false;
      if (append && failure.status === 409) {
        smart.pageNeedsReload = true;
        smart.assetCursor = smart.exclusionCursor = null;
        els.photoSmartReloadResults.hidden = false;
        els.photoSmartReloadResults.textContent = "合集结果已变化，点击重新加载";
        els.photoSmartDetailStatus.textContent = "合集结果已变化，点击重新加载。已显示的照片仍保留。";
        updatePhotoSmartPager();
      } else {
        if (!append) {
          els.photoSmartReloadResults.hidden = false;
          els.photoSmartReloadResults.textContent = "当前列表加载失败，点击重试";
        }
        showCollectionFailure(failure, els.photoSmartDetailStatus);
      }
      return false;
    }).then(function (ok) {
      if (version === smart.pageRequestVersion) {
        smart.pageInFlight = false;
        updatePhotoSmartPager();
        if (smart.pendingReload) {
          smart.pendingReload = false;
          window.setTimeout(function () {
            if (state.currentView === "photoSmartCollection") loadPhotoSmartAssets(false,
              Boolean(smart.rule && smart.rule.request && smart.rule.request.tag_filter));
          }, 0);
        }
      }
      return ok === true;
    });
  }

  function loadPhotoSmartExclusions(version, append) {
    return version === state.photoSmart.requestVersion ? loadPhotoSmartAssets(append) : Promise.resolve(false);
  }

  function collectionWindowNavigation(owner, initialTile, valid, setProtected) {
    var protect = setProtected || function (node) { state.photoCollections.windowViewerTile = node; };
    var tile = initialTile, pending = null, handle = null, busy = false, epoch = 0, invalid = false;
    function live() { return !invalid && valid() && (!owner.isValid || owner.isValid()) && tile && tile.isConnected !== false; }
    function update() {
      if (!handle) return;
      var enabled = live() && handle.dialog.open && !busy;
      handle.setPosition(enabled ? "照片浏览" : "");
      handle.setNavigationEnabled(enabled && owner.canNeighbor(tile, -1), enabled && owner.canNeighbor(tile, 1));
    }
    async function move(step) {
      if (!handle || !handle.dialog.open || !live() || busy) return;
      busy = true; update(); var currentEpoch = epoch, currentTile = tile, currentDialog = handle.dialog;
      try {
        var target = await owner.neighbor(tile, step);
        if (epoch !== currentEpoch || tile !== currentTile || handle.dialog !== currentDialog || !currentDialog.open || !live()) return;
        if (target) { pending = target; protect(target); handle.setAsset(target.dataset.assetId, {mediaType: target.dataset.mediaType}); }
        else if (owner.snapshot().blocked) handle.setNote("加载失败，请关闭后重试。");
      } finally { if (epoch === currentEpoch) { busy = false; update(); } }
    }
    return {
      previous:function () { return move(-1); }, next:function () { return move(1); },
      getWindow:function () { return live() ? owner.nearby(tile).map(function (node) { return {asset_id:node.dataset.assetId}; }) : []; },
      getThumbnailWindow:async function (id, signal) { if (!live()) throw new Error("照片范围已变化"); var result = await owner.getThumbnailWindow(id, signal); if (!live()) throw new Error("照片范围已变化"); return result; },
      extendThumbnailWindow:async function (direction, id, limit, signal) { if (!live()) throw new Error("照片范围已变化"); var result = await owner.extendThumbnailWindow(direction, id, limit, signal); if (!live()) throw new Error("照片范围已变化"); return result; },
      setThumbnailEdges:function (first, last) { owner.setThumbnailEdges(first, last); },
      select:function (id) { if (!handle || !handle.dialog.open || busy || !live()) return;
        var target = owner.viewerFocusTarget(id);
        if (target) { pending = target; protect(target); handle.setAsset(target.dataset.assetId, {mediaType: target.dataset.mediaType}); } },
      changed:function (id, viewer) { handle = viewer;
        if (pending && String(pending.dataset.assetId) === String(id)) { tile = pending; pending = null; }
        else if (!tile || String(tile.dataset.assetId) !== String(id)) invalid = true;
        protect(tile); update(); },
      current:function () { return tile; }, dispose:function () { epoch += 1; handle = null; busy = false; }
    };
  }

  function renderPhotoCollectionTile(asset, cid, owner, bindingInstance, bindingRevision) {
    var tile = element("div", "card-tile"); tile.dataset.assetId = String(asset.asset_id); tile.dataset.mediaType = asset.media_type || "";
    var open = element("button", "collection-asset-open"); open.type = "button";
    if (window.AIPhotoInfo && window.AIPhotoInfo.wholeCard) window.AIPhotoInfo.wholeCard(tile, open);
    var thumb = element("img", "thumbnail"); thumb.src = API + "/assets/" + encodeURIComponent(asset.asset_id) + "/thumbnail?verify_original=0";
    thumb.alt = "照片 #" + asset.asset_id; thumb.loading = "lazy";
    open.appendChild(window.AIPhotoInfo && window.AIPhotoInfo.thumbnailFrame ? window.AIPhotoInfo.thumbnailFrame(thumb, asset) : thumb);
    open.appendChild(element("span", "tile-label card-time", cardPhotoTime(asset)));
    open.appendChild(element("small", "tile-label", "收录编号 " + asset.collection_position));
    if (window.PhotoTimeline) open.appendChild(window.PhotoTimeline.locationNode(asset, "collection-location"));
    open.addEventListener("click", function () {
      if (!window.AIPhotoInfo) return;
      var valid = function () { var current = state.photoCollections.collection; return state.currentView === "photoCollection" &&
        state.photoCollections.windowMount === owner && current && Number(state.photoCollections.collectionId) === cid &&
        current.instance_token === bindingInstance && Number(current.revision) === bindingRevision; };
      var navigation = collectionWindowNavigation(owner, tile, valid);
      state.photoCollections.windowViewerTile = tile;
      window.AIPhotoInfo.open(String(asset.asset_id), {mediaType:asset.media_type,title:"查看照片", alt:"照片 #" + asset.asset_id,
        navigation:navigation, onAssetChange:function (id, viewer) { navigation.changed(id, viewer); },
        onFavoriteChanged:function (_id, result) { if (window.PhotoFavorites) window.PhotoFavorites.applyChange(els.photoCollectionAssets, result); },
        onClose:function () { var last = navigation.current(), stillValid = valid(); navigation.dispose();
          state.photoCollections.windowViewerTile = null;
          if (stillValid && last && last.isConnected !== false && String(last.dataset.assetId) !== String(asset.asset_id)) {
            last.scrollIntoView({block:"center", inline:"nearest"});
            recheckPhotoReturn({viewerFocusTarget:function () { return last; }}, last.dataset.assetId, true, valid);
          }
          owner.schedule();
        }});
    });
    tile.appendChild(open);
    var remove = element("button", "collection-asset-remove", "移出此合集"); remove.type = "button";
    remove.addEventListener("click", function () {
      var collection = state.photoCollections.collection;
      request("/photo-collections/" + encodeURIComponent(cid) + "/members/batch", {method:"POST", body:{
        action:"remove", asset_ids:[Number(asset.asset_id)], instance_token:collection.instance_token,
        expected_revision:Number(collection.revision)
      }}).then(function (change) {
        state.photoCollections.collection = change.body.collection; state.photoCollections.memberCursor = null;
        loadPhotoCollectionAssets(false);
      }).catch(function (failure) { showCollectionFailure(failure, els.photoCollectionDetailStatus); });
    });
    tile.appendChild(remove);
    if (window.PhotoFavorites) tile.appendChild(window.PhotoFavorites.button(asset.asset_id));
    return tile;
  }

  function loadPhotoCollectionAssets(append, viewerRequest) {
    var cid = Number(state.photoCollections.collectionId);
    if (!Number.isSafeInteger(cid) || cid < 1) return Promise.resolve(false);
    if (append) return state.photoCollections.windowMount ? state.photoCollections.windowMount.loadMore() : Promise.resolve(false);
    var version = ++state.photoCollections.requestVersion;
    if (state.photoCollections.windowMount) state.photoCollections.windowMount.dispose();
    state.photoCollections.windowMount = null; state.photoCollections.windowViewerTile = null;
    var detail = state.photoCollections.collection;
    var ready = detail ? Promise.resolve({body:{collection:detail}}) : request("/photo-collections/" + cid);
    return ready.then(function (detailResult) {
      if (version !== state.photoCollections.requestVersion || state.currentView !== "photoCollection") return false;
      var collection = detailResult.body.collection; state.photoCollections.collection = collection;
      var bindingInstance = collection.instance_token, bindingRevision = Number(collection.revision), owner = null;
      els.photoCollectionTitle.textContent = collection.name + " · " + collection.member_count + " 项";
      updateSearchScopeAction();
      if (!window.PhotoWindow) throw new Error("照片浏览组件未加载，请刷新页面。");
      owner = window.PhotoWindow.create({host:els.photoCollectionAssets,
        isActive:function () { return state.currentView === "photoCollection" && state.photoCollections.detailMode === "list" && !state.photoCollections.windowViewerTile; },
        protectedNode:function () { return state.photoCollections.windowViewerTile; },
        fetchPage:function (params, signal) {
          var query = new URLSearchParams(params); query.set("instance_token", bindingInstance);
          return request("/photo-collections/" + cid + "/assets?" + query.toString(), {signal:signal}).then(function (result) { return result.body; });
        },
        validate:function (body) { return version === state.photoCollections.requestVersion && body.collection &&
          body.collection.instance_token === bindingInstance && Number(body.collection.revision) === bindingRevision; },
        renderAsset:function (asset) { return renderPhotoCollectionTile(asset, cid, owner, bindingInstance, bindingRevision); },
        onUpdate:function (body) {
          if (version !== state.photoCollections.requestVersion) return;
          if (window.PhotoFavorites) window.PhotoFavorites.mount(els.photoCollectionAssets);
          state.photoCollections.memberHasMore = Boolean(body.has_more);
          state.photoCollections.memberCursor = body.next_cursor || null;
          els.photoCollectionMore.hidden = true;
          els.photoCollectionDetailStatus.textContent = collection.member_count ? "按合集收录顺序显示。" : "这个合集还没有照片。";
          if (state.photoCollections.detailMode === "timeline") showPhotoCollectionMode("timeline");
        },
        onError:function (failure) { if (version !== state.photoCollections.requestVersion) return;
          if (failure.code) showCollectionFailure(failure, els.photoCollectionDetailStatus);
          else setStatus(els.photoCollectionDetailStatus, failure.message || "照片加载失败，请重试。", "error");
          els.photoCollectionMore.hidden = false; els.photoCollectionMore.textContent = "重新加载"; }
      });
      state.photoCollections.windowMount = owner; return owner.reset();
    }).catch(function (failure) { if (version === state.photoCollections.requestVersion) showCollectionFailure(failure, els.photoCollectionDetailStatus);
      if (viewerRequest && (failure.status === 409 || failure.status === 404)) return {viewerInvalid:true};
      return false;
    });
  }

  function showPhotoCollectionMode(mode) {
    var timeline = mode === "timeline";
    state.photoCollections.detailMode = timeline ? "timeline" : "list";
    els.photoCollectionAssets.hidden = timeline;
    els.photoCollectionMore.hidden = timeline || !state.photoCollections.windowMount || !state.photoCollections.windowMount.snapshot().blocked;
    if (!timeline && state.photoCollections.windowMount) state.photoCollections.windowMount.schedule();
    els.photoCollectionTimeline.hidden = !timeline;
    els.photoCollectionShowList.setAttribute("aria-pressed", String(!timeline));
    els.photoCollectionShowTimeline.setAttribute("aria-pressed", String(timeline));
    var orderControl = document.getElementById("photo-collection-order");
    if (orderControl) orderControl.value = timeline ? "timeline" : "list";
    if (!timeline && state.photoCollections.timelineMount) state.photoCollections.timelineMount.suspend();
    if (!timeline || !state.photoCollections.collection) return;
    if (state.photoCollections.timelineMount) state.photoCollections.timelineMount.resume();
    var collection = state.photoCollections.collection;
    var scope = {kind:"photo_collection", photo_collection_id:Number(collection.collection_id),
      photo_collection_instance:collection.instance_token, photo_collection_revision:Number(collection.revision)};
    if (!window.PhotoTimeline) {
      els.photoCollectionDetailStatus.textContent = "时间轴暂不可用，请刷新页面后重试。";
      return;
    }
    if (!state.photoCollections.timelineMount) {
      state.photoCollections.timelineMount = window.PhotoTimeline.mount({
        host:els.photoCollectionTimeline, scope:scope,
        adapter:{renderAsset:timelineRenderAsset, onOpen:function (item) {
          if (window.AIPhotoInfo) {
            var owner = state.photoCollections.timelineMount;
            var navigation = owner && owner.viewerNavigation ? owner.viewerNavigation(item) : null;
            var viewer = window.AIPhotoInfo.open(String(item.asset_id), {
              mediaType:item.media_type, title:"查看合集照片", alt:"照片 #" + item.asset_id, navigation:navigation || undefined,
              returnFocus:function (id) { return owner && owner.viewerFocusTarget ? owner.viewerFocusTarget(id) : null; },
              onFavoriteChanged:function (_id, result) { if (window.PhotoFavorites) window.PhotoFavorites.applyChange(els.photoCollectionTimeline, result); },
              onClose:function () { var last = navigation && navigation.current(), valid = navigation && navigation.valid();
                if (navigation) navigation.dispose();
                if (valid && last && state.photoCollections.timelineMount === owner) {
                  var restored = (owner.restoreViewerAsset || owner.setReturnAnchor)(last.asset_id, last.anchor);
                  if (window.PhotoTimeline.recheckReturn) window.PhotoTimeline.recheckReturn(owner, last.asset_id, restored, function () {
                    return state.photoCollections.timelineMount === owner && state.currentView === "photoCollection" &&
                      !(document.querySelector && document.querySelector("dialog.photo-viewer-dialog[open]"));
                  });
                }
              }
            });
            if (navigation) navigation.bind(viewer);
          }
        }},
      });
      state.photoCollections.timelineScope = JSON.stringify(scope);
    } else if (state.photoCollections.timelineScope !== JSON.stringify(scope)) {
      state.photoCollections.timelineScope = JSON.stringify(scope);
      state.photoCollections.timelineMount.setScope(scope);
    }
  }

  function openSearchModelFromHash(view, hash) {
    if (view !== "sources" || hash !== "#search-model-panel") return;
    var panel = document.getElementById("search-model-panel");
    if (!panel) return;
    panel.open = true;
    if (typeof panel.scrollIntoView === "function") panel.scrollIntoView({block:"start"});
  }

  function handleHash() {
    var detailsMatch = /^#\/asset\/(\d+)\/details$/.exec(String(location.hash || ""));
    if (detailsMatch) {
      if (state.detailViewer && state.detailViewer.dialog && state.detailViewer.dialog.open) {
        state.detailRouteTransition = true;
        state.detailViewer.close();
      }
      var sameDetailsRoute = state.detailRouteActive && state.detailAssetId === detailsMatch[1];
      state.detailRouteActive = true;
      state.detailAssetId = detailsMatch[1];
      if (!sameDetailsRoute) {
        var detailIntent = window.AIPhotoInfo && window.AIPhotoInfo.consumeDetailReturn
          ? window.AIPhotoInfo.consumeDetailReturn(detailsMatch[1]) : null;
        state.detailReturnIntent = detailIntent && !detailIntent.invalid ? detailIntent : null;
        state.detailReturnWarning = Boolean(detailIntent && detailIntent.invalid);
        if (state.detailReturnWarning) showNotice("原来源状态已失效或不可用；仍可查看当前照片，关闭后会安全返回照片页。");
      }
      if (!state.detailReturnIntent
          && window.history && window.history.replaceState && window.history.pushState
          && !(window.history.state && window.history.state.photoDetailsRoute)) {
        window.history.replaceState({ photoDetailsSafeHome: true }, "", "/");
        window.history.pushState({ photoDetailsRoute: true }, "", "/#/asset/" + encodeURIComponent(detailsMatch[1]) + "/details");
      }
      renderDetail(detailsMatch[1]);
      return;
    }
    var match = /^#\/asset\/(\d+)$/.exec(String(location.hash || ""));
    if (match) {
      state.detailRouteActive = true;
      if (!state.browse.returnContext) restoreBrowseReturn(match[1]);
      if (!window.AIPhotoInfo) { renderDetail(match[1]); return; }
      showView("browse");
      if (!state.detailViewer || !state.detailViewer.dialog.open) {
        state.detailViewer = window.AIPhotoInfo.open(match[1], {
          title: "查看照片", alt: "照片 #" + match[1],
          history: false,
          onOpenFullDetails: function (id) {
            state.detailRouteActive = false;
            return window.AIPhotoInfo.navigateToDetails(id, "home", "/", true);
          },
          onClose: function () {
            state.detailViewer = null;
            if (state.detailRouteTransition) { state.detailRouteTransition = false; return; }
            if (!state.detailRouteActive) return;
            state.detailRouteActive = false;
            var showedDetailReturnWarning = state.detailReturnWarning;
            state.detailReturnWarning = false;
            var detailReturn = window.AIPhotoInfo && window.AIPhotoInfo.consumeDetailReturn(match[1]);
            if (detailReturn && detailReturn.invalid) {
              showNotice("原来源状态已失效或不可用；已安全返回照片页。");
            }
            else if (showedDetailReturnWarning) showNotice("原来源状态已失效或不可用；已安全返回照片页。");
            if (detailReturn && !detailReturn.invalid && detailReturn.source !== "home") { window.location.replace(detailReturn.path); return; }
            if (detailReturn && !detailReturn.invalid && detailReturn.source === "home") {
              var returnUrl = new URL(detailReturn.path, window.location.origin);
              if (returnUrl.searchParams.get("view") === "memories") {
                state.memories.returnAnchor = {assetId:match[1], memoryType:returnUrl.searchParams.get("type"), year:returnUrl.searchParams.get("year")};
                window.history.replaceState({}, "", detailReturn.path);
                handleHash(); return;
              }
            }
            var fromSearch = false;
            try { fromSearch = window.sessionStorage.getItem(SEARCH_RETURN_SOURCE_KEY) === "search"; if (fromSearch) window.sessionStorage.removeItem(SEARCH_RETURN_SOURCE_KEY); } catch (_error) {}
            if (fromSearch) { window.location.href = "/search"; return; }
            if (!state.browse.returnContext && window.location.replace) { window.location.replace("/"); return; }
            clearHash();
            if (state.browse.returnContext) { state.browse.returnPending = true; restoreBrowsePosition(); clearBrowseReturn(); }
            showView("browse");
          }
        });
      }
      return;
    }
    if (state.detailRouteActive) {
      state.detailRouteActive = false;
      state.detailReturnIntent = null;
      state.detailReturnWarning = false;
      if (window.history && window.history.state && window.history.state.photoViewerKey) {
        showView("browse");
        return;
      }
      if (state.detailViewer && state.detailViewer.dialog.open) { state.detailViewer.close(); return; }
      if (state.browse.returnContext) {
        state.browse.returnPending = true;
        showView("browse");
        restoreBrowsePosition();
        clearBrowseReturn();
        return;
      }
    }
    var params = new URLSearchParams(String(location.search || ""));
    if (!location.hash) {
      try {
        var savedBrowse = JSON.parse(window.sessionStorage.getItem(BROWSE_RETURN_KEY) || "null");
        var expectedScope = params.get("view") === "favorites" ? "favorites" : "all";
        if (savedBrowse && savedBrowse.scope === expectedScope && Number.isFinite(Number(savedBrowse.savedAt)) && Date.now() - Number(savedBrowse.savedAt) < 30 * 60 * 1000) {
          restoreBrowseReturn(savedBrowse.assetId);
        }
      } catch (_error) {}
    }
    setBrowseScope(params.get("view") === "favorites" ? "favorites" : "all");
    var view = params.get("view");
    state.browse.memoryRange = view === "memories-all";
    state.browse.memoryEffective = state.browse.memoryRange && params.get("effective_time") === "1";
    if (!location.hash && !view && state.browse.scope === "all") {
      var savedRandom = readRandomBrowse();
      if (savedRandom && restoreRandomSnapshot(savedRandom)) state.browse.mode = "random";
    }
    if (view === "photo-collection") {
      state.photoCollections.collectionId = params.get("id");
      state.photoCollections.collection = null;
      state.photoCollections.memberCursor = null;
      showView("photoCollection");
    } else if (view === "photo-collections") {
      state.photoCollections.cursor = null;
      state.photoCollectionKind = params.get("kind") === "smart" ? "smart" : "ordinary";
      showView("photoCollections");
    } else if (view === "photo-smart-collection") {
      enterPhotoSmartCollection(params.get("id"));
      showView("photoSmartCollection");
    } else if (view === "themes" && window.TagAlbums) {
      showView("themes");
    } else if (view === "memories") {
      showView("memories");
    } else if (view === "memories-all") {
      state.browse.sourceId = "";
      state.browse.advanced = {};
      if (els.browseSource) els.browseSource.value = "";
      document.getElementById("browse-media-type").value = "all";
      state.browse.captureFrom = params.get("capture_from") || "";
      state.browse.captureTo = params.get("capture_to_exclusive") || "";
      state.browse.dateDraftDirty = false;
      els.browseCaptureFrom.value = ""; els.browseCaptureTo.value = "";
      state.browse.mode = "timeline";
      showView("browse");
      showBrowseMode("timeline");
      updateAdvancedSummary();
      if (params.get("memory_title")) text(els.browseTitle, params.get("memory_title") + " · 全部照片");
    } else {
      showView(view === "sources" ? "sources" : "browse");
      openSearchModelFromHash(view, String(location.hash || ""));
    }
  }

  //: The person page is only offered when the read layer it needs really exists in this
  //: catalog: the P3-05B schema (person controls, the widened operation log, the split
  //: vocabulary). Missing face models never hide it - browsing and curating the person data
  //: that already exists works without a model.
  function revealPersonsNav(body) {
    var link = document.getElementById("nav-persons");
    if (!link) {
      return;
    }
    var version = Number(body && body.schema_version);
    var usable =
      isFinite(version) && version >= 13 && String(body && body.schema_status) === "ok";
    link.hidden = !usable;
  }

  function probeCapabilities() {
    // Hidden-by-default navigation entry: it is revealed only when this catalog really
    // carries the person read layer (see revealPersonsNav).
    request("/capabilities/page")
      .then(function (result) {
        var body = result.body || {};
        if (state.detailReturnWarning) showNotice("原来源状态已失效或不可用；仍可查看当前照片，关闭后会安全返回照片页。");
        else clearNotice();
        revealPersonsNav(body);
        text(els.appMeta, window.AIPhotoTime.versionLabel(body));
      })
      .catch(function (failure) {
        if (failure.code === "SCHEMA_TOO_NEW") {
          showNotice(
            "图库的 schema 版本高于本程序支持的版本（" +
              failure.code +
              "）。请升级程序或改用匹配的数据目录；本页面不会显示空图库来误导你。" +
              "（请求编号 " +
              (failure.request_id || "无") +
              "）"
          );
          return;
        }
        if (failure.status !== 401) {
          text(els.appMeta, "读取程序能力失败：" + describe(failure));
        }
      });
  }

  function boot() {
    window.addEventListener("photo-tags-changed", photoSmartTagsChanged);
    els = {
      appMeta: document.getElementById("app-meta"),
      searchScopeAction: document.getElementById("global-search-scope"),
      notice: document.getElementById("notice"),
      main: document.getElementById("main"),
      sourcesList: document.getElementById("sources-list"),
      sourcesStatus: document.getElementById("sources-status"),
      refreshLibrary: document.getElementById("refresh-library"),
      buildAllLibrary: document.getElementById("build-all-library"),
      buildGlobalLibrary: document.getElementById("build-global-library"),
      storageSummary: document.getElementById("storage-summary"),
      storageMaintenancePreview: document.getElementById("storage-maintenance-preview"),
      storageBackupDirectory: document.getElementById("storage-backup-directory"),
      storageBackupStatus: document.getElementById("storage-backup-status"),
      libraryRetentionStatus: document.getElementById("library-retention-status"),
      libraryRetentionAnomalies: document.getElementById("library-retention-anomalies"),
      libraryRetentionMore: document.getElementById("library-retention-more"),
      libraryRetentionAutomatic: document.getElementById("library-retention-automatic"),
      libraryRetentionCleanup: document.getElementById("library-retention-cleanup"),
      refreshStatus: document.getElementById("refresh-status"),
      sourceForm: document.getElementById("source-form"),
      sourceFormError: document.getElementById("source-form-error"),
      sourceName: document.getElementById("source-name"),
      sourceRoot: document.getElementById("source-root"),
      browseStatus: document.getElementById("browse-status"),
      browseTimeline: document.getElementById("browse-timeline"),
      browseListView: document.getElementById("browse-list-view"),
      browseShowTimeline: document.getElementById("browse-show-timeline"),
      browseShowRandom: document.getElementById("browse-show-random"),
      browseRandomControls: document.getElementById("browse-random-controls"),
      browseRandomSize: document.getElementById("browse-random-size"),
      browseRandomNext: document.getElementById("browse-random-next"),
      browseRandomCount: document.getElementById("browse-random-count"),
      browseRandomState: document.getElementById("browse-random-state"),
      browseTitle: document.getElementById("view-browse-title"),
      browseTimePolicy: document.getElementById("browse-time-policy"),
      browseModeControls: document.getElementById("browse-mode-controls"),
      browseControls: document.getElementById("browse-controls"),
      browseListFilters: document.getElementById("browse-list-filters"),
      browseTimelineNote: document.getElementById("browse-timeline-note"),
      browseScope: document.getElementById("browse-scope"),
      browseScopeName: document.getElementById("browse-scope-name"),
      browseSource: document.getElementById("browse-source"),
      browseCaptureFrom: document.getElementById("browse-capture-from"),
      browseCaptureTo: document.getElementById("browse-capture-to"),
      assetGrid: document.getElementById("asset-grid"),
      favoritesOrderLabel: document.getElementById("favorites-order-label"),
      favoritesOrder: document.getElementById("favorites-order"),
      photoSelectionWrap: document.getElementById("photo-selection"),
      photoSelectionToggle: document.getElementById("photo-select-toggle"),
      photoSelectionToolbar: document.getElementById("photo-selection-toolbar"),
      photoSelectionCount: document.getElementById("photo-selection-count"),
      photoSelectAll: document.getElementById("photo-select-all"),
      photoSelectInvert: document.getElementById("photo-select-invert"),
      photoSelectClear: document.getElementById("photo-select-clear"),
      photoSelectAdd: document.getElementById("photo-select-add"),
      photoSelectRemove: document.getElementById("photo-select-remove"),
      loadMore: document.getElementById("load-more"),
      favoritesReload: document.getElementById("favorites-reload"),
      gridSentinel: document.getElementById("grid-sentinel"),
      detailBody: document.getElementById("detail-body"),
      photoCollectionsList: document.getElementById("photo-collections-list"),
      photoCollectionsStatus: document.getElementById("photo-collections-status"),
      photoCollectionsMore: document.getElementById("photo-collections-more"),
      photoCollectionCreate: document.getElementById("photo-collection-create-panel"),
      photoCollectionsTabOrdinary: document.getElementById("photo-collections-tab-ordinary"),
      photoCollectionsTabSmart: document.getElementById("photo-collections-tab-smart"),
      photoSmartCollectionsPanel: document.getElementById("photo-smart-collections-panel"),
      photoSmartCollectionsList: document.getElementById("photo-smart-collections-list"),
      photoSmartCollectionsStatus: document.getElementById("photo-smart-collections-status"),
      photoSmartCollectionsMore: document.getElementById("photo-smart-collections-more"),
      photoSmartDetailTitle: document.getElementById("photo-smart-detail-title"),
      photoSmartRuleSummary: document.getElementById("photo-smart-rule-summary"),
      photoSmartDetailStatus: document.getElementById("photo-smart-detail-status"),
      photoSmartAssets: document.getElementById("photo-smart-assets"),
      photoSmartSentinel: document.getElementById("photo-smart-sentinel"),
      photoSmartReloadResults: document.getElementById("photo-smart-reload-results"),
      photoSmartMore: document.getElementById("photo-smart-more"),
      photoSmartRefresh: document.getElementById("photo-smart-refresh"),
      photoSmartSaveStatic: document.getElementById("photo-smart-save-static"),
      photoSmartShowResults: document.getElementById("photo-smart-show-results"),
      photoSmartShowExclusions: document.getElementById("photo-smart-show-exclusions"),
      photoSmartOrder: document.getElementById("photo-smart-order"),
      photoSmartReplaceRule: document.getElementById("photo-smart-replace-rule"),
      photoSmartDelete: document.getElementById("photo-smart-delete"),
      photoCollectionTitle: document.getElementById("photo-collection-detail-title"),
      photoCollectionDetailStatus: document.getElementById("photo-collection-detail-status"),
      photoCollectionAssets: document.getElementById("photo-collection-assets"),
      photoCollectionMore: document.getElementById("photo-collection-more"),
      photoCollectionTimeline: document.getElementById("photo-collection-timeline"),
      photoCollectionShowList: document.getElementById("photo-collection-show-list"),
      photoCollectionShowTimeline: document.getElementById("photo-collection-show-timeline"),
      photoCollectionSearch: document.getElementById("photo-collection-search"),
      memoriesStatus: document.getElementById("memories-status"),
      memoriesRetry: document.getElementById("memories-retry"),
      memoriesSwitcher: document.getElementById("memories-switcher"),
      memoriesSectionDay: document.getElementById("memories-section-day"),
      memoriesSectionMonth: document.getElementById("memories-section-month"),
      memoriesSectionDescription: document.getElementById("memories-section-description"),
      memoriesCards: document.getElementById("memories-cards"),
      memoriesList: document.getElementById("memories-list"),
      memoriesPreview: document.getElementById("memories-preview"),
      memoriesPreviewTitle: document.getElementById("memories-preview-title"),
      memoriesAssets: document.getElementById("memories-assets"),
      memoriesBack: document.getElementById("memories-back"),
      memoriesViewAll: document.getElementById("memories-view-all"),
      memoriesSave: document.getElementById("memories-save"),
      navButtons: document.querySelectorAll(".nav-button"),
      views: {
        sources: document.getElementById("view-sources"),
        browse: document.getElementById("view-browse"),
        detail: document.getElementById("view-detail"),
        photoCollections: document.getElementById("view-photo-collections"),
        photoCollection: document.getElementById("view-photo-collection"),
        photoSmartCollection: document.getElementById("view-photo-smart-collection"),
        memories: document.getElementById("view-memories"),
        themes: document.getElementById("view-themes"),
      },
    };

    if (window.PhotoScrollPager) state.photoSmart.pager = window.PhotoScrollPager.create({
      sentinel:els.photoSmartSentinel, button:els.photoSmartMore,
      canLoad:photoSmartPageAvailable, load:function () { return loadPhotoSmartAssets(true); },
      loadLabel:"加载更多", retryLabel:"重试加载"
    });

    if (window.PhotoBatchSelect) state.browse.photoSelection = window.PhotoBatchSelect.create(els.views.browse, {
      toggle: els.photoSelectionToggle, toolbar: els.photoSelectionToolbar, count: els.photoSelectionCount,
      all: els.photoSelectAll, invert: els.photoSelectInvert, clear: els.photoSelectClear,
      add: els.photoSelectAdd, remove: els.photoSelectRemove,
    }, function (body) {
      els.photoSelectionCount.textContent = (body.is_favorite ? "已加入收藏 " : "已取消收藏 ") + body.changed + " 张，" + body.unchanged + " 张已是目标状态。";
      if (state.browse.scope === "favorites" && !body.is_favorite) loadBrowse(true);
    }, {subtree: true, observeElements: [els.assetGrid, els.browseTimeline], onSelectionChange: trackBrowseSelection,
      selectionHint: function () {
        if (state.browse.scope === "favorites") return "更改排序或用日期条跳转会清空选择";
        return "切换浏览模式、来源或筛选范围会清空选择";
      },
      invalidateRoots: [els.assetGrid, els.browseTimeline], currentItems: function () {
      if (state.browse.scope !== "favorites" && (state.browse.mode === "timeline" || state.browse.mode === "folder"))
        return Array.from(els.browseTimeline.querySelectorAll(".photo-timeline__item[data-asset-id]"));
      return Array.from(els.assetGrid.children).flatMap(function (item) {
        if (item.classList.contains("photo-window-page")) {
          var list = item.querySelector(".photo-window-items"); return Array.from(list ? list.children : item.children);
        }
        return [item];
      }).filter(function (item) { return item.dataset && item.dataset.assetId; });
    }});

    if (window.TagAlbums) window.TagAlbums.init({renderAsset:timelineRenderAsset, request:request, isActive:function () { return state.currentView === "themes"; }});

    bindBrowseSearch();

    els.navButtons.forEach(function (button) {
      button.addEventListener("click", function () {
        clearHash();
        state.detailRouteActive = false;
        clearBrowseReturn();
        showView(button.dataset.view);
      });
    });
    function returnFromDetail() {
      if (!state.detailRouteActive || !state.detailAssetId) return;
      if (state.detailReturnIntent && window.AIPhotoInfo && window.AIPhotoInfo.restoreDetailReturn) {
        window.AIPhotoInfo.restoreDetailReturn(state.detailAssetId, state.detailReturnIntent);
      }
      window.location.replace("/#/asset/" + encodeURIComponent(state.detailAssetId));
    }
    document.getElementById("detail-back").addEventListener("click", returnFromDetail);
    document.addEventListener("keydown", function (event) {
      if (event.key !== "Escape" || !state.detailRouteActive || event.defaultPrevented) return;
      if (event.target && event.target.closest && event.target.closest("dialog[open]")) return;
      event.preventDefault();
      returnFromDetail();
    });
    document.getElementById("photo-collection-create").addEventListener("submit", function (event) {
      event.preventDefault();
      var input = document.getElementById("photo-collection-name");
      request("/photo-collections", {method:"POST", body:{name:input.value, create_request_id:window.crypto.randomUUID()}})
        .then(function () { input.value = ""; els.photoCollectionCreate.open = false; loadPhotoCollections(false); })
        .catch(function (failure) { showCollectionFailure(failure, els.photoCollectionsStatus); });
    });
    els.photoCollectionShowList.addEventListener("click", function () { showPhotoCollectionMode("list"); });
    els.photoCollectionShowTimeline.addEventListener("click", function () { showPhotoCollectionMode("timeline"); });
    var photoCollectionOrder = document.getElementById("photo-collection-order");
    if (photoCollectionOrder) photoCollectionOrder.addEventListener("change", function () { showPhotoCollectionMode(this.value); });
    els.photoCollectionSearch.addEventListener("click", function () {
      updateSearchScopeAction();
      if (!els.searchScopeAction.hidden) els.searchScopeAction.click();
    });
    document.getElementById("memories-mode-cards").addEventListener("click", function () { setMemoryMode("cards"); });
    document.getElementById("memories-mode-timeline").addEventListener("click", function () { setMemoryMode("timeline"); });
    if (window.PhotoMemoriesUI && window.PhotoMemoriesUI.themePanel) memoryThemePanel = window.PhotoMemoriesUI.themePanel(document.getElementById("memories-themes"), document.getElementById("memories-themes-content"));
    els.memoriesSectionDay.addEventListener("click", function () { setMemorySection("day"); });
    els.memoriesSectionMonth.addEventListener("click", function () { setMemorySection("month"); });
    document.getElementById("memories-section-events").addEventListener("click", function () { setMemorySection("events"); });
    els.memoriesRetry.addEventListener("click", function () {
      var current = state.memories.preview || state.memories.previewTarget;
      if (current) loadMemoryPreview(current.memory_type, current.year, true);
      else {
        state.memories.restarted = false;
        state.memories.actionMessage = false;
        loadMemoryCards(Boolean(state.memories.retryAppend));
      }
    });
    els.memoriesBack.addEventListener("click", function (event) {
      event.preventDefault();
      if (window.history.state && window.history.state.memoryPreview) window.history.back();
      else window.location.assign(els.memoriesBack.href || "/?view=memories");
    });
    els.memoriesViewAll.addEventListener("click", function () {
      var preview = state.memories.preview;
      if (preview) navigateMemoryRange(preview);
    });
    els.memoriesSave.addEventListener("click", function () {
      var preview = state.memories.preview;
      if (preview) saveMemoryCollection(preview, function () { return state.memories.preview === preview && state.currentView === "memories"; });
    });
    els.photoCollectionsMore.addEventListener("click", function () { loadPhotoCollections(true); });
    els.photoCollectionMore.addEventListener("click", function () {
      state.photoCollections.collection = null; loadPhotoCollectionAssets(false);
    });
    els.photoCollectionsTabOrdinary.addEventListener("click", function () {
      state.photoCollections.cursor = null; loadPhotoCollections(false);
    });
    els.photoCollectionsTabSmart.addEventListener("click", function () {
      state.photoSmart.cursor = null; loadPhotoSmartCollections(false);
    });
    els.photoSmartCollectionsMore.addEventListener("click", function () { loadPhotoSmartCollections(true); });
    els.photoSmartReloadResults.addEventListener("click", function () {
      loadPhotoSmartAssets(false, true);
    });
    els.photoSmartShowResults.addEventListener("click", function () {
      resetPhotoSmartView("results", state.photoSmart.order);
      els.photoSmartShowResults.setAttribute("aria-pressed", "true");
      els.photoSmartShowExclusions.setAttribute("aria-pressed", "false");
      loadPhotoSmartAssets(false);
    });
    els.photoSmartShowExclusions.addEventListener("click", function () {
      resetPhotoSmartView("excluded", state.photoSmart.order);
      els.photoSmartShowResults.setAttribute("aria-pressed", "false");
      els.photoSmartShowExclusions.setAttribute("aria-pressed", "true");
      loadPhotoSmartAssets(false);
    });
    els.photoSmartOrder.addEventListener("change", function () {
      if (state.photoSmart.view === "excluded") { syncSmartOrder(); return; }
      if (state.photoSmart.collection && state.photoSmart.collection.execution_kind === "FILTER") {
        state.photoSmart.order = "effective_desc"; els.photoSmartOrder.value = "effective_desc"; return;
      }
      resetPhotoSmartView(state.photoSmart.view, els.photoSmartOrder.value === "effective_desc" ? "effective_desc" : "rank");
      loadPhotoSmartAssets(false);
    });
    els.photoSmartSaveStatic.addEventListener("click", function () {
      var collection = state.photoSmart.collection;
      if (!collection || collection.freshness === "TAG_UNAVAILABLE") return;
      var confirmStale = false, confirmTruncated = false, confirmIndexing = false;
      var mustConfirmStale = ["STALE", "REFRESHING"].indexOf(collection.freshness) >= 0;
      var ask = function (needed, title, message) {
        return needed ? window.AIPhotoInfo.actionDialog({kind:"confirm", title:title, message:message,
          confirmLabel:"继续另存"}) : Promise.resolve(true);
      };
      ask(mustConfirmStale, "保存上次结果", "排名候选尚未更新。保存前会按当前筛选范围和排除记录复核。")
        .then(function (ok) {
          if (!ok) return false;
          confirmStale = mustConfirmStale;
          return ask(Boolean(collection.truncated), "保存可能截断的候选", "候选最多 5000 张且可能还有其他照片。")
            .then(function (confirmed) { confirmTruncated = Boolean(collection.truncated && confirmed); return confirmed; });
        }).then(function (ok) {
          if (!ok) return false;
          return ask(Boolean(collection.indexing), "索引仍在更新", "将保存当前已发布并经当前范围复核的候选。")
            .then(function (confirmed) { confirmIndexing = Boolean(collection.indexing && confirmed); return confirmed; });
        }).then(function (ok) {
          if (!ok) return;
          els.photoSmartSaveStatic.disabled = true;
          return request("/photo-smart-collections/" + encodeURIComponent(collection.smart_id) + "/save-static", {
            method:"POST", body:{instance_token:collection.instance_token,
              expected_revision:Number(collection.revision), name:collection.name + "（静态副本）",
              create_request_id:window.crypto.randomUUID(), order:state.photoSmart.order, confirm_stale:confirmStale,
              confirm_truncated:confirmTruncated, confirm_indexing:confirmIndexing}
          }).then(function (result) {
            els.photoSmartDetailStatus.textContent = "已另存为普通合集；智能规则与排除记录保持不变。";
            window.location.href = "/?view=photo-collection&id=" + encodeURIComponent(result.body.collection.collection_id);
          });
        }).catch(function (failure) {
          showCollectionFailure(failure, els.photoSmartDetailStatus);
          els.photoSmartSaveStatic.disabled = false;
        });
    });
    els.photoSmartRefresh.addEventListener("click", function () {
      var collection = state.photoSmart.collection;
      if (!collection || collection.execution_kind === "FILTER" || collection.freshness === "TAG_UNAVAILABLE") return;
      var contextKey = photoSmartContextKey();
      els.photoSmartRefresh.disabled = true;
      requestPhotoSmartRefresh(collection, true, contextKey).then(function () {
        if (contextKey === photoSmartContextKey() && !state.photoSmart.refreshObserverKey) els.photoSmartRefresh.disabled = false;
      });
    });
    els.photoSmartDelete.addEventListener("click", function () {
      var collection = state.photoSmart.collection;
      if (!collection) return;
      window.AIPhotoInfo.actionDialog({kind:"confirm", title:"删除智能合集", message:"删除规则、人工排除与候选缓存？照片文件不会删除。", confirmLabel:"删除"})
        .then(function (ok) {
          if (!ok) return;
          return request("/photo-smart-collections/" + encodeURIComponent(collection.smart_id), {method:"DELETE", body:{
            instance_token:collection.instance_token, expected_revision:Number(collection.revision)
          }}).then(function () { window.location.href = "/?view=photo-collections&kind=smart"; });
        }).catch(function (failure) { showCollectionFailure(failure, els.photoSmartDetailStatus); });
    });
    els.photoSmartReplaceRule.addEventListener("click", function () {
      var collection = state.photoSmart.collection;
      if (!collection) return;
      window.sessionStorage.setItem("photo-smart-replace-target", JSON.stringify({
        smart_id:collection.smart_id, instance_token:collection.instance_token,
        expected_revision:collection.revision, name:collection.name
      }));
      window.location.href = "/search";
    });
    els.favoritesReload.addEventListener("click", function () { loadBrowse(true); });
    els.favoritesOrder.addEventListener("change", function () {
      state.browse.favoritesOrder = els.favoritesOrder.value === "effective_desc" ? "effective_desc" : "recent";
      loadBrowse(true);
    });
    els.browseShowTimeline.addEventListener("click", function () { showBrowseMode("timeline"); });
    document.getElementById("browse-timeline-retry").addEventListener("click", function () { window.location.reload(); });
    els.browseShowRandom.addEventListener("click", function () { showBrowseMode("random"); });
    document.getElementById("browse-show-folder").addEventListener("click", function () { showBrowseMode("folder"); });
    document.getElementById("browse-folder-up").addEventListener("click", function () {
      var parts = state.browse.folder.path.split("\\"); parts.pop(); state.browse.folder.path = parts.join("\\"); showBrowseMode("folder");
    });
    document.getElementById("browse-folder-more").addEventListener("click", function () { renderFolders(Boolean(state.browse.folder.cursor)); });
    document.getElementById("browse-folder-recursive").addEventListener("change", function () { state.browse.folder.recursive = this.checked; showBrowseMode("folder"); });
    els.browseRandomSize.addEventListener("change", function () {
      var size = Math.floor(Number(els.browseRandomSize.value));
      if (!Number.isFinite(size)) size = 300;
      size = Math.max(1, Math.min(1000, size));
      els.browseRandomSize.value = String(size);
      state.browse.random.batchSize = size;
      persistRandomBrowse();
    });
    els.browseRandomNext.addEventListener("click", function () { requestNextRandomBatch(); });
    function describeBrowseSource() {
      var selected = els.browseSource.selectedOptions[0];
      els.browseSource.title = selected ? selected.textContent : "";
    }
    els.browseSource.addEventListener("pointerenter", describeBrowseSource);
    els.browseSource.addEventListener("focus", describeBrowseSource);
    els.browseSource.addEventListener("change", function () {
      describeBrowseSource();
      cancelAdvancedFilterTimer();
      if (state.browse.photoSelection) state.browse.photoSelection.reset();
      state.browse.sourceId = els.browseSource.value;
      if (state.browse.mode === "folder") state.browse.folder.path = "";
      updateAdvancedSummary();
      updateSearchScopeAction();
      if (state.browse.mode === "timeline" || state.browse.mode === "folder") {
        var contextLocate = Boolean(state.browse.contextIntent); state.browse.contextStarting = contextLocate;
        showBrowseMode(state.browse.mode); state.browse.contextStarting = false; if (contextLocate) locateContextBrowse();
      }
      else if (state.browse.mode === "random") {
        resetRandomForSource();
        startRandomBatch(false);
      }
      else loadBrowse(true);
    });
    document.getElementById("clear-browse-source").addEventListener("click", function () {
      cancelAdvancedFilterTimer();
      if (state.browse.photoSelection) state.browse.photoSelection.reset();
      state.browse.sourceId = "";
      if (state.browse.mode === "folder") state.browse.folder.path = "";
      els.browseSource.value = "";
      updateAdvancedSummary();
      updateSearchScopeAction();
      if (state.browse.mode === "timeline" || state.browse.mode === "folder") {
        var contextLocate = Boolean(state.browse.contextIntent); state.browse.contextStarting = contextLocate;
        showBrowseMode(state.browse.mode); state.browse.contextStarting = false; if (contextLocate) locateContextBrowse();
      }
      else if (state.browse.mode === "random") {
        resetRandomForSource();
        startRandomBatch(false);
      }
      else loadBrowse(true);
    });
    document.getElementById("browse-media-type").addEventListener("change", function () {
      cancelAdvancedFilterTimer();
      if (this.value === "photo") {
        ["video-codec", "resolution"].forEach(function (name) { document.getElementById("browse-" + name).value = "all"; });
        ["duration-min", "duration-max"].forEach(function (name) { document.getElementById("browse-" + name).value = ""; });
        state.browse.advanced = {}; updateAdvancedSummary();
      }
      if (this.value === "all" && Object.keys(state.browse.advanced).length) this.value = "video";
      updateAdvancedSummary();
      if (state.browse.photoSelection) state.browse.photoSelection.reset();
      state.browse.returnPending = false;
      state.browse.timelineReturnAnchor = "";
      state.browse.returnAssetId = "";
      state.browse.loaded = false;
      resetRandomForSource();
      if (state.browse.timelineMount) {
        state.browse.timelineMount.dispose();
        state.browse.timelineMount = null;
        state.browse.timelineScope = "";
      }
      if (state.browse.mode === "timeline" || state.browse.mode === "folder") {
        var contextLocate = Boolean(state.browse.contextIntent); state.browse.contextStarting = contextLocate;
        showBrowseMode(state.browse.mode); state.browse.contextStarting = false; if (contextLocate) locateContextBrowse();
      }
      else if (state.browse.mode === "random") startRandomBatch(false);
      else loadBrowse(true);
    });
    document.getElementById("browse-filter-clear").addEventListener("click", function () {
      if (state.browse.contextIntent && state.browse.contextIntent.kind !== "folder") return;
      var hadAdvanced = Boolean(state.browse.captureFrom || state.browse.captureTo || Object.keys(state.browse.advanced).length);
      cancelAdvancedFilterTimer();
      if (state.browse.photoSelection) state.browse.photoSelection.reset();
      state.browse.returnPending = false; state.browse.timelineReturnAnchor = "";
      state.browse.sourceId = ""; els.browseSource.value = "";
      document.getElementById("browse-media-type").value = "all";
      updateSearchScopeAction();
      if (state.browse.mode === "random") {
        state.browse.captureFrom = ""; state.browse.captureTo = ""; state.browse.advanced = {};
        state.browse.dateDraftDirty = false;
        els.browseCaptureFrom.value = ""; els.browseCaptureTo.value = "";
        ["video-codec", "resolution"].forEach(function (name) { document.getElementById("browse-" + name).value = "all"; });
        ["duration-min", "duration-max"].forEach(function (name) { document.getElementById("browse-" + name).value = ""; });
        updateAdvancedSummary(); resetRandomForSource(); startRandomBatch(false);
      } else {
        applyAdvancedFilters(true);
        if (!hadAdvanced) { updateAdvancedSummary(); showBrowseMode("timeline"); }
      }
    });
    ["browse-video-codec", "browse-resolution"].forEach(function (id) {
      document.getElementById(id).addEventListener("change", function () { applyAdvancedFilters(false); });
    });
    [els.browseCaptureFrom, els.browseCaptureTo].forEach(function (input) {
      input.addEventListener("input", function () { state.browse.dateDraftDirty = true; cancelAdvancedFilterTimer(); });
      input.addEventListener("change", function () { applyAdvancedFilters(false); });
    });
    ["browse-duration-min", "browse-duration-max"].forEach(function (id) {
      var input = document.getElementById(id);
      input.addEventListener("input", function () {
        cancelAdvancedFilterTimer();
        advancedFilterTimer = window.setTimeout(function () {
          advancedFilterTimer = null;
          if (state.currentView === "browse" && state.browse.mode === "timeline") applyAdvancedFilters(false);
        }, 500);
      });
      input.addEventListener("change", function () { applyAdvancedFilters(false); });
    });
    state.browse.pager = window.PhotoScrollPager ? window.PhotoScrollPager.create({
      sentinel: els.gridSentinel,
      button: els.loadMore,
      loadLabel: "加载更多",
      retryLabel: "重试加载",
      canLoad: function () {
        return state.browse.scope !== "favorites" && !els.views.browse.hidden && !els.browseListView.hidden &&
          (state.browse.mode === "list" || state.browse.mode === "random") && !state.detailRouteActive &&
          !(state.detailViewer && state.detailViewer.dialog && state.detailViewer.dialog.open) &&
          document.visibilityState !== "hidden" && !state.browse.loading && !state.browse.random.loading &&
          (state.browse.mode === "random" ? state.browse.random.hasMore :
            (state.browse.hasMore && Boolean(state.browse.cursor)));
      },
      load: function () { return state.browse.mode === "random" ? loadRandomPage(false) : loadBrowse(false); },
    }) : null;
    if (state.browse.pager) state.browse.pager.setEnabled(false);
    els.sourceForm.addEventListener("submit", submitSource);
    els.refreshLibrary.addEventListener("click", function () {
      refreshLibrary(null, "refresh");
    });
    els.buildAllLibrary.addEventListener("click", continueCheckedBuild);
    els.buildGlobalLibrary.addEventListener("click", function () { refreshLibrary(null, "build"); });
    document.getElementById("build-status-retry").addEventListener("click", retryBuildStatus);
    document.getElementById("storage-summary-refresh").addEventListener("click", loadStorageSummary);
    document.getElementById("storage-deep-check").addEventListener("click", runStorageDeepCheck);
    var perfTools = document.getElementById("storage-search-perf");
    var perfFrame = document.getElementById("storage-search-perf-frame");
    if (perfTools && perfFrame) perfTools.addEventListener("toggle", function () {
      if (perfTools.open && !perfFrame.getAttribute("src")) perfFrame.setAttribute("src", "/search?performance_test=1");
    });
    document.getElementById("storage-maintenance-refresh").addEventListener("click", loadStorageMaintenance);
    document.getElementById("storage-maintenance-confirm").addEventListener("click", confirmStorageMaintenance);
    document.querySelectorAll('input[name="storage-maintenance-operation"]').forEach(function (input) { input.addEventListener("change", updateStorageMaintenanceConfirm); });
    document.getElementById("storage-maintenance-cancel").addEventListener("click", cancelStorageMaintenance);
    document.getElementById("storage-backup-save").addEventListener("click", saveStorageBackupDirectory);
    document.getElementById("storage-backup-create").addEventListener("click", createManualStorageBackup);
    document.getElementById("library-retention-refresh").addEventListener("click", function () { loadLibraryRetention(true); });
    els.libraryRetentionCleanup.addEventListener("click", function () { startLibraryRetentionCleanup(); });
    document.getElementById("library-retention-items").addEventListener("click", function (event) {
      var button = event.target.closest("[data-retention-asset]");
      if (button) { startLibraryRetentionCleanup(Number(button.dataset.retentionAsset)); return; }
      var sync = event.target.closest("[data-retention-sync]");
      if (sync) {
        var ids = sync.dataset.retentionSync.split(",").map(Number).filter(function (id) { return Number.isSafeInteger(id) && id > 0; });
        if (ids.length) refreshLibrary(ids, "refresh", function (accepted) {
          if (!accepted) { setStatus(els.libraryRetentionStatus, "同步未确认，请检查图库任务后重试。", "error"); return; }
          state.retentionSyncPending = true;
          setStatus(els.libraryRetentionStatus, "正在同步相关来源；完成后会重新检查，不会自动清理新候选。");
        });
      }
    });
    els.libraryRetentionAutomatic.addEventListener("change", setLibraryRetentionAutomatic);
    els.libraryRetentionAnomalies.addEventListener("click", function (event) {
      var button = event.target.closest('[data-retention-anomaly="resolve"]');
      if (!button || !window.confirm("确认已经检查该来源扫描结果？解除保护不会清理任何数据；之后仍需该来源和其他相关来源重新成功扫描，观察期从重新确认时开始。")) return;
      request("/storage/library-retention/anomalies/" + encodeURIComponent(button.dataset.sourceId) + "/" + encodeURIComponent(button.dataset.scanId) + "/resolve", { method: "POST", body: {} })
        .then(function () { return loadLibraryRetention(true); })
        .catch(function (failure) { setStatus(els.libraryRetentionStatus, "确认来源异常失败：" + describe(failure), "error"); });
    });
    els.libraryRetentionMore.addEventListener("click", function () { loadLibraryRetention(false); });
    document.querySelectorAll("[data-storage-tab]").forEach(function (button) {
      button.addEventListener("click", function () { activateStorageTab(button.dataset.storageTab); });
      button.addEventListener("keydown", function (event) {
        if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
        var tabs = Array.prototype.slice.call(document.querySelectorAll("[data-storage-tab]"));
        var index = tabs.indexOf(button);
        var nextIndex = (index + (event.key === "ArrowRight" ? 1 : tabs.length - 1)) % tabs.length;
        tabs[nextIndex].focus();
        activateStorageTab(tabs[nextIndex].dataset.storageTab);
        event.preventDefault();
      });
    });
    window.addEventListener("hashchange", handleHash);
    window.addEventListener("pageshow", function (event) {
      if (event.persisted && state.currentView === "sources") renderSources();
      if (event.persisted && state.currentView === "memories" && !state.memories.previewTarget &&
          state.memories.section !== "events" && state.memories.activeMode === "cards") loadMemoriesRoute();
      if (event.persisted && !restoreSearchBrowse(true)) restoreHomeContextOrigin();
    });
    window.addEventListener("pagehide", function () {
      pruneSourceDetailConsumers(++state.sourceDetailGeneration);
      if (state.currentView === "memories") {
        state.memories.requestVersion += 1;
        cancelMemoryRequests();
      }
    });
    window.addEventListener("popstate", function (event) {
      if (window.AIPhotoInfo && window.AIPhotoInfo.ownsHistoryTransition && window.AIPhotoInfo.ownsHistoryTransition(event)) return;
      if (state.detailViewer && state.detailViewer.dialog && state.detailViewer.dialog.open) return;
      var params = new URLSearchParams(String(location.search || ""));
      if (params.get("view") === "themes" && window.TagAlbums) {
        showView("themes");
      } else if (params.get("view") === "memories") {
        state.detailRouteActive = false;
        var returningFromPreview = !params.get("type") && state.memories.previewTarget;
        showView("memories");
        if (returningFromPreview) {
          window.requestAnimationFrame(function () { window.scrollTo(0, state.memories.scrollY); });
        }
      }
    });

    state.observer = buildObserver();
    if (!restoreSearchBrowse(false)) {
      if (!consumeContextBrowse()) handleHash();
      restoreHomeContextOrigin();
    }
    loadSources().then(probeCapabilities);
    pollRefresh();
    window.addEventListener("resize", function () {
      if (state.detailPreviewFit) {
        state.detailPreviewFit();
      }
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();
