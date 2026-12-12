import { useEffect, useState } from 'react';

export default function IntakePreloader({ theme, reveal, onRevealed }) {
  const [seconds, setSeconds] = useState(0);
  useEffect(() => {
    if (reveal) return;
    const start = performance.now();
    const timer = setInterval(() => setSeconds(Math.floor((performance.now() - start) / 1000)), 1000);
    return () => clearInterval(timer);
  }, [reveal]);

  const elapsed = [Math.floor(seconds / 60), seconds % 60].map(value => String(value).padStart(2, '0')).join(':');
  return <div className="intake-preloader" data-theme={theme} data-reveal={reveal ? true : undefined}
    aria-hidden={reveal ? true : undefined}
    onAnimationEnd={event => {
      if (reveal && event.target === event.currentTarget) onRevealed();
    }}>
    <div className="intake-preloader-copy">
      <strong role="status" aria-label="正在準備調查資料">
        <span aria-hidden="true">正在準備</span><span aria-hidden="true">調查資料</span>
      </strong>
      <time dateTime={'PT' + seconds + 'S'} aria-label={'已等待 ' + seconds + ' 秒'}>{elapsed}</time>
    </div>
  </div>;
}
