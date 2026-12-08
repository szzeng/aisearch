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

  function versionLabel(body) {
    var version = body && body.app_version;
    var schema = body && body.schema_version;
    if (version === null || version === undefined) return "版本信息暂不可用";
    var schemaLabel = schema === null || schema === undefined
      ? "尚未初始化" : "V" + String(schema).replace(/^v/i, "");
    return "v" + String(version).replace(/^v/i, "") + "\n图库格式 " + schemaLabel;
  }

  window.AIPhotoTime = Object.freeze({ format: format, versionLabel: versionLabel });
})();
