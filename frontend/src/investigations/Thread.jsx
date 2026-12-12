import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import { flushSync } from 'react-dom';
import api from '../api';
import Hero from '../shared/Hero';
import Markdown, { LinkedText } from '../shared/Markdown';
import PanelToggle from '../shared/PanelToggle';
import MessageForm from './MessageForm';
import QuoteSelection from './QuoteSelection';
import { caseTitle, caseSubtitle } from './caseTitles';

const feedbackLabels = { resolved: '已解決', partial: '部分有幫助', unresolved: '未解決' };
// Clockwise phase of each cell in the 3×3 Lattice Loader orbit.
const orbitPhases = [0, 1, 2, 7, null, 3, 6, 5, 4];

function CaseFeedback({ value, busy, saving, onSave }) {
  return <fieldset className="case-feedback" disabled={busy} aria-busy={saving}>
    <legend>案件回饋</legend>
    {Object.entries(feedbackLabels).map(([outcome, label]) =>
      <button key={outcome} type="button" aria-pressed={value === outcome} aria-disabled={saving || undefined}
        onClick={() => !saving && onSave(value === outcome ? null : outcome)}>{label}</button>)}
  </fieldset>;
}

function ThinkingText({ text, live, children }) {
  const [expanded, setExpanded] = useState(false);
  const contentId = useId();
  const hasText = Boolean(text?.trim());
  if (!live && !hasText) return null;
  return <div className="thinking-text">
    <div className="thinking-actions">
      <button type="button" className="thinking-toggle" disabled={!hasText}
        aria-expanded={expanded && hasText} aria-controls={hasText ? contentId : undefined}
        onClick={() => setExpanded(open => !open)}>
        {live ? <>
          <span className="thinking-orbit" aria-hidden="true">
            {orbitPhases.map((phase, cell) => <span key={cell}
              style={phase === null ? undefined : { '--phase': phase }} />)}
          </span>
          <span className="thinking-live" lang="en">Thinking</span>
        </> : <>
          <svg width="16" height="20" viewBox="0 0 240 300" aria-hidden="true">
            <path d="M180 240H60V120H180V240Z" fill="light-dark(#D2D2D2, #4B4B4B)" />
            <path d="M180 60H60V240H180V60ZM240 300H0V0H240V300Z" fill="light-dark(#1F1F1F, #EEEEEE)" />
          </svg>
          查看思考過程
        </>}
        {hasText && <span className="thinking-chevron" aria-hidden="true" />}
      </button>
      {children}
    </div>
    {hasText && <div className="thinking-full" id={contentId} hidden={!expanded}>
      {expanded && <Markdown text={text} />}
    </div>}
  </div>;
}

