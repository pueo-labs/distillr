(function () {
  "use strict";

  var READER_KEY = "distill.reader.v1";

  function isEditable(target) {
    if (!(target instanceof Element)) return false;
    var tag = target.tagName;
    return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || target.isContentEditable;
  }

  function hasOpenDialog() {
    return Boolean(document.querySelector("dialog[open]"));
  }

  function announce(message) {
    var region = document.getElementById("desk-status");
    if (!region) return;
    region.textContent = "";
    window.requestAnimationFrame(function () {
      region.textContent = message;
    });
  }

  /* -- Responsive Mobile Sidebar Drawer ---------------------------- */

  function setSidebarOpen(open, restoreFocus) {
    var sidebar = document.getElementById("workspace-sidebar");
    var backdrop = document.querySelector(".sidebar-backdrop");
    var toggle = document.querySelector("[data-sidebar-toggle]");
    if (!sidebar) return;
    sidebar.classList.toggle("is-open", open);
    document.body.classList.toggle("sidebar-open", open);
    if (backdrop) backdrop.hidden = !open;
    if (toggle) toggle.setAttribute("aria-expanded", String(open));
    if (open) {
      var closeBtn = sidebar.querySelector(".sidebar-close-btn");
      if (closeBtn instanceof HTMLElement) closeBtn.focus();
      announce("Navigation menu opened");
    } else if (restoreFocus && toggle instanceof HTMLElement) {
      toggle.focus();
      announce("Navigation menu closed");
    }
  }

  /* -- Keyboard-accessible Tabs + Hash deep-linking ---------------- */

  function tabsIn(tablist) {
    return Array.from(tablist.querySelectorAll('[role="tab"]'));
  }

  function activateTab(tab, moveFocus) {
    var tablist = tab.closest('[role="tablist"]');
    if (!tablist) return;

    tabsIn(tablist).forEach(function (candidate) {
      var selected = candidate === tab;
      var panelId = candidate.getAttribute("aria-controls");
      var panel = panelId ? document.getElementById(panelId) : null;
      candidate.setAttribute("aria-selected", selected ? "true" : "false");
      candidate.setAttribute("tabindex", selected ? "0" : "-1");
      candidate.classList.toggle("active", selected);
      if (panel) {
        panel.hidden = !selected;
        panel.classList.toggle("active", selected);
      }
    });

    if (moveFocus) tab.focus();
  }

  function activateTabFromHash() {
    var hash = window.location.hash;
    if (!hash || hash.length < 2) return;
    var raw = hash.slice(1);
    var panelId = raw.startsWith("view=") ? "tab-" + raw.slice(5) : (raw.startsWith("tab-") ? raw : "tab-" + raw);
    var tab = document.querySelector('[role="tab"][aria-controls="' + CSS.escape(panelId) + '"]');
    if (tab) {
      activateTab(tab, false);
      if (raw.startsWith("tab-")) window.scrollTo(0, 0);
    }
  }

  /* -- Reader Preferences (Serif/Sans, Focus Mode, Split View) ----- */

  function loadReaderPrefs() {
    try {
      return JSON.parse(localStorage.getItem(READER_KEY) || "{}") || {};
    } catch (_) {
      return {};
    }
  }

  function saveReaderPrefs(prefs) {
    try {
      localStorage.setItem(READER_KEY, JSON.stringify(prefs));
    } catch (_) {}
  }

  function applyReaderFont(font) {
    var mode = font === "sans" ? "sans" : "serif";
    document.documentElement.dataset.readerFont = mode;
    document.querySelectorAll("[data-font-toggle]").forEach(function (btn) {
      btn.textContent = mode === "serif" ? "Font: Serif" : "Font: Sans";
      btn.setAttribute("aria-pressed", String(mode === "sans"));
    });
  }

  function toggleFocusMode(force) {
    var next = typeof force === "boolean" ? force : !document.body.classList.contains("focus-mode");
    document.body.classList.toggle("focus-mode", next);
    var bar = document.querySelector("[data-focus-exit-bar]");
    if (bar) bar.hidden = !next;
    document.querySelectorAll("[data-focus-toggle]").forEach(function (btn) {
      btn.setAttribute("aria-pressed", String(next));
    });
    announce(next ? "Focus reading mode enabled" : "Focus reading mode exited");
  }

  function toggleSplitView(force, silent) {
    var container = document.querySelector("[data-split-container]");
    var pane = container ? container.querySelector("[data-split-pane]") : null;
    if (!container || !pane) return;
    var next = typeof force === "boolean" ? force : !container.classList.contains("is-split");
    container.classList.toggle("is-split", next);
    pane.hidden = !next;
    document.querySelectorAll("[data-split-toggle]").forEach(function (btn) {
      btn.setAttribute("aria-pressed", String(next));
    });
    if (!silent) {
      announce(next ? "Split source view enabled" : "Split source view closed");
    }
  }

  function activateSplitFromQuery() {
    try {
      var params = new URLSearchParams(window.location.search);
      if (params.get("split") === "1") {
        toggleSplitView(true, true);
      }
    } catch (_) {}
  }

  /* -- Reading Progress Bar ---------------------------------------- */

  function bindReadingProgress() {
    var bar = document.querySelector("[data-reading-progress]");
    if (!bar || !document.querySelector("[data-reader]")) return;
    var ticking = false;
    function update() {
      ticking = false;
      var scrollable = document.documentElement.scrollHeight - window.innerHeight;
      if (scrollable <= 120) {
        bar.classList.remove("visible");
        bar.style.width = "0";
        return;
      }
      var pct = Math.max(0, Math.min(100, (window.scrollY / scrollable) * 100));
      bar.classList.toggle("visible", window.scrollY > 30);
      bar.style.width = pct.toFixed(1) + "%";
    }
    window.addEventListener("scroll", function () {
      if (!ticking) {
        ticking = true;
        window.requestAnimationFrame(update);
      }
    }, { passive: true });
    update();
  }

  /* -- Fenced Code Block Copy + Copy-Path Buttons ------------------ */

  function attachCodeBlockCopy() {
    document.querySelectorAll(".md-content pre").forEach(function (pre) {
      if (pre.parentElement && pre.parentElement.classList.contains("code-copy-wrap")) return;
      var wrap = document.createElement("div");
      wrap.className = "code-copy-wrap";
      pre.before(wrap);
      wrap.append(pre);

      var btn = document.createElement("button");
      btn.type = "button";
      btn.className = "code-copy-btn";
      btn.textContent = "Copy";
      btn.setAttribute("aria-label", "Copy code block");
      btn.addEventListener("click", async function () {
        try {
          await navigator.clipboard.writeText(pre.textContent || "");
          btn.textContent = "Copied";
          announce("Code block copied to clipboard");
          setTimeout(function () { btn.textContent = "Copy"; }, 1600);
        } catch (_) {}
      });
      wrap.append(btn);
    });
  }

  /* -- Auto-generated Sticky Table of Contents --------------------- */

  function buildReadersToc() {
    var readers = document.querySelectorAll("[data-reader]");
    readers.forEach(function (reader, readerIndex) {
      var content = reader.querySelector(".reader-body .md-content");
      var toc = reader.querySelector("[data-toc]");
      if (!content || !toc) return;
      var headings = Array.from(content.querySelectorAll("h2, h3"));
      if (headings.length < 2) {
        toc.hidden = true;
        return;
      }

      var title = document.createElement("div");
      title.className = "toc-title";
      title.textContent = "On this page";
      var list = document.createElement("ul");
      list.className = "toc-list";

      var links = [];
      headings.forEach(function (heading, idx) {
        if (!heading.id) {
          heading.id = "sec-" + readerIndex + "-" + idx;
        }
        var li = document.createElement("li");
        var link = document.createElement("a");
        link.className = "toc-link depth-" + heading.tagName.slice(1);
        link.href = "#" + heading.id;
        link.textContent = heading.textContent.trim();
        if (idx === 0) link.classList.add("active");
        li.append(link);
        list.append(li);
        links.push({ heading: heading, link: link });
      });

      toc.replaceChildren(title, list);
      toc.hidden = false;
      reader.classList.add("has-toc");

      if ("IntersectionObserver" in window) {
        var observer = new IntersectionObserver(function (entries) {
          entries.forEach(function (entry) {
            if (!entry.isIntersecting) return;
            links.forEach(function (pair) {
              pair.link.classList.toggle("active", pair.heading === entry.target);
            });
          });
        }, { rootMargin: "0px 0px -70% 0px", threshold: 0.1 });
        headings.forEach(function (h) { observer.observe(h); });
      }
    });
  }

  /* -- Live Filter Inputs, Status Pills & Transcript Search -------- */

  function applyCollectionFilter(container, itemSelector, needle, statusFilter, countTarget) {
    var items = Array.from(container.querySelectorAll(itemSelector));
    var visible = 0;
    items.forEach(function (item) {
      var haystack = (item.getAttribute("data-filter-text") || item.textContent || "").toLowerCase();
      var itemStatus = (item.getAttribute("data-verify-status") || "unchecked").toLowerCase();
      var textOk = !needle || haystack.includes(needle);
      var statusOk = !statusFilter || statusFilter === "all" || itemStatus === statusFilter;
      var show = textOk && statusOk;
      item.hidden = !show;
      if (show) visible += 1;
    });

    var emptyNotice = container.parentElement
      ? container.parentElement.querySelector("[data-filter-empty]")
      : null;
    if (!emptyNotice && items.length > 0 && visible === 0) {
      emptyNotice = document.createElement("p");
      emptyNotice.className = "filter-empty-note muted";
      emptyNotice.setAttribute("data-filter-empty", "");
      emptyNotice.setAttribute("role", "status");
      emptyNotice.textContent = "No items match the current filter.";
      container.after(emptyNotice);
    }
    if (emptyNotice) {
      emptyNotice.hidden = visible > 0 || items.length === 0;
    }

    if (countTarget) {
      if (needle || (statusFilter && statusFilter !== "all")) {
        countTarget.textContent = "Showing " + visible + " of " + items.length;
        countTarget.hidden = false;
      } else {
        countTarget.textContent = "";
        countTarget.hidden = true;
      }
    }
  }

  function bindFilters() {
    var states = new Map();

    function getState(containerSelector, itemSelector) {
      var key = containerSelector + "::" + itemSelector;
      if (!states.has(key)) {
        states.set(key, {
          container: document.querySelector(containerSelector),
          itemSelector: itemSelector,
          needle: "",
          status: "all",
          countTarget: document.querySelector('[data-filter-count="' + CSS.escape(containerSelector) + '"]')
        });
      }
      return states.get(key);
    }

    document.querySelectorAll("[data-filter-input]").forEach(function (input) {
      var containerSelector = input.getAttribute("data-filter-input");
      var itemSelector = input.getAttribute("data-filter-item");
      if (!containerSelector || !itemSelector) return;
      var state = getState(containerSelector, itemSelector);
      if (!state.container) return;
      input.addEventListener("input", function () {
        state.needle = input.value.trim().toLowerCase();
        applyCollectionFilter(state.container, state.itemSelector, state.needle, state.status, state.countTarget);
      });
    });

    document.querySelectorAll("[data-verify-filter-group]").forEach(function (group) {
      var containerSelector = group.getAttribute("data-verify-filter-group");
      var itemSelector = group.getAttribute("data-filter-item");
      if (!containerSelector || !itemSelector) return;
      var state = getState(containerSelector, itemSelector);
      if (!state.container) return;
      group.addEventListener("click", function (event) {
        if (!(event.target instanceof Element)) return;
        var pill = event.target.closest("[data-verify-filter]");
        if (!pill) return;
        var value = pill.getAttribute("data-verify-filter") || "all";
        state.status = value;
        group.querySelectorAll("[data-verify-filter]").forEach(function (candidate) {
          var active = candidate === pill;
          candidate.classList.toggle("active", active);
          candidate.setAttribute("aria-pressed", String(active));
        });
        applyCollectionFilter(state.container, state.itemSelector, state.needle, state.status, state.countTarget);
      });
    });

    document.querySelectorAll("[data-transcript-filter]").forEach(function (input) {
      var target = document.querySelector(input.getAttribute("data-transcript-filter"));
      var status = document.querySelector("[data-transcript-status]");
      if (!target) return;
      var originalText = target.textContent || "";
      var lines = originalText.split("\n");
      input.addEventListener("input", function () {
        var needle = input.value.trim().toLowerCase();
        if (!needle) {
          target.textContent = originalText;
          if (status) status.textContent = originalText.length.toLocaleString() + " characters";
          return;
        }
        var matched = lines.filter(function (line) {
          return line.toLowerCase().includes(needle);
        });
        target.textContent = matched.length ? matched.join("\n") : "No transcript lines match \"" + input.value.trim() + "\".";
        if (status) status.textContent = matched.length + " matching line" + (matched.length === 1 ? "" : "s");
      });
    });
  }

  /* -- Command Palette (Ctrl+K / Cmd+K / '/') + Actions ------------ */

  function runPaletteAction(actionName) {
    if (actionName === "mode-dark") {
      var darkBtn = document.querySelector('[data-mode-choice="dark"]');
      if (darkBtn) darkBtn.click();
    } else if (actionName === "mode-light") {
      var lightBtn = document.querySelector('[data-mode-choice="light"]');
      if (lightBtn) lightBtn.click();
    } else if (actionName === "open-appearance") {
      var ap = document.getElementById("appearance-dialog");
      if (ap && typeof ap.showModal === "function") ap.showModal();
    } else if (actionName === "toggle-focus") {
      toggleFocusMode();
    } else if (actionName === "toggle-split") {
      toggleSplitView();
    }
  }

  function setupCommandPalette() {
    var dialog = document.getElementById("command-palette");
    var input = document.getElementById("palette-input");
    var navGroup = dialog ? dialog.querySelector("[data-palette-nav]") : null;
    var actionsGroup = dialog ? dialog.querySelector("[data-palette-actions]") : null;
    var searchGroup = dialog ? dialog.querySelector("[data-palette-search]") : null;
    var searchList = dialog ? dialog.querySelector("[data-palette-search-list]") : null;
    var fullSearchLink = dialog ? dialog.querySelector("[data-palette-full-search]") : null;
    if (!dialog || !input || !navGroup || !searchGroup || !searchList) return;

    var timer = null;
    var abortController = null;
    var selectedIndex = 0;
    var lastTrigger = null;

    function visibleItems() {
      return Array.from(dialog.querySelectorAll('.palette-item[role="option"]')).filter(function (el) {
        return !el.hidden && !el.closest("[hidden]");
      });
    }

    function updateSelection(nextIndex) {
      var items = visibleItems();
      if (!items.length) {
        selectedIndex = 0;
        input.removeAttribute("aria-activedescendant");
        return;
      }
      selectedIndex = ((nextIndex % items.length) + items.length) % items.length;
      items.forEach(function (item, idx) {
        var optId = "palette-opt-" + idx;
        item.id = optId;
        var active = idx === selectedIndex;
        item.classList.toggle("selected", active);
        item.setAttribute("aria-selected", active ? "true" : "false");
        if (active) {
          input.setAttribute("aria-activedescendant", optId);
          item.scrollIntoView({ block: "nearest" });
        }
      });
    }

    function filterStaticGroup(group, query) {
      if (!group) return;
      var needle = query.toLowerCase();
      var anyVisible = false;
      group.querySelectorAll('.palette-item[role="option"]').forEach(function (item) {
        var text = (item.getAttribute("data-palette-keywords") || item.textContent || "").toLowerCase();
        var match = !needle || text.includes(needle);
        item.hidden = !match;
        if (match) anyVisible = true;
      });
      group.hidden = !anyVisible;
    }

    function renderHits(hits) {
      searchList.replaceChildren();
      if (!hits.length) {
        var empty = document.createElement("div");
        empty.className = "palette-empty muted";
        empty.setAttribute("role", "status");
        empty.textContent = "No BM25 corpus matches";
        searchList.append(empty);
        return;
      }
      hits.forEach(function (hit) {
        var a = document.createElement("a");
        a.className = "palette-item";
        a.setAttribute("role", "option");
        a.href = hit.url;

        var body = document.createElement("span");
        body.className = "palette-item-body";
        var title = document.createElement("span");
        title.className = "palette-item-title";
        title.textContent = hit.label;
        var preview = document.createElement("span");
        preview.className = "palette-item-preview";
        preview.textContent = hit.preview;
        body.append(title, preview);

        var meta = document.createElement("span");
        meta.className = "palette-item-meta";
        meta.textContent = (hit.origin || "unknown") + " / " + (hit.topic || hit.artifact_type);

        a.append(body, meta);
        searchList.append(a);
      });
    }

    async function fetchCorpusHits(query) {
      if (abortController) abortController.abort();
      if (query.length < 2) {
        searchGroup.hidden = true;
        searchList.replaceChildren();
        updateSelection(0);
        return;
      }
      abortController = new AbortController();
      try {
        var resp = await fetch("/api/search?limit=8&q=" + encodeURIComponent(query), {
          cache: "no-store",
          signal: abortController.signal
        });
        if (!resp.ok) return;
        var data = await resp.json();
        var results = data.results || [];
        searchGroup.hidden = false;
        renderHits(results);
        updateSelection(0);
        announce(results.length + " corpus match" + (results.length === 1 ? "" : "es") + " found");
      } catch (_) {}
    }

    function openPalette(triggerEl) {
      if (dialog.open) return;
      lastTrigger = triggerEl instanceof HTMLElement ? triggerEl : document.activeElement;
      dialog.showModal();
      input.setAttribute("aria-expanded", "true");
      input.value = "";
      filterStaticGroup(navGroup, "");
      filterStaticGroup(actionsGroup, "");
      searchGroup.hidden = true;
      searchList.replaceChildren();
      if (fullSearchLink) fullSearchLink.href = "/search";
      updateSelection(0);
      input.focus();
    }

    function resetPaletteAria() {
      input.setAttribute("aria-expanded", "false");
      input.removeAttribute("aria-activedescendant");
    }

    dialog.addEventListener("cancel", resetPaletteAria);

    dialog.addEventListener("close", function () {
      resetPaletteAria();
      if (lastTrigger instanceof HTMLElement && lastTrigger.isConnected) {
        lastTrigger.focus();
      }
      lastTrigger = null;
    });

    input.addEventListener("input", function () {
      var q = input.value.trim();
      filterStaticGroup(navGroup, q);
      filterStaticGroup(actionsGroup, q);
      if (fullSearchLink) {
        fullSearchLink.href = q ? "/search?q=" + encodeURIComponent(q) : "/search";
      }
      updateSelection(0);
      clearTimeout(timer);
      timer = setTimeout(function () { fetchCorpusHits(q); }, 140);
    });

    dialog.addEventListener("keydown", function (event) {
      if (event.key === "ArrowDown") {
        event.preventDefault();
        updateSelection(selectedIndex + 1);
      } else if (event.key === "ArrowUp") {
        event.preventDefault();
        updateSelection(selectedIndex - 1);
      } else if (event.key === "Enter") {
        var items = visibleItems();
        var current = items[selectedIndex];
        if (!current) return;
        event.preventDefault();
        dialog.close();
        if (current.dataset.paletteAction) {
          runPaletteAction(current.dataset.paletteAction);
        } else if (current.href) {
          window.location.assign(current.href);
        }
      }
    });

    document.addEventListener("click", function (event) {
      if (!(event.target instanceof Element)) return;
      var openBtn = event.target.closest("[data-palette-open]");
      if (openBtn) {
        setSidebarOpen(false, false);
        openPalette(openBtn);
        return;
      }
      var actionBtn = event.target.closest("[data-palette-action]");
      if (actionBtn) {
        dialog.close();
        runPaletteAction(actionBtn.getAttribute("data-palette-action"));
      }
    });

    /* Global keyboard shortcuts: Cmd/Ctrl+K, 'g <key>' chord, '/', '?', 'f', 's', '[' / ']' */
    var lastGTime = 0;
    document.addEventListener("keydown", function (event) {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        if (dialog.open) dialog.close();
        else if (!hasOpenDialog()) openPalette(document.activeElement);
        return;
      }
      if (event.key === "Escape" && document.body.classList.contains("sidebar-open")) {
        event.preventDefault();
        setSidebarOpen(false, true);
        return;
      }
      if (hasOpenDialog() || isEditable(event.target)) return;

      var now = Date.now();
      var noMod = !event.metaKey && !event.ctrlKey && !event.altKey;

      /* Evaluate 'g <key>' chord BEFORE single-key shortcuts so 'g s' never collides with Split View 's'. */
      if (noMod && lastGTime > 0 && now - lastGTime < 800) {
        var routes = { d: "/", t: "/topics", e: "/evidence", s: "/search", c: "/costs", w: "/watchlist" };
        var dest = routes[event.key.toLowerCase()];
        if (dest) {
          lastGTime = 0;
          event.preventDefault();
          window.location.assign(dest);
          return;
        }
      }
      if (noMod && event.key === "g") {
        lastGTime = now;
        return;
      }
      lastGTime = 0;

      if (noMod && event.key === "/") {
        event.preventDefault();
        openPalette(document.activeElement);
        return;
      }
      if (noMod && event.key === "?") {
        event.preventDefault();
        openShortcutsDialog(document.activeElement);
        return;
      }
      if (noMod && event.key.toLowerCase() === "f") {
        if (document.querySelector("[data-reader]")) {
          event.preventDefault();
          toggleFocusMode();
        }
        return;
      }
      if (noMod && event.key.toLowerCase() === "s") {
        if (document.querySelector("[data-split-container]")) {
          event.preventDefault();
          toggleSplitView();
        }
        return;
      }
      if (noMod && event.key === "[") {
        var prevLink = document.querySelector("[data-prev-source]");
        if (prevLink && prevLink.href) {
          event.preventDefault();
          window.location.assign(prevLink.href);
        }
        return;
      }
      if (noMod && event.key === "]") {
        var nextLink = document.querySelector("[data-next-source]");
        if (nextLink && nextLink.href) {
          event.preventDefault();
          window.location.assign(nextLink.href);
        }
        return;
      }
      if (event.key === "Escape" && document.body.classList.contains("focus-mode")) {
        toggleFocusMode(false);
      }
    });
  }

  var lastShortcutsTrigger = null;

  function openShortcutsDialog(triggerEl) {
    var sc = document.getElementById("shortcuts-dialog");
    if (sc && typeof sc.showModal === "function" && !sc.open) {
      lastShortcutsTrigger = triggerEl instanceof HTMLElement ? triggerEl : document.activeElement;
      sc.showModal();
    }
  }

  /* -- Event Wiring ------------------------------------------------ */

  document.addEventListener("htmx:beforeRequest", function (event) {
    if (hasOpenDialog() || isEditable(document.activeElement)) {
      event.preventDefault();
    }
  });

  document.addEventListener("click", function (event) {
    if (!(event.target instanceof Element)) return;
    if (event.target.closest("[data-sidebar-toggle]")) {
      setSidebarOpen(!document.body.classList.contains("sidebar-open"), false);
      return;
    }
    if (event.target.closest("[data-sidebar-close]")) {
      setSidebarOpen(false, true);
      return;
    }
    var tab = event.target.closest('[role="tab"]');
    if (tab) {
      activateTab(tab, false);
      return;
    }
    if (event.target.closest("[data-focus-toggle]")) {
      toggleFocusMode();
      return;
    }
    if (event.target.closest("[data-split-toggle]")) {
      toggleSplitView();
      return;
    }
    var shortcutsBtn = event.target.closest("[data-shortcuts-open]");
    if (shortcutsBtn) {
      openShortcutsDialog(shortcutsBtn);
      return;
    }
    var copyBtn = event.target.closest("[data-copy-text]");
    if (copyBtn) {
      var text = copyBtn.getAttribute("data-copy-text") || "";
      var labelNode = copyBtn.querySelector("[data-copy-label]") || copyBtn;
      var original = labelNode.textContent;
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(function () {
          labelNode.textContent = "Copied";
          announce("Copied to clipboard");
          setTimeout(function () { labelNode.textContent = original; }, 1600);
        }).catch(function () {});
      }
      return;
    }
    if (event.target.closest("[data-font-toggle]")) {
      var current = document.documentElement.dataset.readerFont === "sans" ? "serif" : "sans";
      applyReaderFont(current);
      var prefs = loadReaderPrefs();
      prefs.font = current;
      saveReaderPrefs(prefs);
      announce("Reader font switched to " + current);
    }
  });

  document.addEventListener("keydown", function (event) {
    if (!(event.target instanceof Element)) return;
    var tab = event.target.closest('[role="tab"]');
    if (!tab) return;
    var tablist = tab.closest('[role="tablist"]');
    if (!tablist) return;
    var tabs = tabsIn(tablist);
    var index = tabs.indexOf(tab);
    var next = null;

    if (event.key === "ArrowRight" || event.key === "ArrowDown") {
      next = tabs[(index + 1) % tabs.length];
    } else if (event.key === "ArrowLeft" || event.key === "ArrowUp") {
      next = tabs[(index - 1 + tabs.length) % tabs.length];
    } else if (event.key === "Home") {
      next = tabs[0];
    } else if (event.key === "End") {
      next = tabs[tabs.length - 1];
    }

    if (next) {
      event.preventDefault();
      activateTab(next, true);
    }
  });

  document.addEventListener("DOMContentLoaded", function () {
    applyReaderFont(loadReaderPrefs().font || "serif");
    activateTabFromHash();
    activateSplitFromQuery();
    buildReadersToc();
    attachCodeBlockCopy();
    bindReadingProgress();
    bindFilters();
    setupCommandPalette();
    var scDialog = document.getElementById("shortcuts-dialog");
    if (scDialog) {
      scDialog.addEventListener("close", function () {
        if (lastShortcutsTrigger instanceof HTMLElement && lastShortcutsTrigger.isConnected) {
          lastShortcutsTrigger.focus();
        }
        lastShortcutsTrigger = null;
      });
    }
  });

  window.addEventListener("hashchange", activateTabFromHash);
})();
