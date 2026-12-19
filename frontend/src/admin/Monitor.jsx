import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import api from '../api';
import MonitorDateRange from './MonitorDateRange';
import { createPortal } from 'react-dom';
import { histogram, median, formatTokens, formatMinutes } from './monitorDistribution';
import './monitor.css';
import MonitorFlow, { ActiveList, Icon, useLiveMonitor } from './MonitorFlow';
import MonitorSummary from './MonitorSummary';
import { flowGroups, historyLabel, historyScope } from './monitorFlow';

const emptyLive = {active:[],sites:[]};
const views = {live:'系統監測', cases:'案件紀錄', analysis:'用量分析'};

const fmt = n => n.toLocaleString('zh-TW');
const dimensions = { user: '使用者', program: '程式', cid: '案件' };
const outcomes = { resolved: '已解決', partial: '部分有幫助', unresolved: '未解決', none: '未填寫' };
const periodOptions = [['24h','24','小時'],['7d','7','天'],['30d','30','天'],['custom','自訂','']];
const dateFormat = new Intl.DateTimeFormat('zh-TW', { timeZone: 'Asia/Taipei', month: '2-digit', day: '2-digit' });
const timeFormat = new Intl.DateTimeFormat('zh-TW', { timeZone: 'Asia/Taipei', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' });
const stamp = epoch => new Date(epoch * 1000);
const userKey = row => row.user_id == null ? 'login:' + row.login : 'id:' + row.user_id;
const dimensionKey = (row, key) => key === 'user' ? userKey(row) : row[key];
const dimensionLabel = (row, key) => key === 'user' ? row.login : key === 'cid' ? '#' + row.cid : row.program || '未記錄程式';


function groups(rows, dimension) {
  const result = new Map();
  for (const row of rows) {
    const key = dimensionKey(row, dimension);
    if (!result.has(key)) result.set(key, { key, label: dimensionLabel(row, dimension), tokens: 0, known: false,
      questions: 0, users: new Set(), row });
    const item = result.get(key);
    item.partial ||= Boolean(row.partial);
    item.tokens += row.tokens ?? 0;
    item.known ||= row.tokens != null;
    item.questions += row.questions;
    item.users.add(row.login);
  }
  return [...result.values()].sort((a,b) => b.tokens - a.tokens || b.questions - a.questions);
}

function CaseOutcomes({ counts, total }) {
  const [hover, setHover] = useState(null);
  const [focus, setFocus] = useState(null);
  const active = hover ?? focus;
  const entries = Object.entries(outcomes).map(([key, label]) => {
    const count = counts[key];
    const percent = total ? count * 100 / total : 0;
    return { key, label, count, percent, cells: Math.floor(percent) };
  });
  // Allocate the remaining squares to the largest fractional shares.
  const remaining = 100 - entries.reduce((sum, entry) => sum + entry.cells, 0);
  if (total) {
    const byRemainder = [...entries].sort((a,b) => (b.percent-b.cells) - (a.percent-a.cells));
    byRemainder.slice(0, remaining).forEach(entry => entry.cells++);
  }
  const cells = total ? entries.flatMap(entry => Array(entry.cells).fill(entry.key)) : Array(100).fill(null);
  return <section className="mon-card mon-outcome-card">
    <div className="mon-line"><h2>案件成效</h2><small className="mon-feedback-rate">回饋率 <b>{total ? fmt(Math.round((total-counts.none)*1000/total)/10)+'%' : '—'}</b></small></div>
    <div className="mon-outcome-layout" onPointerLeave={() => setHover(null)}>
      <div className="mon-waffle" aria-hidden="true">{cells.map((key,i) =>
        <i key={i} className={key ? 'mon-'+key : ''} data-dim={Boolean(active && active !== key)}
          onPointerEnter={() => setHover(key)}/>)}</div>
      <ul className="mon-outcome-list">{entries.map(({key,label,count,percent}) =>
        <li key={key} tabIndex={0} className={'mon-'+key} data-active={active === key}
          onPointerEnter={() => setHover(key)} onPointerLeave={() => setHover(null)}
          onFocus={() => setFocus(key)} onBlur={() => setFocus(null)}>
          <span><i/>{label}</span><strong>{fmt(count)} 件</strong>
          <small>{total ? fmt(Math.round(percent*10)/10)+'%' : '—'}</small>
        </li>)}</ul>
    </div>
    {total === 0 && <small className="mon-waffle-note">此範圍沒有案件</small>}
  </section>;
}

function Trend({ data, rows, bucket, select }) {
  const [hover, setHover] = useState(null);
  const bins = Array.from({ length: Math.ceil((data.end - data.start) / data.step) }, () => ({ tokens: 0, questions: 0, known: false }));
  for (const row of rows) {
    bins[row.bucket].tokens += row.tokens ?? 0;
    bins[row.bucket].known ||= row.tokens != null;
    bins[row.bucket].questions += row.questions;
  }
  const max = Math.max(1, ...bins.map(b => b.tokens)), most = Math.max(1, ...bins.map(b => b.questions));
  const x = i => 47 + i * 610 / Math.max(1, bins.length - 1);
  const y = b => 117 - 90 * b.tokens / max;
  const segments = [];
  bins.forEach((b, i) => {
    if (b.questions && !b.known) return;
    const previous = bins[i-1];
    if (!previous || (previous.questions && !previous.known)) segments.push([]);
    segments[segments.length-1].push({ x: x(i), y: y(b) });
  });
  const label = i => (data.step === 3600 ? timeFormat : dateFormat).format(stamp(data.start + i * data.step));
  const focus = hover ?? bucket;
  const hint = i => label(i) + ' · ' + (bins[i].known || !bins[i].questions ? fmt(bins[i].tokens) + ' tokens' : '用量待回報') + ' · ' + bins[i].questions + ' 次提問';
  return <>
    <svg className="mon-plot" viewBox="0 0 680 188" role="group" aria-label="按時段檢視 Token 與提問">
      <defs><linearGradient id="mon-fill" x2="0" y2="1"><stop stopColor="#8af0ce" stopOpacity=".22"/><stop offset="1" stopColor="#8af0ce" stopOpacity=".015"/></linearGradient></defs>
      {[0,.5,1].map(f => <g key={f}><path d={'M47 '+(117-90*f)+'H657'} stroke="#45434d" strokeDasharray="3 5"/>
        <text x="40" y={121-90*f} textAnchor="end">{Intl.NumberFormat('en',{notation:'compact'}).format(Math.round(max*f))}</text></g>)}
      {segments.map(segment => {
        const points = segment.map(p => p.x + ',' + p.y).join(' ');
        const first = segment[0], last = segment[segment.length-1];
        return <g key={first.x}><polygon points={first.x+',117 '+points+' '+last.x+',117'} fill="url(#mon-fill)"/>
          <polyline points={points} fill="none" stroke="#8af0ce" strokeWidth="2.5"/>
          {segment.length===1 && <circle cx={first.x} cy={first.y} r="3" fill="#8af0ce"/>}</g>;
      })}
      {bins.map((b,i) => <g key={i}>
        <rect x={x(i)-Math.min(5,220/bins.length)} y={154-26*b.questions/most} width={Math.min(10,440/bins.length)} height={26*b.questions/most} rx="1" fill="#edbf82"/>
        {(i % Math.ceil(bins.length/6) === 0) && <text x={x(i)} y="178" textAnchor="middle">{label(i)}</text>}
        <rect className="mon-hit" tabIndex="0" role="button" aria-label={hint(i)} aria-pressed={bucket===i}
          x={x(i)-Math.min(13,305/bins.length)} width={Math.min(26,610/bins.length)} y="12" height="146"
          onMouseEnter={() => setHover(i)} onMouseLeave={() => setHover(null)} onFocus={() => setHover(i)} onBlur={() => setHover(null)}
          onClick={() => select(bucket===i ? null : i)} onKeyDown={e => { if (['Enter',' '].includes(e.key)) { e.preventDefault(); select(bucket===i ? null : i); } }} />
      </g>)}
      {focus!=null && bins[focus] && <g pointerEvents="none"><path d={'M'+x(focus)+' 14V157'} stroke="#ecbb78" strokeDasharray="3 4"/>{(bins[focus].known || !bins[focus].questions) && <circle cx={x(focus)} cy={y(bins[focus])} r="4" fill="#8af0ce"/>}</g>}
    </svg>
    <div className="mon-hint">
      {focus!=null && bins[focus] ? hint(focus) : '點選時段，查看當時的用量排行與案件。'}</div>
  </>;
}

function trackSpotlight(event) {
  const surface = event.currentTarget;
  const bounds = surface.getBoundingClientRect();
  const x = event.clientX - bounds.left;
  const y = event.clientY - bounds.top;
  const inside = x >= 0 && y >= 0 && x < bounds.width && y < bounds.height;
  surface.style.setProperty('--spotlight-opacity', inside ? '1' : '0');
  if (inside) surface.style.setProperty('--spotlight-position', x + 'px ' + y + 'px');
}

function hideSpotlight(event) {
  event.currentTarget.style.removeProperty('--spotlight-opacity');
}

function DeleteUsageDialog({ caseId, onDismiss, onDeleted }) {
  const dialogRef = useRef(null);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  useLayoutEffect(() => {
    const dialog = dialogRef.current;
    dialog.showModal();
    return () => dialog.close();
  }, []);

  async function confirmDelete() {
    if (pending) return;
    setPending(true);
    setError('');
    try {
      await api('admin/monitor/cases/' + caseId + '/usage', { method: 'DELETE' });
      onDeleted();
    } catch (err) {
      setError(err.message);
      setPending(false);
    }
  }

  return <dialog ref={dialogRef} closedby={pending ? "none" : "any"} className="mon-delete-dialog" aria-labelledby="mon-delete-title"
    onPointerMove={trackSpotlight} onPointerLeave={hideSpotlight}
    aria-describedby="mon-delete-description" onCancel={event => {
      event.preventDefault();
      if (!pending) onDismiss();
    }}>
    <h2 id="mon-delete-title">刪除案件 #{caseId} 的用量紀錄？</h2>
    <p id="mon-delete-description">所有時段的用量與提問紀錄都會永久刪除，並從監測統計中扣除。此操作無法復原。</p>
    {error && <p role="alert">{error}</p>}
    <div className="mon-dialog-actions">
      <button className="mon-cancel" disabled={pending} onClick={onDismiss}>取消</button>
      <button className="mon-delete-button mon-confirm-delete" disabled={pending} onClick={confirmDelete}>{pending ? '刪除中…' : '刪除'}</button>
    </div>
  </dialog>;
}

const weekdayLabels = ['星期一','星期二','星期三','星期四','星期五','星期六','星期日'];

function Overview({ rows, cases, data, metric, setMetric }) {
  const caseTokens = cases.filter(c=>c.known && !c.partial).map(c=>c.tokens);
  const durations = rows.flatMap(r=>r.durations_ms ?? []);
  const tokenMedian = median(caseTokens);
  const durationMedian = median(durations);
  const users = new Map();
  for (const row of rows) {
    const key = userKey(row);
    if (!users.has(key)) users.set(key,{login:row.login,cases:new Set()});
    users.get(key).cases.add(row.cid);
  }
  const cards = [
    ['user','提問人數',fmt(users.size)],
    ['cid','有提問的案件數',fmt(cases.length)],
    ['tokens','每案 Token 中位數',formatTokens(tokenMedian)],
    ['time','OpenCode 耗時中位數',formatMinutes(durationMedian)]
  ];
  let title, bars;
  if (metric==='time') {
    title = 'OpenCode 成功呼叫耗時分布';
    bars = histogram(durations, durationMedian, formatMinutes);
  } else if (metric==='tokens') {
    title = '每案 Token 用量分布';
    bars = histogram(caseTokens, tokenMedian, formatTokens);
  } else if (metric==='user') {
    title = '各提問者的案件數';
    bars = Array.from(users,([key,u])=>({key,label:u.login,count:u.cases.size})).sort((a,b)=>b.count-a.count);
  } else {
    title = '各星期有提問的案件數';
    const days = weekdayLabels.map(() => new Set());
    for (const row of rows) {
      // Older reports only carry bucket timestamps for hourly and daily bins.
      const weekdays = row.weekdays ?? (data.step <= 86400
        ? [stamp(data.start + row.bucket * data.step + 8 * 3600).getUTCDay()] : []);
      for (const day of weekdays) days[(day + 6) % 7].add(row.cid);
    }
    const visibleDays = days[6].size ? 7 : days[5].size ? 6 : 5;
    bars = weekdayLabels.slice(0, visibleDays).map((label,i) => ({label, count:days[i].size}));
  }
  const max = bars.reduce((n,b)=>Math.max(n,b.count),1);
  return <section className="mon-card mon-overview"><h2>使用概況</h2>
    <div className="mon-stats" role="group" aria-label="使用概況指標">
      {cards.map(([key,label,value])=><button key={key} data-metric={key} aria-pressed={metric===key}
        aria-controls="mon-overview-detail" onClick={()=>setMetric(key)}>
        <span>{label}</span><b>{value}</b>
      </button>)}
    </div>
    <div id="mon-overview-detail" data-metric={metric} aria-live="polite">
      <h3>{title}</h3>
      <div className="mon-overview-list" key={metric} tabIndex={bars.length > 5 ? 0 : undefined}
        role="region" aria-label={title}>
        {bars.length ? <ul>{bars.map(b=><li key={b.key??b.label}><span title={b.label}>{b.label}</span>
        <i aria-hidden="true"><i style={{width:(100*b.count/max)+'%'}}/></i>
        <strong>{fmt(b.count)} {metric==='time'?'次':'件'}</strong></li>)}</ul>
        : <p>{metric==='time'?'此範圍尚無成功呼叫的耗時紀錄。':metric==='tokens'?'此範圍尚無完整的案件用量紀錄。':'此範圍沒有提問。'}</p>}
      </div>
    </div>
  </section>;
}

function Dashboard({ data, rankLimit, setRankLimit, reload, metric, setMetric, view, setView, flow }) {
  const [bucket,setBucket] = useState(null);
  const [rankOrder,setRankOrder] = useState(() => Object.keys(dimensions));
  const tab = rankOrder[0];
  const [filter,setFilter] = useState(null), [page,setPage] = useState(0);
  useEffect(()=>{
    if (view==='live') { setBucket(null); setFilter(null); setPage(0); }
  },[view]);
  const selectTime = value => { setBucket(value); setPage(0); };
  const selectEntity = value => { setFilter(value); setPage(0); };
  const matches = r => !filter || dimensionKey(r,filter.type)===filter.key;
  const timed = data.rows.filter(r => bucket===null || r.bucket===bucket);
  const rows = timed.filter(matches), cases = groups(rows,'cid');
  const ranked = groups(filter?.type===tab ? timed : rows,tab).slice(0,rankLimit);
  const total = rows.reduce((n,r) => n+(r.tokens ?? 0),0);
  const unknown = rows.length>0 && rows.every(r => r.tokens==null);
  const partial = rows.some(r=>r.partial);
  const counts = Object.fromEntries(Object.keys(outcomes).map(k=>[k,0]));
  cases.forEach(c=>counts[c.row.outcome || 'none']++);
  const [search,setSearch] = useState('');
  const [feedback,setFeedback] = useState('');
  const [sort,setSort] = useState('tokens-desc');
  const needle = search.trim().toLowerCase();
  const [field,direction] = sort.split('-');
  const details = cases.filter(c => {
    const text = ['#'+c.key, c.row.title, c.row.program, ...c.users].join(' ').toLowerCase();
    return text.includes(needle) && (!feedback || feedback === (c.row.outcome || 'none'));
  }).sort((a,b) => {
    if (field === 'tokens' && a.known !== b.known) return a.known ? -1 : 1;
    return (direction === 'asc' ? 1 : -1) * (a[field] - b[field]) || b.key - a.key;
  });
  const pages = Math.max(1,Math.ceil(details.length/10));
  const [deleteCaseId,setDeleteCaseId] = useState(null);
  function glow(e) {
    const card=e.target.closest('.mon-card');
    if (!card) return;
    const rect=card.getBoundingClientRect();
    card.style.setProperty('--mx', (e.clientX-rect.left)+'px');
    card.style.setProperty('--my', (e.clientY-rect.top)+'px');
  }
  return <>
    {view!=='live' && (bucket!=null || filter) && <div className="mon-scope">
      {bucket!=null && <button onClick={()=>selectTime(null)}>{(data.step===3600?timeFormat:dateFormat).format(stamp(data.start+bucket*data.step))} ×</button>}
      {filter && <button onClick={()=>selectEntity(null)}>{dimensions[filter.type]} · {filter.label} ×</button>}
    </div>}
    <div className="mon-grid" onPointerMove={glow}>
      {view!=='cases' && <section className="mon-card mon-hero"><div className="mon-line"><h2>Token 用量趨勢</h2><div className="mon-legend">━ Token　<i>▮ 提問次數</i></div></div>
        {view==='live' && flow.names.length>1 && <label className="flow-history">歷史用量
          <select value={flow.model} onChange={e=>flow.setWanted(e.target.value)}>
            {flow.names.map(m=><option key={m} value={m}>{historyLabel(m)}</option>)}</select></label>}
        <div className="mon-total">{unknown?'—':fmt(total)} <small>tokens</small></div>
        {partial && <small>資料未完整 · 僅計已回報用量</small>}
        <Trend data={data} rows={data.rows.filter(matches)} bucket={bucket}
          select={value=>{selectTime(value); if (view==='live') setView('analysis');}}/>
      </section>}
      {view==='live' && <section className="mon-card">
        <div className="mon-line"><h2>進行中案件</h2><small>{flow.live ? flow.groups.active.length+' 件' : '—'}</small></div>
        {flow.live ? <ActiveList rows={flow.groups.active} filtered={flow.groups.filtered} onClear={()=>flow.setSite('')}/>
          : <p>{flow.error || '正在載入…'}</p>}
      </section>}
      {view==='analysis' && <>
      <section className="mon-card mon-rank-card"><div className="mon-line"><h2>用量排行</h2><label className="mon-rank-limit">前
          <input type="number" min="1" step="1" aria-label="顯示前幾名" defaultValue={rankLimit}
            onChange={e => {
              const count = e.currentTarget.valueAsNumber;
              if (Number.isSafeInteger(count) && count > 0) setRankLimit(count);
            }}
            onBlur={e => { e.currentTarget.value = String(rankLimit); }} />
          名</label></div>
        <div className="mon-rank-switch" role="group" aria-label="用量排行分類"
          style={{'--active-index': Object.keys(dimensions).indexOf(tab)}}>
          {Object.entries(dimensions).map(([key,label])=>
            <button key={key} aria-pressed={tab===key}
              onClick={()=>setRankOrder(order=>[key,...order.filter(item=>item!==key)])}>{label}</button>)}
        </div>
        <div className="mon-rank-deck">
          {rankOrder.map((key,depth)=><div key={key} data-kind={key} aria-hidden={depth!==0}
            className="mon-rank-panel" style={{'--depth':depth,zIndex:rankOrder.length-depth}}>
            {depth===0 && <>
              <h3>{dimensions[key]}排行</h3>
              <ol className="mon-ranking">{ranked.map((v,i)=><li key={v.key}><button onPointerMove={trackSpotlight} onPointerLeave={hideSpotlight}
                aria-pressed={filter?.type===tab && filter.key===v.key} onClick={()=>selectEntity(filter?.type===tab && filter.key===v.key?null:{type:tab,key:v.key,label:v.label})}>
                <span>{String(i+1).padStart(2,'0')}</span><b>{v.label}</b><strong>{v.known?fmt(v.tokens):'—'}</strong>
                <progress value={v.tokens} max={ranked[0].tokens||1}/></button></li>)}</ol>
              {!ranked.length && <p>此範圍沒有提問。</p>}
            </>}
          </div>)}
        </div>
      </section>
      <Overview {...{rows,cases,data,metric,setMetric}}/>
      <CaseOutcomes counts={counts} total={cases.length}/>
      </>}
      {view!=='live' && <section className="mon-card mon-wide"><div className="mon-line"><h2>案件明細</h2><small>{details.length} / {cases.length} 件</small></div>
        <div className="mon-detail-tools">
          <label>搜尋明細<input type="search" placeholder="案件編號、標題、程式或提問者" value={search}
            onChange={e=>{setSearch(e.target.value);setPage(0);}} /></label>
          <label>案件回饋<select value={feedback} onChange={e=>{setFeedback(e.target.value);setPage(0);}}>
            <option value="">全部回饋</option>{Object.entries(outcomes).map(([k,v])=><option key={k} value={k}>{v}</option>)}
          </select></label>
          <label>排序<select value={sort} onChange={e=>{setSort(e.target.value);setPage(0);}}>
            {[['tokens','Token 用量'],['questions','提問次數'],['key','案件編號']].map(([k,label])=>
              <optgroup key={k} label={label}><option value={k+'-desc'}>{label}：高到低</option>
                <option value={k+'-asc'}>{label}：低到高</option></optgroup>)}
          </select></label>
        </div>
        <table><thead><tr>{['案件','程式','提問者','提問次數','Token 用量','案件回饋','操作'].map(title=><th key={title}>{title}</th>)}</tr></thead>
          <tbody>{details.slice(page*10,page*10+10).map(c=><tr key={c.key}><td>{c.row.sid?<a href={'./?case='+encodeURIComponent(c.row.sid)}>#{c.key} {c.row.title}</a>:'#'+c.key+(c.row.deleted?'（已刪除）':'')}</td><td>{c.row.program}</td><td>{[...c.users].join('、')}</td><td>{c.questions}</td><td>{c.known?fmt(c.tokens):'—'}</td><td>{outcomes[c.row.outcome||'none']}</td>
            <td>{!!c.row.deleted && <button className="mon-delete-button" aria-haspopup="dialog" onClick={()=>setDeleteCaseId(c.key)}
              aria-label={'刪除案件 #'+c.key+' 的用量'}>刪除</button>}</td></tr>)}</tbody></table>
        {!details.length && <p>{cases.length ? '沒有符合條件的案件。' : '此範圍沒有案件。'}</p>}
        {pages>1 && <div className="mon-pages"><button disabled={!page} onClick={()=>setPage(page-1)}>上一頁</button> {page+1} / {pages} <button disabled={page+1===pages} onClick={()=>setPage(page+1)}>下一頁</button></div>}
      </section>}
    </div>
    {deleteCaseId !== null && <DeleteUsageDialog caseId={deleteCaseId} onDismiss={()=>setDeleteCaseId(null)} onDeleted={()=>{setDeleteCaseId(null);reload();}}/>}
    {data.undated_tokens>0 && <p className="mon-note">歷史用量中有 {fmt(data.undated_tokens)} tokens 無法對應提問時間，未列入本頁區間統計。</p>}
  </>;
}

function CircleLoader({ active, ready, label }) {
  const [shown,setShown] = useState(false);
  useLayoutEffect(()=>{
    if (active) setShown(true);
    else if (!ready) setShown(false);
    else if (shown) {
      const timer=setTimeout(()=>setShown(false),440);
      return ()=>clearTimeout(timer);
    }
  },[active,ready,shown]);

  if (!active && !(shown && ready)) return null;
  return <div className={'mon-first-load'+(active?'':' mon-circle-reveal')}
    onAnimationEnd={event=>{
      if (event.animationName==='mon-circle-open' && !active) setShown(false);
    }}>
    {active && <div className="mon-loader-content" role="status">
      <span className="mon-load-ring" aria-hidden="true"/>正在載入{label}的用量
    </div>}
  </div>;
}

export default function Monitor({ inlineLoading, headingDetails, headingActions }) {
  const [view,setView]=useState('live');
  const [site,setSite]=useState(''), [wanted,setWanted]=useState(null);
  const [paused,setPaused]=useState(false);
  const [completed,updateReport]=useState(0);
  const [metric,setMetric] = useState('time');
  const [rankLimit,setRankLimit] = useState(5);
  const [requestedPeriod,setRequestedPeriod]=useState(null);
  const [autoPeriod,setAutoPeriod]=useState('24h');
  const period = requestedPeriod ?? autoPeriod;
  const [bounds,setBounds]=useState(null);
  const [dates,setDates]=useState(null), [appliedDates,setAppliedDates]=useState(null);
  const [revision,refresh]=useState(0), [data,setData]=useState(null), [error,setError]=useState('');
  const {live,error:liveError}=useLiveMonitor(revision,paused,()=>{
    if (period!=='custom' || appliedDates) updateReport(n=>n+1);
  });
  const groups=flowGroups(live || emptyLive,site);
  const scope=historyScope(data?.rows || [],site,wanted,live || emptyLive);
  const flow={groups,live,site,setSite,paused,error:liveError,onDay,model:scope.model,names:scope.names,setWanted,revision,completed};
  const scopedData=data && {...data,rows:scope.rows,undated_tokens:site ? 0 : data.undated_by_model[scope.model] || 0};
  const [loading,setLoading]=useState(true);
  const [showLoader,setShowLoader]=useState(false);
  const choosingDates = period==='custom' && !appliedDates;
  const editedDates = Boolean(appliedDates && dates!==appliedDates);
  useEffect(()=>{
    const controller=new AbortController();
    setLoading(true);setShowLoader(false);setError('');
    const timer=setTimeout(()=>setShowLoader(true),250);
    async function load() {
      if (choosingDates) {
        const bounds = await api('admin/monitor/dates', {signal:controller.signal});
        if (!controller.signal.aborted) {setBounds(bounds);setDates(bounds);}
        return;
      }
      const periods = requestedPeriod ? [requestedPeriod] : ['24h', '7d', '30d'];
      for (const candidate of periods) {
        if (!requestedPeriod) setAutoPeriod(candidate);
        const params = new URLSearchParams({period: candidate, ...appliedDates});
        const report = await api('admin/monitor?' + params, {signal: controller.signal});
        if (controller.signal.aborted) return;
        if (requestedPeriod || candidate === '30d' || report.rows.some(row => row.tokens != null)) {
          setData({...report, viewKey:[candidate,appliedDates?.from,appliedDates?.to,revision].join('/')});
          return;
        }
      }
    }
    load().catch(e=>{
      if (controller.signal.aborted) return;
      if (e.status===401 || e.status===403) setData(null);
      setError(e.message);
    }).finally(()=>{
      clearTimeout(timer);
      if (!controller.signal.aborted) {setLoading(false);setShowLoader(false);}
    });
    return ()=>{clearTimeout(timer);controller.abort();};
  },[requestedPeriod,appliedDates,revision,choosingDates,completed]);
  function onDay(day, name) {
    const range={from:day,to:day};
    setWanted(name);
    setView('cases');
    setRequestedPeriod('custom');
    setDates(range);
    setAppliedDates(range);
    setBounds(null);
    setData(null);
  }
  function choosePeriod(next) {
    if (requestedPeriod===next && next!=='custom') return;
    setRequestedPeriod(next);
    if (next==='custom') setData(null);
    setError('');
    setAppliedDates(null);
    setDates(null);
    setBounds(null);
    if (next==='custom' && requestedPeriod===next) refresh(n=>n+1);
  }
  function reload() {
    setRequestedPeriod(period);
    refresh(n=>n+1);
  }
  const showReport = !choosingDates && !editedDates;
  const rangeLabel = period==='custom' ? '自訂區間' : periodOptions.find(([key])=>key===period).slice(1).join(' ');
  return <>
    {headingDetails && showReport && data && createPortal(<>
      <small>{dateFormat.format(stamp(data.start))} — {dateFormat.format(stamp(data.end-1))} · 更新於 {timeFormat.format(stamp(data.updated))}</small>
      {showLoader && <small className="mon-updating" role="status">正在更新{rangeLabel}…</small>}
    </>, headingDetails)}
    {headingActions && createPortal(<>
        <div className="mon-tabs" role="group" aria-label="監測時間範圍">
          {periodOptions.map(([key,label,unit])=><button key={key} aria-pressed={period===key} onClick={()=>choosePeriod(key)}>
            {unit ? <><b>{label}</b> {unit}</> : label}
          </button>)}
        </div>
        <button className="mon-refresh" disabled={editedDates} onClick={reload}>
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7"
            strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M20 7v5h-5"/><path d="M20 12a8 8 0 1 0-2.4 5.7M20 12a8 8 0 0 0-2.4-5.7"/></svg>
          重新整理
        </button>
    </>, headingActions)}
    <div className="flow-toolbar">
      <div className="flow-switch" role="group" aria-label="監測頁面">
        {Object.entries(views).map(([key,label])=>
          <button key={key} aria-pressed={view===key} onClick={()=>setView(key)}>{label}</button>)}
      </div>
      {period==='custom' && !bounds && appliedDates && <small>{appliedDates.from}</small>}
      <div className="flow-filters">
        {view!=='live' && scope.names.length>1 ? <label>歷史用量<select value={scope.model} onChange={e=>setWanted(e.target.value)}>
          {scope.names.map(m=><option key={m} value={m}>{historyLabel(m)}</option>)}</select></label>
          : scope.names.length>0 && <small title={historyLabel(scope.model)}>歷史用量 · {historyLabel(scope.model)}</small>}
        {(live?.sites.length>1 || site) && <select aria-label="執行主機" value={site} onChange={e=>setSite(e.target.value)}>
          <option value="">全部主機</option>
          {live?.sites.map(h=><option key={h.name}>{h.name}</option>)}
        </select>}
        <button aria-pressed={paused} onClick={()=>setPaused(!paused)} title="控制即時流向更新">
          <Icon name={paused?'resume':'pause'} size={15}/>{paused?'繼續更新':'暫停更新'}
        </button>
      </div>
    </div>
    {period==='custom' && bounds?.from && <MonitorDateRange bounds={bounds} dates={dates}
      onChange={next=>{setDates(next);setError('');}}
      onApply={()=>{
        setError('');
        if (dates===appliedDates) reload();
        else setAppliedDates(dates);
      }}/>}
    {error && <p role="alert">{showReport && data ? '更新失敗，顯示上次載入的資料。' : ''}{error}</p>}
    {!error && !showReport && (!dates || dates.from===null) && <p role="status">{dates?'目前沒有已記錄日期的提問。':'正在讀取可用日期…'}</p>}
    {showReport && data && <div aria-busy={loading}>
      {view==='live' && <>
        <MonitorSummary data={scopedData} groups={groups} ready={!!live}
          onAnalysis={key=>{setMetric(key); setView('analysis');}}/>
        <MonitorFlow {...flow}/>
      </>}
      <Dashboard key={JSON.stringify([data.viewKey,site,scope.model])}
        {...{metric,setMetric,rankLimit,setRankLimit,reload,view,setView}}
        data={scopedData} flow={flow}/>
    </div>}
    {inlineLoading
      ? showReport && !data && showLoader && !error && <div className="mon-inline-load mon-loader-content" role="status">
          <span className="mon-load-ring" aria-hidden="true" />正在載入{rangeLabel}的用量
        </div>
      : <CircleLoader active={showReport && !data && showLoader && !error} ready={Boolean(showReport && data)} label={rangeLabel}/>}
  </>;
}
