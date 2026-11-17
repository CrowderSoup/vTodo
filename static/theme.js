// Light, Dark, or (no choice saved) whatever the device is set to, like
// vJournal. Runs before the page draws so it never flashes the wrong one.
(function () {
  var system = window.matchMedia("(prefers-color-scheme: dark)");
  function apply() {
    var choice = null;
    try { choice = localStorage.getItem("vtodo-theme"); } catch (e) {}
    var dark = choice === "dark" || (choice !== "light" && system.matches);
    document.documentElement.setAttribute("data-theme", dark ? "dark" : "light");
    var meta = document.querySelector('meta[name="theme-color"]');
    if (meta) { meta.setAttribute("content", dark ? "#11161D" : "#F2EDE6"); }
  }
  window.vtodoApplyTheme = apply;
  apply();
  system.addEventListener("change", apply);
})();
