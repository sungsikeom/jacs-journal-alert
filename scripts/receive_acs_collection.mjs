import fs from "node:fs/promises";
import http from "node:http";
import path from "node:path";
import process from "node:process";
import { spawn } from "node:child_process";
import { fileURLToPath } from "node:url";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const OUTPUT = path.join(ROOT, "data", "acs_articles.json");
const PAGE_STATS_OUTPUT = path.join(ROOT, "diagnostics", "jacs-page-stats.json");
const CUTOFF = "2025-01-01";
const PORT = 47821;
const PROFILE_DIR = process.env.ACS_CHROME_PROFILE_DIR || "Profile 1";
const START_PAGE = 1; // A verified incremental scan must start at the newest results.
const OPEN_BROWSER = process.env.JACS_OPEN_BROWSER !== "0";
const IDLE_TIMEOUT_MS = Number(process.env.PUBLISHER_IDLE_TIMEOUT_MS || 180_000);
const URL = `https://pubs.acs.org/jacsat/search-results?sort=Date+-+Newest+First&f_JournalID=1000059&f_ContentType=Journal+Articles&fl_SiteID=1000113&qb=%7B%22q%22%3A%22%22%7D&page=${START_PAGE}#jacs-auto`;
let lastActivityAt = Date.now();
const checkpointPath = path.join(ROOT,"diagnostics",`jacs-candidates-${Date.now()}.json`);
const pending = new Map();

