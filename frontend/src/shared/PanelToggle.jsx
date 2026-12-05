export default function PanelToggle({ side, open, controls, label, onClick }) {
  const description = (open ? '收合' : '展開') + label;
  const pointsLeft = side === 'left' ? open : !open;
  return <button type="button" className="panel-toggle" aria-label={description} title={description}
    aria-controls={controls} aria-expanded={open} onClick={onClick}>
    <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor"
      strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <rect x="2" y="4" width="20" height="16" rx="2" />
      <path d={side === 'left' ? 'M8 4v16' : 'M16 4v16'} />
      <g transform={side === 'left' ? 'translate(15 12)' : 'translate(9 12)'}>
        <path d={pointsLeft ? 'M1.5 -3l-3 3 3 3' : 'M-1.5 -3l3 3 -3 3'} />
      </g>
    </svg>
  </button>;
}
