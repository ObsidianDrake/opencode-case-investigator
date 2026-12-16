import { useEffect, useMemo, useRef, useState } from 'react';
import { AnimatePresence, motion, useIsPresent, useReducedMotion } from 'motion/react';
import api from '../api';
import chipIcon from '../../assets/chip-notch.svg';
import PanelToggle from '../shared/PanelToggle';
import RenameCase from './RenameCase';
import { CaseFeedbackFilter } from './CaseFeedback';
import DeleteConfirmation from '../shared/DeleteConfirmation';
import { caseTitle, caseSubtitle } from './caseTitles';

const menuHeight = 104;
function CaseMenu({ menu, busy, item, rename, remove }) {
  const present = useIsPresent();
  const reduced = useReducedMotion();
  const collapsed = { width: menu.width, height: menu.height, borderRadius: 12 };
  return <motion.div id={'case-menu-' + item.id} className="case-menu" data-up={menu.up}
    role="group" aria-label="對話動作" inert={!present}
    style={{ right: menu.right, ...menu.anchor }} initial={collapsed}
    animate={{ width: 161, height: menuHeight, borderRadius: 15 }} exit={collapsed}
    transition={{ duration: reduced ? 0 : 0.3, ease: [0.22, 1, 0.28, 1] }}>
    <motion.div className="case-menu-options" initial={{ opacity: 0 }}
      animate={{ opacity: 1 }} exit={{ opacity: 0 }}
      transition={{ duration: reduced ? 0 : 0.09, delay: present && !reduced ? 0.1 : 0 }}>
      <button type="button" onClick={rename}>
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m15 5 4 4M4 20l4-1L20 7a2.8 2.8 0 0 0-4-4L4.8 15.8Z" /></svg>重新命名
      </button>
      <button type="button" disabled={busy || item.running || menu.active !== false} onClick={remove}>
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 6h18M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7m4-7v7" /></svg>刪除案件對話
      </button>
    </motion.div>
  </motion.div>;
}

export default function CaseSidebar({ cases, threadId, loadingCase, inThread, busy, open, onToggle,
  startInvestigation, openCase, renameCase, deleteCase, onError }) {
  const [query, setQuery] = useState('');
  const [feedbackFilter, setFeedbackFilter] = useState('');
  const searchInput = useRef(null);
  const [menu, setMenu] = useState(null);
  const [renaming, setRenaming] = useState(null);
  const [deleteId, setDeleteId] = useState(null);
  const deleting = cases.find(item => item.id === deleteId && item.can_manage);
  const menuId = menu?.id;
  useEffect(() => {
    if (menuId == null) return;
    const dismiss = event => {
      if (!event.target.closest?.('.case-menu, .case-actions')) setMenu(null);
    };
    const escape = event => {
      if (event.key === 'Escape') {
        setMenu(null);
        document.getElementById('actions-button-' + menuId)?.focus();
      }
    };
    const close = () => setMenu(null);
    document.addEventListener('pointerdown', dismiss);
    document.addEventListener('keydown', escape);
    document.addEventListener('focusin', dismiss);
    window.addEventListener('scroll', close, true);
    window.addEventListener('resize', close);
    return () => {
      document.removeEventListener('pointerdown', dismiss);
      document.removeEventListener('keydown', escape);
      document.removeEventListener('focusin', dismiss);
      window.removeEventListener('scroll', close, true);
      window.removeEventListener('resize', close);
    };
  }, [menuId]);
  useEffect(() => {
    if (menuId == null) return;
    let live = true;
    let timer;
    async function checkActivity() {
      try {
        const { turn_id } = await api('cases/' + menuId + '/activity');
        if (live) setMenu(current => current?.id === menuId ? { ...current, active: !!turn_id } : current);
      } catch (error) {
        if (live) onError(error.message);
      }
      if (live) timer = setTimeout(checkActivity, 1500);
    }
    checkActivity();
    return () => { live = false; clearTimeout(timer); };
  }, [menuId]);

  useEffect(() => {
    if (menuId != null && !cases.some(item => item.id === menuId)) setMenu(null);
  }, [cases, menuId]);
  const filter = query.trim().toLocaleLowerCase();
  const visible = useMemo(() => cases.filter(c =>
    (!feedbackFilter || (c.feedback ?? 'unrated') === feedbackFilter) &&
    [c.program, caseTitle(c), caseSubtitle(c)].some(v => v.toLocaleLowerCase().includes(filter))
  ), [cases, filter, feedbackFilter]);
  return <aside className="case-panel">
    {deleting && <DeleteConfirmation title="刪除案件對話？" name={caseSubtitle(deleting) || caseTitle(deleting)}
      description="刪除後，所有人都無法再透過分享連結查看這段對話。" disabled={busy || deleting.running} onDismiss={() => {
      setDeleteId(null);
      requestAnimationFrame(() => document.getElementById('actions-button-' + deleting.id)?.focus());
    }} onConfirm={() => {
      setDeleteId(null);
      deleteCase(deleting.id);
      requestAnimationFrame(() => searchInput.current?.focus());
    }} />}
    {renaming && <RenameCase item={renaming} busy={busy} close={() => setRenaming(null)}
      save={async (id, values) => { if (await renameCase(id, values)) setRenaming(null); }} />}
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
            aria-disabled={busy || undefined} aria-current={inThread && threadId === c.id}
            aria-busy={loadingCase === c.id} onClick={event => {
              if (busy || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
              event.preventDefault();
              openCase(c);
            }}>
            <strong>{caseTitle(c)}</strong><span>{caseSubtitle(c)}</span>
          </a>
          {!!c.can_manage && <button className="case-actions" type="button"
            aria-label={'對話動作：' + (caseSubtitle(c) || caseTitle(c))} title="對話動作"
            disabled={busy} id={'actions-button-' + c.id} aria-expanded={menuId === c.id}
            aria-controls={menuId === c.id ? 'case-menu-' + c.id : undefined}
            onClick={event => {
              if (menuId === c.id) { setMenu(null); return; }
              const rect = event.currentTarget.getBoundingClientRect();
              const up = rect.top + menuHeight > window.innerHeight - 6;
              setMenu({ id: c.id, right: window.innerWidth - rect.right, width: rect.width, height: rect.height,
                up, anchor: up ? { bottom: window.innerHeight - rect.bottom } : { top: rect.top } });
            }}><span aria-hidden="true">⋯</span></button>}
          <AnimatePresence>
            {!!c.can_manage && menuId === c.id && <CaseMenu key={c.id} menu={menu} busy={busy} item={c}
              rename={() => { setMenu(null); setRenaming(c); }}
              remove={() => { setMenu(null); setDeleteId(c.id); }} />}
          </AnimatePresence>
        </div>
      ))}
    </nav>
    {(filter || feedbackFilter) && !visible.length && <p id="no-matches" role="status">沒有符合的案件</p>}
    </div>
  </aside>;
}
