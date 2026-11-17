// Attachments: the browser PUTs files straight to the bucket with a signed URL
// from vTodo (apps/attachments/views.py), so bytes never go through vTodo.
//
//   1. POST {filename, content_type, size} to data-start-url → {file_id, upload_url, upload_headers}
//   2. PUT the file to upload_url with exactly those headers (Spaces checks type and length)
//   3. Task files: POST file_id to data-finish-url, swap in the returned section.
//      Comment files: send file_ids with the comment; the comment view finishes them.
//
// Everything is delegated from document, so it survives htmx swapping the panel.
(function () {
  "use strict";

  var MAX_BYTES = 25 * 1024 * 1024;

  function csrfToken() {
    var input = document.querySelector("input[name=csrfmiddlewaretoken]");
    if (input) return input.value;
    var match = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
    return match ? decodeURIComponent(match[1]) : "";
  }

  function fail(message) {
    var err = new Error(message);
    err.userMessage = message;
    throw err;
  }

  // X-Workspace-Id when the panel shows a task from another workspace
  // (opened from My work). See openTaskInPanel in app.js.
  function panelHeaders() {
    return window.vtodoPanelWorkspaceHeaders ? window.vtodoPanelWorkspaceHeaders() : {};
  }

  // Steps 1 and 2. Resolves to the vUpload file id.
  function uploadOne(startUrl, file) {
    if (file.size > MAX_BYTES) {
      return Promise.reject({ userMessage: file.name + " is over 25 MB." });
    }
    return fetch(startUrl, {
      method: "POST",
      credentials: "same-origin",
      headers: Object.assign({ "Content-Type": "application/json", "X-CSRFToken": csrfToken() }, panelHeaders()),
      body: JSON.stringify({ filename: file.name, content_type: file.type, size: file.size }),
    })
      .then(function (resp) {
        return resp.json().then(function (body) {
          if (!resp.ok) fail(file.name + ": " + (body.error || "couldn't start the upload."));
          return body;
        });
      })
      .then(function (upload) {
        return fetch(upload.upload_url, {
          method: upload.upload_method || "PUT",
          headers: upload.upload_headers,
          body: file,
          credentials: "omit",
          referrerPolicy: "no-referrer",
        }).then(function (resp) {
          if (!resp.ok) fail(file.name + ": the upload failed.");
          return upload.file_id;
        });
      });
  }

  function message(err) {
    return (err && err.userMessage) || "The upload failed. Check your connection and try again.";
  }

  // --- Task files -----------------------------------------------------------

  function section() {
    return document.getElementById("task-attachments");
  }

  function setProgress(text) {
    var el = section() && section().querySelector("[data-attachment-progress]");
    if (!el) return;
    el.hidden = !text;
    el.textContent = text || "";
  }

  function swapSection(html) {
    var current = section();
    if (!current) return;
    var tmp = document.createElement("div");
    tmp.innerHTML = html;
    var next = tmp.querySelector("#task-attachments");
    if (!next) return;
    current.replaceWith(next);
    if (window.htmx) window.htmx.process(next);
    // The response also carries the activity list (out of band); htmx
    // would swap it, but this fetch isn't htmx, so do it here.
    var activity = tmp.querySelector("#task-activity-section");
    var currentActivity = document.getElementById("task-activity-section");
    if (activity && currentActivity) {
      activity.removeAttribute("hx-swap-oob");
      currentActivity.replaceWith(activity);
    }
  }

  function showError(text) {
    var current = section();
    if (!current) return;
    var el = current.querySelector(".attachment-error");
    if (!el) {
      el = document.createElement("p");
      el.className = "attachment-error";
      el.setAttribute("role", "alert");
      current.prepend(el);
    }
    el.textContent = text;
  }

  function uploadTaskFiles(files) {
    var root = section();
    if (!root || !files.length) return;
    var startUrl = root.dataset.startUrl;
    var finishUrl = root.dataset.finishUrl;
    var list = Array.prototype.slice.call(files);
    var errors = [];
    var done = 0;

    function next() {
      if (!list.length) {
        setProgress("");
        if (errors.length) showError(errors.join(" "));
        return;
      }
      var file = list.shift();
      setProgress("Uploading " + file.name + "… (" + (done + 1) + " of " + (done + list.length + 1) + ")");
      uploadOne(startUrl, file)
        .then(function (fileId) {
          var form = new FormData();
          form.append("file_id", fileId);
          return fetch(finishUrl, {
            method: "POST",
            credentials: "same-origin",
            headers: Object.assign({ "X-CSRFToken": csrfToken(), "HX-Request": "true" }, panelHeaders()),
            body: form,
          }).then(function (resp) {
            return resp.text().then(function (html) {
              if (!resp.ok) fail(file.name + ": couldn't attach it.");
              swapSection(html);
            });
          });
        })
        .catch(function (err) {
          errors.push(message(err));
        })
        .then(function () {
          done += 1;
          next();
        });
    }
    next();
  }

  document.addEventListener("change", function (event) {
    var input = event.target;
    if (input.matches && input.matches("[data-attachment-input]")) {
      uploadTaskFiles(input.files);
      input.value = "";
    }
  });

  document.addEventListener("dragover", function (event) {
    var drop = event.target.closest && event.target.closest("[data-attachment-drop]");
    if (!drop) return;
    event.preventDefault();
    drop.classList.add("attachment-drop--over");
  });

  document.addEventListener("dragleave", function (event) {
    var drop = event.target.closest && event.target.closest("[data-attachment-drop]");
    if (drop) drop.classList.remove("attachment-drop--over");
  });

  document.addEventListener("drop", function (event) {
    var drop = event.target.closest && event.target.closest("[data-attachment-drop]");
    if (!drop) return;
    event.preventDefault();
    drop.classList.remove("attachment-drop--over");
    uploadTaskFiles(event.dataTransfer.files);
  });

  document.addEventListener("keydown", function (event) {
    var drop = event.target.closest && event.target.closest("[data-attachment-drop]");
    if (drop && (event.key === "Enter" || event.key === " ")) {
      event.preventDefault();
      drop.querySelector("[data-attachment-input]").click();
    }
  });

  // Paste a screenshot anywhere in the open task panel (but not into the
  // comment box, where pasting attaches to the comment instead).
  document.addEventListener("paste", function (event) {
    if (!section() || !event.clipboardData || !event.clipboardData.files.length) return;
    var panel = document.getElementById("task-panel-content");
    if (!panel || !panel.contains(event.target) && event.target !== document.body) return;
    var commentForm = event.target.closest && event.target.closest("#task-comment-form");
    if (commentForm) {
      addCommentFiles(commentForm, event.clipboardData.files);
    } else {
      uploadTaskFiles(pastedFiles(event.clipboardData.files));
    }
    event.preventDefault();
  });

  // Screenshots paste as "image.png"; give them a useful name.
  function pastedFiles(files) {
    return Array.prototype.map.call(files, function (file) {
      if (file.name && file.name !== "image.png") return file;
      var stamp = new Date().toISOString().slice(0, 19).replace(/[:T]/g, "-");
      return new File([file], "Pasted " + stamp + ".png", { type: file.type });
    });
  }

  // --- Comment files --------------------------------------------------------

  var pending = new WeakMap(); // comment form -> [File]

  function addCommentFiles(form, files) {
    var list = (pending.get(form) || []).concat(pastedFiles(files));
    pending.set(form, list);
    var names = form.querySelector("[data-comment-file-names]");
    if (names) {
      names.textContent = list.map(function (f) { return f.name; }).join(", ");
    }
  }

  document.addEventListener("change", function (event) {
    var input = event.target;
    if (input.matches && input.matches("[data-comment-file-input]")) {
      addCommentFiles(input.closest("form"), input.files);
      input.value = "";
    }
  });

  // htmx asks before sending the comment. Upload its files first, then send
  // the comment with their ids.
  document.addEventListener("htmx:confirm", function (event) {
    var form = event.detail.elt;
    if (!form || form.id !== "task-comment-form") return;
    var files = pending.get(form) || [];
    if (!files.length || form.dataset.fileIds !== undefined) return;
    event.preventDefault();
    var startUrl = form.querySelector("[data-comment-files]").dataset.startUrl;
    var names = form.querySelector("[data-comment-file-names]");
    if (names) names.textContent = "Uploading…";
    var ids = [];
    var chain = Promise.resolve();
    files.forEach(function (file) {
      chain = chain.then(function () {
        return uploadOne(startUrl, file).then(function (id) { ids.push(id); });
      });
    });
    chain
      .then(function () {
        form.dataset.fileIds = ids.join(",");
        event.detail.issueRequest(true);
      })
      .catch(function (err) {
        if (names) names.textContent = message(err);
      });
  });

  document.addEventListener("htmx:configRequest", function (event) {
    var form = event.detail.elt;
    if (!form || form.id !== "task-comment-form" || form.dataset.fileIds === undefined) return;
    var ids = form.dataset.fileIds ? form.dataset.fileIds.split(",") : [];
    event.detail.parameters.file_ids = ids;
  });

  document.addEventListener("htmx:afterRequest", function (event) {
    var form = event.detail.elt;
    if (!form || form.id !== "task-comment-form") return;
    delete form.dataset.fileIds;
    if (event.detail.successful) {
      pending.delete(form);
      var names = form.querySelector("[data-comment-file-names]");
      if (names) names.textContent = "";
    }
  });
})();
