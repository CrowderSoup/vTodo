// Small generic browser code for the pages: what the task panel can't do in Blood, and the few page details that
// HTML alone can't do (opening the panel, dialogs, remembered folds and change-to-submit controls).
(function () {
  "use strict";

  // <markdown-editor min-height="180px"> puts vJournal's Markdown editor on the textarea in it. The editor writes every
  // change back to the textarea, which is what the form sends. Until the editor is there, or if it can't load, the
  // textarea works. It's big, so it loads the first time that it's needed, from <meta name="vsuite-editor">.
  var editorScript = null;

  function loadEditor() {
    editorScript = editorScript || new Promise(function (resolve, reject) {
      var script = document.createElement("script");
      script.src = document.querySelector('meta[name="vsuite-editor"]').content;
      script.onload = function () { resolve(window.vsuiteEditor); };
      script.onerror = function () { editorScript = null; reject(new Error("The editor didn't load.")); };
      document.head.appendChild(script);
    });
    return editorScript;
  }

  customElements.define("markdown-editor", class extends HTMLElement {
    connectedCallback() {
      loadEditor().then((editor) => {
        if (this.isConnected && !this.editor) {
          this.editor = editor.mount(this.querySelector("textarea"), { minHeight: this.getAttribute("min-height") });
        }
      }, function () { /* The textarea still works. */ });
    }

    disconnectedCallback() {
      if (this.editor) {
        this.editor.destroy();
        this.editor = null;
      }
    }
  });

  // <file-upload start="/tasks/1/attachments/start/" workspace="2"> sends files straight to the bucket, so their bytes
  // never go through vTodo: `start` answers with a signed address, and the file is PUT there. They come from the file
  // input in it, or are dropped or pasted on it, and go one by one. For each it tells {name} when it starts, and then
  // {name, file_id} or {name, error}.
  var MAX_BYTES = 25 * 1024 * 1024;

  async function upload(file, start, workspace) {
    if (file.size > MAX_BYTES) {
      return { error: file.name + " is over 25 MB." };
    }
    try {
      var headers = { "Content-Type": "application/json" };
      if (workspace) {
        headers["X-Workspace-Id"] = workspace;
      }
      var asked = await fetch(start, {
        method: "POST",
        headers: headers,
        body: JSON.stringify({ filename: file.name, content_type: file.type, size: file.size }),
      });
      var place = await asked.json();
      if (!asked.ok) {
        return { error: file.name + ": " + (place.error || "couldn't start the upload.") };
      }
      // Exactly these headers: the bucket checks the type and the length.
      var sent = await fetch(place.upload_url, {
        method: place.upload_method || "PUT",
        headers: place.upload_headers,
        body: file,
        credentials: "omit",
        referrerPolicy: "no-referrer",
      });
      return sent.ok ? { file_id: place.file_id } : { error: file.name + ": the upload failed." };
    } catch (_) {
      return { error: file.name + ": the upload failed. Check your connection and try again." };
    }
  }

  // A screenshot pastes as "image.png"; this gives it a useful name.
  function pasted(file) {
    if (file.name && file.name !== "image.png") {
      return file;
    }
    var now = new Date().toISOString().slice(0, 19).replace(/[:T]/g, "-");
    return new File([file], "Pasted " + now + ".png", { type: file.type });
  }

  customElements.define("file-upload", class extends HTMLElement {
    constructor() {
      super();
      this.queue = Promise.resolve();
      // The input's own `change` says nothing that the island can use.
      this.addEventListener("change", (event) => {
        if (event.target !== this) {
          event.stopPropagation();
          this.add(event.target.files);
          event.target.value = "";
        }
      }, true);
      this.addEventListener("dragover", (event) => {
        event.preventDefault();
        this.classList.add("is-over");
      });
      this.addEventListener("dragleave", () => this.classList.remove("is-over"));
      this.addEventListener("drop", (event) => {
        event.preventDefault();
        this.classList.remove("is-over");
        this.add(event.dataTransfer.files);
      });
      // Its label takes the focus, since the input is hidden.
      this.addEventListener("keydown", (event) => {
        if (event.target.tagName === "LABEL" && (event.key === "Enter" || event.key === " ")) {
          event.preventDefault();
          event.target.click();
        }
      });
    }

    add(files) {
      var start = this.getAttribute("start");
      var workspace = this.getAttribute("workspace");
      Array.from(files).forEach((file) => {
        this.queue = this.queue.then(async () => {
          this.tell({ name: file.name });
          this.tell(Object.assign({ name: file.name }, await upload(file, start, workspace)));
        });
      });
    }

    tell(what) {
      this.value = JSON.stringify(what);
      this.dispatchEvent(new Event("change", { bubbles: true }));
    }
  });

  // A file that is pasted anywhere in the panel is the task's, and in the comment it is the comment's.
  document.addEventListener("paste", function (event) {
    var files = event.clipboardData ? event.clipboardData.files : [];
    var panel = document.querySelector(".task-panel.open");
    if (!files.length || !panel || (event.target !== document.body && !panel.contains(event.target))) {
      return;
    }
    var upload = (event.target.closest("form") || panel).querySelector("file-upload");
    if (upload) {
      event.preventDefault();
      upload.add(Array.from(files, pasted));
    }
  });

  // <drag-tasks> says that a [draggable][data-task-id] was dropped on a [data-drop] zone: a `change` event with
  // {"task":"12","target":"the zone's data-drop","before":"the card it landed before or empty","after":"or after"}
  // as its value. A card dropped over another card says which side of it.
  customElements.define("drag-tasks", class extends HTMLElement {
    constructor() {
      super();
      this.card = null;
      this.over = null;
      this.place = "";
    }
    connectedCallback() {
      document.addEventListener("dragstart", this);
      document.addEventListener("dragover", this);
      document.addEventListener("dragleave", this);
      document.addEventListener("drop", this);
      document.addEventListener("dragend", this);
    }
    disconnectedCallback() {
      document.removeEventListener("dragstart", this);
      document.removeEventListener("dragover", this);
      document.removeEventListener("dragleave", this);
      document.removeEventListener("drop", this);
      document.removeEventListener("dragend", this);
      this.clear();
      this.card = null;
    }
    handleEvent(event) {
      switch (event.type) {
        case "dragstart":
          this.dragstart(event);
          break;
        case "dragover":
          this.dragover(event);
          break;
        case "dragleave":
          this.dragleave(event);
          break;
        case "drop":
          this.drop(event);
          break;
        case "dragend":
          this.dragend(event);
          break;
      }
    }
    dragstart(event) {
      const card = event.target.closest?.("[draggable][data-task-id]");
      if (!card) { return; }
      this.card = card;
      event.dataTransfer.setData("text/plain", card.dataset.taskId);
      event.dataTransfer.effectAllowed = "move";
      setTimeout(() => card.classList.add("dragging"), 0);
    }
    dragover(event) {
      const zone = this.card && event.target.closest?.("[data-drop]");
      if (!zone) { return; }
      event.preventDefault();
      event.dataTransfer.dropEffect = "move";
      document.querySelectorAll("[data-drop].drag-over").forEach((other) => {
        if (other !== zone) { other.classList.remove("drag-over"); }
      });
      zone.classList.add("drag-over");
      const over = event.target.closest?.("[draggable][data-task-id]");
      let place = "";
      if (over && over !== this.card && zone.contains(over)) {
        const rect = over.getBoundingClientRect();
        place = event.clientY < rect.top + rect.height / 2 ? "before" : "after";
      } else {
        this.over = null;
      }
      if (place && (over !== this.over || place !== this.place)) {
        document.querySelectorAll(".drop-before, .drop-after").forEach((other) => {
          other.classList.remove("drop-before", "drop-after");
        });
        this.over = over;
        this.place = place;
        over.classList.add(place === "before" ? "drop-before" : "drop-after");
      } else if (!place) {
        document.querySelectorAll(".drop-before, .drop-after").forEach((other) => {
          other.classList.remove("drop-before", "drop-after");
        });
        this.place = "";
      }
    }
    dragleave(event) {
      const zone = event.target.closest?.("[data-drop]");
      if (zone && !zone.contains(event.relatedTarget)) {
        zone.classList.remove("drag-over");
        document.querySelectorAll(".drop-before, .drop-after").forEach((other) => {
          other.classList.remove("drop-before", "drop-after");
        });
        this.over = null;
        this.place = "";
      }
    }
    drop(event) {
      const zone = this.card && event.target.closest?.("[data-drop]");
      if (!zone) { return; }
      event.preventDefault();
      const task = this.card.dataset.taskId;
      const target = zone.getAttribute("data-drop") || "";
      const before = this.over && this.place === "before" ? this.over.dataset.taskId : "";
      const after = this.over && this.place === "after" ? this.over.dataset.taskId : "";
      this.clear();
      this.card = null;
      if (!task) { return; }
      this.value = JSON.stringify({ task, target, before, after });
      this.dispatchEvent(new Event("change", { bubbles: true }));
    }
    dragend() {
      this.clear();
      this.card = null;
    }
    clear() {
      if (this.card) { this.card.classList.remove("dragging"); }
      this.over = null;
      this.place = "";
      document.querySelectorAll("[data-drop].drag-over").forEach((zone) => {
        zone.classList.remove("drag-over");
      });
      document.querySelectorAll(".drop-before, .drop-after").forEach((other) => {
        other.classList.remove("drop-before", "drop-after");
      });
    }
  });

  // <page-changes count="1"> has the HTML or value of what else changed on the page as its value, and gives it to
  // the island with [data-page-changes] each time that the count changes.
  customElements.define("page-changes", class extends HTMLElement {
    static observedAttributes = ["count"];

    attributeChangedCallback(_, before) {
      if (before !== null) {
        // Once the island is done drawing, and so the value is there too.
        queueMicrotask(() => {
          var target = document.querySelector("[data-page-changes]");
          if (target) {
            target.value = this.value;
            target.dispatchEvent(new Event("change", { bubbles: true }));
          }
        });
      }
    }
  });

  // A click on [data-panel] opens that address in the task panel (packages/islands/panel). data-panel-workspace names
  // the workspace of a task that isn't in the one on the page: My work and the Calendar have them all. A link stays a
  // real link, so a ctrl/cmd/middle click still opens the task's project in a new tab.
  document.addEventListener("click", function (event) {
    var opener = event.target.closest && event.target.closest("[data-panel]");
    if (!opener || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) {
      return;
    }
    event.preventDefault();
    document.querySelectorAll(":popover-open").forEach(function (list) { list.hidePopover(); });
    var panel = document.getElementById("open-panel");
    if (!panel) {
      return;
    }
    panel.value = JSON.stringify({ url: opener.dataset.panel, workspace: opener.dataset.panelWorkspace || "" });
    panel.dispatchEvent(new Event("change", { bubbles: true }));
  });

  // Settings controls that save as soon as they change: the workspace picker, a member's role and a status color.
  document.addEventListener("change", function (event) {
    var target = event.target;
    if (target.matches && target.matches("select[data-submit-on-change], input[data-submit-on-change]") && target.form) {
      target.form.requestSubmit();
    }
  });

  // A group that remembers being folded, per browser, in localStorage as a JSON list of ids.
  function readCollapsed(group) {
    try {
      var list = JSON.parse(localStorage.getItem("vtodo-collapsed-" + group) || "[]");
      return Array.isArray(list) ? list : [];
    } catch (_) {
      return [];
    }
  }

  function writeCollapsed(group, ids) {
    try {
      localStorage.setItem("vtodo-collapsed-" + group, JSON.stringify(ids));
    } catch (_) {
      // Private mode: it just won't be remembered.
    }
  }

  document.querySelectorAll("details[data-remember-id]").forEach(function (details) {
    var id = details.getAttribute("data-remember-id");
    var group = details.getAttribute("data-remember-group") || "groups";
    var collapsed = readCollapsed(group);
    if (collapsed.indexOf(id) !== -1 && !details.hasAttribute("data-remember-keep-open")) {
      details.open = false;
    }
    details.addEventListener("toggle", function () {
      var now = readCollapsed(group).filter(function (other) { return other !== id; });
      if (!details.open) {
        now.push(id);
      }
      writeCollapsed(group, now);
    });
  });

  document.querySelectorAll("details[data-focus-on-open]").forEach(function (details) {
    details.addEventListener("toggle", function () {
      if (!details.open) {
        return;
      }
      var input = details.querySelector('input[name="name"]');
      if (input) {
        input.focus();
      }
    });
  });

  // Search in the phone's bar opens the sidebar sheet (by its command) at the search box.
  document.addEventListener("click", function (event) {
    if (!event.target.closest || !event.target.closest("[data-sidebar-search-open]")) {
      return;
    }
    window.requestAnimationFrame(function () {
      var search = document.querySelector("[data-sidebar-search]");
      if (search) {
        search.focus({ preventScroll: true });
      }
    });
  });

  // For browsers without commandfor yet, such as Safari before 26.2: a button opens or closes its dialog.
  if (!("command" in HTMLButtonElement.prototype)) {
    document.addEventListener("click", function (event) {
      var button = event.target.closest("button[commandfor]");
      var dialog = button && document.getElementById(button.getAttribute("commandfor"));
      if (dialog && button.getAttribute("command") === "close") {
        dialog.close();
      } else if (dialog) {
        dialog.showModal();
      }
    });
  }

  // A dialog that closes when its backdrop is clicked (data-close-on-backdrop).
  document.addEventListener("click", function (event) {
    if (event.target.tagName === "DIALOG" && event.target.hasAttribute("data-close-on-backdrop")) {
      event.target.close();
    }
  });

  // A key clicks the button or link that names it in aria-keyshortcuts: F or / opens Filter, V goes from the List to
  // the Board and back. Not while typing, or while something lies above the page.
  document.addEventListener("keydown", function (event) {
    if (event.metaKey || event.ctrlKey || event.altKey || event.defaultPrevented || event.target.isContentEditable ||
        event.target.matches("input, textarea, select") ||
        document.querySelector("dialog:modal, :popover-open, .task-panel.open")) {
      return;
    }
    var shortcut = document.querySelector('[aria-keyshortcuts~="' + CSS.escape(event.key.toUpperCase()) + '"]');
    if (shortcut) {
      event.preventDefault();
      shortcut.click();
    }
  });
})();
