import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import process from "node:process";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright-core";
import "../extension/stop-policy.js";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const year = String(new Date().getFullYear());
const key = process.argv[2];
const configs = {
  "nature-main": { slug: "nature", output: "nature_articles.json", prefix: "s41586-", label: "Nature" },
  "nature-machine-intelligence": { slug: "natmachintell", output: "nature_machine_intelligence_articles.json", prefix: "s42256-", label: "Nature Machine Intelligence" },
  "nature-chemistry": { slug: "nchem", output: "nature_chemistry_articles.json", prefix: "s41557-", label: "Nature Chemistry", type: "article" },
  "nature": { slug: "ncomms", output: "nature_communications_articles.json", prefix: "s41467-", label: "Nature Communications" },
};
const config = configs[key];
if (!config) throw new Error("Specify a Nature journal key: " + Object.keys(configs).join(", "));
const OUTPUT = path.join(ROOT, "data", config.output);
const PROFILE = path.join(os.tmpdir(), "journal-pulse-audit-" + key);
const BASE_URL = "https://www.nature.com/" + config.slug + "/research-articles";
const SCOPE_START = year + "-01-01";
const DOI_PREFIX = "10.1038/" + config.prefix;
const PAGE_SIZE = 20;
const merge = process.argv.includes("--merge");
const daily = process.argv.includes("--daily");

