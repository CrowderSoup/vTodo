// What the task panel (packages/islands/panel) can't do in Blood, as elements that it draws. They tell it what happened
// as an input does: with a value and a `change` event.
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

  // <page-changes count="1"> has the HTML or value of what else changed on the page as its value, and gives it to htmx
  // each time that the count changes. A page with [data-page-changes] takes the value there instead.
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
          } else {
            window.htmx.swap(document.body, this.value, { swapStyle: "none" });
          }
        });
      }
    }
  });

  // An island changes a checkbox's `checked` attribute when it changes what is picked. Keep the box itself
  // in step, even after someone has clicked it and the browser no longer follows the attribute.
  new MutationObserver((changes) => {
    changes.forEach((change) => {
      var box = change.target;
      if (box.type !== "checkbox") { return; }
      var want = box.hasAttribute("checked");
      if (box.checked !== want) { box.checked = want; }
    });
  }).observe(document.documentElement, { subtree: true, attributes: true, attributeFilter: ["checked"] });
})();
