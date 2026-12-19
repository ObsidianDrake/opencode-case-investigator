import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import api from '../api';
import processor from '../../assets/opencode-processor.svg';
import { caseUrl, shortModel } from './monitorFlow';
import MonitorCalendar from './MonitorCalendar';
import './monitor-flow.css';

const icons = {
  server: 'M4 3h16v7H4zM4 14h16v7H4zM8 6.5h.1M8 17.5h.1',
  model: 'm12 2 9 5v10l-9 5-9-5V7zm0 10 9-5M3 7l9 5v10',
  expand: 'M3 9V3h6m6 0h6v6m0 6v6h-6m-6 0H3v-6',
  close: 'M5 5l14 14M5 19 19 5',
  moon: 'M20 15a9 9 0 0 1-11-12A9.5 9.5 0 1 0 20 15Z',
  pulse: 'M2 12h5l3-8 4 16 3-8h5',
  pause: 'M8 5v14m8-14v14',
  resume: 'M7 4v16l12-8Z'
};

export function Icon({ name, size=17 }) {
  return <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor"
    strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={icons[name]}/></svg>;
}

export function useLiveMonitor(revision, paused, onFinish) {
  const [live,setLive] = useState(null);
  const [error,setError] = useState('');
  const last = useRef([]);
  const finish = useRef(onFinish);
  finish.current = onFinish;
  useEffect(() => {
    if (paused) return;
    const controller = new AbortController();
    let timer, busy = false;
    async function poll() {
      clearTimeout(timer);
      if (busy || document.hidden) return;
      busy = true;
      try {
        const next = await api('admin/monitor/live', { signal:controller.signal, cache:'no-store' });
        if (controller.signal.aborted) return;
        const completed = last.current.some(r => !next.active.some(n => r.cid === n.cid));
        last.current = next.active;
        setLive(next);
        setError('');
        if (completed) finish.current();
      } catch (err) {
        if (controller.signal.aborted) return;
        setLive(null);
        setError(err.message);
      } finally {
        busy = false;
        if (!controller.signal.aborted) timer = setTimeout(poll, 4000);
      }
    }
    poll();
    document.addEventListener('visibilitychange',poll);
    return () => {
      document.removeEventListener('visibilitychange',poll);
      controller.abort();
      clearTimeout(timer);
    };
  },[paused, revision]);
  return {live,error};
}

function elapsed(ms) {
  const seconds = Math.floor(ms/1000);
  return Math.floor(seconds/60) + ':' + String(seconds%60).padStart(2,'0');
}

export function ActiveList({ rows, filtered, onClear }) {
  if (!rows.length) return <div className="flow-empty">
    <Icon name="moon" size={27}/>
    {filtered ? <>此主機目前沒有進行中的案件<button onClick={onClear}>顯示全部主機</button></> : '目前沒有進行中的案件'}
  </div>;
  return <div className="flow-list">{rows.map(r =>
    <a href={caseUrl(r)} key={r.cid}>
      <b>#{r.cid}</b>
      <span><strong>{r.program}</strong><small>{r.site} · {r.login} · {r.preparing ? '準備中' : shortModel(r.model)}</small></span>
      <time>{elapsed(r.elapsed_ms)}</time>
    </a>)}</div>;
}

function Wire({ d, color, idle, dim, index=0 }) {
  const duration = 2 + index%4 * .32;
  return <g opacity={dim ? .1 : idle ? .32 : .92} fill="none" stroke={color}>
    <path d={d} strokeWidth="6" opacity=".1"/>
    <path d={d} strokeWidth="1.4" vectorEffect="non-scaling-stroke" opacity=".78"/>
    {!idle && [0,1].map(k => <g key={k} stroke="none" className="flow-particle">
      <circle r="6" fill={color} opacity=".24"/><circle r="2.7" fill={color}/><circle r="1.4" fill="white"/>
      <animateMotion path={d} begin={-(index*.74+k*duration/2)+'s'} dur={duration+'s'} repeatCount="indefinite"/>
    </g>)}
  </g>;
}

const middle = (i,n) => (i+.5)/n;
const pos = (x,y,w,h,tone) => ({left:100*x/w+'%',top:100*y/h+'%', '--tone':tone});
const curve = (x,y,u,v,vertical) => vertical
  ? 'M'+x+' '+y+'C'+x+' '+(y+v)/2+' '+u+' '+(y+v)/2+' '+u+' '+v
  : 'M'+x+' '+y+'C'+(x+u)/2+' '+y+' '+(x+u)/2+' '+v+' '+u+' '+v;

