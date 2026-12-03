"""The map's styling and scripts. Nothing here changes from one project to another."""

CSS = """
:root{--s:1;--out:cubic-bezier(.23,1,.32,1);--ink:#17324d;--soft:#42586e;--sans:ui-rounded,system-ui,sans-serif}
body{margin:0;font:15px/1.5 var(--sans);background:#eef6ff;color:var(--ink)}
main{max-width:1000px;margin:auto;padding:24px}
.vh{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%);white-space:nowrap}
header{display:flex;align-items:baseline;justify-content:space-between;gap:16px;margin:6px 0 14px}
h1{margin:0;min-width:0;overflow-wrap:anywhere}
#live{font-size:14px;color:var(--soft);font-variant-numeric:tabular-nums}
.next{background:#ffd84d;border-radius:18px;padding:14px 22px;font-size:19px;font-weight:700;overflow-wrap:anywhere}
.map,.card,details{background:#fff;border-radius:18px;padding:16px 20px;margin:14px 0;box-shadow:0 4px 18px #17324d14}
summary{cursor:pointer;font-weight:700}
td{padding:4px 14px 4px 0;vertical-align:top}
pre{overflow:auto;background:#eef2f7;padding:8px 12px;border-radius:8px;white-space:pre-wrap;overflow-wrap:anywhere}
code{font-size:12px;overflow-wrap:anywhere}
li{margin-bottom:12px;scroll-margin-top:20px;overflow-wrap:anywhere}
li:focus{outline:none}
li.here>b:first-child{background:#ffe58a;border-radius:4px;box-shadow:0 0 0 4px #ffe58a}

/* Map: words sit on the drawing, at places given as shares of it */
.map{overflow-x:auto}
.mapin{position:relative;min-width:912px}
.mapin>svg{display:block;width:100%;fill:var(--ink)}
.name,.side,.main-words{position:absolute;overflow-wrap:anywhere}
.name{width:20.3125%;transform:translateY(-50%);line-height:19px}
.name b{display:block}
.talk{display:flex;gap:6px;margin-top:3px;font-size:13px;line-height:17px}
.talk>svg{flex:none;width:14px;height:14px;margin-top:2px;fill:none;stroke:currentColor;stroke-width:2.4;stroke-linejoin:round}
.talk>span{min-width:0}
.chat-name{display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:2;overflow:hidden}
.chat-app{display:block;font-size:12px;color:#5d7287}
.talk.none{color:#5d7287}
.talk.none path{stroke-dasharray:3 3}
.counts{display:block;margin-top:3px;font-size:12.5px;line-height:18px;color:#5d7287}
.main-words{width:63.0208%}
.main-words p{margin:0;font-size:13px;line-height:20px;color:#5d7287}
.main-words .code{margin:8px 0 2px}
/* The empty top row always matches the message below, so the pill stays on its line */
.side{width:35.9375%;display:grid;grid-template-rows:1fr auto 1fr;transform:translateY(-50%);pointer-events:none}
.side>*{pointer-events:auto;min-width:0}
.st{grid-row:2;box-sizing:border-box;min-height:46px;display:flex;align-items:center;gap:9px;padding:9px 9px 9px 15px;border-radius:16px;background:var(--c);font-size:14px;line-height:1.35}
.ico{flex:none;width:18px;text-align:center}
.st:has(small) .ico{align-self:flex-start;margin-top:4px}
.say{flex:1;min-width:0}
.say small{display:flex;gap:6px;font-size:12.5px;margin-top:3px}
.how{flex:none;padding:6px 8px;font-size:13px;color:var(--ink);text-underline-offset:3px;text-decoration-color:#9aa9b8;border-radius:8px}
.how:focus-visible{outline:2px solid var(--ink);outline-offset:1px}
.side .line{max-width:220px}
.side .code{grid-row:3;align-self:start;margin:10px 0 0}

/* Copy box */
.code{margin:10px 0 14px;border:1px solid #d3dde7;border-radius:10px;background:#f4f7fa;overflow:clip}
.code ::selection{background:#ffe58a;color:var(--ink)}
.bar{display:flex;align-items:center;gap:8px;min-height:36px;padding:0 5px 0 12px;border-bottom:1px solid #e1e8ef;font-size:13px;color:var(--soft)}
.bar span{white-space:nowrap}
.where{margin-right:auto;min-width:0;overflow:hidden;text-overflow:ellipsis;font-weight:600}
.where b{color:var(--ink)}
.body{position:relative}
.code pre{margin:0;padding:11px 98px 12px 14px;background:none;border-radius:0}
.chat pre{font:15px/1.5 var(--sans)}
.term pre{font:13px/1.6 ui-monospace,SFMono-Regular,Menlo,monospace}
.on-map pre{padding:9px 92px 10px 13px}
.chat.on-map pre{font-size:14px}
.line{display:block}
.term .line{padding-left:3ch;text-indent:-3ch}
.kind,.copy svg{flex:none;fill:none;stroke:currentColor;stroke-width:2;stroke-linecap:round;stroke-linejoin:round}
.kind{width:15px;height:15px}
.copy{position:absolute;z-index:1;right:6px;top:50%;width:28px;height:28px;margin-top:-14px;padding:0;border:0;border-radius:8px;background:transparent;color:var(--soft);cursor:pointer;display:grid;place-items:center;opacity:0;transition:opacity calc(100ms*var(--s)) ease,transform calc(160ms*var(--s)) var(--out),background-color calc(150ms*var(--s)) ease,color calc(150ms*var(--s)) ease}
.copy::after{content:"";position:absolute;inset:-4px -5px}
.copy svg{grid-area:1/1;width:17px;height:17px;transition:opacity calc(160ms*var(--s)) ease,transform calc(200ms*var(--s)) var(--out),filter calc(160ms*var(--s)) ease}
.copy .tick{opacity:0;transform:scale(.9);filter:blur(2px)}
.copy .tick path{stroke-dasharray:1;stroke-dashoffset:1;transition:stroke-dashoffset 0s calc(160ms*var(--s))}
.copy:focus-visible,.on-map .copy,.code.done .copy,.code.failed .copy{opacity:1}
.copy:focus-visible{outline:2px solid var(--ink);outline-offset:1px}
.copy:active{transform:scale(.92)}
.pill{position:absolute;top:50%;right:6px;width:84px;height:28px;margin-top:-14px;background:#fff;border-radius:8px;pointer-events:none;opacity:0;clip-path:inset(0 0 0 56px round 8px);transition:opacity calc(120ms*var(--s)) ease,clip-path 0s calc(120ms*var(--s))}
.said{position:absolute;z-index:1;right:38px;top:50%;margin-top:-11px;font:600 13px/22px system-ui,sans-serif;color:var(--ink);pointer-events:none;opacity:0;transform:translateX(6px);filter:blur(2px);transition:opacity calc(120ms*var(--s)) ease,transform calc(120ms*var(--s)) var(--out),filter calc(120ms*var(--s)) ease}
.hint{display:none;flex:none;font-weight:600;color:#8a3b12}
.code.done .copy,.code.done .copy:hover{color:var(--ink);background:transparent}
.code.done .pill{opacity:1;clip-path:inset(0 round 8px);transition:opacity 0s,clip-path calc(220ms*var(--s)) var(--out)}
.code.done .said{opacity:1;transform:none;filter:none;transition-duration:calc(200ms*var(--s));transition-delay:calc(60ms*var(--s))}
.code.done .two{opacity:0;transform:scale(.9);filter:blur(2px)}
.code.done .tick{opacity:1;transform:none;filter:none}
.code.done .tick path{stroke-dashoffset:0;transition:stroke-dashoffset calc(240ms*var(--s)) var(--out) calc(40ms*var(--s))}
.code.failed .said{display:none}
.code.failed .hint{display:block}
.code.instant,.code.instant *{transition:none!important}
@media(hover:hover) and (pointer:fine){.code:hover .copy{opacity:1}.code:not(.done) .copy:hover{background:#fff;color:var(--ink)}.how:hover{text-decoration-color:currentColor}}
@media(hover:none){.copy{opacity:1}}
@media(max-width:620px){header{flex-wrap:wrap}}
@media(prefers-reduced-motion:reduce){.copy,.copy svg,.said{transform:none!important;filter:none!important}.code.done .pill,.copy .tick path,.code.done .tick path{transition-duration:0s;transition-delay:0s}}
"""

