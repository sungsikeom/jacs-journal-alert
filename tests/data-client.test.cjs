const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const crypto = require('node:crypto');

const source = fs.readFileSync(path.join(__dirname, '..', 'data-client.js'), 'utf8');
const base = 'https://journal.example/jacs-journal-alert/';
const plain = value => JSON.parse(JSON.stringify(value));
const key = value => typeof value === 'string' ? value : value.url;
const response = (value, status = 200) => new Response(JSON.stringify(value), {
  status, headers: { 'Content-Type': 'application/json' },
});

class MockCache {
  constructor() { this.values = new Map(); this.writes = []; this.deleted = []; }
  async match(url) { return this.values.get(key(url))?.clone(); }
  async put(url, value) { this.writes.push(key(url)); this.values.set(key(url), value.clone()); }
  async keys() { return [...this.values.keys()].map(url => ({ url })); }
  async delete(url) { this.deleted.push(key(url)); return this.values.delete(key(url)); }
  seed(url, value, bytes) {
    const text = JSON.stringify(value);
    this.values.set(key(url), new Response(text, { headers: {
      'Content-Type': 'application/json',
      'X-Journal-Pulse-Bytes': String(bytes ?? Buffer.byteLength(text)),
    } }));
  }
}

function harness(fetcher, cache = new MockCache()) {
  const calls = [];
  const context = {
    module: { exports: {} }, location: { href: base },
    fetch: async (url, options) => { calls.push({ url: String(url), options }); return fetcher(url, options, calls.length); },
    URL, Response, Headers, Request, AbortController, TextEncoder, TextDecoder, TypeError, Error,
    crypto: crypto.webcrypto,
    // Avoid spending wall time on retry backoff while retaining real request deadlines.
    setTimeout: (fn, ms, ...args) => setTimeout(fn, [350, 700].includes(ms) ? 0 : ms, ...args),
    clearTimeout,
    caches: cache ? { open: async () => cache } : undefined,
  };
  vm.runInNewContext(source, context, { filename: 'data-client.js' });
  return { ...context.module.exports, calls, cache };
}

function article(doi, journal = 'JACS', year = '2026') {
  return { doi, title: 'Exact title ' + doi, journal_short: journal,
    published_date: year + '-12-01', url: 'https://doi.org/' + doi, summary_status: 'unavailable' };
}

function asset(rows, prefix = 'catalog') {
  const data = { version: 1, articles: rows };
  const serialized = JSON.stringify(data);
  const sha256 = crypto.createHash('sha256').update(serialized).digest('hex');
  return { data, descriptor: { path: `data/${prefix}.${sha256.slice(0, 24)}.json`, count: rows.length,
    bytes: Buffer.byteLength(serialized), sha256 } };
}

function fixture() {
  const rows = [article('10.1021/a'), article('10.1021/b', 'JACS', '2025'), article('10.1038/c', 'Nat Chem')];
  const full = asset(rows);
  const summary = asset([rows[2]], 'summarized');
  const parts = rows.map(row => asset([row], 'catalogs/part'));
  const manifest = {
    version: 1, articles: [rows[0]], total_count: rows.length, new_count: 1, new_dois: [rows[0].doi],
    journal_counts: { JACS: 2, 'Nat Chem': 1 }, years: ['2026', '2025'],
    catalog: full.descriptor, summaries: summary.descriptor,
    shards: parts.map((part, i) => ({ journal: rows[i].journal_short, year: rows[i].published_date.slice(0, 4), ...part.descriptor })),
  };
  const files = new Map([[base + 'data/bootstrap.json', manifest], ...[full, summary, ...parts].map(a => [base + a.descriptor.path, a.data])]);
  return { rows, full, summary, parts, manifest, files };
}

test('deadline includes the response body, not only receipt of response headers', async () => {
  let bodyStarted = false;
  const api = harness(async (_url, { signal }) => ({
    ok: true,
    json: () => new Promise((_resolve, reject) => {
      bodyStarted = true;
      signal.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')), { once: true });
    }),
  }));
  await assert.rejects(api.requestJSON('/body', { timeoutMs: 15, retries: 0 }), /연결 응답이 늦어지고/);
  assert.equal(bodyStarted, true);
  assert.equal(api.calls.length, 1);
});

