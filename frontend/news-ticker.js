// News ticker: the scrolling headline strip under the World State nav.
//
// Headlines come from GET /news/ (GM-written in manage-news.html). Only published items are
// shown -- the GM's own GET returns drafts too, so they are filtered out here. The strip loops
// forever and never pauses; each item carries an "n/N" counter. World State calls start() (one
// GET a minute); the editor calls show() with the list it already holds, so edits cost no GET.
//
// Seamless loop: the track holds the same run of items twice and slides left by exactly half
// its width, so the second copy lands where the first started. One copy is repeated until it
// is at least as wide as the strip, or a short feed would leave a blank gap before the loop.
const NewsTicker = (() => {
  const SPEED_PX_PER_SEC = 70;
  const REFRESH_MS = 60000;
  let _lastKey = null;
  let _items = null;

  function _itemHtml(item, n, total) {
    return `<span class="news-item">`
      + `<span class="news-count">${n}/${total}</span>`
      + (item.outlet ? `<span class="news-outlet">${esc(item.outlet)}</span><span class="news-sep">//</span>` : '')
      + `<span class="news-headline">${esc(item.headline)}</span>`
      + `</span>`;
  }

  // Render `items` (already published-only, in order) into the strip `el`. Hides it when empty.
  function render(el, items) {
    const track = el.querySelector('.news-ticker__track');
    if (!items.length) {
      el.hidden = true;
      track.innerHTML = '';
      return;
    }
    el.hidden = false;
    const unit = items.map((it, i) => _itemHtml(it, i + 1, items.length)).join('');
    track.style.animation = 'none';
    track.innerHTML = `<span class="news-ticker__copy">${unit}</span>`;
    const unitWidth = track.firstElementChild.scrollWidth || 1;
    const reps = Math.max(1, Math.ceil(el.clientWidth / unitWidth));
    const copy = `<span class="news-ticker__copy">${unit.repeat(reps)}</span>`;
    track.innerHTML = copy + copy;
    const half = track.scrollWidth / 2;
    track.style.setProperty('--ticker-dur', `${Math.max(10, half / SPEED_PX_PER_SEC)}s`);
    void track.offsetWidth;  // restart the animation from the start of the feed
    track.style.animation = '';
  }

  // Show `items` (any mix of published and drafts, in display order). Re-rendering restarts the
  // scroll, so only do it when the published feed actually changed.
  function show(el, items) {
    if (!el) return;
    _watchResize(el);
    const published = items.filter(it => it.is_published);
    const key = JSON.stringify(published.map(it => [it.id, it.outlet, it.headline]));
    if (key === _lastKey) return;
    _lastKey = key;
    _items = published;
    render(el, published);
  }

  // Sequence guard: if two fetches overlap, only the newest one's answer is used.
  let _seq = 0;
  async function _refresh(el) {
    const seq = ++_seq;
    const res = await apiFetch('/news/').catch(() => null);
    if (!res || !res.ok) return;
    const items = await res.json().catch(() => null);
    if (items && seq === _seq) show(el, items);
  }

  // Load the strip once, then re-check every minute while the tab is visible.
  function start(el) {
    if (!el) return;
    _refresh(el);
    setInterval(() => { if (!document.hidden) _refresh(el); }, REFRESH_MS);
  }

  // A width change alters how many copies the loop needs; re-render from the cached feed.
  let _watching = false;
  function _watchResize(el) {
    if (_watching) return;
    _watching = true;
    let w = window.innerWidth, timer = null;
    window.addEventListener('resize', () => {
      if (window.innerWidth === w) return;
      w = window.innerWidth;
      clearTimeout(timer);
      timer = setTimeout(() => { if (_items) render(el, _items); }, 250);
    });
  }

  return { start, show };
})();
