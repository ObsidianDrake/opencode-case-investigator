import { useRef, useState } from 'react';
import './monitor-date-range.css';

const pad = n => String(n).padStart(2, '0');
const dateMonth = iso => Number(iso.slice(0, 4)) * 12 + Number(iso.slice(5, 7)) - 1;
const clamp = (n, min, max) => Math.max(min, Math.min(n, max));
const sequence = length => Array.from({length}, (_, i) => i);

function Month({ index, offset, first, last, bounds, dates, navigate, pick }) {
  const year = Math.floor(index / 12), month = index % 12;
  const min = first + offset, max = last + offset;
  const firstYear = Math.floor(min / 12), lastYear = Math.floor(max / 12);
  const monthStart = new Date(Date.UTC(year, month, 1));
  const days = new Date(Date.UTC(year, month + 1, 0)).getUTCDate();
  const side = offset ? '右側' : '左側';
  const changeMonth = next => navigate(clamp(next, min, max) - offset);
  return <section className="mon-month" aria-label={year+' 年 '+(month+1)+' 月'}>
    <div className="mon-month-head">
      <select aria-label={side+'年份'} value={year} onChange={e=>changeMonth(Number(e.target.value)*12+month)}>
        {sequence(lastYear-firstYear+1).map(i=><option key={i} value={firstYear+i}>{firstYear+i} 年</option>)}
      </select>
      <select aria-label={side+'月份'} value={month} onChange={e=>changeMonth(year*12+Number(e.target.value))}>
        {sequence(12).filter(m=>year*12+m>=min && year*12+m<=max).map(m=><option key={m} value={m}>{m+1} 月</option>)}
      </select>
      <button aria-label={offset?'下一個月':'上一個月'} disabled={offset?index===max:index===min}
        onClick={()=>changeMonth(index+(offset?1:-1))}>{offset?'›':'‹'}</button>
    </div>
    <div className="mon-month-grid">
      {[...'日一二三四五六'].map(day=><small key={day}>{day}</small>)}
      {sequence(monthStart.getUTCDay()).map(i=><span key={'pad'+i}/>)}
      {sequence(days).map(i=>{
        const date = year+'-'+pad(month+1)+'-'+pad(i+1);
        const edge = date===dates.from || date===dates.to;
        return <button key={date} className={'mon-day'+(edge?' edge':date>dates.from && date<dates.to?' inside':'')}
          aria-label={date} aria-pressed={edge} aria-current={date===bounds.to?'date':undefined}
          disabled={date<bounds.from || date>bounds.to} onClick={()=>pick(date)}>{i+1}</button>;
      })}
    </div>
  </section>;
}

export default function MonitorDateRange({ bounds, dates, onChange, onApply }) {
  const last = dateMonth(bounds.to)-1;
  // Always show two consecutive months, including when all records fall in this month.
  const first = Math.min(dateMonth(bounds.from), last);
  const [left, setLeft] = useState(last);
  const [open, setOpen] = useState(true);
  const toggle = useRef(null);
  function pick(date) {
    if (dates.to) onChange({from:date, to:''});
    else if (date<dates.from) onChange({from:date, to:dates.from});
    else onChange({from:dates.from, to:date});
  }
  return <div className="mon-date-picker" onKeyDown={e=>{
    if (open && e.key==='Escape') {setOpen(false);toggle.current.focus();}
  }}>
    <div className="mon-range-toolbar"><strong>自訂區間</strong><div>
      <button ref={toggle} aria-expanded={open} aria-controls="mon-calendar" onClick={()=>setOpen(!open)}>
        {dates.from.replaceAll('-','/')}　→　{dates.to ? dates.to.replaceAll('-','/') : '結束日期'}　▾
      </button>
      <button className="mon-range-apply" disabled={!dates.to} onClick={()=>{setOpen(false);onApply();}}>確定</button>
    </div></div>
    <div id="mon-calendar" hidden={!open}>
      <div className="mon-months">{[0,1].map(offset=><Month key={offset} index={left+offset} {...{offset,first,last,bounds,dates,pick}} navigate={setLeft}/>)}</div>
      <div className="mon-calendar-footer" aria-live="polite"><span>{dates.to?'點選一天設定新的起始日':'請點選結束日'}</span>
        {dates.to && <span>已選 {(Date.parse(dates.to)-Date.parse(dates.from))/86400000+1} 天</span>}</div>
    </div>
  </div>;
}