# Needed on every page, live or not.
COPY_JS = """
(() => {
  const timers = new WeakMap(), said = document.getElementById('said');
  const write = async text => {
    try { await navigator.clipboard.writeText(text); return true; } catch (e) {}
    const box = document.createElement('textarea'), back = document.activeElement;
    box.value = text; box.style.cssText = 'position:fixed;top:0;opacity:0'; document.body.append(box);
    box.select();
    let ok = false; try { ok = document.execCommand('copy'); } catch (e) {}
    box.remove(); back?.focus({ preventScroll: true }); return ok;
  };
  const show = (code, ok, instant) => {
    // A second click starts again from the beginning instead of jumping to the end.
    if (code.classList.contains('done')) { code.classList.add('instant'); code.classList.remove('done'); code.offsetWidth; }
    code.classList.toggle('instant', instant); code.offsetWidth;
    code.classList.toggle('done', ok); code.classList.toggle('failed', !ok);
  };
  const copy = async (button, instant) => {
    const code = button.closest('.code'), pre = code.querySelector('pre');
    const ok = await write(pre.textContent);
    clearTimeout(timers.get(code));
    show(code, ok, instant);
    const label = button.dataset.label ??= button.getAttribute('aria-label');
    button.setAttribute('aria-label', ok ? 'Copied' : label);
    said.textContent = ok ? 'Copied' : 'Not copied. The text is selected. Press Command C.';
    if (!ok) getSelection().selectAllChildren(pre);
    timers.set(code, setTimeout(() => {
      code.classList.remove('done', 'failed'); button.setAttribute('aria-label', label); said.textContent = '';
    }, ok ? 1500 : 4000));
  };
  const explain = (event, link) => {
    const step = document.querySelector(link.getAttribute('href')); if (!step) return;
    event.preventDefault();
    step.closest('details').open = true;
    document.querySelectorAll('li.here').forEach(old => old.classList.remove('here'));
    step.classList.add('here');
    step.focus({ preventScroll: true }); step.scrollIntoView();
  };
  document.addEventListener('click', event => {
    const button = event.target.closest('.copy'), link = event.target.closest('.how');
    if (button) copy(button, event.detail === 0); else if (link) explain(event, link);
  });
})();
"""