export default function Thread({ draftKey, outgoing, thread, thinking, turnError, busy, pendingFeedback, saveFeedback, retry, reply, refresh, onError }) {
  const [heroOpen, setHeroOpen] = useState(true);
  const lastMessage = thread.messages.at(-1);
  const pending = lastMessage?.author !== '@agent';
  const [snapshot, setSnapshot] = useState(null);
  const activity = thread.active_turn || snapshot?.turn_id;
  const running = Boolean(thinking || activity);
  const [idleReplyOpen, setIdleReplyOpen] = useState(() => window.innerWidth > 760);
  const [runningReplyOpen, setRunningReplyOpen] = useState(false);
  const [beam, setBeam] = useState(null);
  useEffect(() => {
    if (beam === null) return;
    const timer = setTimeout(() => setBeam(null), 720);
    return () => clearTimeout(timer);
  }, [beam]);
  function sendReply(data) {
    setBeam(performance.now());
    return reply(data);
  }
  const replyOpen = running ? runningReplyOpen || beam !== null : idleReplyOpen;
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
  useLayoutEffect(() => { log.current.scrollTop = log.current.scrollHeight; }, [lastMessage?.id, outgoing]);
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
  const [historyAvailable, setHistoryAvailable] = useState(true);
  const [stopRequest, setStopRequest] = useState(null);
  const currentSnapshot = snapshot?.turn_id === activity ? snapshot : null;
  const stopping = Boolean(activity && (stopRequest === activity || currentSnapshot?.stopping));
  useEffect(() => {
    const watchThinking = thinking || Boolean(thread.active_turn);
    let live = true;
    let timer;
    async function poll() {
      try {
        const result = await api('cases/' + thread.id + '/activity' + (watchThinking ? '?reasoning=1' : ''));
        if (!live) return;
        setSnapshot(result);
        if (result.token_usage) setReportedUsage({ source: thread.token_usage, value: result.token_usage });
        setHistoryAvailable(result.history_available !== false);
        if (result.turn_id !== thread.active_turn || result.last_message_id !== lastMessage?.id) {
          await refresh();
        }
      } catch (error) {
        if (live) { setHistoryAvailable(false); onError(error.message); }
      }
      if (live) timer = setTimeout(poll, watchThinking || pending ? 1500 : 5000);
    }
    poll();
    return () => { live = false; clearTimeout(timer); };
  }, [thinking, thread.id, thread.active_turn, pending, lastMessage?.id]);
  async function stop() {
    setStopRequest(activity);
    try {
      await api('cases/' + thread.id + '/abort', { method: 'POST', body: new URLSearchParams({ turn_id: activity }) });
    } catch (error) {
      setStopRequest(null);
      if (error.status !== 409) { onError(error.message); return; }
    }
    try { await refresh(); }
    catch (error) { onError(error.message); }
  }
  const messages = outgoing && thread.messages.at(-1)?.id === outgoing.after
    ? [...thread.messages, outgoing] : thread.messages;
  const showLiveReply = running && messages.at(-1)?.author !== '@agent';
  const transcript = showLiveReply ? [...messages, { author: '@agent', live: true, reasoning: currentSnapshot?.reasoning }] : messages;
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
    <div id="messages" ref={log} role="log" aria-label="案件對話紀錄">{transcript.map((m, index) => {
      // A pending assistant row keeps its disclosure state when the saved reply arrives in the same slot.
      if (m.author === '@agent') return <div key={'reply-' + index} className="message agent" role="group" aria-label="助理回覆">
        <ThinkingText text={m.reasoning} live={m.live}>
          {m.live && thread.can_reply && <button type="button" className="stop-turn" disabled={!activity || stopping || currentSnapshot?.finished}
            onClick={stop}>{stopping ? '正在終止…' : currentSnapshot?.finished ? '正在儲存回覆…' : '終止查案'}</button>}
        </ThinkingText>
        {m.live && !historyAvailable && <small role="status">暫時無法更新思考過程，正在重試…</small>}
        {m.body && <div className="message-body"><Markdown text={m.body} /></div>}
        {m.image && <img src={m.image} alt="案件附件" />}
      </div>;
      return <div key={m.id} className="message human">
        <strong>{m.author}</strong>
        {m.body && <p className="message-body"><LinkedText text={m.body} /></p>}
        {m.image && <img src={m.image} alt="案件附件" />}
      </div>;
    })}</div>
    {thread.can_reply && !pending && !running && !busy && <QuoteSelection log={log} onAdd={appendQuote} />}
    {turnError && <p role="alert">{turnError}</p>}
    </div>
    {thread.can_reply && <aside className="reply-panel" aria-label="回覆案件">
      <div className="reply-heading">{replyOpen && <h2>追問案件</h2>}
      <PanelToggle side="right" open={replyOpen} controls="reply-content" label="回覆欄"
        onClick={() => {
          setBeam(null);
          if (running) setRunningReplyOpen(!replyOpen);
          else setIdleReplyOpen(!replyOpen);
        }} /></div>
      <div id="reply-content" hidden={!replyOpen}>
      {pending && beam === null
      ? !running && <button id="retry" disabled={busy} onClick={retry}>重新取得回覆</button>
      : <MessageForm draftKey={draftKey} draftRef={replyDraft} busy={busy || running || pending} beam={beam} onSend={sendReply} onError={onError} />}
      {thread.can_rate && !pending && !running &&
        <CaseFeedback value={pendingFeedback === undefined ? thread.feedback : pendingFeedback}
          saving={pendingFeedback !== undefined} busy={busy} onSave={saveFeedback} />}
      </div>
    </aside>}
  </section>;
}
