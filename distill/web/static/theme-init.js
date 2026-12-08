(function () {
  "use strict";
  var meta = document.querySelector('meta[name="distill-themes"]');
  var collection = meta ? JSON.parse(meta.content) : { themes: [], notices: [] };
  var key = "distill.appearance.v1";
  var saved = {};
  try { saved = JSON.parse(localStorage.getItem(key) || "{}") || {}; } catch (_) {}
  var preference = {
    mode: ["dark", "light", "system"].includes(saved.mode) ? saved.mode : "dark",
    dark: saved.dark || "house-dark",
    light: saved.light || "house-light"
  };
  var system = window.matchMedia("(prefers-color-scheme: dark)");

  function selected(variant) {
    var theme = collection.themes.find(function (item) {
      return item.slug === preference[variant] && item.variant === variant;
    });
    if (theme) return theme.slug;
    if (preference[variant] !== "house-" + variant) {
      var message = "Theme unavailable. Using house-" + variant + ".";
      collection.notices = collection.notices || [];
      if (!collection.notices.includes(message)) collection.notices.push(message);
    }
    preference[variant] = "house-" + variant;
    return preference[variant];
  }

  function activeThemeRecord() {
    var slug = document.documentElement.dataset.theme;
    return collection.themes.find(function (item) { return item.slug === slug; }) || null;
  }

  function apply(persist) {
    selected("dark");
    selected("light");
    var variant = preference.mode === "system" ? (system.matches ? "dark" : "light") : preference.mode;
    document.documentElement.dataset.theme = selected(variant);
    document.documentElement.dataset.appearance = preference.mode;
    if (persist) {
      try { localStorage.setItem(key, JSON.stringify(preference)); } catch (_) {}
    }
  }

  function choose(change) {
    Object.assign(preference, change);
    var update = function () { apply(true); sync(); };
    if (document.startViewTransition && !window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      document.startViewTransition(update);
    } else {
      update();
    }
  }

  function sync() {
    document.querySelectorAll("[data-appearance]").forEach(function (element) {
      element.value = preference.mode;
    });
    document.querySelectorAll("[data-mode-choice]").forEach(function (element) {
      var active = element.dataset.modeChoice === preference.mode;
      element.setAttribute("aria-pressed", String(active));
      element.classList.toggle("active", active);
    });
    document.querySelectorAll("[data-theme-slot]").forEach(function (element) {
      element.value = preference[element.dataset.themeSlot];
    });
    document.querySelectorAll("[data-theme-choice]").forEach(function (element) {
      var active = element.dataset.themeChoice === document.documentElement.dataset.theme;
      element.setAttribute("aria-pressed", String(active));
      element.classList.toggle("active", active);
    });
    var activeRecord = activeThemeRecord();
    var labelText = activeRecord ? activeRecord.name : (document.documentElement.dataset.theme || "House Dark");
    document.querySelectorAll("[data-active-theme-label]").forEach(function (element) {
      element.textContent = labelText;
    });
    var notice = document.querySelector("[data-theme-notice]");
    if (notice) notice.textContent = (collection.notices || []).join(" ");
  }

  function buildThemeCard(theme) {
    var button = document.createElement("button");
    button.type = "button";
    button.className = "theme-card";
    button.dataset.theme = theme.slug;
    button.dataset.themeChoice = theme.slug;
    button.dataset.themeVariant = theme.variant;

    var head = document.createElement("span");
    head.className = "theme-card-head";
    var name = document.createElement("span");
    name.className = "theme-card-name";
    name.textContent = theme.name;
    head.append(name);

    var swatches = document.createElement("span");
    swatches.className = "theme-swatches";
    swatches.setAttribute("aria-hidden", "true");
    ["bg", "surface", "accent", "focus"].forEach(function (role) {
      var dot = document.createElement("span");
      dot.className = "swatch-dot swatch-" + role;
      swatches.append(dot);
    });
    head.append(swatches);
    button.append(head);

    var sample = document.createElement("small");
    sample.textContent = "Research text & verified receipts";
    button.append(sample);

    var chips = document.createElement("span");
    chips.className = "theme-chips";
    [["success", "OK"], ["warning", "Attention"], ["error", "Error"], ["info", "Info"]].forEach(function (item) {
      var chip = document.createElement("i");
      chip.className = "chip-" + item[0];
      chip.textContent = item[1];
      chips.append(chip);
    });
    button.append(chips);
    return button;
  }

  function renderThemeGroups() {
    var container = document.querySelector("[data-theme-groups]");
    if (!container) return;
    container.replaceChildren();
    [["dark", "Dark palettes"], ["light", "Light palettes"]].forEach(function (pair) {
      var variant = pair[0];
      var titleText = pair[1];
      var items = collection.themes.filter(function (theme) { return theme.variant === variant; });
      if (!items.length) return;
      var group = document.createElement("div");
      group.className = "theme-group";
      group.dataset.themeGroup = variant;
      var heading = document.createElement("h3");
      heading.className = "theme-group-title";
      heading.textContent = titleText;
      var cards = document.createElement("div");
      cards.className = "theme-cards";
      cards.setAttribute("aria-label", titleText);
      items.forEach(function (theme) { cards.append(buildThemeCard(theme)); });
      group.append(heading, cards);
      container.append(group);
    });
  }

  async function refresh() {
    var response = await fetch("/themes", { cache: "no-store" });
    if (!response.ok) throw new Error("Theme refresh failed");
    var data = await response.json();
    collection = data;
    var style = document.getElementById("theme-live-css");
    if (!style) {
      style = document.createElement("style");
      style.id = "theme-live-css";
      document.head.append(style);
    }
    style.textContent = data.css;
    document.querySelectorAll("[data-theme-slot]").forEach(function (select) {
      select.replaceChildren();
      collection.themes
        .filter(function (theme) { return theme.variant === select.dataset.themeSlot; })
        .forEach(function (theme) {
          var option = document.createElement("option");
          option.value = theme.slug;
          option.textContent = theme.name;
          select.append(option);
        });
    });
    renderThemeGroups();
    apply(false);
    sync();
  }

  function announce(message) {
    var region = document.querySelector("[data-theme-notice]");
    if (region) region.textContent = message;
  }

  document.addEventListener("change", async function (event) {
    var target = event.target;
    if (!(target instanceof HTMLElement)) return;
    if (target.matches("[data-appearance]")) choose({ mode: target.value });
    if (target.matches("[data-theme-slot]")) {
      var change = {};
      change[target.dataset.themeSlot] = target.value;
      choose(change);
    }
    if (target.matches("[data-theme-file]") && target.files.length) {
      try {
        if (target.files[0].size > 16384) throw new Error("Theme exceeds 16 KB");
        var content = await target.files[0].text();
        var response = await fetch("/themes/import", {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-Distill-Theme-Token": target.dataset.themeToken
          },
          body: JSON.stringify({ content: content })
        });
        if (!response.ok) {
          var error = await response.json();
          throw new Error(error.detail || "Theme refused");
        }
        await refresh();
        announce("Theme imported. Select it in its appearance slot.");
      } catch (error) {
        announce(error.message);
      }
      target.value = "";
    }
  });

  var lastAppearanceTrigger = null;

  document.addEventListener("click", function (event) {
    if (!(event.target instanceof Element)) return;
    var openTrigger = event.target.closest("[data-appearance-open]");
    if (openTrigger) {
      var dialog = document.getElementById("appearance-dialog");
      if (dialog && typeof dialog.showModal === "function") {
        lastAppearanceTrigger = openTrigger instanceof HTMLElement ? openTrigger : document.activeElement;
        dialog.showModal();
      }
      return;
    }
    var closeTrigger = event.target.closest("[data-dialog-close]");
    if (closeTrigger) {
      var parentDialog = closeTrigger.closest("dialog");
      if (parentDialog && typeof parentDialog.close === "function") parentDialog.close();
      return;
    }
    if (event.target instanceof HTMLDialogElement && event.target.open) {
      var rect = event.target.getBoundingClientRect();
      var inside = (
        event.clientX >= rect.left &&
        event.clientX <= rect.right &&
        event.clientY >= rect.top &&
        event.clientY <= rect.bottom
      );
      if (!inside) event.target.close();
      return;
    }
    var modeBtn = event.target.closest("[data-mode-choice]");
    if (modeBtn) {
      choose({ mode: modeBtn.dataset.modeChoice });
      return;
    }
    var card = event.target.closest("[data-theme-choice]");
    if (card) {
      var theme = collection.themes.find(function (item) {
        return item.slug === card.dataset.themeChoice;
      });
      if (theme) {
        var change = { mode: theme.variant };
        change[theme.variant] = theme.slug;
        choose(change);
      }
      return;
    }
    if (event.target.closest("[data-theme-refresh]")) {
      refresh().catch(function (error) { announce(error.message); });
    }
  });

  system.addEventListener("change", function () {
    if (preference.mode === "system") {
      apply(false);
      sync();
    }
  });

  apply(false);

  var liveRegion = null;

  function attachCopyButtons(root) {
    if (!liveRegion) {
      liveRegion = document.createElement("span");
      liveRegion.className = "sr-only";
      liveRegion.setAttribute("aria-live", "polite");
      document.body.append(liveRegion);
    }
    (root || document).querySelectorAll("code").forEach(function (code) {
      if (!code.textContent.trim().startsWith("distill ")) return;
      if (code.closest("button, [data-copy-text], pre")) return;
      if (code.dataset.copyAttached === "1") return;
      code.dataset.copyAttached = "1";
      var button = document.createElement("button");
      button.type = "button";
      button.className = "copy-command";
      button.textContent = "Copy";
      button.setAttribute("aria-label", "Copy command: " + code.textContent.trim());
      button.addEventListener("click", async function () {
        try {
          await navigator.clipboard.writeText(code.textContent.trim());
          liveRegion.textContent = "Copied";
          button.textContent = "Copied";
          setTimeout(function () { button.textContent = "Copy"; }, 1800);
        } catch (_) {
          liveRegion.textContent = "Copy unavailable. Select the command text to copy it.";
        }
      });
      code.after(button);
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    sync();
    attachCopyButtons(document);
    var apDialog = document.getElementById("appearance-dialog");
    if (apDialog) {
      apDialog.addEventListener("close", function () {
        if (lastAppearanceTrigger instanceof HTMLElement && lastAppearanceTrigger.isConnected) {
          lastAppearanceTrigger.focus();
        }
        lastAppearanceTrigger = null;
      });
    }
  });

  document.addEventListener("htmx:afterSwap", function (event) {
    attachCopyButtons(event.target instanceof Element ? event.target : document);
  });
})();
