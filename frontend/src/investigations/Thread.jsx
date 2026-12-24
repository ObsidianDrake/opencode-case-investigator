import ImageGallery from '../shared/ImageGallery';
import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import { flushSync } from 'react-dom';
import api from '../api';
import Hero from '../shared/Hero';
import Markdown, { LinkedText } from '../shared/Markdown';
import PanelToggle from '../shared/PanelToggle';
import CaseFeedback from './CaseFeedback';
import MessageForm from './MessageForm';
import FolderWarning from './FolderWarning';
import useRunFolder from './useRunFolder';
import QuoteSelection from './QuoteSelection';
import { caseTitle, caseSubtitle } from './caseTitles';


// Clockwise phase of each cell in the 3×3 Lattice Loader orbit.
const orbitPhases = [0, 1, 2, 7, null, 3, 6, 5, 4];

const messageTime = new Intl.DateTimeFormat('zh-TW', {
  timeZone: 'Asia/Taipei', year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23'
});

function MessageTime({ timestamp }) {
  if (timestamp == null) return null;
  const date = new Date(timestamp * 1000);
  return <time dateTime={date.toISOString()} title="台北時間">{messageTime.format(date)}</time>;
}

function MessageImages({ message }) {
  const images = message.images || (message.image ? [message.image] : []);
  if (!images.length) return null;
  return <div className="message-images">
    <ImageGallery images={images} renderItem={(thumbnail, index) => <figure key={index}>
      {thumbnail}
      {images.length > 1 && <figcaption>第 {index + 1} 張</figcaption>}
    </figure>} />
  </div>;
}

function ThinkingText({ text, live, timestamp, children }) {
  const [expanded, setExpanded] = useState(false);
  const contentId = useId();
  const hasText = Boolean(text?.trim());
  if (!live && !hasText && timestamp == null) return null;
  return <div className="thinking-text">
    <div className="thinking-actions">
      {(live || hasText) && <button type="button" className="thinking-toggle" disabled={!hasText}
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
      </button>}
      <MessageTime timestamp={timestamp} />
      {children}
    </div>
    {hasText && <div className="thinking-full" id={contentId} hidden={!expanded}>
      {expanded && <Markdown text={text} />}
    </div>}
  </div>;
}

