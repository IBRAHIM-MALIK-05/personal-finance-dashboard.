/* Form helpers.  Progressive enhancement only: every form, disclosure and category change
   works without JavaScript; this file makes them quicker and calmer when it is available.

   1. Destructive actions (<form data-confirm="Delete this?">) ask in a styled <dialog>;
      Cancel or Escape puts focus back on the button that was pressed.  Without <dialog>
      support it falls back to window.confirm; without JavaScript the form simply submits
      (every one of them is undoable, versioned or asks for a typed confirmation server-side).
   2. A category picked with the pointer in the transactions list saves at once.  Keyboard
      changes never submit by themselves (arrowing through a closed <select> fires "change"
      in some browsers); the Save button appears as soon as the value differs.
   3. [data-tabs]: the What-if forms become tabs, so one form shows at a time.
   4. A link to an element inside a closed <details> (e.g. Settings#storage) opens it.
   5. When a form comes back with errors, focus moves to the error summary so keyboard and
      screen-reader users hear what to fix first. */
(function () {
  "use strict";

  /* ------------------------------------------------------------ 1. confirm */
  document.addEventListener("submit", function (ev) {
    var form = ev.target;
    var message = form.getAttribute && form.getAttribute("data-confirm");
    if (!message) return;
    if (form._confirmed) { form._confirmed = false; return; }

    var dialog = document.getElementById("confirm-dialog");
    if (!dialog || typeof dialog.showModal !== "function") {
      if (!window.confirm(message)) ev.preventDefault();
      return;
    }
    ev.preventDefault();
    var submitter = ev.submitter && ev.submitter.form === form ? ev.submitter : null;
    var trigger = submitter || document.activeElement;
    var okButton = dialog.querySelector('button[value="confirm"]');
    document.getElementById("confirm-dialog-text").textContent = message;
    okButton.textContent = submitter ? submitter.textContent.replace(/\s+/g, " ").trim() : "Yes, continue";
    dialog.returnValue = "";
    dialog.showModal();
    dialog.addEventListener("close", function onClose() {
      dialog.removeEventListener("close", onClose);
      if (dialog.returnValue === "confirm") {
        form._confirmed = true;
        if (form.requestSubmit) form.requestSubmit(submitter || undefined); else form.submit();
      } else if (trigger && trigger.focus) {
        trigger.focus();
      }
    });
  }, true);

  /* ----------------------------------------------------- 2. category autosave */
  function initAutosave(form) {
    var select = form.querySelector("select");
    if (!select) return;
    var original = select.value;
    var byPointer = false;
    select.addEventListener("pointerdown", function () { byPointer = true; });
    select.addEventListener("keydown", function () { byPointer = false; });
    select.addEventListener("blur", function () { byPointer = false; });
    select.addEventListener("change", function () {
      var pointerTriggered = byPointer;
      byPointer = false;
      form.classList.toggle("dirty", select.value !== original);
      if (pointerTriggered && select.value !== original) {
        form.classList.add("saving");
        if (form.requestSubmit) form.requestSubmit(); else form.submit();
      }
    });
  }

  /* --------------------------------------------------------------- 3. tabs */
  function initTabs(box) {
    var panels = Array.prototype.filter.call(box.children, function (el) { return el.hasAttribute("data-tab-label"); });
    if (panels.length < 2) return;
    var key = "tabs:" + location.pathname;
    var list = document.createElement("div");
    list.className = "tabs";
    list.setAttribute("role", "tablist");
    list.setAttribute("aria-label", box.getAttribute("data-tabs-label") || "Choose");

    var tabs = panels.map(function (panel, i) {
      var tab = document.createElement("button");
      tab.type = "button";
      tab.className = "tab";
      tab.id = panel.id + "-tab";
      tab.textContent = panel.getAttribute("data-tab-label");
      tab.setAttribute("role", "tab");
      tab.setAttribute("aria-controls", panel.id);
      panel.setAttribute("role", "tabpanel");
      panel.setAttribute("aria-labelledby", tab.id);
      tab.addEventListener("click", function () { select(i, false); });
      tab.addEventListener("keydown", function (ev) {
        var to = { ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: panels.length - 1 }[ev.key];
        if (to === undefined) return;
        ev.preventDefault();
        select((to + panels.length) % panels.length, true);
      });
      list.appendChild(tab);
      return tab;
    });

    function select(i, focus) {
      tabs.forEach(function (tab, j) {
        var on = i === j;
        tab.setAttribute("aria-selected", on ? "true" : "false");
        tab.tabIndex = on ? 0 : -1;
        panels[j].hidden = !on;
      });
      if (focus) tabs[i].focus();
      try { sessionStorage.setItem(key, String(i)); } catch (e) { /* private mode: fine */ }
    }

    var start = 0;
    try { start = Number(sessionStorage.getItem(key)) || 0; } catch (e) { start = 0; }
    box.insertBefore(list, box.firstChild);
    box.classList.add("tabbed");
    select(Math.min(start, panels.length - 1), false);
  }

  /* -------------------------------------------- 4. open <details> on a link */
  function openTarget() {
    var id = decodeURIComponent(location.hash.slice(1));
    var target = id && document.getElementById(id);
    if (!target) return;
    for (var el = target; el; el = el.parentElement) {
      if (el.tagName === "DETAILS") el.open = true;
    }
    target.scrollIntoView();
  }
  window.addEventListener("hashchange", openTarget);

  document.addEventListener("DOMContentLoaded", function () {
    document.querySelectorAll("form[data-autosave]").forEach(initAutosave);
    document.querySelectorAll("[data-tabs]").forEach(initTabs);
    openTarget();

    /* ---------------------------------------------------- 5. error summary */
    var summary = document.querySelector(".error-summary");
    if (summary) {
      summary.setAttribute("tabindex", "-1");
      summary.focus();
    }
  });
})();
