// Common incremental stopping rule. Baseline is the inventory at scan start.
(() => {
  const EXTRA_PAGES = 3;
  const validDate = d => /^\d{4}-\d{2}-\d{2}$/.test(d || "") && Number.isFinite(Date.parse(d));
  function advance(state, rows, known, cutoff) {
    if (!rows.length || rows.some(r => !r.doi || !validDate(r.published_date) || !r.title || r.title === r.doi))
      throw new Error("Empty or incomplete page cannot establish a collection boundary.");
    const signature = rows.map(r => r.doi).sort().join("|");
    state.page_signatures ||= [];
    if (state.page_signatures.includes(signature)) throw new Error("Repeated page DOI set.");
    state.page_signatures.push(signature);
    const newest = rows.map(r => r.published_date).sort().at(-1);
    const inScope = rows.filter(r => r.published_date >= cutoff);
    const fresh = inScope.filter(r => !known.has(r.doi)).length;
    const boundary = String(state.last_success_date || "").slice(0,10);
    if (state.previous_newest && newest > state.previous_newest) state.order_warning = true;
    state.previous_newest = newest;
    const eligible = validDate(boundary) && newest <= boundary && fresh === 0 && !state.order_warning;
    state.zero_streak = eligible ? (state.zero_streak || 0) + 1 : 0;
    return {fresh, newest, streak:state.zero_streak, stop:state.zero_streak >= 1+EXTRA_PAGES,
      cutoff:inScope.length===0 && !state.order_warning, orderWarning:!!state.order_warning};
  }
  globalThis.JournalStopPolicy = Object.freeze({advance,EXTRA_PAGES});
})();
