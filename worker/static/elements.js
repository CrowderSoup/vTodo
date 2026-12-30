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

  // <page-changes count="1"> has the HTML of what else changed on the page as its value, and gives it to htmx each time
  // that the count changes.
  customElements.define("page-changes", class extends HTMLElement {
    static observedAttributes = ["count"];

    attributeChangedCallback(_, before) {
      if (before !== null) {
        // Once the island is done drawing, and so the value is there too.
        queueMicrotask(() => window.htmx.swap(document.body, this.value, { swapStyle: "none" }));
      }
    }
  });
})();
