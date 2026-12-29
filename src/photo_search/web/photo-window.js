/* Bounded, keyset-backed window for ordered photo grids. */
(function (root) {
  "use strict";
  function create(options) {
    var host = options.host, entries = [], nextCursor = null, hasMore = true;
    var beforeMore = Boolean(options.beforeFirst);
    var scrollContainer = options.scrollContainer || null;
    var generation = 0, activeRequest = null, disposed = false, blocked = false, suspended = false, invalid = false, failedAction = null;
    var thumbnailPins = [], thumbnailWalk = null;
    var frame = null, lastScroll = 0, direction = 0, attempts = 0;
    var continuationTimer = null, rearmTimer = null, continuationEpoch = 0, burstStartDistance = null, continuationAllowed = true;
    var maxActive = 8, maxDescriptors = 64, pageSize = Math.max(1, Math.min(50, Math.floor(Number(options.pageSize) || 50)));
    var rangeController = null, positionRange = null;
    function applyNavigation(body, requestGeneration, signal) {
      if (disposed || suspended || signal.aborted || requestGeneration !== generation ||
          (options.isActive && !options.isActive()) || (options.protectedNode && options.protectedNode())) return false;
      if (!body || (options.validate && !options.validate(body)) || !body.start_cursor || !body.end_cursor ||
          !body.seek_asset_id || !(body.assets || []).some(function (item) { return String(item.asset_id) === String(body.seek_asset_id); }))
        throw new Error("照片范围或日期位置已变化，请重新加载。");
      generation += 1; if (activeRequest && activeRequest.controller) activeRequest.controller.abort();
      if (activeRequest && options.onBusy) options.onBusy(false);
      activeRequest = null; cancelContinuation(); continuationAllowed = true; clearEntries();
      blocked = false; invalid = false; failedAction = null; attempts = 0;
      var entry = {count:body.assets.length, start:body.start_cursor, end:body.end_cursor,
        positionStart:Number.isInteger(body.position_start) ? body.position_start : null,
        positionCount:Number.isInteger(body.position_count) ? body.position_count : null,
        startExclusive:false, endExclusive:false, height:1, live:true};
      var node = makePage(body, entry); host.appendChild(node); entries.push(entry);
      nextCursor = body.next_cursor || null; hasMore = Boolean(body.has_more);
      beforeMore = Boolean(body.previous_cursor || body.has_previous);
      if (options.onNavigate) options.onNavigate(body);
      if (options.onPage) options.onPage(body, node);
      syncGroups(); if (options.onChanged) options.onChanged(); if (options.onUpdate) options.onUpdate(body);
      var target = viewerFocusTarget(body.seek_asset_id);
      if (target && target.scrollIntoView) target.scrollIntoView({block:"center", inline:"nearest"});
      schedule(); return true;
    }
    var navigation = options.dateNavigation && root.PhotoDateNavigation ? root.PhotoDateNavigation.mount({host:host,
      seekDate:function (value, signal) {
        var requestGeneration = generation;
        return Promise.resolve(options.dateNavigation.seekDate(value, pageSize, signal)).then(function (body) {
          return applyNavigation(body, requestGeneration, signal);
        });
      }, seekPosition:options.dateNavigation && options.dateNavigation.seekPosition ? function (value, signal) {
        var requestGeneration = generation, range = positionRange;
        if (!range) return Promise.reject(new Error("照片范围已变化"));
        return Promise.resolve(options.dateNavigation.seekPosition(value, pageSize, range, signal)).then(function (body) {
          var index = (body.assets || []).findIndex(function (asset) { return String(asset.asset_id) === String(body.seek_asset_id); });
          if (index < 0 || body.position_start + index !== value || body.position_total !== range.position_total || body.position_revision !== range.position_revision)
            throw new Error("照片范围已变化，请重新定位。");
          return applyNavigation(body, requestGeneration, signal);
        });
      } : null, previewPosition:options.dateNavigation && options.dateNavigation.seekPosition ? function (value, signal) {
        var requestGeneration = generation, range = positionRange;
        return Promise.resolve(options.dateNavigation.seekPosition(value, 6, range, signal)).then(function (body) {
          if (disposed || suspended || signal.aborted || requestGeneration !== generation || !range ||
              (options.validate && !options.validate(body)) || body.position_revision !== range.position_revision) return {items:[]};
          var target = (body.assets || []).find(function (item) { return String(item.asset_id) === String(body.seek_asset_id); });
          return {date:target && navigationDay(target), items:(body.assets || []).map(function (item) { return {url:"/api/v1/storage/library-retention/assets/" + encodeURIComponent(item.asset_id) + "/cached-thumbnail"}; })};
        });
      } : null, previewDate:options.dateNavigation && options.dateNavigation.previewDate ? function (value, signal) {
        var requestGeneration = generation;
        return Promise.resolve(options.dateNavigation.previewDate(value, signal)).then(function (body) {
          if (disposed || suspended || signal.aborted || requestGeneration !== generation ||
              (options.isActive && !options.isActive()) || (options.validate && !options.validate(body))) return [];
          return (body.assets || []).map(function (item) { return {url:"/api/v1/storage/library-retention/assets/" + encodeURIComponent(item.asset_id) + "/cached-thumbnail"}; });
        });
      } : null, onError:function (error) { if (options.onError) options.onError(error); }}) : null;
    function loadDateRange() {
      if (!navigation || rangeController || disposed || suspended) return;
      var requestGeneration = generation, controller = new AbortController(); rangeController = controller;
      Promise.resolve(options.dateNavigation.getRange(controller.signal)).then(function (range) {
        if (!disposed && !suspended && !controller.signal.aborted && requestGeneration === generation &&
            (!options.validate || options.validate(range))) { positionRange = range.position_months ? range : null; navigation.update(range); schedule(); }
      }).catch(function () {}).finally(function () { if (rangeController === controller) rangeController = null; });
    }
    function internalScroll() {
      if (!scrollContainer) return false;
      var overflow = root.getComputedStyle(scrollContainer).overflowY;
      return overflow !== "visible" && overflow !== "clip";
    }
    function position() { return internalScroll() ? scrollContainer.scrollTop : (root.scrollY || root.pageYOffset || 0); }
    function viewport() { return internalScroll() ? scrollContainer.getBoundingClientRect() : {top:0, bottom:root.innerHeight}; }
    function scrollBy(delta) {
      if (Math.abs(delta) > 1) {
        if (internalScroll()) scrollContainer.scrollTop += delta; else root.scrollBy(0, delta);
      }
      lastScroll = position();
    }
    lastScroll = position();
    function placeholder(entry) {
      var node = document.createElement(options.itemTag || "div"); node.className = "photo-window-spacer";
      node.style.height = Math.max(1, entry.height) + "px"; node.setAttribute("aria-hidden", "true");
      return node;
    }
    function navigationDay(asset) {
      var value = !options.positionUsesGroup && options.dateNavigation && options.dateNavigation.seekPosition && asset.effective_time && asset.effective_time.value;
      var group = options.groupFor ? options.groupFor(asset) : options.navigationDateFor && options.navigationDateFor(asset);
      var day = value ? String(value).slice(0, 10) : group && group.key;
      return /^\d{4}-\d{2}-\d{2}$/.test(day || "") ? day : "";
    }
    function datedCount(rows) { return rows.filter(function (asset) { return Boolean(navigationDay(asset)); }).length; }
    function makePage(body, entry) {
      var node = document.createElement(options.itemTag || "div"), contents = node;
      node.className = "photo-window-page";
      if (options.itemTag === "li") {
        contents = document.createElement("ol"); contents.className = "grid photo-window-items";
        node.appendChild(contents);
      } else node.className += " " + (options.pageClass || "grid");
      var lastGroup = null;
      (body.assets || []).forEach(function (asset, index) {
        var group = null;
        if (options.groupFor) {
          group = options.groupFor(asset);
          if (group && group.key !== lastGroup) {
            var heading = document.createElement(options.itemTag === "li" ? "li" : "div");
            heading.className = "photo-window-heading"; heading.style.gridColumn = "1 / -1";
            heading.style.fontWeight = "600"; heading.style.margin = "0.5rem 0 0.25rem";
            heading.textContent = group.label; heading.dataset.group = group.key;
            contents.appendChild(heading);
            if (entry.firstGroup === undefined) entry.firstGroup = group.key;
            lastGroup = group.key;
          }
          if (group) entry.lastGroup = group.key;
        }
        var tile = options.renderAsset(asset);
        var day = navigationDay(asset); if (day) tile.dataset.navigationDate = day;
        if (Number.isInteger(entry.positionStart) && index < entry.positionCount) tile.dataset.navigationPosition = String(entry.positionStart + index);
        contents.appendChild(tile);
      });
      entry.node = node; entry.contents = contents; entry.live = true; return node;
    }
    function syncGroups() {
      if (!options.groupFor) return;
      entries.forEach(function (entry, index) {
        if (!entry.live) return;
        var headings = entry.contents.querySelectorAll(".photo-window-heading");
        if (!headings.length) return;
        var previous = index > 0 ? entries[index - 1] : null;
        headings[0].hidden = Boolean(previous && previous.live && previous.lastGroup === entry.firstGroup);
      });
    }
    function releaseResources(entry) {
      if (!entry.live) return;
      // Mark before invoking client code so a failing or re-entrant callback cannot release twice.
      entry.live = false;
      try { if (options.onRelease) options.onRelease(entry.node); } catch (_error) { /* finish cleanup */ }
      Array.prototype.forEach.call(entry.node.querySelectorAll("img"), function (image) { image.removeAttribute("src"); });
      entry.contents = null;
    }
    function clearEntries() {
      thumbnailPins = []; thumbnailWalk = null;
      entries.forEach(function (entry) {
        releaseResources(entry);
        if (entry.node && entry.node.parentNode) entry.node.remove();
        entry.node = null; entry.contents = null;
      });
      entries = [];
    }
    function release(entry) {
      if (!entry.live) return;
      entry.height = Math.max(1, entry.node.getBoundingClientRect().height);
      releaseResources(entry);
      var replacement = placeholder(entry); host.replaceChild(replacement, entry.node);
      entry.node = replacement; entry.contents = null; entry.live = false;
      syncGroups();
    }
    function compact() {
      while (entries.length > maxDescriptors + maxActive) {
        var index = -1, smallest = Infinity;
        entries.forEach(function (entry, i) {
          var next = entries[i + 1];
          if (entry.live || !next || next.live ||
              (activeRequest && (activeRequest.entry === entry || activeRequest.entry === next))) return;
          // A short head/tail needs its own inclusive boundary when cursors bind page size.
          if (options.fixedPageSize && (entry.count < pageSize || next.count < pageSize)) return;
          if (entry.count + next.count < smallest) { index = i; smallest = entry.count + next.count; }
        });
        if (index < 0) break;
        var first = entries[index], second = entries[index + 1];
        first.count += second.count; first.height += second.height; first.end = second.end;
        if (Number.isInteger(first.positionCount) && Number.isInteger(second.positionCount)) first.positionCount += second.positionCount;
        else { first.positionStart = null; first.positionCount = null; }
        first.endExclusive = second.endExclusive; first.node.style.height = first.height + "px";
        second.node.remove(); entries.splice(index + 1, 1);
      }
    }
    function trim(focus) {
      var live = entries.filter(function (entry) { return entry.live; });
      while (live.length > maxActive) {
        var protectedNode = options.protectedNode && options.protectedNode();
        var candidates = live.filter(function (entry) { return entry !== focus &&
          !entry.node.contains(document.activeElement) && !(protectedNode && entry.node.contains(protectedNode)) &&
          !thumbnailPins.some(function (node) { return node && entry.node.contains(node); }) &&
          !(thumbnailWalk && entry.node.contains(thumbnailWalk)); });
        if (!candidates.length) break;
        candidates.sort(function (a, b) {
          function distance(entry) { var r = entry.node.getBoundingClientRect();
            var view = viewport();
            return r.bottom < view.top ? view.top - r.bottom : r.top > view.bottom ? r.top - view.bottom : 0; }
          return distance(b) - distance(a);
        });
        release(candidates[0]); live = entries.filter(function (entry) { return entry.live; });
      }
      compact();
    }
    function execute(params, entry, automatic, retryAction) {
      if (activeRequest || disposed || suspended) return Promise.resolve(null);
      var controller = typeof AbortController === "function" ? new AbortController() : null;
      var request = { generation: generation, controller: controller, entry: entry || null, automatic: Boolean(automatic) };
      activeRequest = request; if (options.onBusy) options.onBusy(true);
      var promise = Promise.resolve().then(function () {
        if (disposed || request.cancelled || request.generation !== generation || activeRequest !== request) return null;
        return options.fetchPage(params, controller && controller.signal);
      })
        .then(function (body) {
          if (disposed || request.cancelled || request.generation !== generation || activeRequest !== request) return null;
          if (options.validate && !options.validate(body)) { invalid = true; throw new Error("照片范围已变化，请重新加载。"); }
          return body;
        }).catch(function (error) {
          if (!disposed && request.generation === generation && activeRequest === request && !request.cancelled && error.name !== "AbortError") {
            if (error.status === 409 || error.status === 422 || error.status === 404) invalid = true;
            failedAction = retryAction; blocked = true; if (options.onError) options.onError(error);
          }
          return null;
        }).finally(function () {
          if (activeRequest === request) { activeRequest = null; if (options.onBusy) options.onBusy(false); if (request.cancelled && continuationAllowed) schedule(); }
        });
      request.done = promise; return promise;
    }
    function loadMore(automatic) {
      if (!hasMore || blocked || activeRequest || disposed || suspended) return Promise.resolve(false);
      var params = { limit: pageSize }, requestGeneration = generation; if (nextCursor) params.cursor = nextCursor;
      return execute(params, null, automatic, function () { return loadMore(false); }).then(function (body) {
        if (!body || requestGeneration !== generation || disposed) return false;
        var rows = body.assets || [];
        if (!rows.length) { hasMore = false; if (options.onUpdate) options.onUpdate(body); return true; }
        if (!body.start_cursor || !body.end_cursor || (body.has_more && (!body.next_cursor || body.next_cursor === nextCursor))) {
          invalid = true; blocked = true; if (options.onError) options.onError(new Error("照片分页信息无效，请重新加载。")); return false;
        }
        var seen = new Set(tiles().map(function (node) { return String(node.dataset.assetId); }));
        if (rows.some(function (asset) { var id = String(asset.asset_id); if (seen.has(id)) return true; seen.add(id); return false; })) {
          invalid = true; blocked = true; if (options.onError) options.onError(new Error("照片分页出现重复，请重新加载。")); return false;
        }
        var entry = { count: rows.length, start: body.start_cursor, end: body.end_cursor,
          positionStart:Number.isInteger(body.position_start) ? body.position_start : entries.length && Number.isInteger(entries[entries.length-1].positionStart) ? entries[entries.length-1].positionStart + entries[entries.length-1].positionCount : !entries.length && !params.cursor ? 0 : null,
          positionCount:datedCount(rows), startExclusive: false, endExclusive: false, height: 1, live: true };
        host.appendChild(makePage(body, entry)); entries.push(entry);
        if (options.onPage) options.onPage(body, entry.node);
        nextCursor = body.next_cursor || null; hasMore = Boolean(body.has_more);
        trim(entry); syncGroups(); if (options.onChanged) options.onChanged();
        if (options.onUpdate) options.onUpdate(body);
        if (entries.length === 1 && (rows.length >= (options.dateNavigation && options.dateNavigation.seekPosition ? 1 : 8) || body.next_cursor || body.previous_cursor)) loadDateRange();
        return true;
      });
    }
    function recover(entry, backwards, force) {
      if (!entry || entry.live || blocked || activeRequest || disposed || suspended) return Promise.resolve(false);
      var limit = Math.min(pageSize, entry.count);
      var shortEdge = options.fixedPageSize && limit < pageSize;
      // Fetch outwards from the inner boundary. The server stops at the actual
      // edge, so the request can keep its original size without overlapping a live page.
      if (shortEdge) backwards = entry === entries[0];
      var params = { limit: shortEdge ? pageSize : limit };
      var boundary = backwards ? entry.end : entry.start;
      var exclusive = backwards ? entry.endExclusive : entry.startExclusive;
      params[backwards ? (exclusive ? "before_cursor" : "before_anchor") : (exclusive ? "cursor" : "anchor")] = boundary;
      var oldDirection = direction, oldPosition = position(), requestGeneration = generation;
      return execute(params, entry, !force, function () { return recover(entry, backwards, true); }).then(function (body) {
        if (!body || requestGeneration !== generation || disposed || entries.indexOf(entry) < 0 || (!force && oldDirection !== direction)) return false;
        var rows = body.assets || [];
        if (rows.length !== limit || !body.start_cursor || !body.end_cursor ||
            (shortEdge && (body.start_cursor !== entry.start || body.end_cursor !== entry.end)) ||
            (!exclusive && (backwards ? body.end_cursor : body.start_cursor) !== boundary)) {
          invalid = true; blocked = true; if (options.onError) options.onError(new Error("照片范围已变化，请重新加载。")); return false;
        }
        var reference = Array.prototype.find.call(host.querySelectorAll("[data-asset-id]"), function (node) {
          var rect = node.getBoundingClientRect(), view = viewport(); return rect.bottom > view.top && rect.top < view.bottom;
        });
        var refTop = reference && reference.getBoundingClientRect().top;
        var oldRect = entry.node.getBoundingClientRect(), oldHeight = entry.height;
        var restoredHeight = oldHeight * rows.length / entry.count;
        var page = { count: rows.length, start: body.start_cursor, end: body.end_cursor,
          positionCount:datedCount(rows), startExclusive: false, endExclusive: false, height: restoredHeight, live: true };
        page.positionStart = Number.isInteger(entry.positionStart) && Number.isInteger(entry.positionCount) ? entry.positionStart + (backwards ? entry.positionCount - page.positionCount : 0) : null;
        if (Number.isInteger(entry.positionCount)) { entry.positionCount -= page.positionCount; if (!backwards && Number.isInteger(entry.positionStart)) entry.positionStart += page.positionCount; }
        var index = entries.indexOf(entry), node = makePage(body, page);
        entry.count -= rows.length; entry.height = Math.max(1, oldHeight - restoredHeight);
        if (entry.count) {
          if (backwards) { entry.end = body.start_cursor; entry.endExclusive = true;
            entry.node.style.height = entry.height + "px"; host.insertBefore(node, entry.node.nextSibling); entries.splice(index + 1, 0, page); }
          else { entry.start = body.end_cursor; entry.startExclusive = true;
            entry.node.style.height = entry.height + "px"; host.insertBefore(node, entry.node); entries.splice(index, 0, page); }
        } else { host.replaceChild(node, entry.node); entries.splice(index, 1, page); }
        if (options.onPage) options.onPage(body, page.node);
        trim(page); syncGroups(); if (options.onChanged) options.onChanged();
        root.requestAnimationFrame(function () {
          if (disposed || requestGeneration !== generation || position() !== oldPosition) return;
          var delta = reference && reference.isConnected ? reference.getBoundingClientRect().top - refTop :
            (oldRect.bottom <= viewport().top ? page.node.getBoundingClientRect().height - restoredHeight : 0);
          scrollBy(delta);
        });
        return true;
      });
    }
    function loadBefore() {
      if (!beforeMore || !entries.length || blocked || activeRequest || disposed || suspended) return Promise.resolve(false);
      var first = entries[0], requestGeneration = generation;
      return execute({limit:pageSize, before_cursor:first.start}, null, false, loadBefore).then(function (body) {
        if (!body || requestGeneration !== generation || disposed || entries[0] !== first) return false;
        var rows = body.assets || [];
        if (!rows.length) { beforeMore = false; return false; }
        if (!body.start_cursor || !body.end_cursor) { invalid = true; blocked = true; if (options.onError) options.onError(new Error("照片分页信息无效，请重新加载。")); return false; }
        var seen = new Set(tiles().map(function (node) { return String(node.dataset.assetId); }));
        if (rows.some(function (asset) { var id = String(asset.asset_id); if (seen.has(id)) return true; seen.add(id); return false; })) {
          invalid = true; blocked = true; if (options.onError) options.onError(new Error("照片分页出现重复，请重新加载。")); return false;
        }
        var reference = first.node, oldTop = reference.getBoundingClientRect().top, oldPosition = position();
        var entry = {count:rows.length, start:body.start_cursor, end:body.end_cursor,
          positionCount:datedCount(rows), startExclusive:false, endExclusive:false, height:1, live:true};
        entry.positionStart = Number.isInteger(first.positionStart) ? first.positionStart - entry.positionCount : positionRange && entry.positionCount ? positionRange.position_total - entry.positionCount : null;
        var page = makePage(body, entry); host.insertBefore(page, first.node); entries.unshift(entry);
        beforeMore = body.has_previous !== undefined ? Boolean(body.has_previous) :
          body.previous_cursor !== undefined ? Boolean(body.previous_cursor) : Boolean(body.has_more);
        if (options.onPage) options.onPage(body, page);
        trim(entry); syncGroups(); if (options.onChanged) options.onChanged();
        root.requestAnimationFrame(function () {
          if (!disposed && requestGeneration === generation && position() === oldPosition && reference.isConnected)
            scrollBy(reference.getBoundingClientRect().top - oldTop);
        });
        return true;
      });
    }
    function cancelContinuation() {
      continuationEpoch += 1;
      if (continuationTimer !== null) root.clearTimeout(continuationTimer);
      if (rearmTimer !== null) root.clearTimeout(rearmTimer);
      rearmTimer = null; continuationTimer = null; burstStartDistance = null; continuationAllowed = false;
    }
    function cancelActiveRequest() {
      var request = activeRequest;
      if (!request) return;
      request.cancelled = true;
      if (request.controller) request.controller.abort();
    }
    function onUserInput() {
      var stopping = continuationTimer !== null || (activeRequest && activeRequest.automatic && activeRequest.entry);
      if (stopping || rearmTimer !== null || !continuationAllowed) {
        cancelContinuation();
        if (activeRequest && activeRequest.automatic && activeRequest.entry) cancelActiveRequest();
        var idleEpoch = continuationEpoch;
        rearmTimer = root.setTimeout(function () {
          if (idleEpoch !== continuationEpoch) return;
          rearmTimer = null;
          if (!disposed && !suspended) { continuationAllowed = true; attempts = 0; schedule(); }
        }, 600);
      } else {
        continuationAllowed = true; attempts = 0; schedule();
      }
    }
    function onScroll() {
      var current = position();
      if (current !== lastScroll) {
        cancelContinuation();
        if (activeRequest && activeRequest.automatic && activeRequest.entry) cancelActiveRequest();
        continuationAllowed = true;
        direction = current > lastScroll ? 1 : -1; attempts = 0;
      }
      lastScroll = current; schedule();
    }
    function schedule() {
      if (disposed || frame !== null) return;
      frame = root.requestAnimationFrame(function () { frame = null; check(); });
    }
    function check() {
      if (disposed || suspended || blocked || activeRequest || !continuationAllowed || (options.isActive && !options.isActive())) return;
      var view = viewport(), margin = Math.max(900, view.bottom - view.top), edge = direction < 0 ? view.top : view.bottom;
      if (navigation) {
        var firstVisible = null, top = Infinity, lastVisible = null;
        var scroller = internalScroll() ? scrollContainer : (document.scrollingElement || document.documentElement);
        var atEnd = positionRange && !hasMore && root.PhotoDateNavigation.atScrollEnd && root.PhotoDateNavigation.atScrollEnd(scroller);
        tiles().forEach(function (tile) { var rect = tile.getBoundingClientRect();
          if (rect.bottom > view.top && rect.top < view.bottom && rect.top < top) { firstVisible = tile; top = rect.top; }
          if (atEnd && rect.bottom > view.top && rect.top < view.bottom && tile.dataset.navigationPosition !== undefined &&
              Number(tile.dataset.navigationPosition) === positionRange.position_total - 1) lastVisible = tile; });
        var visible = lastVisible || firstVisible;
        if (visible) navigation.sync(visible.dataset.navigationDate, visible.dataset.navigationPosition === undefined ? null : Number(visible.dataset.navigationPosition));
      }
      var target = entries.filter(function (entry) { return !entry.live; }).map(function (entry) {
        var r = entry.node.getBoundingClientRect(); return { entry: entry, gap: edge < r.top ? r.top - edge : edge > r.bottom ? edge - r.bottom : 0 };
      }).filter(function (candidate) { return candidate.gap <= margin; }).sort(function (a,b) { return a.gap - b.gap; })[0];
      if (target) {
        var rect = target.entry.node.getBoundingClientRect(), backwards = direction < 0;
        var insidePlaceholder = rect.top <= view.top && rect.bottom >= view.bottom;
        if (insidePlaceholder && target.entry.count > pageSize) {
          var middle = (view.top + view.bottom) / 2;
          backwards = middle - rect.top > rect.bottom - middle;
        }
        if (direction || insidePlaceholder) {
          var distanceToBoundary = insidePlaceholder ? Math.min((view.top + view.bottom) / 2 - rect.top,
            rect.bottom - (view.top + view.bottom) / 2) : null;
          if (insidePlaceholder && burstStartDistance === null) burstStartDistance = distanceToBoundary;
          if (attempts >= 8) {
            if (insidePlaceholder && distanceToBoundary + 1 < burstStartDistance && continuationTimer === null) {
              burstStartDistance = distanceToBoundary;
              var timerEpoch = continuationEpoch;
              continuationTimer = root.setTimeout(function () {
                if (timerEpoch !== continuationEpoch) return;
                continuationTimer = null;
                if (!disposed && !suspended && continuationAllowed) { attempts = 0; schedule(); }
              }, 250);
            } else if (insidePlaceholder && continuationTimer === null) {
              blocked = true;
              if (options.onError) options.onError(new Error("照片定位暂未推进，请重新加载。"));
            }
            return;
          }
          attempts += 1; recover(target.entry, backwards, false).then(schedule); return;
        }
      }
      if (direction < 0 && attempts < 8 && beforeMore && entries.length &&
          entries[0].node.getBoundingClientRect().top >= view.top - margin) {
        attempts += 1; loadBefore().then(schedule); return;
      }
      if (attempts < 8 && hasMore && host.getBoundingClientRect().bottom < view.bottom + margin) {
        attempts += 1; loadMore(true).then(schedule);
      }
    }
    function pageTiles(entry) {
      return Array.prototype.filter.call(entry.contents.children, function (node) { return node.dataset && node.dataset.assetId; });
    }
    function neighbor(tile, step) {
      if (invalid || disposed || suspended) return Promise.resolve(null);
      var pageIndex = entries.findIndex(function (entry) { return entry.live && entry.node.contains(tile); });
      if (pageIndex < 0) return Promise.resolve(null);
      var children = pageTiles(entries[pageIndex]);
      var index = children.indexOf(tile), local = children[index + step];
      if (local) return Promise.resolve(local);
      var adjacent = entries[pageIndex + step];
      var ready = adjacent ? (adjacent.live ? Promise.resolve(true) : recover(adjacent, step < 0, true)) :
        step > 0 && hasMore ? loadMore() : step < 0 && beforeMore ? loadBefore() : Promise.resolve(false);
      return ready.then(function (ok) {
        if (!ok) return null;
        var current = entries.findIndex(function (entry) { return entry.live && entry.node.contains(tile); });
        var target = entries[current + step]; if (!target || !target.live) return null;
        var nodes = pageTiles(target); return nodes.length ? nodes[step < 0 ? nodes.length - 1 : 0] : null;
      });
    }
    function nearby(tile) {
      if (invalid || disposed || suspended) return [];
      var index = entries.findIndex(function (entry) { return entry.live && entry.node.contains(tile); });
      if (index < 0) return [];
      var start = index, end = index;
      while (start > 0 && entries[start - 1].live) start -= 1;
      while (end + 1 < entries.length && entries[end + 1].live) end += 1;
      var nodes = [];
      for (var i = start; i <= end; i += 1) nodes = nodes.concat(pageTiles(entries[i]));
      var center = nodes.indexOf(tile); return center < 0 ? [] : nodes.slice(Math.max(0, center - 10), center + 11);
    }
    function canNeighbor(tile, step) {
      if (invalid || disposed || suspended) return false;
      var index = entries.findIndex(function (entry) { return entry.live && entry.node.contains(tile); });
      if (index < 0) return false;
      var nodes = pageTiles(entries[index]);
      var offset = nodes.indexOf(tile);
      return Boolean(nodes[offset + step] || entries[index + step] || (step > 0 ? hasMore : beforeMore));
    }
    function tiles() {
      return entries.filter(function (entry) { return entry.live; }).reduce(function (all, entry) {
        return all.concat(pageTiles(entry));
      }, []);
    }
    function positionOf(tile) {
      var before = 0;
      for (var i = 0; i < entries.length; i += 1) {
        var entry = entries[i];
        if (entry.live && entry.node.contains(tile)) {
          var index = pageTiles(entry).indexOf(tile);
          return index < 0 ? null : before + index + 1;
        }
        before += entry.count;
      }
      return null;
    }
    function viewerFocusTarget(assetId) {
      if (invalid || disposed || suspended) return null;
      return tiles().find(function (node) { return String(node.dataset.assetId) === String(assetId); }) || null;
    }
    function setThumbnailEdges(first, last) {
      thumbnailPins = [first, last].filter(Boolean).map(function (item) { return viewerFocusTarget(item.asset_id); }).filter(Boolean);
    }
    function staleScopeError() { var error = new Error("照片范围已变化"); error.status = 409; return error; }
    function thumbnailItem(node) {
      var item = {asset_id:node.dataset.assetId};
      if (node.dataset.mediaType === "video" || node.dataset.mediaType === "photo") item.media_type = node.dataset.mediaType;
      return item;
    }
    async function thumbnailWindow(id, signal) {
      if (invalid) throw staleScopeError();
      var center = viewerFocusTarget(id);
      if (!center || disposed || suspended || invalid || signal.aborted) throw new Error("缩略图位置不可用");
      var nodes = nearby(center), at = nodes.indexOf(center);
      var items = nodes.map(thumbnailItem);
      setThumbnailEdges(items[0], items[items.length - 1]);
      if (at < 10 && canNeighbor(nodes[0], -1)) {
        var before = await extendThumbnailWindow(-1, items[0].asset_id, 10 - at, signal);
        items = before.items.concat(items); setThumbnailEdges(items[0], items[items.length - 1]);
      }
      var centerIndex = items.findIndex(function (item) { return String(item.asset_id) === String(id); });
      var missingAfter = 10 - (items.length - centerIndex - 1);
      var last = viewerFocusTarget(items[items.length - 1].asset_id);
      if (missingAfter > 0 && last && canNeighbor(last, 1)) {
        var after = await extendThumbnailWindow(1, last.dataset.assetId, missingAfter, signal);
        items = items.concat(after.items); setThumbnailEdges(items[0], items[items.length - 1]);
      }
      var remaining = 21 - items.length;
      last = viewerFocusTarget(items[items.length - 1].asset_id);
      if (remaining > 0 && last && canNeighbor(last, 1)) {
        var extraAfter = await extendThumbnailWindow(1, last.dataset.assetId, Math.min(10, remaining), signal);
        items = items.concat(extraAfter.items); setThumbnailEdges(items[0], items[items.length - 1]);
      }
      remaining = 21 - items.length;
      var startNode = viewerFocusTarget(items[0].asset_id);
      if (remaining > 0 && startNode && canNeighbor(startNode, -1)) {
        var extraBefore = await extendThumbnailWindow(-1, startNode.dataset.assetId, Math.min(10, remaining), signal);
        items = extraBefore.items.concat(items); setThumbnailEdges(items[0], items[items.length - 1]);
      }
      var first = viewerFocusTarget(items[0].asset_id); last = viewerFocusTarget(items[items.length - 1].asset_id);
      return {items:items, hasPrevious:Boolean(first && canNeighbor(first, -1)), hasNext:Boolean(last && canNeighbor(last, 1))};
    }
    async function extendThumbnailWindow(step, id, limit, signal) {
      if (invalid) throw staleScopeError();
      var target = viewerFocusTarget(id), requestGeneration = generation, rows = [];
      if (!target || disposed || suspended || invalid || signal.aborted) throw new Error("缩略图位置不可用");
      if (blocked) blocked = false;
      try {
        for (var i = 0; i < Math.min(10, limit); i += 1) {
          if (activeRequest) {
            var inFlight = activeRequest;
            var abortWait;
            var stopped = new Promise(function (_resolve, reject) {
              abortWait = function () { reject(new Error("照片范围已变化")); };
              signal.addEventListener("abort", abortWait, {once:true});
              if (signal.aborted) abortWait();
            });
            try { await Promise.race([inFlight.done, stopped]); }
            finally { signal.removeEventListener("abort", abortWait); }
            if (invalid) throw staleScopeError();
            if (signal.aborted || disposed || suspended || requestGeneration !== generation) throw new Error("照片范围已变化");
            if (activeRequest) throw new Error("照片分页繁忙，请重试");
          }
          thumbnailWalk = target;
          var pending = neighbor(target, step), ownedRequest = activeRequest;
          var abort = function () { if (ownedRequest && activeRequest === ownedRequest) cancelActiveRequest(); };
          signal.addEventListener("abort", abort, {once:true});
          var next;
          try { next = await pending; } finally { signal.removeEventListener("abort", abort); }
          if (invalid) throw staleScopeError();
          if (signal.aborted || disposed || suspended || requestGeneration !== generation) throw new Error("照片范围已变化");
          if (!next) {
            if (blocked || activeRequest) throw new Error("照片加载失败，请重试");
            break;
          }
          target = next; thumbnailWalk = target; rows.push(thumbnailItem(target));
        }
        if (step < 0) rows.reverse();
        return {items:rows, hasMore:canNeighbor(target, step)};
      } finally { if (thumbnailWalk === target) thumbnailWalk = null; }
    }
    function restoreViewerAsset(assetId) {
      var target = viewerFocusTarget(assetId);
      if (target && typeof target.scrollIntoView === "function") target.scrollIntoView({block:"center", inline:"nearest"});
      return Promise.resolve(target);
    }
    function serialize(encodeTile, options) {
      if (disposed || typeof encodeTile !== "function") return null;
      var keep = null, limit = options && Number(options.maxLive);
      if (Number.isSafeInteger(limit) && limit > 0) {
        var view = viewport();
        keep = entries.filter(function (entry) { return entry.live; }).map(function (entry) {
          var rect = entry.node.getBoundingClientRect();
          return {entry:entry, distance:rect.bottom < view.top ? view.top - rect.bottom : rect.top > view.bottom ? rect.top - view.bottom : 0};
        }).sort(function (a,b) { return a.distance - b.distance; }).slice(0, limit).map(function (value) { return value.entry; });
      }
      return {version:1, nextCursor:nextCursor, hasMore:hasMore, beforeMore:beforeMore, entries:entries.map(function (entry) {
        return {count:entry.count, start:entry.start, end:entry.end, startExclusive:entry.startExclusive,
          positionStart:entry.positionStart, positionCount:entry.positionCount,
          endExclusive:entry.endExclusive, height:entry.live ? Math.max(1, entry.node.getBoundingClientRect().height || entry.height) : entry.height,
          assets:entry.live && (!keep || keep.indexOf(entry) >= 0) ? pageTiles(entry).map(encodeTile) : null};
      })};
    }
    function restore(snapshot) {
      if (disposed) return false;
      if (!snapshot || snapshot.version !== 1 || !Array.isArray(snapshot.entries) ||
          snapshot.entries.length > maxDescriptors + maxActive || typeof snapshot.hasMore !== "boolean" ||
          (snapshot.beforeMore !== undefined && typeof snapshot.beforeMore !== "boolean") ||
          (snapshot.nextCursor !== null && typeof snapshot.nextCursor !== "string")) return false;
      var liveCount = 0;
      var valid = snapshot.entries.every(function (entry) {
        if (!entry || !Number.isSafeInteger(entry.count) || entry.count < 1 ||
            typeof entry.start !== "string" || typeof entry.end !== "string" ||
            !Number.isFinite(entry.height) || entry.height < 1 || entry.height > 100000000 ||
            typeof entry.startExclusive !== "boolean" || typeof entry.endExclusive !== "boolean") return false;
        if (entry.assets === null) return true;
        liveCount += 1;
        return Array.isArray(entry.assets) && entry.assets.length === entry.count &&
          entry.count <= pageSize && entry.assets.every(function (asset) { return asset && asset.asset_id != null; });
      });
      if (!valid || liveCount > maxActive || (snapshot.hasMore && !snapshot.nextCursor)) return false;
      generation += 1; if (activeRequest && activeRequest.controller) activeRequest.controller.abort();
      cancelContinuation(); continuationAllowed = true;
      if (activeRequest && options.onBusy) options.onBusy(false);
      activeRequest = null; blocked = false; invalid = false; attempts = 0; nextCursor = snapshot.nextCursor; hasMore = snapshot.hasMore;
      if (snapshot.beforeMore !== undefined) beforeMore = snapshot.beforeMore;
      clearEntries();
      snapshot.entries.forEach(function (saved) {
        var entry = {count:saved.count, start:saved.start, end:saved.end, startExclusive:saved.startExclusive,
          endExclusive:saved.endExclusive, positionStart:saved.positionStart, positionCount:saved.positionCount,
          height:saved.height, live:saved.assets !== null};
        var node = entry.live ? makePage({assets:saved.assets}, entry) : placeholder(entry);
        if (!entry.live) entry.node = node;
        host.appendChild(node); entries.push(entry);
        if (entry.live && options.onPage) options.onPage({assets:saved.assets}, node);
      });
      syncGroups();
      if (options.onChanged) options.onChanged();
      if (entries.length) loadDateRange();
      return true;
    }
    function reset() {
      if (disposed) return Promise.resolve(false);
      if (rangeController) rangeController.abort(); rangeController = null;
      if (navigation) navigation.update(null);
      generation += 1; if (activeRequest && activeRequest.controller) activeRequest.controller.abort();
      if (frame !== null && root.cancelAnimationFrame) root.cancelAnimationFrame(frame);
      frame = null; direction = 0; lastScroll = position();
      cancelContinuation(); continuationAllowed = true;
      activeRequest = null; clearEntries(); nextCursor = null; hasMore = true; blocked = false; invalid = false; failedAction = null; attempts = 0;
      beforeMore = Boolean(options.beforeFirst);
      return loadMore().then(function (ok) { schedule(); return ok; });
    }
    ["wheel", "touchstart", "pointerdown", "keydown", "resize"].forEach(function (name) { root.addEventListener(name, onUserInput, {passive:true}); });
    root.addEventListener("scroll", onScroll, { passive: true });
    if (scrollContainer) scrollContainer.addEventListener("scroll", onScroll, { passive: true });
    return { reset: reset, serialize: serialize, restore: restore, loadMore: loadMore, neighbor: neighbor, nearby: nearby, canNeighbor: canNeighbor,
      getThumbnailWindow:thumbnailWindow, extendThumbnailWindow:extendThumbnailWindow, setThumbnailEdges:setThumbnailEdges, isValid:function () { return !invalid && !disposed && !suspended; },
      tiles: tiles, positionOf: positionOf, viewerFocusTarget: viewerFocusTarget, restoreViewerAsset: restoreViewerAsset, setReturnAnchor: restoreViewerAsset, schedule: schedule,
      suspend: function () { if (disposed || suspended) return; suspended = true; generation += 1; cancelContinuation();
        if (rangeController) rangeController.abort(); rangeController = null; if (navigation) navigation.update(null);
        entries.forEach(function (entry) { if (entry.live) entry.height = Math.max(1, entry.node.getBoundingClientRect().height || entry.height); });
        if (activeRequest && activeRequest.controller) activeRequest.controller.abort();
        activeRequest = null; if (options.onBusy) options.onBusy(false); },
      resume: function () { if (!disposed && suspended) { suspended = false; continuationAllowed = true; attempts = 0; if (entries.length) loadDateRange(); schedule(); } },
      retry: function () {
        if (invalid || disposed || suspended) return Promise.resolve(false);
        blocked = false; continuationAllowed = true; attempts = 0;
        var action = failedAction; failedAction = null;
        if (action) return action().then(function (ok) { if (ok) schedule(); return ok; });
        schedule(); return Promise.resolve(false);
      },
      hasMore: function () { return hasMore; },
      snapshot: function () { return { generation: generation, active: entries.filter(function (entry) { return entry.live; }).length,
        entries: entries.length, busy: Boolean(activeRequest), blocked: blocked, hasMore: hasMore }; },
      dispose: function () { if (disposed) return; disposed = true; generation += 1; cancelContinuation(); if (activeRequest && activeRequest.controller) activeRequest.controller.abort();
        if (rangeController) rangeController.abort(); rangeController = null; if (navigation) navigation.dispose();
        ["wheel", "touchstart", "pointerdown", "keydown", "resize"].forEach(function (name) { root.removeEventListener(name, onUserInput); });
        root.removeEventListener("scroll", onScroll); if (scrollContainer) scrollContainer.removeEventListener("scroll", onScroll); if (frame !== null && root.cancelAnimationFrame) root.cancelAnimationFrame(frame); frame = null;
        activeRequest = null; if (options.onBusy) options.onBusy(false); clearEntries(); }
    };
  }
  function captureDateGroup(item) {
    var effective = item.effective_time;
    if (effective) {
      if (effective.state === "PENDING") return {key:"pending", label:"时间待处理"};
      if (!effective.value) return {key:"unknown", label:"时间未知"};
      var effectiveDay = String(effective.value).slice(0, 10);
      return {key:effectiveDay, label:effectiveDay};
    }
    var time = item.capture_time || item.taken_time;
    if (item.time_pending) return {key:"pending", label:"日期待就绪"};
    if (!time || time.label !== "capture" || !time.taken_at) return {key:"unknown", label:"日期未知"};
    var day = String(time.taken_at).slice(0, 10);
    return {key:day, label:day};
  }
  function favoriteDateGroup(item) {
    var date = new Date(Number(item.favorited_at_ms));
    if (!Number.isFinite(date.getTime())) return {key:"unknown", label:"日期未知"};
    var day = date.getFullYear() + "-" + String(date.getMonth() + 1).padStart(2, "0") + "-" + String(date.getDate()).padStart(2, "0");
    return {key:day, label:day};
  }
  root.PhotoWindow = { create: create, captureDateGroup: captureDateGroup, favoriteDateGroup: favoriteDateGroup };
})(window);
