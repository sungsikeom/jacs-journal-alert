const STATE_KEY = "jacsCollectorState";
const CUTOFF = "2025-01-01";
const COLLECTOR_BUILD = "2.1.2";
const BACKFILL_URL = "https://pubs.acs.org/jacsat/search-results?sort=Date+-+Newest+First&f_JournalID=1000059&f_ContentType=Journal+Articles&fl_SiteID=1000113&qb=%7B%22q%22%3A%22%22%7D&rg_PublicationDate=2025-01-01%20TO%202026-01-01&page=1#jacs-auto";
const ARTICLE_FILTER = 'input.chkSelect[data-redirect-url*="f_ContentType=Journal+Articles"]';
const ARTICLE_ITEMS = ".sr-list";

function normalizeDoi(value) {
  const match = String(value || "").match(/10\.1021\/jacs\.[^?#/]+/i);
  return match ? match[0].toLowerCase().replace(/[).,;]+$/, "") : "";
}

function isoDate(value) {
  const text = String(value || "").replace(/\s+/g, " ").trim();
  const iso = text.match(/\b20\d{2}-\d{2}-\d{2}\b/);
  if (iso) return iso[0];
  const monthFirst = text.match(/\b(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2}),\s*(20\d{2})\b/i);
  const dayFirst = text.match(/\b(\d{1,2})\s+(January|February|March|April|May|June|July|August|September|October|November|December)\s+(20\d{2})\b/i);
  const months = { january: 1, february: 2, march: 3, april: 4, may: 5, june: 6, july: 7, august: 8, september: 9, october: 10, november: 11, december: 12 };
  if (monthFirst) return `${monthFirst[3]}-${String(months[monthFirst[1].toLowerCase()]).padStart(2, "0")}-${String(monthFirst[2]).padStart(2, "0")}`;
  if (!dayFirst) return null;
  return `${dayFirst[3]}-${String(months[dayFirst[2].toLowerCase()]).padStart(2, "0")}-${String(dayFirst[1]).padStart(2, "0")}`;
}

function readPage() {
  const byDoi = new Map();
  const visibleItems = [...document.querySelectorAll(ARTICLE_ITEMS)];
  const resultItems = visibleItems
    .filter((item) => item.querySelector('a[href*="/doi/"], a[href*="doi.org/"], [data-doi]'));
  const items = resultItems.length ? resultItems : [...document.querySelectorAll('a[href*="/doi/"], a[href*="doi.org/"], [data-doi]')]
    .map((anchor) => anchor.closest(".item-container, .sr-list, article, li") || anchor.parentElement)
    .filter(Boolean);
  for (const item of items) {
    const anchors = [...item.querySelectorAll('a[href*="/doi/"], a[href*="doi.org/"]')];
    const dataDoiNodes = [item, ...item.querySelectorAll("[data-doi]")];
    const doi = normalizeDoi([
      ...anchors.map((anchor) => anchor.href),
      ...dataDoiNodes.map((node) => node.getAttribute("data-doi")),
    ].find((value) => normalizeDoi(value)));
    if (!doi || byDoi.has(doi)) continue;
    const titleNode = item.querySelector(".sri-title h4 a, .sri-title a, [class*='title'] a, h2 a, h3 a, h4 a, h5 a");
    const dateNode = item.querySelector(".sri-date.al-pub-date, .sri-date");
    byDoi.set(doi, {
      doi,
      title: String(titleNode?.textContent || doi).replace(/\s+/g, " ").trim(),
      published_date: isoDate(dateNode?.textContent || item.textContent || ""),
      url: `https://doi.org/${doi}`,
    });
  }
  const rows = [...byDoi.values()];
  rows.read_stats = {
    visible_cards: visibleItems.length,
    doi_cards: resultItems.length,
    unique_dois: rows.length,
  };
  return rows;
}

function readIssuePage() {
  const byDoi = new Map();
  const anchors = [...document.querySelectorAll('a[href*="/doi/"], a[href*="doi.org/"]')];
  for (const anchor of anchors) {
    const doi = normalizeDoi(anchor.href);
    if (!doi || byDoi.has(doi)) continue;
    const item = anchor.closest('.issue-item, [class*="issue-item"], .articleEntry, article, li') || anchor.parentElement;
    if (!item) continue;
    const titleNode = item.querySelector('.issue-item_title a, [class*="title"] a, h2 a, h3 a, h4 a, h5 a') || anchor;
    const publishedDate = isoDate(item.textContent || "");
    if (!publishedDate) continue;
    byDoi.set(doi, {
      doi,
      title: String(titleNode.textContent || doi).replace(/\s+/g, " ").trim(),
      published_date: publishedDate,
      url: `https://doi.org/${doi}`,
    });
  }
  return [...byDoi.values()];
}

