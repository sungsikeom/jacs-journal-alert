import fs from "node:fs/promises";
import { createHash } from "node:crypto";
import os from "node:os";
import path from "node:path";
import process from "node:process";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright-core";
import "../extension/stop-policy.js";
import { assertIncrementalCoverage, assertStableSnapshot, withSnapshotRetry } from "./nature-snapshot-policy.mjs";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const year = String(new Date().getFullYear());
const key = process.argv[2];
const configs = {
  "nature-main": { slug: "nature", output: "nature_articles.json", prefix: "s41586-", label: "Nature" },
  "nature-machine-intelligence": { slug: "natmachintell", output: "nature_machine_intelligence_articles.json", prefix: "s42256-", label: "Nature Machine Intelligence" },
  "nature-chemistry": { slug: "nchem", output: "nature_chemistry_articles.json", prefix: "s41557-", label: "Nature Chemistry", type: "article" },
  "nature": { slug: "ncomms", output: "nature_communications_articles.json", prefix: "s41467-", label: "Nature Communications", type: "article" },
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
const overlapOnly = process.argv.includes("--overlap-only");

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
      article_type: String(item.innerText || "").split("\n").map(s=>s.trim()).find(s=>["Article","Matters Arising","Review Article","Comment","Perspective","Editorial"].includes(s)) || "",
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
      if(config.type==="article" && row.article_type!=="Article") throw Error("Unexpected article type in filtered publisher result: "+row.article_type);
      const doi = normalizeDoi(row.href);
      const publishedDate = parseDate(row.date);
      if (!doi.startsWith(DOI_PREFIX) || !row.title || !publishedDate) continue;
      byDoi.set(doi, { doi, title: row.title, published_date: publishedDate, ...(config.type==="article"?{article_type:"Article",research_article:true}:{}), url: `https://doi.org/${doi}` });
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
  url.searchParams.set("searchType", "journalSearch");
  url.searchParams.set("year", year);
  if (config.type) url.searchParams.set("type", config.type);
  url.searchParams.set("sort", "PubDate");
  url.searchParams.set("page", String(pageNumber));
  const response = await page.goto(url.toString(), { waitUntil: "domcontentloaded", timeout: 120_000 });
  if (!response?.ok()) throw Error("Publisher HTTP " + response?.status() + " on page " + pageNumber);
  const actual = new URL(page.url());
  if (actual.origin !== url.origin || actual.pathname !== url.pathname ||
      actual.searchParams.get("year") !== year ||
      Number(actual.searchParams.get("page") || "1") !== pageNumber ||
      (config.type && actual.searchParams.get("type") !== config.type))
    throw Error("Unexpected search filter or page redirect: " + page.url());
  await page.locator("li.app-article-list-row__item").first().waitFor({ state: "attached", timeout: 120_000 });
}

async function readOfficialTotal(page) {
  const bodyText = await page.locator("body").innerText();
  const match = bodyText.match(new RegExp("\\b" + year + "\\s*\\(([\\d,]+)\\)"));
  const total = Number(String(match?.[1] || "").replace(/,/g, ""));
  if (!Number.isInteger(total) || total < 1) throw Error("Official year count unavailable; inventory unchanged.");
  return total;
}

