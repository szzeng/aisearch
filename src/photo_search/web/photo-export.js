/* Selected originals: native Windows folder export and ZIP fallback. */
(function () {
  "use strict";
  var API = "/api/v1/photo-exports", active = null, nativeAvailable = false, listeners = [];
  function csrf() { var m = document.cookie.match(/(?:^|;\s*)ps_csrf=([^;]+)/); return m ? decodeURIComponent(m[1]) : ""; }
  async function request(path, options) {
    options = options || {}; options.credentials = "same-origin";
    if (options.method === "POST") options.headers = {"Content-Type":"application/json", "X-CSRF-Token":csrf()};
    var response = await fetch(API + path, options), body = await response.json();
    if (!response.ok) throw new Error(body.message || body.detail || "请求失败");
    return body;
  }
  function uniqueId() {
    if (typeof crypto.randomUUID === "function") return crypto.randomUUID();
    var bytes = new Uint8Array(16); crypto.getRandomValues(bytes);
    return Array.from(bytes, function (n) { return n.toString(16).padStart(2, "0"); }).join("");
  }
  function button(label, fn) { var b = document.createElement("button"); b.type = "button"; b.textContent = label; b.addEventListener("click", fn); return b; }
  function show(title) {
    var dialog = document.createElement("dialog"); dialog.className = "photo-export-dialog";
    var heading = document.createElement("h2"); heading.textContent = title;
    var status = document.createElement("p"); status.setAttribute("role", "status"); status.setAttribute("aria-live", "polite");
    var info = document.createElement("p"), controls = document.createElement("div"), footer = document.createElement("div");
    dialog.append(heading, info, status, controls, footer); document.body.appendChild(dialog);
    footer.append(button("关闭", function () { if (!active || active.dialog !== dialog || !active.running) dialog.close(); }));
    dialog.addEventListener("cancel", function (event) { if (active && active.dialog === dialog && active.running) event.preventDefault(); });
    dialog.addEventListener("close", function () { if (active && active.dialog === dialog) active = null; dialog.remove(); });
    dialog.showModal(); return {dialog:dialog, info:info, status:status, controls:controls};
  }
  function readableSize(size) { if (size < 1024) return size + " B"; var units = ["KiB", "MiB", "GiB", "TiB"], i = -1; do { size /= 1024; i++; } while (size >= 1024 && i < units.length - 1); return size.toFixed(1) + " " + units[i]; }
  function summary(plan) {
    return "已选 " + plan.selected_count + " 项，可导出 " + plan.ready_count + " 项，跳过 " + plan.skipped_count + " 项。共 " + plan.total_file_count + " 个文件，含 " + plan.companion_count + " 个实况照片配套视频，约 " + readableSize(plan.estimated_bytes) + "。" +
      (plan.skipped.length ? " 跳过原因：" + Object.keys(plan.skipped_reason_counts).map(function (key) { return key + " " + plan.skipped_reason_counts[key]; }).join("，") : "");
  }
  async function zip(ui, plan) {
    var stopped = false, job = null, requestId = uniqueId(); active = {dialog:ui.dialog, running:true};
    async function cancel() {
      stopped = true;
      if (!job) { ui.status.textContent = "等待任务确认后取消；如网络中断，请继续查询。"; return; }
      try { await request("/zip/" + encodeURIComponent(job.export_id) + "/cancel", {method:"POST", body:"{}"}); }
      catch (error) { ui.status.textContent = "取消请求未完成，请继续查询：" + error.message; }
    }
    var cancelButton = button("取消", cancel);
    async function poll() {
      active.running = true; ui.controls.replaceChildren(cancelButton);
      try {
        if (!job) job = await request("/" + encodeURIComponent(plan.preview_id) + "/zip", {method:"POST", body:JSON.stringify({request_id:requestId})});
        while (true) {
          if (stopped) await request("/zip/" + encodeURIComponent(job.export_id) + "/cancel", {method:"POST", body:"{}"});
          job = await request("/zip/" + encodeURIComponent(job.export_id));
          ui.status.textContent = "ZIP：" + job.completed_files + " / " + job.total_files + " 个文件，" + readableSize(job.completed_bytes) + " / " + readableSize(job.total_bytes) + "（" + (job.total_bytes ? Math.floor(job.completed_bytes * 100 / job.total_bytes) : 0) + "%）；" + (job.current_file || "准备中") + "；跳过 " + plan.skipped_count + " 项";
          if (job.state !== "RUNNING") break;
          await new Promise(function (resolve) { setTimeout(resolve, 500); });
        }
        ui.controls.replaceChildren(); active.running = false;
        if (job.state === "READY") { var link = document.createElement("a"); link.href = API + "/zip/" + encodeURIComponent(job.export_id) + "/download"; link.textContent = "下载 ZIP"; ui.controls.append(link); ui.status.textContent = "ZIP 已生成，可下载（30 分钟内可重新下载）。"; }
        else ui.status.textContent = job.state === "CANCELLED" ? "已取消。" : "生成失败：" + job.error;
      } catch (error) {
        active.running = false; ui.status.textContent = "暂时无法确认 ZIP 状态：" + error.message + "。任务可能仍在后台运行。";
        ui.controls.replaceChildren(button("继续查询", poll), cancelButton);
      }
    }
    await poll();
  }
  async function folder(ui, plan, resume, copyConflicts) {
    var stopped = false, cancelled = false, job = null, requestId = uniqueId();
    active = {dialog:ui.dialog, running:true};
    async function stop(cancel) {
      stopped = true; cancelled = cancel;
      if (!job) { ui.status.textContent = "请在系统文件夹选择窗口中点击取消。"; return; }
      try { await request("/folder/status/" + encodeURIComponent(job.export_id) + "/stop", {method:"POST", body:JSON.stringify({cancel:cancel})}); }
      catch (error) { ui.status.textContent = "停止请求未完成，请继续查询：" + error.message; }
    }
    var pause = button("暂停", function () { stop(false); }), cancel = button("取消", function () { stop(true); });
    async function poll() {
      active.running = true; ui.controls.replaceChildren(pause, cancel);
      try {
        if (!job) {
          ui.status.textContent = "请在系统窗口中选择" + (resume ? "上次未完成导出的文件夹" : "存放导出文件夹的上级目录") + "。";
          var endpoint = resume ? "/folder/resume" : "/folder/start";
          var payload = {request_id:requestId, copy_conflicts:Boolean(copyConflicts)};
          if (!resume) payload.preview_id = plan.preview_id;
          job = await request(endpoint, {method:"POST", body:JSON.stringify(payload)});
          if (job.state === "CANCELLED_SELECTION") { active.running = false; ui.controls.replaceChildren(); ui.status.textContent = "已取消选择文件夹。"; return; }
        }
        while (true) {
          if (stopped) await request("/folder/status/" + encodeURIComponent(job.export_id) + "/stop", {method:"POST", body:JSON.stringify({cancel:cancelled})});
          job = await request("/folder/status/" + encodeURIComponent(job.export_id));
          var percent = job.total_bytes ? Math.floor(job.completed_bytes * 100 / job.total_bytes) : (job.total_files && job.completed_files === job.total_files ? 100 : 0);
          ui.status.textContent = "文件夹导出：" + job.completed_files + " / " + job.total_files + " 个文件，" + readableSize(job.completed_bytes) + " / " + readableSize(job.total_bytes) + "（" + percent + "%）" + (job.current_file ? "；当前：" + job.current_file : "") + (job.directory_name ? "；目录：" + job.directory_name : "");
          if (job.state !== "RUNNING") break;
          await new Promise(function (resolve) { setTimeout(resolve, 500); });
        }
        active.running = false; ui.controls.replaceChildren();
        if (job.state === "COMPLETED") ui.status.textContent += "。导出完成。";
        else {
          ui.status.textContent += "。" + (job.error || "任务未全部完成，已完成文件和清单已保留。") +
            (job.issues && job.issues.length ? " " + job.issues.map(function (item) { return (item.relative_path || "资产 " + item.asset_id) + "：" + item.reason; }).join("；") : "");
          ui.controls.append(button("恢复未完成导出", function () { folder(ui, null, true, false); }));
          ui.controls.append(button("冲突文件另存副本并恢复", function () { folder(ui, null, true, true); }));
        }
      } catch (error) {
        active.running = false; ui.status.textContent = "暂时无法确认文件夹任务状态：" + error.message + "。任务可能仍在后台运行。";
        ui.controls.replaceChildren(button("继续查询", poll), pause, cancel);
      }
    }
    await poll();
  }
  async function open(ids) {
    if (active && active.running) return;
    var ui = show("导出原文件"); active = {dialog:ui.dialog, running:true}; ui.status.textContent = "正在检查原文件…";
    try {
      var plan = await request("/preview", {method:"POST", body:JSON.stringify({asset_ids:ids.slice()})});
      active.running = false; ui.info.textContent = summary(plan);
      ui.status.textContent = plan.native_folder_available ? "选择导出方式。" : "当前系统不支持原生文件夹导出，可下载 ZIP。";
      if (plan.native_folder_available) { var nativeButton = button("导出到文件夹", function () { folder(ui, plan, false, false); }); nativeButton.disabled = !plan.files.length; ui.controls.append(nativeButton); }
      var zipButton = button("下载 ZIP", function () { zip(ui, plan); }); zipButton.disabled = !plan.files.length; ui.controls.append(zipButton);
    } catch (error) { active.running = false; ui.status.textContent = "预检查失败：" + error.message; }
  }
  function resume() { if (active && active.running) return; var ui = show("恢复导出"); folder(ui, null, true, false); }
  function onAvailability(callback) { listeners.push(callback); callback(nativeAvailable); }
  request("/folder/capabilities").then(function (result) { nativeAvailable = result.available === true; listeners.forEach(function (fn) { fn(nativeAvailable); }); }).catch(function () {});
  window.PhotoExport = {open:open, resume:resume, supported:function () { return nativeAvailable; }, onAvailability:onAvailability};
})();
