import fs from "node:fs/promises";
import http from "node:http";
import path from "node:path";
import process from "node:process";
import { spawn } from "node:child_process";
import { fileURLToPath } from "node:url";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const CUTOFF = "2026-01-01";
const PORT = 47823;
const PROFILE_DIR = process.env.PUBLISHER_CHROME_PROFILE_DIR || "Profile 1";
const IDLE_TIMEOUT_MS = Number(process.env.PUBLISHER_IDLE_TIMEOUT_MS || 180_000);
const configs = {
  nature: { output: "nature_communications_articles.json", minimum: 5000, url: "https://www.nature.com/ncomms/research-articles#publisher-auto" },
  "nature-main": { output: "nature_articles.json", minimum: 500, expectedPrefixes: ["10.1038/s41586-"], url: "https://www.nature.com/nature/research-articles?year=2026#publisher-auto" },
  "nature-machine-intelligence": { output: "nature_machine_intelligence_articles.json", minimum: 50, expectedPrefixes: ["10.1038/s42256-"], url: "https://www.nature.com/natmachintell/research-articles?year=2026#publisher-auto" },
  "nature-chemistry": { output: "nature_chemistry_articles.json", minimum: 2000, scopeStart: "2009-01-01", expectedPrefixes: ["10.1038/s41557-", "10.1038/nchem."], url: "https://www.nature.com/nchem/research-articles?type=article#publisher-auto" },
  jctc: { output: "jctc_articles.json", minimum: 300, url: "https://pubs.acs.org/jctcce/search-results?sort=Date+-+Newest+First&f_JournalID=1000064&f_ContentType=Journal+Articles&fl_SiteID=1000123&qb=%7B%22q%22%3A%22%22%7D&page=1#publisher-auto" },
  jcim: { output: "jcim_articles.json", minimum: 200, url: "https://pubs.acs.org/jcisd8/search-results?sort=Date+-+Newest+First&f_ContentType=Journal+Articles&fl_SiteID=1000171&qb=%7B%22q%22%3A%22%22%7D&page=1&f_JournalID=1000088#publisher-auto" },
  jpcl: { output: "jpcl_articles.json", minimum: 400, url: "https://pubs.acs.org/jpclcd/search-results?sort=Date+-+Newest+First&f_ContentType=Journal+Articles&qb=%7B%22q%22%3A%22%22%7D&page=1#publisher-auto" },
  jcc: { output: "jcc_articles.json", minimum: 100, excludedTitles: [/^issue information$/i], url: "https://onlinelibrary.wiley.com/action/doSearch?SeriesKey=1096987x&startPage=0&sortBy=Earliest#publisher-auto" },
  angew: { output: "angew_articles.json", minimum: 1000, excludedTitles: [/^issue information$/i, /^(?:inside |outside )?(?:front |back )?cover:/i, /^frontispiece:/i], url: "https://onlinelibrary.wiley.com/action/doSearch?SeriesKey=15213773&startPage=0&sortBy=Earliest#publisher-auto" },
  "chemical-science": { output: "chemical_science_articles.json", minimum: 100, url: "https://pubs.rsc.org/sc/latest-articles#publisher-auto" },
};

const key = process.argv[2];
const config = configs[key];
if (!config) {
  console.error(`Usage: node scripts/receive_publisher_collection.mjs ${Object.keys(configs).join("|")}`);
  process.exit(2);
}
const requestedStartPage = Number.parseInt(process.argv[3] || "", 10);
const forceBaseline = process.argv.includes("--fresh");
if (["jctc", "jcim", "jpcl"].includes(key) && Number.isInteger(requestedStartPage) && requestedStartPage > 0) {
  const startUrl = new URL(config.url);
  startUrl.searchParams.set("page", String(requestedStartPage));
  config.url = startUrl.toString();
}
const output = path.join(ROOT, "data", config.output);
const expectedPrefixes = config.expectedPrefixes || [{
  jctc: "10.1021/acs.jctc.",
  jcim: "10.1021/acs.jcim.",
  jpcl: "10.1021/acs.jpclett.",
}[key]].filter(Boolean);
const scopeStart = config.scopeStart || CUTOFF;
const sessionPath = path.join(ROOT, "diagnostics", `${key}-publisher-session.json`);
const sessionByDoi = new Map();
let sessionMode = "baseline";
let batchNumber = 0;
let lastActivityAt = Date.now();

