import { useLayoutEffect, useRef } from 'react';

// Rubber Segment's leading edge stretches first, then its trailing edge catches up.
function moveThumb(thumb, left, width, animate) {
  const start = { left: thumb.offsetLeft, width: thumb.offsetWidth };
  thumb.getAnimations().forEach(animation => animation.cancel());
  thumb.style.left = left + 'px';
  thumb.style.width = width + 'px';
  if (!animate || !start.width || window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  const stretchLeft = Math.min(start.left, left);
  const stretchRight = Math.max(start.left + start.width, left + width);
  const squash = left > start.left ? 3 : -3;
  thumb.animate([
    { left: start.left + 'px', width: start.width + 'px', easing: 'cubic-bezier(.23,1,.32,1)' },
    { left: stretchLeft + 'px', width: (stretchRight - stretchLeft) + 'px', offset: .42, easing: 'ease-out' },
    { left: (left + Math.max(0, squash)) + 'px', width: (width - 3) + 'px', offset: .8 },
    { left: left + 'px', width: width + 'px' }
  ], { duration: 420 });
}

export default function RubberNav({ section, sections, navigate }) {
  const nav = useRef(null);
  const thumb = useRef(null);
  const drag = useRef(null);
  const suppressClick = useRef(false);

  useLayoutEffect(() => {
    const current = nav.current.querySelector('[aria-current="page"]');
    moveThumb(thumb.current, current.offsetLeft, current.offsetWidth, true);
    let width = nav.current.offsetWidth;
    const observer = new ResizeObserver(() => {
      if (nav.current.offsetWidth !== width || current.offsetLeft !== parseFloat(thumb.current.style.left) ||
          current.offsetWidth !== parseFloat(thumb.current.style.width)) {
        width = nav.current.offsetWidth;
        moveThumb(thumb.current, current.offsetLeft, current.offsetWidth, false);
      }
    });
    for (const link of nav.current.querySelectorAll('a')) observer.observe(link);
    return () => observer.disconnect();
  }, [section]);

  function beginDrag(event) {
    suppressClick.current = false;
    const link = event.target.closest('a[aria-current="page"]');
    if (!navigate || !link || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    drag.current = { id: event.pointerId, x: event.clientX, left: link.offsetLeft, width: link.offsetWidth, moved: false };
  }

  function slide(event) {
    const gesture = drag.current;
    if (!gesture || gesture.id !== event.pointerId) return;
    const distance = event.clientX - gesture.x;
    if (!gesture.moved && Math.abs(distance) < 4) return;
    if (!gesture.moved) nav.current.setPointerCapture(event.pointerId);
    gesture.moved = true;
    const links = nav.current.querySelectorAll('a');
    const last = links[links.length - 1];
    const left = Math.max(links[0].offsetLeft, Math.min(last.offsetLeft + last.offsetWidth - gesture.width, gesture.left + distance));
    moveThumb(thumb.current, left, gesture.width, false);
  }

  function release(event) {
    const gesture = drag.current;
    if (!gesture || gesture.id !== event.pointerId) return;
    drag.current = null;
    if (!gesture.moved) return;
    suppressClick.current = true;
    const links = Array.from(nav.current.querySelectorAll('a'));
    const x = event.clientX - nav.current.getBoundingClientRect().left;
    const target = event.type === 'pointercancel' ? links.find(a => a.dataset.section === section)
      : links.reduce((best, link) => Math.abs(link.offsetLeft + link.offsetWidth / 2 - x) <
          Math.abs(best.offsetLeft + best.offsetWidth / 2 - x) ? link : best);
    if (target.dataset.section !== section) navigate(target.dataset.section, target.href);
    else moveThumb(thumb.current, target.offsetLeft, target.offsetWidth, true);
  }

  return <nav ref={nav} className="settings-sections" aria-label="設定分類" onPointerDown={beginDrag}
    onPointerMove={slide} onPointerUp={release} onPointerCancel={release}
    onPointerLeave={() => { if (!drag.current?.moved) drag.current = null; }}>
    <span ref={thumb} className="rubber-thumb" aria-hidden="true" />
    {Object.entries(sections).map(([slug, { label }]) => <a key={slug} data-section={slug} draggable={false} href={'setting/' + slug}
      aria-current={section === slug ? 'page' : undefined}
      onClick={event => {
        if (suppressClick.current && event.detail) { suppressClick.current = false; event.preventDefault(); return; }
        if (!navigate || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
        event.preventDefault();
        if (slug !== section) navigate(slug, event.currentTarget.href);
      }}>{label}</a>)}
  </nav>;
}
