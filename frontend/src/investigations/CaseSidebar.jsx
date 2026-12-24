import { useLayoutEffect, useMemo, useRef, useState } from 'react';
import CaseActions from './CaseActions';
import chipIcon from '../../assets/chip-notch.svg';
import PanelToggle from '../shared/PanelToggle';
import { CaseFeedbackFilter } from './CaseFeedback';
import { caseTitle, caseSubtitle } from './caseTitles';

export default function CaseSidebar({ cases, threadId, loadingCase, inThread, busy, open, onToggle,
  startInvestigation, openCase, onAction, onError }) {
  const [query, setQuery] = useState('');
  const [feedbackFilter, setFeedbackFilter] = useState('');
  const searchInput = useRef(null);
  const currentLink = useRef(null);
  const currentId = inThread ? threadId : null;
  const filter = query.trim().toLocaleLowerCase();
  const visible = useMemo(() => cases.filter(c =>
    (!feedbackFilter || (c.feedback ?? 'unrated') === feedbackFilter) &&
    [c.program, caseTitle(c), caseSubtitle(c)].some(v => v.toLocaleLowerCase().includes(filter))
  ), [cases, filter, feedbackFilter]);

  // Keep the current case in view on navigation, without resetting manual scroll on refresh.
  useLayoutEffect(() => {
    if (open) currentLink.current?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  }, [open, currentId, filter, feedbackFilter]);

  return <aside className="case-panel">
    {open && <div className="intake-brand">
      <img className="brandmark" src={chipIcon} alt="" />DRC查案Agent
    </div>}
    <PanelToggle side="left" open={open} controls="case-controls" label="案件列表"
      onClick={onToggle} />
    <div id="case-controls" hidden={!open}>
    <button id="new" disabled={busy} onClick={startInvestigation}>＋ 建立案件</button>
    <div className="case-search-group">
      <svg className="case-search-icon" viewBox="0 0 24 24" aria-hidden="true">
        <circle cx="10.5" cy="10.5" r="6.5" /><path d="m16 16 4.5 4.5" />
      </svg>
      <input id="case-search" ref={searchInput} type="search" aria-label="搜尋案件對話"
        aria-controls="cases" placeholder="搜尋程式名稱或對話標題"
        value={query} onChange={e => setQuery(e.target.value)} onKeyDown={e => {
          if (e.key === 'Escape' && query && !e.nativeEvent.isComposing) {
            e.preventDefault();
            setQuery('');
          }
        }} />
      {query && <button type="button" className="case-search-clear" aria-label="清除搜尋"
        onClick={() => { setQuery(''); searchInput.current.focus(); }}>
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m6 6 12 12M18 6 6 18" /></svg>
      </button>}
    </div>
    <div className="case-list-heading">
      <h2>案件對話</h2>
      <CaseFeedbackFilter value={feedbackFilter} onChange={setFeedbackFilter} />
    </div>
    <nav id="cases" aria-label="案件對話">
      {visible.map(c => (
        <div className="case-row" key={c.id}>
          <a className="case-link" href={busy ? undefined : '?case=' + encodeURIComponent(c.sid)}
            ref={currentId === c.id ? currentLink : null}
            aria-disabled={busy || undefined} aria-current={currentId === c.id}
            aria-busy={loadingCase === c.id} onClick={event => {
              if (busy || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
              event.preventDefault();
              openCase(c);
            }}>
            <strong>{caseTitle(c)}</strong><span>{caseSubtitle(c)}</span>
          </a>
          {!!c.can_manage && <CaseActions item={c} busy={busy} onAction={onAction} onError={onError} />}
        </div>
      ))}
    </nav>
    {(filter || feedbackFilter) && !visible.length && <p id="no-matches" role="status">沒有符合的案件</p>}
    </div>
  </aside>;
}