function normalizeDoi(value) {
  const match = String(value || "").toLowerCase().match(/10\.\d{4,9}\/[^?#\s]+/);
  return match ? match[0].replace(/[).,;]+$/, "") : "";
}

function isExcludedTitle(value) {
  const title = String(value || "").replace(/\s+/g, " ").trim();
  return (config.excludedTitles || []).some((pattern) => pattern.test(title));
}

function matchesExpectedDoi(doi) {
  return expectedPrefixes.length === 0 || expectedPrefixes.some((prefix) => doi.startsWith(prefix));
}

async function existingArticles() {
  try {
    const payload = JSON.parse(await fs.readFile(output, "utf8"));
    return Array.isArray(payload.articles) ? payload.articles : [];
  } catch (error) {
    if (error.code === "ENOENT") return [];
    throw error;
  }
}

async function persistSession() {
  await fs.mkdir(path.dirname(sessionPath), { recursive: true });
  const payload = { key, mode: sessionMode, updated_at: new Date().toISOString(), articles: [...sessionByDoi.values()] };
  const temporary = `${sessionPath}.tmp`;
  await fs.writeFile(temporary, `${JSON.stringify(payload)}\n`, "utf8");
  await fs.rename(temporary, sessionPath);
}

async function restoreSession() {
  try {
    const payload = JSON.parse(await fs.readFile(sessionPath, "utf8"));
    if (payload.key !== key || !Array.isArray(payload.articles)) return;
    sessionMode = payload.mode === "incremental" ? "incremental" : "baseline";
    for (const article of payload.articles) sessionByDoi.set(article.doi, article);
    console.log(`Restored ${sessionByDoi.size} checkpoint DOI(s) from ${sessionPath}`);
  } catch (error) {
    if (error.code !== "ENOENT") throw error;
  }
}

await restoreSession();

function respond(response, status, payload) {
  response.writeHead(status, { "Content-Type": "application/json; charset=utf-8", "Access-Control-Allow-Origin": "*" });
  response.end(JSON.stringify(payload));
}

async function requestJson(request) {
  const chunks = [];
  let size = 0;
  for await (const chunk of request) {
    size += chunk.length;
    if (size > 20_000_000) throw new Error("Collection payload is too large");
    chunks.push(chunk);
  }
  return JSON.parse(Buffer.concat(chunks).toString("utf8"));
}

const server = http.createServer(async (request, response) => {
  try {
    lastActivityAt = Date.now();
    if (request.method === "OPTIONS") {
      response.writeHead(204, { "Access-Control-Allow-Origin": "*", "Access-Control-Allow-Methods": "GET, POST, OPTIONS", "Access-Control-Allow-Headers": "Content-Type" });
      response.end();
      return;
    }
    const requestUrl = new URL(request.url, `http://127.0.0.1:${PORT}`);
    if (request.method === "GET" && requestUrl.pathname === "/baseline") {
      const existing = forceBaseline ? [] : await existingArticles();
      if (requestUrl.searchParams.get("reset") === "1") {
        const mode = existing.length ? "incremental" : "baseline";
        // ACS recovery starts at page one and rechecks the full gap.
        // Preserve previously checkpointed DOI rows, deduplicating on replay.
        const preserve = !forceBaseline && mode === "incremental" &&
          sessionMode === "incremental" && ["jctc", "jcim", "jpcl"].includes(key);
        if (!preserve) sessionByDoi.clear();
        sessionMode = mode;
        batchNumber = 0;
        await persistSession();
        console.log(`[${key}] Baseline: ${existing.length} existing DOI(s), ${sessionByDoi.size} checkpoint DOI(s), mode=${mode}`);
      }
      const payload = await fs.readFile(output, "utf8").then(JSON.parse).catch(e => {if(e.code==="ENOENT") return {}; throw e;});
      respond(response, 200, { known_dois: existing.map((item) => normalizeDoi(item.doi)).filter(Boolean), checkpoint_count: sessionByDoi.size, last_success_date: [payload.collected_at, process.env.JOURNAL_RECHECK_SINCE].filter(Boolean).map(x=>String(x).slice(0,10)).sort()[0] || null });
      return;
    }
    if (request.method === "POST" && request.url === "/batch") {
      const body = await requestJson(request);
      const incoming = Array.isArray(body.articles) ? body.articles : [];
      const before = sessionByDoi.size;
      for (const item of incoming) {
        const doi = normalizeDoi(item.doi);
        const publishedDate = String(item.published_date || "");
        if (!doi || !matchesExpectedDoi(doi) || publishedDate < scopeStart || isExcludedTitle(item.title)) continue;
        sessionByDoi.set(doi, { doi, title: String(item.title || doi).replace(/\s+/g, " ").trim(), published_date: publishedDate, url: `https://doi.org/${doi}` });
      }
      await persistSession();
      batchNumber += 1;
      if (body.policy) console.log(`[${key}] POLICY: new=${body.policy.fresh}, newest=${body.policy.newest}, zero_streak=${body.policy.streak}`);
      console.log(`[${key}] Batch ${batchNumber}: received=${incoming.length}, added=${sessionByDoi.size - before}, checkpoint=${sessionByDoi.size}`);
      respond(response, 200, { article_count: sessionByDoi.size, received_count: incoming.length, added_count: sessionByDoi.size - before });
      return;
    }
    if (request.method === "POST" && request.url === "/complete") {
      const body = await requestJson(request);
      const incoming = [...sessionByDoi.values()];
      const mode = body.mode || sessionMode;
      if (mode === "incremental" && key !== "chemical-science" && !["date-plus-3-pages","cutoff"].includes(body.reason)) throw Error("Unverified incremental completion; reload Chrome extension 2.1.0.");
      const existing = mode === "incremental" ? await existingArticles() : [];
      const byDoi = new Map();
      for (const item of [...existing, ...incoming]) {
        const doi = normalizeDoi(item.doi);
        const publishedDate = String(item.published_date || "");
        if (!doi || !matchesExpectedDoi(doi) || publishedDate < scopeStart || isExcludedTitle(item.title)) continue;
        byDoi.set(doi, { doi, title: String(item.title || doi).replace(/\s+/g, " ").trim(), published_date: publishedDate, url: `https://doi.org/${doi}` });
      }
      const articles = [...byDoi.values()].sort((a, b) => b.published_date.localeCompare(a.published_date) || b.doi.localeCompare(a.doi));
      if (mode === "baseline" && articles.length < config.minimum) throw new Error(`Only ${articles.length} articles were collected; expected at least ${config.minimum}`);
      const payload = { source: body.source || `${key} official publisher results`, collected_at: new Date().toISOString(), scope_start: scopeStart, article_count: articles.length, articles };
      const temporary = `${output}.tmp`;
      await fs.writeFile(temporary, `${JSON.stringify(payload, null, 2)}\n`, "utf8");
      await fs.rename(temporary, output);
      sessionByDoi.clear();
      await fs.unlink(sessionPath).catch((error) => { if (error.code !== "ENOENT") throw error; });
      console.log(`[${key}] COMPLETE: reason=${body.reason || "unspecified"}, previous=${existing.length}, total=${articles.length}, net change=${articles.length - existing.length}`);
      clearInterval(idleTimer);
      respond(response, 200, { article_count: articles.length });
      setTimeout(() => {
        server.close();
        server.closeIdleConnections?.();
      }, 1000);
      return;
    }
    respond(response, 404, { error: "Not found" });
  } catch (error) {
    console.error(`[${key}] Request failed: ${request.method} ${request.url}: ${error.message}`);
    respond(response, 400, { error: error.message });
  }
});

server.listen(PORT, "127.0.0.1", () => {
  console.log(`${key} publisher receiver is listening on http://127.0.0.1:${PORT}`);
  if (process.env.PUBLISHER_NO_OPEN === "1") return;
  const chrome = path.join(process.env.ProgramFiles || "C:\\Program Files", "Google", "Chrome", "Application", "chrome.exe");
  const child = spawn(chrome, [`--profile-directory=${PROFILE_DIR}`, "--new-window", config.url], { detached: true, stdio: "ignore" });
  child.unref();
});

const idleTimer = setInterval(() => {
  if (Date.now() - lastActivityAt < IDLE_TIMEOUT_MS) return;
  console.error(`[${key}] TIMEOUT: no data for ${Math.round(IDLE_TIMEOUT_MS / 1000)} seconds. Inventory unchanged; ${sessionByDoi.size} checkpoint DOI(s) retained.`);
  process.exitCode = 1;
  clearInterval(idleTimer);
  server.close();
  server.closeAllConnections?.();
  setTimeout(() => process.exit(1), 1000);
}, 15_000);

server.on("error", (error) => {
  console.error(error.message);
  clearInterval(idleTimer);
  process.exitCode = 1;
});