function Diagram({ groups, site, setSite, paused, showCases }) {
  const {hosts,models,active} = groups;
  const box = useRef(null), wires = useRef(null);
  const [small,setSmall] = useState(false);
  const [focus,setFocus] = useState(null);
  useLayoutEffect(() => {
    const resize = new ResizeObserver(([entry]) => setSmall(entry.contentRect.width < 760));
    resize.observe(box.current);
    return () => resize.disconnect();
  },[]);
  useLayoutEffect(() => {
    if (paused) wires.current.pauseAnimations();
    else wires.current.unpauseAnimations();
  },[paused]);
  // Keep one coordinate system for HTML nodes and SVG routes.
  const mobile = small && Math.max(hosts.length,models.length)<=2;
  const idle = !active.length;
  const w = mobile ? 360 : 1000;
  const h = mobile ? (idle ? 355 : 492) : Math.max(336,hosts.length*148,models.length*132);
  const cx = mobile || idle ? w*.5 : 540, cy = mobile ? h*(idle ? .45 : .55) : h*.45;
  const hostX = i => mobile ? w*middle(i,hosts.length) : 105;
  const hostY = i => mobile ? 42 : h*middle(i,hosts.length);
  const selected = active.find(r => r.cid===focus);
  const paths = [], jobs = [];
  hosts.forEach((host,i) => {
    const x=hostX(i)+(mobile ? 0 : 85), y=hostY(i)+(mobile ? 30 : 0);
    if (!host.cases.length) paths.push(<Wire key={'idle'+i} d={curve(x,y,cx,cy,mobile)} color={host.tone} idle/>);
    const shown = host.cases.slice(0,3);
    shown.forEach((r,j) => {
      const extra = j===2 && host.cases.length>3;
      const jx=mobile ? x : 323, jy=mobile ? 144+(j-(shown.length-1)/2)*43 : y+(j-(shown.length-1)/2)*43;
      const dim = !!selected && selected.cid!==r.cid;
      const bend = (x<cx ? -1 : 1)*(72+j*5);
      const upstream = mobile && j ? 'M'+x+' '+y+'q'+bend+' 0 '+bend+' 23V'+jy+'H'+x : curve(x,y,mobile ? jx : jx-84,jy,mobile);
      const downstream = mobile ? 'M'+jx+' '+jy+'h'+(-bend)+' Q'+(jx-bend)+' '+cy+' '+cx+' '+cy
        : curve(jx+84,jy,cx,cy+(jy-cy)*.22,false);
      paths.push(<Wire key={'in'+r.cid} d={upstream} color={host.tone} index={i+j} dim={dim}/>,
        <Wire key={'out'+r.cid} d={downstream} color={host.tone} index={i+j+1} dim={dim}/>);
      const style = pos(jx,jy,w,h,host.tone);
      const clear = () => setFocus(null);
      jobs.push(extra
        ? <button key={r.cid} className="flow-job" style={style} onClick={()=>showCases({site:host.name})}>另有 {host.cases.length-2} 件</button>
        : <a key={r.cid} className="flow-job" style={style} data-dim={dim} href={caseUrl(r)}
            title={'#'+r.cid+' '+r.program+' · '+r.login} onFocus={()=>setFocus(r.cid)} onBlur={clear}
            onMouseEnter={()=>setFocus(r.cid)} onMouseLeave={clear}>
            <b>#{r.cid}</b><span>{r.program}</span>
          </a>);
    });
  });
  const outputs = models.map((m,i) => {
    const x = mobile ? w*middle(i,models.length) : 866;
    const y = mobile ? h-59 : models.length===1 ? cy : h*middle(i,models.length);
    const tone = '#b296ff';
    const lanes = hosts.flatMap(host => host.cases.filter(r=>r.model===m.name).map(r=>({...r,tone:host.tone})));
    if (!lanes.length) lanes.push({tone});
    lanes.forEach((r,j) => {
      const delta = (j-(lanes.length-1)/2)*Math.min(16,88/lanes.length);
      const side = mobile && models.length>1 ? (i ? 1 : -1) : j%2 ? 1 : -1;
      const endX = mobile ? x : x-110, endY = mobile ? y-45 : y;
      const path = mobile
        ? 'M'+cx+' '+cy+'C'+(cx+side*(126+Math.abs(delta)))+' '+(cy+88)+' '+(endX+side*48)+' '+(endY-30)+' '+endX+' '+endY
        : 'M'+cx+' '+(cy+delta*.6)+'C'+(cx+152)+' '+(cy+delta*1.72)+' '+(endX-78)+' '+(endY+delta*1.48)+' '+endX+' '+endY;
      paths.push(<Wire key={'model'+i+'-'+j} d={path} idle={idle} color={r.tone}
        dim={!!selected && selected.cid!==r.cid} index={j+2}/>);
    });
    const label = models.some(other=>other!==m && shortModel(other.name)===shortModel(m.name))
      ? m.name : shortModel(m.name);
    return <button key={m.name} className="flow-node flow-model" style={pos(x,y,w,h,tone)}
      data-dim={!!selected && selected.model!==m.name} data-idle={idle}
      title={(m.name || 'OpenCode 預設')+' · 本次請求已回報的平均輸出速度，尚無完整回報時顯示 —'}
      onClick={()=>showCases({model:m.name})}>
      <Icon name="model" size={24}/><span><strong>{label}</strong>
        <small><b>{m.rate==null ? '—' : +m.rate.toFixed(1)}</b> {idle ? 'tok/s' : 'tok/s 平均'}</small></span>
      <small><Icon name="pulse" size={15}/>{m.cases.length} 個工作階段</small>
    </button>;
  });
  return <div ref={box} className="flow-canvas">
    <div className="flow-map" data-mobile={mobile} data-idle={idle} data-paused={paused} style={{height:h}}>
      <svg ref={wires} className="flow-wires" aria-hidden="true" viewBox={'0 0 '+w+' '+h} preserveAspectRatio="none">{paths}</svg>
      {hosts.map((host,i)=><button className="flow-node flow-host" key={host.name}
        aria-pressed={site===host.name} title={site===host.name?'清除主機篩選':'篩選 '+host.name}
        data-dim={!!selected && selected.site!==host.name} data-idle={!host.cases.length}
        style={pos(hostX(i),hostY(i),w,h,host.tone)} onClick={()=>setSite(site===host.name ? '' : host.name)}>
        <Icon name="server" size={23}/><span><strong>{host.name}</strong><small><b>{host.cases.length}</b> 件調查中</small></span>
      </button>)}
      {jobs}
      <div className="flow-chip" style={pos(cx,cy,w,h)}>
        <img src={processor} alt=""/><strong>OpenCode</strong><small>investigate-web</small>
      </div>
      {outputs}
    </div>
  </div>;
}

