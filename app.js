const container = document.querySelector('#articles');
const empty = document.querySelector('#empty');
const search = document.querySelector('#search');
const loadMore = document.querySelector('#load-more');
const yearFilter = document.querySelector('#year-filter');
const monthFilter = document.querySelector('#month-filter');
const profileGate = document.querySelector('#profile-gate');
const profileForm = document.querySelector('#profile-form');
const profileName = document.querySelector('#profile-name');
const profileReset = document.querySelector('#profile-reset');
const profileTitle = document.querySelector('#profile-title');
const profileDescription = document.querySelector('#profile-description');
const profileSubmit = document.querySelector('#profile-submit');
const profileCancel = document.querySelector('#profile-cancel');
const savedLibraryButton = document.querySelector('#saved-library-button');
const savedCount = document.querySelector('#saved-count');
const savedLibraryDialog = document.querySelector('#saved-library-dialog');
const savedLibraryClose = document.querySelector('#saved-library-close');
const savedLibrarySummary = document.querySelector('#saved-library-summary');
const savedGroupFilters = document.querySelector('#saved-group-filters');
const savedLibraryArticles = document.querySelector('#saved-library-articles');
const savedLibraryEmpty = document.querySelector('#saved-library-empty');
const saveDialog = document.querySelector('#save-dialog');
const saveArticleForm = document.querySelector('#save-article-form');
const saveArticleTitle = document.querySelector('#save-article-title');
const saveGroupOptions = document.querySelector('#save-group-options');
const newGroupName = document.querySelector('#new-group-name');
const saveFeedback = document.querySelector('#save-feedback');
const saveDialogClose = document.querySelector('#save-dialog-close');
const saveDialogCancel = document.querySelector('#save-dialog-cancel');
const saveDialogSubmit = document.querySelector('#save-dialog-submit');
const removeSavedArticle = document.querySelector('#remove-saved-article');
const scopeFilterButtons = [...document.querySelectorAll('.scope-filter')];
const journalFilters = document.querySelector('.journal-filters');
const journalGroupList = journalFilters.querySelector('.journal-group-list');
const journalSelectionCount = journalFilters.querySelector('.journal-selection-count');
const journalCategoryLabels = {
  Chemistry: '화학',
  'Computational chemistry': '계산화학',
  Energy: '에너지',
  Materials: '재료과학',
  Physics: '물리',
  'Optics and electronics': '광학·전자',
  'Machine learning': '머신러닝·AI',
  Multidisciplinary: '종합과학',
};
let journalNames = [];
let journalMetadata = {};
let journalGroupMode = 'publisher';
const publicationCutoff = article => article.journal_short === 'JACS' ? '2025-01-01' : '2026-01-01';
const pageSize = 50;
const PROFILE_KEY = 'journalPulseProfile:v1';
const PROFILE_STATE_PREFIX = 'journalPulseState:v1:';
const PROFILE_INDEX_KEY = 'journalPulseProfileIndex:v1';
const COMMENTS_API_URL = 'https://journal-pulse-comments.sungsikeom886704.chatgpt.site/api/comments';
const PROFILE_STATE_API_URL = 'https://journal-pulse-comments.sungsikeom886704.chatgpt.site/api/profile-state';
const COMMENT_MIGRATION_PREFIX = 'journalPulseCommentsMigrated:v2:';
const COMMENT_OWNERSHIP_MIGRATION_PREFIX = 'journalPulseCommentOwnerMigrated:v3:';
const PROFILE_STATE_MIGRATION_PREFIX = 'journalPulseProfileStateMigrated:v2:';
let payload = { articles: [], new_dois: [] };
let activeFilter = 'all';
const activeJournals = new Set();
let activeYear = 'all';
let activeMonth = 'all';
let visibleCount = pageSize;
let activeProfile = null;
let profileState = { read: {}, interesting: {}, notInteresting: {}, saved: {}, savedGroups: [], comments: {} };
let sharedComments = {};
let sharedCommentsReady = false;
let aiFeed = {items: {}, last_run: null};
let aiFeedAvailable = false;
let profileStateMutationVersion = 0;
let profileStateSyncPromise = null;
let profileStateSyncProfileId = null;
let activeSaveDoi = null;
let activeSavedGroup = 'all';

const escapeHtml = value => String(value ?? '').replace(/[&<>'"]/g, char => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', "'": '&#39;', '"': '&quot;' }[char]));
const journalDisplayName = value => ({ 'Nat Commun': 'Nat Commun', 'J. Comput. Chem.': 'JCC', 'Angew. Chem. Int. Ed.': 'Angew.' }[value] || value);
const articleDateLabel = article => {
  const date = article?.published_date || 'Publication date pending';
  return article?.date_note ? `${article.date_source === 'rsc-issue' ? date : String(date).slice(0, 4)} · ${article.date_note}` : date;
};
const articleSortDate = article => article?.date_note && article?.indexed_at
  ? String(article.indexed_at).slice(0, 10)
  : String(article?.published_date || '');
const profileStateKey = id => `${PROFILE_STATE_PREFIX}${id}`;

function normalizeProfileId(value) {
  return String(value || '').trim().normalize('NFKC').toLocaleLowerCase('ko-KR');
}

const AI_SETTINGS_PREFIX = 'journalPulseAISettings:v1:';
const aiSettingsDialog = document.querySelector('#ai-settings-dialog');
const aiReviewCheckbox = document.querySelector('#ai-show-review');
const aiInterestCheckbox = document.querySelector('#ai-show-interest');
const aiSettingsButton = document.querySelector('#ai-settings-button');
const AI_HEADINGS = ['요약 및 설명', '문제, 그게 왜 문제인지', '해결방안', '결과', '결과에 대한 해석'];

