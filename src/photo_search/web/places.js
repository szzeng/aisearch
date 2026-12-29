/* Local place-curation page for the read-only API plus the frozen ADR-0005 write surface.
 *
 * Ground rules this file keeps (P2-03C):
 *  - every piece of data comes from the session-protected /api/v1 endpoints;
 *  - the CSRF token is read from the ps_csrf cookie and sent in X-CSRF-Token only;
 *    it is never stored, never logged and never put in a URL;
 *  - the page never asks for exact coordinates and never renders a local absolute path:
 *    server text is scrubbed before it is shown;
 *  - a machine candidate is always displayed as a suggestion-only proposal; only an
 *    explicit human action writes an effective assignment;
 *  - nothing is loaded from the network except this same origin.
 */
(function () {
  "use strict";

  var API = "/api/v1";
  var DEFAULT_LIMIT = 25;
  var MAX_BATCH = 500;
  var SNAPSHOT_PAGE_LIMIT = 200;
  var SNAPSHOT_CAP = 2000;

  var KIND_TEXT = {
    country: "国家",
    city: "城市",
    province: "省级地区",
    district: "区县",
    attraction: "景点",
    custom: "自定义",
  };
  var LIFECYCLE_TEXT = { ACTIVE: "启用", RETIRED: "已停用" };
  var ORIGIN_TEXT = {
    NONE: "无",
    MANUAL: "人工",
    CONFIRMED_SUGGESTION: "确认机器建议",
  };
  var MODE_TEXT = {
    AUTO_ALLOWED: "允许机器建议（无有效归属）",
    MANUAL_ASSIGNED: "人工归属（带锁）",
    MANUAL_UNASSIGNED: "人工取消归类（带锁）",
  };
  var DATASET_STATE_TEXT = {
    unavailable: "未安装地名包",
    installed: "已导入，未激活",
    active: "已激活",
    missing: "包文件缺失",
    invalid: "包校验失败",
  };
  var GPS_STATE_TEXT = {
    NOT_EXTRACTED: "尚未提取 GPS",
    VALID: "有有效 GPS 事实",
    ASSUMED_WGS84: "GPS 事实（假设 WGS84，仅建议）",
    ABSENT: "无 GPS",
    INVALID: "GPS 非法",
    UNSUPPORTED_CRS: "坐标系不支持（不转换）",
    SOURCE_UNAVAILABLE: "读取期间来源不可用",
  };
  var SESSION_HINT = "请使用启动器打印的一次性链接建立会话。";
  //: A drive-absolute or UNC spelling inside server-side text is never rendered.
  var PATH_LIKE = /(?:[A-Za-z]:[\\/])|(?:\\\\[^\s'"])/;
  var PATH_NOTE = "错误详情包含本机路径，已省略。";

  var state = {
    sessionMissing: false,
    batchTargetRef: null,
    pickerRequestSeq: 0,
    pickerController: null,
    pickerSearching: false,
    parentSelection: null,
    namePickers: { parent: {seq:0, cursor:null, name:""}, edit: {seq:0, cursor:null, name:""} },
    placeIndex: {},
    directory: { limit: DEFAULT_LIMIT, cursor: null, hasMore: false, loading: false, count: 0 },
    edit: { place: null, requestSeq: 0 },
    suggested: {
      limit: DEFAULT_LIMIT,
      cursor: null,
      hasMore: false,
      loading: false,
      count: 0,
      revision: null,
      reloadPending: false,
      frozen: null,
    },
    selection: {},
    selectionAnchor: null,
    requestCounter: 0,
  };
  var panelLoaded = { datasets: false, directory: false };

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

  function clear(node) {
    while (node.firstChild) {
      node.removeChild(node.firstChild);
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

  function errorText(code) {
    if (code === "CATALOG_FILTER_REVISION_STALE") {
      return "目录已更新，请重新加载";
    }
    if (code === "PLACE_SUGGESTION_REVISION_STALE") {
      return "识别建议已更新，请重新加载";
    }
    if (code === "PLACE_ASSIGNMENT_CONFLICT") {
      return "这张照片的地点归属已变化，请重新加载后再试";
    }

    if (code === "PLACE_IDEMPOTENCY_CONFLICT") {
      return "这次操作与已有记录不一致，请先重新加载并核对状态";
    }
    if (code === "PLACE_BATCH_TOO_LARGE") {
      return "每次最多处理 500 张照片，请减少所选数量";
    }
    if (code === "PLACE_DATASET_MISSING") {
      return "没有可用的地名包，当前无法生成地点建议";
    }
    if (code === "PLACE_DATASET_INVALID") {
      return "地名包检查失败，当前无法生成地点建议";
    }
    if (code === "PLACE_PARENT_CYCLE") {
      return "父级非法（类型不允许或会形成环）";
    }
    if (code === "PLACE_REFERENCED") {
      return "该对象仍被引用";
    }
    if (code === "PLACE_NOT_FOUND") {
      return "地点或资产不存在";
    }
    if (code === "INVALID_CURSOR") {
      return "分页游标无效，需重新加载";
    }
    return "";
  }

  function describe(failure) {
    var hint = errorText(failure.code);
    var base = hint || ("[" + failure.code + "] " + safeText(failure.message));
    return failure.request_id ? base + "（请求编号 " + failure.request_id + "）" : base;
  }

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

  function noteSessionMissing() {
    if (state.sessionMissing) {
      return;
    }
    state.sessionMissing = true;
    showNotice(SESSION_HINT + "本页面不会自动重试；请重新打开启动器给出的链接。");
  }

  function setStatus(node, message, kind) {
    node.className = "state-block" + (kind ? " " + kind : "");
    text(node, message);
    node.hidden = !message;
  }

  function setError(node, message) {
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

  //: One printable-ASCII idempotency key per submitted operation or batch.
  function newRequestId(prefix) {
    state.requestCounter += 1;
    var random = Math.floor(Math.random() * 0x100000000).toString(36);
    var parts = [prefix, Date.now().toString(36), state.requestCounter.toString(36), random];
    return parts.join("-").slice(0, 64);
  }

  function lines(value) {
    return String(value || "")
      .split("\n")
      .map(function (line) {
        return line.trim();
      })
      .filter(function (line) {
        return line.length > 0;
      });
  }

  //: ``name`` or ``name | language`` per line, the only alias shape the API accepts.
  function aliasPayload(value) {
    return lines(value).map(function (line) {
      var parts = line.split("|");
      var alias = { text: parts[0].trim() };
      var language = parts.length > 1 ? parts.slice(1).join("|").trim() : "";
      alias.language = language ? language : null;
      return alias;
    });
  }

  function aliasLines(place) {
    return (place.aliases || [])
      .map(function (alias) {
        var line = String(alias.text);
        if (alias.language) {
          line += " | " + alias.language;
        }
        if (alias.source === "DATASET") {
          line += "  （来自数据包）";
        }
        return line;
      })
      .join("\n");
  }

  function placeLabel(place) {
    return String(place.canonical_name) + " #" + place.place_id;
  }

  function placeKindText(place) {
    return KIND_TEXT[place.kind] || place.kind;
  }

  function integerOrNull(value) {
    var trimmed = String(value === undefined || value === null ? "" : value).trim();
    if (!trimmed) {
      return null;
    }
    if (!/^[0-9]+$/.test(trimmed)) {
      return null;
    }
    return Number(trimmed);
  }
  // ------------------------------------------------------------------ capabilities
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
    request("/capabilities")
      .then(function (result) {
        var body = result.body || {};
        clearNotice();
        revealPersonsNav(body);
        text(els.appMeta, window.AIPhotoTime.versionLabel(body));
      })
      .catch(function (failure) {
        if (failure.code === "SCHEMA_TOO_NEW") {
          showNotice(
            "图库的 schema 版本高于本程序支持的版本（" +
              failure.code +
              "）。请升级程序或改用匹配的数据目录。（请求编号 " +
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

  // ---------------------------------------------------------------- dataset panel
  function loadDatasets() {
    setStatus(els.datasetBody, "正在读取地名包状态…");
    request("/places/datasets")
      .then(function (result) {
        panelLoaded.datasets = true;
        drawDatasets(result.body || {});
      })
      .catch(function (failure) {
        panelLoaded.datasets = false;
        setStatus(els.datasetBody, "读取地名包状态失败：" + describe(failure), "error");
      });
  }

  function drawDatasets(body) {
    var stateName = String(body.state || "unknown");
    els.datasetBody.className = "state-block";
    els.datasetBody.hidden = false;
    clear(els.datasetBody);

    els.datasetBody.appendChild(
      element(
        "p",
        "dataset-headline",
        "地名包状态：" + (DATASET_STATE_TEXT[stateName] || stateName) + "（" + stateName + "）"
      )
    );

    var facts = element("dl", "media-list");
    [
      ["解析器可用", body.resolver_available ? "可用" : "不可用（新解析会被阻塞）"],
      ["suggestion_revision", "#" + body.suggestion_revision],
      ["state reason", body.reason ? String(body.reason) : "无（正常）"],
    ].forEach(function (pair) {
      facts.appendChild(element("dt", null, pair[0]));
      facts.appendChild(element("dd", null, pair[1]));
    });
    els.datasetBody.appendChild(facts);

    var active = body.active_dataset;
    if (active) {
      var activeList = element("dl", "media-list");
      [
        ["活动包", String(active.package_id) + " @" + active.package_version],
        ["dataset_id", String(active.dataset_id)],
        ["包状态", String(active.state)],
        ["记录数", String(active.record_count) + " 条 / " + String(active.file_count) + " 个文件"],
        ["数据来源", String(active.provider) + "（许可 " + String(active.license_id) + "）"],
        [
          "兼容 schema",
          String(active.compatible_catalog_schema.minimum) +
            " – " +
            String(active.compatible_catalog_schema.maximum),
        ],
        ["上次激活", formatMoment(active.activated_at)],
      ].forEach(function (pair) {
        activeList.appendChild(element("dt", null, pair[0]));
        activeList.appendChild(element("dd", null, pair[1]));
      });
      els.datasetBody.appendChild(activeList);
      if (active.problems && active.problems.length) {
        var problems = element("ul", "log");
        active.problems.forEach(function (problem) {
          problems.appendChild(
            element("li", "error", "[" + problem.code + "] " + safeText(problem.message))
          );
        });
        els.datasetBody.appendChild(problems);
      }
    } else {
      els.datasetBody.appendChild(
        element("p", "hint", "当前没有任何活动包；页面不会显示伪造的 ACTIVE 状态。")
      );
    }

    var installed = body.datasets || [];
    if (installed.length) {
      var list = element("ul", "log");
      installed.forEach(function (dataset) {
        var line =
          String(dataset.dataset_id) +
          " · " +
          String(dataset.package_version) +
          " · " +
          String(dataset.state) +
          " · " +
          String(dataset.record_count) +
          " 条" +
          (dataset.problems && dataset.problems.length ? " · 有问题" : "");
        list.appendChild(element("li", null, line));
      });
      els.datasetBody.appendChild(element("h3", null, "已导入的包"));
      els.datasetBody.appendChild(list);
    }

    if (stateName !== "active") {
      els.datasetBody.appendChild(
        element(
          "p",
          "hint",
          "没有可用地名包时，新的 GPS 解析会被阻塞（BLOCKED）；地点目录、人工归属与筛选仍然可用。" +
            "「没有建议」不等于「已归类」：候选只来自当前活动包。"
        )
      );
    }
    els.datasetBody.appendChild(
      element("p", "hint", "本页面不会触发后台解析，只显示目录里已有的机器产物。")
    );
  }

  // -------------------------------------------------------------------- directory
  function directoryParams(cursor) {
    var params = new URLSearchParams();
    params.set("limit", String(state.directory.limit));
    var name = els.dirName.value.trim();
    if (name) {
      params.set("name", name);
    }
    if (els.dirKind.value) {
      params.set("kind", els.dirKind.value);
    }
    if (els.dirLifecycle.value) {
      params.set("lifecycle", els.dirLifecycle.value);
    }
    var parent = integerOrNull(els.dirParent.value);
    if (parent !== null) {
      params.set("parent", String(parent));
    }
    var ancestor = integerOrNull(els.dirAncestor.value);
    if (ancestor !== null) {
      params.set("ancestor", String(ancestor));
    }
    if (cursor) {
      params.set("cursor", cursor);
    }
    return params;
  }

  function loadDirectory(reset) {
    if (state.directory.loading) {
      return;
    }
    state.directory.loading = true;
    if (reset) {
      state.directory.cursor = null;
      state.directory.hasMore = false;
      state.directory.count = 0;
      clear(els.directoryList);
    }
    setStatus(els.directoryStatus, reset ? "正在读取目录…" : "正在读取下一页目录…");
    request("/places?" + directoryParams(state.directory.cursor).toString())
      .then(function (result) {
        var body = result.body || {};
        (body.places || []).forEach(function (place) {
          state.placeIndex[String(place.place_id)] = place;
          els.directoryList.appendChild(buildPlaceRow(place));
        });
        state.directory.count += (body.places || []).length;
        state.directory.cursor = body.next_cursor || null;
        state.directory.hasMore = Boolean(body.has_more);
        state.directory.loading = false;
        panelLoaded.directory = true;
        setStatus(
          els.directoryStatus,
          state.directory.count
            ? "已加载 " +
                state.directory.count +
                " 个地点" +
                (state.directory.hasMore ? "，还有更多。" : "，已经到底。")
            : "没有匹配的地点。可以先用下面的表单新建一个地点。"
        );
        els.dirMore.hidden = !state.directory.hasMore;
        text(
          els.directoryRevision,
          "目录 revision #" + body.catalog_filter_revision + "（游标绑定该版本）"
        );
      })
      .catch(function (failure) {
        state.directory.loading = false;
        panelLoaded.directory = false;
        els.dirMore.hidden = true;
        var prefix =
          failure.code === "CATALOG_FILTER_REVISION_STALE"
            ? "目录已变化，需重新加载："
            : "读取目录失败：";
        setStatus(els.directoryStatus, prefix + describe(failure), "error");
      });
  }

  function buildPlaceRow(place) {
    var item = element("li", "card place-row");
    item.setAttribute("data-place-id", String(place.place_id));
    var head = element("p", "place-head");
    head.appendChild(element("span", "chip chip-kind", placeKindText(place)));
    head.appendChild(element("strong", null, place.canonical_name));
    head.appendChild(element("span", "chip chip-id", "#" + place.place_id));
    head.appendChild(element("span", "chip", LIFECYCLE_TEXT[place.lifecycle] || place.lifecycle));
    head.appendChild(element("span", "chip", "origin " + place.origin));
    item.appendChild(head);

    var chain = element("p", "chain", "");
    paintChain(chain, place);
    item.appendChild(chain);

    var facts = element("dl", "media-list");
    [
      ["父级", place.parent_place_id === null ? "无" : "#" + place.parent_place_id],
      ["revision", String(place.revision)],
      ["别名", (place.aliases || []).length ? String((place.aliases || []).length) + " 个" : "无"],
      ["创建时间", formatMoment(place.created_at)],
    ].forEach(function (pair) {
      facts.appendChild(element("dt", null, pair[0]));
      facts.appendChild(element("dd", null, pair[1]));
    });
    item.appendChild(facts);

    if (place.aliases && place.aliases.length) {
      var aliases = element("ul", "log");
      place.aliases.forEach(function (alias) {
        aliases.appendChild(
          element(
            "li",
            null,
            String(alias.text) +
              (alias.language ? "（" + alias.language + "）" : "") +
              " · 来源 " +
              String(alias.source)
          )
        );
      });
      item.appendChild(aliases);
    }

    var actions = element("p", "row-actions");
    var edit = element("button", null, "编辑此地点");
    edit.type = "button";
    edit.addEventListener("click", function () {
      loadPlaceIntoEditor(place.place_id);
    });
    actions.appendChild(edit);
    var descendants = element("button", null, "只看它的后代");
    descendants.type = "button";
    descendants.title = "只看该地点及其后代（会清空名称与父级条件）";
    descendants.addEventListener("click", function () {
      // A subtree view starts from a clean text filter: keeping "name=同名地点" would
      // silently hide the other descendants of the very place the user picked.
      els.dirName.value = "";
      els.dirParent.value = "";
      els.dirAncestor.value = String(place.place_id);
      loadDirectory(true);
    });
    actions.appendChild(descendants);
    item.appendChild(actions);
    return item;
  }

  function paintChain(node, place) {
    var parts = [];
    var current = place;
    var unknownId = null;
    var guard = 0;
    while (current && guard < 64) {
      guard += 1;
      parts.unshift(placeLabel(current));
      var parentId = current.parent_place_id;
      if (parentId === null || parentId === undefined) {
        break;
      }
      var parent = state.placeIndex[String(parentId)];
      if (parent) {
        current = parent;
        continue;
      }
      unknownId = parentId;
      break;
    }
    var suffix = unknownId === null ? "" : " › （#" + unknownId + "）";
    text(node, "祖先链：" + parts.join(" › ") + suffix);
    if (unknownId !== null) {
      fetchPlaceById(unknownId).then(function (parent) {
        if (parent) {
          state.placeIndex[String(parent.place_id)] = parent;
          paintChain(node, place);
        }
      }).catch(function (failure) {
        var retry = "上级地点暂时无法读取，请重新打开地点管理。";
        if (failure.request_id) retry += "（请求编号 " + failure.request_id + "）";
        text(node, "祖先链：" + parts.join(" › ") + suffix + " · " + retry);
      });
    }
  }

  // Exact identity lookup; no descendant expansion or first-row assumptions.
  function fetchPlaceById(placeId) {
    var key = String(placeId);
    if (Object.prototype.hasOwnProperty.call(state.placeIndex, key)) return Promise.resolve(state.placeIndex[key]);
    return request("/places/" + encodeURIComponent(key)).then(function (result) {
      state.placeIndex[key] = result.body || null;
      return state.placeIndex[key];
    });
  }
  // A bounded directory lookup returns actual local place IDs; a name never becomes an ID.
  function searchDirectoryPicker(kind, append) {
    var picker = state.namePickers[kind];
    var input = kind === "parent" ? els.createParentName : els.editPlaceNameSearch;
    var results = kind === "parent" ? els.createParentResults : els.editPlaceResults;
    var more = kind === "parent" ? els.createParentMore : els.editPlaceMore;
    var name = input.value.trim();
    if (!append) { picker.name = name; picker.cursor = null; clear(results); }
    if (!name || name !== picker.name) { clear(results); results.appendChild(element("li", "hint", "请输入地点名称后查找。")); more.hidden = true; return; }
    var seq = ++picker.seq, params = new URLSearchParams({name:name, limit:"20", include_parent_names:"true"});
    if (kind === "parent") params.set("lifecycle", "ACTIVE");
    if (append && picker.cursor) params.set("cursor", picker.cursor);
    more.disabled = true;
    request("/places?" + params.toString()).then(function (result) {
      if (seq !== picker.seq || input.value.trim() !== name) return;
      var body = result.body || {}, rows = body.places || [];
      if (!append) clear(results);
      rows.forEach(function (place) {
        state.placeIndex[String(place.place_id)] = place;
        var row = element("li", "card place-row");
        var chain = element("p", "chain", place.canonical_name);
        if (place.parent_place_id != null) {
          var parentName = (body.parent_names || {})[String(place.parent_place_id)];
          chain.textContent += " · 上级 " + (parentName ? parentName + " " : "") + "#" + place.parent_place_id;
        }
        row.appendChild(chain);
        row.appendChild(element("span", "hint", placeKindText(place) + " · #" + place.place_id + " · " + (LIFECYCLE_TEXT[place.lifecycle] || place.lifecycle)));
        var choose = element("button", null, "选择"); choose.type = "button";
        choose.addEventListener("click", function () {
          picker.seq += 1; clear(results); more.hidden = true;
          if (kind === "parent") {
            state.parentSelection = Number(place.place_id); els.createParent.value = String(place.place_id);
            input.value = place.canonical_name; setError(els.createError, "");
          } else { loadPlaceIntoEditor(place.place_id); }
        });
        row.appendChild(choose); results.appendChild(row);
      });
      if (!rows.length && !append) results.appendChild(element("li", "hint", "没有匹配的地点。"));
      picker.cursor = body.next_cursor || null; more.hidden = !body.has_more;
    }).catch(function (failure) {
      if (seq !== picker.seq) return;
      clear(results); results.appendChild(element("li", "error", "地点查找失败：" + describe(failure))); more.hidden = true;
    }).finally(function () { if (seq === picker.seq) more.disabled = false; });
  }

  // ----------------------------------------------------------------------- create
  function submitCreate(event) {
    event.preventDefault();
    setError(els.createError, "");
    var name = els.createName.value.trim();
    if (!name) {
      setError(els.createError, "规范名称不能为空。");
      return;
    }
    var parentRaw = els.createParent.value.trim();
    var parent = integerOrNull(parentRaw);
    if ((parentRaw && (parent === null || parent !== state.parentSelection)) ||
        (!parentRaw && els.createParentName.value.trim())) {
      setError(els.createError, "请选择所属地点，或清空所属地点。 ");
      return;
    }
    var payload = {
      kind: els.createKind.value,
      canonical_name: name,
      parent_place_id: parent,
      aliases: aliasPayload(els.createAliases.value),
    };
    request("/places", { method: "POST", body: payload })
      .then(function (result) {
        var place = result.body || {};
        setStatus(
          els.directoryStatus,
          "已创建 " +
            placeKindText(place) +
            "「" +
            place.canonical_name +
            "」#" +
            place.place_id +
            "。"
        );
        els.createForm.reset();
        state.parentSelection = null; clear(els.createParentResults); els.createParentMore.hidden = true;
        loadDirectory(true);
      })
      .catch(function (failure) {
        setError(
          els.createError,
          "创建失败：" +
            describe(failure) +
            (failure.code === "PLACE_PARENT_CYCLE"
              ? "\n父级必须存在、启用，且类型组合合法（国家不能有父级）。"
              : "")
        );
      });
  }

  // ------------------------------------------------------------------------- edit
  function loadPlaceIntoEditor(placeId) {
    var target = integerOrNull(placeId);
    if (target === null) {
      setError(els.editError, "place_id 必须是数字。");
      els.editForm.hidden = true;
      return;
    }
    if (typeof window.CustomEvent === "function") {
      window.dispatchEvent(new window.CustomEvent("place-management-panel-requested", { detail: { id: "panel-edit" } }));
    }
    els.editPlaceId.value = String(target);
    var editSeq = ++state.edit.requestSeq;
    state.edit.place = null; els.editForm.hidden = true;
    setError(els.editError, "");
    fetchPlaceById(target).then(function (place) {
      if (editSeq !== state.edit.requestSeq) return;
      if (!place) {
        els.editForm.hidden = true;
        setError(els.editError, "未找到编号为 " + target + " 的地点，请重新确认编号。");
        return;
      }
      state.edit.place = place;
      if (els.editPlaceNameSearch) els.editPlaceNameSearch.value = place.canonical_name;
      els.editForm.hidden = false;
      els.editName.value = place.canonical_name;
      els.editAliases.value = aliasLines(place);
      els.editRevision.value = String(place.revision);
      paintEditHeading(place);
      els.editForm.scrollIntoView({ block: "nearest" });
    }).catch(function (failure) {
      if (editSeq !== state.edit.requestSeq) return;
      els.editForm.hidden = true;
      var message = "读取地点失败，请重新加载地点列表后重试。";
      if (failure.request_id) message += "（请求编号 " + failure.request_id + "）";
      setError(els.editError, message);
    });
  }

  function paintEditHeading(place) {
    text(
      els.editHeading,
      "正在编辑 " +
        placeKindText(place) +
        "「" +
        place.canonical_name +
        "」#" +
        place.place_id +
        " · 当前 revision " +
        place.revision +
        " · 生命周期 " +
        place.lifecycle
    );
  }

  function submitEdit(event) {
    event.preventDefault();
    setError(els.editError, "");
    if (!state.edit.place) {
      setError(els.editError, "请先载入一个地点。");
      return;
    }
    var revision = integerOrNull(els.editRevision.value);
    if (revision === null) {
      setError(els.editError, "expected_revision 必须是数字。");
      return;
    }
    var payload = {
      canonical_name: els.editName.value.trim(),
      aliases: aliasPayload(els.editAliases.value),
      expected_revision: revision,
    };
    var placeId = state.edit.place.place_id;
    request("/places/" + encodeURIComponent(placeId), { method: "PATCH", body: payload })
      .then(function (result) {
        var place = result.body || {};
        state.placeIndex[String(place.place_id)] = place;
        state.edit.place = place;
        els.editRevision.value = String(place.revision);
        els.editAliases.value = aliasLines(place);
        paintEditHeading(place);
        setStatus(
          els.directoryStatus,
          "已保存「" +
            place.canonical_name +
            "」#" +
            place.place_id +
            "（revision " +
            place.revision +
            "）。"
        );
        loadDirectory(true);
      })
      .catch(function (failure) {
        var details = failure.details || {};
        var detail = "";
        if (failure.code === "PLACE_ASSIGNMENT_CONFLICT") {
          detail =
            "\n当前 revision 是 " +
            (details.current_revision === undefined ? "未知" : details.current_revision) +
            "，本次提交的 expected_revision 是 " +
            (details.expected_revision === undefined ? revision : details.expected_revision) +
            "。请点「重新载入」后重试。";
        } else if (failure.code === "VALIDATION_ERROR") {
          detail = "\n服务端拒绝了这次修改（例如 reparent：本版本不开放改父级，错误如实显示）。";
        } else if (failure.code === "PLACE_PARENT_CYCLE" || failure.code === "PLACE_REFERENCED") {
          detail = "\n父级或引用约束不满足，目录关系没有改变。";
        }
        setError(els.editError, "保存失败：" + describe(failure) + detail);
      });
  }
  // ------------------------------------------------------------------ suggestions
  function suggestedParams(useSnapshotRevision) {
    var params = new URLSearchParams();
    params.set("place_state", "suggested");
    params.set("include_suggestion_previews", "true");
    params.set("include_taken_time", "true");
    params.set("order", "asset_id");
    params.set("limit", String(state.suggested.limit));
    if (state.suggested.cursor) {
      params.set("cursor", state.suggested.cursor);
    }
    if (useSnapshotRevision && state.suggested.revision !== null) {
      params.set("suggestion_revision", String(state.suggested.revision));
    }
    return params;
  }

  function loadSuggested(reset, useSnapshotRevision) {
    if (state.suggested.loading) {
      if (reset) state.suggested.reloadPending = true;
      return;
    }
    state.suggested.loading = true;
    if (reset) {
      state.suggested.cursor = null;
      state.suggested.hasMore = false;
      state.suggested.count = 0;
      state.suggested.revision = null;
      state.suggested.frozen = null;
      state.selection = {};
      state.selectionAnchor = null;
      clear(els.suggestedList);
    }
    setStatus(els.suggestedStatus, reset ? "正在读取待确认建议…" : "正在读取下一页建议…");
    request("/assets?" + suggestedParams(Boolean(useSnapshotRevision)).toString())
      .then(function (result) {
        if (state.suggested.reloadPending) return;
        var body = result.body || {};
        (body.assets || []).forEach(function (asset) {
          els.suggestedList.appendChild(buildSuggestionRow(asset, (body.suggestion_previews || {})[asset.asset_id]));
        });
        state.suggested.count += (body.assets || []).length;
        state.suggested.cursor = body.next_cursor || null;
        state.suggested.hasMore = Boolean(body.has_more);
        state.suggested.revision = body.suggestion_revision;
        els.suggestedMore.disabled = !state.suggested.hasMore;
        setStatus(
          els.suggestedStatus,
          (state.suggested.count
            ? "已加载 " + state.suggested.count + " 个待确认建议"
            : "当前没有待确认建议（这不等于「已归类」：可能没有 GPS、没有包，或候选已被排除）。") +
            " 快照 suggestion_revision #" +
            (body.suggestion_revision === null ? "无" : body.suggestion_revision) +
            (state.suggested.hasMore ? "，还有更多。" : "，已经到底。")
        );
        updateSelectionSummary();
      })
      .catch(function (failure) {
        if (state.suggested.reloadPending) return;
        els.suggestedMore.disabled = true;
        if (failure.code === "PLACE_SUGGESTION_REVISION_STALE") {
          state.selection = {};
          state.selectionAnchor = null;
          state.suggested.frozen = null;
          syncSuggestionSelection();
        }
        var prefix =
          failure.code === "PLACE_SUGGESTION_REVISION_STALE"
            ? "建议集合已变化，需重新加载："
            : "读取建议失败：";
        setStatus(els.suggestedStatus, prefix + describe(failure), "error");
      }).finally(function () {
        state.suggested.loading = false;
        if (state.suggested.reloadPending) {
          state.suggested.reloadPending = false;
          loadSuggested(true, false);
        }
      });
  }

  function buildSuggestionRow(asset, preview) {
    var assetId = String(asset.asset_id);
    var item = element("li", "card place-row");
    item.setAttribute("data-asset-id", assetId);
    item.setAttribute("data-selected", String(Boolean(state.selection[assetId])));
    var head = element("p", "place-head");
    var label = element("label", "check-line");
    var box = document.createElement("input");
    box.type = "checkbox";
    box.setAttribute("data-asset-id", assetId);
    box.setAttribute("aria-label", "选择资产 #" + assetId);
    box.checked = Boolean(state.selection[assetId]);
    box.addEventListener("click", function (event) {
      if (event.shiftKey) {
        event.preventDefault();
        selectSuggestionRange(assetId);
      } else {
        state.selectionAnchor = assetId;
      }
    });
    box.addEventListener("change", function () {
      state.selection[assetId] = box.checked;
      item.setAttribute("data-selected", String(box.checked));
      state.suggested.frozen = null;
      updateSelectionSummary();
    });
    label.appendChild(box);
    label.appendChild(
      element(
        "span",
        null,
        asset.current_location && asset.current_location.relative_path
          ? String(asset.current_location.relative_path)
          : "资产 #" + assetId
      )
    );
    head.appendChild(label);
    head.appendChild(element("span", "chip chip-id", "资产 #" + assetId));
    head.appendChild(
      element("span", "chip", asset.availability === "missing" ? "原文件不可用" : "在库")
    );
    head.appendChild(element("span", "chip chip-suggest", "机器建议 · 待确认"));
    var summary = element("div", "suggestion-preview");
    var thumb = element("div", "suggestion-thumb");
    if (asset.thumbnail_ready) {
      var image = element("img");
      image.alt = "待确认地点的" + (asset.media_type === "video" ? "视频" : "照片") + " #" + assetId;
      image.loading = "lazy";
      image.decoding = "async";
      image.addEventListener("error", function () { text(thumb, "缩略图不可用"); });
      image.src = API + "/assets/" + encodeURIComponent(assetId) + "/thumbnail?verify_original=0";
      thumb.appendChild(image);
    } else {
      text(thumb, "缩略图不可用");
    }
    summary.appendChild(thumb);
    var info = element("div");
    var canConfirm = preview && Number.isSafeInteger(preview.target_place_id) && preview.target_place_id > 0 &&
      preview.target_name && Number.isSafeInteger(preview.expected_revision) && /^[a-f0-9]{64}$/.test(preview.suggestion_token);
    var targetLabel = canConfirm ? [preview.parent_name, preview.target_name].filter(Boolean).join(" › ") : "";
    if (preview) {
      var suggestion = (preview.ancestor_names || []).concat(preview.display_name).join(" › ");
      info.appendChild(element("strong", null, "候选 " + preview.rank + " · " + suggestion));
      info.appendChild(element("div", null, "当前手动归属：无"));
      info.appendChild(element("div", "hint", canConfirm
        ? "确认后归属：" + targetLabel + "（#" + preview.target_place_id + "）"
        : "当前地名包中没有可确认的对应地点。"));
    } else {
      info.appendChild(element("span", "hint", "建议暂不可用，请重新加载。"));
    }
    var time = asset.taken_time;
    if (time && time.taken_at) info.appendChild(element("div", "hint",
      (time.label === "capture" ? "拍摄时间 " : "文件时间 ") + window.AIPhotoTime.format(time.taken_at, true)));
    summary.appendChild(info);
    item.appendChild(summary);
    item.appendChild(head);

    var facts = element("dl", "media-list");
    [
      ["加入时间", formatMoment(asset.created_at) + "（入库时间）"],
      ["位置数量", String(asset.location_count)],
    ].forEach(function (pair) {
      facts.appendChild(element("dt", null, pair[0]));
      facts.appendChild(element("dd", null, pair[1]));
    });
    item.appendChild(facts);

    var holder = element("div", "suggestion-detail");
    var actions = element("p", "row-actions");
    var expand = element("button", null, "查看候选与当前归属");
    expand.type = "button";
    expand.addEventListener("click", function () {
      showAssetPlace(holder, assetId);
    });
    actions.appendChild(expand);
    var confirmOne = element("button", null, canConfirm ? "确认归属「" + targetLabel + "」" : "暂无可确认地点");
    confirmOne.type = "button";
    confirmOne.disabled = !canConfirm;
    var requestId;
    confirmOne.addEventListener("click", function () {
      if (!canConfirm || confirmOne.disabled || !item.isConnected) return;
      confirmOne.disabled = true;
      requestId = requestId || newRequestId("ui-confirm");
      confirmSingleSuggestion(assetId, holder, preview, requestId, confirmOne);
    });
    actions.appendChild(confirmOne);
    item.appendChild(actions);
    item.appendChild(holder);
    return item;
  }

  function showAssetPlace(holder, assetId) {
    clear(holder);
    holder.appendChild(element("p", "hint", "正在读取该资产的当前地点状态…"));
    request("/assets/" + encodeURIComponent(assetId) + "/place")
      .then(function (result) {
        var body = result.body || {};
        clear(holder);
        var assignment = body.assignment;
        var effective = body.place;
        var facts = element("dl", "media-list");
        facts.appendChild(element("dt", null, "当前有效归属"));
        facts.appendChild(
          element(
            "dd",
            null,
            effective
              ? placeKindText(effective) +
                  "「" +
                  effective.canonical_name +
                  "」#" +
                  effective.place_id +
                  (effective.ancestors && effective.ancestors.length
                    ? "（祖先：" +
                      effective.ancestors
                        .map(function (ancestor) {
                          return ancestor.canonical_name + "#" + ancestor.place_id;
                        })
                        .join(" › ") +
                      "）"
                    : "")
              : "无（只有建议，或允许机器继续建议）"
          )
        );
        facts.appendChild(element("dt", null, "控制行"));
        facts.appendChild(
          element(
            "dd",
            null,
            assignment
              ? (MODE_TEXT[assignment.mode] || assignment.mode) +
                  " · origin " +
                  (ORIGIN_TEXT[assignment.origin] || assignment.origin) +
                  " · revision " +
                  assignment.revision +
                  " · 人工锁 " +
                  (assignment.manual_lock ? "是" : "否")
              : "无控制行（expected_revision 0）"
          )
        );
        facts.appendChild(element("dt", null, "GPS 状态"));
        facts.appendChild(
          element("dd", null, GPS_STATE_TEXT[body.gps_state] || String(body.gps_state))
        );
        facts.appendChild(element("dt", null, "revision"));
        facts.appendChild(
          element(
            "dd",
            null,
            "catalog_filter_revision #" +
              body.catalog_filter_revision +
              " · suggestion_revision #" +
              body.suggestion_revision
          )
        );
        holder.appendChild(facts);

        var suggested = body.suggested || {};
        holder.appendChild(
          element(
            "p",
            "hint",
            "建议状态 " +
              String(suggested.state) +
              (suggested.assumed_datum ? " · 假设 WGS84（必须人工确认）" : "") +
              (suggested.requires_confirmation ? " · 候选仅供确认（SUGGESTION_ONLY）" : "") +
              " · 已被排除候选 " +
              String(
                suggested.excluded_candidate_count === undefined
                  ? 0
                  : suggested.excluded_candidate_count
              )
          )
        );

        var candidates = suggested.candidates || [];
        if (!candidates.length) {
          holder.appendChild(
            element("p", "hint", "没有可见候选（可能没有活动包、没有 GPS，或候选已被排除）。")
          );
          return;
        }
        var list = element("ul", "log candidate-list");
        candidates.forEach(function (candidate) {
          list.appendChild(
            element(
              "li",
              "candidate",
              "候选 " +
                String(candidate.rank) +
                " · " +
                String(candidate.display_name) +
                (candidate.ancestor_names && candidate.ancestor_names.length
                  ? "（" + candidate.ancestor_names.join(" › ") + "）"
                  : "") +
                " · " +
                String(candidate.kind) +
                " · 距离 " +
                Math.round(Number(candidate.distance_m)) +
                " m · " +
                String(candidate.match_basis) +
                " / " +
                String(candidate.confidence_basis) +
                " · " +
                String(candidate.disposition) +
                (candidate.local_place_id === null || candidate.local_place_id === undefined
                  ? " · 未映射本地地点"
                  : " · 本地 place #" + candidate.local_place_id)
            )
          );
          if (candidate.local_place_id !== null && candidate.local_place_id !== undefined) {
            var use = element("button", null, "填入目标 place_id #" + candidate.local_place_id);
            use.type = "button";
            use.addEventListener("click", function () {
              els.targetPlaceId.value = String(candidate.local_place_id);
            });
            list.appendChild(use);
          }
        });
        holder.appendChild(list);
      })
      .catch(function (failure) {
        clear(holder);
        holder.appendChild(element("p", "error", "读取地点状态失败：" + describe(failure)));
      });
  }

  function confirmSingleSuggestion(assetId, holder, preview, requestId, button) {
    request("/assets/" + encodeURIComponent(assetId) + "/place-assignment", {
        method: "PUT",
        body: {
          action: "assign",
          target_place_id: preview.target_place_id,
          request_id: requestId,
          expected_revision: preview.expected_revision,
          suggestion_token: preview.suggestion_token,
          origin: "CONFIRMED_SUGGESTION",
        },
      })
      .then(function (assigned) {
        var message =
          "已确认照片 #" +
          assetId +
          " 的地点归属「" + preview.target_name + "」（地点编号 #" +
          preview.target_place_id +
          "）；操作记录 #" +
          String(assigned.body.operation_id) +
          " 已保存，该照片已从待确认建议中移除。";
        clear(holder);
        holder.appendChild(element("p", "state-block", message));
        // The suggestion list is reloaded right away, so the same result is also kept in the
        // result log where it stays readable (the row itself is gone once it is assigned).
        appendResultLog("单条确认：" + message, false);
        state.suggested.frozen = null;
        loadSuggested(true, false);
        loadDirectory(true);
      })
      .catch(function (failure) {
        button.disabled = ["PLACE_ASSIGNMENT_CONFLICT", "PLACE_SUGGESTION_REVISION_STALE", "PLACE_NOT_FOUND"].includes(failure.code);
        clear(holder);
        holder.appendChild(
          element(
            "p",
            "error",
            "确认失败：" + describe(failure)
          )
        );
      });
  }

  function updateSelectionSummary() {
    var ids = selectedIds();
    var frozen = state.suggested.frozen;
    var line = "已选择 " + ids.length + " 张照片";
    if (frozen) {
      line += "（已固定 " + frozen.length + " 条建议，不含之后新增的建议）";
    }
    text(els.selectionSummary, line);
  }

  function syncSuggestionSelection() {
    Array.prototype.forEach.call(
      els.suggestedList.querySelectorAll("input[type=checkbox]"),
      function (box) {
        var selected = Boolean(state.selection[String(box.getAttribute("data-asset-id"))]);
        box.checked = selected;
        var row = box.parentNode;
        while (row && row !== els.suggestedList && row.getAttribute("data-asset-id") === null) row = row.parentNode;
        if (row && row !== els.suggestedList) row.setAttribute("data-selected", String(selected));
      }
    );
    updateSelectionSummary();
  }

  function selectSuggestionRange(assetId) {
    var rows = Array.prototype.slice.call(els.suggestedList.children || []);
    var from = rows.findIndex(function (row) { return row.getAttribute("data-asset-id") === state.selectionAnchor; });
    var to = rows.findIndex(function (row) { return row.getAttribute("data-asset-id") === assetId; });
    if (from < 0 || to < 0) {
      state.selectionAnchor = assetId;
      state.selection[assetId] = true;
      state.suggested.frozen = null;
      syncSuggestionSelection();
      return;
    }
    rows.slice(Math.min(from, to), Math.max(from, to) + 1).forEach(function (row) {
      state.selection[String(row.getAttribute("data-asset-id"))] = true;
    });
    state.selectionAnchor = assetId;
    state.suggested.frozen = null;
    syncSuggestionSelection();
  }

  function selectedIds() {
    return Object.keys(state.selection)
      .filter(function (key) {
        return state.selection[key];
      })
      .map(function (key) {
        return Number(key);
      })
      .sort(function (left, right) {
        return left - right;
      });
  }

  function selectPage() {
    Array.prototype.forEach.call(
      els.suggestedList.querySelectorAll("input[type=checkbox]"),
      function (box) {
        box.checked = true;
        var id = box.getAttribute("data-asset-id");
        if (id) {
          state.selection[String(id)] = true;
        }
      }
    );
    state.suggested.frozen = null;
    syncSuggestionSelection();
  }

  function invertLoadedSuggestions() {
    Array.prototype.forEach.call(
      els.suggestedList.querySelectorAll("input[type=checkbox]"),
      function (box) {
        var id = String(box.getAttribute("data-asset-id"));
        state.selection[id] = !Boolean(state.selection[id]);
      }
    );
    state.suggested.frozen = null;
    syncSuggestionSelection();
  }

  function clearSuggestionSelection() {
    state.selection = {};
    state.selectionAnchor = null;
    state.suggested.frozen = null;
    syncSuggestionSelection();
  }

  //: ``全选结果`` must freeze an asset_id snapshot instead of re-running the query later.
  function freezeAll() {
    var ids = [];
    var params = new URLSearchParams();
    params.set("place_state", "suggested");
    params.set("order", "asset_id");
    params.set("limit", String(SNAPSHOT_PAGE_LIMIT));
    if (state.suggested.revision !== null) {
      params.set("suggestion_revision", String(state.suggested.revision));
    }
    function step(cursor) {
      if (cursor) {
        params.set("cursor", cursor);
      }
      return request("/assets?" + params.toString()).then(function (result) {
        var body = result.body || {};
        (body.assets || []).forEach(function (asset) {
          if (ids.length < SNAPSHOT_CAP) {
            ids.push(Number(asset.asset_id));
          }
        });
        if (body.has_more && body.next_cursor && ids.length < SNAPSHOT_CAP) {
          return step(body.next_cursor);
        }
        return ids;
      });
    }
    setStatus(els.suggestedStatus, "正在跨页固定待确认建议…");
    step(null)
      .then(function (frozen) {
        state.suggested.frozen = frozen;
        state.selection = {};
        state.selectionAnchor = null;
        frozen.forEach(function (assetId) {
          state.selection[String(assetId)] = true;
        });
        setStatus(
          els.suggestedStatus,
          "已固定 " +
            frozen.length +
            " 条待确认建议。提交范围以当前选择为准。" +
            (frozen.length >= SNAPSHOT_CAP ? "（已达清单上限 " + SNAPSHOT_CAP + " 条）" : "")
        );
        syncSuggestionSelection();
      })
      .catch(function (failure) {
        setStatus(
          els.suggestedStatus,
          (failure.code === "PLACE_SUGGESTION_REVISION_STALE"
            ? "建议清单已更新，请重新加载后再操作："
            : "固定建议清单失败：") + describe(failure),
          "error"
        );
      });
  }

  function runBatch(action) {
    setError(els.batchError, "");
    var ids = selectedIds();
    if (!ids.length) {
      setError(els.batchError, "请先勾选照片（或用“全选已加载”/“跨页固定建议”）。");
      return;
    }
    var target = null;
    if (action === "assign") {
      target = state.batchTargetRef;
      if (target === null) {
        setError(els.batchError, "请按地点名称搜索并选择一个真实来源地点。");
        return;
      }
    }
    clear(els.batchLog);
    state.batchOutcome = { processed: 0, failed: false };
    els.batchResultDetails.open = false;
    text(els.batchResultSummary, "正在整理所选照片…");
    setStatus(els.suggestedStatus, "正在核对所选照片是否有更新…");
    collectItemRevisions(ids)
      .then(function (states) {
        var chunks = [];
        for (var index = 0; index < states.length; index += MAX_BATCH) {
          chunks.push(states.slice(index, index + MAX_BATCH));
        }
        setStatus(
          els.suggestedStatus,
          "已固定 " +
            states.length +
            " 张照片，按每批最多 " +
            MAX_BATCH +
            " 张依次保存，共 " +
            chunks.length +
            " 批。"
        );
        return chunks.reduce(function (chain, chunk, chunkIndex) {
          return chain.then(function (stopped) {
            if (stopped) {
              appendBatchLog(
                chunkIndex + 1,
                chunk.length,
                "未提交（前一批失败，后续批次已停止）",
                true
              );
              return true;
            }
            var items = chunk.map(function (item) {
              return {
                asset_id: item.asset_id,
                action: action,
                target_place_ref: action === "assign" ? target : null,
                expected_revision: item.expected_revision,
              };
            });
            return request("/place-assignments/batch", {
              method: "POST",
              body: { request_id: newRequestId("ui-batch"), items: items },
            })
              .then(function (result) {
                var body = result.body || {};
                appendBatchLog(
                  chunkIndex + 1,
                  chunk.length,
                  (action === "assign" ? "已确认地点归属" : action === "unassign" ? "已取消地点归属" : "已恢复自动判断") +
                    (body.changed ? "。" : "；照片状态没有变化。"),
                  false
                );
                return false;
              })
              .catch(function (failure) {
                appendBatchLog(
                  chunkIndex + 1,
                  chunk.length,
                  "失败 " + describe(failure) + "（整批未部分提交）",
                  true
                );
                return true;
              });
          });
        }, Promise.resolve(false));
      })
      .then(function () {
        state.suggested.frozen = null;
        loadSuggested(true, false);
        loadDirectory(true);
      })
      .catch(function (failure) {
        setError(els.batchError, "批量操作失败：" + describe(failure));
        text(els.batchResultSummary, "整理未完成，请检查失败原因。");
        els.batchResultDetails.open = true;
      });
  }

  function collectItemRevisions(ids) {
    var states = [];
    var chain = Promise.resolve();
    ids.forEach(function (assetId) {
      chain = chain.then(function () {
        return request("/assets/" + encodeURIComponent(assetId) + "/place").then(function (result) {
          var body = result.body || {};
          var assignment = body.assignment;
          states.push({
            asset_id: Number(assetId),
            expected_revision: assignment ? Number(assignment.revision) : 0,
          });
        });
      });
    });
    return chain.then(function () {
      return states;
    });
  }

  function appendBatchLog(index, size, message, failed) {
    if (!state.batchOutcome) state.batchOutcome = { processed: 0, failed: false };
    if (!failed) state.batchOutcome.processed += size;
    if (failed) state.batchOutcome.failed = true;
    text(els.batchResultSummary, state.batchOutcome.failed
      ? "已处理 " + state.batchOutcome.processed + " 张；部分失败或未提交，请查看详情。"
      : "已处理 " + state.batchOutcome.processed + " 张。 ");
    if (failed) els.batchResultDetails.open = true;
    els.batchLog.appendChild(
      element("li", failed ? "error" : null, "第 " + index + " 批（" + size + " 项）：" + message)
    );
  }

  function appendResultLog(message, failed) {
    text(els.batchResultSummary, message);
    if (failed) els.batchResultDetails.open = true;
    els.batchLog.appendChild(element("li", failed ? "error" : null, message));
  }
  // ---------------------------------------------------------------------- picker
  function invalidatePickerSearch() {
    if (!state.pickerSearching) return;
    state.pickerRequestSeq += 1;
    if (state.pickerController) state.pickerController.abort();
    state.pickerController = null;
    state.pickerSearching = false;
    clear(els.pickerResults);
    els.pickerResults.appendChild(element("li", "hint", "地点名称已更改，请重新搜索。"));
  }

  function searchPlacesForPicker() {
    var name = els.pickerName.value.trim();
    var seq = ++state.pickerRequestSeq;
    if (state.pickerController) state.pickerController.abort();
    state.pickerController = null;
    state.pickerSearching = false;
    clear(els.pickerResults);
    if (!name) {
      els.pickerResults.appendChild(element("li", "hint", "请输入地点名称后搜索。"));
      return;
    }
    els.pickerResults.appendChild(element("li", "hint", "正在搜索地点…"));
    var controller = typeof window.AbortController === "function" ? new window.AbortController() : null;
    state.pickerController = controller;
    state.pickerSearching = true;
    request("/places/choices?" + new URLSearchParams({ name: name }).toString(),
      controller ? {signal: controller.signal} : {})
      .then(function (result) {
        if (seq !== state.pickerRequestSeq || els.pickerName.value.trim() !== name) return;
        state.pickerController = null;
        state.pickerSearching = false;
        var body = result.body || {};
        var places = body.choices || [];
        clear(els.pickerResults);
        if (!places.length) {
          els.pickerResults.appendChild(element("li", "hint", "没有匹配的地点。"));
          return;
        }
        places.forEach(function (place) {
          var row = element("li", "card place-row");
          row.appendChild(element("p", null, place.name + (place.parent ? " · " + place.parent : "") + "（" + place.kind + " · " + place.source + "）"));
          row.appendChild(element("p", "chain", place.source_id + " · " + place.dataset_version));
          var use = element("button", null, "选为批量目标");
          use.type = "button";
          use.addEventListener("click", function () {
            state.batchTargetRef = place.selection_ref;
            els.targetPlaceId.value = place.name + (place.parent ? " · " + place.parent : "") + "（" + place.source + "）";
            setStatus(
              els.suggestedStatus,
              "批量目标已绑定已验证来源：" + place.name + (place.parent ? " · " + place.parent : "") + "（" + place.source + "）。"
            );
          });
          row.appendChild(use);
          els.pickerResults.appendChild(row);
        });
      })
      .catch(function (failure) {
        if (seq !== state.pickerRequestSeq || els.pickerName.value.trim() !== name) return;
        state.pickerController = null;
        state.pickerSearching = false;
        clear(els.pickerResults);
        els.pickerResults.appendChild(
          element("li", "error", "搜索地点失败：" + describe(failure))
        );
      });
  }

  // ------------------------------------------------------------------------- boot
  function boot() {
    els = {
      appMeta: document.getElementById("app-meta"),
      notice: document.getElementById("notice"),
      datasetBody: document.getElementById("dataset-body"),
      datasetReload: document.getElementById("dataset-reload"),
      dirName: document.getElementById("dir-name"),
      dirKind: document.getElementById("dir-kind"),
      dirLifecycle: document.getElementById("dir-lifecycle"),
      dirParent: document.getElementById("dir-parent"),
      dirAncestor: document.getElementById("dir-ancestor"),
      dirLimit: document.getElementById("dir-limit"),
      directoryFilters: document.getElementById("directory-filters"),
      directoryStatus: document.getElementById("directory-status"),
      directoryList: document.getElementById("directory-list"),
      dirMore: document.getElementById("dir-more"),
      directoryRevision: document.getElementById("directory-revision"),
      createForm: document.getElementById("create-form"),
      createKind: document.getElementById("create-kind"),
      createName: document.getElementById("create-name"),
      createParent: document.getElementById("create-parent"),
      createParentName: document.getElementById("create-parent-name"),
      createParentResults: document.getElementById("create-parent-results"),
      createParentMore: document.getElementById("create-parent-more"),
      editPlaceNameSearch: document.getElementById("edit-place-name-search"),
      editPlaceResults: document.getElementById("edit-place-results"),
      editPlaceMore: document.getElementById("edit-place-more"),
      createAliases: document.getElementById("create-aliases"),
      createError: document.getElementById("create-error"),
      editPlaceId: document.getElementById("edit-place-id"),
      editLoadButton: document.getElementById("edit-load-button"),
      editForm: document.getElementById("edit-form"),
      editHeading: document.getElementById("edit-heading"),
      editName: document.getElementById("edit-name"),
      editAliases: document.getElementById("edit-aliases"),
      editRevision: document.getElementById("edit-revision"),
      editReload: document.getElementById("edit-reload"),
      editError: document.getElementById("edit-error"),
      suggestedLimit: document.getElementById("suggested-limit"),
      suggestedLoad: document.getElementById("suggested-load"),
      suggestedMore: document.getElementById("suggested-more"),
      suggestedFreeze: document.getElementById("suggested-freeze"),
      suggestedStatus: document.getElementById("suggested-status"),
      suggestedList: document.getElementById("suggested-list"),
      suggestedSelectPage: document.getElementById("suggested-select-page"),
      suggestedInvertLoaded: document.getElementById("suggested-invert-loaded"),
      suggestedClear: document.getElementById("suggested-clear"),
      selectionSummary: document.getElementById("selection-summary"),
      targetPlaceId: document.getElementById("target-place-id"),
      pickerName: document.getElementById("picker-name"),
      pickerSearch: document.getElementById("picker-search"),
      pickerResults: document.getElementById("picker-results"),
      batchAssign: document.getElementById("batch-assign"),
      batchUnassign: document.getElementById("batch-unassign"),
      batchRestore: document.getElementById("batch-restore"),
      batchError: document.getElementById("batch-error"),
      batchLog: document.getElementById("batch-log"),
      batchResultSummary: document.getElementById("batch-result-summary"),
      batchResultDetails: document.getElementById("batch-result-details"),
    };

    els.directoryFilters.addEventListener("submit", function (event) {
      event.preventDefault();
      state.directory.limit = Number(els.dirLimit.value) || DEFAULT_LIMIT;
      loadDirectory(true);
    });
    document.getElementById("dir-reset").addEventListener("click", function () {
      els.directoryFilters.reset();
      state.directory.limit = Number(els.dirLimit.value) || DEFAULT_LIMIT;
      loadDirectory(true);
    });
    els.dirMore.addEventListener("click", function () {
      loadDirectory(false);
    });
    els.createForm.addEventListener("submit", submitCreate);
    els.createParentName.addEventListener("input", function () {
      state.parentSelection = null; els.createParent.value = ""; state.namePickers.parent.seq += 1;
      clear(els.createParentResults); els.createParentMore.hidden = true;
    });
    els.createParentName.addEventListener("keydown", function (event) {
      if (event.key === "Enter" && !event.isComposing) { event.preventDefault(); searchDirectoryPicker("parent", false); }
    });
    document.getElementById("create-parent-search").addEventListener("click", function () { searchDirectoryPicker("parent", false); });
    document.getElementById("create-parent-clear").addEventListener("click", function () {
      state.parentSelection = null; els.createParent.value = ""; els.createParentName.value = "";
      state.namePickers.parent.seq += 1; clear(els.createParentResults); els.createParentMore.hidden = true;
    });
    els.createParentMore.addEventListener("click", function () { searchDirectoryPicker("parent", true); });
    els.editPlaceNameSearch.addEventListener("input", function () {
      state.namePickers.edit.seq += 1; state.edit.requestSeq += 1; state.edit.place = null; els.editForm.hidden = true;
      clear(els.editPlaceResults); els.editPlaceMore.hidden = true;
    });
    els.editLoadButton.addEventListener("click", function () { searchDirectoryPicker("edit", false); });
    els.editPlaceMore.addEventListener("click", function () { searchDirectoryPicker("edit", true); });
    document.getElementById("edit-load").addEventListener("submit", function (event) { event.preventDefault(); searchDirectoryPicker("edit", false); });
    els.editForm.addEventListener("submit", submitEdit);
    els.editReload.addEventListener("click", function () {
      if (state.edit.place) {
        delete state.placeIndex[String(state.edit.place.place_id)];
      }
      loadPlaceIntoEditor(els.editPlaceId.value);
    });
    els.datasetReload.addEventListener("click", function () {
      panelLoaded.datasets = false;
      loadDatasets();
    });

    els.suggestedLimit.addEventListener("change", function () {
      state.suggested.limit = Number(els.suggestedLimit.value) || DEFAULT_LIMIT;
    });
    els.suggestedLoad.addEventListener("click", function () {
      state.suggested.limit = Number(els.suggestedLimit.value) || DEFAULT_LIMIT;
      loadSuggested(true, false);
    });
    els.suggestedMore.addEventListener("click", function () {
      loadSuggested(false, true);
    });
    els.suggestedFreeze.addEventListener("click", freezeAll);
    els.suggestedSelectPage.addEventListener("click", selectPage);
    els.suggestedClear.addEventListener("click", clearSuggestionSelection);
    els.suggestedInvertLoaded.addEventListener("click", invertLoadedSuggestions);
    els.pickerName.addEventListener("input", invalidatePickerSearch);
    els.pickerSearch.addEventListener("click", searchPlacesForPicker);
    els.batchAssign.addEventListener("click", function () {
      runBatch("assign");
    });
    els.batchUnassign.addEventListener("click", function () {
      runBatch("unassign");
    });
    els.batchRestore.addEventListener("click", function () {
      runBatch("restore_auto");
    });


    state.directory.limit = Number(els.dirLimit.value) || DEFAULT_LIMIT;
    state.suggested.limit = Number(els.suggestedLimit.value) || DEFAULT_LIMIT;
    updateSelectionSummary();
    probeCapabilities();
    setupDeferredPanels();
  }

  function setupDeferredPanels() {
    var panels = [
      { id: "panel-datasets", key: "datasets", observe: true, load: function () { if (!panelLoaded.datasets) loadDatasets(); } },
      { id: "panel-directory", key: "directory", observe: false, load: function () { if (!panelLoaded.directory) loadDirectory(true); } },
    ];
    function loadForHash() {
      if (!document.body || (document.body.dataset.placeAlbumView !== "list" && document.body.dataset.placeAlbumView !== "manage")) return;
      var hash = String(window.location.hash || "").slice(1);
      panels.forEach(function (panel) { if (panel.id === hash) panel.load(); });
    }
    function loadForManagementPanel(event) {
      if (!document.body || document.body.dataset.placeAlbumView !== "manage") return;
      var id = event && event.detail && event.detail.id;
      var panel = panels.find(function (item) { return item.id === id; });
      if (panel && !document.getElementById(panel.id).hidden) panel.load();
    }
    function loadFallbackVisiblePanels() {
      if (typeof window.IntersectionObserver === "function" ||
          (!document.body || document.body.dataset.placeAlbumView !== "manage")) return;
      var activeId = String(window.location.hash || "").slice(1);
      var panel = panels.find(function (item) { return item.id === activeId && item.observe; });
      if (panel && !document.getElementById(panel.id).hidden) panel.load();
    }
    window.addEventListener("place-album-list-visible", loadFallbackVisiblePanels);
    if (typeof window.IntersectionObserver === "function") {
      var observer = new window.IntersectionObserver(function (entries) {
        entries.forEach(function (entry) {
          if (!entry.isIntersecting) return;
          if (!document.body || (document.body.dataset.placeAlbumView !== "list" && document.body.dataset.placeAlbumView !== "manage")) return;
          if (entry.target.hidden) return;
          var panel = panels.find(function (item) { return item.id === entry.target.id; });
          if (panel) panel.load();
        });
      }, { rootMargin: "160px" });
      panels.forEach(function (panel) {
        if (!panel.observe) return;
        var node = document.getElementById(panel.id);
        if (node) observer.observe(node);
      });
    }
    window.addEventListener("hashchange", loadForHash);
    window.addEventListener("place-management-panel-visible", loadForManagementPanel);
    loadForHash();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();
