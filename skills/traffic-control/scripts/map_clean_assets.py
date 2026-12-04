"""The Clean up card's styling and script."""

CLEAN_CSS = """
summary{padding:1px 0}
.talk.spot{color:#5d7287}
.link{margin:0;padding:6px 20px 2px;font-size:14px;color:var(--soft)}
.link a{display:inline-block;padding:2px 0;color:var(--ink)}
.link a:focus-visible,summary:focus-visible{outline:2px solid var(--ink);outline-offset:2px;border-radius:4px}
#clean pre:focus-visible{outline:2px solid var(--ink);outline-offset:-3px}
#clean{padding:18px 22px;scroll-margin-top:14px}
#clean [hidden]{display:none}
.chead{display:flex;justify-content:space-between;align-items:center;gap:12px}
#clean h2{margin:0;font-size:19px}
.lead{margin:2px 0 12px;overflow-wrap:anywhere}
.grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:2px 20px}
.ck,.all{display:flex;gap:10px;min-width:0}
.ck{padding:8px 10px;border-radius:10px;align-items:flex-start}
.ck>span{min-width:0}
#clean.on .ck,.all{cursor:pointer}
.ck:has(:checked){background:#0f8a8a17}
.ck b{display:block;font-weight:600;font-size:14.5px;line-height:1.35;overflow-wrap:anywhere}
.ck small{display:flex;gap:6px;color:#526679;font-size:12.5px;line-height:18px;overflow-wrap:anywhere}
.ck small span{min-width:0}
.ck small svg{flex:none;width:13px;height:13px;margin-top:3px;fill:none;stroke:currentColor;stroke-width:2.2;stroke-linejoin:round;stroke-linecap:round}
.all{flex:none;align-items:center;font-size:14px;min-height:32px}
#clean input{accent-color:#0f8a8a;width:17px;height:17px;margin:2px 0 0;flex:none}
#clean .all input{margin:0}
#clean input:focus-visible{outline:2px solid var(--ink);outline-offset:2px}
#pick{margin-top:12px}
#pick .copy{opacity:1}
#pick .code{margin:0 0 6px}
#pick pre{max-height:170px;overflow:auto}
.note{margin:0;font-size:13px;color:#5d7287}
.check{margin:16px 0 0}
.check h3{margin:0 0 4px;font-size:15px}
.check ul{list-style:none;margin:10px 0 0;padding:0}
.check li{padding:10px 0 2px;border-top:1px solid #e1e8ef;margin:0}
.check li>b{display:block;font-weight:600;font-size:14.5px;line-height:1.35;overflow-wrap:anywhere}
.check li>small{display:flex;gap:6px;color:#526679;font-size:12.5px;line-height:18px;overflow-wrap:anywhere}
.check li>small span{min-width:0}
.check li>small svg{flex:none;width:13px;height:13px;margin-top:3px;fill:none;stroke:currentColor;stroke-width:2.2;stroke-linejoin:round;stroke-linecap:round}
.check li>p{margin:8px 0 0;font-size:13.5px}
.check .code{margin:6px 0 4px}
#clean .keep{box-shadow:none;padding:0;margin:14px 0 0;background:none;border-radius:0}
.keep summary{padding:2px 0;font-size:14px;font-weight:600}
.keep ul{margin:8px 0 0;font-size:14px}
.keep li{margin-bottom:6px}
@media(hover:hover){#clean.on .ck:hover{background:#eef2f7}#clean.on .ck:has(:checked):hover{background:#0f8a8a22}}
@media(max-width:620px){.grid{grid-template-columns:minmax(0,1fr)}}
"""

# Branch names only ever pass through value and textContent.
CLEAN_JS = """
(() => {
  const card = document.getElementById('clean'), all = document.getElementById('all'); if (!all) return;
  const boxes = [...card.querySelectorAll('.grid input')], pick = document.getElementById('pick');
  const pre = pick.querySelector('pre'), code = pick.querySelector('.code'), button = pick.querySelector('.copy');
  const live = 'stamp' in document.documentElement.dataset, store = 'tc:' + location.pathname + ':ticks';
  const ticked = () => boxes.filter(box => box.checked).map(box => box.value);
  const save = () => { try { if (live) sessionStorage.setItem(store, JSON.stringify(ticked())); } catch (e) {} };
  // "Copied" belongs to the words that were copied, so new words take it away.
  const unmark = () => {
    if (!code.matches('.done,.failed')) return;
    code.classList.remove('done', 'failed');
    button.setAttribute('aria-label', button.dataset.label); document.getElementById('said').textContent = '';
  };
  const update = () => {
    const on = ticked();
    all.checked = on.length === boxes.length; all.indeterminate = on.length > 0 && !all.checked;
    unmark();
    pre.textContent = on.length ? (on.length === 1 ? 'Use Traffic Control to delete this finished branch. Check it again and ask me first:\\n' :
      'Use Traffic Control to delete these finished branches. Check each again and ask me first:\\n') + on.join('\\n') : '';
    pick.hidden = !on.length;
    if (pre.scrollHeight > pre.clientHeight) pre.tabIndex = 0; else pre.removeAttribute('tabindex');
  };
  all.addEventListener('change', () => { boxes.forEach(box => { box.checked = all.checked; }); update(); save(); });
  boxes.forEach(box => box.addEventListener('change', () => { update(); save(); }));
  card.classList.add('on');
  card.querySelectorAll('.all,.all input,.grid input').forEach(part => { part.hidden = false; });
  // Only exact branches that are still ready are ticked again.
  try { const old = live && JSON.parse(sessionStorage.getItem(store)); if (Array.isArray(old)) boxes.forEach(box => { box.checked = old.includes(box.value); }); } catch (e) {}
  update(); save();
  addEventListener('pageshow', update);
  window.tcClean = {
    focused: () => document.activeElement === all ? '' : boxes.includes(document.activeElement) ? document.activeElement.value : null,
    focus: name => { if (name !== null) (name === '' ? all : boxes.find(box => box.value === name))?.focus({ preventScroll: true }); },
  };
})();
"""
