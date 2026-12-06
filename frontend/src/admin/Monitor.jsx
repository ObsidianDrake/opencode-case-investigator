import { useEffect, useState } from 'react';
import api from '../api';
import './monitor.css';

const fmt = n => n.toLocaleString('zh-TW');
const dimensions = { user: '使用者', program: '程式', cid: '案件' };
const outcomes = { resolved: '已解決', partial: '部分有幫助', unresolved: '未解決', none: '未填寫' };
const periodNames = { '24h': '24 小時', '7d': '7 天', '30d': '30 天', custom: '自訂' };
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
    item.tokens += row.tokens ?? 0;
    item.known ||= row.tokens != null;
    item.questions += row.questions;
    item.users.add(row.login);
  }
  return [...result.values()].sort((a,b) => b.tokens - a.tokens || b.questions - a.questions);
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
  const peak = bins.findIndex(b => b.tokens === max && b.known);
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
    <div className="mon-hint">{peak>=0 && <button className="mon-peak" onClick={() => select(peak)}>查看尖峰 {label(peak)} ↗</button>}
      {focus!=null && bins[focus] ? hint(focus) : '點選時段，查看當時的用量排行與案件。'}</div>
  </>;
}

function Dashboard({ data, rankLimit, setRankLimit }) {
  const [bucket,setBucket] = useState(null), [tab,setTab] = useState('user');
  const [filter,setFilter] = useState(null), [page,setPage] = useState(0);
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
  const pages = Math.max(1,Math.ceil(cases.length/10));
  function glow(e) {
    const card=e.target.closest('.mon-card');
    if (!card) return;
    const rect=card.getBoundingClientRect();
    card.style.setProperty('--mx', (e.clientX-rect.left)+'px');
    card.style.setProperty('--my', (e.clientY-rect.top)+'px');
  }
  return <>
    <div className="mon-scope">檢視範圍
      {bucket==null && !filter && <span>全部案件</span>}
      {bucket!=null && <button onClick={()=>selectTime(null)}>{(data.step===3600?timeFormat:dateFormat).format(stamp(data.start+bucket*data.step))} ×</button>}
      {filter && <button onClick={()=>selectEntity(null)}>{dimensions[filter.type]} · {filter.label} ×</button>}
    </div>
    <div className="mon-grid" onPointerMove={glow}>
      <section className="mon-card mon-hero"><div className="mon-line"><h2>Token 用量趨勢</h2><div className="mon-legend">━ Token　<i>▮ 提問次數</i></div></div>
        <div className="mon-total">{unknown?'—':fmt(total)} <small>tokens</small></div>
        {partial && <small>資料未完整 · 僅計已回報用量</small>}
        <Trend data={data} rows={data.rows.filter(matches)} bucket={bucket} select={selectTime}/>
      </section>
      <section className="mon-card"><div className="mon-line"><h2>用量排行</h2><label className="mon-rank-limit">前
          <input type="number" min="1" step="1" aria-label="顯示前幾名" defaultValue={rankLimit}
            onChange={e => {
              const count = e.currentTarget.valueAsNumber;
              if (Number.isSafeInteger(count) && count > 0) setRankLimit(count);
            }}
            onBlur={e => { e.currentTarget.value = String(rankLimit); }} />
          名</label></div>
        <div className="mon-tabs">{Object.entries(dimensions).map(([key,label])=><button key={key} aria-pressed={tab===key} onClick={()=>setTab(key)}>{label}</button>)}</div>
        <ol className="mon-ranking">{ranked.map((v,i)=><li key={v.key}><button aria-pressed={filter?.type===tab && filter.key===v.key} onClick={()=>selectEntity(filter?.type===tab && filter.key===v.key?null:{type:tab,key:v.key,label:v.label})}>
          <span>{String(i+1).padStart(2,'0')}</span><b>{v.label}</b><strong>{v.known?fmt(v.tokens):'—'}</strong>
          <progress value={v.tokens} max={ranked[0].tokens||1}/></button></li>)}</ol>{!ranked.length && <p>此範圍沒有提問。</p>}
      </section>
      <section className="mon-card"><h2>使用概況</h2><div className="mon-stats">
        {[[rows.reduce((n,r)=>n+r.questions,0),'提問次數'],[cases.length,'有提問的案件數'],[new Set(rows.map(userKey)).size,'提問人數']].map(([n,label])=><div key={label}><b>{fmt(n)}</b><small>{label}</small></div>)}</div></section>
      <section className="mon-card"><div className="mon-line"><h2>案件成效</h2><small>{cases.length-counts.none} / {cases.length} 案有回饋</small></div>
        <svg className="mon-stack" viewBox="0 0 100 1" preserveAspectRatio="none" aria-hidden="true">{Object.keys(counts).map((k,i,keys)=><rect key={k} className={'mon-'+k} x={100*keys.slice(0,i).reduce((s,key)=>s+counts[key],0)/(cases.length||1)} width={100*counts[k]/(cases.length||1)} height="1"/>)}</svg>
        <div className="mon-outcomes">{Object.entries(outcomes).map(([k,label])=><span key={k}><i className={'mon-'+k}/>{label} {counts[k]}</span>)}</div></section>
      <section className="mon-card mon-wide"><div className="mon-line"><h2>案件明細</h2><small>{cases.length} 件 · 依目前條件</small></div>
        <table><thead><tr>{['案件','程式','提問者','提問次數','Token 用量 ↓','案件回饋'].map(title=><th key={title}>{title}</th>)}</tr></thead>
          <tbody>{cases.slice(page*10,page*10+10).map(c=><tr key={c.key}><td>{c.row.sid?<a href={'./?case='+encodeURIComponent(c.row.sid)}>#{c.key} {c.row.title}</a>:'#'+c.key+'（已刪除）'}</td><td>{c.row.program}</td><td>{[...c.users].join('、')}</td><td>{c.questions}</td><td>{c.known?fmt(c.tokens):'—'}</td><td>{outcomes[c.row.outcome||'none']}</td></tr>)}</tbody></table>
        {!cases.length && <p>此範圍沒有案件。</p>}
        {pages>1 && <div className="mon-pages"><button disabled={!page} onClick={()=>setPage(page-1)}>上一頁</button> {page+1} / {pages} <button disabled={page+1===pages} onClick={()=>setPage(page+1)}>下一頁</button></div>}
      </section>
    </div>
    {data.undated_tokens>0 && <p className="mon-note">歷史用量中有 {fmt(data.undated_tokens)} tokens 無法對應提問時間，未列入本頁區間統計。</p>}
  </>;
}

export default function Monitor() {
  const [rankLimit,setRankLimit] = useState(5);
  const [period,setPeriod]=useState('24h'), [dates,setDates]=useState({from:'',to:''});
  const [revision,refresh]=useState(0), [data,setData]=useState(null), [error,setError]=useState('');
  const ready=period!=='custom'||Boolean(dates.from && dates.to);
  useEffect(()=>{
    const controller=new AbortController();
    setData(null);setError('');
    if(ready) api('admin/monitor?'+new URLSearchParams({period,...dates}),{signal:controller.signal})
      .then(v=>{if(!controller.signal.aborted)setData(v);})
      .catch(e=>{if(!controller.signal.aborted)setError(e.message);});
    return ()=>controller.abort();
  },[period,dates,revision,ready]);
  return <main className="monitor"><div className="mon-wrap">
    <div className="mon-top"><strong>✣　DRC 查案助手</strong>　/　<a href="./?view=settings">管理設定</a></div>
    <div className="mon-line mon-heading"><div><h1>系統監測<span>.</span></h1>{data && <small>{dateFormat.format(stamp(data.start))} — {dateFormat.format(stamp(data.end-1))} · 更新於 {timeFormat.format(stamp(data.updated))}</small>}</div>
      <div className="mon-tabs">{Object.entries(periodNames).map(([k,v])=><button key={k} aria-pressed={period===k} onClick={()=>setPeriod(k)}>{v}</button>)}<button onClick={()=>refresh(revision+1)}>重新整理</button></div></div>
    {period==='custom' && <div className="mon-dates">{[['from','起始日期'],['to','結束日期']].map(([k,label])=><label key={k}>{label}<input type="date" value={dates[k]} onChange={e=>setDates({...dates,[k]:e.target.value})}/></label>)}</div>}
    {error?<p role="alert">{error}</p>:data?<Dashboard data={data} rankLimit={rankLimit} setRankLimit={setRankLimit}/>:<p role="status">{ready?'正在讀取用量…':'請選擇起訖日期。'}</p>}
  </div></main>;
}
