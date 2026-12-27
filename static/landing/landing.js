// The landing page: the working task card, and the theme button.
(function () {
  var demo = document.querySelector("[data-demo]");
  if (demo) {
    var task = demo.querySelector("[data-task]");
    var blockers = Array.from(demo.querySelectorAll("[data-blocker]"));
    var status = demo.querySelector("[data-status]");
    var note = demo.querySelector("[data-note]");

    demo.addEventListener("change", function () {
      var left = blockers.filter(function (b) { return !b.checked; }).length;
      demo.dataset.stage = task.checked && !left ? "done" : left ? "blocked" : "free";
      status.textContent = task.checked ? "Done" : "To Do";
      note.textContent =
        task.checked && left ? "Checked off, but Azure is still in there." :
        task.checked ? "Done. New task: Clean up. Assigned to you." :
        !left ? "Unblocked. Now go rescue Azure." :
        left === blockers.length ? "Go on, check them off." :
        left + (left === 1 ? " blocker" : " blockers") + " to go.";
    });
  }

  // Auto, Light, Dark: the same saved choice as in the app (static/theme.js).
  var button = document.querySelector("[data-theme-cycle]");
  if (button) {
    var order = ["system", "light", "dark"];
    var names = { system: "Auto", light: "Light", dark: "Dark" };
    var icons = { system: "#i-monitor", light: "#i-sun", dark: "#i-moon" };
    var choice = "system";
    try { choice = localStorage.getItem("vtodo-theme") || choice; } catch (e) {}
    if (!names[choice]) { choice = "system"; }
    var show = function () {
      button.querySelector("use").setAttribute("href", icons[choice]);
      button.setAttribute("aria-label", "Theme: " + names[choice]);
      button.title = "Theme: " + names[choice];
    };
    button.addEventListener("click", function () {
      choice = order[(order.indexOf(choice) + 1) % order.length];
      try { localStorage.setItem("vtodo-theme", choice); } catch (e) {}
      window.vtodoApplyTheme();
      show();
    });
    show();
    button.hidden = false;
  }
})();
