// Exercise the host's day/month, event, timeline and browser-return transitions.
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const location = new URL("http://localhost/?view=memories&section=day&mode=cards");
const elements = new Map();
const document = {
  readyState: "loading",
  addEventListener() {},
  getElementById(id) {
    if (!elements.has(id)) elements.set(id, {setAttribute() {}});
    return elements.get(id);
  }
};
const window = {
  location,
  history: {pushState(_, __, path) {location.href = new URL(path, location).href;}},
  PhotoEventsUI: {stop() {}, enter() {}}
};
const sandbox = {document, window, location, URL, URLSearchParams, clearTimeout};
const source = fs.readFileSync("src/photo_search/web/app.js", "utf8").replace(
  '  if (document.readyState === "loading")',
  `  globalThis.host = {state, loadMemoriesRoute, setMemorySection, setMemoryMode,
      init(panel, nodes) {
        memoryThemePanel = panel; els = nodes;
        loadMemoryCards = loadMemoryPreview = mountMemoryTimeline = function () {};
      }};
  if (document.readyState === "loading")`
);
vm.runInNewContext(source, sandbox);
const host = sandbox.host, starts = [];
let visible = false;
host.state.currentView = "memories";
host.init({
  reset() {visible = false;},
  start(request, path, valid, navigation) {
    assert.equal(path, "/memories/themes");
    assert.equal(typeof navigation, "function");
    starts.push(valid);
    visible = true;
  }
}, new Proxy({}, {get: (_, key) => document.getElementById(key)}));
host.loadMemoriesRoute();
assert.ok(visible && starts.at(-1)());
host.setMemorySection("month");
assert.equal(starts.length, 2);
assert.ok(visible && starts.at(-1)());
host.setMemoryMode("timeline");
assert.ok(!visible && !starts.at(-1)());
host.setMemoryMode("cards");
assert.ok(visible && starts.at(-1)());
host.setMemorySection("events");
assert.ok(!visible && !starts.at(-1)());
location.search = "?view=memories&section=month&mode=cards";
host.loadMemoriesRoute();
assert.ok(visible && starts.at(-1)());
location.search = "?view=memories&section=month&type=month&year=2021";
host.loadMemoriesRoute();
assert.equal(visible, false);
