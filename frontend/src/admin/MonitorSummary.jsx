import { formatMinutes, formatTokens, median } from './monitorDistribution';
import { Icon } from './MonitorFlow';

function metrics(rows) {
  const cases = new Map();
  const durations = [];
  let total = 0, known = false;
  for (const row of rows) {
    const entry = cases.get(row.cid) || { complete:true, tokens:0 };
    entry.complete &&= row.tokens!=null && !row.partial;
    entry.tokens += row.tokens ?? 0;
    cases.set(row.cid,entry);
    total += row.tokens ?? 0;
    known ||= row.tokens!=null;
    for (const ms of row.durations_ms) durations.push(ms);
  }
  const samples = [...cases.values()].filter(c=>c.complete).map(c=>c.tokens);
  return [known || !rows.length ? total : null, median(samples), median(durations)];
}

function Spark({values}) {
  const maximum=Math.max(1,...values);
  const n=values.length;
  if (n<2 || !values.some(Boolean)) return null;
  return <svg aria-hidden="true" viewBox="0 0 100 38">
    {values.map((v,i)=>v==null ? null : <rect key={i} rx="1" x={i*100/n}
      y={36-34*v/maximum} height={2+34*v/maximum} width={76/n} fill="currentColor"/>)}
  </svg>;
}

export default function MonitorSummary({ data, groups, ready, onAnalysis }) {
  const cards = [['區間 Token 用量',formatTokens,'cid'],['每案 Token 中位數',formatTokens,'tokens'],
    ['OpenCode 耗時中位數',formatMinutes,'time']];
  const values = metrics(data.rows);
  const length=Math.ceil((data.end-data.start)/data.step);
  const bins=Array.from({length:Math.min(30,length)},()=>[]);
  for (const r of data.rows) bins[Math.floor(r.bucket*bins.length/length)].push(r);
  const series = bins.map(metrics);
  return <div className="flow-kpis">
    <div className="mon-card"><span>進行中案件</span><strong>{ready ? groups.active.length : '—'} <small>件</small></strong>
      <Icon name={groups.active.length?'pulse':'moon'} size={34}/></div>
    {cards.map(([label,format,metric],i)=>
      <button className="mon-card" key={label} onClick={()=>onAnalysis(metric)}
        title={i===0 && data.rows.some(r=>r.partial) ? '僅計已回報用量' : '查看用量分析'}>
        <span>{label}</span><strong>{format(values[i])}</strong>
        <Spark values={series.map(sample=>sample[i])}/>
      </button>)}
  </div>;
}
