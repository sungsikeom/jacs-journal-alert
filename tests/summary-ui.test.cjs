// Exercise the actual summary rendering/loading functions without profile or network side effects.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '..', 'app.js'), 'utf8');
const code = source.split('\n').find(line => line.startsWith('const escapeHtml =')) + '\n'
  + source.slice(source.indexOf('const AI_HEADINGS ='), source.indexOf("aiSettingsButton.addEventListener('click'")) + '\n'
  + source.slice(source.indexOf('async function showSummaryDetail('), source.indexOf("function render(query = ''"));
const doi = '10.1021/acs.jcim.6c00231';
const originalDoi = '10.1021/acs.jcim.5c00123';
const specifications = {
  correction: { title: '정정 공지 요약', source: '정정 공지 원문 확인', basis: 'AI · 공지 원문 기반', headings: ['공지 요약', '정정 내용', '영향 범위'] },
  retraction: { title: '철회 공지 요약', source: '철회 공지 원문 확인', basis: 'AI · 공지 원문 기반', headings: ['공지 요약', '철회 내용', '영향 범위'] },
  editorial: { title: '사설 요약', source: '사설 원문 확인', basis: 'AI · 원문 기반', headings: ['내용 요약', '핵심 내용', '해석 범위'] },
  reply: { title: '답변 글 요약', source: '답변 글 원문 확인', basis: 'AI · 원문 기반', headings: ['내용 요약', '주요 답변', '해석 범위'] },
};
const abstractHeadings = ['요약 및 설명', '문제, 그게 왜 문제인지', '해결방안', '결과', '결과에 대한 해석'];
const review = headings => Object.fromEntries(headings.map(heading => [heading, '원문에서 확인한 내용 <script>unsafe</script>']));

function fixture(type = 'correction', { target = true, pmc = false } = {}) {
  const headings = specifications[type].headings;
  const summary = {
    basis: 'notice_full_text', notice_type: type, headings,
    source_kind: pmc ? 'pmc' : 'publisher',
    source_url: pmc ? 'https://pmc.ncbi.nlm.nih.gov/articles/PMC12345678/' : 'https://pubs.acs.org/doi/' + doi,
    preview: '원문에서 확인한 내용을 설명합니다.',
    ...(target ? { original_doi: originalDoi } : {}),
  };
  return { article: { doi, summary }, detail: { doi, ...summary, review: review(headings) } };
}

function harness(f = fixture()) {
  let returned = f.detail;
  const body = { innerHTML: '', isConnected: true, querySelector: () => ({ addEventListener() {} }) };
  const context = {
    aiFeed: { items: { [doi]: { interesting: false, categories: [] } } },
    profileState: { interesting: {}, notInteresting: {} },
    summaryDetails: new Map(), openSummaryDois: new Set(), articleIndex: new Map([[doi, f.article]]),
    dataStore: { detail: async () => returned },
  };
  vm.createContext(context);
  vm.runInContext(code, context, { filename: 'app.js summary functions' });
  return {
    context, body,
    markup: () => context.aiArticleMarkup(f.article, { review: true, interest: true }),
    load: async (replacement = f.detail) => {
      returned = replacement;
      return context.showSummaryDetail({ dataset: { doi }, querySelector: () => body });
    },
  };
}

test('each full-text type displays its source scope and shared ordered headings', async t => {
  for (const [type, expected] of Object.entries(specifications)) {
    await t.test(type, async () => {
      const f = fixture(type);
      const h = harness(f);
      const html = h.markup();
      for (const text of [expected.title, expected.source, expected.basis, f.article.summary.source_url]) assert(html.includes(text), text);
      assert(html.includes('https://doi.org/' + originalDoi));
      await h.load();
      assert.deepEqual([...h.body.innerHTML.matchAll(/<h4>([^<]+)<\/h4>/g)].map(match => match[1]), expected.headings);
      assert(h.body.innerHTML.includes('&lt;script&gt;unsafe&lt;/script&gt;'));
      assert(!h.body.innerHTML.includes('<script>'));
      assert.equal(h.context.summaryDetails.size, 1);
    });
  }
});

test('original-paper links require an explicit verified target for every type', async t => {
  for (const type of Object.keys(specifications)) {
    await t.test(type, async () => {
      const h = harness(fixture(type, { target: false }));
      assert(!h.markup().includes('https://doi.org/'));
      assert(!h.markup().includes('undefined'));
      await h.load();
      assert.equal(h.context.summaryDetails.size, 1);
    });
  }
  const pmc = harness(fixture('correction', { pmc: true }));
  assert(pmc.markup().includes('https://pmc.ncbi.nlm.nih.gov/articles/PMC12345678/'));
  await pmc.load();
  assert.equal((pmc.body.innerHTML.match(/<h4>/g) || []).length, 3);
});

test('unknown types and malformed catalog heading bounds never render a notice card', async () => {
  for (const change of [
    { notice_type: 'news' }, { notice_type: 'constructor' }, { headings: null },
    { headings: ['내용 요약', '핵심 내용'] }, { headings: ['내용 요약', '핵심 내용', '해석 범위', '추가'] },
    { headings: ['내용 요약', '내용 요약', '해석 범위'] }, { headings: ['내용 요약 ', '핵심 내용', '해석 범위'] },
    { headings: ['가'.repeat(41), '핵심 내용', '해석 범위'] }, { headings: ['', '핵심 내용', '해석 범위'] },
  ]) {
    const f = fixture('editorial');
    Object.assign(f.article.summary, change);
    const h = harness(f);
    assert(h.markup().includes('summary-unavailable'));
    assert(!h.markup().includes('class="paper-summary"'));
    await h.load();
    assert.equal(h.context.summaryDetails.size, 0);
  }
});

test('detail type, basis, target, source and ordered headings must match the catalog', async () => {
  const f = fixture('reply');
  for (const change of [
    { notice_type: 'editorial' }, { basis: 'abstract' }, { original_doi: '10.1021/wrong' },
    { source_kind: 'pmc' }, { source_url: 'https://pubs.acs.org/doi/10.1021/wrong' },
    { headings: [...f.detail.headings].reverse() }, { headings: f.detail.headings.slice(1) },
    { review: { ...f.detail.review, 추가: '추가 항목' } },
    { review: { ...f.detail.review, '내용 요약': '' } },
    { review: { ...f.detail.review, '내용 요약': '가'.repeat(2001) } },
  ]) {
    const h = harness(f);
    await h.load({ ...f.detail, ...change });
    assert.equal(h.context.summaryDetails.size, 0);
    assert(h.body.innerHTML.includes('상세 요약 형식을 확인하지 못했습니다.'));
    assert(h.body.innerHTML.includes('summary-retry'));
  }
});

test('abstract summaries retain five sections and manual classification keeps precedence', async () => {
  const f = {
    article: { doi, summary: { basis: 'abstract', preview: '초록 기반 요약', source_url: 'https://api.crossref.org/works/' + doi } },
    detail: { doi, basis: 'abstract', review: review(abstractHeadings) },
  };
  const h = harness(f);
  assert(h.markup().includes('AI · 검증된 초록 기반'));
  assert(h.markup().includes('AI 분류 · 관심 분야 아님'));
  await h.load();
  assert.deepEqual([...h.body.innerHTML.matchAll(/<h4>([^<]+)<\/h4>/g)].map(match => match[1]), abstractHeadings);
  h.context.profileState.interesting[doi] = true;
  assert(!h.markup().includes('ai-classification'));
  assert(!h.markup().includes('정정 공지 요약'));
});