export default function Thread({ draftKey, outgoing, thread, actions, related, openCase, thinking, turnError, busy, pendingFeedback, saveFeedback, onFeedbackChange, retry, reply, refresh, onError }) {
  const [heroOpen, setHeroOpen] = useState(true);
  const lastMessage = thread.messages.at(-1);
  const pending = lastMessage?.author !== '@agent';
  const [snapshot, setSnapshot] = useState(null);
  const activity = thread.active_turn || snapshot?.turn_id;
  const running = Boolean(thinking || activity);
  const rejection = turnError?.code === 'run_folder_unavailable' ? turnError : null;
  const folder = useRunFolder(thread.id, thread.can_reply && !running, rejection);
  const blocked = Boolean(folder.reason);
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
  useEffect(() => {
    if (blocked) setIdleReplyOpen(true);
  }, [blocked]);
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
    let lastFeedback = thread.feedback;
    let live = true;
    let timer;
    async function poll() {
      try {
        const result = await api('cases/' + thread.id + '/activity' + (watchThinking ? '?reasoning=1' : ''));
        if (!live) return;
        setSnapshot(result);
        if (!thread.can_rate && result.feedback !== lastFeedback) {
          lastFeedback = result.feedback;
          onFeedbackChange(result.feedback);
        }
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
  const canRate = thread.can_rate && !pending && !running;
  const feedback = !thread.can_rate && snapshot?.feedback !== undefined ? snapshot.feedback : thread.feedback;
  const showLiveReply = running && messages.at(-1)?.author !== '@agent';
  const transcript = showLiveReply ? [...messages, { author: '@agent', live: true, reasoning: currentSnapshot?.reasoning }] : messages;
  return <section id="thread">
    <div className="thread-heading">
      {heroOpen ? <Hero label={`案件對話 #${thread.id}`} title={caseTitle(thread)}>
        {caseSubtitle(thread) && <p id="subtitle">{caseSubtitle(thread)}</p>}
        <p id="meta">建立者：{thread.author || '未記錄'} · 本案總用量：{usage?.total == null ? '尚無用量紀錄' :
          usage.total.toLocaleString('zh-TW') + ' tokens' + (usage.partial || usage.pending ? '（已回報）' : '')} · <span title={[thread.folder, thread.revision].filter(Boolean).join(' · ')}>{thread.site} · {thread.model && thread.model + ' · '}{thread.folder}{thread.revision && ' · ' + thread.revision.slice(0, 8)}</span></p>
      </Hero> : <h1 className="compact-title" title={caseSubtitle(thread) || caseTitle(thread)}>{caseSubtitle(thread) || caseTitle(thread)}</h1>}
      <div className="thread-controls">
        <CaseFeedback compact={!heroOpen} value={pendingFeedback === undefined ? feedback : pendingFeedback}
          saving={pendingFeedback !== undefined} busy={busy} onSave={canRate ? saveFeedback : undefined} />
        {actions}
        <button className="heading-toggle" aria-label={heroOpen ? '收合案件標題' : '展開案件標題'} aria-expanded={heroOpen}
          onClick={() => { manualHeading.current = true; setHeroOpen(!heroOpen); }}>
          <svg aria-hidden="true" width="16" height="16" viewBox="0 0 16 16">
            <path d={heroOpen ? 'M4 10l4-4 4 4' : 'M4 6l4 4 4-4'} fill="none" stroke="currentColor" strokeWidth="1.5" />
          </svg>
        </button>
      </div>
    </div>
    <div className="conversation">
    {related.length > 0 && <nav className="related-cases" aria-label="關聯案件">
      {related.map(item => <a key={item.id} href={busy ? undefined : '?case=' + encodeURIComponent(item.sid)}
        title={[caseTitle(item), caseSubtitle(item), item.model].filter(Boolean).join(' · ')}
        onClick={event => {
          if (busy || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
          event.preventDefault();
          openCase(item);
        }}>
        <svg aria-hidden="true" viewBox="0 0 24 24"><path d="m9 15 6-6M7 11l-2 2a4.25 4.25 0 0 0 6 6l2-2M17 13l2-2a4.25 4.25 0 0 0-6-6l-2 2"/></svg>
        {item.id === thread.parent_case_id ? '原案' : '重新調查'} #{item.id} · {item.model?.split('/').pop() || '未記錄模型'}
      </a>)}
    </nav>}
    <div id="messages" ref={log} role="log" aria-label="案件對話紀錄">{transcript.map((m, index) => {
      // A pending assistant row keeps its disclosure state when the saved reply arrives in the same slot.
      if (m.author === '@agent') return <div key={'reply-' + index} className="message agent" role="group" aria-label="助理回覆">
        <ThinkingText text={m.reasoning} live={m.live} timestamp={m.created_at}>
          {m.live && thread.can_reply && <button type="button" className="stop-turn" disabled={!activity || stopping || currentSnapshot?.finished}
            onClick={stop}>{stopping ? '正在終止…' : currentSnapshot?.finished ? '正在儲存回覆…' : '終止查案'}</button>}
        </ThinkingText>
        {m.live && !historyAvailable && <small role="status">暫時無法更新思考過程，正在重試…</small>}
        {m.body && <div className="message-body"><Markdown text={m.body} /></div>}
        <MessageImages message={m} />
      </div>;
      return <div key={m.id} className="message human">
        <div className="message-author">
          <MessageTime timestamp={m.created_at} />
          <strong>{m.author}</strong>
        </div>
        {m.body && <p className="message-body"><LinkedText text={m.body} /></p>}
        <MessageImages message={m} />
      </div>;
    })}</div>
    {thread.can_reply && !pending && !running && !busy && folder.reason === '' && <QuoteSelection log={log} onAdd={appendQuote} />}
    {turnError && !rejection && <p role="alert">{turnError.message}</p>}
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
      {blocked && <FolderWarning site={thread.site} path={thread.folder} {...folder} />}
      {pending && beam === null
      ? !running && !blocked && <button id="retry" disabled={busy || folder.reason === null} onClick={retry}>重新取得回覆</button>
      : <MessageForm draftKey={draftKey} draftRef={replyDraft} hidden={blocked}
          busy={busy || running || pending || folder.reason !== ''} beam={beam} onSend={sendReply} onError={onError} />}
      </div>
    </aside>}
  </section>;
}
