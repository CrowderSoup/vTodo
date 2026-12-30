// Light, Dark, or Auto: whatever the device is set to, like vJournal. The theme
// switch (theme_switch in app/views/frame.blood) sets data-theme-choice on <html>
// and saves it; this turns the choice into data-theme, which the styles follow.
// It runs before the page draws, so that never flashes the wrong one.
(function () {
  var root = document.documentElement;
  var system = window.matchMedia("(prefers-color-scheme: dark)");

  function apply() {
    var choice = root.getAttribute("data-theme-choice");
    var dark = choice === "dark" || (choice !== "light" && system.matches);
    root.setAttribute("data-theme", dark ? "dark" : "light");
    var meta = document.querySelector('meta[name="theme-color"]');
    if (meta) { meta.setAttribute("content", dark ? "#11161D" : "#F2EDE6"); }
    document.querySelectorAll('[data-bw-name="data-theme-choice"]').forEach(function (button) {
      button.setAttribute("aria-pressed", String(button.getAttribute("data-bw-value") === choice));
    });
  }

  var saved = null;
  // vtodo-theme: where the choice was saved before blood-web's switch.
  try { saved = localStorage.getItem("bw:data-theme-choice") || localStorage.getItem("vtodo-theme"); } catch (e) {}
  root.setAttribute("data-theme-choice", saved || "system");
  apply();
  new MutationObserver(apply).observe(root, { attributeFilter: ["data-theme-choice"] });
  system.addEventListener("change", apply);
  // The switch is drawn later than this runs, and again on each page that a click in the sidebar brings.
  document.addEventListener("DOMContentLoaded", apply);
  document.addEventListener("htmx:afterSettle", apply);
})();