function aiSettings() {
  if (!activeProfile) return {review: false, interest: false};
  try {
    const saved = JSON.parse(localStorage.getItem(AI_SETTINGS_PREFIX + normalizeProfileId(activeProfile.name)) || '{}');
    return {review: saved.review === true, interest: saved.interest === true};
  } catch { return {review: false, interest: false}; }
}
function saveAISettings() {
  if (!activeProfile) return;
  localStorage.setItem(AI_SETTINGS_PREFIX + normalizeProfileId(activeProfile.name), JSON.stringify({review: aiReviewCheckbox.checked, interest: aiInterestCheckbox.checked}));
  updateAISettingsButton();
  render(search.value);
}
function updateAISettingsButton() {
  aiSettingsButton.textContent = aiSettings().review ? '설정 · AI 리뷰 ON' : '설정 · AI 리뷰 OFF';
}
function updateAIStatus() {
  const r = aiFeed.last_run;
  document.querySelector('#ai-review-status').textContent = r
    ? '최근 리뷰 점검: ' + new Date(r.at).toLocaleString('ko-KR') + ' · 생성 ' + r.reviews + '편 · 보류 ' + r.pending + '편 · 오류 ' + (r.failed || []).length + '건'
    : aiFeedAvailable ? '아직 자동 리뷰 실행 기록이 없습니다.' : '자동 리뷰 데이터를 불러오지 못했습니다.';
}
function aiArticleMarkup(article, comments) {
  if (!sharedCommentsReady) return '';
  const settings = aiSettings();
  const entry = aiFeed.items?.[String(article.doi).toLowerCase()];
  if (!entry) return '';
  const manual = Boolean(profileState.interesting?.[article.doi] || profileState.notInteresting?.[article.doi]);
  const classification = settings.interest && !manual
    ? '<p class="ai-classification">' + (entry.interesting ? 'AI 관심 분야 · ' + escapeHtml((entry.categories || []).join(', ')) : 'AI 분류 · 관심 분야 아님') + '</p>'
    : '';
  const review = settings.review && entry.review && !commentsFor(article.doi).length
    ? '<details class="ai-review"><summary>AI 간단 리뷰 · 검증된 초록 기반</summary>' + AI_HEADINGS.map(h => '<section><h4>' + escapeHtml(h) + '</h4><p>' + escapeHtml(entry.review[h]) + '</p></section>').join('') + '<p class="ai-review-note">AI 생성 리뷰 · <a href="' + escapeHtml(entry.source_url) + '" target="_blank" rel="noopener noreferrer">초록 출처</a></p></details>'
    : '';
  return classification + review;
}
aiSettingsButton.addEventListener('click', () => {
  if (!activeProfile) return;
  const settings = aiSettings();
  aiReviewCheckbox.checked = settings.review;
  aiInterestCheckbox.checked = settings.interest;
  document.querySelector('#ai-settings-profile').textContent = '현재 아이디: ' + activeProfile.name;
  updateAIStatus();
  aiSettingsDialog.showModal();
});
aiReviewCheckbox.addEventListener('change', saveAISettings);
aiInterestCheckbox.addEventListener('change', saveAISettings);
document.querySelector('#ai-settings-close').addEventListener('click', () => aiSettingsDialog.close());
document.querySelector('#ai-settings-done').addEventListener('click', () => aiSettingsDialog.close());
fetch('./data/ai_reviews.json', {cache: 'no-store'})
  .then(r => { if (!r.ok) throw new Error('AI feed unavailable'); return r.json(); })
  .then(data => {
    if (data.version !== 1 || !data.items || typeof data.items !== 'object') throw new Error('Invalid AI feed');
    aiFeed = data; aiFeedAvailable = true; updateAIStatus(); render(search.value);
  })
  .catch(() => { aiFeedAvailable = false; updateAIStatus(); });

function profileAuthor(value) {
  let hash = 2166136261;
  for (const byte of new TextEncoder().encode(normalizeProfileId(value))) {
    hash ^= byte;
    hash = Math.imul(hash, 16777619);
  }
  hash ^= hash >>> 16;
  return `A${String((hash >>> 0) % 1000000).padStart(6, '0')}`;
}

function commentOwnerCredential(value = activeProfile?.name) {
  const bytes = new TextEncoder().encode(normalizeProfileId(value));
  let binary = '';
  for (const byte of bytes) binary += String.fromCharCode(byte);
  const encoded = btoa(binary).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
  return encoded ? `profile-v1:${encoded}`.padEnd(32, '_') : '';
}

function ensureCommentIdentity() {
  if (!activeProfile) return;
  activeProfile.author = profileAuthor(activeProfile.name);
  localStorage.setItem(PROFILE_KEY, JSON.stringify(activeProfile));
}

function openProfileEditor() {
  if (!activeProfile) return;
  profileTitle.textContent = '아이디 재설정';
  profileDescription.textContent = '새 아이디를 입력하면 살펴봄·관심·저장 기록과 댓글 권한이 해당 아이디로 전환됩니다.';
  profileSubmit.textContent = '아이디 적용';
  profileCancel.hidden = false;
  profileName.value = activeProfile.name;
  profileGate.hidden = false;
  requestAnimationFrame(() => {
    profileName.focus();
    profileName.select();
  });
}

function closeProfileEditor() {
  if (!activeProfile) return;
  profileGate.hidden = true;
  profileName.value = '';
}

function loadProfile() {
  try {
    const profile = JSON.parse(localStorage.getItem(PROFILE_KEY) || 'null');
    if (!profile?.id || !profile.name) return false;
    activeProfile = profile;
    ensureCommentIdentity();
    profileState = JSON.parse(localStorage.getItem(profileStateKey(profile.id)) || '{"read":{},"interesting":{},"notInteresting":{}}');
    profileState.notInteresting ||= {};
    profileState.saved ||= {};
    profileState.savedGroups = Array.isArray(profileState.savedGroups) ? profileState.savedGroups : [];
    profileState.comments ||= {};
    return true;
  } catch { return false; }
}

