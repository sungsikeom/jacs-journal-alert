// Launching via an extension page gives us the actual ID of the newly created
// tab even if the publisher content script never starts.
const rscStart = "https://pubs.rsc.org/sc/latest-articles#rsc-audit";

function collectionPage(url) {
  try {
    const target = new URL(url);
    if (target.protocol === "chrome-error:" && target.hostname === "chromewebdata") return true;
    return target.origin === "https://pubs.rsc.org" && (
      target.pathname === "/ExternalAuthentication/OIDCLoginCompleted" ||
      /^\/sc\/(latest-articles|advance-articles)\/?$/.test(target.pathname) ||
      target.pathname.startsWith("/sc/issue/") ||
      target.pathname.startsWith("/cdn-cgi/challenge-platform/")
    );
  } catch { return false; }
}

async function closeOwnedTab(owner, created) {
  if (!created) return "already-gone";
  const tab = await chrome.tabs.get(created.id).catch(() => null);
  if (!tab) return "already-gone";
  if (tab.windowId !== owner.windowId || tab.openerTabId !== owner.id) return "preserved";
  const current = tab.pendingUrl || tab.url;
  // The tab ID was returned by create() in this document. Browser network
  // errors can expose an empty URL. Other known destinations remain open.
  if (current && !collectionPage(current)) return "preserved";
  await chrome.tabs.remove(tab.id);
  const remaining = await chrome.tabs.get(created.id).catch(() => null);
  return remaining ? "unconfirmed" : "removed";
}

function watchOwnedRedirect(owner, created, endpoint) {
  const reloaded = new Set();
  let stopped = false;
  let checking = false;
  function eligible(tab) {
    if (!tab || tab.windowId !== owner.windowId || tab.openerTabId !== owner.id ||
        tab.status !== "complete" || tab.pendingUrl || !collectionPage(tab.url)) return false;
    const url = new URL(tab.url);
    return url.origin === "https://pubs.rsc.org" && url.pathname.startsWith("/sc/") && !url.hash;
  }
  async function check() {
    if (stopped || checking) return;
    checking = true;
    try {
      const tab = await chrome.tabs.get(created.id);
      if (!eligible(tab)) return;
      const response = await fetch(endpoint + "/expected", {cache:"no-store"});
      if (!response.ok || stopped) return;
      const {expected} = await response.json();
      if (tab.url !== expected) return;
      let answer;
      try {
        answer = await chrome.tabs.sendMessage(created.id, {type:"resume-owned-rsc-audit", expected}, {frameId:0});
      } catch { /* An earlier version of the declarative content script may be cached. */ }
      if (stopped) return;
      if (answer?.status === "resumed") {
        await fetch(endpoint + "/resumed", {method:"POST"});
        return;
      }
      if (answer?.status === "waiting" || reloaded.has(expected)) return;
      // An older installed script has no resume listener. Only once the
      // official page title and exact original URL return, reload that one
      // document with the original marker. Never navigate an authentication
      // endpoint, interstitial, challenge, or a tab the user has moved.
      const current = await chrome.tabs.get(created.id);
      if (!eligible(current) || current.url !== expected ||
          !/Chemical Science|latest articles|advance articles/i.test(current.title || "") ||
          /challenge|security|checking|verify|verification|sign in|just a moment|access denied/i.test(current.title || "")) return;
      reloaded.add(expected);
      await chrome.tabs.update(created.id, {url:expected + "#rsc-audit"});
      const marked = await chrome.tabs.get(created.id);
      if (stopped || marked.windowId !== owner.windowId || marked.openerTabId !== owner.id ||
          (marked.pendingUrl || marked.url) !== expected + "#rsc-audit") return;
      await chrome.tabs.reload(created.id);
      await fetch(endpoint + "/reloaded", {method:"POST"});
    } catch { /* A closing child or receiver needs no reconnect. */ }
    finally { checking = false; }
  }
  function updated(tabId) { if (tabId === created.id) void check(); }
  chrome.tabs.onUpdated.addListener(updated);
  const interval = setInterval(check, 3500);
  void check();
  return () => {
    stopped = true;
    clearInterval(interval);
    chrome.tabs.onUpdated.removeListener(updated);
  };
}

async function runRscWindow() {
  const owner = await chrome.tabs.getCurrent();
  if (!Number.isInteger(owner?.id)) return;
  const token = location.hash.slice(1);
  let created, endpoint, stopWatching;
  try {
    if (!/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i.test(token)) return;
    endpoint = "http://127.0.0.1:47823/rsc-audit/owner/" + token;
    const claim = await fetch(endpoint, {cache:"no-store", signal:AbortSignal.timeout(10000)});
    if (!claim.ok || (await claim.json()).active !== true) return;
    const lease = await fetch(endpoint + "/wait", {cache:"no-store"});
    if (!lease.ok) return;
    created = await chrome.tabs.create({
      windowId:owner.windowId, openerTabId:owner.id, url:rscStart, active:true,
    });
    stopWatching = watchOwnedRedirect(owner, created, endpoint);
    // The receiver closes this response on success, error, timeout or process exit.
    await lease.text();
  } catch (error) {
    console.warn("Chemical Science collection window:", error.message);
  } finally {
    stopWatching?.();
    try {
      const outcome = await closeOwnedTab(owner, created);
      if (endpoint && created) {
        const ownWindowTabs = await chrome.tabs.query({windowId:owner.windowId});
        const sole = ownWindowTabs.length === 1 && ownWindowTabs[0].id === owner.id;
        // An open response is cancelled by Chrome when this document closes.
        const receipt = await fetch(endpoint + "/closing?outcome=" + outcome + "&sole=" + Number(sole),
          {cache:"no-store", signal:AbortSignal.timeout(3500)});
        if (receipt.ok) receipt.text().catch(() => {});
      }
    } finally { await chrome.tabs.remove(owner.id).catch(() => {}); }
  }
}

runRscWindow().catch(console.warn);
