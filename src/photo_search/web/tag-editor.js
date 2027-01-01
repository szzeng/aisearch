(function () {
  "use strict";

  function el(tag, text, cls) {
    const n = document.createElement(tag);
    if (text != null) n.textContent = text;
    if (cls) n.className = cls;
    return n;
  }

  function button(text, fn) {
    const b = el("button", text);
    b.type = "button";
    b.addEventListener("click", fn);
    return b;
  }

  function id() {
    return window.crypto && window.crypto.randomUUID ? window.crypto.randomUUID() :
      Date.now().toString(36) + "-" + Math.random().toString(36).slice(2);
  }

  async function request(path, body, signal) {
    const opts = {credentials:"same-origin", cache:"no-store", signal, headers:{Accept:"application/json"}};
    if (body) {
      const cookie = document.cookie.match(/(?:^|;\s*)ps_csrf=([^;]+)/);
      opts.method = "POST";
      opts.headers["Content-Type"] = "application/json";
      opts.headers["X-CSRF-Token"] = cookie ? decodeURIComponent(cookie[1]) : "";
      opts.body = JSON.stringify(body);
    }
    const response = await fetch("/api/v1/tags" + path, opts);
    if (response.ok) return response.json();
    const error = new Error();
    error.status = response.status;
    if (response.status === 409 && response.json) {
      const payload = await response.json().catch(() => null);
      if (payload && payload.code === "TAG_CONFLICT") error.message = payload.message;
    }
    throw error;
  }

  function message(error) {
    if (error.status === 409) return error.message || "标签或照片状态已变化，请重新读取后再试。";
    if (error.status === 401) return "登录已失效，请重新打开本机应用。";
    return "操作未完成，请检查当前图库后重试。";
  }

  function notify(libraryId, tagId, assetIds, action, stale) {
    window.dispatchEvent(new CustomEvent("photo-tags-changed", {
      detail:{libraryId, tagId, assetIds:assetIds.slice(), action, stale}
    }));
  }

  function decision(item, ids, action, label) {
    if (!window.confirm(label + "“" + item.name + "”，共 " + ids.length + " 张照片？")) return null;
    return {tag_id:item.tag_id, expected_version:item.member_version, asset_ids:ids.slice(), action};
  }

  // A detail-row correction uses the version the user actually saw.
  function correction(item, assetId, libraryId, isCurrent, status, setSaving) {
    const personal = item.kind === "PERSONAL", excluded = item.decision === "EXCLUDE";
    const action = personal || excluded ? "RESTORE" : "EXCLUDE";
    const label = personal ? "移除个人标签" : excluded ? "恢复自动" : "移出主题";
    const ids = [Number(assetId)], requestId = id();
    const control = button(label, async () => {
      if (control.disabled || !isCurrent() || !libraryId || !Number.isSafeInteger(ids[0])) return;
      const body = decision(item, ids, action, label);
      if (!body || !setSaving(true)) return;
      control.disabled = true;
      try {
        await request("/decide", {...body, library_id:libraryId, request_id:requestId});
        notify(libraryId, item.tag_id, ids, action, !isCurrent());
      } catch (error) {
        if (isCurrent()) status.textContent = message(error);
        control.disabled = false;
      } finally {
        setSaving(false);
      }
    });
    control.setAttribute("aria-label", label + "“" + item.name + "”");
    return control;
  }

  function open(mode, ids, config = {}) {
    const manage = mode === "manage";
    let lib = config.libraryId || "", seq = 0, busy = false, after = 0, inactive = false;
    let timer, readController;
    const retryIds = new Map();
    const dialog = el("dialog", null, "photo-tags-dialog");
    const heading = el("h2", manage ? "标签管理" : "编辑照片标签");
    dialog.setAttribute("aria-label", heading.textContent);
    const desc = el("p", manage ?
      "停用会保留已有照片关联，可以随时恢复。" :
      "为选中的 " + ids.length + " 张照片操作，每次选择一个标签。", "hint");
    const controls = el("div", null, "photo-tags-controls"), input = el("input");
    const list = el("div", null, "photo-tags-list"), status = el("p", "", "hint");
    const footer = el("div", null, "photo-tags-footer");
    status.setAttribute("role", "status");
    input.type = "search";
    input.maxLength = 100;
    input.placeholder = "查找标签";
    input.setAttribute("aria-label", "查找标签");
    controls.append(input);
    const more = button("加载更多", () => load(false));
    const close = button("关闭", () => { if (!busy) dialog.close(); });
    footer.append(more, close);
    dialog.append(heading, desc, controls, status, list, footer);
    document.body.appendChild(dialog);

    function valid() { return dialog.open && (!config.isCurrent || config.isCurrent()); }
    function cancelRead() {
      seq++;
      clearTimeout(timer);
      if (readController) readController.abort();
    }

    async function perform(path, body, action) {
      if (!valid() || busy) return;
      if (!lib) { status.textContent = "无法确定当前图库，请重新打开。"; return; }
      cancelRead();
      busy = close.disabled = input.disabled = true;
      status.textContent = "正在保存…";
      body.library_id = lib;
      const retryKey = path + JSON.stringify(body);
      if (!retryIds.has(retryKey)) retryIds.set(retryKey, id());
      body.request_id = retryIds.get(retryKey);
      try {
        const result = await request(path, body);
        retryIds.delete(retryKey);
        notify(lib, result.tag_id, ids, action, !valid());
        if (!valid()) { dialog.close(); return; }
        if (manage) {
          if (action === "CREATE") {
            inactive = false;
            toggle.textContent = "查看已停用";
            input.value = body.name;
          }
          load(true);
        } else if (action === "CREATE") {
          list.replaceChildren();
          after = null;
          more.hidden = true;
          input.value = body.name;
          row({...result, kind:"PERSONAL", name:body.name, active:true, pinned:false});
          status.textContent = "标签已新建，确认后可加入所选照片。";
        } else dialog.close();
      } catch (error) {
        if (valid()) status.textContent = message(error);
      } finally {
        busy = close.disabled = input.disabled = false;
      }
    }

    function row(item) {
      const wrap = el("div", null, "photo-tags-row");
      const title = el("span", item.name + (item.kind === "SYSTEM" ? " · 系统主题" : " · 我的标签") +
        (!item.active ? " · 已停用" : "") + (item.pinned ? " · 已置顶" : ""));
      const actions = el("div", null, "photo-tags-actions");
      wrap.append(title, actions);
      async function update(field, value, label) {
        let prompt = field === "name" ? "将“" + item.name + "”重命名为“" + value + "”？" :
          label + "“" + item.name + "”？" + (field === "active" && !value ? "停用后保留已有照片关联。" : "");
        if (busy || !valid()) return;
        let referenceVersion;
        if (field === "active" && !value) {
          busy = close.disabled = input.disabled = true;
          status.textContent = "正在检查智能合集引用…";
          try {
            const refs = await request("/" + encodeURIComponent(item.tag_id) + "/references?library_id=" + encodeURIComponent(lib));
            if (!valid()) return;
            if (!Number.isSafeInteger(refs.count) || refs.count < 0 || !Array.isArray(refs.names) ||
                !/^[0-9a-f]{64}$/.test(refs.reference_version || "")) throw new Error("invalid references");
            referenceVersion = refs.reference_version;
            prompt += refs.count ? " 有 " + refs.count + " 个智能合集引用此标签（" + refs.names.join("、") +
              (refs.count > refs.names.length ? "等" : "") + "），停用后需恢复标签或替换规则。" : " 当前没有智能合集引用。";
            status.textContent = "";
          } catch (error) {
            if (valid()) status.textContent = message(error);
            return;
          } finally { busy = close.disabled = input.disabled = false; }
        }
        if (valid() && window.confirm(prompt)) {
          const body = {tag_id:item.tag_id, expected_version:item.member_version, [field]:value};
          if (referenceVersion) body.reference_version = referenceVersion;
          perform("/update", body, field.toUpperCase());
        }
      }
      function decide(action, label) {
        if (busy || !valid()) return;
        const body = decision(item, ids, action, label);
        if (body) perform("/decide", body, action);
      }
      if (manage) {
        if (item.kind !== "SYSTEM") {
          actions.append(button("重命名", () => {
            const name = readName("输入新的标签名称", item.name);
            if (name) update("name", name);
          }));
          const label = item.active ? "停用" : "恢复";
          actions.append(button(label, () => update("active", !item.active, label)));
        }
        const pin = item.pinned ? "取消置顶" : "置顶";
        if (item.active) actions.append(button(pin, () => update("pinned", !item.pinned, pin)));
      } else {
        actions.append(button("加入", () => decide("INCLUDE", "加入标签")));
        if (item.kind === "SYSTEM") {
          actions.append(button("排除", () => decide("EXCLUDE", "排除标签")));
          actions.append(button("恢复自动", () => decide("RESTORE", "恢复自动判断")));
        } else actions.append(button("移除", () => decide("RESTORE", "移除标签")));
      }
      list.append(wrap);
    }

    async function load(reset) {
      if (!valid()) return;
      cancelRead();
      if (reset) { after = 0; list.replaceChildren(); list.scrollTop = 0; }
      readController = typeof AbortController === "function" ? new AbortController() : null;
      const token = seq;
      more.hidden = true;
      status.textContent = "正在读取标签…";
      try {
        const page = await request("/options?query=" + encodeURIComponent(input.value.trim()) +
          "&after=" + after + "&limit=50&inactive=" + inactive, null, readController && readController.signal);
        if (!valid() || token !== seq) return;
        if (lib && lib !== page.library_id) { status.textContent = "当前图库已变化，请重新打开。"; return; }
        lib = page.library_id;
        (page.items || []).forEach(row);
        after = page.next_after;
        more.hidden = after == null;
        status.textContent = list.children.length ? "" : "没有找到标签。";
      } catch (error) {
        if (valid() && token === seq) { status.textContent = message(error); more.hidden = false; }
      }
    }
    function readName(prompt, original = "") {
      if (busy || !valid()) return;
      const value = window.prompt(prompt, original);
      if (value == null) return;
      const name = value.trim();
      if (name && Array.from(name).length <= 100) return name;
      status.textContent = "请输入 1 至 100 个字符的标签名称。";
    }
    input.addEventListener("input", () => {
      cancelRead();
      list.replaceChildren();
      more.hidden = true;
      timer = setTimeout(() => load(true), 250);
    });
    const toggle = button("查看已停用", () => {
      if (busy) return;
      inactive = !inactive;
      toggle.textContent = inactive ? "查看启用中" : "查看已停用";
      load(true);
    });
    if (manage) controls.append(toggle);
    controls.append(button("新建个人标签", () => {
      const name = readName("输入个人标签名称");
      if (name && window.confirm("新建个人标签“" + name + "”？")) perform("/create", {name}, "CREATE");
    }));
    dialog.addEventListener("cancel", e => { if (busy) e.preventDefault(); });
    dialog.addEventListener("close", () => { cancelRead(); dialog.remove(); });
    dialog.showModal();
    load(true);
    return dialog;
  }

  window.PhotoTags = {
    edit(assetIds, options) {
      const ids = Array.from(new Set((assetIds || []).map(Number)));
      if (!ids.length || ids.length > 100 || ids.some(value => !Number.isSafeInteger(value) || value < 1)) {
        window.alert("请选择 1 至 100 张照片。");
        return null;
      }
      return open("edit", ids, options);
    },
    manage: libraryId => open("manage", [], {libraryId}),
    correction
  };
})();
