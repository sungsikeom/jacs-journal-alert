const RECEIVER = "http://127.0.0.1:47821";
const SCIENCE_RECEIVER = "http://127.0.0.1:47822";
const PUBLISHER_RECEIVER = "http://127.0.0.1:47823";
const COLLECTOR_ALARM_PREFIX = "collector-tab:";
const COLLECTOR_TIMEOUT_MINUTES = 10;
const RSC_COLLECTOR_TIMEOUT_MINUTES = 4;

// Track automated tabs across publisher pagination and service-worker suspension.
// The publisher can drop the #...-auto fragment after the first page.
const collectorKey = tabId => `collector-tab-state:${tabId}`;

function collectorAlarmName(tabId) {
  return `${COLLECTOR_ALARM_PREFIX}${tabId}`;
}

function parseCollectorUrl(value) {
  try { return new URL(value); } catch { return null; }
}

function hasAutoMarker(url) {
  return /#(?:(?:jacs|science|publisher)-auto|rsc-audit)$/.test(url?.hash || "");
}

async function armCollectorCleanup(sender) {
  const tabId = sender?.tab?.id;
  const url = parseCollectorUrl(sender?.url || sender?.tab?.url);
  if (!Number.isInteger(tabId) || !url) return;
  const key = collectorKey(tabId);
  const previous = (await chrome.storage.session.get(key))[key];
  if (!hasAutoMarker(url) && previous?.origin !== url.origin) return;
  const rscAudit = url.hash === "#rsc-audit" || previous?.rscAudit === true;
  await chrome.storage.session.set({ [key]: { origin: url.origin, pathname: url.pathname, rscAudit } });
  await chrome.alarms.create(collectorAlarmName(tabId), {
    delayInMinutes: rscAudit ? RSC_COLLECTOR_TIMEOUT_MINUTES : COLLECTOR_TIMEOUT_MINUTES,
  });
}

async function closeTrackedTab(tabId, expectedUrl = null) {
  const key = collectorKey(tabId);
  const state = (await chrome.storage.session.get(key))[key];
  if (!state) return;
  await chrome.alarms.clear(collectorAlarmName(tabId));
  try {
    const tab = await chrome.tabs.get(tabId);
    const current = parseCollectorUrl(tab.url);
    // Do not close a tab the user has navigated elsewhere.
    if (current && current.origin === state.origin &&
        (expectedUrl ? current.href === expectedUrl.href : current.pathname === state.pathname)) {
      await chrome.tabs.remove(tabId);
    }
  } catch {
    // The tab may already have been closed.
  } finally {
    await chrome.storage.session.remove(key);
  }
}

function closeCollectorTab(sender) {
  const tabId = sender?.tab?.id;
  const url = parseCollectorUrl(sender?.url || sender?.tab?.url);
  if (!Number.isInteger(tabId) || !url) return;
  setTimeout(() => {
    closeTrackedTab(tabId, url).catch(console.warn);
  }, 750);
}

chrome.alarms.onAlarm.addListener((alarm) => {
  if (!alarm.name.startsWith(COLLECTOR_ALARM_PREFIX)) return;
  const tabId = Number(alarm.name.slice(COLLECTOR_ALARM_PREFIX.length));
  if (!Number.isInteger(tabId)) return;
  closeTrackedTab(tabId).catch(console.warn);
});

chrome.tabs.onRemoved.addListener((tabId) => {
  chrome.alarms.clear(collectorAlarmName(tabId));
  chrome.storage.session.remove(collectorKey(tabId)).catch(console.warn);
});

