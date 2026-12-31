// What the List and Board still need while they use htmx: drag, select mode, filter shortcuts, confirm and toast.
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

  function isPanelOpen() {
    return !!document.querySelector(".task-panel.open");
  }

  // The question before a card, lane or project goes, for the List and Board's htmx requests.
  function initPage() {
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
    // A card on the Board, or a draggable row.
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
        document.querySelector("dialog:modal, :popover-open")) {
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
