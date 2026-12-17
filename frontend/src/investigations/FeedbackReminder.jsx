import { useEffect, useRef, useState } from 'react';
import { AnimatePresence, motion, useReducedMotion } from 'motion/react';
import api from '../api';
import { feedbackOptions } from './CaseFeedback';
import { caseTitle, caseSubtitle } from './caseTitles';
import './feedback-reminder.css';

const date = new Intl.DateTimeFormat('zh-TW', { year: 'numeric', month: '2-digit', day: '2-digit' });

function mute(id, muted) {
  return api('cases/' + id + '/feedback-reminder', { method: 'PUT',
    headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ muted }) });
}

export default function FeedbackReminder({ reminders, cases, saveFeedback, onDismiss }) {
  const dialog = useRef(null);
  const reduced = useReducedMotion();
  const [hidden, setHidden] = useState([]);
  const [saving, setSaving] = useState({});
  const [undo, setUndo] = useState(null);
  const [error, setError] = useState('');
  const byId = new Map(cases.map(item => [item.id, item]));
  const rows = reminders.filter(({ id }) => byId.has(id) && !byId.get(id).feedback && !hidden.includes(id));
  const busy = Object.keys(saving).length > 0;

  useEffect(() => {
    const element = dialog.current;
    element.showModal();
    return () => element.close();
  }, []);

  useEffect(() => {
    if (busy || error) return;
    if (undo) {
      const timer = setTimeout(() => setUndo(null), 5000);
      return () => clearTimeout(timer);
    }
    if (!rows.length) {
      const timer = setTimeout(onDismiss, 1500);
      return () => clearTimeout(timer);
    }
  }, [undo, busy, error, rows.length, onDismiss]);

  async function submit(item, value, restore = false) {
    const { id } = item;
    setError('');
    setSaving(current => ({ ...current, [id]: value }));
    try {
      if (value === 'mute') {
        await mute(id, !restore);
        setHidden(list => restore ? list.filter(cid => cid !== id) : [...list, id]);
      } else {
        await saveFeedback(id, restore ? null : value);
      }
      setUndo(restore ? null : { item, value });
    } catch (err) {
      setError(caseTitle(item) + ' · ' + err.message);
    } finally {
      setSaving(current => {
        const next = { ...current };
        delete next[id];
        return next;
      });
    }
  }

  return <dialog className="feedback-invite" aria-labelledby="invite-title" ref={dialog}
    onCancel={event => { event.preventDefault(); if (!busy) onDismiss(); }}>
    <div className="invite-intro">
      <span className="invite-symbol" aria-hidden="true">
        <svg width="25" height="25" viewBox="0 0 24 24">
          <rect x="7" y="2" width="9" height="4" rx="1.5" />
          <path d="M7 4H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h13a2 2 0 0 0 2-2v-4M16 4h2a2 2 0 0 1 2 2M7 18h2" />
          <path d="m12 18 1-3.5 6-6a1.8 1.8 0 0 1 2.5 2.5l-6 6Z" />
        </svg>
      </span>
      <div>
        <h2 id="invite-title">這些查案結果有幫助您解決問題嗎？</h2>
        <span>還有 <b>{rows.length}</b> 筆案件待回饋。點選案件可在新分頁查看完整對話。</span>
      </div>
      <button type="button" aria-label="關閉回饋提醒" disabled={busy} onClick={onDismiss}>×</button>
    </div>
    {rows.length ? <div className="invite-scroll">
      <table aria-label="待回饋案件">
        <thead><tr><th>案件資訊</th><th>提問日期</th><th>查案結果</th><th>提醒</th></tr></thead>
        <tbody>
          <AnimatePresence>
            {rows.map(({ id, asked_at }, index) => {
              const item = byId.get(id);
              const title = caseTitle(item);
              const subtitle = caseSubtitle(item) || item.summary;
              const pending = Object.hasOwn(saving, id);
              return <motion.tr key={id} layout="position" aria-busy={pending}
                initial={reduced ? false : { opacity: 0, y: 6 }}
                animate={{ opacity: 1, y: 0, transition: { delay: Math.min(index, 5) * .04 } }}
                exit={{ opacity: 0, x: reduced ? 0 : -14 }} transition={{ duration: reduced ? 0 : .2 }}>
                <td><a href={'?case=' + encodeURIComponent(item.sid)} target="_blank" rel="noopener noreferrer"
                  title={[title, subtitle].filter(Boolean).join(' · ')}>
                  <strong>{title} ↗</strong><span>{subtitle}</span>
                </a></td>
                <td>{asked_at ? date.format(asked_at * 1000) : '—'}</td>
                <td><div className="invite-options" role="group" aria-label={title + ' 的查案結果'}>
                  {feedbackOptions.map(option => <button key={option.value} type="button" disabled={pending}
                    data-rating={option.value} aria-pressed={saving[id] === option.value}
                    onClick={() => submit(item, option.value)}>{option.icon}{option.label}</button>)}
                </div></td>
                <td><button className="invite-mute" type="button" disabled={pending}
                  title="不再顯示" aria-label={'不再顯示「' + title + '」的回饋提醒'}
                  onClick={() => submit(item, 'mute')}>
                  <svg width="18" height="18" viewBox="0 0 24 24">
                    <path d="M3 3l18 18M9.4 4a6 6 0 0 1 8.6 5c0 1.6.2 3 .7 4.4M6.5 6.5A6 6 0 0 0 6 9c0 5-3 7-3 8h14M10 21a2.5 2.5 0 0 0 4 0" />
                  </svg>
                </button></td>
              </motion.tr>;
            })}
          </AnimatePresence>
        </tbody>
      </table>
    </div> : <div className="invite-done" role="status">✓　謝謝您，已處理所有待回饋案件！</div>}
    <div className="invite-footer">
      <div>
        <div role="status">{undo && <>
          <b>{caseTitle(undo.item)}</b> · {undo.value === 'mute' ? '已停止提醒' :
            '已評為「' + feedbackOptions.find(option => option.value === undo.value).label + '」'}
          <button type="button" disabled={busy} onClick={() => submit(undo.item, undo.value, true)}>復原</button>
        </>}</div>
        {error && <div role="alert">{error}</div>}
        每一份評分都能幫助我們持續改善這個專案，讓自動查案更加強大！
      </div>
      <button type="button" disabled={busy} onClick={onDismiss}>{rows.length ? '稍後再說' : '完成'}</button>
    </div>
  </dialog>;
}
