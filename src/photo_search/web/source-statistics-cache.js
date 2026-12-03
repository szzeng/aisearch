/* Display-only source statistics. Storage failures are deliberately non-fatal. */
(function (root) {
  "use strict";
  var KEY = "aisearch.source-statistics.v1";
  var VERSION = 1;
  function storage() { try { return root.localStorage; } catch (_) { return null; } }
  function read() {
    try {
      var s = storage(), data = s && JSON.parse(s.getItem(KEY) || "null");
      return data && data.cache_version === VERSION && Array.isArray(data.snapshots) ? data.snapshots.map(clean).filter(Boolean) : [];
    } catch (_) { return []; }
  }
  function clean(item) {
    if (!item || !/^\d+$/.test(String(item.source_id)) || !/^[a-f0-9]{64}$/.test(item.root_fingerprint || "")) return null;
    var counts = {}, input = item.counts || {};
    ["assets", "locations_present", "locations_missing"].forEach(function (key) {
      if (Number.isSafeInteger(input[key]) && input[key] >= 0) counts[key] = input[key];
    });
    var rows = Array.isArray(item.detail_rows) ? item.detail_rows.filter(function (row) {
      return Array.isArray(row) && row.length === 2 && typeof row[0] === "string" && typeof row[1] === "string" && row[0].length < 100 && row[1].length < 500;
    }).map(function (row) { return [row[0], row[1]]; }) : [];
    return {source_id: String(item.source_id), root_fingerprint: item.root_fingerprint,
      fetched_at: typeof item.fetched_at === "string" ? item.fetched_at : "", counts: counts,
      detail_rows: rows, stale: item.stale === true};
  }
  function write(items) {
    var s = storage(); if (!s) return false;
    try {
      var existing;
      try { existing = JSON.parse(s.getItem(KEY) || "null"); } catch (_) { existing = null; }
      if (existing && Number(existing.cache_version) > VERSION) return false;
      var safe = items.map(clean).filter(Boolean).sort(function (a, b) { return b.fetched_at.localeCompare(a.fetched_at); });
      while (safe.length) {
        try { s.setItem(KEY, JSON.stringify({cache_version: VERSION, snapshots: safe})); return true; }
        catch (_) { safe.pop(); }
      }
      if (!items.length) { s.setItem(KEY, JSON.stringify({cache_version: VERSION, snapshots: []})); return true; }
      return false;
    } catch (_) { return false; }
  }
  async function fingerprint(path) {
    if (!path || !root.crypto || !root.crypto.subtle || typeof TextEncoder !== "function") return null;
    try {
      var bytes = new TextEncoder().encode(path.normalize("NFC"));
      var digest = await root.crypto.subtle.digest("SHA-256", bytes);
      return Array.from(new Uint8Array(digest), function (b) { return b.toString(16).padStart(2, "0"); }).join("");
    } catch (_) { return null; }
  }
  root.SourceStatisticsCache = {read: read, write: write, clean: clean, fingerprint: fingerprint, now: function () { return new Date().toISOString(); }};
})(window);
