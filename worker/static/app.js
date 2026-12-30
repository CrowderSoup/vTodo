(function () {
  var draggingTaskId = null;
  var draggingCard = null;
  var dropTargetCard = null;
  var dropPosition = null;
  var notesEditor = null;
  var commentEditor = null;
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

  function getCsrfToken() {
    var match = document.cookie.match(/csrftoken=([^;]+)/);
    return match ? match[1] : "";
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
        "X-CSRFToken": getCsrfToken(),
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

  function destroyEditors() {
    if (notesEditor) {
      notesEditor.destroy();
      notesEditor = null;
    }
    if (commentEditor) {
      commentEditor.destroy();
      commentEditor = null;
    }
  }

  // The Markdown editor for task notes and comments: vJournal's, the same in
  // both apps (static/vendor/vsuite-theme/vsuite-editor.js, copied from
  // vJournal by scripts/vsuite_theme.py). It's big, so it loads the first
  // time a panel needs it, from <meta name="vsuite-editor">.
  var editorScript = null;
  function loadEditor() {
    if (window.vsuiteEditor) {
      return Promise.resolve(window.vsuiteEditor);
    }
    if (!editorScript) {
      var meta = document.querySelector('meta[name="vsuite-editor"]');
      editorScript = new Promise(function (resolve, reject) {
        if (!meta) {
          reject(new Error("No editor on this page."));
          return;
        }
        var script = document.createElement("script");
        script.src = meta.content;
        script.onload = function () {
          resolve(window.vsuiteEditor);
        };
        script.onerror = function () {
          editorScript = null;
          reject(new Error("The editor didn't load."));
        };
        document.head.appendChild(script);
      });
    }
    return editorScript;
  }

  // The textarea stays what the form posts: the editor writes every change
  // back to it. Until the editor loads, or if it can't, the textarea works.
  function initTaskEditors() {
    if (!document.getElementById("task-notes-editor") && !document.getElementById("task-comment-editor")) {
      return;
    }
    loadEditor().then(function () {
      var notesTextarea = document.getElementById("task-notes-editor");
      if (notesTextarea && !notesTextarea.hidden) {
        if (notesEditor) {
          notesEditor.destroy();
        }
        notesEditor = window.vsuiteEditor.mount(notesTextarea, { minHeight: "180px" });
      }
      var commentTextarea = document.getElementById("task-comment-editor");
      if (commentTextarea && !commentTextarea.hidden) {
        if (commentEditor) {
          commentEditor.destroy();
        }
        commentEditor = window.vsuiteEditor.mount(commentTextarea, { minHeight: "90px" });
      }
    }, function () {
      /* The plain textareas still work. */
    });
  }

  function getTagInputElements(container) {
    return {
      container: container,
      chips: container.querySelector("[data-tag-chips]"),
      field: container.querySelector("[data-tag-field]"),
      suggestions: container.querySelector("[data-tag-suggestions]"),
      hiddenInput: document.getElementById(container.dataset.fieldId),
      knownTagsScript: document.getElementById(container.dataset.fieldId + "-known-tags"),
    };
  }

  function tagInputCurrentTags(els) {
    return Array.from(els.chips.querySelectorAll("[data-tag]")).map(function (chip) {
      return chip.dataset.tag;
    });
  }

  function tagInputSyncHidden(els) {
    els.hiddenInput.value = tagInputCurrentTags(els).join(", ");
  }

  function tagInputAddChip(els, rawValue) {
    var value = rawValue.trim();
    if (!value) {
      return;
    }
    var existing = tagInputCurrentTags(els).map(function (t) { return t.toLowerCase(); });
    if (existing.indexOf(value.toLowerCase()) !== -1) {
      return;
    }

    var chip = document.createElement("span");
    chip.className = "tag-chip";
    chip.dataset.tag = value;

    var label = document.createElement("span");
    label.className = "tag-chip-label";
    label.textContent = value;

    var remove = document.createElement("button");
    remove.type = "button";
    remove.className = "tag-chip-remove";
    remove.setAttribute("data-tag-remove", "");
    remove.setAttribute("aria-label", "Remove tag " + value);
    remove.textContent = "×";

    chip.appendChild(label);
    chip.appendChild(remove);
    els.chips.appendChild(chip);
    tagInputSyncHidden(els);
  }

  function tagInputRemoveLastChip(els) {
    var chips = els.chips.querySelectorAll("[data-tag]");
    if (!chips.length) {
      return;
    }
    chips[chips.length - 1].remove();
    tagInputSyncHidden(els);
  }

  function tagInputKnownTags(els) {
    if (!els.knownTagsScript) {
      return [];
    }
    try {
      return JSON.parse(els.knownTagsScript.textContent) || [];
    } catch (e) {
      return [];
    }
  }

  function tagInputHideSuggestions(els) {
    els.suggestions.hidden = true;
    els.suggestions.innerHTML = "";
  }

  function tagInputShowSuggestions(els) {
    var query = els.field.value.trim().toLowerCase();
    var current = tagInputCurrentTags(els).map(function (t) { return t.toLowerCase(); });
    var matches = tagInputKnownTags(els).filter(function (tag) {
      var lower = tag.toLowerCase();
      return current.indexOf(lower) === -1 && (!query || lower.indexOf(query) !== -1);
    }).slice(0, 8);

    if (!matches.length) {
      tagInputHideSuggestions(els);
      return;
    }

    els.suggestions.innerHTML = "";
    matches.forEach(function (tag) {
      var item = document.createElement("li");
      var button = document.createElement("button");
      button.type = "button";
      button.className = "tag-input-suggestion";
      button.textContent = tag;
      // mousedown (not click) so preventDefault stops the field from
      // blurring first -- otherwise the suggestion list would already be
      // hidden by the blur handler before the click fires.
      button.addEventListener("mousedown", function (event) {
        event.preventDefault();
        tagInputAddChip(els, tag);
        els.field.value = "";
        tagInputHideSuggestions(els);
        els.field.focus();
      });
      item.appendChild(button);
      els.suggestions.appendChild(item);
    });
    els.suggestions.hidden = false;
  }

  function initTagInput(container) {
    if (container.dataset.tagInputInitialized) {
      return;
    }
    container.dataset.tagInputInitialized = "true";

    var els = getTagInputElements(container);
    if (!els.hiddenInput || !els.field || !els.chips) {
      return;
    }

    els.hiddenInput.value.split(",").map(function (t) { return t.trim(); }).filter(Boolean).forEach(function (tag) {
      tagInputAddChip(els, tag);
    });

    els.field.addEventListener("input", function () {
      tagInputShowSuggestions(els);
    });

    els.field.addEventListener("focus", function () {
      tagInputShowSuggestions(els);
    });

    els.field.addEventListener("blur", function () {
      tagInputHideSuggestions(els);
    });

    els.field.addEventListener("keydown", function (event) {
      if (event.key === "Enter" || event.key === ",") {
        event.preventDefault();
        tagInputAddChip(els, els.field.value);
        els.field.value = "";
        tagInputHideSuggestions(els);
        return;
      }
      if (event.key === "Backspace" && !els.field.value) {
        tagInputRemoveLastChip(els);
        return;
      }
      if (event.key === "Escape") {
        tagInputHideSuggestions(els);
      }
    });

    els.chips.addEventListener("click", function (event) {
      var removeButton = event.target.closest("[data-tag-remove]");
      if (!removeButton) {
        return;
      }
      removeButton.closest("[data-tag]").remove();
      tagInputSyncHidden(els);
    });
  }

  function initTagInputs(root) {
    (root || document).querySelectorAll("[data-tag-input]").forEach(function (container) {
      initTagInput(container);
    });
  }

  // Assignee picker: a single-select combobox over the people and agents who
  // can be assigned in the workspace (rendered as JSON next to the field).
  function initAssigneePicker(container) {
    if (container.dataset.assigneePickerInitialized) {
      return;
    }
    container.dataset.assigneePickerInitialized = "true";

    var fieldId = container.dataset.fieldId;
    var hidden = document.getElementById(fieldId);
    var search = container.querySelector("[data-assignee-search]");
    var chipSlot = container.querySelector("[data-assignee-chip]");
    var list = container.querySelector("[data-assignee-options]");
    var optionsScript = document.getElementById(fieldId + "-options");
    if (!hidden || !search || !chipSlot || !list) {
      return;
    }

    var options = [];
    try {
      options = JSON.parse(optionsScript ? optionsScript.textContent : "[]") || [];
    } catch (e) {
      options = [];
    }
    var matches = [];
    var activeIndex = -1;

    function label(option) {
      return option.name + (option.me ? " (you)" : "");
    }

    function selected() {
      var id = parseInt(hidden.value, 10);
      return options.find(function (option) { return option.id === id; }) || null;
    }

    function renderChip() {
      chipSlot.innerHTML = "";
      var option = selected();
      if (!option) {
        if (hidden.value) {
          // Someone who can no longer be assigned here. Keep the value until
          // it is changed, but say so rather than showing nothing.
          var stale = document.createElement("span");
          stale.className = "field-help";
          stale.textContent = "Someone who has left this workspace";
          chipSlot.appendChild(stale);
        }
        search.placeholder = "Search people and agents…";
        return;
      }
      var chip = document.createElement("span");
      chip.className = "tag-chip";

      var text = document.createElement("span");
      text.className = "tag-chip-label";
      text.textContent = label(option);
      chip.appendChild(text);

      if (option.agent) {
        var badge = document.createElement("span");
        badge.className = "assignee-agent-badge";
        badge.textContent = "agent";
        chip.appendChild(badge);
      }

      var remove = document.createElement("button");
      remove.type = "button";
      remove.className = "tag-chip-remove";
      remove.setAttribute("aria-label", "Unassign " + option.name);
      remove.textContent = "×";
      remove.addEventListener("click", function () {
        choose(null);
        search.focus();
      });
      chip.appendChild(remove);
      chipSlot.appendChild(chip);
      search.placeholder = "Change…";
    }

    function close() {
      list.hidden = true;
      list.innerHTML = "";
      search.setAttribute("aria-expanded", "false");
      search.removeAttribute("aria-activedescendant");
      activeIndex = -1;
    }

    function choose(option) {
      hidden.value = option ? String(option.id) : "";
      search.value = "";
      close();
      renderChip();
    }

    function highlight(index) {
      var items = list.querySelectorAll("[role=option]");
      if (!items.length) {
        return;
      }
      activeIndex = (index + items.length) % items.length;
      items.forEach(function (item, i) {
        var on = i === activeIndex;
        item.classList.toggle("is-active", on);
        item.setAttribute("aria-selected", on ? "true" : "false");
        if (on) {
          search.setAttribute("aria-activedescendant", item.id);
          item.scrollIntoView({ block: "nearest" });
        }
      });
    }

    function open() {
      var query = search.value.trim().toLowerCase();
      var current = selected();
      matches = options.filter(function (option) {
        if (current && option.id === current.id) {
          return false;
        }
        return !query || option.name.toLowerCase().indexOf(query) !== -1;
      });

      list.innerHTML = "";
      activeIndex = -1;
      if (!matches.length) {
        var empty = document.createElement("li");
        empty.className = "tag-input-suggestion assignee-picker-empty";
        empty.textContent = query ? "No one matches “" + search.value.trim() + "”" : "No one else can be assigned here";
        list.appendChild(empty);
      }
      matches.forEach(function (option, i) {
        var item = document.createElement("li");
        item.id = fieldId + "-option-" + option.id;
        item.className = "tag-input-suggestion assignee-picker-option";
        item.setAttribute("role", "option");
        item.setAttribute("aria-selected", "false");

        var name = document.createElement("span");
        name.textContent = label(option);
        item.appendChild(name);
        if (option.agent) {
          var badge = document.createElement("span");
          badge.className = "assignee-agent-badge";
          badge.textContent = "agent";
          item.appendChild(badge);
        }

        // mousedown so the field doesn't blur (and close the list) first.
        item.addEventListener("mousedown", function (event) {
          event.preventDefault();
          choose(option);
        });
        item.addEventListener("mousemove", function () {
          if (activeIndex !== i) {
            highlight(i);
          }
        });
        list.appendChild(item);
      });
      list.hidden = false;
      search.setAttribute("aria-expanded", "true");
      if (query && matches.length) {
        highlight(0);
      }
    }

    search.addEventListener("focus", open);
    search.addEventListener("input", open);
    search.addEventListener("blur", close);
    search.addEventListener("keydown", function (event) {
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        if (list.hidden) {
          open();
        }
        highlight(activeIndex + (event.key === "ArrowDown" ? 1 : -1));
        return;
      }
      if (event.key === "Enter") {
        // Never submit the form from the search box.
        event.preventDefault();
        if (activeIndex >= 0 && matches[activeIndex]) {
          choose(matches[activeIndex]);
        }
        return;
      }
      if (event.key === "Escape" && !list.hidden) {
        event.stopPropagation();
        close();
        return;
      }
      if (event.key === "Backspace" && !search.value && hidden.value) {
        choose(null);
        open();
      }
    });

    renderChip();
  }

  function initAssigneePickers(root) {
    (root || document).querySelectorAll("[data-assignee-picker]").forEach(initAssigneePicker);
  }

  function flushTagInputFields(event) {
    document.querySelectorAll("[data-tag-input]").forEach(function (container) {
      var els = getTagInputElements(container);
      if (!els.hiddenInput || !els.field) {
        return;
      }
      // Whatever's still typed but not yet committed to a chip counts too --
      // the old plain comma-separated input never lost a trailing, un-punctuated
      // tag either, so Enter/comma shouldn't be required just to not lose it.
      if (els.field.value.trim()) {
        tagInputAddChip(els, els.field.value);
        els.field.value = "";
      }

      var requestElement = event && (event.detail.elt || event.target);
      if (!requestElement || !requestElement.closest) {
        return;
      }
      var form = requestElement.matches("form") ? requestElement : requestElement.closest("form");
      if (form && form.contains(els.hiddenInput)) {
        event.detail.parameters[els.hiddenInput.name] = els.hiddenInput.value;
      }
    });
  }

  function syncEditorValue(event, editor, textareaId, fieldName) {
    if (!editor) {
      return;
    }

    var textarea = document.getElementById(textareaId);
    if (!textarea) {
      return;
    }

    var value = editor.value();
    textarea.value = value;

    var requestElement = event.detail.elt || event.target;
    if (!requestElement || !requestElement.closest) {
      return;
    }

    var form = requestElement.matches("form") ? requestElement : requestElement.closest("form");
    if (form && form.contains(textarea)) {
      // HTMX has already collected form values at configRequest time,
      // so update the request payload directly as well as the hidden textarea.
      event.detail.parameters[fieldName] = value;
    }
  }

  // The theme switch in the user menu: Auto (follow the device), Light, Dark.
  function themeChoice() {
    try {
      return localStorage.getItem("vtodo-theme") || "system";
    } catch (e) {
      return "system";
    }
  }

  function syncThemeSwitch() {
    var choice = themeChoice();
    document.querySelectorAll("[data-theme-choice]").forEach(function (button) {
      button.setAttribute("aria-pressed", button.dataset.themeChoice === choice ? "true" : "false");
    });
  }

  function closeOpenDisclosures(exception) {
    document.querySelectorAll(".calendar-day-popover.open, .filter-bar-popover.open, .user-menu-popover.open").forEach(function (menu) {
      if (menu !== exception && !(exception && menu.contains(exception))) {
        menu.classList.remove("open");
        var host = menu.closest(".frame-account-menu");
        if (host) {
          host.classList.remove("frame-popover-open");
        }
        var opener = menu.previousElementSibling;
        if (opener && opener.hasAttribute("data-disclosure-toggle")) {
          opener.setAttribute("aria-expanded", "false");
        }
      }
    });
  }

  function openTaskPanel() {
    var panel = document.getElementById("task-panel");
    var overlay = document.getElementById("task-panel-overlay");
    if (!panel || !overlay) {
      return;
    }
    panel.classList.add("open");
    overlay.classList.add("open");
    document.body.classList.add("panel-open");
  }

  function closeTaskPanel() {
    var panel = document.getElementById("task-panel");
    var overlay = document.getElementById("task-panel-overlay");
    if (!panel || !overlay) {
      return;
    }
    panel.classList.remove("open");
    overlay.classList.remove("open");
    document.body.classList.remove("panel-open");
    destroyEditors();
  }

  function vtodoSetTheme(choice) {
    try {
      if (choice === "light" || choice === "dark") {
        localStorage.setItem("vtodo-theme", choice);
      } else {
        localStorage.removeItem("vtodo-theme");
      }
    } catch (e) {}
    if (window.vtodoApplyTheme) {
      window.vtodoApplyTheme();
    }
    syncThemeSwitch();
  }

  // ?task=12 opens that task's panel: how a link from another page (a task
  // moved to another workspace, say) opens it in its project. The parameter
  // is dropped so a reload doesn't reopen it.
  function openTaskFromUrl() {
    var params = new URLSearchParams(window.location.search);
    var taskId = params.get("task");
    if (!taskId || !/^\d+$/.test(taskId) || !window.htmx || !document.getElementById("task-panel-content")) {
      return;
    }
    params.delete("task");
    var rest = params.toString();
    window.history.replaceState(null, "", window.location.pathname + (rest ? "?" + rest : ""));
    openTaskInPanel(taskId, null);
  }

  // Open a task in the panel. `workspaceId` is for a task outside the active
  // workspace (My work lists every one): the panel's requests then name that
  // workspace in X-Workspace-Id, and the active workspace stays as it is.
  function openTaskInPanel(taskId, workspaceId) {
    var content = document.getElementById("task-panel-content");
    if (workspaceId) {
      content.dataset.workspaceId = workspaceId;
    } else {
      delete content.dataset.workspaceId;
    }
    window.htmx.ajax("GET", "/board/tasks/" + taskId + "/panel/", {
      target: "#task-panel-content",
      swap: "innerHTML",
      headers: panelWorkspaceHeaders(),
    }).then(function () {
      openTaskPanel();
    });
  }

  // The create form in the panel, for the active workspace. My work leaves
  // the panel naming whichever workspace its last task was in, so clear that
  // first or the new task would land there.
  function openNewTaskPanel(dueDate) {
    var content = document.getElementById("task-panel-content");
    if (!content || !window.htmx) {
      return;
    }
    delete content.dataset.workspaceId;
    var url = "/board/tasks/panel/create/";
    if (dueDate && /^\d{4}-\d{2}-\d{2}$/.test(dueDate)) {
      url += "?due_date=" + dueDate;
    }
    window.htmx.ajax("GET", url, {
      target: "#task-panel-content",
      swap: "innerHTML",
    }).then(function () {
      openTaskPanel();
    });
  }

  // The X-Workspace-Id header for requests made from the task panel, or none.
  function panelWorkspaceHeaders() {
    var content = document.getElementById("task-panel-content");
    var id = content && content.dataset.workspaceId;
    return id ? { "X-Workspace-Id": id } : {};
  }

  // A link marked data-panel-task opens that task in the panel, right here
  // (data-panel-workspace names its workspace). It stays a real link, so a
  // ctrl/cmd/middle click still opens the task's project in a new tab.
  document.addEventListener("click", function (event) {
    var link = event.target.closest("a[data-panel-task]");
    if (!link || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) {
      return;
    }
    if (!window.htmx || !document.getElementById("task-panel-content")) {
      return;
    }
    event.preventDefault();
    openTaskInPanel(link.getAttribute("data-panel-task"), link.getAttribute("data-panel-workspace"));
  });

  // A group that's only counted until it's opened (partials/_lazy_group.html:
  // My work's Later, the calendar's No due date). Opening it fetches the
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
    syncThemeSwitch();
    openTaskFromUrl();
    initProjectGroups();
    initAssigneePickers(document);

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
  // loaded. htmx keeps <body>'s own attributes, so carry the page's class
  // (page-board, page-list...) over, and drop what the last page left open.
  var boostedBodyClass = null;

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
      return;
    }
    var match = /<body[^>]*\sclass="([^"]*)"/i.exec(response);
    boostedBodyClass = match ? match[1] : "";
    // The panel and its editors are about to go with the old body.
    destroyEditors();
  });

  document.addEventListener("htmx:afterSwap", function (event) {
    if (!isBoostedPage(event) || boostedBodyClass === null) {
      return;
    }
    document.body.className = boostedBodyClass;
    boostedBodyClass = null;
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

    var copyBtn = event.target.closest("[data-copy]");
    if (copyBtn && navigator.clipboard) {
      var copyVal = copyBtn.getAttribute("data-copy") || "";
      var copyLabel = copyBtn.querySelector("[data-copy-label]") || copyBtn;
      var prevLabel = copyLabel.textContent;
      navigator.clipboard.writeText(copyVal).then(function () {
        copyLabel.textContent = "Copied";
        window.setTimeout(function () {
          copyLabel.textContent = prevLabel;
        }, 1600);
      }).catch(function () {});
      return;
    }

    var disclosureToggle = event.target.closest("[data-disclosure-toggle]");
    if (disclosureToggle) {
      event.preventDefault();
      var disclosure = disclosureToggle.nextElementSibling;
      if (disclosure) {
        var isOpen = disclosure.classList.contains("open");
        closeOpenDisclosures(isOpen ? null : disclosure);
        var nextOpen = !isOpen;
        disclosure.classList.toggle("open", nextOpen);
        disclosureToggle.setAttribute("aria-expanded", String(nextOpen));
        var accountHost = disclosureToggle.closest(".frame-account-menu");
        if (accountHost) {
          accountHost.classList.toggle("frame-popover-open", nextOpen);
        }
        if (nextOpen && disclosure.matches("[data-filter-menu]")) {
          resetFilterMenu(disclosure, true);
        }
      }
      return;
    }

    var modalOpenTrigger = event.target.closest("[data-open-modal]");
    if (modalOpenTrigger) {
      var modal = document.getElementById(modalOpenTrigger.getAttribute("data-open-modal"));
      if (modal && typeof modal.showModal === "function") {
        closeOpenDisclosures(null);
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

    if (
      !event.target.closest(".filter-bar-trigger-container") &&
      !event.target.closest(".user-menu")
    ) {
      closeOpenDisclosures(null);
    }
  });

  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape") {
      if (isConfirmModalOpen()) {
        return;
      }
      closeTaskPanel();
      closeOpenDisclosures(null);
      setSidebarOpen(false);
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
  // Security Policy no longer runs. Templates mark elements with data-*
  // attributes instead, and these listeners act on them.
  document.addEventListener("click", function (event) {
    var target = event.target.closest("[data-close-panel], [data-new-task], [data-theme-choice], [data-confirm]");
    if (!target) {
      return;
    }
    if (target.hasAttribute("data-confirm")) {
      if (!window.confirm(target.getAttribute("data-confirm"))) {
        event.preventDefault();
        event.stopImmediatePropagation();
      }
    } else if (target.hasAttribute("data-close-panel")) {
      closeTaskPanel();
    } else if (target.hasAttribute("data-new-task")) {
      openNewTaskPanel(target.getAttribute("data-due-date"));
    } else if (target.hasAttribute("data-theme-choice")) {
      vtodoSetTheme(target.getAttribute("data-theme-choice"));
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
    var elt = event.detail && event.detail.elt;
    if (!elt || !elt.closest) {
      return;
    }
    if (elt.closest("[data-opens-panel]")) {
      openTaskPanel();
    } else if (elt.closest("[data-closes-panel]")) {
      closeTaskPanel();
    } else if (elt.matches("form[data-reset-after]")) {
      elt.reset();
    }
  });

  document.addEventListener("htmx:configRequest", function (event) {
    var csrfToken = getCsrfToken();
    if (csrfToken) {
      event.detail.headers["X-CSRFToken"] = csrfToken;
    }

    var panel = document.getElementById("task-panel-content");
    if (panel && event.detail.elt && panel.contains(event.detail.elt)) {
      Object.assign(event.detail.headers, panelWorkspaceHeaders());
    }

    syncEditorValue(event, notesEditor, "task-notes-editor", "notes");
    syncEditorValue(event, commentEditor, "task-comment-editor", "body");
    flushTagInputFields(event);
  });

  // Clear filters and saved-view loads change the search; keep the form's copy in step.
  document.addEventListener("boardSearchSync", function (event) {
    var input = document.getElementById("board-filter-q");
    if (input) {
      input.value = event.detail.q;
    }
  });

  document.addEventListener("htmx:afterSettle", function (event) {
    initTagInputs(event.target);
    initAssigneePickers(event.target);

    if (event.target.id === "task-panel-content") {
      var panel = document.getElementById("task-panel");
      if (panel && panel.classList.contains("open")) {
        initTaskEditors();
      }
    }
  });

  document.addEventListener("click", function (event) {
    if (event.target.closest(".tag-input")) {
      return;
    }
    document.querySelectorAll(".tag-input-suggestions:not([hidden])").forEach(function (list) {
      list.hidden = true;
      list.innerHTML = "";
    });
  });

  document.addEventListener("htmx:afterRequest", function (event) {
    if (event.target.id === "task-comment-form" && event.detail.successful && commentEditor) {
      commentEditor.setValue("");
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

  // A task moved to another workspace from its panel: redraw the page's
  // tasks through the filter bar, the way a filter change does.
  document.body.addEventListener("vtodoTaskMoved", function () {
    var form = document.getElementById("board-filter-form");
    if (form && document.getElementById("task-list-content") && window.htmx) {
      window.htmx.ajax("POST", form.getAttribute("hx-post"), {
        source: form,
        target: "#task-list-content",
        swap: "innerHTML",
      });
    }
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
    closeOpenDisclosures(null);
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
    if (event.key === "Escape" && selecting() && !document.body.classList.contains("panel-open")) {
      endSelecting();
    }
  });

  document.body.addEventListener("vtodoSelectDone", endSelecting);

  document.body.addEventListener("htmx:afterSwap", function (event) {
    if (event.target.id === "task-list-content") {
      syncSelection();
    }
  });

  // --- the toolbar: Filter menu, chips and shortcuts (_filter_bar.html) -----
  // The Filter menu is a box over panes: the root lists fields, and each
  // field's pane lists checkboxes. Typing in the box shows every field and
  // value that matches, and offers to search titles for the text.
  function filterMenu() {
    return document.querySelector("#board-filter [data-filter-menu]");
  }

  function filterMenuText(el) {
    return (el.getAttribute("data-menu-text") || el.textContent || "").toLowerCase();
  }

  // Show `pane` ("" is the root) narrowed to `query`.
  function showFilterPane(menu, pane, query) {
    query = (query || "").trim();
    var needle = query.toLowerCase();
    menu.setAttribute("data-pane", pane);
    var searching = needle !== "";
    menu.classList.toggle("is-searching", searching);
    var anyMatch = false;
    menu.querySelectorAll("[data-menu-pane]").forEach(function (el) {
      var name = el.getAttribute("data-menu-pane");
      if (!searching) {
        el.hidden = name !== pane;
        el.querySelectorAll("[data-menu-open], [data-menu-option]").forEach(function (item) {
          item.hidden = false;
        });
        return;
      }
      var shown = 0;
      el.querySelectorAll("[data-menu-open], [data-menu-option]").forEach(function (item) {
        var match = filterMenuText(item).indexOf(needle) !== -1;
        item.hidden = !match;
        if (match) {
          shown += 1;
        }
      });
      // The root always shows, for its "Search titles for …" line.
      el.hidden = name !== "" && shown === 0;
      anyMatch = anyMatch || shown > 0;
    });
    var hit = menu.querySelector("[data-filter-search]");
    if (hit) {
      hit.hidden = !searching;
      menu.querySelector("[data-filter-search-text]").textContent = query;
    }
    menu.querySelectorAll("[data-menu-heading], [data-menu-browse]").forEach(function (el) {
      el.hidden = searching;
    });
    var nothing = menu.querySelector("[data-menu-nothing]");
    if (nothing) {
      nothing.hidden = !searching || anyMatch;
    }
  }

  function resetFilterMenu(menu, focus, pane) {
    var box = menu.querySelector("[data-filter-menu-q]");
    box.value = "";
    showFilterPane(menu, pane || "", "");
    if (focus) {
      var first = pane ? menu.querySelector('[data-menu-pane="' + pane + '"] input, [data-menu-pane="' + pane + '"] [data-menu-option]') : null;
      (first || box).focus({ preventScroll: true });
    }
  }

  // Open the Filter menu, at a field's pane if given ("search" puts the
  // current search in the box).
  function openFilterMenu(pane) {
    var menu = filterMenu();
    if (!menu) {
      return;
    }
    closeOpenDisclosures(menu);
    menu.classList.add("open");
    menu.previousElementSibling.setAttribute("aria-expanded", "true");
    if (pane === "search") {
      var q = document.getElementById("board-filter-q");
      resetFilterMenu(menu, true);
      var box = menu.querySelector("[data-filter-menu-q]");
      box.value = q ? q.value : "";
      box.select();
      showFilterPane(menu, "", box.value);
      return;
    }
    resetFilterMenu(menu, true, pane);
  }

  function searchTitles(text) {
    var form = document.getElementById("board-filter-form");
    var q = document.getElementById("board-filter-q");
    if (!form || !q || !window.htmx) {
      return;
    }
    q.value = text.trim();
    window.htmx.trigger(form, "change");
  }

  document.addEventListener("input", function (event) {
    if (event.target.matches && event.target.matches("[data-filter-menu-q]")) {
      var menu = event.target.closest("[data-filter-menu]");
      showFilterPane(menu, "", event.target.value);
    }
  });

  document.addEventListener("keydown", function (event) {
    var box = event.target.matches && event.target.matches("[data-filter-menu-q]") ? event.target : null;
    if (box && event.key === "Enter") {
      event.preventDefault();
      if (box.value.trim()) {
        searchTitles(box.value);
        box.value = "";
      }
      return;
    }
    if (box && event.key === "ArrowDown") {
      var menu = box.closest("[data-filter-menu]");
      var next = Array.prototype.find.call(
        menu.querySelectorAll("[data-menu-open], [data-menu-option], [data-filter-search]"),
        function (item) { return item.offsetParent !== null; }
      );
      if (next) {
        event.preventDefault();
        (next.querySelector("input") || next).focus();
      }
      return;
    }
    // In a field's pane, Escape or Backspace goes back to the fields.
    var inMenu = event.target.closest && event.target.closest("[data-filter-menu]");
    if (inMenu && inMenu.getAttribute("data-pane") && !box &&
        (event.key === "Escape" || event.key === "Backspace")) {
      event.preventDefault();
      event.stopPropagation();
      resetFilterMenu(inMenu, true);
      return;
    }
    // F or / opens Filter, V switches List and Board. Not while typing.
    if (event.metaKey || event.ctrlKey || event.altKey || event.defaultPrevented) {
      return;
    }
    var t = event.target;
    if (t.isContentEditable || (t.matches && t.matches("input, textarea, select")) ||
        document.body.classList.contains("panel-open") || document.querySelector("dialog[open]")) {
      return;
    }
    if (!document.getElementById("board-filter")) {
      return;
    }
    if (event.key === "f" || event.key === "F" || event.key === "/") {
      event.preventDefault();
      openFilterMenu("");
    } else if (event.key === "v" || event.key === "V") {
      var other = document.querySelector("#board-filter .view-tabs a:not(.is-active)");
      if (other) {
        event.preventDefault();
        window.location.href = other.href;
      }
    }
  }, true);

  document.addEventListener("click", function (event) {
    if (!event.target.closest) {
      return;
    }
    var open = event.target.closest("[data-menu-open]");
    if (open) {
      resetFilterMenu(open.closest("[data-filter-menu]"), true, open.getAttribute("data-menu-open"));
      return;
    }
    var back = event.target.closest("[data-menu-back]");
    if (back) {
      resetFilterMenu(back.closest("[data-filter-menu]"), true);
      return;
    }
    var hit = event.target.closest("[data-filter-search]");
    if (hit) {
      var box = hit.closest("[data-filter-menu]").querySelector("[data-filter-menu-q]");
      searchTitles(box.value);
      box.value = "";
      return;
    }
    var chipOpen = event.target.closest("[data-filter-open]");
    if (chipOpen) {
      event.preventDefault();
      event.stopPropagation();
      openFilterMenu(chipOpen.getAttribute("data-filter-open"));
    }
  }, true);

  // × on a chip drops that filter: all of a field's values, or one tag.
  document.addEventListener("click", function (event) {
    var chip = event.target.closest && event.target.closest("[data-filter-drop]");
    if (!chip || !window.htmx) {
      return;
    }
    var field = chip.getAttribute("data-filter-drop");
    var form = document.getElementById("board-filter-form");
    if (field === "show_done") {
      var done = document.querySelector('input[type="checkbox"][name="show_done"]');
      if (done) {
        done.checked = true;
        window.htmx.trigger(done, "change");
      }
      return;
    }
    if (!form) {
      return;
    }
    if (field === "q") {
      document.getElementById("board-filter-q").value = "";
    } else {
      var value = chip.getAttribute("data-value");
      form.querySelectorAll('input[name="' + field + '"]').forEach(function (input) {
        if (value === null || input.value === value) {
          input.checked = false;
        }
      });
    }
    window.htmx.trigger(form, "change");
  });

  // The toolbar is redrawn after each change it makes: keep its open menu
  // open, at the same pane, with the same text and focus.
  document.addEventListener("htmx:oobBeforeSwap", function (event) {
    if (event.detail.target.id !== "board-filter") {
      return;
    }
    var open = event.detail.target.querySelector(".filter-bar-popover.open[data-popover]");
    if (!open) {
      return;
    }
    var keep = { name: open.getAttribute("data-popover") };
    if (open.matches("[data-filter-menu]")) {
      var box = open.querySelector("[data-filter-menu-q]");
      keep.pane = open.getAttribute("data-pane") || "";
      keep.query = box.value;
      var focused = document.activeElement;
      if (focused === box) {
        keep.focus = "box";
      } else if (focused && open.contains(focused) && focused.name) {
        keep.focus = { name: focused.name, value: focused.value };
      }
    }
    event.detail.keepPopover = keep;
  });
  document.addEventListener("htmx:oobAfterSwap", function (event) {
    var keep = event.detail.keepPopover;
    if (!keep) {
      return;
    }
    delete event.detail.keepPopover;
    var again = document.querySelector('#board-filter [data-popover="' + keep.name + '"]');
    if (!again) {
      return;
    }
    again.classList.add("open");
    if (again.previousElementSibling) {
      again.previousElementSibling.setAttribute("aria-expanded", "true");
    }
    if (keep.pane === undefined) {
      return;
    }
    var box = again.querySelector("[data-filter-menu-q]");
    box.value = keep.query || "";
    showFilterPane(again, keep.pane, box.value);
    if (keep.focus === "box") {
      box.focus({ preventScroll: true });
    } else if (keep.focus) {
      var same = Array.prototype.find.call(
        again.querySelectorAll('input[name="' + keep.focus.name + '"]'),
        function (input) { return input.value === keep.focus.value; }
      );
      if (same) {
        same.focus({ preventScroll: true });
      }
    }
  });

  window.openTaskPanel = openTaskPanel;
  // A custom field that asks for a reason (Waiting on): picking someone new
  // makes the reason box required, so the browser asks before the server
  // has to (apps/tasks/fields.py checks again).
  document.addEventListener("change", function (event) {
    var select = event.target;
    if (!select.matches || !select.matches("select[data-asks-reason]")) {
      return;
    }
    var reason = document.getElementById(select.getAttribute("data-asks-reason"));
    if (!reason) {
      return;
    }
    var changed = select.value !== "" && select.value !== select.getAttribute("data-initial");
    reason.required = changed;
    if (changed) {
      reason.focus();
    }
  });

  window.openNewTaskPanel = openNewTaskPanel;
  window.vtodoPanelWorkspaceHeaders = panelWorkspaceHeaders;
  window.closeTaskPanel = closeTaskPanel;
  window.vtodoSetTheme = vtodoSetTheme;
})();
