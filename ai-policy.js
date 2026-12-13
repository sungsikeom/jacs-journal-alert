// Shared UI policy: explicit manual classifications always have priority.
(function (root) {
  const indexes = new WeakMap();
  function commentIds(feed) {
    if (!feed || typeof feed !== 'object') return new Set();
    const cached = indexes.get(feed);
    if (cached && cached.items === feed.items && cached.legacy === feed.legacy_comment_ids) return cached.ids;
    const ids = new Set(feed.legacy_comment_ids || []);
    for (const item of Object.values(feed.items || {})) {
      if (item.comment_id && item.generated_by === 'journal-pulse-ai-v2') ids.add(item.comment_id);
    }
    indexes.set(feed, { items: feed.items, legacy: feed.legacy_comment_ids, ids });
    return ids;
  }
  const api = {
    isAIComment(comment, feed) {
      const text = typeof comment?.text === 'string' ? comment.text : '';
      const taggedReview = text.startsWith('AI 생성 리뷰 · 검증된 초록 기반\n\n')
        && ['요약 및 설명', '문제, 그게 왜 문제인지', '해결방안', '결과', '결과에 대한 해석'].every(heading => text.includes('\n\n' + heading + '\n'))
        && text.includes('\n\n출처: https://');
      return comment?.kind === 'ai-review'
        || taggedReview
        || commentIds(feed).has(comment?.id);
    },
    visibleComments(comments, settings, feed) {
      return comments.filter(comment => settings.review || !api.isAIComment(comment, feed));
    },
    interest(doi, state, settings, feed) {
      if (state.interesting?.[doi]) return true;
      if (state.notInteresting?.[doi]) return false;
      const entry = feed?.items?.[String(doi).toLowerCase()];
      return settings.interest && entry ? entry.interesting : null;
    },
  };
  root.JournalPulseAI = api;
  if (typeof module !== 'undefined') module.exports = api;
})(globalThis);
