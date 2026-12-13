// Isolated integration checks: every remote request is fulfilled by fixtures.
// Build: python scripts/build_site.py --output diagnostics/loading-site
// Run: node tests/browser-loading.mjs --site diagnostics/loading-site --profile-race
// Optional environment: PLAYWRIGHT_MODULE, CHROMIUM_EXECUTABLE.
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import fs from 'node:fs/promises';
import http from 'node:http';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || 'playwright-core');
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const args = process.argv.slice(2);
const option = name => args.includes(name) ? args[args.indexOf(name) + 1] : null;
const site = path.resolve(option('--site') || path.join(root, 'diagnostics/loading-site'));
const reportPath = option('--report');
const profileId = '00000000-0000-4000-8000-000000000101';
const profileName = 'loading-check';
const headings = ['요약 및 설명', '문제, 그게 왜 문제인지', '해결방안', '결과', '결과에 대한 해석'];
const emptyState = { read: {}, interesting: {}, notInteresting: {}, saved: {}, savedGroups: [] };
const readJSON = async name => JSON.parse(await fs.readFile(path.join(site, name), 'utf8'));
const bootstrap = await readJSON('data/bootstrap.json');
const catalog = (await readJSON(bootstrap.catalog.path)).articles;
const summarized = (await readJSON(bootstrap.summaries.path)).articles;
assert(summarized.length, 'Expected actual source-verified summaries in the build');
const latestDois = new Set(bootstrap.articles.map(article => article.doi));
const older = [...catalog].reverse().find(article => !latestDois.has(article.doi) && article.published_date >= '2026-01-01');
const ready = summarized[0];
const report = { checks: [], initial_json_decoded_bytes: null, source_count: bootstrap.total_count, summary_count: summarized.length };
const pass = name => { report.checks.push(name); console.log('PASS: ' + name); };
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));

async function waitFor(check, message, timeout = 25000) {
  const deadline = Date.now() + timeout;
  let lastError;
  while (Date.now() < deadline) {
    try { if (await check()) return; } catch (error) { lastError = error; }
    await pause(50);
  }
  throw new Error(message + (lastError ? ': ' + lastError.message : ''));
}
const cards = page => waitFor(async () => await page.locator('#articles > .article').count() === 50, 'Expected 50 article cards');
const contains = (locator, text, timeout) => waitFor(async () => await locator.count() > 0 && (await locator.textContent({ timeout: 1000 })).includes(text), 'Expected text: ' + text.slice(0, 80), timeout);
const visible = locator => waitFor(() => locator.isVisible(), 'Expected visible element ' + locator);

const mime = { '.html': 'text/html; charset=utf-8', '.js': 'application/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8', '.json': 'application/json; charset=utf-8', '.png': 'image/png' };
const server = http.createServer(async (request, response) => {
  try {
    let pathname = decodeURIComponent(new URL(request.url, 'http://localhost').pathname);
    if (pathname === '/') pathname = '/index.html';
    const filename = path.resolve(site, '.' + pathname);
    if (!filename.startsWith(site + path.sep)) { response.writeHead(403).end(); return; }
    const body = await fs.readFile(filename);
    response.writeHead(200, { 'Content-Type': mime[path.extname(filename)] || 'application/octet-stream', 'Content-Length': body.length });
    response.end(body);
  } catch { response.writeHead(404).end('not found'); }
});
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
const origin = 'http://127.0.0.1:' + server.address().port;

class NetworkFixture {
  requests = [];
  unexpectedExternal = [];
  commentRows = new Map();
  commentsFail = false;
  profileWriteFail = false;
  localDataOffline = false;
  bootstrapFailures = 0;
  commentGate = null;
  gateRequestCount = 0;
  oldProfileNote = false;