async function waitForIssueRows() {
  let previousCount = -1;
  let stableReads = 0;
  let bestRows = [];
  for (let attempt = 0; attempt < 30; attempt += 1) {
    window.scrollTo(0, document.body.scrollHeight);
    await new Promise((resolve) => setTimeout(resolve, 1000));
    const rows = readIssuePage();
    if (rows.length > bestRows.length) bestRows = rows;
    if (rows.length > 0 && rows.length === previousCount) stableReads += 1;
    else stableReads = 0;
    if (rows.length > 0 && stableReads >= 3) {
      window.scrollTo(0, 0);
      return rows;
    }
    previousCount = rows.length;
    await new Promise((resolve) => setTimeout(resolve, 1000));
  }
  window.scrollTo(0, 0);
  if (bestRows.length > 0) return bestRows;
  throw new Error("JACS 호별 목차에서 논문을 읽지 못했습니다.");
}

async function waitForRows() {
  await new Promise((resolve) => setTimeout(resolve, 15000));
  let previousSignature = "";
  let stableReads = 0;
  let bestRows = [];
  for (let attempt = 0; attempt < 15; attempt += 1) {
    const rows = readPage();
    if (rows.length > bestRows.length) bestRows = rows;
    const signature = rows.every(r=>r.title && r.title!==r.doi && r.published_date) ? rows.map(r=>r.doi+"|"+r.title+"|"+r.published_date).join("\n") : "";
    if (signature && signature === previousSignature) stableReads += 1;
    else stableReads = 0;
    if (signature && stableReads >= 3) return rows;
    previousSignature = signature;
    await new Promise((resolve) => setTimeout(resolve, 2000));
  }
  throw new Error("페이지의 논문 결과가 완전히 로드되지 않았습니다.");
}

function sendMessage(message) {
  return new Promise((resolve, reject) => {
    chrome.runtime.sendMessage(message, (response) => {
      if (chrome.runtime.lastError) reject(new Error(chrome.runtime.lastError.message));
      else if (!response?.ok) reject(new Error(response?.error || "Unknown extension error"));
      else resolve(response.payload);
    });
  });
}

async function loadState() {
  const result = await chrome.storage.local.get(STATE_KEY);
  const state = result[STATE_KEY] || null;
  if (state && state.collector_build !== COLLECTOR_BUILD) {
    await chrome.storage.local.remove(STATE_KEY);
    return null;
  }
  return state;
}

function saveState(state) {
  return chrome.storage.local.set({ [STATE_KEY]: state });
}

function makeMonthlyRanges() {
  const ranges = [];
  const cutoff = new Date(`${CUTOFF}T00:00:00Z`);
  for (let cursor = new Date(Date.UTC(2026, 0, 1)); cursor >= cutoff; cursor.setUTCMonth(cursor.getUTCMonth() - 1)) {
    const year = cursor.getUTCFullYear();
    const month = cursor.getUTCMonth();
    const from = `${year}-${String(month + 1).padStart(2, "0")}-01`;
    const lastDay = new Date(Date.UTC(year, month + 1, 0)).getUTCDate();
    const to = `${year}-${String(month + 1).padStart(2, "0")}-${String(lastDay).padStart(2, "0")}`;
    ranges.push({ from, to });
  }
  return ranges;
}

function makeIssueBackfill() {
  return [
    { volume: 148, issue: 1 },
    ...Array.from({ length: 52 }, (_, index) => ({ volume: 147, issue: 52 - index })),
  ];
}

async function processIssuePage(state) {
  const target = state.issues?.[state.issueIndex];
  if (!target) {
    await finish(state, "all-issues");
    return;
  }
  setPanel(`JACS ${target.volume}권 ${target.issue}호 읽는 중 · 누적 ${state.articles.length}편`, true);
  const rows = await waitForIssueRows();
  const collected = new Set(state.articles.map((article) => article.doi));
  for (const row of rows) {
    if (row.published_date < CUTOFF || collected.has(row.doi)) continue;
    state.articles.push(row);
    collected.add(row.doi);
  }
  state.pages += 1;
  state.issueIndex += 1;
  await saveState(state);
  await sendMessage({ type: "progress" });
  setPanel(`${target.volume}권 ${target.issue}호 · 이번 호 ${rows.length}편 · 누적 ${state.articles.length}편`, true);
  const nextTarget = state.issues[state.issueIndex];
  if (!nextTarget) {
    await finish(state, "all-issues");
    return;
  }
  const delay = 4000 + Math.floor(Math.random() * 3000);
  setTimeout(() => {
    location.href = `https://pubs.acs.org/toc/jacsat/${nextTarget.volume}/${nextTarget.issue}#jacs-auto`;
  }, delay);
}

