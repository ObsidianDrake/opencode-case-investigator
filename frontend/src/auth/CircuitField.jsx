import { useLayoutEffect, useRef } from 'react';

function noise(x, y) {
  const n = Math.sin(x * 127.1 + y * 311.7) * 43758.5453;
  return n - Math.floor(n);
}

export default function CircuitField() {
  const ref = useRef(null);
  useLayoutEffect(() => {
    const canvas = ref.current;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    const motion = matchMedia('(prefers-reduced-motion: reduce)');
    const field = document.createElement('canvas');
    let width, height, nodes, pulses, pointer, burst, frame, last = -Infinity;

    let target;
    let lastDraw = 0;

    function resize() {
      width = canvas.clientWidth;
      height = canvas.clientHeight;
      if (!width || !height) return;
      const scale = Math.min(devicePixelRatio, 2);
      canvas.width = Math.round(width * scale);
      canvas.height = Math.round(height * scale);
      ctx.setTransform(scale, 0, 0, scale, 0, 0);
      field.width = canvas.width;
      field.height = canvas.height;
      const base = field.getContext('2d');
      base.scale(scale, scale);
      const cells = [];
      for (let y = 6; y < height; y += 12) {
        for (let x = 4; x < width; x += 9) {
          const u = x / width, v = y / height;
          const shape = Math.sin(10*u + 3*v) + Math.cos(13*v - 5*u) + .5*Math.sin(20*u + 12*v);
          const seed = noise(x,y);
          if (shape + .7*seed < -.35) continue;
          base.fillStyle = 'rgba(150,228,203,' + (.1 + .26*seed) + ')';
          base.fillRect(x, y, 2 + seed*2, 2);
          cells.push({x,y});
        }
      }
      const pick = i => cells[Math.floor(noise(i,27)*cells.length)];
      nodes = Array.from({length:Math.min(24,cells.length)}, (_,i) => pick(i));
      pulses = nodes.map((node,i) => ({...node,offset:noise(i,15)*5,period:2.4+noise(i,44)*2.8}));
      draw(performance.now());
    }

    function draw(now) {
      if (!nodes?.length) return;
      const t = motion.matches ? 0 : now / 1000;
      ctx.clearRect(0,0,width,height);
      ctx.drawImage(field,0,0,width,height);
      const destination = pointer || {x:width*(.62+.1*Math.sin(t*.23)),y:height*(.44+.12*Math.sin(t*.31))};
      if (!target || motion.matches) {
        target = { ...destination };
      } else {
        // Decay by elapsed time so the drag feels consistent across refresh rates.
        const elapsed = Math.max(0, Math.min(now - lastDraw, 100));
        const follow = 1 - Math.exp(-elapsed / 260);
        target.x += (destination.x - target.x) * follow;
        target.y += (destination.y - target.y) * follow;
      }
      lastDraw = now;
      let focus = nodes[0];
      for (const n of nodes) {
        if (Math.hypot(n.x-target.x,n.y-target.y)<Math.hypot(focus.x-target.x,focus.y-target.y)) focus=n;
        ctx.strokeStyle='rgba(136,231,234,.18)';
        ctx.beginPath(); ctx.moveTo(n.x,n.y); ctx.lineTo(target.x,target.y); ctx.stroke();
      }
      ctx.font='10px ui-monospace, monospace';
      for (const [i,n] of nodes.entries()) {
        const size=n===focus?18:6;
        ctx.strokeStyle=n===focus?'#88e7ea':'#598579';
        ctx.strokeRect(n.x-size/2,n.y-size/2,size,size);
        if (i%4===0 || n===focus) {
          ctx.fillStyle='#8cb7ac';
          ctx.fillText(Math.round(n.x)+' / '+Math.round(n.y),n.x+size/2+4,n.y-5);
        }
      }
      ctx.strokeStyle='#88e7ea';
      ctx.strokeRect(target.x-5,target.y-5,10,10);
      function signal(x,y,progress,direction) {
        for (let j=0;j<7;j++) {
          ctx.fillStyle='rgba(150,228,203,'+((7-j)/7*(1-progress))+')';
          ctx.fillRect(x+9*direction*(Math.floor(progress*15)-j),y,6,2.5);
        }
      }
      for (const [i,p] of pulses.entries()) {
        const progress=(t+p.offset)%p.period;
        if (progress >= 1) continue;
        signal(p.x,p.y,progress,1);
        if (i % 4 !== 0 || motion.matches) continue;
        const glow = Math.sin(Math.PI * progress) ** 2;
        ctx.save();
        ctx.globalAlpha = glow;
        ctx.shadowColor = '#86f5c9';
        ctx.shadowBlur = 12;
        ctx.fillStyle = '#b3ffda';
        ctx.fillRect(p.x-3,p.y-2,6,4);
        ctx.restore();
      }
      if (burst && !motion.matches) {
        const progress=(now-burst.time)/900;
        if (progress>=1) burst=null;
        else for (const dir of [-1,1]) for (const row of [-1,0,1]) signal(burst.x,burst.y+12*row,progress,dir);
      }
    }
    function tick(now) {
      if (now-last>=33) { draw(now); last=now; }
      frame=requestAnimationFrame(tick);
    }
    function start() {
      cancelAnimationFrame(frame);
      if (motion.matches || document.hidden) draw(performance.now());
      else frame=requestAnimationFrame(tick);
    }
    function move(e) { pointer={x:e.offsetX,y:e.offsetY}; if (motion.matches) draw(performance.now()); }
    function leave() { pointer=null; if (motion.matches) draw(performance.now()); }
    function flash(e) { move(e); burst={...pointer,time:performance.now()}; }
    const observer=new ResizeObserver(resize);
    resize();
    observer.observe(canvas);
    canvas.addEventListener('pointermove',move);
    canvas.addEventListener('pointerleave',leave);
    canvas.addEventListener('pointerdown',flash);
    motion.addEventListener('change',start);
    document.addEventListener('visibilitychange',start);
    start();
    return () => {
      cancelAnimationFrame(frame); observer.disconnect();
      canvas.removeEventListener('pointermove',move);
      canvas.removeEventListener('pointerleave',leave);
      canvas.removeEventListener('pointerdown',flash);
      motion.removeEventListener('change',start);
      document.removeEventListener('visibilitychange',start);
    };
  }, []);
  return <canvas ref={ref} className="login-circuit" aria-hidden="true" />;
}