  async route(route) {
    const request = route.request();
    const url = new URL(request.url());
    const record = { url: url.href, path: url.pathname, method: request.method() };
    this.requests.push(record);
    if (url.origin === origin) {
      if (url.pathname.includes('/data/') && this.localDataOffline) return route.abort('internetdisconnected');
      if (url.pathname.endsWith('/data/bootstrap.json') && this.bootstrapFailures) {
        this.bootstrapFailures -= 1;
        return route.fulfill({ status: 503, contentType: 'application/json', body: '{"error":"temporary fixture failure"}' });
      }
      return route.continue();
    }
    if (url.hostname === 'journal-pulse-comments.sungsikeom886704.chatgpt.site') {
      const headers = { 'Access-Control-Allow-Origin': origin, 'Access-Control-Allow-Methods': 'GET, POST, PUT, PATCH, DELETE, OPTIONS', 'Access-Control-Allow-Headers': 'Content-Type, X-Comment-Owner, X-Profile-Owner' };
      const reply = (status, body) => route.fulfill({ status, headers, contentType: 'application/json', body: JSON.stringify(body) });
      if (request.method() === 'OPTIONS') return route.fulfill({ status: 204, headers });
      if (url.pathname === '/api/comments') {
        const doi = (url.searchParams.get('doi') || '').toLowerCase();
        record.doi = doi;
        if (request.method() !== 'GET') return reply(503, { error: 'fixture rejected comment write' });
        if (!doi) return reply(400, { error: 'unfiltered comments forbidden in this test' });
        let rows = [...(this.commentRows.get(doi) || [])];
        if (this.commentGate) {
          const gate = this.commentGate;
          this.commentGate = null;
          this.gateRequestCount += 1;
          await gate;
          if (this.oldProfileNote) rows = [{ id: 'old-profile-fixture', doi, author: 'A000001', text: 'OLD_PROFILE_RESPONSE_MUST_NOT_APPEAR', mine: true }];
        }
        return this.commentsFail ? reply(503, { error: 'fixture comments offline' }) : reply(200, { comments: rows });
      }
      if (url.pathname === '/api/profile-state') {
        return request.method() !== 'GET' && this.profileWriteFail ? reply(503, { error: 'fixture profile write failed' }) : reply(200, { state: emptyState });
      }
    }
    this.unexpectedExternal.push(url.href);
    return route.abort('blockedbyclient');
  }
  paths() { return this.requests.map(request => request.path); }
  count(suffix, method = 'GET') { return this.requests.filter(request => request.path.endsWith(suffix) && request.method === method).length; }
}

async function newPage(browser, aiReview = true) {
  const context = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const fixture = new NetworkFixture();
  await context.route('**/*', route => fixture.route(route));
  const storage = {
    'journalPulseProfile:v1': { id: profileId, name: profileName },
    ['journalPulseState:v1:' + profileId]: emptyState,
    'journalPulseProfileIndex:v1': { [profileName]: profileId },
    ['journalPulseAISettings:v1:' + profileName]: { review: aiReview, interest: false },
    ['journalPulseProfileStateMigrated:v2:' + profileId]: '2026-12-13T00:00:00Z',
    ['journalPulseCommentsMigrated:v2:' + profileId]: '2026-12-13T00:00:00Z',
    ['journalPulseCommentOwnerMigrated:v3:' + profileId]: '2026-12-13T00:00:00Z',
  };
  await context.addInitScript(values => {
    if (!sessionStorage.getItem('loading-fixture-initialized')) {
      for (const [key, value] of Object.entries(values)) localStorage.setItem(key, typeof value === 'string' ? value : JSON.stringify(value));
      sessionStorage.setItem('loading-fixture-initialized', 'yes');
    }
  }, storage);
  const page = await context.newPage();
  page.on('dialog', dialog => dialog.accept());
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  return { context, page, fixture, errors };
}
function clean({ fixture, errors }) {
  assert.deepEqual(errors, [], 'Browser script error');
  assert.deepEqual(fixture.unexpectedExternal, [], 'Unexpected external requests');
  assert(!fixture.requests.some(request => request.path === '/api/comments' && request.doi === ''), 'Unfiltered comments download');
}
async function visit(test) { await test.page.goto(origin, { waitUntil: 'domcontentloaded' }); await cards(test.page); }

