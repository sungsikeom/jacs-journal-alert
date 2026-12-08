// Shared UI policy: explicit manual classifications always have priority.
(function (root) {
  const api = {
    isAIComment(comment, feed) {
      return comment?.kind === 'ai-review'
        || (feed?.legacy_comment_ids || []).includes(comment?.id)
        || Object.values(feed?.items || {}).some(item => item.comment_id === comment?.id && item.generated_by === 'journal-pulse-ai-v2');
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
