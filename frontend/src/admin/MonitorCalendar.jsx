import { useEffect, useMemo, useRef, useState } from 'react';
import api from '../api';
import { calendarDays, historyLabel, historyScope } from './monitorFlow';
import { formatTokens } from './monitorDistribution';

const initialView = { angle:.36, tilt:.68 };
const dayLabel = d => d.day + ' · ' + d.cases + ' 件 · ' +
  (d.cases && !d.known ? '待回報' : d.tokens.toLocaleString('zh-TW') + ' tokens');

function Skyline({ days, max, offset, select, hover }) {
  const [view,setView] = useState(initialView);
  const drag = useRef(null), moved = useRef(false);
  const width = 1100, height = 310;
  const bars = useMemo(() => {
    const {angle,tilt} = view;
    const ca=Math.cos(angle), sa=Math.sin(angle), si=Math.sin(tilt), co=Math.cos(tilt);
    const span=54*Math.abs(ca)+12*Math.abs(sa), depth=54*Math.abs(sa)+12*Math.abs(ca);
    const scale=Math.min((width-20)/span,(height-18)/(depth*si+8.5*co));
    // Orthographic projection. Sort far to near and choose the visible
    // side faces from the bearing so the chart can rotate a full turn.
    const project = (x,z,y=0) =>
      [width/2+(x*ca-z*sa)*scale, height/2+(4*co+(x*sa+z*ca)*si-y*co)*scale].join(',');
    const sx=sa>0 ? .41 : -.41, sz=ca>0 ? .57 : -.57;
    const blocks = days.map((day,i) => {
      const x=Math.floor((i+offset)/7)-26, z=((i+offset)%7-3)*1.5;
      const q=day.tokens/max, h=q*8.2+.1;
      const a=project(x-sx,z-sz,h), b=project(x-sx,z+sz,h);
      const c=project(x+sx,z+sz,h), d=project(x+sx,z-sz,h);
      const foot=project(x+sx,z+sz);
      const front=[b,c,foot,project(x-sx,z+sz)].join(' ');
      const side=[c,d,project(x+sx,z-sz),foot].join(' ');
      const top=[a,b,c,d].join(' ');
      return { day,front,side,top,depth:x*sa+z*ca,q };
    });
    return blocks.sort((a,b) => a.depth-b.depth);
  },[days,view,max,offset]);
  return <>
    <svg viewBox={'0 0 '+width+' '+height} className="flow-sky" aria-label="每日 Token 用量，拖曳旋轉"
      onPointerDown={e=>{
        moved.current=false;
        drag.current={x:e.clientX,y:e.clientY,...view};
      }} onPointerMove={e=>{
        const start=drag.current;
        if (!start) return;
        const dx=e.clientX-start.x, dy=e.clientY-start.y;
        if (Math.abs(dx)+Math.abs(dy)<5 && !moved.current) return;
        moved.current=true;
        e.currentTarget.setPointerCapture(e.pointerId);
        setView({angle:start.angle+dx*.009,tilt:Math.min(1.35,Math.max(.17,start.tilt-dy*.008))});
      }} onPointerUp={()=>{drag.current=null;}} onPointerCancel={()=>{drag.current=null;}}
      onPointerLeave={()=>{drag.current=null;hover(null);}}>
      {bars.map(({day,front,side,top,q}) => <g key={day.day}
        onPointerEnter={()=>{if (!drag.current) hover(day);}}
        onClick={()=>{if (!moved.current) select(day);}}>
        <polygon points={front} fill={'hsl(257 75% '+(27+q*30)+'%)'}/>
        <polygon points={side} fill={'hsl(257 74% '+(20+q*25)+'%)'}/>
        <polygon points={top} fill={day.cases&&!day.known?'#bc9857':'hsl(257 78% '+(36+q*50)+'%)'}/>
      </g>)}
    </svg>
    <div className="mon-line"><small>拖曳旋轉，點選柱體查看當日案件</small>
      <button onClick={()=>setView(initialView)}>重設視角</button></div>
  </>;
}

function Heatmap({days, max, offset, select, hover}) {
  return <>
    <div className="flow-heat" onPointerLeave={()=>hover(null)}>
      {['一','三','五','日'].map((label,i)=>
        <small key={label} style={{gridColumn:1,gridRow:i*2+2}}>{label}</small>)}
      {days.map((d,i)=>{
        const column=Math.floor((i+offset)/7)+2;
        const row=(i+offset)%7+2;
        const first=d.day.endsWith('-01');
        return <button key={d.day} style={{gridColumn:column,gridRow:row,
          '--intensity':d.tokens ? (.15+.85*(d.tokens/max)**.65) : .055}}
          data-missing={!!d.cases && !d.known} aria-label={dayLabel(d)} title={dayLabel(d)}
          onClick={()=>select(d)} onFocus={()=>hover(d)} onBlur={()=>hover(null)} onPointerEnter={()=>hover(d)}>
          {first && column<54 && <small style={{'--row':row-1}}>{Number(d.day.slice(5,7))}月</small>}
        </button>;
      })}
    </div>
    <small>紫色越亮代表用量越高，琥珀色代表待回報。點選方格查看當日案件。</small>
  </>;
}

export default function MonitorCalendar({site, model, live, sky, onDay}) {
  const [report,setReport]=useState(null);
  const [wanted,setWanted]=useState(model), [error,setError]=useState('');
  const initialLive=useRef(live);
  const [over,hover]=useState(null);
  useEffect(()=>{
    const controller=new AbortController();
    api('admin/monitor/annual',{signal:controller.signal}).then(setReport)
      .catch(err=>{if (!controller.signal.aborted) setError(err.message);});
    return ()=>controller.abort();
  },[]);
  const scope=useMemo(()=>report && historyScope(report.rows,site,wanted,initialLive.current),[report,site,wanted]);
  const days=useMemo(()=>report && calendarDays(report.start,scope.rows),[report,scope]);
  if (!report) return <div className="flow-empty">{error || '載入年度用量…'}</div>;
  const max=Math.max(1,...days.map(d=>d.tokens));
  const total=days.reduce((sum,d)=>sum+d.tokens,0);
  const offset=(new Date(report.start).getUTCDay()+6)%7;
  const select=d=>{hover(d); if (d.cases) onDay(d.day,scope.model);};
  const Chart=sky ? Skyline : Heatmap;
  return <div className="flow-year">
    <div className="mon-line"><span>近 365 天　<b>{formatTokens(total)} Token</b></span>
      {scope.names.length>1 ? <label>年度模型<select value={scope.model} onChange={e=>{setWanted(e.target.value);hover(null);}}>
        {scope.names.map(m=><option key={m} value={m}>{historyLabel(m)}</option>)}</select></label>
        : <small>{scope.names.length ? historyLabel(scope.model) : '尚無年度紀錄'}</small>}</div>
    <div className="flow-plot"><Chart {...{days,max,offset,hover,select}}/></div>
    <div className="flow-day">{over ? dayLabel(over) : days[0].day+' — '+days[364].day}</div>
  </div>;
}