chrome.tabs.onUpdated.addListener((tabId, changeInfo, tab) => {
  const url = parseCollectorUrl(changeInfo.url || tab?.url);
  if (!hasAutoMarker(url)) return;
  armCollectorCleanup({ tab, url: url.href }).catch(console.warn);
});
chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (message?.type === "baseline") {
    armCollectorCleanup(sender).catch(console.warn)
      .then(() => fetch(`${RECEIVER}/baseline`))
      .then((response) => {
        if (!response.ok) throw new Error(`Local receiver returned HTTP ${response.status}`);
        return response.json();
      })
      .then((payload) => sendResponse({ ok: true, payload }))
      .catch((error) => sendResponse({ ok: false, error: error.message }));
    return true;
  }

  if (message?.type === "complete") {
    fetch(`${RECEIVER}/complete`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(message.payload),
    })
      .then((response) => response.json().then((payload) => ({ response, payload })))
      .then(({ response, payload }) => {
        if (!response.ok) throw new Error(payload.error || `Local receiver returned HTTP ${response.status}`);
        sendResponse({ ok: true, payload });
        closeCollectorTab(sender);
      })
      .catch((error) => sendResponse({ ok: false, error: error.message }));
    return true;
  }

  if (message?.type === "progress") {
    armCollectorCleanup(sender).catch(console.warn);
    fetch(`${RECEIVER}/heartbeat`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(message.payload || {}),
    })
      .then((response) => {
        if (!response.ok) throw new Error(`Local receiver returned HTTP ${response.status}`);
        return response.json();
      })
      .then((payload) => sendResponse({ ok: true, payload }))
      .catch((error) => sendResponse({ ok: false, error: error.message }));
    return true;
  }

  if (message?.type === "jacs-error") {
    fetch(`${RECEIVER}/error`,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(message.payload)})
      .then(async r=>{if(!r.ok)throw Error("JACS error endpoint HTTP "+r.status);sendResponse({ok:true,payload:await r.json()});})
      .catch(e=>sendResponse({ok:false,error:e.message}));
    return true;
  }
  if (message?.type === "cancel") {
    fetch(`${RECEIVER}/cancel`, { method: "POST" })
      .then((response) => {
        if (!response.ok) throw new Error(`Local receiver returned HTTP ${response.status}`);
        return response.json();
      })
      .then((payload) => {
        sendResponse({ ok: true, payload });
        closeCollectorTab(sender);
      })
      .catch((error) => sendResponse({ ok: false, error: error.message }));
    return true;
  }

  if (message?.type === "science-baseline") {
    armCollectorCleanup(sender).catch(console.warn)
      .then(() => fetch(`${SCIENCE_RECEIVER}/baseline`))
      .then((response) => {
        if (!response.ok) throw new Error(`Local receiver returned HTTP ${response.status}`);
        return response.json();
      })
      .then((payload) => sendResponse({ ok: true, payload }))
      .catch((error) => sendResponse({ ok: false, error: error.message }));
    return true;
  }

  if (message?.type === "science-progress") {
    armCollectorCleanup(sender).catch(console.warn);
    fetch(`${SCIENCE_RECEIVER}/heartbeat`,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(message.payload)})
      .then(r=>{if(!r.ok)throw Error("Science heartbeat HTTP "+r.status);return r.json();})
      .then(payload=>sendResponse({ok:true,payload})).catch(e=>sendResponse({ok:false,error:e.message}));
    return true;
  }
  if (message?.type === "science-complete") {
    fetch(`${SCIENCE_RECEIVER}/complete`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(message.payload),
    })
      .then((response) => response.json().then((payload) => ({ response, payload })))
      .then(({ response, payload }) => {
        if (!response.ok) throw new Error(payload.error || `Local receiver returned HTTP ${response.status}`);
        sendResponse({ ok: true, payload });
        closeCollectorTab(sender);
      })
      .catch((error) => sendResponse({ ok: false, error: error.message }));
    return true;
  }

  if (message?.type === "rsc-detail") {
    const url = parseCollectorUrl(sender?.url || sender?.tab?.url);
    if (url?.origin !== "https://pubs.rsc.org" || url.hash !== "#rsc-detail" || !url.pathname.startsWith("/sc/article/")) {
      sendResponse({ok:false,error:"Invalid detail sender"}); return false;
    }
    fetch(`${PUBLISHER_RECEIVER}/rsc-detail`,{
      method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(message.payload)
    }).then(async r=>{const payload=await r.json();if(!r.ok)throw Error(payload.error||"HTTP "+r.status);sendResponse({ok:true,payload});})
      .catch(e=>sendResponse({ok:false,error:e.message}));
    return true;
  }
  if (message?.type === "rsc-audit") {
    const url = parseCollectorUrl(sender?.url || sender?.tab?.url);
    if (url?.origin !== "https://pubs.rsc.org" || url.hash !== "#rsc-audit" ||
        !["active", "status", "batch", "error"].includes(message.action)) {
      sendResponse({ ok: false, error: "Invalid RSC audit sender" });
      return false;
    }

    if (message.action === "active" || message.action === "status") {
      armCollectorCleanup(sender).catch(console.warn);
      if (message.action === "active") url.hash = "";
      const endpoint = message.action === "active"
        ? "/rsc-audit/active?url=" + encodeURIComponent(url.href)
        : "/rsc-audit/status";
      fetch(PUBLISHER_RECEIVER + endpoint)
        .then(async response => {
          const payload = await response.json();
          if (!response.ok) throw Error(payload.error || "RSC audit receiver unavailable");
          sendResponse({ ok: true, payload });
          if (payload.active !== true) closeCollectorTab(sender);
        })
        .catch(error => {
          closeCollectorTab(sender);
          sendResponse({ ok: false, payload: { active: false }, error: error.message });
        });
      return true;
    }

    armCollectorCleanup(sender).catch(console.warn);
    fetch(PUBLISHER_RECEIVER + "/rsc-audit/" + message.action, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(message.payload),
    })
      .then(async response => {
        const payload = await response.json();
        if (!response.ok) throw Error(payload.error || "HTTP " + response.status);
        sendResponse({ ok: true, payload });
        if (payload.done) closeCollectorTab(sender);
      })
      .catch(error => {
        closeCollectorTab(sender);
        sendResponse({ ok: false, error: error.message });
      });
    return true;
  }
  if (message?.type === "publisher-baseline") {
    armCollectorCleanup(sender).catch(console.warn)
      .then(() => fetch(`${PUBLISHER_RECEIVER}/baseline${message.reset ? "?reset=1" : ""}`))
      .then((response) => {
        if (!response.ok) throw new Error(`Local receiver returned HTTP ${response.status}`);
        return response.json();
      })
      .then((payload) => sendResponse({ ok: true, payload }))
      .catch((error) => sendResponse({ ok: false, error: error.message }));
    return true;
  }

  if (message?.type === "publisher-complete") {
    fetch(`${PUBLISHER_RECEIVER}/complete`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(message.payload),
    })
      .then((response) => response.json().then((payload) => ({ response, payload })))
      .then(({ response, payload }) => {
        if (!response.ok) throw new Error(payload.error || `Local receiver returned HTTP ${response.status}`);
        sendResponse({ ok: true, payload });
        closeCollectorTab(sender);
      })
      .catch((error) => sendResponse({ ok: false, error: error.message }));
    return true;
  }

  if (message?.type === "publisher-batch") {
    armCollectorCleanup(sender).catch(console.warn);
    fetch(`${PUBLISHER_RECEIVER}/batch`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(message.payload),
    })
      .then((response) => response.json().then((payload) => ({ response, payload })))
      .then(({ response, payload }) => {
        if (!response.ok) throw new Error(payload.error || `Local receiver returned HTTP ${response.status}`);
        sendResponse({ ok: true, payload });
      })
      .catch((error) => sendResponse({ ok: false, error: error.message }));
    return true;
  }
});
