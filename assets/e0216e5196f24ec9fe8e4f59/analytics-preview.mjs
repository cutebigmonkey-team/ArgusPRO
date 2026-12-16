function feedLoadDetails(load,en,now=Date.now()) {
  const elapsed=Math.max(0,Math.floor((now-load.started)/1000));
  const duration=seconds=>seconds>=60?Math.floor(seconds/60)+(en?'m ':' хв ')+(seconds%60)+(en?'s':' с'):seconds+(en?'s':' с');
  let text=en?'Elapsed: '+duration(elapsed):'Минуло: '+duration(elapsed);
  if(load.total>0) {
    const number=new Intl.NumberFormat(en?'en':'uk');
    text+=(en?' · Checked changes: ':' · Перевірено змін: ')+number.format(load.verified)+' / '+number.format(load.total);
    if(load.verified===load.total)text+=(en?' · Applying the update…':' · Застосовую оновлення…');
    const checked=load.verified-(load.offset||0);
    if(load.pages>=4 && checked>0 && load.verified<load.total && elapsed>=5) {
      const remaining=elapsed*(load.total-load.verified)/checked;
      const band=Math.max(5,Math.ceil(remaining/5)*5);
      if(band<=900)text+=(en?' · About ':' · Ще приблизно ')+duration(band);
    }
  }
  return text;
}
export function syncArchiveProgress(details,progress,load,en,description) {
  const detail=load?feedLoadDetails(load,en):'';
  if(details.textContent!==detail)details.textContent=detail;
  details.hidden=!detail;
  progress.setAttribute('aria-label',description);
  if(load?.total>0 && load.verified<load.total) {
    progress.max=load.total;progress.value=load.verified;
  } else progress.removeAttribute('value');
}

// A feed sample is never a complete archive. Keep these private estimates
// outside ArgusCloud.response, reports, AI and the shared archive snapshot.
const panels=new WeakMap();
export function previewSummary(read,origin) {
  if(!read || !['general','dsns'].includes(origin))return null;
  const query=origin==='general'?'general&includeUnmarked=1':'dsns';
  const {status,body}=JSON.parse(read('/api/analytics/summary?origin='+query));
  return status===200 && body?.totalPosts>0 ? body : null;
}
function previewCards(body,en) {
  const number=new Intl.NumberFormat(en?'en':'uk');
  function el(cls,text) {
    const node=document.createElement('div');node.className=cls;
    if(text!=null)node.textContent=text;
    return node;
  }
  const grid=el('kpi-grid');
  function add(tone,name,value,coverage){
    const card=el('kpi-card kpi-card--tint-'+tone);
    const content=el('kpi-card__body');
    const prefix=coverage && coverage.completePosts<body.totalPosts?'≥ ':'';
    const formatted=value==null?'—':prefix+number.format(value);
    content.append(el('kpi-card__label',name),el('kpi-card__value',formatted));
    if(coverage && coverage.knownPosts<body.totalPosts){
      const known=number.format(coverage.knownPosts),total=number.format(body.totalPosts);
      content.append(el('kpi-card__sub',en?'Data for '+known+' of '+total+' posts':'Дані для '+known+' із '+total+' постів'));
    }
    card.append(content);grid.append(card);
  }
  add('blue',en?'Verified posts':'Перевірені пости',body.totalPosts);
  add('emerald',en?'Unique sources':'Унікальні джерела',body.uniqueSources||null);
  add('amber',en?'Views':'Перегляди',body.totalViews,body.metricCoverage?.views);
  add('purple',en?'Interactions':'Взаємодії',body.totalInteractions,body.metricCoverage?.interactions);
  return grid;
}
export function syncAnalyticsLoad(app,en,feedLoad,readPreview,refresh) {
  const main=app.querySelector('[data-argus-on-argus-live-analytics]');
  if(!main)return;
  const state=main.querySelector('[data-analytics-origin]');
  if(!state)return;
  let panel=main.querySelector('.analytics-sync');
  if(!panel){
    panel=document.createElement('section');
    panel.className='analytics-sync';
    const notice=document.createElement('div');
    notice.className='feed-sync-notice';
    const copy=document.createElement('div');
    copy.className='feed-sync-copy';
    const label=document.createElement('span');
    label.setAttribute('role','status');
    copy.append(label,document.createElement('small'));
    const retry=document.createElement('button');
    retry.type='button';retry.className='btn btn--secondary';
    retry.onclick=()=>void refresh();
    notice.append(copy,document.createElement('progress'),retry);
    panel.append(notice);
    state.before(panel);
  }
  state.hidden=true;
  // A progress tick should not recompute summaries or replace focused controls.
  const origin=state.dataset.analyticsOrigin;
  const old=panels.get(panel);
  if(!old || old.read!==readPreview || old.en!==en || old.origin!==origin){
    const summary=previewSummary(readPreview,origin);
    const cards=summary?previewCards(summary,en):null;
    old?.cards?.remove();
    if(cards)panel.append(cards);
    panels.set(panel,{read:readPreview,en,origin,cards});
  }
  const [copy,progress,retry]=panel.firstElementChild.children;
  const [label,details]=copy.children;
  const loading=Boolean(feedLoad || state.classList.contains('query-state--loading'));
  const message=loading
    ? (en?'Checking the full archive…':'Перевіряю повний архів…')
    : (en?'Could not load full analytics.':'Не вдалося завантажити повну аналітику.');
  const prefix=panels.get(panel).cards
    ? (en?'Preliminary figures from a subset of verified posts. ':'Попередні показники за частиною перевірених публікацій. ')
    : '';
  if(label.textContent!==prefix+message)label.textContent=prefix+message;
  const action=en?'Retry':'Спробувати ще';
  if(retry.textContent!==action)retry.textContent=action;
  retry.hidden=loading;
  progress.hidden=!loading;
  syncArchiveProgress(details,progress,feedLoad,en,en?'Archive verification progress':'Перебіг перевірки архіву');
}
