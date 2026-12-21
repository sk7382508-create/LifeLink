// Short-polling community chat (every 4s, no WebSockets).
(function () {
  const listEl = document.getElementById("chat-messages");
  const formEl = document.getElementById("chat-form");
  if (!listEl) return;

  const room = listEl.getAttribute("data-room");
  let lastId = Number(listEl.getAttribute("data-last-id") || 0);
  const interval = Number(document.body.getAttribute("data-poll-ms") || 4000);

  function scrollToBottom() {
    listEl.scrollTop = listEl.scrollHeight;
  }
  scrollToBottom();

  async function pollMessages() {
    if (document.hidden || !room) return;
    try {
      const resp = await fetch(
        "/api/community/messages?room=" + encodeURIComponent(room) + "&after_id=" + lastId,
        { credentials: "same-origin" }
      );
      if (!resp.ok) return;
      const data = await resp.json();
      if (data.count > 0 && data.html) {
        const empty = listEl.querySelector("[data-empty-chat]");
        if (empty) empty.remove();
        listEl.insertAdjacentHTML("beforeend", data.html);
        lastId = data.last_id;
        scrollToBottom();
      }
    } catch (_) {}
  }

  if (formEl) {
    formEl.addEventListener("submit", async function (e) {
      e.preventDefault();
      const bodyInput = formEl.querySelector("input[name='body']");
      const shareSelect = formEl.querySelector("select[name='shared_announcement_id']");
      const hasBody = bodyInput && bodyInput.value.trim().length > 0;
      const hasShare = shareSelect && shareSelect.value !== "";
      if (!hasBody && !hasShare) return;

      const fd = new FormData(formEl);
      try {
        const resp = await fetch(formEl.action, {
          method: "POST",
          body: fd,
          headers: { "X-Requested-With": "fetch" },
          credentials: "same-origin",
        });
        if (resp.ok) {
          if (bodyInput) bodyInput.value = "";
          if (shareSelect) shareSelect.value = "";
          await pollMessages();
        }
      } catch (_) {
        formEl.submit();
      }
    });
  }

  window.setInterval(pollMessages, interval);
})();
