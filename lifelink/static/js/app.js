// Shared UI helpers for LifeLink: menu dropdowns, theme toggle, mobile nav, share modal.
(function () {
  // Restore dark theme preference if saved (visual preference only, never app data)
  const savedTheme = localStorage.getItem("lifelink-theme");
  if (savedTheme === "dark") {
    document.documentElement.setAttribute("data-theme", "dark");
  }

  document.addEventListener("DOMContentLoaded", function () {
    // Profile dropdown menu
    document.querySelectorAll(".profile-trigger").forEach(function (btn) {
      btn.addEventListener("click", function (e) {
        e.stopPropagation();
        const menu = btn.closest(".profile-menu");
        const isOpen = menu.classList.toggle("open");
        btn.setAttribute("aria-expanded", String(isOpen));
      });
    });

    document.addEventListener("click", function () {
      document.querySelectorAll(".profile-menu.open").forEach(function (m) {
        m.classList.remove("open");
        const trig = m.querySelector(".profile-trigger");
        if (trig) trig.setAttribute("aria-expanded", "false");
      });
    });

    // Mobile navbar toggle
    const navToggle = document.getElementById("nav-mobile-toggle");
    const navbar = document.querySelector(".navbar");
    if (navToggle && navbar) {
      navToggle.addEventListener("click", function () {
        const open = navbar.classList.toggle("nav-open");
        navToggle.setAttribute("aria-expanded", String(open));
      });
    }

    // Dark theme toggle
    document.querySelectorAll("[data-theme-toggle]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        const current = document.documentElement.getAttribute("data-theme");
        const next = current === "dark" ? "light" : "dark";
        if (next === "dark") {
          document.documentElement.setAttribute("data-theme", "dark");
        } else {
          document.documentElement.removeAttribute("data-theme");
        }
        localStorage.setItem("lifelink-theme", next);
      });
    });

    // Share-to-community modal wiring (delegated so polled feed cards work too)
    const modal = document.getElementById("share-modal");
    if (modal) {
      const idInput = document.getElementById("share-ann-id");
      const labelEl = document.getElementById("share-ann-label");
      const closeBtn = modal.querySelector("[data-close-modal]");

      document.addEventListener("click", function (e) {
        const trigger = e.target.closest("[data-share-ann-id]");
        if (!trigger) return;
        e.preventDefault();
        if (idInput) idInput.value = trigger.getAttribute("data-share-ann-id");
        if (labelEl) labelEl.textContent = trigger.getAttribute("data-share-label") || "";
        modal.classList.add("open");
        const input = modal.querySelector("input[name='body']");
        if (input) input.focus();
      });

      if (closeBtn) {
        closeBtn.addEventListener("click", function () {
          modal.classList.remove("open");
        });
      }
      modal.addEventListener("click", function (e) {
        if (e.target === modal) modal.classList.remove("open");
      });
    }
  });
})();