let browser;
try {
  browser = await chromium.launch({ executablePath: process.env.CHROMIUM_EXECUTABLE || undefined, headless: true });
  // Small first entry followed by complete, intentional search.
  let test = await newPage(browser);
  await visit(test);
  assert(!test.fixture.paths().includes('/data/articles.json'));
  assert(!test.fixture.paths().includes('/data/ai_reviews.json'));
  assert(!test.fixture.requests.some(request => request.path === '/api/comments'));
  assert(!test.fixture.paths().includes('/' + bootstrap.catalog.path));
  report.initial_json_decoded_bytes = await test.page.evaluate(() => performance.getEntriesByType('resource').filter(entry => entry.name.includes('/data/')).reduce((sum, entry) => sum + entry.decodedBodySize, 0));
  assert(report.initial_json_decoded_bytes < 750000);
  pass('cold entry renders50 without full feeds or comments');
  await test.page.locator('#search').fill(older.doi);
  await waitFor(async () => await test.page.locator('#articles > .article').count() === 1, 'Older DOI search did not return exactly one article');
  await contains(test.page.locator('#articles'), older.title);
  assert(test.fixture.paths().includes('/' + bootstrap.catalog.path));
  pass('global DOI search includes articles outside bootstrap');
  clean(test); await test.context.close();

  // A journal filter uses its own catalog shards.
  test = await newPage(browser); await visit(test);
  const journal = bootstrap.shards.some(shard => shard.journal === 'JCTC') ? 'JCTC' : bootstrap.shards[0].journal;
  const button = test.page.locator('.journal-filter[data-journal="' + journal + '"]');
  if (!await button.isVisible()) await button.locator('xpath=ancestor::details').locator('summary').click();
  await button.click();
  await contains(test.page.locator('#articles .article-journal').first(), journal);
  await waitFor(() => bootstrap.shards.some(shard => shard.journal === journal && test.fixture.paths().includes('/' + shard.path)), 'Expected selected journal shard request');
  await contains(test.page.locator('#result-summary'), bootstrap.shards.filter(shard => shard.journal === journal).reduce((count, shard) => count + shard.count, 0).toLocaleString('ko-KR') + '편');
  assert(!test.fixture.paths().includes('/' + bootstrap.catalog.path));
  assert(bootstrap.shards.some(shard => shard.journal === journal && test.fixture.paths().includes('/' + shard.path)));
  pass('journal selection fetches matching shards without global catalog');
  clean(test); await test.context.close();

  // Summary previews do not depend on comment responses or full review bodies.
  test = await newPage(browser); test.fixture.commentsFail = true; await visit(test);
  await test.page.locator('[data-filter="summary"]').click();
  const section = test.page.locator('.paper-summary[data-doi="' + ready.doi + '"]');
  await visible(section); await contains(section, ready.summary.preview);
  assert.equal(test.fixture.count('/' + ready.summary.path), 0);
  await section.locator('details.summary-details > summary').click();
  await waitFor(async () => await section.locator('.summary-detail-body h4').count() === 5, 'Full review detail did not load');
  assert.equal(test.fixture.count('/' + ready.summary.path), 1);
  await section.locator('details.summary-details > summary').click();
  await section.locator('details.summary-details > summary').click();
  assert.equal(test.fixture.count('/' + ready.summary.path), 1);
  await test.page.locator('.comment-toggle[data-doi="' + ready.doi + '"]').click();
  await visible(test.page.locator('.comments-retry[data-doi="' + ready.doi + '"]'));
  await visible(section);
  pass('verified summary survives comment outage; full review is lazy and cached');
  test.fixture.commentsFail = false;
  test.fixture.commentRows.set(ready.doi, [
    { id: 'manual-note', doi: ready.doi, author: 'A000002', text: 'MANUAL_NOTE_REMAINS_VISIBLE', mine: false },
    { id: ready.ai?.comment_id || 'ai-note', doi: ready.doi, author: 'A000003', kind: 'ai-review', text: 'AI 생성 리뷰 · 검증된 초록 기반\n\n' + headings.map(heading => heading + '\n기존 AI 리뷰입니다.').join('\n\n') + '\n\n출처: ' + ready.summary.source_url, mine: false },
  ]);
  await test.page.reload({ waitUntil: 'domcontentloaded' }); await cards(test.page);
  await test.page.locator('[data-filter="summary"]').click(); await visible(section);
  await test.page.locator('.comment-toggle[data-doi="' + ready.doi + '"]').click();
  await contains(test.page.locator('#articles'), 'MANUAL_NOTE_REMAINS_VISIBLE');
  await visible(section);
  assert.equal(await test.page.locator('.ai-generated-comment').count(), 0, 'Duplicate review comment');
  pass('manual comment preserved without suppressing or duplicating summary');
  await test.page.setViewportSize({ width: 390, height: 844 });
  await section.scrollIntoViewIfNeeded();
  await test.page.waitForFunction(() => document.documentElement.scrollWidth <= window.innerWidth);
  const screenshot = path.join(root, 'diagnostics/loading-mobile.png');
  await fs.mkdir(path.dirname(screenshot), { recursive: true });
  await test.page.screenshot({ path: screenshot });
  report.mobile_screenshot = screenshot;
  pass('390px mobile summary view has no horizontal overflow');
  await test.page.setViewportSize({ width: 1280, height: 900 });
  test.fixture.profileWriteFail = true;
  const writesBefore = test.fixture.count('/api/profile-state', 'PATCH');
  await test.page.locator('#articles .read-toggle').first().check();
  await waitFor(() => test.fixture.count('/api/profile-state', 'PATCH') > writesBefore, 'Expected profile PATCH');
  await waitFor(async () => await test.page.locator('#articles .read-toggle').first().isEnabled() && !await test.page.locator('#articles .read-toggle').first().isChecked(), 'Failed mutation was not restored');
  await pause(400);
  assert.equal(test.fixture.count('/api/profile-state', 'PATCH') - writesBefore, 1);
  pass('failed profile mutation is not retried');
  clean(test); await test.context.close();

  test = await newPage(browser, false); await visit(test);
  await test.page.locator('[data-filter="summary"]').click(); await cards(test.page);
  await contains(test.page.locator('#ai-settings-button'), 'OFF');
  assert.equal(await test.page.locator('.summary-details').count(), 0);
  assert(!test.fixture.requests.some(request => request.path.startsWith('/data/summaries/')));
  pass('explicit review OFF is preserved');
  clean(test); await test.context.close();

  test = await newPage(browser); test.fixture.bootstrapFailures = 1; await visit(test);
  assert.equal(test.fixture.count('/data/bootstrap.json'), 2);
  pass('transient bootstrap GET failure retries once');
  await test.page.waitForFunction(() => 'caches' in window && caches.match(new URL('data/bootstrap.json', location.href).href).then(Boolean));
  test.fixture.localDataOffline = true;
  await test.page.reload({ waitUntil: 'domcontentloaded' }); await cards(test.page);
  await visible(test.page.locator('#connection-message'));
  pass('cached recent articles survive data connection failure');
  clean(test); await test.context.close();

  if (args.includes('--profile-race')) {
    test = await newPage(browser); await visit(test);
    await test.page.locator('[data-filter="summary"]').click();
    await visible(test.page.locator('.paper-summary[data-doi="' + ready.doi + '"]'));
    let release;
    test.fixture.commentGate = new Promise(resolve => { release = resolve; });
    test.fixture.oldProfileNote = true;
    await test.page.locator('.comment-toggle[data-doi="' + ready.doi + '"]').click();
    await waitFor(() => test.fixture.gateRequestCount === 1, 'Expected delayed comment request');
    await test.page.locator('#profile-reset').click();
    await test.page.locator('#profile-name').fill('loading-check-second-profile');
    await test.page.locator('#profile-submit').click();
    release(); await pause(400);
    assert(!(await test.page.locator('#articles').textContent()).includes('OLD_PROFILE_RESPONSE_MUST_NOT_APPEAR'));
    pass('delayed previous-profile comments are ignored');
    clean(test); await test.context.close();
  }
  if (reportPath) { await fs.mkdir(path.dirname(reportPath), { recursive: true }); await fs.writeFile(reportPath, JSON.stringify(report, null, 2) + '\n'); }
  console.log(JSON.stringify(report, null, 2));
} catch (error) {
  console.error(error.stack || error);
  process.exitCode = 1;
} finally {
  await browser?.close();
  await new Promise(resolve => server.close(resolve));
}
