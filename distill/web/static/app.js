(function () {
  "use strict";

  var READER_KEY = "distill.reader.v1";

  function isEditable(target) {
    if (!(target instanceof Element)) return false;
    var tag = target.tagName;
    return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || target.isContentEditable;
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
    });
  }

  function toggleFocusMode(force) {
    var next = typeof force === "boolean" ? force : !document.body.classList.contains("focus-mode");
    document.body.classList.toggle("focus-mode", next);
    var bar = document.querySelector("[data-focus-exit-bar]");
    if (bar) bar.hidden = !next;
  }

  function toggleSplitView(force) {
    var container = document.querySelector("[data-split-container]");
    var pane = container ? container.querySelector("[data-split-pane]") : null;
    if (!container || !pane) return;
    var next = typeof force === "boolean" ? force : !container.classList.contains("is-split");
    container.classList.toggle("is-split", next);
    pane.hidden = !next;
    document.querySelectorAll("[data-split-toggle]").forEach(function (btn) {
      if (btn.hasAttribute("aria-pressed")) {
        btn.setAttribute("aria-pressed", String(next));
      }
    });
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

  /* -- Live Filter Inputs & Transcript Search ---------------------- */

  function bindFilters() {
    document.querySelectorAll("[data-filter-input]").forEach(function (input) {
      var containerSelector = input.getAttribute("data-filter-input");
      var itemSelector = input.getAttribute("data-filter-item");
      var container = containerSelector ? document.querySelector(containerSelector) : null;
      if (!container || !itemSelector) return;
      input.addEventListener("input", function () {
        var needle = input.value.trim().toLowerCase();
        container.querySelectorAll(itemSelector).forEach(function (item) {
          var haystack = (item.getAttribute("data-filter-text") || item.textContent || "").toLowerCase();
          item.hidden = Boolean(needle && !haystack.includes(needle));
        });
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

    function visibleItems() {
      return Array.from(dialog.querySelectorAll(".palette-item")).filter(function (el) {
        return !el.hidden && !el.closest("[hidden]");
      });
    }

    function updateSelection(nextIndex) {
      var items = visibleItems();
      if (!items.length) {
        selectedIndex = 0;
        return;
      }
      selectedIndex = ((nextIndex % items.length) + items.length) % items.length;
      items.forEach(function (item, idx) {
        var active = idx === selectedIndex;
        item.classList.toggle("selected", active);
        item.setAttribute("aria-selected", active ? "true" : "false");
        if (active) item.scrollIntoView({ block: "nearest" });
      });
    }

    function filterStaticGroup(group, query) {
      if (!group) return;
      var needle = query.toLowerCase();
      var anyVisible = false;
      group.querySelectorAll(".palette-item").forEach(function (item) {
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
        empty.className = "palette-item muted";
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
        searchGroup.hidden = false;
        renderHits(data.results || []);
        updateSelection(0);
      } catch (_) {}
    }

    function openPalette() {
      if (dialog.open) return;
      dialog.showModal();
      input.value = "";
      filterStaticGroup(navGroup, "");
      filterStaticGroup(actionsGroup, "");
      searchGroup.hidden = true;
      searchList.replaceChildren();
      if (fullSearchLink) fullSearchLink.href = "/search";
      updateSelection(0);
      input.focus();
    }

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
      if (event.target.closest("[data-palette-open]")) {
        openPalette();
        return;
      }
      var actionBtn = event.target.closest("[data-palette-action]");
      if (actionBtn) {
        dialog.close();
        runPaletteAction(actionBtn.getAttribute("data-palette-action"));
      }
    });

    /* Global keyboard shortcuts: Cmd/Ctrl+K, '/', '?', 'f', 's', and 'g <key>' */
    var lastGTime = 0;
    document.addEventListener("keydown", function (event) {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        if (dialog.open) dialog.close();
        else openPalette();
        return;
      }
      if (dialog.open || isEditable(event.target)) return;

      if (event.key === "/" && !event.metaKey && !event.ctrlKey && !event.altKey) {
        event.preventDefault();
        openPalette();
        return;
      }
      if (event.key === "?" && !event.metaKey && !event.ctrlKey && !event.altKey) {
        var sc = document.getElementById("shortcuts-dialog");
        if (sc && typeof sc.showModal === "function") {
          event.preventDefault();
          if (sc.open) sc.close();
          else sc.showModal();
        }
        return;
      }
      if (event.key.toLowerCase() === "f" && !event.metaKey && !event.ctrlKey && !event.altKey) {
        if (document.querySelector("[data-reader]")) {
          event.preventDefault();
          toggleFocusMode();
        }
        return;
      }
      if (event.key.toLowerCase() === "s" && !event.metaKey && !event.ctrlKey && !event.altKey) {
        if (document.querySelector("[data-split-container]")) {
          event.preventDefault();
          toggleSplitView();
        }
        return;
      }
      if (event.key === "Escape" && document.body.classList.contains("focus-mode")) {
        toggleFocusMode(false);
        return;
      }
      var now = Date.now();
      if (event.key === "g" && !event.metaKey && !event.ctrlKey && !event.altKey) {
        lastGTime = now;
        return;
      }
      if (now - lastGTime < 800) {
        var routes = { d: "/", t: "/topics", e: "/evidence", s: "/search", c: "/costs", w: "/watchlist" };
        var dest = routes[event.key.toLowerCase()];
        if (dest) {
          lastGTime = 0;
          event.preventDefault();
          window.location.assign(dest);
        }
      }
    });
  }

  /* -- Event Wiring ------------------------------------------------ */

  document.addEventListener("click", function (event) {
    if (!(event.target instanceof Element)) return;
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
    if (event.target.closest("[data-shortcuts-open]")) {
      var sc = document.getElementById("shortcuts-dialog");
      if (sc && typeof sc.showModal === "function") sc.showModal();
      return;
    }
    var copyBtn = event.target.closest("[data-copy-text]");
    if (copyBtn) {
      var text = copyBtn.getAttribute("data-copy-text") || "";
      var original = copyBtn.textContent;
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(function () {
          copyBtn.textContent = "Copied";
          setTimeout(function () { copyBtn.textContent = original; }, 1600);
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
    buildReadersToc();
    attachCodeBlockCopy();
    bindReadingProgress();
    bindFilters();
    setupCommandPalette();
  });

  window.addEventListener("hashchange", activateTabFromHash);
})();
