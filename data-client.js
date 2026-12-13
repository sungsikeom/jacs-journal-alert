// Public, versioned site data only. Profile state and comments are never cached here.
(function (root) {
  'use strict';
  const CACHE_NAME = 'journal-pulse-public-v1';
  const MAX_CACHE_FILES = 180;
  const MAX_CACHE_BYTES = 40 * 1024 * 1024;
  const delay = ms => new Promise(resolve => setTimeout(resolve, ms));

  async function requestJSON(url, options = {}) {
    const { timeoutMs = 9000, retries = 1, signal, ...init } = options;
    const attempts = (init.method || 'GET').toUpperCase() === 'GET' ? retries + 1 : 1;
    for (let attempt = 0; attempt < attempts; attempt += 1) {
      const controller = new AbortController();
      let timedOut = false;
      const abort = () => controller.abort();
      if (signal?.aborted) abort();
      signal?.addEventListener('abort', abort, { once: true });
      const timer = setTimeout(() => { timedOut = true; controller.abort(); }, timeoutMs);
      try {
        const response = await fetch(url, { ...init, signal: controller.signal });
        if (!response.ok) {
          const data = await response.json().catch(() => ({}));
          const error = new Error(data.error || `서버 응답을 받지 못했습니다 (${response.status}).`);
          error.status = response.status;
          error.retryable = response.status === 429 || response.status >= 500;
          throw error;
        }
        return await response.json();
      } catch (error) {
        if (signal?.aborted) throw error;
        const retryable = timedOut || error instanceof TypeError || error.retryable;
        if (!retryable || attempt + 1 >= attempts) {
          if (timedOut) throw new Error('연결 응답이 늦어지고 있습니다. 다시 연결해 주세요.');
          throw error;
        }
      } finally {
        clearTimeout(timer);
        signal?.removeEventListener('abort', abort);
      }
      await delay(350 * (attempt + 1));
    }
  }

  function validRows(data) {
    return data?.version === 1 && Array.isArray(data.articles)
      && data.articles.every(row => row && typeof row.doi === 'string' && typeof row.title === 'string'
        && typeof row.journal_short === 'string');
  }

  const validAssetPath = path => typeof path === 'string'
    && /^data\/(?:[a-zA-Z0-9_-]+\/)*[a-zA-Z0-9_-]+\.[a-f0-9]{24}\.json$/.test(path);

  function validDescriptor(descriptor) {
    return descriptor && validAssetPath(descriptor.path)
      && Number.isInteger(descriptor.count) && descriptor.count >= 0
      && Number.isInteger(descriptor.bytes) && descriptor.bytes > 0;
  }

  function validBootstrap(data) {
    return validRows(data) && validDescriptor(data.catalog)
      && Number.isInteger(data.total_count) && data.total_count >= data.articles.length
      && data.catalog.count === data.total_count
      && Array.isArray(data.shards) && data.shards.every(shard => validDescriptor(shard)
        && typeof shard.journal === 'string' && /^20\d{2}$/.test(String(shard.year)))
      && validDescriptor(data.summaries)
      && data.journal_counts && typeof data.journal_counts === 'object'
      && Array.isArray(data.years) && data.years.every(year => /^20\d{2}$/.test(String(year)));
  }

  class Store {
    constructor(base = './') {
      this.base = new URL(base, root.location?.href || 'https://journal-pulse.invalid/');
      this.memory = new Map();
      this.pending = new Map();
      this.manifest = null;
      this.manifestRefresh = null;
    }

    url(path) {
      const url = new URL(path, this.base);
      if (url.username || url.password || url.origin !== this.base.origin || !url.pathname.startsWith(this.base.pathname)) {
        throw new Error('논문 데이터의 경로를 확인하지 못했습니다.');
      }
      return url.href;
    }

    async cache() {
      try { return await root.caches?.open(CACHE_NAME); } catch { return null; }
    }

    async readCache(url, validate) {
      try {
        const data = await (await (await this.cache())?.match(url))?.json();
        return validate(data) ? data : null;
      } catch { return null; }
    }

    async writeCache(url, data) {
      try {
        const cache = await this.cache();
        if (!cache) return;
        const text = JSON.stringify(data);
        const bytes = new TextEncoder().encode(text).byteLength;
        await cache.put(url, new Response(text, { headers: { 'Content-Type': 'application/json', 'X-Journal-Pulse-Bytes': String(bytes) } }));
        const keys = await cache.keys();
        const entries = await Promise.all(keys.map(async key => ({ key,
          bytes: Number((await cache.match(key))?.headers.get('X-Journal-Pulse-Bytes') || 0),
        })));
        let totalBytes = entries.reduce((sum, entry) => sum + entry.bytes, 0);
        let totalFiles = entries.length;
        for (const entry of entries) {
          if (totalBytes <= MAX_CACHE_BYTES && totalFiles <= MAX_CACHE_FILES) break;
          if (new URL(entry.key.url).pathname.endsWith('/bootstrap.json')) continue;
          await cache.delete(entry.key);
          totalBytes -= entry.bytes;
          totalFiles -= 1;
        }
      } catch { /* Storage quota or private browsing must not block reading papers. */ }
    }

    async refreshManifest() {
      if (this.manifestRefresh) return this.manifestRefresh;
      const promise = (async () => {
        const url = this.url('data/bootstrap.json');
        const data = await requestJSON(url, { cache: 'no-cache', timeoutMs: 6500, retries: 1 });
        if (!validBootstrap(data)) throw new Error('논문 목록 형식을 확인하지 못했습니다.');
        this.manifest = data;
        await this.writeCache(url, data);
        return data;
      })().finally(() => {
        if (this.manifestRefresh === promise) this.manifestRefresh = null;
      });
      this.manifestRefresh = promise;
      return promise;
    }

    async bootstrap(onCached = () => {}) {
      const url = this.url('data/bootstrap.json');
      const cached = await this.readCache(url, validBootstrap);
      if (cached) { this.manifest = cached; onCached(cached); }
      try {
        const data = await this.refreshManifest();
        return { data, cached: false, stale: false };
      } catch (error) {
        if (!cached) throw error;
        return { data: cached, cached: true, stale: true, error };
      }
    }

    async load(descriptor, validate = validRows, { cache = 'force-cache' } = {}) {
      const path = typeof descriptor === 'string' ? descriptor : descriptor?.path;
      if (!validAssetPath(path)) throw new Error('논문 데이터 경로를 확인하지 못했습니다.');
      const url = this.url(path);
      const complete = data => validate(data) && (!Number.isInteger(descriptor?.count) || data.articles?.length === descriptor.count);
      const checked = data => {
        if (!complete(data)) throw new Error('논문 데이터가 완전하지 않습니다. 다시 연결해 주세요.');
        return data;
      };
      if (this.memory.has(url)) return checked(this.memory.get(url));
      if (this.pending.has(url)) return this.pending.get(url).then(checked);
      const promise = (async () => {
        const cached = await this.readCache(url, complete);
        if (cached) { this.memory.set(url, cached); return cached; }
        const data = await requestJSON(url, { cache, timeoutMs: 12000, retries: 1 });
        checked(data);
        this.memory.set(url, data);
        await this.writeCache(url, data);
        return data;
      })().finally(() => this.pending.delete(url));
      this.pending.set(url, promise);
      return promise;
    }

    catalogDescriptors(manifest, { journals = [], year = 'all', summaries = false } = {}) {
      if (summaries) return [manifest.summaries];
      if (!journals.length && year === 'all') return [manifest.catalog];
      const shards = manifest.shards.filter(shard => (!journals.length || journals.includes(shard.journal))
        && (year === 'all' || String(shard.year) === year));
      // One large request is cheaper than dozens of separate requests for a global year.
      if (!journals.length && (shards.length > 8 || shards.reduce((sum, shard) => sum + shard.bytes, 0) > manifest.catalog.bytes * 0.8)) {
        return [manifest.catalog];
      }
      return shards;
    }

    async loadCatalog(descriptors, reload = false) {
      const rows = [];
      let cursor = 0;
      let failed = false;
      const worker = async () => {
        while (!failed && cursor < descriptors.length) {
          const descriptor = descriptors[cursor++];
          try {
            rows.push(...(await this.load(descriptor, validRows, { cache: reload ? 'reload' : 'force-cache' })).articles);
          } catch (error) {
            failed = true;
            throw error;
          }
        }
      };
      await Promise.all(Array.from({ length: Math.min(3, descriptors.length) }, worker));
      return rows;
    }

    async catalog(options = {}, onManifest = () => {}) {
      if (!this.manifest) throw new Error('먼저 최근 논문 목록을 불러와 주세요.');
      try {
        return await this.loadCatalog(this.catalogDescriptors(this.manifest, options));
      } catch (error) {
        if (error.status !== 404) throw error;
        // Pages deployments replace content-addressed files. An open tab can
        // still reference a removed file; refresh once and replay the same query.
        // A second 404 propagates rather than starting another refresh loop.
        const fresh = await this.refreshManifest();
        onManifest(fresh);
        return this.loadCatalog(this.catalogDescriptors(fresh, options), true);
      }
    }

    async detail(article) {
      const doi = article.doi.toLowerCase();
      return this.load(article.summary?.path, data => data?.version === 1 && typeof data.doi === 'string' && data.doi.toLowerCase() === doi
        && data.review && typeof data.source_url === 'string');
    }
  }

  root.JournalPulseData = { Store, requestJSON, validRows, validBootstrap };
  if (typeof module !== 'undefined') module.exports = root.JournalPulseData;
})(globalThis);
