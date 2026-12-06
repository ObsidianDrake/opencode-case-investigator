import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { flushSync } from 'react-dom';
import api from '../api';
import Hero from '../shared/Hero';
import Markdown, { LinkedText } from '../shared/Markdown';
import PanelToggle from '../shared/PanelToggle';
import MessageForm from './MessageForm';
import QuoteSelection from './QuoteSelection';
import { caseTitle, caseSubtitle } from './caseTitles';
import hoppingScarecrow from '../../assets/scarecrow-hop.gif';

const feedbackLabels = { resolved: '已解決', partial: '部分有幫助', unresolved: '未解決' };

function CaseFeedback({ value, busy, onSave }) {
  return <fieldset className="case-feedback" disabled={busy}>
    <legend>案件回饋</legend>
    {Object.entries(feedbackLabels).map(([outcome, label]) =>
      <button key={outcome} type="button" aria-pressed={value === outcome}
        onClick={() => onSave(value === outcome ? null : outcome)}>{label}</button>)}
  </fieldset>;
}

function ThinkingText({ text }) {
  const [expanded, setExpanded] = useState(false);
  if (!text) return null;
  const tail = text.trimEnd().split('\n').slice(-3).join('\n').slice(-160);
  return <div className="thinking-text">
    <button type="button" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
      {expanded ? '收合思考過程' : '展開完整思考過程'}
    </button>
    <div className={expanded ? 'thinking-full' : 'thinking-preview'}><Markdown text={expanded ? text : tail} /></div>
  </div>;
}