function normalizeDoi(value) {
  const match = String(value || "").toLowerCase().match(/10\.1021\/jacs\.[^?#/]+/);
  return match ? match[0].replace(/[).,;]+$/, "") : "";
}

async function loadExistingPayload() {
  try {
    return JSON.parse(await fs.readFile(OUTPUT, "utf8"));
  } catch (error) {
    if (error.code === "ENOENT") return {};
    throw error;
  }
}

async function loadExisting() {
  const payload = await loadExistingPayload();
  return Array.isArray(payload.articles) ? payload.articles : [];
}

function json(response, status, payload) {
  response.writeHead(status, { "Content-Type": "application/json; charset=utf-8", "Access-Control-Allow-Origin": "*" });
  response.end(JSON.stringify(payload));
}

async function readBody(request) {
  const chunks = [];
  let size = 0;
  for await (const chunk of request) {
    size += chunk.length;
    if (size > 10_000_000) throw new Error("Collection payload is too large");
    chunks.push(chunk);
  }
  return JSON.parse(Buffer.concat(chunks).toString("utf8"));
}

const server = http.createServer(async (request, response) => {
  try {
    lastActivityAt = Date.now();
    if (request.method === "OPTIONS") {
      response.writeHead(204, {
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
        "Access-Control-Allow-Headers": "Content-Type",
      });
      response.end();
      return;
    }
    if (request.method === "GET" && request.url === "/baseline") {
      const existingPayload = await loadExistingPayload();
      const existing = Array.isArray(existingPayload.articles) ? existingPayload.articles : [];
      const forceBaseline = existingPayload.scope_start !== CUTOFF || existingPayload.backfill_complete !== true;
      await fs.mkdir(path.dirname(PAGE_STATS_OUTPUT), { recursive: true });
      await fs.writeFile(PAGE_STATS_OUTPUT, "[]\n", "utf8");
      console.log(`JACS BASELINE: ${existing.length} DOI(s); mode=${forceBaseline ? "baseline" : "incremental"}`);
      json(response, 200, {
        newest_existing_date: existing.map(a=>String(a.published_date || "")).sort().at(-1) || null,
        known_dois: forceBaseline ? [] : existing.map((item) => normalizeDoi(item.doi)).filter(Boolean),
        force_baseline: forceBaseline,
        last_success_date: [existingPayload.collected_at, process.env.JOURNAL_RECHECK_SINCE].filter(Boolean).map(x=>String(x).slice(0,10)).sort()[0] || null,
      });
      return;
    }
    if (request.method === "POST" && request.url === "/heartbeat") {
      const body = await readBody(request);
      const {articles: candidates = [], ...pageStat} = body;
      for (const item of candidates) {
        const doi=normalizeDoi(item.doi);
        if (doi && item.title && /^\d{4}-\d{2}-\d{2}$/.test(item.published_date) && item.published_date >= CUTOFF) pending.set(doi,{...item,doi});
      }
      const tmp=checkpointPath+".tmp";
      await fs.writeFile(tmp,JSON.stringify({status:"unverified candidates; not merged",articles:[...pending.values()]},null,2)+"\n","utf8");
      await fs.rename(tmp,checkpointPath);
      let pageStats = [];
      try {
        pageStats = JSON.parse(await fs.readFile(PAGE_STATS_OUTPUT, "utf8"));
      } catch (error) {
        if (error.code !== "ENOENT") throw error;
      }
      pageStats = pageStats.filter((item) => String(item.page) !== String(pageStat.page));
      pageStats.push(pageStat);
      await fs.mkdir(path.dirname(PAGE_STATS_OUTPUT), { recursive: true });
      await fs.writeFile(PAGE_STATS_OUTPUT, `${JSON.stringify(pageStats, null, 2)}\n`, "utf8");
      console.log(`JACS page ${pageStat.page}: cards ${pageStat.visible_cards}, unique DOI ${pageStat.unique_dois}, new ${pageStat.new_dois}, duplicates ${pageStat.duplicate_dois}, total ${pageStat.total_after_page}, zero streak ${pageStat.zero_streak ?? "-"}, newest ${pageStat.latest_date ?? "-"}`);
      json(response, 200, { ok: true });
      return;
    }
    if (request.method === "POST" && request.url === "/error") {
      const detail = await readBody(request);
      console.error(`JACS PAGE ERROR: ${detail.page || "?"} | ${detail.message || "unknown"}`);
      console.error(`Unverified candidate file: ${checkpointPath}`);
      json(response, 200, {ok:true});
      clearInterval(idleTimer);
      process.exitCode=1;
      setTimeout(()=>server.close(),250);
      return;
    }
    if (request.method === "POST" && request.url === "/cancel") {
      json(response, 200, { cancelled: true });
      clearInterval(idleTimer);
      setTimeout(() => server.close(), 250);
      return;
    }
    if (request.method === "POST" && request.url === "/complete") {
      const body = await readBody(request);
      if (body.mode === "incremental" && !["date-plus-3-pages","cutoff"].includes(body.reason)) throw Error("Unverified incremental completion; reload Chrome extension 2.1.0.");
      const incoming = Array.isArray(body.articles) ? body.articles : [];
      const existing = await loadExisting();
      const byDoi = new Map();
      for (const item of [...existing, ...incoming]) {
        const doi = normalizeDoi(item.doi);
        const publishedDate = String(item.published_date || "");
        if (!doi || publishedDate < CUTOFF) continue;
        byDoi.set(doi, { doi, title: String(item.title || doi).trim(), published_date: publishedDate, url: `https://doi.org/${doi}` });
      }
      const articles = [...byDoi.values()].sort((a, b) => b.published_date.localeCompare(a.published_date) || b.doi.localeCompare(a.doi));
      const incoming2025Dates = incoming
        .map((item) => String(item.published_date || ""))
        .filter((publishedDate) => publishedDate.startsWith("2025-"))
        .sort();
      const earliest2025 = incoming2025Dates[0] || "";
      const latest2025 = incoming2025Dates.at(-1) || "";
      if (body.mode === "baseline" && (body.reason !== "last-page" || earliest2025 > "2025-01-31" || latest2025 < "2025-12-01")) {
        throw new Error(`JACS 2025 date coverage is incomplete: ${earliest2025 || "missing"} through ${latest2025 || "missing"}`);
      }
      const payload = {
        source: "ACS JACS search results collected by the local Chrome extension",
        collected_at: new Date().toISOString(),
        scope_start: CUTOFF,
        scope_end: new Date().toISOString().slice(0,10),
        backfill_complete: true,
        article_count: articles.length,
        articles,
      };
      const temporary = `${OUTPUT}.tmp`;
      await fs.writeFile(temporary, `${JSON.stringify(payload, null, 2)}\n`, "utf8");
      await fs.rename(temporary, OUTPUT);
      console.log(`JACS COMPLETE: reason=${body.reason}, previous=${existing.length}, total=${articles.length}, net change=${articles.length-existing.length}`);
      json(response, 200, { article_count: articles.length });
      clearInterval(idleTimer);
      setTimeout(() => server.close(), 1000);
      return;
    }
    json(response, 404, { error: "Not found" });
  } catch (error) {
    console.error(`JACS RECEIVER ERROR: ${error.message}`);
    json(response, 400, { error: error.message });
  }
});

server.listen(PORT, "127.0.0.1", () => {
  console.log(`JACS local receiver is listening on http://127.0.0.1:${PORT}`);
  console.log("Open chrome://extensions, enable Developer mode, and load the repository's extension folder once.");
  console.log("Then click 'JACS 수집 시작' on the ACS search page.");
  if (OPEN_BROWSER) {
    const chrome = path.join(process.env.ProgramFiles || "C:\\Program Files", "Google", "Chrome", "Application", "chrome.exe");
    console.log(`Opening Chrome profile: ${PROFILE_DIR}`);
    const child = spawn(chrome, [`--profile-directory=${PROFILE_DIR}`, "--new-window", URL], { detached: true, stdio: "ignore" });
    child.unref();
  } else {
    console.log("Waiting for the existing JACS Chrome tab.");
  }
});

const idleTimer = setInterval(() => {
  if (Date.now() - lastActivityAt < IDLE_TIMEOUT_MS) return;
  console.error(`Unverified candidate file: ${checkpointPath}`);
  console.warn(`JACS collector received no data for ${Math.round(IDLE_TIMEOUT_MS / 1000)} seconds; preserving the existing inventory; collection failed.`);
  clearInterval(idleTimer);
  server.close();
  server.closeAllConnections?.();
  setTimeout(() => process.exit(1), 1000);
}, 15_000);

server.on("error", (error) => {
  console.error(error.message);
  process.exitCode = 1;
});