test('GET retries only transient HTTP statuses and network failures', async t => {
  for (const failure of [429, 500, 503, 'network']) {
    await t.test(String(failure), async () => {
      const api = harness(async (_url, _options, number) => {
        if (number > 1) return response({ success: true });
        if (failure === 'network') throw new TypeError('Network disconnected');
        return response({ error: 'Transient' }, failure);
      });
      assert.deepEqual(plain(await api.requestJSON('/read', { retries: 1 })), { success: true });
      assert.equal(api.calls.length, 2);
    });
  }
  const badRequest = harness(async () => response({ error: 'Invalid input' }, 400));
  await assert.rejects(badRequest.requestJSON('/bad', { retries: 3 }), /Invalid input/);
  assert.equal(badRequest.calls.length, 1);
  const malformedJSON = harness(async () => new Response('{bad json', { status: 200 }));
  await assert.rejects(malformedJSON.requestJSON('/bad-json', { retries: 3 }));
  assert.equal(malformedJSON.calls.length, 1);
});

test('POST PATCH and DELETE are each attempted once after network or HTTP failure', async t => {
  for (const method of ['POST', 'PATCH', 'DELETE']) {
    for (const network of [false, true]) {
      await t.test(`${method} ${network ? 'network' : 'HTTP'}`, async () => {
        const api = harness(async () => {
          if (network) throw new TypeError('Lost response after request may have committed');
          return response({ error: 'Server unavailable' }, 503);
        });
        await assert.rejects(api.requestJSON('/mutation', { method, retries: 3, body: '{"id":"same"}' }));
        assert.equal(api.calls.length, 1);
        assert.equal(api.calls[0].options.method, method);
      });
    }
  }
});

test('external cancellation is respected without retry', async () => {
  const controller = new AbortController();
  const api = harness(async (_url, { signal }) => new Promise((_resolve, reject) => {
    signal.addEventListener('abort', () => reject(new DOMException('Cancelled', 'AbortError')), { once: true });
  }));
  const pending = api.requestJSON('/cancel', { signal: controller.signal, timeoutMs: 1000, retries: 4 });
  controller.abort();
  await assert.rejects(pending, /Cancelled/);
  assert.equal(api.calls.length, 1);
});

test('a cached bootstrap renders first and survives an offline refresh', async () => {
  const f = fixture();
  const cache = new MockCache();
  cache.seed(base + 'data/bootstrap.json', f.manifest);
  const order = [];
  const api = harness(async () => { order.push('network'); throw new TypeError('Offline'); }, cache);
  const store = new api.Store();
  const result = await store.bootstrap(data => { order.push('cached'); assert.equal(data.total_count, 3); });
  assert.equal(order[0], 'cached');
  assert.equal(result.stale, true);
  assert.equal(result.cached, true);
  assert.equal(result.data.total_count, 3);
  assert.equal(cache.writes.length, 0);
});

test('invalid network bootstrap never replaces the last valid cached bootstrap', async () => {
  const f = fixture();
  const cache = new MockCache();
  cache.seed(base + 'data/bootstrap.json', f.manifest);
  const api = harness(async () => response({ ...f.manifest, years: null }), cache);
  const result = await new api.Store().bootstrap();
  assert.equal(result.stale, true);
  assert.equal(cache.writes.length, 0);
  assert.deepEqual((await (await cache.match(base + 'data/bootstrap.json')).json()).years, ['2026', '2025']);
});

test('invalid cached bootstrap is ignored and invalid fresh data is not cached', async () => {
  const f = fixture();
  const cache = new MockCache();
  cache.seed(base + 'data/bootstrap.json', { ...f.manifest, journal_counts: null });
  const api = harness(async () => response({ version: 1, articles: [] }), cache);
  let callbackCalled = false;
  await assert.rejects(new api.Store().bootstrap(() => { callbackCalled = true; }), /목록 형식/);
  assert.equal(callbackCalled, false);
  assert.equal(cache.writes.length, 0);
});

