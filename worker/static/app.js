(function () {
  var draggingTaskId = null;
  var draggingCard = null;
  var dropTargetCard = null;
  var dropPosition = null;
  var pendingConfirmAction = null;

  function getConfirmModalElements() {
    return {
      modal: document.getElementById("confirm-modal"),
      message: document.getElementById("confirm-modal-message"),
      confirmButton: document.getElementById("confirm-modal-confirm"),
      cancelButton: document.getElementById("confirm-modal-cancel"),
    };
  }

  function isConfirmModalOpen() {
    var modal = getConfirmModalElements().modal;
    return !!(modal && modal.open);
  }

  function resetConfirmModal() {
    var elements = getConfirmModalElements();
    if (elements.message) {
      elements.message.textContent = "";
    }
    if (elements.confirmButton) {
      elements.confirmButton.textContent = "Confirm";
      elements.confirmButton.classList.remove("btn-danger");
      elements.confirmButton.classList.add("btn-primary");
    }
    pendingConfirmAction = null;
    document.body.classList.remove("confirm-modal-open");
  }

  function closeConfirmModal() {
    var modal = getConfirmModalElements().modal;
    if (!modal) {
      resetConfirmModal();
      return;
    }

    if (modal.open) {
      modal.close();
      return;
    }

    resetConfirmModal();
  }

  function setConfirmButtonState(question) {
    var confirmButton = getConfirmModalElements().confirmButton;
    if (!confirmButton) {
      return;
    }

    var destructiveMatch = question.match(/^\s*(delete|archive|remove)\b/i);
    if (destructiveMatch) {
      confirmButton.textContent = destructiveMatch[1].charAt(0).toUpperCase() + destructiveMatch[1].slice(1);
      confirmButton.classList.remove("btn-primary");
      confirmButton.classList.add("btn-danger");
      return;
    }

    confirmButton.textContent = "Confirm";
    confirmButton.classList.remove("btn-danger");
    confirmButton.classList.add("btn-primary");
  }

  function openConfirmModal(question, onConfirm) {
    var elements = getConfirmModalElements();
    if (!elements.modal || !elements.message || typeof elements.modal.showModal !== "function") {
      return false;
    }

    if (elements.modal.open) {
      elements.modal.close();
    }

    elements.message.textContent = question;
    setConfirmButtonState(question);
    pendingConfirmAction = onConfirm;
    elements.modal.showModal();
    document.body.classList.add("confirm-modal-open");

    window.requestAnimationFrame(function () {
      if (elements.confirmButton) {
        elements.confirmButton.focus();
      }
    });

    return true;
  }

  function restoreNode(parent, node, next) {
    if (!parent || !node) {
      return;
    }
    if (next && next.parentNode !== parent) {
      next = null;
    }
    parent.insertBefore(node, next);
  }

  function postJson(url, payload, undo) {
    fetch(url, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
      },
      body: JSON.stringify(payload),
    }).then(function (response) {
      if (!response.ok && undo) {
        undo();
      }
    }).catch(function () {
      if (undo) {
        undo();
      }
    });
  }

  function clearCardDropIndicators() {
    document.querySelectorAll(".task-card.drop-before, .task-card.drop-after").forEach(function (card) {
      card.classList.remove("drop-before", "drop-after");
    });
  }

  // An element with data-panel opens that address in the task panel (packages/islands/panel). data-panel-workspace names
  // the workspace of a task that isn't in the one on the page: My work has them all. A link stays a real link, so a
  // ctrl/cmd/middle click still opens the task's project in a new tab.
  document.addEventListener("click", function (event) {
    var opener = event.target.closest("[data-panel]");
    if (!opener || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) {
      return;
    }
    event.preventDefault();
    // A task from the calendar's "+2 more": that list lies above the panel.
    document.querySelectorAll(":popover-open").forEach(function (list) { list.hidePopover(); });
    var panel = document.getElementById("open-panel");
    panel.value = JSON.stringify({ url: opener.dataset.panel, workspace: opener.dataset.panelWorkspace || "" });
    panel.dispatchEvent(new Event("change", { bubbles: true }));
  });

  function isPanelOpen() {
    return !!document.querySelector(".task-panel.open");
  }

  // A group that's only counted until it's opened (lazy_group in
  // app/views/my_work.blood: My work's Later, the calendar's No due date). Opening it fetches the
  // first page; its Show more row fetches the next.
  function loadLazyGroup(group) {
    if (!group.open || group.dataset.lazyLoaded || !window.htmx) {
      return;
    }
    group.dataset.lazyLoaded = "1";
    window.htmx.ajax("GET", group.dataset.lazyUrl, {
      target: group.querySelector("[data-lazy-rows]"),
      swap: "innerHTML",
    });
  }
  document.addEventListener("toggle", function (event) {
    if (event.target.matches && event.target.matches("details[data-lazy-group]")) {
      loadLazyGroup(event.target);
    }
  }, true);

  // A change made in the task panel or a checkbox redraws the page's list. A
  // lazy group that was open opens again (and fetches again: its count may
  // have changed), and any My work group that was collapsed stays collapsed.
  var pendingGroupStates = new Map();
  function rememberGroupStates(event) {
    var target = event.detail.target;
    if (!target || !target.querySelectorAll) {
      return;
    }
    var openLazy = Array.from(target.querySelectorAll("details[data-lazy-group][open]")).map(function (group) {
      return group.dataset.lazyGroup;
    });
    var closedGroups = Array.from(target.querySelectorAll("details[data-my-work-group]:not([open])")).map(function (group) {
      return group.dataset.myWorkGroup;
    });
    if (!openLazy.length && !closedGroups.length) {
      return;
    }
    // Close collapsed My work groups on the incoming OOB fragment before
    // insertion so they never flash open.
    var fragment = event.detail.fragment;
    if (fragment && fragment.querySelectorAll) {
      closedGroups.forEach(function (key) {
        var group = fragment.querySelector('details[data-my-work-group="' + key + '"]');
        if (group) {
          group.open = false;
        }
      });
    }
    pendingGroupStates.set(target, { openLazy: openLazy, closedGroups: closedGroups });
  }
  function applyGroupState(target) {
    if (!target || !pendingGroupStates.has(target)) {
      return;
    }
    var state = pendingGroupStates.get(target);
    pendingGroupStates.delete(target);
    state.openLazy.forEach(function (key) {
      var group = target.querySelector('details[data-lazy-group="' + key + '"]');
      if (group) {
        group.open = true;
        loadLazyGroup(group);
      }
    });
    state.closedGroups.forEach(function (key) {
      var group = target.querySelector('details[data-my-work-group="' + key + '"]');
      if (group) {
        group.open = false;
      }
    });
  }
  function restoreGroupStates(event) {
    if (!pendingGroupStates.size) {
      return;
    }
    if (event.type === "htmx:afterRequest") {
      // If the main swap target was detached by an OOB innerHTML swap (e.g.
      // ticking off a My work row), oobAfterSwap never bubbled to document;
      // afterRequest fires on a live ancestor once all swaps are done.
      Array.from(pendingGroupStates.keys()).forEach(applyGroupState);
      return;
    }
    applyGroupState(event.detail.target);
  }
  document.addEventListener("htmx:beforeSwap", rememberGroupStates);
  document.addEventListener("htmx:oobBeforeSwap", rememberGroupStates);
  document.addEventListener("htmx:afterSwap", restoreGroupStates);
  document.addEventListener("htmx:oobAfterSwap", restoreGroupStates);
  document.addEventListener("htmx:afterRequest", restoreGroupStates);

  // The sidebar's workspace groups remember being collapsed, per browser.
  var COLLAPSED_KEY = "vtodo-collapsed-workspaces";

  function readCollapsed() {
    try {
      return JSON.parse(localStorage.getItem(COLLAPSED_KEY) || "[]");
    } catch (e) {
      return [];
    }
  }

  function initProjectGroups() {
    var collapsed = readCollapsed();
    document.querySelectorAll("[data-project-group]").forEach(function (group) {
      var id = group.getAttribute("data-project-group");
      // The workspace you're in stays open.
      if (collapsed.indexOf(id) !== -1 && !group.querySelector(".is-active")) {
        group.open = false;
      }
      group.addEventListener("toggle", function () {
        var now = readCollapsed().filter(function (other) { return other !== id; });
        if (!group.open) {
          now.push(id);
        }
        try {
          localStorage.setItem(COLLAPSED_KEY, JSON.stringify(now));
        } catch (e) {
          // Private mode: it just won't be remembered.
        }
      });
    });
    document.querySelectorAll(".new-project").forEach(function (adder) {
      adder.addEventListener("toggle", function () {
        if (adder.open) {
          var input = adder.querySelector("input[name=name]");
          if (input) {
            input.focus();
          }
        }
      });
    });
  }

  // What a page needs once its body is in place: on first load, and again
  // after each sidebar click (hx-boost swaps the whole body, so anything
  // bound to an element inside it is bound again).
  function initPage() {
    initProjectGroups();

    var confirmElements = getConfirmModalElements();
    if (confirmElements.cancelButton) {
      confirmElements.cancelButton.addEventListener("click", function () {
        closeConfirmModal();
      });
    }
    if (confirmElements.confirmButton) {
      confirmElements.confirmButton.addEventListener("click", function () {
        var confirmAction = pendingConfirmAction;
        closeConfirmModal();
        if (confirmAction) {
          confirmAction();
        }
      });
    }
    if (confirmElements.modal) {
      confirmElements.modal.addEventListener("close", function () {
        resetConfirmModal();
      });
      confirmElements.modal.addEventListener("click", function (event) {
        var rect = confirmElements.modal.getBoundingClientRect();
        var isBackdropClick = (
          event.clientX < rect.left ||
          event.clientX > rect.right ||
          event.clientY < rect.top ||
          event.clientY > rect.bottom
        );
        if (isBackdropClick) {
          closeConfirmModal();
        }
      });
    }
  }

  document.addEventListener("DOMContentLoaded", initPage);

  // The sidebar and the phone's bar are hx-boost: a click fetches the next
  // page and swaps its body in, so the stylesheets, scripts and fonts stay
  // loaded.

  // Snapshot the stylesheets, scripts and lazy editor URL this tab loaded.
  // If a deploy ships new hashed assets while the tab is open, an hx-boost
  // navigation would swap the new <body> into the old <head>; noticing the
  // change lets us fall back to a real page load instead.
  function headAssetSignature(root) {
    if (!root || !root.querySelectorAll) {
      return "";
    }
    var assets = [];
    root.querySelectorAll('link[rel="stylesheet"][href^="/"]').forEach(function (el) {
      var href = el.getAttribute("href");
      if (href && href.indexOf("//") !== 0) {
        assets.push("css:" + href);
      }
    });
    root.querySelectorAll('script[src^="/"]').forEach(function (el) {
      var src = el.getAttribute("src");
      if (src && src.indexOf("//") !== 0) {
        assets.push("js:" + src);
      }
    });
    var editor = root.querySelector('meta[name="vsuite-editor"][content]');
    if (editor) {
      assets.push("editor:" + editor.getAttribute("content"));
    }
    return assets.join("\n");
  }

  function responseHeadAssets(html) {
    var end = html.search(/<\/head>/i);
    if (end === -1) {
      return "";
    }
    var doc = new DOMParser().parseFromString(html.slice(0, end + 7), "text/html");
    return headAssetSignature(doc.head);
  }

  var loadedHeadAssets = headAssetSignature(document.head);

  // A sidebar click, not one of the other requests aimed at body with
  // swap "none" (a card dropped on the board).
  function isBoostedPage(event) {
    return event.detail.target === document.body && event.detail.boosted === true;
  }

  document.addEventListener("htmx:beforeSwap", function (event) {
    if (!isBoostedPage(event)) {
      return;
    }
    var response = event.detail.serverResponse || "";
    var nextAssets = responseHeadAssets(response);
    if (loadedHeadAssets && nextAssets && nextAssets !== loadedHeadAssets) {
      event.detail.shouldSwap = false;
      var nextUrl = (event.detail.xhr && event.detail.xhr.responseURL)
        || (event.detail.pathInfo && event.detail.pathInfo.finalRequestPath);
      if (!nextUrl || nextUrl === window.location.href) {
        window.location.reload();
      } else {
        window.location.assign(nextUrl);
      }
    }
  });

  document.addEventListener("htmx:afterSwap", function (event) {
    if (!isBoostedPage(event)) {
      return;
    }
    setSidebarOpen(false);
  });

  document.addEventListener("htmx:afterSettle", function (event) {
    if (isBoostedPage(event)) {
      initPage();
    }
  });

  // Below 900px the sidebar is the Browse sheet (see .sidebar in app.css),
  // opened from the bar's Browse; its Search opens it at the search box.
  function setSidebarOpen(open) {
    document.documentElement.classList.toggle("sidebar-open", open);
  }

  document.addEventListener("click", function (event) {
    if (event.target.closest("[data-sidebar-toggle]")) {
      setSidebarOpen(!document.documentElement.classList.contains("sidebar-open"));
      return;
    }
    if (event.target.closest("[data-sidebar-search-open]")) {
      setSidebarOpen(true);
      var search = document.querySelector("[data-sidebar-search]");
      if (search) {
        search.focus({ preventScroll: true });
      }
      return;
    }
    if (event.target.closest("[data-sidebar-close]")) {
      setSidebarOpen(false);
    }

    var modalOpenTrigger = event.target.closest("[data-open-modal]");
    if (modalOpenTrigger) {
      var modal = document.getElementById(modalOpenTrigger.getAttribute("data-open-modal"));
      if (modal && typeof modal.showModal === "function") {
        modal.showModal();
        var nameInput = modal.querySelector('input[type="text"]');
        if (nameInput) {
          window.requestAnimationFrame(function () {
            nameInput.focus();
          });
        }
      }
      return;
    }

    var modalCloseTrigger = event.target.closest("[data-close-modal]");
    if (modalCloseTrigger) {
      var closingModal = modalCloseTrigger.closest("dialog");
      if (closingModal) {
        closingModal.close();
      }
      return;
    }

    if (event.target.tagName === "DIALOG" && event.target.hasAttribute("data-close-on-backdrop")) {
      event.target.close();
      return;
    }
  });

  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape") {
      if (isConfirmModalOpen()) {
        return;
      }
      setSidebarOpen(false);
    }
  }, true);

  // blood-web starts the islands that a page comes with. These start the ones that htmx brings, and stop the ones it took away.
  document.addEventListener("htmx:load", function (event) {
    window.__bwIslands = (window.__bwIslands || []).filter(function (island) {
      if (!island.root.isConnected) {
        island.unmount();
      }
      return island.root.isConnected;
    });
    if (window.__bwBoot) {
      var brought = event.detail.elt;
      (brought.matches("[data-bw-island]") ? [brought] : brought.querySelectorAll("[data-bw-island]")).forEach(function (root) {
        window.__bwBoot(root);
      });
    }
  });

  document.addEventListener("dragstart", function (event) {
    // A card, or a My work row in the calendar's No due date.
    var card = event.target.closest(".task-card[draggable], .task-row[draggable]");
    if (!card) {
      return;
    }
    draggingTaskId = card.dataset.taskId;
    draggingCard = card;
    event.dataTransfer.setData("text/plain", card.dataset.taskId);
    event.dataTransfer.effectAllowed = "move";
    setTimeout(function () {
      card.classList.add("dragging");
    }, 0);
  });

  document.addEventListener("dragend", function (event) {
    var draggedCard = event.target.closest(".task-card[draggable], .task-row[draggable]");
    if (draggedCard) {
      draggedCard.classList.remove("dragging");
    }
    document.querySelectorAll(".task-list.drag-over").forEach(function (list) {
      list.classList.remove("drag-over");
    });
    clearCardDropIndicators();
    draggingTaskId = null;
    draggingCard = null;
    dropTargetCard = null;
    dropPosition = null;
  });

  document.addEventListener("dragover", function (event) {
    var list = event.target.closest(".task-list");
    if (!list) {
      return;
    }
    event.preventDefault();
    event.dataTransfer.dropEffect = "move";
    document.querySelectorAll(".task-list.drag-over").forEach(function (candidate) {
      if (candidate !== list) {
        candidate.classList.remove("drag-over");
      }
    });
    list.classList.add("drag-over");

    var targetCard = event.target.closest(".task-card");
    if (targetCard && targetCard.dataset.taskId !== draggingTaskId) {
      var rect = targetCard.getBoundingClientRect();
      var nextPosition = event.clientY < rect.top + rect.height / 2 ? "before" : "after";
      if (targetCard !== dropTargetCard || nextPosition !== dropPosition) {
        clearCardDropIndicators();
        dropTargetCard = targetCard;
        dropPosition = nextPosition;
        targetCard.classList.add(nextPosition === "before" ? "drop-before" : "drop-after");
      }
    } else if (!targetCard) {
      clearCardDropIndicators();
      dropTargetCard = null;
      dropPosition = null;
    }
  });

  document.addEventListener("dragleave", function (event) {
    var list = event.target.closest(".task-list");
    if (list && !list.contains(event.relatedTarget)) {
      list.classList.remove("drag-over");
      clearCardDropIndicators();
      dropTargetCard = null;
      dropPosition = null;
    }
  });

  document.addEventListener("drop", function (event) {
    var list = event.target.closest(".task-list");
    if (!list) {
      return;
    }
    event.preventDefault();
    list.classList.remove("drag-over");
    clearCardDropIndicators();

    var taskId = event.dataTransfer.getData("text/plain");
    var card = draggingCard;

    if (card && card.closest(".task-list") === list && list.hasAttribute("data-sorted")) {
      // The board is sorted (Display → Ordering): its order isn't the drag order.
    } else if (card && card.closest(".task-list") === list) {
      var cardHome = card.parentNode;
      var cardNext = card.nextSibling;
      if (dropTargetCard && dropTargetCard !== card) {
        if (dropPosition === "before") {
          list.insertBefore(card, dropTargetCard);
        } else {
          list.insertBefore(card, dropTargetCard.nextSibling);
        }
      }
      var newOrder = Array.from(list.querySelectorAll(".task-card")).map(function (taskCard) {
        return parseInt(taskCard.dataset.taskId, 10);
      });
      postJson("/board/tasks/reorder/", { order: newOrder }, function () {
        restoreNode(cardHome, card, cardNext);
      });
    } else {
      window.htmx.ajax("POST", "/board/tasks/" + taskId + "/move/", {
        target: "body",
        swap: "none",
        // A column of statuses sets the status; a column of a field's values sets the field.
        values: list.dataset.fieldLane
          ? { field_lane: list.dataset.fieldLane }
          : { new_status: list.dataset.defaultStatus },
      });
    }

    dropTargetCard = null;
    dropPosition = null;
    draggingTaskId = null;
    draggingCard = null;
  });

  // What used to be inline handlers (onclick=, hx-on::), which the Content
  // Security Policy no longer runs. The views mark elements with data-*
  // attributes instead, and these listeners act on them.
  document.addEventListener("click", function (event) {
    var target = event.target.closest("[data-confirm]");
    if (target && !window.confirm(target.getAttribute("data-confirm"))) {
      event.preventDefault();
      event.stopImmediatePropagation();
    }
  }, true);

  document.addEventListener("change", function (event) {
    var target = event.target;
    if (target.matches("select[data-submit-on-change], input[data-submit-on-change]") && target.form) {
      target.form.submit();
    } else if (target.matches("select[data-load-saved-view]") && target.value && window.htmx) {
      window.htmx.ajax("POST", target.value, { target: "#task-list-content", swap: "innerHTML" });
    }
  });

  document.addEventListener("htmx:afterRequest", function (event) {
    if (event.detail.elt.matches("form[data-reset-after]")) {
      event.detail.elt.reset();
    }
  });

  // Calendar: drag a task card onto a day cell or the no-date pane to reschedule
  // it. Uses a distinct .calendar-drop-zone class (never .task-list) so this never
  // double-fires alongside the board's own .task-list drag handling above.
  document.addEventListener("dragover", function (event) {
    var zone = event.target.closest(".calendar-drop-zone");
    if (!zone) {
      return;
    }
    event.preventDefault();
    event.dataTransfer.dropEffect = "move";
    document.querySelectorAll(".calendar-drop-zone.drag-over").forEach(function (candidate) {
      if (candidate !== zone) {
        candidate.classList.remove("drag-over");
      }
    });
    zone.classList.add("drag-over");
  });

  document.addEventListener("dragleave", function (event) {
    var zone = event.target.closest(".calendar-drop-zone");
    if (zone && !zone.contains(event.relatedTarget)) {
      zone.classList.remove("drag-over");
    }
  });

  document.addEventListener("dragend", function () {
    document.querySelectorAll(".calendar-drop-zone.drag-over").forEach(function (zone) {
      zone.classList.remove("drag-over");
    });
  });

  document.addEventListener("drop", function (event) {
    var zone = event.target.closest(".calendar-drop-zone");
    if (!zone) {
      return;
    }
    event.preventDefault();
    zone.classList.remove("drag-over");

    var taskId = event.dataTransfer.getData("text/plain");
    var card = document.getElementById("task-" + taskId);
    if (card && card.closest(".calendar-drop-zone") === zone) {
      return;
    }

    window.htmx.ajax("POST", "/calendar/tasks/" + taskId + "/reschedule/", {
      target: "#task-list-content",
      swap: "innerHTML",
      values: { due_date: zone.dataset.date || "" },
    });
  });

  document.addEventListener("htmx:confirm", function (event) {
    if (!event.detail.question) {
      return;
    }

    event.preventDefault();

    var didOpenModal = openConfirmModal(event.detail.question, function () {
      event.detail.issueRequest(true);
    });

    if (!didOpenModal && window.confirm(event.detail.question)) {
      event.detail.issueRequest(true);
    }
  });

  // A short message at the bottom of the page. The server sends one with
  // HX-Trigger: {"vtodoToast": "Moved 3 tasks to Chores."}.
  var toastTimer = null;
  function showToast(message) {
    var toast = document.getElementById("toast");
    if (!toast || !message) {
      return;
    }
    toast.textContent = message;
    toast.hidden = false;
    window.clearTimeout(toastTimer);
    toastTimer = window.setTimeout(function () {
      toast.hidden = true;
    }, 3500);
  }

  document.body.addEventListener("vtodoToast", function (event) {
    showToast(event.detail && event.detail.value);
  });

  // --- select mode: the list ------------------------------------------------
  // ⋯ → Select tasks, Shift-click a row, or a long press on one. The circles
  // become checkboxes (CSS: html.is-selecting), a tap on a row ticks it
  // instead of opening it, the selection bar takes the toolbar's place and
  // the actions (#bulk-form) float at the bottom. Done, Escape or a
  // finished action leaves it.
  var root = document.documentElement;

  function selecting() {
    return root.classList.contains("is-selecting");
  }

  function bulkForm() {
    return document.getElementById("bulk-form");
  }

  function syncSelection() {
    var bar = document.querySelector("[data-select-bar]");
    var form = bulkForm();
    if (!bar || !form) {
      return;
    }
    var on = selecting();
    bar.hidden = !on;
    form.hidden = !on;
    var boxes = document.querySelectorAll("#task-list-content .task-row-select");
    var picked = document.querySelectorAll("#task-list-content .task-row-select:checked").length;
    bar.querySelector("[data-bulk-count]").textContent = picked + " selected";
    var all = bar.querySelector("[data-select-all]");
    if (all) {
      all.textContent = boxes.length && picked === boxes.length ? "Select none" : "Select all " + boxes.length;
    }
    form.querySelector("[data-bulk-actions]").disabled = picked === 0;
  }

  function startSelecting(row) {
    if (!bulkForm()) {
      return;
    }
    root.classList.add("is-selecting");
    var box = row && row.querySelector(".task-row-select");
    if (box) {
      box.checked = true;
    }
    syncSelection();
  }

  function endSelecting() {
    root.classList.remove("is-selecting");
    document.querySelectorAll(".task-row-select:checked").forEach(function (box) {
      box.checked = false;
    });
    var form = bulkForm();
    if (form) {
      form.reset();
    }
    syncSelection();
  }

  function runBulk(action) {
    var form = bulkForm();
    if (!form || !window.htmx) {
      return;
    }
    form.querySelector("[data-bulk-action-field]").value = action;
    window.htmx.trigger(form, "submit");
  }

  // A long press starts selecting with that row; its click mustn't untick it.
  var pressTimer = null;
  var pressed = false;
  document.addEventListener("touchstart", function (event) {
    var row = event.target.closest && event.target.closest("#task-list-content .task-row");
    pressed = false;
    if (!row || selecting() || !bulkForm() || event.touches.length !== 1) {
      return;
    }
    pressTimer = window.setTimeout(function () {
      pressed = true;
      startSelecting(row);
      if (navigator.vibrate) {
        navigator.vibrate(10);
      }
    }, 450);
  }, { passive: true });
  ["touchmove", "touchend", "touchcancel"].forEach(function (type) {
    document.addEventListener(type, function () {
      window.clearTimeout(pressTimer);
    }, { passive: true });
  });
  document.addEventListener("contextmenu", function (event) {
    if (pressed) {
      event.preventDefault();
    }
  });

  // Capture: in select mode a row's click ticks it, before htmx opens the
  // panel or a tag filters the list.
  document.addEventListener("click", function (event) {
    if (!event.target.closest) {
      return;
    }
    if (event.target.closest("[data-select-start]")) {
      startSelecting(null);
      return;
    }
    if (event.target.closest("[data-select-end]")) {
      endSelecting();
      return;
    }
    if (event.target.closest("[data-select-all]")) {
      var boxes = document.querySelectorAll("#task-list-content .task-row-select");
      var every = Array.prototype.every.call(boxes, function (box) { return box.checked; });
      boxes.forEach(function (box) {
        box.checked = !every;
      });
      syncSelection();
      return;
    }
    var run = event.target.closest("[data-bulk-run]");
    if (run) {
      runBulk(run.getAttribute("data-bulk-run"));
      return;
    }
    var row = event.target.closest("#task-list-content .task-row");
    if (!row || !bulkForm()) {
      return;
    }
    if (pressed) {
      pressed = false;
      event.preventDefault();
      event.stopPropagation();
      return;
    }
    if (selecting()) {
      if (event.target.classList.contains("task-row-select")) {
        return;
      }
      event.preventDefault();
      event.stopPropagation();
      var box = row.querySelector(".task-row-select");
      if (box) {
        box.checked = !box.checked;
        syncSelection();
      }
      return;
    }
    if (event.shiftKey) {
      event.preventDefault();
      event.stopPropagation();
      startSelecting(row);
    }
  }, true);

  document.addEventListener("change", function (event) {
    var target = event.target;
    if (target.classList && target.classList.contains("task-row-select")) {
      syncSelection();
      return;
    }
    if (!target.form || target.form.id !== "bulk-form") {
      return;
    }
    if (target.matches("[data-bulk-action]") && target.value) {
      if (target.value === "pick") {
        var date = target.form.querySelector("[data-bulk-date]");
        try {
          date.showPicker();
        } catch (_) {
          date.focus();
        }
        return;
      }
      runBulk(target.getAttribute("data-bulk-action"));
    } else if (target.matches("[data-bulk-date]") && target.value) {
      runBulk("due");
    }
  });

  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape" && selecting() && !isPanelOpen()) {
      endSelecting();
    }
  });

  document.body.addEventListener("vtodoSelectDone", endSelecting);

  document.body.addEventListener("htmx:afterSwap", function (event) {
    if (event.target.id === "task-list-content") {
      syncSelection();
    }
  });

  // A key clicks the button or link that names it in aria-keyshortcuts: F or / opens Filter, V goes from the List to
  // the Board and back. Not while typing, or while something lies above the page.
  document.addEventListener("keydown", function (event) {
    if (event.metaKey || event.ctrlKey || event.altKey || event.defaultPrevented || event.target.isContentEditable ||
        event.target.matches("input, textarea, select") || isPanelOpen() ||
        document.querySelector("dialog[open], :popover-open")) {
      return;
    }
    var shortcut = document.querySelector('[aria-keyshortcuts~="' + CSS.escape(event.key.toUpperCase()) + '"]');
    if (shortcut) {
      event.preventDefault();
      shortcut.click();
    }
  });

  // A chip opens the Filter menu at its field, by clicking that field in the menu.
  document.addEventListener("click", function (event) {
    var chip = event.target.closest("[data-filter-open]");
    if (chip) {
      document.getElementById("filter-button").click();
      var field = document.getElementById(chip.getAttribute("data-filter-open"));
      if (field) {
        field.click();
      }
    }
  });
})();
