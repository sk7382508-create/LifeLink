// Live polling for Donor home: updates Requests for you, feed, and Active status tag.
(function () {
  const reqBox = document.getElementById("donor-requests-live");
  const feedBox = document.getElementById("donor-feed-live");
  const statusTag = document.getElementById("profile-status-tag");
  const statusReason = document.getElementById("profile-status-reason");
  const statusReady = document.getElementById("profile-status-ready");
  const interval = Number(document.body.getAttribute("data-poll-ms") || 4000);

  if (!reqBox && !feedBox) return;

  // Toggle "never donated" checkbox disables date input
  const neverBox = document.getElementById("profile-never-donated");
  const lastDate = document.getElementById("profile-last-donation");
  if (neverBox && lastDate) {
    function syncDate() {
      lastDate.disabled = neverBox.checked;
      if (neverBox.checked) lastDate.value = "";
    }
    neverBox.addEventListener("change", syncDate);
    syncDate();
  }

  async function poll() {
    if (document.hidden) return;
    try {
      const resp = await fetch("/api/donor/updates", { credentials: "same-origin" });
      if (!resp.ok) return;
      const data = await resp.json();
      if (reqBox && typeof data.requests_html === "string") {
        reqBox.innerHTML = data.requests_html;
      }
      if (feedBox && typeof data.feed_html === "string") {
        feedBox.innerHTML = data.feed_html;
      }
      if (data.status && statusTag) {
        statusTag.textContent = data.status.short_tag;
        statusTag.className =
          "chip " +
          (data.status.active
            ? "status-tag-active"
            : data.status.code === "pending_match"
            ? "status-tag-pending"
            : "status-tag-inactive");
      }
      if (data.status && statusReason) {
        statusReason.textContent = data.status.reason;
      }
      if (data.status && statusReady) {
        statusReady.textContent = data.status.ready_again_display;
      }
    } catch (_) {
      // Transient network hiccup — next poll will retry
    }
  }

  window.setInterval(poll, interval);
})();