async function finishRangeOrCollection(state, reason) {
  if (state.mode === "baseline" && state.ranges && state.rangeIndex < state.ranges.length - 1) {
    state.rangeIndex += 1;
    state.rangeApplied = false;
    state.lastRangeTransition = Date.now();
    await saveState(state);
    const nextRange = state.ranges[state.rangeIndex];
    setPanel(`날짜 범위 완료 · 다음 ${nextRange.from}~${nextRange.to}`, true);
    const startUrl = new URL(location.href);
    startUrl.searchParams.set("page", "1");
    startUrl.hash = "jacs-auto";
    location.href = startUrl.toString();
    return;
  }
  await finish(state, reason);
}

async function applyMonthlyRange(state) {
  const range = state.ranges[state.rangeIndex];
  if (!range) throw new Error("ACS Publication Date range is missing.");
  let from;
  let to;
  let apply;
  for (let attempt = 0; attempt < 30; attempt += 1) {
    from = document.querySelector("#fromDate");
    to = document.querySelector("#ToDate");
    apply = document.querySelector("#btnRangeSearch");
    if (from && to && apply) break;
    await new Promise((resolve) => setTimeout(resolve, 1000));
  }
  if (!from || !to || !apply) {
    setPanel(`진단: 날짜 범위 컨트롤 대기 실패 · ${range.from}~${range.to} · 10초 후 재시도`, true);
    setTimeout(() => processCurrentPage().catch((error) => setPanel(`오류: ${error.message}`, false)), 10000);
    return;
  }
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set;
  setter.call(from, range.from);
  setter.call(to, range.to);
  from.dispatchEvent(new Event("input", { bubbles: true }));
  from.dispatchEvent(new Event("change", { bubbles: true }));
  to.dispatchEvent(new Event("input", { bubbles: true }));
  to.dispatchEvent(new Event("change", { bubbles: true }));
  state.rangeApplied = true;
  await saveState(state);
  setPanel(`진단: 날짜 범위 ${range.from}~${range.to} 적용`, true);
  apply.click();
  setTimeout(() => processCurrentPage().catch((error) => setPanel(`오류: ${error.message}`, false)), 4000);
}

function setPanel(message, running = false) {
  const status = document.querySelector("#jacs-collector-status");
  const history = document.querySelector("#jacs-collector-history");
  const button = document.querySelector("#jacs-collector-start");
  const stopButton = document.querySelector("#jacs-collector-stop");
  if (status) status.textContent = message;
  if (history) {
    const entries = JSON.parse(history.dataset.entries || "[]");
    entries.push(`${new Date().toLocaleTimeString()} · ${message}`);
    history.dataset.entries = JSON.stringify(entries.slice(-6));
    history.innerHTML = entries.slice(-6).map((entry) => `<div>${entry}</div>`).join("");
  }
  if (button) {
    button.textContent = running ? "새 수집으로 초기화" : "JACS 수집 시작";
    button.disabled = false;
  }
  if (stopButton) stopButton.disabled = !running;
}

async function stopCollection() {
  await chrome.storage.local.remove(STATE_KEY);
  setPanel("중단 중", false);
  try {
    await sendMessage({ type: "cancel" });
  } catch (error) {
    setPanel(`중단됨 · ${error.message}`, false);
  }
}

async function finish(state, reason) {
  setPanel(`저장 중: ${state.articles.length}편`, true);
  const result = await sendMessage({
    type: "complete",
    payload: { mode: state.mode, reason, articles: state.articles },
  });
  await chrome.storage.local.remove(STATE_KEY);
  setPanel(`완료: ${result.article_count}편 저장`, false);
}

let activePage = false;

async function reportJacsError(error) {
  setPanel(`오류: ${error.message}`, false);
  await sendMessage({type:"jacs-error",payload:{page:new URL(location.href).searchParams.get("page"),message:error.message}}).catch(console.warn);
}

