import { useEffect, useState } from 'react';
import api from '../api';
import PanelToggle from '../shared/PanelToggle';
import RenameCase from './RenameCase';
import { caseTitle, caseSubtitle } from './caseTitles';

export default function CaseSidebar({ inInvestigation, cases, threadId, loadingCase, inThread, busy, open, onToggle,
  startInvestigation, openCase, renameCase, deleteCase, onError }) {
  const [query, setQuery] = useState('');
  const [menu, setMenu] = useState(null);
  const [renaming, setRenaming] = useState(null);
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
    window.addEventListener('scroll', close, true);
    window.addEventListener('resize', close);
    return () => {
      document.removeEventListener('pointerdown', dismiss);
      document.removeEventListener('keydown', escape);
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
  const visible = cases.filter(c => [c.program, caseTitle(c), caseSubtitle(c)].some(v => v.toLocaleLowerCase().includes(filter)));
  return <aside className="case-panel">
    {renaming && <RenameCase item={renaming} busy={busy} close={() => setRenaming(null)}
      save={async (id, values) => { if (await renameCase(id, values)) setRenaming(null); }} />}
    {inInvestigation && open && <div className="intake-brand">DRC查案Agent</div>}
    {inInvestigation && <PanelToggle side="left" open={open} controls="case-controls" label="案件列表"
      onClick={onToggle} />}
    <div id="case-controls" hidden={inInvestigation && !open}>
    <button id="new" disabled={busy} onClick={startInvestigation}>＋ 建立案件</button>
    <input id="case-search" type="search" aria-label="搜尋案件對話" placeholder="搜尋程式名稱或對話標題"
      value={query} onChange={e => setQuery(e.target.value)} />
    <h2>案件對話</h2><nav id="cases">{visible.map(c => <div className="case-row" key={c.id}><button className="case-link" disabled={busy}
      aria-current={inThread && threadId === c.id} aria-busy={loadingCase === c.id} onClick={() => openCase(c)}>
      <strong>{caseTitle(c)}</strong><span>{caseSubtitle(c)}</span>
    </button>
    {!!c.can_manage && <>
      <button className="case-actions" type="button" aria-label={'對話動作：' + (caseSubtitle(c) || caseTitle(c))}
        title="對話動作" disabled={busy} id={'actions-button-' + c.id} aria-expanded={menu?.id === c.id}
        onClick={event => {
          const rect = event.currentTarget.getBoundingClientRect();
          setMenu(menu?.id === c.id ? null : { id: c.id, right: window.innerWidth - rect.right,
            top: Math.min(rect.bottom + 3, window.innerHeight - 106) });
        }}>⋯</button>
      {menu?.id === c.id && <div className="case-menu" style={{right: menu.right, top: menu.top}}>
        <button onClick={() => { setMenu(null); setRenaming(c); }}>重新命名</button>
        <button disabled={busy || c.running || menu.active !== false} onClick={() => {
          setMenu(null);
          if (window.confirm('確定刪除「' + (caseSubtitle(c) || caseTitle(c)) + '」的整段案件對話？刪除後，所有人都無法再透過分享網址查看。')) deleteCase(c.id);
        }}>刪除案件對話</button>
      </div>}
    </>}
    </div>)}</nav>
    {filter && !visible.length && <p id="no-matches" role="status">沒有符合的案件</p>}
    </div>
  </aside>;
}