test('malformed rows and catalog cardinality do not enter the cache', async () => {
  const f = fixture();
  for (const data of [{ version: 1, articles: [{ doi: '10.1/x' }] }, { version: 1, articles: [] }]) {
    const api = harness(async () => response(data));
    const store = new api.Store();
    await assert.rejects(store.load(f.full.descriptor), /완전하지/);
    assert.equal(api.cache.writes.length, 0);
    assert.equal(store.memory.size, 0);
  }
  const api = harness(async () => response(f.full.data));
  assert.equal(api.validRows({ version: 1, articles: [null] }), false);
});

test('truncated cached catalog is replaced by complete network data', async () => {
  const f = fixture();
  const cache = new MockCache();
  cache.seed(base + f.full.descriptor.path, { version: 1, articles: [f.rows[0]] });
  const api = harness(async () => response(f.full.data), cache);
  const data = await new api.Store().load(f.full.descriptor);
  assert.equal(data.articles.length, 3);
  assert.equal(api.calls.length, 1);
  assert.equal(cache.writes.length, 1);
});

test('concurrent identical reads share one request and valid cached data avoids network', async () => {
  const f = fixture();
  let release;
  const barrier = new Promise(resolve => { release = resolve; });
  const api = harness(async () => { await barrier; return response(f.full.data); });
  const store = new api.Store();
  const first = store.load(f.full.descriptor);
  const second = store.load(f.full.descriptor);
  release();
  const results = await Promise.all([first, second]);
  assert.equal(api.calls.length, 1);
  assert.equal(results[0], results[1]);
  assert.equal(store.pending.size, 0);
  await new api.Store().load(f.full.descriptor);
  assert.equal(api.calls.length, 1);
});

test('memory and pending hits still enforce the caller descriptor cardinality', async () => {
  const f = fixture();
  const api = harness(async () => response(f.full.data));
  const store = new api.Store();
  await store.load(f.full.descriptor);
  await assert.rejects(store.load({ ...f.full.descriptor, count: 99 }), /완전하지|형식|count|cardinality/i);

  let release;
  const barrier = new Promise(resolve => { release = resolve; });
  const concurrent = harness(async () => { await barrier; return response(f.full.data); });
  const other = new concurrent.Store();
  const original = other.load(f.full.descriptor);
  const invalid = assert.rejects(other.load({ ...f.full.descriptor, count: 99 }), /완전하지|형식|count|cardinality/i);
  release();
  await Promise.all([original, invalid]);
  assert.equal(concurrent.calls.length, 1);
});

test('public data URLs cannot escape the site directory or include credentials', () => {
  const api = harness(async () => { throw new Error('Should not fetch'); });
  const store = new api.Store();
  for (const escaped of ['https://elsewhere.example/data/a.json', '../private.json', '/private.json', '//elsewhere.example/data/a.json', 'https://user:password@journal.example/jacs-journal-alert/data/a.json']) {
    assert.throws(() => store.url(escaped), /경로/);
  }
  assert.equal(store.url('data/bootstrap.json'), base + 'data/bootstrap.json');
  assert.equal(api.calls.length, 0);
});

test('bootstrap rejects malformed or non-content-addressed catalog descriptors', () => {
  const f = fixture();
  const api = harness(async () => { throw new Error('Should not fetch'); });
  assert.equal(Boolean(api.validBootstrap(f.manifest)), true);
  for (const catalog of [
    { ...f.full.descriptor, path: 'data/catalog.json' },
    { ...f.full.descriptor, path: 'https://elsewhere.example/data/catalog.' + 'a'.repeat(24) + '.json' },
    { ...f.full.descriptor, path: '../data/catalog.' + 'a'.repeat(24) + '.json' },
    { ...f.full.descriptor, count: -1 },
    { ...f.full.descriptor, count: 99 },
  ]) {
    assert.equal(Boolean(api.validBootstrap({ ...f.manifest, catalog })), false);
  }
});

test('unversioned catalog and detail paths cannot enter immutable public cache', async () => {
  const api = harness(async () => { throw new Error('Should not fetch an unversioned asset'); });
  const store = new api.Store();
  for (const path of ['data/catalog.json', 'data/review.json', 'data/catalog.' + 'a'.repeat(24) + '.json?refresh=1']) {
    await assert.rejects(store.load(path), /경로/);
    await assert.rejects(store.load({ path, count: 0, bytes: 100 }), /경로/);
  }
  assert.equal(api.calls.length, 0);
  assert.equal(api.cache.writes.length, 0);
});