# Asks a small file next to this page whether anything changed; a page opened from disk cannot use fetch.
LIVE_JS = """
(() => {
  const { stamp, seconds: every } = document.documentElement.dataset, seconds = +every;
  const key = 'tc:' + location.pathname, seen = key + ':reloaded';
  const note = document.getElementById('live'), map = document.querySelector('.map');
  const details = [...document.querySelectorAll('details[id]')];
  const get = name => { try { return sessionStorage.getItem(name); } catch (e) { return null; } };
  const set = (name, value) => { try { sessionStorage.setItem(name, value); return true; } catch (e) { return false; } };
  const restore = () => {
    try {
      const saved = JSON.parse(get(key)); if (!saved) return;
      details.forEach(d => { d.open = saved.open[d.id] ?? d.open; });
      map.scrollLeft = saved.x ?? 0; scrollTo(0, saved.y);
    } catch (e) {}
  };
  restore();

  const changed = new Date(+note.dataset.at);
  const normal = () => changed.toDateString() === new Date().toDateString() ? note.dataset.text :
    note.dataset.text.replace('change ', 'change ' + changed.toLocaleDateString('en-US', { month: 'short', day: 'numeric' }) + ', ');
  note.dataset.text = note.textContent;
  let stale = false;
  const highlighted = () => !getSelection().isCollapsed;
  const tell = () => {
    const text = stale ? 'Not updating: live updates have stopped. Run map again.' :
      highlighted() ? 'Updates paused while text is highlighted. Click elsewhere to resume.' : normal();
    if (note.textContent !== text) note.textContent = text;
  };

  // Reloading would wipe a highlight, close the copy menu or cut off "Copied", so wait while any is in use.
  let dragging = false, holdUntil = 0, usedUntil = 0;
  const hover = matchMedia('(hover:hover)');
  const copying = () => Date.now() < usedUntil || document.querySelector('.code.done,.code.failed') || (hover.matches && document.querySelector('.copy:hover'));
  const busy = () => dragging || highlighted() || Date.now() < holdUntil || copying();
  addEventListener('mousedown', e => { dragging = e.button === 0; holdUntil = 0; });
  addEventListener('mouseup', () => { dragging = false; });
  addEventListener('blur', () => { dragging = false; });
  addEventListener('contextmenu', () => { dragging = false; holdUntil = Date.now() + 10000; });
  addEventListener('copy', () => { holdUntil = Date.now() + 3000; });
  addEventListener('click', e => { if (e.target.closest?.('.copy')) usedUntil = Date.now() + 3000; });
  document.addEventListener('selectionchange', tell);

  let wanted = null, waiting = 0;
  const reload = () => {
    waiting = 0;
    if (!wanted || get(seen) === wanted) return;
    if (busy()) { waiting = setTimeout(reload, 1000); return; }
    // At most one reload for each new stamp, even if the page and the small file never agree.
    if (!set(seen, wanted) && performance.now() < seconds * 1000) { waiting = setTimeout(reload, 1000); return; }
    set(key, JSON.stringify({ y: scrollY, x: map.scrollLeft, open: Object.fromEntries(details.map(d => [d.id, d.open])) }));
    location.reload();
  };
  const showChecked = when => {
    const site = document.getElementById('site'); if (!site || typeof when !== 'string') return;
    for (const line of site.querySelectorAll('text[font-size="13"]'))
      if (line.textContent.includes(site.dataset.checked)) line.textContent = line.textContent.replace(site.dataset.checked, () => when);
    site.dataset.checked = when;
  };
  let heard = false;
  window.tcUpdate = update => {
    if (typeof update?.stamp !== 'string' || typeof update.at !== 'number') return;
    heard = true;
    stale = Date.now() - update.at > Math.max(seconds * 3000, 90000);  // A slow fetch is not a stopped updater.
    wanted = update.stamp === stamp ? null : update.stamp;
    if (!wanted) { showChecked(update.checked); set(seen, stamp); }
    if (wanted && !waiting) reload();
  };
  const ask = () => {
    const script = document.createElement('script');
    const done = () => { script.remove(); if (!heard) stale = true; tell(); };
    heard = false;
    script.onload = script.onerror = done;
    script.src = 'traffic-control-dashboard.js?t=' + Date.now();
    document.head.append(script);
  };
  ask();
  setInterval(ask, seconds * 1000);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) ask(); });
})();
"""