function normalizeDoi(value) {
  const text = String(value || "");
  const fragment = text.match(/\/articles\/([^/?#]+)/i)?.[1];
  const doi = fragment ? "10.1038/" + fragment.toLowerCase() : text.toLowerCase().trim();
  return doi.startsWith(DOI_PREFIX) ? doi : "";
}

function parseDate(value) {
  const text = String(value || "").replace(/\s+/g, " ").trim();
  const iso = text.match(/\b20\d{2}-\d{2}-\d{2}\b/);
  if (iso) return iso[0];
  const months = { jan: 1, feb: 2, mar: 3, apr: 4, may: 5, jun: 6, jul: 7, aug: 8, sep: 9, oct: 10, nov: 11, dec: 12 };
  const match = text.match(/\b(\d{1,2})\s+(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s+(20\d{2})\b/i);
  if (!match) return null;
  return `${match[3]}-${String(months[match[2].slice(0, 3).toLowerCase()]).padStart(2, "0")}-${String(match[1]).padStart(2, "0")}`;
}

async function existingArticles() {
  try {
    const payload = JSON.parse(await fs.readFile(OUTPUT, "utf8"));
    return Array.isArray(payload.articles) ? payload.articles : [];
  } catch (error) {
    if (error.code === "ENOENT") return [];
    throw error;
  }
}

async function readRows(page) {
  return page.locator("li.app-article-list-row__item").evaluateAll((items, prefix) => items.map((item) => {
    const anchor = [...item.querySelectorAll('a[href*="/articles/"]')]
      .find((candidate) => (candidate.href || "").toLowerCase().includes("/articles/" + prefix));
    const titleNode = item.querySelector("h2 a, h3 a, h4 a") || anchor;
    const dateNode = item.querySelector("time, .c-meta__item time");
    return {
      href: anchor?.href || "",
      title: String(titleNode?.textContent || "").replace(/\s+/g, " ").trim(),
      date: dateNode?.getAttribute("datetime") || dateNode?.textContent || item.textContent || "",
    };
  }), config.prefix);
}

async function stablePageRows(page, expectedCount) {
  let best = [];
  let previousSignature = "";
  let stable = 0;
  for (let attempt = 0; attempt < 45; attempt += 1) {
    const rawRows = await readRows(page);
    const byDoi = new Map();
    for (const row of rawRows) {
      const doi = normalizeDoi(row.href);
      const publishedDate = parseDate(row.date);
      if (!doi.startsWith(DOI_PREFIX) || !row.title || !publishedDate) continue;
      byDoi.set(doi, { doi, title: row.title, published_date: publishedDate, url: `https://doi.org/${doi}` });
    }
    const rows = [...byDoi.values()];
    if (rows.length > best.length) best = rows;
    const signature = rows.map((row) => `${row.doi}|${row.title}|${row.published_date}`).join("\n");
    stable = signature && signature === previousSignature ? stable + 1 : 0;
    previousSignature = signature;
    if (rows.length === expectedCount && stable >= 2) return rows;
    await page.waitForTimeout(1000);
  }
  throw new Error(`Publisher page did not fully load: expected ${expectedCount}, found ${best.length}`);
}

async function openPage(page, pageNumber) {
  const url = new URL(BASE_URL);
  url.searchParams.set("year", year);
  if (config.type) url.searchParams.set("type", config.type);
  url.searchParams.set("sort", "PubDate");
  url.searchParams.set("page", String(pageNumber));
  await page.goto(url.toString(), { waitUntil: "domcontentloaded", timeout: 120_000 });
  await page.locator("li.app-article-list-row__item").first().waitFor({ state: "attached", timeout: 120_000 });
}

async function run() {
  const existing = await existingArticles();
  const previous = JSON.parse(await fs.readFile(OUTPUT,"utf8"));
  const lastAudit = Date.parse(previous.last_full_audit_at || "");
  const full = !daily || !Number.isFinite(lastAudit) || Date.now()-lastAudit>=7*86400000 || previous.official_total_year!==year;
  const stopState = {last_success_date:[previous.collected_at,process.env.JOURNAL_RECHECK_SINCE].filter(Boolean).map(x=>String(x).slice(0,10)).sort()[0]};
  const baseline = new Set(existing.map(a=>String(a.doi).toLowerCase()));
  const yearDois = new Set(existing.filter(a=>String(a.published_date).startsWith(year+"-")).map(a=>String(a.doi).toLowerCase()));
  console.log("MODE: "+(full?"full-year audit":"incremental with three overlap pages"));
  if (!existing.length) throw new Error("Existing inventory is empty; audit stopped.");
  const chrome = path.join(process.env.ProgramFiles || "C:\\Program Files", "Google", "Chrome", "Application", "chrome.exe");
  const context = await chromium.launchPersistentContext(PROFILE, {
    executablePath: chrome, headless: true, viewport: { width: 1400, height: 1000 },
  });
  try {
    const page = context.pages()[0] || await context.newPage();
    const collected = new Map();
    await openPage(page, 1);
    const bodyText = await page.locator("body").innerText();
    const totalMatch = bodyText.match(new RegExp("\\b" + year + "\\s*\\(([\\d,]+)\\)"));
    const officialTotal = Number(String(totalMatch?.[1] || "").replace(/,/g, ""));
    if (!Number.isInteger(officialTotal) || officialTotal < 1) throw new Error("Official year count unavailable; inventory unchanged.");
    const totalPages = Math.ceil(officialTotal / PAGE_SIZE);
    console.log(config.label + ": official " + year + " count=" + officialTotal + ", pages=" + totalPages);
    let stoppedEarly = false;
    for (let n = 1; n <= totalPages; n++) {
      if (n > 1) await openPage(page, n);
      const rows = await stablePageRows(page, Math.min(PAGE_SIZE, officialTotal - (n - 1) * PAGE_SIZE));
      for (const row of rows) {
        if (!row.published_date.startsWith(year + "-") || collected.has(row.doi))
          throw new Error("Unexpected year or duplicate across pages: " + row.doi + "; inventory unchanged.");
        collected.set(row.doi, row);
        yearDois.add(row.doi);
      }
      console.log(n + "/" + totalPages + " page | unique=" + collected.size);
      if (!full) { const d = JournalStopPolicy.advance(stopState,rows,baseline,SCOPE_START); console.log("POLICY: new="+d.fresh+", newest="+d.newest+", zero_streak="+d.streak); if(d.stop && n<totalPages){if(yearDois.size===officialTotal){stoppedEarly=true;break;} console.log("Official total mismatch: continuing full scan (local union="+yearDois.size+", official="+officialTotal+")");} }
      if (n < totalPages) await page.waitForTimeout(3000);
    }
    if (!stoppedEarly && collected.size !== officialTotal) throw new Error("Official count mismatch; inventory unchanged.");
    const known = new Map(existing.map(a => [String(a.doi).toLowerCase(), a]));
    const missing = [...collected.values()].filter(a => !known.has(a.doi));
    const localOnly = stoppedEarly ? [] : existing.filter(a => String(a.published_date).startsWith(year + "-") && !collected.has(String(a.doi).toLowerCase()));
    console.log((stoppedEarly ? "INCREMENTAL (local-only not checked): official=" : "AUDIT: official=") + officialTotal + ", local year=" + existing.filter(a => String(a.published_date).startsWith(year + "-")).length + ", missing=" + missing.length + ", local-only=" + (stoppedEarly ? "not checked" : localOnly.length));
    for (const row of missing) console.log("MISSING " + row.published_date + " " + row.doi + " " + row.title);
    for (const row of localOnly) console.log("LOCAL_ONLY " + row.published_date + " " + row.doi);
    if (merge) {
      if (localOnly.length) throw new Error("Local-only DOI(s) require review before merge; inventory unchanged.");
      for (const row of collected.values()) known.set(row.doi, row);
      const articles = [...known.values()].sort((a,b) => b.published_date.localeCompare(a.published_date) || b.doi.localeCompare(a.doi));
      const payload = JSON.parse(await fs.readFile(OUTPUT, "utf8"));
      if(payload.collected_at!==previous.collected_at) throw Error("Inventory changed during scan; refusing overwrite.");
      Object.assign(payload, { collected_at: new Date().toISOString(), official_total: officialTotal, official_total_year: year, collection_mode: stoppedEarly ? "date-plus-3-pages" : "full-year-audit", stopped_on_known_doi: false, ...(!stoppedEarly ? {last_full_audit_at:new Date().toISOString()} : {}), article_count: articles.length, articles });
      const temp = OUTPUT + ".audit.tmp";
      await fs.writeFile(temp, JSON.stringify(payload, null, 2) + "\n", "utf8");
      await fs.rename(temp, OUTPUT);
      console.log("MERGED: " + articles.length + " articles, including previous years.");
    } else console.log("READ-ONLY: inventory unchanged.");
  } finally { await context.close(); }
}
run().catch(error => { console.error(error.stack || error.message); process.exitCode = 1; });
