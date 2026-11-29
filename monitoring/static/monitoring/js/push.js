(function () {
  const button = document.querySelector("[data-push-button]");
  if (!button || !("serviceWorker" in navigator) || !("PushManager" in window)) return;

  function csrf() {
    const match = document.cookie.match(/(?:^|; )csrftoken=([^;]*)/);
    return match ? decodeURIComponent(match[1]) : "";
  }

  function decodeKey(value) {
    const padding = "=".repeat((4 - (value.length % 4)) % 4);
    const base64 = (value + padding).replace(/-/g, "+").replace(/_/g, "/");
    const raw = atob(base64);
    const bytes = new Uint8Array(raw.length);
    for (let index = 0; index < raw.length; index += 1) bytes[index] = raw.charCodeAt(index);
    return bytes;
  }

  button.addEventListener("click", async function () {
    button.disabled = true;
    try {
      const key = await fetch("/push/key/", { headers: { Accept: "application/json" } }).then(function (response) {
        return response.json();
      });
      if (!key.enabled) {
        button.textContent = "Email alerts only";
        return;
      }
      const permission = await Notification.requestPermission();
      if (permission !== "granted") {
        button.textContent = "Phone alerts blocked";
        return;
      }
      const registration = await navigator.serviceWorker.ready;
      const subscription = await registration.pushManager.subscribe({
        userVisibleOnly: true,
        applicationServerKey: decodeKey(key.publicKey),
      });
      const saved = await fetch("/push/subscribe/", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json", "X-CSRFToken": csrf() },
        body: JSON.stringify(subscription),
      });
      button.textContent = saved.ok ? "Phone alerts on" : "Could not save";
    } catch (error) {
      button.textContent = "Phone alerts failed";
    }
  });
})();
