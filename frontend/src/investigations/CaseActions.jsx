import { useEffect, useId, useRef, useState } from 'react';
import { AnimatePresence, motion, useIsPresent, useReducedMotion } from 'motion/react';
import api from '../api';
import DeleteConfirmation from '../shared/DeleteConfirmation';
import RenameCase from './RenameCase';
import Reinvestigate from './Reinvestigate';
import { caseTitle, caseSubtitle } from './caseTitles';

const menuWidth = 208;
const menuHeight = 140;

function CaseMenu({ menu, busy, item, choose, onError, id }) {
  const present = useIsPresent();
  const reduced = useReducedMotion();
  const [active, setActive] = useState(null);
  useEffect(() => {
    if (!present) return;
    let live = true;
    let timer;
    async function checkActivity() {
      try {
        const { turn_id } = await api('cases/' + item.id + '/activity');
        if (live) setActive(!!turn_id);
      } catch (error) {
        if (live) onError(error.message);
      }
      if (live) timer = setTimeout(checkActivity, 1500);
    }
    checkActivity();
    return () => { live = false; clearTimeout(timer); };
  }, [item.id, present, onError]);

  const collapsed = { width: menu.width, height: menu.height, borderRadius: 12 };
  return <motion.div id={id} className="case-menu" data-up={menu.up}
    role="group" aria-label={'對話動作 #' + item.id} inert={!present}
    style={menu.anchor} initial={collapsed}
    animate={{ width: menuWidth, height: menuHeight, borderRadius: 15 }} exit={collapsed}
    transition={{ duration: reduced ? 0 : 0.3, ease: [0.22, 1, 0.28, 1] }}>
    <motion.div className="case-menu-options" initial={{ opacity: 0 }}
      animate={{ opacity: 1 }} exit={{ opacity: 0 }}
      transition={{ duration: reduced ? 0 : 0.09, delay: present && !reduced ? 0.1 : 0 }}>
      <span aria-hidden="true" className="case-menu-label">案件操作 #{item.id}</span>
      <button type="button" disabled={busy} onClick={() => choose('reinvestigate')}>
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6v12m0-6h4c6 0 2-6 6-6h2m-12 6h4c6 0 2 6 6 6h2"/><circle cx="6" cy="4" r="2"/><circle cx="6" cy="20" r="2"/><circle cx="20" cy="6" r="2"/><circle cx="20" cy="18" r="2"/></svg>
        使用其他模型重新調查
      </button>
      <button type="button" disabled={busy} onClick={() => choose('rename')}>
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m15 5 4 4M4 20l4-1L20 7a2.8 2.8 0 0 0-4-4L4.8 15.8Z" /></svg>重新命名
      </button>
      <button type="button" disabled={busy || item.running || active !== false} onClick={() => choose('delete')}>
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 6h18M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7m4-7v7" /></svg>刪除案件對話
      </button>
    </motion.div>
  </motion.div>;
}

export default function CaseActions({ item, busy, onAction, onError }) {
  const trigger = useRef(null);
  const id = useId();
  const [menu, setMenu] = useState(null);

  useEffect(() => {
    if (!menu) return;
    const dismiss = event => {
      if (!trigger.current?.contains(event.target) && !document.getElementById(id)?.contains(event.target)) setMenu(null);
    };
    const escape = event => {
      if (event.key === 'Escape') {
        setMenu(null);
        trigger.current?.focus();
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
  }, [menu, id]);

  function toggle() {
    if (menu) { setMenu(null); return; }
    const rect = trigger.current.getBoundingClientRect();
    const row = trigger.current.closest('.case-row')?.getBoundingClientRect();
    const besideRow = row && row.right + 8 + menuWidth <= window.innerWidth - 4;
    const horizontal = besideRow ? { left: row.right + 8 }
      : { right: Math.min(window.innerWidth - rect.right, window.innerWidth - menuWidth - 4) };
    // On narrow screens keep the selected row visible above or below the menu.
    const stacked = row && !besideRow;
    const top = stacked ? row.bottom + 4 : rect.top;
    const bottom = window.innerHeight - (stacked ? row.top - 4 : rect.bottom);
    const up = top + menuHeight > window.innerHeight - 6 && bottom < top;
    const limit = window.innerHeight - menuHeight - 6;
    const vertical = up ? { bottom: Math.min(bottom, limit) } : { top: Math.min(top, limit) };
    setMenu({ width: rect.width, height: rect.height, up, anchor: { ...horizontal, ...vertical } });
  }

  function choose(type) {
    setMenu(null);
    trigger.current.focus();
    onAction({ type, id: item.id });
  }

  return <>
    <button className="case-actions" type="button" ref={trigger}
      aria-label={'對話動作：' + (caseSubtitle(item) || caseTitle(item)) + ' #' + item.id} title={'案件操作 #' + item.id}
      disabled={busy} aria-expanded={!!menu} aria-controls={menu ? id : undefined}
      onClick={toggle}><span aria-hidden="true">⋯</span></button>
    <AnimatePresence>
      {menu && <CaseMenu menu={menu} busy={busy} item={item} id={id} choose={choose} onError={onError} />}
    </AnimatePresence>
  </>;
}

export function CaseDialogs({ action, item, busy, close, deleteCase, renameCase, createCase }) {
  if (!item?.can_manage) return null;
  if (action.type === 'reinvestigate') {
    return <Reinvestigate item={item} busy={busy} close={close} createCase={createCase} />;
  }
  if (action.type === 'rename') {
    return <RenameCase item={item} busy={busy} close={close}
      save={async (id, values) => { if (await renameCase(id, values)) close(); }} />;
  }
  return <DeleteConfirmation title="刪除案件對話？" name={caseSubtitle(item) || caseTitle(item)}
    description="刪除後，所有人都無法再透過分享連結查看這段對話。" disabled={busy || item.running}
    onDismiss={close} onConfirm={() => {
      close();
      deleteCase(item.id);
      requestAnimationFrame(() => document.getElementById('case-search')?.focus());
    }} />;
}
