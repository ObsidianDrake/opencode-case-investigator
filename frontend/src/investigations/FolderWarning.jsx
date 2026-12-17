import { useEffect, useRef, useState } from 'react';
import copyText from '../shared/copyText';

function followPointer({ currentTarget, clientX, clientY }) {
  const bounds = currentTarget.getBoundingClientRect();
  currentTarget.style.setProperty('--glow-x', (clientX - bounds.left) + 'px');
  currentTarget.style.setProperty('--glow-y', (clientY - bounds.top) + 'px');
}

export default function FolderWarning({ site, path, reason, checking, recheck }) {
  const code = useRef(null);
  const flap = useRef(null);
  const [status, setStatus] = useState('');
  useEffect(() => {
    if (!status) return;
    const timer = setTimeout(() => setStatus(''), 2400);
    return () => clearTimeout(timer);
  }, [status]);

  async function copyPath() {
    setStatus(await copyText(code.current) ? '已複製' : '請按 Ctrl+C');
  }

  function checkAgain() {
    if (!window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
      flap.current.animate([
        { transform: 'perspective(90px) rotateX(-58deg)', offset: 0.45 },
      ], { duration: 550, easing: 'ease-in-out' });
    }
    recheck();
  }

  return <div className="folder-warning" onPointerMove={followPointer}>
    <div className="folder-details">
      <div role="alert">
        <strong>
          <span className="warning-folder" aria-hidden="true">
            <span className="folder-paper" />
            <span className="folder-flap" ref={flap} />
            <svg width="22" height="22" viewBox="0 0 18 18">
              <circle cx="9" cy="9" r="9" fill="#8c3908" />
              <path d="M9 5v4" stroke="white" strokeWidth="2" strokeLinecap="round" />
              <circle cx="9" cy="13" r="1" fill="white" />
            </svg>
          </span>
          執行目錄無法使用
        </strong>
        <p>{reason}</p>
      </div>
      <div className="folder-path">
        <div className="folder-path-heading">
          <span>{site}</span>
          {path && <button type="button" onClick={copyPath} aria-label="複製完整路徑" title="複製完整路徑">
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor"
              strokeWidth="1.8" strokeLinecap="round" aria-hidden="true">
              <rect x="8" y="8" width="12" height="13" rx="2" />
              <path d="M15 5V4a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2v10a2 2 0 0 0 2 2h1" />
            </svg>
            <span role="status">{status || '複製'}</span>
          </button>}
        </div>
        <code ref={code} tabIndex={path ? 0 : undefined}>{path || '未記錄執行路徑'}</code>
      </div>
      <p>目前無法追問或重試。請恢復原目錄與權限，或使用有效路徑建立新案件。</p>
    </div>
    <button type="button" disabled={checking} onClick={checkAgain}>
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor"
        strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <path d="M20 10a8 8 0 1 0-2 8M20 4v6h-6" />
      </svg>
      {checking ? '正在檢查…' : '重新檢查'}
    </button>
  </div>;
}