test('catalog selects journal/year shards and full or summary feeds exactly', async () => {
  const f = fixture();
  const api = harness(async url => {
    assert.equal(f.files.has(String(url)), true, 'unexpected public request');
    return response(f.files.get(String(url)));
  });
  const store = new api.Store();
  store.manifest = f.manifest;
  assert.deepEqual(plain((await store.catalog({ journals: ['JACS'], year: '2025' })).map(row => row.doi)), [f.rows[1].doi]);
  assert.equal(api.calls.length, 1);
  assert.equal(api.calls[0].url, base + f.parts[1].descriptor.path);
  assert.deepEqual(plain((await store.catalog({ journals: ['No such journal'] })).map(row => row.doi)), []);
  assert.equal(api.calls.length, 1);
  const oneJournal = plain((await store.catalog({ journals: ['JACS'] })).map(row => row.doi).sort());
  assert.deepEqual(oneJournal, [f.rows[0].doi, f.rows[1].doi].sort());
  assert.deepEqual(plain((await store.catalog()).map(row => row.doi)), f.rows.map(row => row.doi));
  assert.deepEqual(plain((await store.catalog({ summaries: true })).map(row => row.doi)), [f.rows[2].doi]);
});

test('large global year uses one full catalog and leaves UI date filtering to caller', async () => {
  const f = fixture();
  f.manifest.shards = Array.from({ length: 9 }, (_, index) => ({ ...f.parts[0].descriptor, journal: 'J' + index, year: '2026' }));
  const api = harness(async () => response(f.full.data));
  const store = new api.Store();
  store.manifest = f.manifest;
  const rows = await store.catalog({ year: '2026' });
  assert.equal(api.calls.length, 1);
  assert.equal(api.calls[0].url, base + f.full.descriptor.path);
  assert.equal(rows.length, 3);
});

test('summary detail accepts the original DOI capitalization and rejects another DOI', async () => {
  const row = article('10.1021/JACS.Example');
  row.summary = { path: 'data/summaries/review.' + 'a'.repeat(24) + '.json' };
  const detail = { version: 1, doi: row.doi, review: { '요약 및 설명': '요약입니다.' }, source_url: row.url };
  const api = harness(async () => response(detail));
  const store = new api.Store();
  assert.equal((await store.detail(row)).doi, row.doi);
  const different = { ...row, doi: '10.1021/other' };
  await assert.rejects(store.detail(different), /완전하지|형식|DOI/i);
});

test('cache quotas evict old public entries while preserving the bootstrap', async () => {
  const cache = new MockCache();
  const f = fixture();
  cache.seed(base + 'data/bootstrap.json', f.manifest);
  for (let index = 0; index < 180; index += 1) cache.seed(base + 'data/old-' + index + '.json', { old: index });
  const api = harness(async () => response(f.full.data), cache);
  await new api.Store().writeCache(base + f.full.descriptor.path, f.full.data);
  assert.ok(cache.values.size <= 180);
  assert.ok(cache.values.has(base + 'data/bootstrap.json'));
  assert.ok(cache.values.has(base + f.full.descriptor.path));
  assert.ok(cache.deleted.length >= 2);

  const largeCache = new MockCache();
  largeCache.seed(base + 'data/bootstrap.json', f.manifest);
  largeCache.seed(base + 'data/large.json', { old: true }, 41 * 1024 * 1024);
  const largeAPI = harness(async () => response(f.full.data), largeCache);
  await new largeAPI.Store().writeCache(base + f.full.descriptor.path, f.full.data);
  assert.equal(largeCache.values.has(base + 'data/large.json'), false);
  assert.equal(largeCache.values.has(base + 'data/bootstrap.json'), true);
});

test('cache unavailable or storage quota error never blocks a successful read', async () => {
  const f = fixture();
  const unavailable = harness(async () => response(f.full.data), null);
  assert.equal((await new unavailable.Store().load(f.full.descriptor)).articles.length, 3);
  const cache = new MockCache();
  cache.put = async () => { throw new Error('Quota exceeded'); };
  const quota = harness(async () => response(f.full.data), cache);
  assert.equal((await new quota.Store().load(f.full.descriptor)).articles.length, 3);
});
