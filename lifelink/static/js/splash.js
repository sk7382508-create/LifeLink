// Splash screen: ~2.5s auto-advance to /register, tap/click/key skips immediately.
(function () {
  const screen = document.querySelector("[data-splash-target]");
  if (!screen) return;
  const target = screen.getAttribute("data-splash-target") || "/register";
  const reduced = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  let navigated = false;

  function go() {
    if (navigated) return;
    navigated = true;
    window.location.href = target;
  }

  const timer = window.setTimeout(go, reduced ? 1400 : 2600);
  screen.addEventListener("click", function () {
    window.clearTimeout(timer);
    go();
  });
  document.addEventListener("keydown", function (e) {
    if (e.key === "Enter" || e.key === " " || e.key === "Escape") {
      window.clearTimeout(timer);
      go();
    }
  });
})();
