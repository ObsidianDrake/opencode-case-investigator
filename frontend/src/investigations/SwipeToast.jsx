// Adapted from React Bits Swipe Toast for investigation warnings.
// License: ../auth/react-bits-license.md
import { useEffect, useRef, useState } from 'react';
import './swipe-toast.css';

export default function SwipeToast({ title, message, onDismiss }) {
  const [closing, setClosing] = useState(false);
  const drag = useRef(null);

  useEffect(() => {
    function escape(event) {
      if (event.key === 'Escape' && !event.defaultPrevented && !event.isComposing) setClosing(true);
    }
    window.addEventListener('keydown', escape);
    return () => window.removeEventListener('keydown', escape);
  }, []);

  function startDrag(event) {
    if (closing || !event.isPrimary || event.button !== 0 || event.target.closest('button')) return;
    drag.current = { pointer: event.pointerId, start: event.clientY, time: event.timeStamp };
    event.currentTarget.setPointerCapture(event.pointerId);
    event.currentTarget.dataset.dragging = '';
  }

  function moveDrag(event) {
    if (drag.current?.pointer !== event.pointerId) return;
    const offset = event.clientY - drag.current.start;
    const distance = offset < 0 ? Math.max(-8, offset * 0.15) : offset;
    event.currentTarget.style.setProperty('--swipe-y', distance + 'px');
  }

  function endDrag(event) {
    const gesture = drag.current;
    if (gesture?.pointer !== event.pointerId) return;
    drag.current = null;
    const card = event.currentTarget;
    delete card.dataset.dragging;
    const distance = event.clientY - gesture.start;
    const speed = distance / Math.max(1, event.timeStamp - gesture.time);
    if (event.type === 'pointerup' && (distance >= 40 || (distance >= 10 && speed > 0.45))) {
      setClosing(true);
    } else {
      card.style.removeProperty('--swipe-y');
    }
  }

  return <div className="intake-toast" data-closing={closing || undefined}
    onAnimationEnd={event => { if (closing && event.animationName === 'intake-toast-out') onDismiss(); }}>
    <div className="intake-toast-card" onPointerDown={startDrag} onPointerMove={moveDrag}
      onPointerUp={endDrag} onPointerCancel={endDrag} onLostPointerCapture={endDrag}>
      <svg className="intake-toast-icon" aria-hidden="true" viewBox="0 0 24 24">
        <path d="m10.5 4.6-8 13.8a1.7 1.7 0 0 0 1.5 2.5h16a1.7 1.7 0 0 0 1.5-2.5l-8-13.8a1.7 1.7 0 0 0-3 0Z" />
        <path d="M12 9v4.5m0 3v.2" />
      </svg>
      <div className="intake-toast-text" role="alert" aria-atomic="true"><strong>{title}</strong><p>{message}</p></div>
      <button type="button" aria-label="關閉提示" onClick={() => setClosing(true)}>
        <svg aria-hidden="true" viewBox="0 0 16 16"><path d="m4 4 8 8m0-8-8 8" /></svg>
      </button>
      <span className="intake-toast-fuse" aria-hidden="true" onAnimationEnd={() => setClosing(true)} />
    </div>
  </div>;
}