function Modal({ children, close, name }) {
  const dialog = useRef(null);
  useLayoutEffect(()=>{
    const node = dialog.current;
    node.showModal();
    return () => node.close();
  },[]);
  return <dialog ref={dialog} className="flow-modal" aria-label={name}
    onCancel={close} onClick={e=>{if(e.target===dialog.current) close();}}>{children}</dialog>;
}

export default function MonitorFlow({ groups, live, site, setSite, paused, error, onDay, model, revision, completed }) {
  const [mode,setMode]=useState('flow'), [full,setFull]=useState(false), [list,showCases]=useState(null);
  const modes = {flow:'即時流向', sky:'3D 天際線', heat:'熱力圖'};
  const title = mode==='flow' ? '即時查案流向' : '年度 Token 用量';
  const status = paused ? '已暫停' : error ? '連線中斷' : !live ? '連線中' :
    groups.filtered ? '篩選後 0 件' : !groups.active.length ? '待機中' : '調查中';
  const panel = <section className="mon-card flow-panel">
    <div className="flow-head">
      <h2>{title}</h2>
      {mode==='flow' && <span className="flow-status" role="status" data-active={status==='調查中'}>
        <Icon name={status==='待機中'?'moon':'pulse'} size={14}/>{status}</span>}
      <div className="flow-switch">{Object.entries(modes).map(([key,text])=>
        <button key={key} aria-pressed={mode===key} onClick={()=>setMode(key)}>{text}</button>)}</div>
      <button aria-label={full?'縮小':'放大'} onClick={()=>setFull(!full)}><Icon name={full?'close':'expand'}/></button>
    </div>
    {mode==='flow' ? live ? <Diagram {...{groups,site,setSite,paused,showCases}}/> :
      <div className="flow-empty">{error || '正在載入查案狀態…'}</div>
      : <MonitorCalendar key={JSON.stringify([site,model,revision,completed])}
          {...{site,model,live:live || {active:[],sites:[]},sky:mode==='sky',onDay}}/>}
  </section>;
  return <>
    {full ? <Modal name={title} close={()=>setFull(false)}>{panel}</Modal> : panel}
    {list && <Modal name="進行中案件" close={()=>showCases(null)}>
      <section className="mon-card flow-detail"><div className="mon-line">
        <h2>{list.site || shortModel(list.model)}</h2>
        <button onClick={()=>showCases(null)} aria-label="關閉"><Icon name="close"/></button>
      </div><ActiveList rows={groups.active.filter(r=>list.site ? r.site===list.site : r.model===list.model)}/></section>
    </Modal>}
  </>;
}
