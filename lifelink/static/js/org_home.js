// Live donor search & request polling for Organization home.
(function () {
  const searchSelect = document.getElementById("search-blood-group");
  const showInactive = document.getElementById("show-inactive-toggle");
  const resultsBox = document.getElementById("donor-search-results");
  const reqBox = document.getElementById("org-requests-live");
  const draftGroup = document.getElementById("draft-blood-group");
  const interval = Number(document.body.getAttribute("data-poll-ms") || 4000);

  if (!resultsBox && !reqBox) return;

  let timer = null;

  async function refreshDonors() {
    if (!searchSelect || !resultsBox) return;
    const bg = searchSelect.value;
    const inc = showInactive && showInactive.checked ? "1" : "0";
    try {
      const resp = await fetch(
        "/api/org/donors?blood_group=" + encodeURIComponent(bg) + "&show_inactive=" + inc,
        { credentials: "same-origin" }
      );
      if (!resp.ok) return;
      const data = await resp.json();
      if (typeof data.html === "string") {
        resultsBox.innerHTML = data.html;
      }
    } catch (_) {}
  }

  async function refreshRequests() {
    if (!reqBox) return;
    try {
      const resp = await fetch("/api/org/updates", { credentials: "same-origin" });
      if (!resp.ok) return;
      const data = await resp.json();
      if (typeof data.requests_html === "string") {
        reqBox.innerHTML = data.requests_html;
      }
    } catch (_) {}
  }

  function debouncedSearch() {
    window.clearTimeout(timer);
    timer = window.setTimeout(refreshDonors, 120);
  }

  if (searchSelect) searchSelect.addEventListener("change", debouncedSearch);
  if (showInactive) showInactive.addEventListener("change", refreshDonors);

  // As the org drafts an announcement, keep donor search synced to that blood group
  if (draftGroup && searchSelect) {
    draftGroup.addEventListener("change", function () {
      searchSelect.value = draftGroup.value;
      refreshDonors();
    });
  }

  window.setInterval(function () {
    if (document.hidden) return;
    refreshDonors();
    refreshRequests();
  }, interval);
})();