async function processCurrentPage() {
  const state = await loadState();
  if (!state?.running || activePage) return;
  activePage = true;
  const pageNumber = new URL(location.href).searchParams.get("page") || "?";
  setPanel(`진단: ${pageNumber}페이지 진입 · 누적 ${state.articles.length}편`, true);
  const currentUrl = new URL(location.href);
  if (state.mode==="incremental" && [...currentUrl.searchParams.keys()].some(k=>/publication|date|from|to|range/i.test(k))) throw Error("Unexpected publication date filter: "+currentUrl.search);
  if (state.mode==="incremental" && currentUrl.searchParams.get("sort")!=="Date - Newest First") throw Error("Unexpected search sorting.");

  if (!location.search.includes("f_ContentType=Journal+Articles") && !location.search.includes("f_ContentType=Journal%20Articles")) {
    const filter = document.querySelector(ARTICLE_FILTER);
    if (!filter) {
      setPanel(`진단: ${pageNumber}페이지 · Journal Articles 필터 없음`, true);
      throw new Error("Journal Articles 필터를 찾지 못했습니다.");
    }
    setPanel(`진단: ${pageNumber}페이지 · 필터 클릭`, true);
    filter.click();
    activePage = false;
    setTimeout(() => processCurrentPage().catch(reportJacsError), 4000);
    return;
  }

  let rows;
  setPanel(`진단: ${pageNumber}페이지 · 논문 결과 블록 대기`, true);
  try {
    rows = await waitForRows();
  } catch (error) {
    const doiLinks = document.querySelectorAll('a[href*="/doi/"], a[href*="doi.org/"]').length;
    const title = document.title.slice(0, 50);
    if (state.mode === "baseline" && doiLinks === 0 && /search results/i.test(document.title)) {
      if (state.mode === "baseline" && state.ranges && state.rangeIndex < state.ranges.length - 1) {
        if (state.lastRangeTransition && Date.now() - state.lastRangeTransition < 15000) {
          setPanel(`진단: 날짜 범위 전환 대기 중 · ${state.rangeIndex + 1}/${state.ranges.length}`, true);
          return;
        }
        state.rangeIndex += 1;
        state.rangeApplied = false;
        state.lastRangeTransition = Date.now();
        await saveState(state);
        setPanel(`진단: 날짜 범위 종료 · 다음 범위 ${state.rangeIndex + 1}/${state.ranges.length} 준비`, true);
        setTimeout(() => processCurrentPage().catch((retryError) => setPanel(`오류: ${retryError.message}`, false)), 2000);
        return;
      }
      await finish(state, "all-ranges");
      return;
    }
    if(state.mode==="incremental") throw Error(`Page ${pageNumber}: stable article results unavailable; DOI links=${doiLinks}; title=${title}`);
    activePage=false;
    setPanel(`진단: ${pageNumber}페이지 · 논문 블록 0개 · DOI 링크 ${doiLinks}개 · ${title} · 10초 후 재시도`, true);
    setTimeout(() => processCurrentPage().catch((retryError) => setPanel(`오류: ${retryError.message}`, false)), 10000);
    return;
  }

  if(state.mode==="incremental" && pageNumber==="1" && state.newest_existing_date && rows.map(r=>r.published_date).sort().at(-1)<state.newest_existing_date) throw Error("First page older than newest existing DOI; check date filter and search ordering.");
  const known = new Set(state.known_dois);
  const collected = new Set(state.articles.map((article) => article.doi));
  const newRows = rows.filter(row => row.published_date >= CUTOFF && !known.has(row.doi) && !collected.has(row.doi));
  const duplicateRows = rows.filter((row) => collected.has(row.doi));
  const pageStat = {
    page: pageNumber,
    visible_cards: rows.read_stats?.visible_cards ?? rows.length,
    doi_cards: rows.read_stats?.doi_cards ?? rows.length,
    unique_dois: rows.length,
    new_dois: newRows.length,
    duplicate_dois: duplicateRows.length,
    total_after_page: state.articles.length + newRows.length,
  };
  let stopReason = null;
  if (state.mode === "incremental") {
    const d = JournalStopPolicy.advance(state, rows, known, CUTOFF);
    Object.assign(pageStat, {latest_date:d.newest, zero_streak:d.streak, baseline_new_dois:d.fresh});
    if (d.stop) stopReason = "date-plus-3-pages";
    else if (d.cutoff) stopReason = "cutoff";
  }
  for (const row of rows) {
    if (!row.published_date) throw new Error(`날짜를 읽지 못했습니다: ${row.doi}`);
    if (row.published_date < CUTOFF) continue;
    if (!collected.has(row.doi) && (state.mode !== "incremental" || !known.has(row.doi))) {
      state.articles.push(row);
      collected.add(row.doi);
    }
  }

  state.pages += 1;
  state.page_stats = [...(state.page_stats || []), pageStat];
  await saveState(state);
  await sendMessage({ type: "progress", payload: {...pageStat, articles: newRows} });
  setPanel(`${pageNumber}페이지 · 카드 ${pageStat.visible_cards} · DOI ${pageStat.unique_dois} · 신규 ${pageStat.new_dois} · 중복 ${pageStat.duplicate_dois} · 누적 ${state.articles.length}편`, true);
  if (stopReason) {
    await finish(state, stopReason);
    return;
  }

  if (state.mode === "incremental") {
    if (state.pages >= 1000) throw Error("Page limit reached before verified boundary.");
    const nextUrl = new URL(location.href);
    nextUrl.searchParams.set("page",String(Number(pageNumber)+1));
    nextUrl.hash="jacs-auto";
    setPanel(`진단: ${pageNumber}페이지 완료 · 다음 페이지로 이동`,true);
    setTimeout(()=>location.replace(nextUrl.toString()),5000);
    return;
  }
  const next = document.querySelector("button.sr-nav-next, a.sr-nav-next");
  if (!next) {
    if (state.mode === "incremental") throw new Error("Next control missing before verified boundary.");
    await finishRangeOrCollection(state, "last-page");
    return;
  }
  const delay = 5000 + Math.floor(Math.random() * 3000);
  setPanel(`진단: ${pageNumber}페이지 · 논문 ${rows.length}편 · Next 있음 · ${Math.round(delay / 1000)}초 후 클릭`, true);
  setTimeout(() => {
    next.scrollIntoView({ block: "center" });
    next.click();
    activePage=false;
    setTimeout(() => processCurrentPage().catch(reportJacsError), 4000);
  }, delay);
}