async function run() {
  const existing = await existingArticles();
  const inventoryRaw = await fs.readFile(OUTPUT,"utf8");
  const inventoryHash = createHash("sha256").update(inventoryRaw).digest("hex");
  const previous = JSON.parse(inventoryRaw);
  const lastAudit = Date.parse(previous.last_full_audit_at || "");
  const full = !overlapOnly && (!daily || !Number.isFinite(lastAudit) || Date.now()-lastAudit>=7*86400000 || previous.official_total_year!==year);
  const stopState = {last_success_date:[previous.collected_at,process.env.JOURNAL_RECHECK_SINCE].filter(Boolean).map(x=>String(x).slice(0,10)).sort()[0]};
  const baseline = new Set(existing.map(a=>String(a.doi).toLowerCase()));
  const yearDois = new Set(existing.filter(a=>a.research_article!==false && String(a.published_date).startsWith(year+"-")).map(a=>String(a.doi).toLowerCase()));
  console.log("MODE: "+(full?"full-year audit":overlapOnly?"targeted overlap recheck; not a full-year audit":"incremental with three overlap pages"));
  if (!existing.length) throw new Error("Existing inventory is empty; audit stopped.");
  const chrome = path.join(process.env.ProgramFiles || "C:\\Program Files", "Google", "Chrome", "Application", "chrome.exe");
  const collected = new Map();
  const firstSeen = new Map();
  const overlaps = new Set();
  const diagnosticPath = path.join(ROOT, "diagnostics", key + "-nature-audit-" + Date.now() + ".json");
  let completedPages = 0;
  let officialTotal = null;
  const resumeIndex = process.argv.indexOf("--resume");
  const resume = resumeIndex >= 0 ? JSON.parse(await fs.readFile(process.argv[resumeIndex+1],"utf8")) : null;
  if (resume) {
    if (resume.schemaVersion !== 2 || resume.status !== "in-progress; not merged" || resume.key !== key || resume.year !== year ||
        resume.inventoryHash !== inventoryHash || resume.full !== full || (resume.scopeType??null)!==(config.type??null) ||
        !Number.isInteger(resume.completedPages) || resume.completedPages < 1 ||
        !Array.isArray(resume.scanned) || resume.scanned.length !== resume.uniqueScanned)
      throw Error("Checkpoint scope, inventory, or mode mismatch; refusing resume.");
    for (const row of resume.scanned) {
      if (normalizeDoi(row.doi) !== row.doi || !row.title || parseDate(row.published_date) !== row.published_date ||
          !row.published_date.startsWith(year+"-") || collected.has(row.doi))
        throw Error("Invalid resumed DOI row.");
      collected.set(row.doi,row); yearDois.add(row.doi);
    }
    for (const [doi,n] of resume.firstSeen) firstSeen.set(doi,n);
    for (const n of resume.overlapPages) overlaps.add(n);
    completedPages=resume.completedPages;
    console.log("RESUMED durable checkpoint at page "+completedPages+"; DOI="+collected.size);
  }
  async function checkpoint(status) {
    await fs.mkdir(path.dirname(diagnosticPath), {recursive:true});
    const temp = diagnosticPath + ".tmp";
    const handle = await fs.open(temp,"w");
    try {
      await handle.writeFile(JSON.stringify({schemaVersion:2,key,full,scopeType:config.type??null,inventoryHash,status,year,officialTotal,completedPages,
        overlapPages:[...overlaps],uniqueScanned:collected.size,scanned:[...collected.values()],firstSeen:[...firstSeen],
        candidates:[...collected.values()].filter(a=>!baseline.has(a.doi))},null,2)+"\n","utf8");
      await handle.sync();
    } finally { await handle.close(); }
    // Keep the previous generation as well as the flushed latest generation.
    await fs.copyFile(diagnosticPath,diagnosticPath+".previous").catch(e=>{if(e.code!=="ENOENT")throw e;});
    await fs.rename(temp,diagnosticPath);
  }
  const context = await chromium.launchPersistentContext(PROFILE, {
    executablePath: chrome, headless: true, viewport: { width: 1400, height: 1000 },
  });
  try {
    const page = context.pages()[0] || await context.newPage();
    await openPage(page, 1);
    officialTotal = await readOfficialTotal(page);
    const totalPages = Math.ceil(officialTotal / PAGE_SIZE);
    if (resume && (resume.officialTotal !== officialTotal || completedPages >= totalPages))
      throw Error("Publisher total changed or checkpoint already finished; refusing resume.");
    console.log(config.label + ": official " + year + " count=" + officialTotal + ", pages=" + totalPages);
    let stoppedEarly = false;
    const headSignature = rows => JSON.stringify(rows.map(row => row.doi).sort());
    const firstRows = await stablePageRows(page, Math.min(PAGE_SIZE, officialTotal));
    const initialHead = headSignature(firstRows);
    for (let n = completedPages + 1; n <= totalPages; n++) {
      if (n > 1) await openPage(page, n);
      let expected = Math.min(PAGE_SIZE, officialTotal - (n - 1) * PAGE_SIZE);
      if (n === totalPages) {
        const currentTotal = await readOfficialTotal(page);
        if (currentTotal !== officialTotal) {
          console.warn("Live official count changed: "+officialTotal+" -> "+currentTotal+"; full audit cannot be certified against the original snapshot.");
          expected = Math.min(PAGE_SIZE, currentTotal - (n-1)*PAGE_SIZE);
          if(expected<1) throw Error("Page no longer exists in current result set.");
        }
      }
      let rows = n === 1 ? firstRows : await stablePageRows(page, expected);
      function validateYear(batch) {
        for (const row of batch) if (!row.published_date.startsWith(year + "-"))
          throw Error("Unexpected publication year: page="+n+", DOI="+row.doi+", date="+row.published_date+", expected="+year);
      }
      validateYear(rows);
      const repeated = rows.filter(row=>collected.has(row.doi));
      if (repeated.length) {
        overlaps.add(n);
        for (const row of repeated) {
          const first = firstSeen.get(row.doi);
          if(first) overlaps.add(first);
          console.warn("PAGE OVERLAP: DOI="+row.doi+", first="+first+", current="+n+", date="+row.published_date);
        }
        // Re-read the same result page once. Keep distinct, validated records from
        // both reads, but do not use an overlapping page as a clean stop candidate.
        await page.waitForTimeout(3000);
        await openPage(page,n);
        const retry = await stablePageRows(page,expected);
        validateYear(retry);
        rows = [...new Map([...rows,...retry].map(row=>[row.doi,row])).values()];
        stopState.zero_streak=0;
      }
      for (const row of rows) {
        if (!firstSeen.has(row.doi)) firstSeen.set(row.doi,n);
        collected.set(row.doi, row);
        yearDois.add(row.doi);
      }
      completedPages=n;
      console.log(n + "/" + totalPages + " page | unique=" + collected.size + " | overlap="+repeated.length);
      await checkpoint("in-progress; not merged");
      if (!full && !repeated.length) {
        const d = JournalStopPolicy.advance(stopState,rows,baseline,SCOPE_START);
        console.log("POLICY: new="+d.fresh+", newest="+d.newest+", zero_streak="+d.streak);
        if(d.stop && n<totalPages){
          if(overlapOnly || (!overlaps.size && yearDois.size===officialTotal)){
            stoppedEarly=true;break;
          }
          console.log("Official total or overlap mismatch: continuing full scan (local union="+yearDois.size+", official="+officialTotal+")");
        }
      } else if (!full) {
        stopState.zero_streak=0;
        console.log("POLICY: overlapping page; clean-page streak reset.");
      }
      else if(full) {
        const fresh=rows.filter(a=>!baseline.has(a.doi)).length;
        console.log("AUDIT PAGE: new="+fresh+", newest="+rows.map(a=>a.published_date).sort().at(-1));
      }
      if (n < totalPages) await page.waitForTimeout(3000);
    }
    // The list may move while we paginate. Verify the total again, and revisit
    // neighborhoods around observed overlaps before declaring a full audit.
    await openPage(page,1);
    const finalTotal=await readOfficialTotal(page);
    assertStableSnapshot(officialTotal, finalTotal, {incremental:overlapOnly && stoppedEarly});
    if (stoppedEarly) {
      const finalRows = await stablePageRows(page, Math.min(PAGE_SIZE, finalTotal));
      assertIncrementalCoverage(finalTotal, yearDois.size, initialHead, headSignature(finalRows));
    }
    if(!stoppedEarly && collected.size<officialTotal && overlaps.size) {
      const revisit=[...new Set([...overlaps].flatMap(n=>[n-1,n,n+1]))].filter(n=>n>=1&&n<=totalPages).sort((a,b)=>a-b);
      for(const n of revisit) {
        await openPage(page,n);
        const rows=await stablePageRows(page,Math.min(PAGE_SIZE,officialTotal-(n-1)*PAGE_SIZE));
        for(const row of rows) {
          if(!row.published_date.startsWith(year+"-"))throw Error("Unexpected publication year on revisit: "+row.doi+" "+row.published_date);
          collected.set(row.doi,row);
        }
        console.log("REVISIT "+n+" | unique="+collected.size);
        if(collected.size>=officialTotal)break;
        await page.waitForTimeout(3000);
      }
      await openPage(page,1);
      if(await readOfficialTotal(page)!==officialTotal)throw Error("Official count changed during revisit; inventory unchanged.");
    }
    if (!stoppedEarly && collected.size !== officialTotal) throw new Error("Official count mismatch: unique="+collected.size+", official="+officialTotal+"; inventory unchanged.");
    if(overlaps.size) console.log("Overlap reconciliation: "+collected.size+" unique DOI(s); initial official total="+officialTotal+".");
    await checkpoint("scan completed; not yet merged");
    const known = new Map(existing.map(a => [String(a.doi).toLowerCase(), a]));
    const missing = [...collected.values()].filter(a => !known.has(a.doi));
    const localOnly = stoppedEarly ? [] : existing.filter(a => a.research_article!==false && String(a.published_date).startsWith(year + "-") && !collected.has(String(a.doi).toLowerCase()));
    console.log((stoppedEarly ? "INCREMENTAL (local-only not checked): official=" : "AUDIT: official=") + finalTotal + ", local year=" + existing.filter(a => a.research_article!==false && String(a.published_date).startsWith(year + "-")).length + ", missing=" + missing.length + ", local-only=" + (stoppedEarly ? "not checked" : localOnly.length));
    console.log("Local union year count="+yearDois.size+", official year count="+finalTotal+", count gap="+(finalTotal-yearDois.size));
    for (const row of missing) console.log("MISSING " + row.published_date + " " + row.doi + " " + row.title);
    for (const row of localOnly) console.log("LOCAL_ONLY " + row.published_date + " " + row.doi);
    if (merge) {
      if (localOnly.length) throw new Error("Local-only DOI(s) require review before merge; inventory unchanged.");
      for (const row of collected.values()) known.set(row.doi, {...known.get(row.doi),...row});
      const articles = [...known.values()].sort((a,b) => b.published_date.localeCompare(a.published_date) || b.doi.localeCompare(a.doi));
      const payload = JSON.parse(await fs.readFile(OUTPUT, "utf8"));
      if(await fs.readFile(OUTPUT,"utf8")!==inventoryRaw) throw Error("Inventory changed during scan; refusing overwrite.");
      Object.assign(payload, { collected_at: new Date().toISOString(), official_total: finalTotal, official_total_year: year, collection_mode: stoppedEarly ? (overlapOnly ? "targeted-overlap-recovery" : "date-plus-3-pages") : "full-year-audit", stopped_on_known_doi: false, ...(!stoppedEarly ? {last_full_audit_at:new Date().toISOString()} : {}), article_count: articles.length, articles });
      if (stoppedEarly && overlapOnly) console.warn("Targeted recheck complete; full-year audit remains pending.");
      const temp = OUTPUT + ".audit.tmp";
      if(key==="nature") payload.research_article_count=articles.filter(a=>a.research_article!==false && String(a.published_date).startsWith(year+"-")).length;
      const handle=await fs.open(temp,"w");
      try { await handle.writeFile(JSON.stringify(payload,null,2)+"\n","utf8"); await handle.sync(); }
      finally { await handle.close(); }
      await fs.rename(temp, OUTPUT);
      console.log("MERGED: " + articles.length + " articles, including previous years.");
    } else console.log("READ-ONLY: inventory unchanged.");
  } catch(error) {
    await checkpoint("failed; inventory unchanged").catch(e=>console.error("Checkpoint failed: "+e.message));
    console.error("Diagnostic candidates: "+diagnosticPath);
    throw error;
  } finally { await context.close(); }
}
withSnapshotRetry(run, {
  attempts: process.argv.includes("--resume") ? 1 : 3,
  onRetry: async(error,attempt)=>{console.warn("INCREMENTAL RETRY "+attempt+"/2: "+error.message+" Restarting at page 1."); await new Promise(resolve=>setTimeout(resolve,1000));}
}).catch(error => { console.error(error.stack || error.message); process.exitCode = 1; });