export default function Thread({ draftKey, outgoing, thread, thinking, turnError, busy, saveFeedback, retry, reply, refresh, onError }) {
  const [heroOpen, setHeroOpen] = useState(true);
  const running = Boolean(thinking || thread.active_turn);
  const [idleReplyOpen, setIdleReplyOpen] = useState(() => window.innerWidth > 760);
  const [runningReplyOpen, setRunningReplyOpen] = useState(false);
  const replyOpen = running ? runningReplyOpen : idleReplyOpen;
  useEffect(() => { if (!running) setRunningReplyOpen(false); }, [running]);
  const manualHeading = useRef(false);
  const log = useRef(null);
  const replyDraft = useRef(null);
  function appendQuote(text) {
    const draft = replyDraft.current;
    if (!draft) return false;
    const separator = draft.value && (draft.value.endsWith('\n\n') ? '' : draft.value.endsWith('\n') ? '\n' : '\n\n');
    const citation = '引用先前的回覆：\n' + text.split('\n').map(line => '> ' + line).join('\n');
    const addition = separator + citation + '\n\n';
    if (draft.value.length + addition.length > draft.maxLength) {
      onError('加入引用後會超過 16000 字，請縮短選取範圍或草稿。');
      return false;
    }
    flushSync(() => setIdleReplyOpen(true));
    draft.setRangeText(addition, draft.value.length, draft.value.length, 'end');
    draft.dispatchEvent(new Event('input', { bubbles: true }));
    window.getSelection()?.removeAllRanges();
    draft.focus();
    draft.setSelectionRange(draft.value.length, draft.value.length);
    draft.scrollTop = draft.scrollHeight;
    return true;
  }
  useLayoutEffect(() => {
    if (!heroOpen || manualHeading.current) return;
    const messages = log.current;
    const checkOverflow = () => {
      if (!manualHeading.current && messages.clientHeight > 0 && messages.scrollHeight > messages.clientHeight) {
        setHeroOpen(false);
      }
    };
    checkOverflow();
    const observer = new ResizeObserver(checkOverflow);
    observer.observe(messages);
    for (const message of messages.children) observer.observe(message);
    return () => observer.disconnect();
  }, [thread.messages, heroOpen]);
  useLayoutEffect(() => { log.current.scrollTop = log.current.scrollHeight; }, [thread, outgoing]);
  const [reportedUsage, setReportedUsage] = useState(null);
  const usage = reportedUsage?.source === thread.token_usage ? reportedUsage.value : thread.token_usage;
  useEffect(() => {
    if (running || !heroOpen || !thread.token_usage?.pending) return;
    const controller = new AbortController();
    api('cases/' + thread.id + '/usage', { signal: controller.signal }).then(value => {
      if (!controller.signal.aborted) setReportedUsage({ source: thread.token_usage, value });
    }).catch(() => {}); // The saved subtotal remains visible when OpenCode is unavailable.
    return () => controller.abort();
  }, [thread.id, thread.token_usage, running, heroOpen]);
  const [activity, setActivity] = useState(thread.active_turn);
  const [reasoning, setReasoning] = useState('');
  const [historyAvailable, setHistoryAvailable] = useState(true);
  const [stopping, setStopping] = useState(false);
  useEffect(() => {
    if (!thinking && !thread.active_turn) { setActivity(null); setReasoning(''); setHistoryAvailable(true); return; }
    let live = true;
    let timer;
    async function poll() {
      try {
        const { turn_id, reasoning: snapshot, history_available, token_usage } = await api('cases/' + thread.id + '/activity?reasoning=1');
        if (live) {
          setActivity(turn_id);
          if (token_usage) setReportedUsage({ source: thread.token_usage, value: token_usage });
          setHistoryAvailable(history_available !== false);
          setReasoning(snapshot || '');
          if (!turn_id && !thinking) { await refresh(); return; }
        }
      } catch (error) { if (live) { setHistoryAvailable(false); onError(error.message); } }
      if (live) timer = setTimeout(poll, 1500);
    }
    poll();
    return () => { live = false; clearTimeout(timer); };
  }, [thinking, thread.id, thread.active_turn]);
  async function stop() {
    setStopping(true);
    try {
      await api('cases/' + thread.id + '/abort', { method: 'POST', body: new URLSearchParams({ turn_id: activity }) });
    } catch (error) { onError(error.message); }
    finally { setStopping(false); }
  }
  const messages = outgoing && thread.messages.at(-1)?.id === outgoing.after
    ? [...thread.messages, outgoing] : thread.messages;
  const lastMessage = thread.messages.at(-1);
  const pending = lastMessage?.author !== '@agent';
  return <section id="thread">
    <div className="thread-heading">
      <button className="heading-toggle" aria-label={heroOpen ? '收合案件標題' : '展開案件標題'} aria-expanded={heroOpen} onClick={() => { manualHeading.current = true; setHeroOpen(!heroOpen); }}>{heroOpen ? '⌃' : '⌄'}</button>
      {heroOpen ? <Hero label="案件對話" title={caseTitle(thread)}>
      {caseSubtitle(thread) && <p id="subtitle">{caseSubtitle(thread)}</p>}
      <p id="meta">建立者：{thread.author || '未記錄'} · 本案總用量：{usage?.total == null ? '尚無用量紀錄' :
        usage.total.toLocaleString('zh-TW') + ' tokens' + (usage.partial || usage.pending ? '（已回報）' : '')} · <span title={[thread.folder, thread.revision].filter(Boolean).join(' · ')}>{thread.site} · {thread.folder}{thread.revision && ' · ' + thread.revision.slice(0, 8)}</span></p>
    </Hero> : <h1 className="compact-title">{caseSubtitle(thread) || caseTitle(thread)}</h1>}
    </div>
    <div className="conversation">
    <div id="messages" ref={log} role="log" aria-label="案件對話紀錄">{messages.map(m =>
      <div key={m.id} className={'message ' + (m.author === '@agent' ? 'agent' : 'human')}>
        <strong>{m.author === '@agent' ? '查案助理' : m.author}</strong><ThinkingText text={m.reasoning} />{m.author === '@agent' ? <div className="message-body"><Markdown text={m.body} /></div> : m.body && <p className="message-body"><LinkedText text={m.body} /></p>}
        {m.image && <img src={m.image} alt="案件附件" />}
      </div>)}</div>
    {thread.can_reply && !pending && !running && !busy && <QuoteSelection log={log} onAdd={appendQuote} />}
    {turnError && <p role="alert">{turnError}</p>}
    {(thinking || activity) && <div id="thinking" role="status"><img src={hoppingScarecrow} width="56" height="56" alt="" />查案助手正在調查… {thread.can_reply && <button type="button" disabled={!activity || stopping} onClick={stop}>{stopping ? '正在終止…' : '終止查案'}</button>}</div>}
    {(thinking || activity) && <>
      <ThinkingText key={activity} text={reasoning} />
      {!historyAvailable ? <small role="status">暫時無法更新思考過程，正在重試…</small>
        : !reasoning && <small role="status">等候 OpenCode 回傳本回合的思考內容…</small>}
    </>}
    </div>
    {thread.can_reply && <aside className="reply-panel" aria-label="回覆案件">
      <PanelToggle side="right" open={replyOpen} controls="reply-content" label="回覆欄"
        onClick={() => running ? setRunningReplyOpen(!replyOpen) : setIdleReplyOpen(!replyOpen)} />
      <div id="reply-content" hidden={!replyOpen}>
      {pending
      ? !running && <button id="retry" disabled={busy} onClick={retry}>重新取得回覆</button>
      : <MessageForm draftKey={draftKey} draftRef={replyDraft} busy={busy || running} onSend={reply} onError={onError} />}
      {thread.can_rate && !pending && !running &&
        <CaseFeedback value={thread.feedback} busy={busy} onSave={saveFeedback} />}
      </div>
    </aside>}
  </section>;
}