async function startCollection() {
  setPanel("로컬 수신기 연결 중", true);
  const baseline = await sendMessage({ type: "baseline" });
  const state = {
    running: true,
    collector_build: COLLECTOR_BUILD,
    mode: baseline.force_baseline || !baseline.known_dois.length ? "baseline" : "incremental",
    known_dois: baseline.known_dois,
    last_success_date: baseline.last_success_date,
    newest_existing_date: baseline.newest_existing_date,
    articles: [],
    pages: 0,
    ranges: [],
    rangeIndex: 0,
    rangeApplied: false,
    issues: [],
    issueIndex: 0,
    page_stats: [],
  };
  await saveState(state);
  if (state.mode === "baseline") {
    location.href = BACKFILL_URL;
    return;
  }
  const startUrl = new URL(location.href);
  let cleaned = false;
  for (const key of [...startUrl.searchParams.keys()]) {
    if (/publication|date|from|to|range/i.test(key)) {
      startUrl.searchParams.delete(key);
      cleaned = true;
    }
  }
  if(startUrl.searchParams.get("sort")!=="Date - Newest First"){startUrl.searchParams.set("sort","Date - Newest First");cleaned=true;}
  if (cleaned || startUrl.searchParams.get("page") !== "1") {
    startUrl.searchParams.set("page", "1");
    startUrl.hash = "jacs-auto";
    location.href = startUrl.toString();
    return;
  }
  await processCurrentPage();
}

function installPanel() {
  if (document.querySelector("#jacs-collector-panel")) return;
  const panel = document.createElement("div");
  panel.id = "jacs-collector-panel";
  panel.style.cssText = "position:fixed;right:16px;bottom:16px;z-index:2147483647;background:#fff;border:1px solid #1f4e79;border-radius:8px;padding:12px;box-shadow:0 2px 12px #0003;font:14px Arial;color:#111";
  panel.innerHTML = '<div id="jacs-collector-status" style="margin-bottom:8px">준비됨</div><div id="jacs-collector-history" data-entries="[]" style="margin-bottom:8px;max-width:360px;max-height:120px;overflow:auto;font-size:11px;color:#444"></div><div style="display:flex;gap:8px"><button id="jacs-collector-start" type="button" style="padding:7px 10px;cursor:pointer">JACS 수집 시작</button><button id="jacs-collector-stop" type="button" style="padding:7px 10px;cursor:pointer" disabled>중단</button></div>';
  document.body.appendChild(panel);
  panel.querySelector("#jacs-collector-start").addEventListener("click", () => startCollection().catch((error) => setPanel(`오류: ${error.message}`, false)));
  panel.querySelector("#jacs-collector-stop").addEventListener("click", () => stopCollection());
}

installPanel();
loadState().then((state) => {
  const first=Number(new URL(location.href).searchParams.get("page")||"1")===1;
  const auto=location.hash==="#jacs-auto";
  if(auto && (first && state?.mode!=="baseline" || !state?.running)) return startCollection();
  if(state?.running) return processCurrentPage();
}).catch(reportJacsError);