function saveProfileState() {
  localStorage.setItem(PROFILE_KEY, JSON.stringify(activeProfile));
  localStorage.setItem(profileStateKey(activeProfile.id), JSON.stringify(profileState));
  const index = JSON.parse(localStorage.getItem(PROFILE_INDEX_KEY) || '{}');
  index[normalizeProfileId(activeProfile.name)] = activeProfile.id;
  localStorage.setItem(PROFILE_INDEX_KEY, JSON.stringify(index));
}

function commentsFor(doi) {
  return sharedComments[String(doi || '').toLowerCase()] || [];
}

async function commentRequest(method = 'GET', body = null, owner = commentOwnerCredential()) {
  const headers = {};
  if (body) headers['Content-Type'] = 'application/json';
  if (owner) headers['X-Comment-Owner'] = owner;
  const response = await fetch(COMMENTS_API_URL, {
    method,
    headers,
    body: body ? JSON.stringify(body) : null,
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.error || '댓글 서버에 연결하지 못했습니다.');
  return data;
}

async function profileStateRequest(method = 'GET', body = null, owner = commentOwnerCredential()) {
  const headers = {};
  if (body) headers['Content-Type'] = 'application/json';
  if (owner) headers['X-Profile-Owner'] = owner;
  const response = await fetch(PROFILE_STATE_API_URL, {
    method,
    headers,
    body: body ? JSON.stringify(body) : null,
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.error || '프로필 설정 서버에 연결하지 못했습니다.');
  return data;
}

function profileStatePayload() {
  return {
    read: Object.fromEntries(Object.entries(profileState.read || {}).filter(([, value]) => value === true)),
    interesting: Object.fromEntries(Object.entries(profileState.interesting || {}).filter(([, value]) => value === true)),
    notInteresting: Object.fromEntries(Object.entries(profileState.notInteresting || {}).filter(([, value]) => value === true)),
    saved: profileState.saved || {},
    savedGroups: profileState.savedGroups || [],
  };
}

function replaceProfileState(remoteState) {
  profileState = {
    read: remoteState?.read && typeof remoteState.read === 'object' ? remoteState.read : {},
    interesting: remoteState?.interesting && typeof remoteState.interesting === 'object' ? remoteState.interesting : {},
    notInteresting: remoteState?.notInteresting && typeof remoteState.notInteresting === 'object' ? remoteState.notInteresting : {},
    saved: remoteState?.saved && typeof remoteState.saved === 'object' ? remoteState.saved : {},
    savedGroups: Array.isArray(remoteState?.savedGroups) ? remoteState.savedGroups : [],
    comments: profileState.comments || {},
  };
  saveProfileState();
  updateSavedCount();
  if (savedLibraryDialog.open) renderSavedLibrary();
}

function setProfileFlag(group, doi, value) {
  profileState[group] ||= {};
  if (value) profileState[group][doi] = true;
  else delete profileState[group][doi];
}

async function persistProfileArticleState(doi, patch) {
  const data = await profileStateRequest('PATCH', { doi, ...patch });
  if (!data.article) throw new Error('저장된 프로필 설정을 확인하지 못했습니다.');
  setProfileFlag('read', doi, data.article.read);
  setProfileFlag('interesting', doi, data.article.interesting);
  setProfileFlag('notInteresting', doi, data.article.notInteresting);
  if (Object.prototype.hasOwnProperty.call(data.article, 'savedGroupId')) {
    profileState.saved ||= {};
    if (data.article.savedGroupId) profileState.saved[doi] = data.article.savedGroupId;
    else delete profileState.saved[doi];
  }
  saveProfileState();
  updateSavedCount();
  return data.article;
}

function syncProfileState() {
  if (!activeProfile) return Promise.resolve(false);
  const profileId = activeProfile.id;
  if (profileStateSyncPromise && profileStateSyncProfileId === profileId) return profileStateSyncPromise;
  const owner = commentOwnerCredential();
  const mutationVersion = profileStateMutationVersion;
  const syncPromise = (async () => {
    const migrationKey = `${PROFILE_STATE_MIGRATION_PREFIX}${profileId}`;
    const data = localStorage.getItem(migrationKey)
      ? await profileStateRequest('GET', null, owner)
      : await profileStateRequest('POST', { state: profileStatePayload() }, owner);
    if (!localStorage.getItem(migrationKey)) localStorage.setItem(migrationKey, new Date().toISOString());
    if (activeProfile?.id !== profileId || profileStateMutationVersion !== mutationVersion) return false;
    replaceProfileState(data.state);
    render(search.value);
    return true;
  })().catch(error => {
    console.error('Profile state unavailable:', error);
    return false;
  }).finally(() => {
    if (profileStateSyncPromise === syncPromise) {
      profileStateSyncPromise = null;
      profileStateSyncProfileId = null;
    }
  });
  profileStateSyncPromise = syncPromise;
  profileStateSyncProfileId = profileId;
  return syncPromise;
}

function indexSharedComments(comments) {
  sharedComments = {};
  for (const comment of comments || []) {
    const doi = String(comment.doi || '').toLowerCase();
    if (!doi) continue;
    (sharedComments[doi] ||= []).push(comment);
  }
}

function legacyCommentsForMigration() {
  const rows = [];
  let normalized = false;
  for (const [doi, saved] of Object.entries(profileState.comments || {})) {
    const comments = Array.isArray(saved) ? saved : typeof saved === 'string' && saved.trim() ? [{ text: saved.trim() }] : [];
    const prepared = comments.filter(comment => String(comment?.text || '').trim()).map(comment => {
      const id = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(comment.id || '') ? comment.id : crypto.randomUUID();
      if (id !== comment.id) normalized = true;
      return { ...comment, id, author: /^A\d{6}$/.test(comment.author || '') ? comment.author : activeProfile.author, text: String(comment.text).trim() };
    });
    profileState.comments[doi] = prepared;
    prepared.forEach(comment => rows.push({ id: comment.id, doi, author: comment.author, text: comment.text }));
  }
  if (normalized) saveProfileState();
  return rows;
}

async function migrateLocalComments() {
  if (!activeProfile) return false;
  const migrationKey = `${COMMENT_MIGRATION_PREFIX}${activeProfile.id}`;
  if (localStorage.getItem(migrationKey)) return false;
  const comments = legacyCommentsForMigration();
  for (const comment of comments) await commentRequest('POST', comment);
  localStorage.setItem(migrationKey, new Date().toISOString());
  return comments.length > 0;
}

async function migrateCommentOwnership() {
  if (!activeProfile?.commentSecret) return false;
  const migrationKey = `${COMMENT_OWNERSHIP_MIGRATION_PREFIX}${activeProfile.id}`;
  if (localStorage.getItem(migrationKey)) return false;
  const previousOwner = activeProfile.commentSecret;
  const data = await commentRequest('PUT', { owner: commentOwnerCredential(), author: activeProfile.author }, previousOwner);
  localStorage.setItem(migrationKey, new Date().toISOString());
  delete activeProfile.commentSecret;
  saveProfileState();
  return Number(data.migrated || 0) > 0;
}

async function syncSharedComments() {
  sharedCommentsReady = false;
  try {
    await migrateCommentOwnership();
  } catch (error) {
    console.error('Comment ownership migration unavailable:', error);
  }
  try {
    let data = await commentRequest();
    indexSharedComments(data.comments);
    if (await migrateLocalComments()) {
      data = await commentRequest();
      indexSharedComments(data.comments);
    }
    sharedCommentsReady = true;
  } catch (error) {
    console.error('Shared comments unavailable:', error);
  }
  render(search.value);
}

function savedGroupById(id) {
  return (profileState.savedGroups || []).find(group => group.id === id) || null;
}

function updateSavedCount() {
  savedCount.textContent = Object.keys(profileState.saved || {}).length.toLocaleString('ko-KR');
}

function savedArticlesFor(groupId = 'all') {
  const articlesByDoi = new Map(payload.articles.map(article => [String(article.doi).toLowerCase(), article]));
  return Object.entries(profileState.saved || {})
    .filter(([, savedGroupId]) => groupId === 'all' || savedGroupId === groupId)
    .map(([doi, savedGroupId]) => ({
      article: articlesByDoi.get(doi.toLowerCase()) || { doi, title: doi, url: `https://doi.org/${doi}`, journal_short: '저장됨', published_date: '' },
      savedGroupId,
    }))
    .sort((a, b) => articleSortDate(b.article).localeCompare(articleSortDate(a.article)) || String(a.article.title).localeCompare(String(b.article.title)));
}

function renderSavedLibrary() {
  const groups = profileState.savedGroups || [];
  if (activeSavedGroup !== 'all' && !groups.some(group => group.id === activeSavedGroup)) activeSavedGroup = 'all';
  const allCount = Object.keys(profileState.saved || {}).length;
  savedGroupFilters.innerHTML = [
    `<button type="button" class="saved-group-filter${activeSavedGroup === 'all' ? ' is-active' : ''}" data-group-id="all">전체 <span>${allCount}</span></button>`,
    ...groups.map(group => {
      const count = Object.values(profileState.saved || {}).filter(groupId => groupId === group.id).length;
      return `<button type="button" class="saved-group-filter${activeSavedGroup === group.id ? ' is-active' : ''}" data-group-id="${escapeHtml(group.id)}">${escapeHtml(group.name)} <span>${count}</span></button>`;
    }),
  ].join('');
  const rows = savedArticlesFor(activeSavedGroup);
  const activeGroupName = activeSavedGroup === 'all' ? '전체' : savedGroupById(activeSavedGroup)?.name || '전체';
  savedLibrarySummary.textContent = `${activeGroupName} · ${rows.length.toLocaleString('ko-KR')}편`;
  savedLibraryArticles.innerHTML = rows.map(({ article, savedGroupId }) => `<article class="saved-library-item">
    <div class="saved-library-copy"><a href="${escapeHtml(article.url)}" target="_blank" rel="noopener noreferrer"><h3>${escapeHtml(article.title)}</h3></a><div class="saved-library-meta"><span>${escapeHtml(journalDisplayName(article.journal_short))}</span>${article.published_date ? `<span>${escapeHtml(articleDateLabel(article))}</span>` : ''}<span class="doi">${escapeHtml(article.doi)}</span></div></div>
    <div class="saved-library-actions"><button type="button" class="library-reassign" data-doi="${escapeHtml(article.doi)}">${escapeHtml(savedGroupById(savedGroupId)?.name || '그룹 변경')}</button><button type="button" class="library-remove" data-doi="${escapeHtml(article.doi)}">저장 해제</button><a href="${escapeHtml(article.url)}" target="_blank" rel="noopener noreferrer" aria-label="논문 열기">→</a></div>
  </article>`).join('');
  savedLibraryEmpty.hidden = rows.length !== 0;
  savedGroupFilters.querySelectorAll('.saved-group-filter').forEach(button => button.addEventListener('click', () => {
    activeSavedGroup = button.dataset.groupId;
    renderSavedLibrary();
  }));
  savedLibraryArticles.querySelectorAll('.library-reassign').forEach(button => button.addEventListener('click', () => openSaveDialog(button.dataset.doi)));
  savedLibraryArticles.querySelectorAll('.library-remove').forEach(button => button.addEventListener('click', async event => {
    const currentButton = event.currentTarget;
    currentButton.disabled = true;
    try {
      profileStateMutationVersion += 1;
      await persistProfileArticleState(currentButton.dataset.doi, { savedGroupId: null });
      render(search.value);
      renderSavedLibrary();
    } catch (error) {
      currentButton.disabled = false;
      window.alert(error.message);
    }
  }));
  updateSavedCount();
}

function renderSaveGroupOptions() {
  const currentGroupId = profileState.saved?.[activeSaveDoi];
  const groups = profileState.savedGroups || [];
  saveGroupOptions.innerHTML = groups.length
    ? groups.map((group, index) => `<label><input type="radio" name="saved-group" value="${escapeHtml(group.id)}"${group.id === currentGroupId || (!currentGroupId && index === 0) ? ' checked' : ''}><span>${escapeHtml(group.name)}</span></label>`).join('')
    : '<p>아직 그룹이 없습니다. 아래에서 첫 그룹을 만들어 주세요.</p>';
}

function openSaveDialog(doi) {
  const article = payload.articles.find(item => String(item.doi).toLowerCase() === String(doi).toLowerCase());
  if (!article) return;
  activeSaveDoi = article.doi;
  saveArticleTitle.textContent = article.title;
  newGroupName.value = '';
  saveFeedback.textContent = '';
  removeSavedArticle.hidden = !profileState.saved?.[article.doi];
  saveDialogSubmit.textContent = profileState.saved?.[article.doi] ? '변경 저장' : '저장';
  renderSaveGroupOptions();
  if (!saveDialog.open) saveDialog.showModal();
  requestAnimationFrame(() => {
    if ((profileState.savedGroups || []).length) saveGroupOptions.querySelector('input:checked')?.focus();
    else newGroupName.focus();
  });
}

function closeSaveDialog() {
  if (saveDialog.open) saveDialog.close();
  activeSaveDoi = null;
  saveFeedback.textContent = '';
}

function render(query = '') {
  updateSavedCount();
  updateAISettingsButton();
  const needle = query.trim().toLowerCase();
  const matchingRows = [...payload.articles]
    .filter(article => String(article.published_date || '') >= publicationCutoff(article))
    .filter(article => activeJournals.size === 0 || activeJournals.has(article.journal_short))
    .filter(article => activeYear === 'all' || String(article.published_date || '').slice(0, 4) === activeYear)
    .filter(article => activeMonth === 'all' || String(article.published_date || '').slice(5, 7) === activeMonth)
    .filter(article => activeFilter === 'all'
      || (activeFilter === 'new' && payload.new_dois.includes(article.doi))
      || (activeFilter === 'read' && profileState.read[article.doi])
      || (activeFilter === 'interesting' && JournalPulseAI.interest(article.doi, profileState, aiSettings(), aiFeed) === true)
      || (activeFilter === 'notInteresting' && JournalPulseAI.interest(article.doi, profileState, aiSettings(), aiFeed) === false))
    .filter(article => `${article.title} ${article.doi} ${commentsFor(article.doi).map(comment => comment.text).join(' ')}`.toLowerCase().includes(needle))
    .sort((a, b) => articleSortDate(b).localeCompare(articleSortDate(a)) || String(b.doi || '').localeCompare(String(a.doi || '')));
  const rows = matchingRows.slice(0, visibleCount);
  const selectedJournalLabels = [...activeJournals].map(journalDisplayName);
  const journalLabel = selectedJournalLabels.length ? selectedJournalLabels.join(' · ') : '모든 저널';
  document.querySelector('#list-title').textContent = selectedJournalLabels.length ? `${journalLabel} 최근 논문` : '최근 확인된 논문';
  document.querySelector('#result-summary').textContent = `${journalLabel} · ${matchingRows.length.toLocaleString('ko-KR')}편`;
  container.innerHTML = rows.map((article, index) => {
    const isNew = payload.new_dois.includes(article.doi);
    const isRead = Boolean(profileState.read[article.doi]);
    const isInteresting = Boolean(profileState.interesting[article.doi]);
    const isNotInteresting = Boolean(profileState.notInteresting?.[article.doi]);
    const savedGroup = savedGroupById(profileState.saved?.[article.doi]);
    const comments = JournalPulseAI.visibleComments(commentsFor(article.doi), aiSettings(), aiFeed);
    const commentsMarkup = comments.map(comment => `<div class="comment-item${JournalPulseAI.isAIComment(comment, aiFeed) ? ' ai-generated-comment' : ''}"><p class="comment-text"><b>${JournalPulseAI.isAIComment(comment, aiFeed) ? 'AI 리뷰 · ' : ''}${escapeHtml(comment.author)}</b> ${escapeHtml(comment.text)}</p>${comment.mine ? `<div class="comment-owner-actions"><button type="button" class="comment-edit" data-doi="${escapeHtml(article.doi)}" data-comment-id="${escapeHtml(comment.id)}">수정</button><button type="button" class="comment-delete" data-doi="${escapeHtml(article.doi)}" data-comment-id="${escapeHtml(comment.id)}">삭제</button></div>` : ''}</div>`).join('');
    return `<div class="article${isRead ? ' is-read' : ''}">
      <div class="article-main"><span class="number">${String(index + 1).padStart(2, '0')}</span><div class="article-copy"><a class="article-title" href="${escapeHtml(article.url)}" target="_blank" rel="noopener noreferrer"><h3>${escapeHtml(article.title)}${isNew ? '<span class="new-badge">NEW</span>' : ''}</h3></a><div class="meta"><span class="article-journal">${escapeHtml(journalDisplayName(article.journal_short))}</span><span>${escapeHtml(articleDateLabel(article))}</span><span class="doi">${escapeHtml(article.doi)}</span><div class="article-toolbar"><div class="article-actions"><label><input type="checkbox" class="read-toggle" data-doi="${escapeHtml(article.doi)}"${isRead ? ' checked' : ''}> 살펴봄</label><button type="button" class="interest-toggle${isInteresting ? ' is-active' : ''}" data-doi="${escapeHtml(article.doi)}" aria-pressed="${isInteresting}">★ 관심 있음</button><button type="button" class="not-interest-toggle${isNotInteresting ? ' is-active' : ''}" data-doi="${escapeHtml(article.doi)}" aria-pressed="${isNotInteresting}">관심 없음</button><button type="button" class="save-toggle${savedGroup ? ' is-active' : ''}" data-doi="${escapeHtml(article.doi)}" aria-pressed="${Boolean(savedGroup)}">${savedGroup ? `✓ 저장 · ${escapeHtml(savedGroup.name)}` : '＋ 저장'}</button></div><button type="button" class="comment-toggle" data-doi="${escapeHtml(article.doi)}">댓글${comments.length ? ` ${comments.length}` : ''}</button></div></div></div><a class="article-open" href="${escapeHtml(article.url)}" target="_blank" rel="noopener noreferrer" aria-label="논문 열기">→</a></div>
      <form class="comment-form is-collapsed" data-doi="${escapeHtml(article.doi)}"><span>${escapeHtml(activeProfile?.author || '익명')}</span><textarea name="comment" maxlength="5000" rows="5" placeholder="논문 요약이나 설명을 여러 줄로 남겨보세요"></textarea><button type="submit">저장</button><small class="comment-hint">최대 5,000자 · Ctrl+Enter로 저장</small><small class="comment-feedback" aria-live="polite"></small></form>
      ${commentsMarkup}
      ${aiArticleMarkup(article, comments)}
    </div>`;
  }).join('');
  container.hidden = rows.length === 0;
  empty.hidden = rows.length !== 0;
  loadMore.hidden = rows.length === 0 || rows.length >= matchingRows.length;
  loadMore.textContent = `논문 더 보기 (${matchingRows.length - rows.length}편 남음)`;
  container.querySelectorAll('.read-toggle').forEach(input => input.addEventListener('change', async event => {
    const currentInput = event.currentTarget;
    const doi = currentInput.dataset.doi;
    const previous = Boolean(profileState.read[doi]);
    const next = currentInput.checked;
    profileStateMutationVersion += 1;
    setProfileFlag('read', doi, next);
    saveProfileState();
    currentInput.closest('.article')?.classList.toggle('is-read', next);
    currentInput.disabled = true;
    try {
      await persistProfileArticleState(doi, { read: next });
      currentInput.disabled = false;
    } catch (error) {
      setProfileFlag('read', doi, previous);
      saveProfileState();
      render(search.value);
      window.alert(error.message);
    }
  }));
  container.querySelectorAll('.interest-toggle').forEach(button => button.addEventListener('click', async event => {
    const currentButton = event.currentTarget;
    const doi = currentButton.dataset.doi;
    const previousInteresting = Boolean(profileState.interesting[doi]);
    const previousNotInteresting = Boolean(profileState.notInteresting[doi]);
    const next = !previousInteresting;
    profileStateMutationVersion += 1;
    setProfileFlag('interesting', doi, next);
    if (next) setProfileFlag('notInteresting', doi, false);
    saveProfileState();
    currentButton.classList.toggle('is-active', next);
    currentButton.setAttribute('aria-pressed', String(next));
    const opposite = container.querySelector(`.not-interest-toggle[data-doi="${CSS.escape(doi)}"]`);
    if (opposite) { opposite.classList.toggle('is-active', false); opposite.setAttribute('aria-pressed', 'false'); }
    currentButton.disabled = true;
    try {
      await persistProfileArticleState(doi, { interesting: next, notInteresting: next ? false : previousNotInteresting });
      currentButton.disabled = false;
    } catch (error) {
      setProfileFlag('interesting', doi, previousInteresting);
      setProfileFlag('notInteresting', doi, previousNotInteresting);
      saveProfileState();
      render(search.value);
      window.alert(error.message);
    }
  }));
  container.querySelectorAll('.not-interest-toggle').forEach(button => button.addEventListener('click', async event => {
    const currentButton = event.currentTarget;
    const doi = currentButton.dataset.doi;
    const previousNotInteresting = Boolean(profileState.notInteresting[doi]);
    const previousInteresting = Boolean(profileState.interesting[doi]);
    const next = !previousNotInteresting;
    profileStateMutationVersion += 1;
    setProfileFlag('notInteresting', doi, next);
    if (next) setProfileFlag('interesting', doi, false);
    saveProfileState();
    currentButton.classList.toggle('is-active', next);
    currentButton.setAttribute('aria-pressed', String(next));
    const opposite = container.querySelector(`.interest-toggle[data-doi="${CSS.escape(doi)}"]`);
    if (opposite) { opposite.classList.toggle('is-active', false); opposite.setAttribute('aria-pressed', 'false'); }
    currentButton.disabled = true;
    try {
      await persistProfileArticleState(doi, { notInteresting: next, interesting: next ? false : previousInteresting });
      currentButton.disabled = false;
    } catch (error) {
      setProfileFlag('notInteresting', doi, previousNotInteresting);
      setProfileFlag('interesting', doi, previousInteresting);
      saveProfileState();
      render(search.value);
      window.alert(error.message);
    }
  }));
  container.querySelectorAll('.save-toggle').forEach(button => button.addEventListener('click', event => {
    openSaveDialog(event.currentTarget.dataset.doi);
  }));
  container.querySelectorAll('.comment-form').forEach(form => form.addEventListener('submit', async event => {
    event.preventDefault();
    const currentForm = event.currentTarget;
    const doi = currentForm.dataset.doi;
    const doiKey = doi.toLowerCase();
    const value = String(new FormData(currentForm).get('comment') || '').trim();
    if (!value) return;
    const comments = commentsFor(doi);
    const editId = currentForm.dataset.editId;
    const editing = editId ? comments.find(comment => comment.id === editId && comment.mine) : null;
    const submitButton = currentForm.querySelector('button[type="submit"]');
    const feedback = currentForm.querySelector('.comment-feedback');
    submitButton.disabled = true;
    feedback.textContent = '저장 중…';
    try {
      const data = editing
        ? await commentRequest('PATCH', { id: editing.id, text: value })
        : await commentRequest('POST', { id: crypto.randomUUID(), doi, author: activeProfile.author, text: value });
      if (editing) sharedComments[doiKey] = comments.map(comment => comment.id === editing.id ? data.comment : comment);
      else (sharedComments[doiKey] ||= []).push(data.comment);
      render(search.value);
    } catch (error) {
      submitButton.disabled = false;
      feedback.textContent = error.message;
    }
  }));

  container.querySelectorAll('.comment-form textarea').forEach(textarea => textarea.addEventListener('keydown', event => {
    if (event.key !== 'Enter' || (!event.ctrlKey && !event.metaKey)) return;
    event.preventDefault();
    event.currentTarget.form?.requestSubmit();
  }));
  container.querySelectorAll('.comment-toggle').forEach(button => button.addEventListener('click', event => {
    event.preventDefault();
    event.stopPropagation();
    const form = container.querySelector(`.comment-form[data-doi="${CSS.escape(event.currentTarget.dataset.doi)}"]`);
    if (!form) return;
    form.classList.toggle('is-collapsed');
    if (!form.classList.contains('is-collapsed')) {
      delete form.dataset.editId;
      form.querySelector('textarea').value = '';
      form.querySelector('textarea')?.focus();
    }
  }));
  container.querySelectorAll('.comment-edit').forEach(button => button.addEventListener('click', event => {
    const doi = event.currentTarget.dataset.doi;
    const comment = commentsFor(doi).find(item => item.id === event.currentTarget.dataset.commentId && item.mine);
    const form = container.querySelector(`.comment-form[data-doi="${CSS.escape(doi)}"]`);
    if (!comment || !form) return;
    form.dataset.editId = comment.id;
    form.querySelector('textarea').value = comment.text;
    form.classList.remove('is-collapsed');
    form.querySelector('textarea')?.focus();
  }));
  container.querySelectorAll('.comment-delete').forEach(button => button.addEventListener('click', async event => {
    const doi = event.currentTarget.dataset.doi;
    const doiKey = doi.toLowerCase();
    const commentId = event.currentTarget.dataset.commentId;
    event.currentTarget.disabled = true;
    try {
      await commentRequest('DELETE', { id: commentId });
      sharedComments[doiKey] = commentsFor(doi).filter(comment => comment.id !== commentId);
      if (!sharedComments[doiKey].length) delete sharedComments[doiKey];
      render(search.value);
    } catch (error) {
      event.currentTarget.disabled = false;
      window.alert(error.message);
    }
  }));
}

if (loadProfile()) profileGate.hidden = true;
else profileGate.hidden = false;
profileReset.addEventListener('click', openProfileEditor);
profileCancel.addEventListener('click', closeProfileEditor);
profileForm.addEventListener('submit', event => {
  event.preventDefault();
  const name = profileName.value.trim();
  if (!name) return;
  const index = JSON.parse(localStorage.getItem(PROFILE_INDEX_KEY) || '{}');
  const normalizedName = normalizeProfileId(name);
  const existingId = index[normalizedName];
  activeProfile = { name, id: existingId || crypto.randomUUID() };
  index[normalizedName] = activeProfile.id;
  localStorage.setItem(PROFILE_INDEX_KEY, JSON.stringify(index));
  profileState = JSON.parse(localStorage.getItem(profileStateKey(activeProfile.id)) || '{"read":{},"interesting":{},"notInteresting":{},"comments":{}}');
  profileState.notInteresting ||= {};
  profileState.saved ||= {};
  profileState.savedGroups = Array.isArray(profileState.savedGroups) ? profileState.savedGroups : [];
  profileState.comments ||= {};
  activeSavedGroup = 'all';
  ensureCommentIdentity();
  saveProfileState();
  profileGate.hidden = true;
  render(search.value);
  syncSharedComments();
  syncProfileState();
});

savedLibraryButton.addEventListener('click', () => {
  activeSavedGroup = 'all';
  renderSavedLibrary();
  if (!savedLibraryDialog.open) savedLibraryDialog.showModal();
});
savedLibraryClose.addEventListener('click', () => savedLibraryDialog.close());
savedLibraryDialog.addEventListener('click', event => {
  if (event.target === savedLibraryDialog) savedLibraryDialog.close();
});
saveDialogClose.addEventListener('click', closeSaveDialog);
saveDialogCancel.addEventListener('click', closeSaveDialog);
saveDialog.addEventListener('click', event => {
  if (event.target === saveDialog) closeSaveDialog();
});
saveDialog.addEventListener('close', () => {
  activeSaveDoi = null;
  saveFeedback.textContent = '';
});
saveGroupOptions.addEventListener('change', () => { newGroupName.value = ''; });
saveArticleForm.addEventListener('submit', async event => {
  event.preventDefault();
  if (!activeSaveDoi) return;
  const doi = activeSaveDoi;
  const requestedGroupName = newGroupName.value.trim();
  let groupId = saveArticleForm.querySelector('input[name="saved-group"]:checked')?.value || '';
  saveDialogSubmit.disabled = true;
  removeSavedArticle.disabled = true;
  saveFeedback.textContent = '저장 중…';
  try {
    if (requestedGroupName) {
      const data = await profileStateRequest('POST', { action: 'create-group', name: requestedGroupName });
      replaceProfileState(data.state);
      groupId = data.group.id;
    }
    if (!groupId) throw new Error('기존 그룹을 선택하거나 새 그룹 이름을 입력해 주세요.');
    profileStateMutationVersion += 1;
    await persistProfileArticleState(doi, { savedGroupId: groupId });
    closeSaveDialog();
    render(search.value);
    if (savedLibraryDialog.open) renderSavedLibrary();
  } catch (error) {
    saveFeedback.textContent = error.message;
  } finally {
    saveDialogSubmit.disabled = false;
    removeSavedArticle.disabled = false;
  }
});
removeSavedArticle.addEventListener('click', async () => {
  if (!activeSaveDoi) return;
  const doi = activeSaveDoi;
  saveDialogSubmit.disabled = true;
  removeSavedArticle.disabled = true;
  saveFeedback.textContent = '저장 해제 중…';
  try {
    profileStateMutationVersion += 1;
    await persistProfileArticleState(doi, { savedGroupId: null });
    closeSaveDialog();
    render(search.value);
    if (savedLibraryDialog.open) renderSavedLibrary();
  } catch (error) {
    saveFeedback.textContent = error.message;
  } finally {
    saveDialogSubmit.disabled = false;
    removeSavedArticle.disabled = false;
  }
});

fetch('./data/articles.json', { cache: 'no-store' })
  .then(response => { if (!response.ok) throw new Error('Data unavailable'); return response.json(); })
  .then(data => {
    payload = data;
    const years = [...new Set(data.articles.map(article => String(article.published_date || '').slice(0, 4)).filter(year => /^20\d{2}$/.test(year)))].sort().reverse();
    yearFilter.innerHTML = '<option value="all">모든 연도</option>' + years.map(year => `<option value="${year}">${year}년</option>`).join('');
    const journalCounts = data.articles.reduce((counts, article) => { counts[article.journal_short] = (counts[article.journal_short] || 0) + 1; return counts; }, {});
    journalNames = Object.keys(journalCounts);
    journalMetadata = data.journal_groups ?? {};
    renderJournalGroups();
    document.querySelector('#journal-count').textContent = Object.keys(journalCounts).length.toLocaleString('ko-KR');
    document.querySelector('#total-count').textContent = (data.total_count ?? data.articles.length).toLocaleString('ko-KR');
    document.querySelector('#new-count').textContent = (data.new_count ?? data.new_dois?.length ?? 0).toLocaleString('ko-KR');
    document.querySelector('#status-label').textContent = '마지막 확인 완료';
    document.querySelector('#checked-at').textContent = data.checked_at ? new Date(data.checked_at).toLocaleString('ko-KR') : '확인 시각 없음';
    render();
    syncSharedComments();
    syncProfileState();
  })
  .catch(() => { document.querySelector('#status-label').textContent = '데이터 확인 대기 중'; document.querySelector('#checked-at').textContent = '잠시 후 다시 시도해 주세요'; render(); });

search.addEventListener('input', event => { visibleCount = pageSize; render(event.target.value); });
scopeFilterButtons.forEach(button => button.addEventListener('click', () => { activeFilter = button.dataset.filter; visibleCount = pageSize; scopeFilterButtons.forEach(item => item.classList.toggle('is-active', item === button)); render(search.value); }));
function syncJournalSelection() {
  journalFilters.querySelectorAll('.journal-filter').forEach(button => {
    const selected = button.dataset.journal === 'all'
      ? activeJournals.size === 0
      : activeJournals.has(button.dataset.journal);
    button.classList.toggle('is-active', selected);
    button.setAttribute('aria-pressed', String(selected));
  });
  journalGroupList.querySelectorAll('details').forEach(group => {
    const selected = group.querySelectorAll('button.is-active').length;
    group.querySelector('.journal-group-count').textContent = selected
      ? `${selected} / ${group.dataset.total} 선택`
      : `${group.dataset.total}개`;
  });
  journalSelectionCount.hidden = activeJournals.size === 0;
  journalSelectionCount.textContent = `${activeJournals.size}개 저널 선택`;
}

function renderJournalGroups() {
  const groups = new Map();
  for (const name of journalNames) {
    const key = journalMetadata[name]?.[journalGroupMode];
    const groupName = journalGroupMode === 'category' ? journalCategoryLabels[key] ?? '기타' : key ?? '기타';
    if (!groups.has(groupName)) groups.set(groupName, []);
    groups.get(groupName).push(name);
  }

  const fragment = document.createDocumentFragment();
  const orderedGroups = [...groups].sort(([a], [b]) => a === '기타' ? 1 : b === '기타' ? -1 : a.localeCompare(b, 'ko'));
  for (const [groupName, journals] of orderedGroups) {
    const group = document.createElement('details');
    group.dataset.total = String(journals.length);
    group.open = journals.some(name => activeJournals.has(name));
    const summary = document.createElement('summary');
    const label = document.createElement('span');
    label.textContent = groupName;
    const count = document.createElement('span');
    count.className = 'journal-group-count';
    summary.append(label, count);
    const list = document.createElement('div');
    list.className = 'journal-group-buttons';
    for (const name of journals.sort((a, b) => journalDisplayName(a).localeCompare(journalDisplayName(b)))) {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'filter journal-filter';
      button.dataset.journal = name;
      button.textContent = journalDisplayName(name);
      list.append(button);
    }
    group.append(summary, list);
    fragment.append(group);
  }

  journalGroupList.replaceChildren(fragment);
  syncJournalSelection();
}

journalFilters.addEventListener('change', event => {
  if (!event.target.matches('input[name="journal-group-mode"]')) return;
  journalGroupMode = event.target.value;
  renderJournalGroups();
});

journalFilters.addEventListener('click', event => {
  const button = event.target.closest('.journal-filter');
  if (!button) return;
  const journal = button.dataset.journal;
  if (journal === 'all') activeJournals.clear();
  else if (activeJournals.has(journal)) activeJournals.delete(journal);
  else activeJournals.add(journal);
  visibleCount = pageSize;
  syncJournalSelection();
  render(search.value);
});
document.querySelector('#reset-filters').addEventListener('click', () => {
  search.value = '';
  activeFilter = 'all';
  scopeFilterButtons.forEach(button => button.classList.toggle('is-active', button.dataset.filter === activeFilter));
  activeYear = yearFilter.value = 'all';
  activeMonth = monthFilter.value = 'all';
  activeJournals.clear();
  journalGroupMode = 'publisher';
  journalFilters.querySelector('input[name="journal-group-mode"][value="publisher"]').checked = true;
  visibleCount = pageSize;
  renderJournalGroups();
  render();
});

yearFilter.addEventListener('change', event => { activeYear = event.target.value; visibleCount = pageSize; render(search.value); });
monthFilter.addEventListener('change', event => { activeMonth = event.target.value; visibleCount = pageSize; render(search.value); });
loadMore.addEventListener('click', () => { visibleCount += pageSize; render(search.value); });
