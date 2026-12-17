/* Agent Harbor, MIT: notifications for an open, authorized Webtop page. */
(() => {
  if (document.getElementById("sandbox-notifications")) return;
  const base = new URL("api/desktop-notifications/", document.baseURI);
  const key = "agent-harbor.desktop-notifications";
  let source = null;
  let reconnect = null;
  let shown = 0;
  let attentionTimer = null;
  let downloadCard = null;
  const clientId = crypto.randomUUID();
  let windowFocused = document.hasFocus();
  function sendAttention(release = false) {
    if (!release && (!enabled() || !source || source.readyState !== EventSource.OPEN)) return;
    const active = document.visibilityState === "visible" && windowFocused;
    button.dataset.desktopAttention = String(active);
    fetch(new URL("attention", base), {
      method: "POST", credentials: "same-origin", keepalive: true,
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({client: clientId, active, release}),
    }).then(response => {
      button.dataset.attentionStatus = String(response.status);
      if (!response.ok) console.warn("Desktop attention request rejected", response.status);
    }).catch(error => {
      button.dataset.attentionStatus = "unavailable";
      console.warn("Desktop attention request unavailable", error.name);
    });
  }
  let receivedCount = 0;
  let displayedCount = 0;
  const seen = new Set();
  const button = document.createElement("button");
  button.id = "sandbox-notifications";
  button.className = "allow-native-input";
  button.type = "button";
  button.textContent = "🔔 Turn on desktop notifications";
  // Keep controls inside Selkies chrome, never above the remote application's UI.
  button.hidden = true;
  button.style.cssText = "position:static;width:100%;margin:8px 0;padding:7px 11px;border:1px solid #8b91a0;border-radius:8px;background:#20242c;color:#fff;font:13px sans-serif;cursor:pointer";
  ["pointerdown", "pointerup", "mousedown", "mouseup"].forEach(type => {
    button.addEventListener(type, event => event.stopPropagation());
  });
  const supported = window.isSecureContext && "Notification" in window;
  function enabled() {
    try { return localStorage.getItem(key) === "enabled"; } catch { return false; }
  }
  function remember(value) {
    try { localStorage.setItem(key, value); } catch { /* No persistence required. */ }
  }
  function stop(release = true) {
    clearTimeout(reconnect);
    clearInterval(attentionTimer);
    attentionTimer = null;
    if (release) sendAttention(true);
    reconnect = null;
    if (source) source.close();
    source = null;
  }
  function downloadFile(data) {
    if (data.app !== "Agent Harbor Download" || typeof data.body !== "string") return null;
    try {
      const parts = data.body.split("/").map(part => decodeURIComponent(part));
      if (parts.some(part => !part || part === "." || part === ".." || /[\/\\\x00-\x1f\x7f]/.test(part))) return null;
      return {
        name: parts.at(-1),
        url: new URL("../files/" + parts.map(encodeURIComponent).join("/"), base),
      };
    } catch {
      return null;
    }
  }
  function showDownload(file) {
    if (downloadCard) downloadCard.remove();
    const card = document.createElement("div");
    card.className = "allow-native-input";
    card.setAttribute("role", "group");
    card.setAttribute("aria-label", "File ready to download");
    card.style.cssText = "position:fixed;top:12px;left:50%;transform:translateX(-50%);z-index:10000;display:flex;align-items:center;gap:12px;max-width:calc(100vw - 48px);padding:9px 12px;border:1px solid #8b91a0;border-radius:8px;background:#20242c;color:#fff;font:14px sans-serif;box-shadow:0 4px 18px #0005";
    const name = document.createElement("span");
    name.textContent = file.name;
    name.style.cssText = "overflow:hidden;white-space:nowrap;text-overflow:ellipsis";
    const link = document.createElement("a");
    link.href = file.url.href;
    link.textContent = "Download to this computer";
    link.style.cssText = "color:#9fe7d2;white-space:nowrap;text-decoration:underline";
    const close = document.createElement("button");
    close.type = "button";
    close.textContent = "×";
    close.setAttribute("aria-label", "Dismiss download notice");
    close.style.cssText = "border:0;background:none;color:inherit;cursor:pointer;font-size:18px";
    function dismiss() {
      card.remove();
      if (downloadCard === card) downloadCard = null;
    }
    for (const type of ["pointerdown", "pointerup", "mousedown", "mouseup"]) {
      card.addEventListener(type, event => event.stopPropagation());
    }
    link.addEventListener("click", () => setTimeout(dismiss, 0));
    close.addEventListener("click", dismiss);
    card.append(name, link, close);
    document.body.appendChild(card);
    downloadCard = card;
  }
  function start() {
    stop(false);
    if (!supported || Notification.permission !== "granted" || !enabled()) return;
    button.textContent = "🔔 Connecting notifications…";
    attentionTimer = setInterval(sendAttention, 20000);
    const eventsUrl = new URL("events", base);
    eventsUrl.searchParams.set("client", clientId);
    source = new EventSource(eventsUrl, {withCredentials: true});
    source.addEventListener("health", event => {
      const health = JSON.parse(event.data);
      sendAttention();
      button.textContent = health.listener ? "🔔 Desktop notifications on" : "🔔 Waiting for notification service…";
      button.title = "Click to turn off. App notifications arrive only while this page stays connected.";
    });
    source.addEventListener("notification", event => {
      if (Notification.permission !== "granted" || !enabled()) return;
      let data;
      try { data = JSON.parse(event.data); } catch { return; }
      if (seen.has(data.id)) return;
      seen.add(data.id);
      if (seen.size > 200) seen.delete(seen.values().next().value);
      // Bound a burst independently of the server and let equivalent notices replace.
      const now = Date.now();
      if (now - shown < 500) return;
      shown = now;
      const file = downloadFile(data);
      if (data.app === "Agent Harbor Download" && !file) return;
      if (file) showDownload(file);
      const notice = new Notification(file ? "File ready to download" : `${data.app}: ${data.summary}`, {
        body: file ? file.name : data.body,
        tag: file ? `sandbox:download:${data.body}` : `sandbox:${data.app}:${data.summary}`,
      });
      receivedCount += 1;
      button.dataset.received = String(receivedCount);
      button.dataset.lastVisibility = document.visibilityState;
      notice.onshow = () => {
        displayedCount += 1;
        button.dataset.displayed = String(displayedCount);
      };
      notice.onclick = () => { window.focus(); notice.close(); };
    });
    source.onerror = () => {
      button.textContent = "🔔 Reconnecting notifications…";
      if (source && source.readyState === EventSource.CLOSED) {
        reconnect = setTimeout(start, 5000);
      }
    };
  }
  button.addEventListener("click", async event => {
    event.stopPropagation();
    if (!supported) {
      button.textContent = "Notifications need HTTPS and a supported browser";
      return;
    }
    if (enabled() && Notification.permission === "granted") {
      remember("disabled"); stop();
      button.textContent = "🔕 Desktop notifications off";
      return;
    }
    try {
      const status = await fetch(new URL("status", base), {credentials:"same-origin", cache:"no-store"});
      if (!status.ok) {
        button.textContent = [401, 403].includes(status.status)
          ? "This session has no desktop notification permission" : "Notification service not ready";
        return;
      }
    } catch {
      button.textContent = "Notification service not connected";
      return;
    }
    const permission = Notification.permission === "default"
      ? await Notification.requestPermission() : Notification.permission;
    if (permission !== "granted") {
      button.textContent = "Allow notifications in the browser's site settings";
      return;
    }
    remember("enabled"); start();
  });
  function mount() {
    function dock() {
      const host = document.querySelector("#dashboard-root .sidebar-footer");
      if (host && button.parentElement !== host) host.prepend(button);
      button.hidden = !host;
    }
    // The React dashboard mounts asynchronously and can replace its layout.
    const observer = new MutationObserver(dock);
    observer.observe(document.body, {childList:true, subtree:true});
    dock();
    if (!supported) button.title = "Use a browser that supports notifications and open the desktop over HTTPS.";
    else if (enabled()) start();
  }
  window.addEventListener("pagehide", () => stop());
  window.addEventListener("blur", () => { windowFocused = false; button.dataset.attentionEvent = "blur"; sendAttention(); });
  window.addEventListener("focus", () => { windowFocused = true; button.dataset.attentionEvent = "focus"; sendAttention(); });
  document.addEventListener("visibilitychange", () => sendAttention());
  window.addEventListener("pageshow", () => { if (enabled()) start(); });
  window.addEventListener("storage", event => {
    if (event.key === key) enabled() ? start() : stop();
  });
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", mount, {once:true});
  else mount();
})();
