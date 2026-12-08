(function () {
  "use strict";

  function format(value, omitTimezone) {
    if (value === null || value === undefined) return "";
    var result = String(value)
      .replace("T", " ")
      .replace(/(\d{2}:\d{2}:\d{2})\.\d+(?=(?:Z|[+-]\d{2}:?\d{2})?$)/, "$1");
    if (omitTimezone) result = result.replace(/(?:Z|[+-]\d{2}:?\d{2})$/, "");
    return result;
  }

  function versionCacheKey() {
    var match = typeof document !== "undefined" && document.cookie.match(/(?:^|;\s*)ps_csrf=([^;]+)/);
    if (!match) return "";
    var a = 2166136261, b = 5381, token = match[1];
    for (var i = 0; i < token.length; i++) {
      a = Math.imul(a ^ token.charCodeAt(i), 16777619);
      b = Math.imul(b, 33) ^ token.charCodeAt(i);
    }
    return "aisearch.sidebar.version.v2." + (a >>> 0).toString(16) + "." + (b >>> 0).toString(16);
  }
  function cachedVersion() {
    try { var key = versionCacheKey(); return key ? window.sessionStorage.getItem(key) || "" : ""; } catch (_) { return ""; }
  }
  function showCachedVersion() {
    var label = cachedVersion(), target = document.getElementById("app-meta");
    if (label && target) target.textContent = label;
    return label;
  }

  function versionLabel(body) {
    var version = body && body.app_version;
    var schema = body && body.schema_version;
    if (version === null || version === undefined) return "版本信息暂不可用";
    var schemaLabel = schema === null || schema === undefined
      ? "尚未初始化" : "V" + String(schema).replace(/^v/i, "");
    var label = "v" + String(version).replace(/^v/i, "") + "\n图库格式 " + schemaLabel;
    try { var key = versionCacheKey(); if (key) window.sessionStorage.setItem(key, label); } catch (_) {}
    return label;
  }

  window.AIPhotoTime = Object.freeze({ format: format, versionLabel: versionLabel, showCachedVersion: showCachedVersion });
  if (typeof document !== "undefined") {
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", showCachedVersion);
    else showCachedVersion();
  }
})();
