const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const { webcrypto } = require('node:crypto');
class Element {
  constructor(tag) { this.tagName = tag; this.children = []; this.listeners = {}; this.hidden = false; this.disabled = false; this.textContent = ''; }
  setAttribute() {}
  append(...items) { this.children.push(...items); }
  appendChild(item) { this.children.push(item); return item; }
  replaceChildren(...items) { this.children = items; }
  addEventListener(type, fn) { this.listeners[type] = fn; }
  click() { if (!this.disabled && this.listeners.click) return this.listeners.click({preventDefault(){}}); }
  showModal() {}
  close() { if (this.listeners.close) this.listeners.close(); }
  remove() {}
}
const dialogs = [], calls = [];
const document = {cookie:'ps_csrf=csrf', createElement:tag => new Element(tag), body:{appendChild(e){dialogs.push(e);}}};
const plan = {preview_id:'preview',native_folder_available:true,selected_count:1,ready_count:1,skipped_count:0,companion_count:0,total_file_count:1,estimated_bytes:8,skipped:[],skipped_reason_counts:{},files:[{file_id:'file',asset_id:1,kind:'original',relative_path:'library/photo.jpg',size:8,sha256:'a'.repeat(64)}]};
let folderPolls = 0, zipPolls = 0, zipCreates = 0, available = true;
async function fetch(url, options = {}) {
  calls.push({url, options});
  if (url.endsWith('/folder/capabilities')) return {ok:true,json:async()=>({available})};
  if (url.endsWith('/preview')) return {ok:true,json:async()=>({...plan,native_folder_available:available})};
  if (url.endsWith('/folder/start')) return {ok:true,json:async()=>({export_id:'folder1',state:'RUNNING'})};
  if (url.endsWith('/folder/resume')) return {ok:true,json:async()=>({export_id:'folder2',state:'RUNNING'})};
  if (url.endsWith('/folder/status/folder1')) {
    folderPolls++; if (folderPolls === 1) throw new Error('temporary network error');
    return {ok:true,json:async()=>({export_id:'folder1',state:'PAUSED',completed_files:0,total_files:1,completed_bytes:0,total_bytes:8,current_file:'',directory_name:'export',issues:[],error:''})};
  }
  if (url.endsWith('/folder/status/folder2')) return {ok:true,json:async()=>({export_id:'folder2',state:'COMPLETED',completed_files:1,total_files:1,completed_bytes:8,total_bytes:8,current_file:'',directory_name:'export',issues:[],error:''})};
  if (url.endsWith('/preview/zip')) { zipCreates++; return {ok:true,json:async()=>({export_id:'zip1',state:'RUNNING'})}; }
  if (url.endsWith('/zip/zip1')) {
    zipPolls++; if (zipPolls === 1) throw new Error('temporary network error');
    return {ok:true,json:async()=>({export_id:'zip1',state:'READY',completed_files:1,total_files:1,completed_bytes:8,total_bytes:8,current_file:'photo.jpg',error:''})};
  }
  throw new Error('unexpected URL '+url);
}
const window = {};
const context = {window, document, fetch, crypto:webcrypto, setTimeout, console, Map, Set, Number, JSON};
vm.runInNewContext(fs.readFileSync(process.argv[2], 'utf8'), context);
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
async function until(fn) { for (let i=0;i<300;i++) { if (await fn()) return; await sleep(5); } throw new Error('timed out'); }
const findButton = (dialog, label) => dialog.children[3].children.find(item => item.textContent === label);
(async () => {
  await until(() => window.PhotoExport.supported());
  await window.PhotoExport.open([1]);
  let dialog = dialogs.at(-1); assert.ok(findButton(dialog, '导出到文件夹'));
  assert.match(dialog.children[1].textContent,/已选 1 项，可导出 1 项，跳过 0 项。共 1 个文件，含 0 个实况照片配套视频/); assert.ok(findButton(dialog, '下载 ZIP'));
  findButton(dialog, '导出到文件夹').click();
  await until(() => findButton(dialog, '继续查询'));
  await findButton(dialog, '继续查询').click();
  await until(() => findButton(dialog, '恢复未完成导出'));
  findButton(dialog, '恢复未完成导出').click();
  await until(() => dialog.children[2].textContent.includes('导出完成'));
  const requests = calls.filter(call => call.url.includes('/folder/') && call.options.method === 'POST');
  assert.equal(requests.length, 2);
  for (const call of requests) { const body = JSON.parse(call.options.body); assert.equal(body.path, undefined); assert.equal(body.directory, undefined); }
  dialog.close();
  await window.PhotoExport.open([1]); dialog = dialogs.at(-1); findButton(dialog, '下载 ZIP').click();
  await until(() => findButton(dialog, '继续查询'));
  await findButton(dialog, '继续查询').click();
  await until(() => findButton(dialog, '下载 ZIP'));
  assert.equal(zipCreates, 1); assert.equal(zipPolls, 2);
  dialog.close(); available = false;
  await window.PhotoExport.open([1]); dialog = dialogs.at(-1);
  assert.equal(findButton(dialog, '导出到文件夹'), undefined); assert.ok(findButton(dialog, '下载 ZIP'));
  console.log('native folder and ZIP UI passed');
})().catch(error => { console.error(error); process.exitCode = 1; });
