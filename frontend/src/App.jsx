import { useCallback, useEffect, useRef, useState } from 'react';
import api from './api';
import Login from './auth/Login';
import useSessionRefresh from './auth/useSessionRefresh';
import CaseSidebar from './investigations/CaseSidebar';
import MessageForm, { draftKeyFor } from './investigations/MessageForm';
import IntakeThemePicker from './investigations/IntakeThemePicker';
import SwipeToast from './investigations/SwipeToast';
import Thread from './investigations/Thread';
import Header from './shared/Header';
import './investigations/intake-shell.css';

const intakeThemes = { slate: '霧藍', sage: '鼠尾草綠', sand: '暖砂', graphite: '石墨黑' };
const themeKey = 'case-investigator.intake-theme';

export default function App() {
  const [intakeTheme, setIntakeTheme] = useState(() => {
    try {
      const saved = localStorage.getItem(themeKey);
      if (Object.hasOwn(intakeThemes, saved)) return saved;
    } catch { /* Storage may be unavailable in a private browser. */ }
    return 'slate';
  });

  function changeIntakeTheme(theme) {
    setIntakeTheme(theme);
    try { localStorage.setItem(themeKey, theme); }
    catch { /* The selection still applies for this visit. */ }
  }

  const [user, setUser] = useState(undefined);
  const [cases, setCases] = useState([]);
  const [programs, setPrograms] = useState([]);
  const [casesOpen, setCasesOpen] = useState(() => window.innerWidth > 760);
  const [view, setView] = useState('intake');
  const [thread, setThread] = useState(null);
  const [busy, setBusy] = useState(false);
  const pendingTurns = useRef(new Set());
  const caseListVersion = useRef(0);
  const selectedCase = useRef(null);
  const caseRequest = useRef(null);
  const [loadingCase, setLoadingCase] = useState(null);
  const detailVersion = useRef(0);
  const [notice, setNotice] = useState(null);
  const noticeId = useRef(0);
  const setStatus = useCallback((message, title = '操作提示') => {
    setNotice(message ? { id: ++noticeId.current, message, title } : null);
  }, []);
  const locked = useRef(false);

  useSessionRefresh(user, caseListVersion, setCases, setUser, setStatus);

  function cancelCaseRequest() {
    caseRequest.current?.abort();
    caseRequest.current = null;
    setLoadingCase(null);
  }

  async function act(work, { pendingMessage = '處理中…', errorTitle } = {}) {
    if (locked.current) return false;
    cancelCaseRequest();
    locked.current = true;
    setBusy(true);
    if (pendingMessage !== null) setNotice(pendingMessage ? { message: pendingMessage, pending: true } : null);
    try {
      await work();
      setStatus('');
      return true;
    } catch (error) {
      if (error.status === 401) setUser(null);
      setStatus(error.message, errorTitle);
      return false;
    } finally {
      locked.current = false;
      setBusy(false);
    }
  }

  function setCaseUrl(item, replace = false) {
    selectedCase.current = item?.id ?? null;
    const url = new URL(location.href);
    if (!item) url.searchParams.delete('case');
    else url.searchParams.set('case', item.sid);
    if (url.href !== location.href) {
      history[replace ? 'replaceState' : 'pushState'](null, '', url);
    }
  }

  function updateCaseTitle(id, title) {
    caseListVersion.current++;
    setCases(list => list.map(c => c.id === id ? { ...c, session_title: title } : c));
  }

  async function refreshCase(id) {
    const version = selectedCase.current === id ? ++detailVersion.current : null;
    const data = await api('cases/' + id);
    if (selectedCase.current === id && version === detailVersion.current) setThread({ ...data, id });
    updateCaseTitle(id, data.session_title);
    return data;
  }

  function showCase(item, data, replace) {
    detailVersion.current++;
    setCaseUrl(item, replace);
    setThread({ ...data, id: item.id });
    setView('thread');
    updateCaseTitle(item.id, data.session_title);
  }

  async function openCase(item, fromHistory = false) {
    caseRequest.current?.abort();
    const request = new AbortController();
    caseRequest.current = request;
    setLoadingCase(item.id);
    setStatus('');
    try {
      const data = await api('cases/' + item.id, { signal: request.signal });
      if (request.signal.aborted) return;
      showCase(item, data, fromHistory);
    } catch (error) {
      if (request.signal.aborted) return;
      if (error.status === 401) setUser(null);
      else if (fromHistory) setCaseUrl(view === 'thread' ? thread : null, true);
      setStatus(error.message);
    } finally {
      if (caseRequest.current === request) {
        caseRequest.current = null;
        setLoadingCase(null);
      }
    }
  }

  useEffect(() => {
    act(async () => {
      const me = await api('me');
      const [list, mappings] = await Promise.all([api('cases'), api('programs')]);
      setCases(list);
      setPrograms(mappings);
      const requested = new URLSearchParams(location.search).get('case');
      try {
        if (requested !== null) {
          const selected = list.find(item => item.sid === requested);
          if (!selected) throw new Error('找不到此案件，請確認分享網址。');
          const data = await api('cases/' + selected.id);
          showCase(selected, data, true);
        }
      } finally {
        setUser(me);
      }
    }, { pendingMessage: '' });
  }, []);

  useEffect(() => {
    const restorePage = () => {
      if (!user || locked.current) { location.reload(); return; }
      const query = new URLSearchParams(location.search);
      const sid = query.get('case');
      if (sid !== null) {
        const item = cases.find(c => c.sid === sid);
        if (item) { void openCase(item, true); return; }
        // Refresh the list for a history entry missing from the current session.
        location.reload();
        return;
      }
      cancelCaseRequest();
      setStatus('');
      setCaseUrl(null, true);
      setView('intake');
    };
    window.addEventListener('popstate', restorePage);
    return () => window.removeEventListener('popstate', restorePage);
  }, [user, cases, thread, view]);

  useEffect(() => () => caseRequest.current?.abort(), [user]);

  async function turn(id, body) {
    if (pendingTurns.current.has(id)) return false;
    pendingTurns.current.add(id);
    const image = body?.get('image');
    const outgoing = body ? { id: 'outgoing', after: thread.messages.at(-1)?.id,
      author: user.login, body: body.get('text'), image: image ? URL.createObjectURL(image) : null } : null;
    setCases(list => list.map(c => c.id === id ? { ...c, outgoing, running: true, turnError: '' } : c));
    let accepted = false;
    let errorMessage = '';
    let conflict = false;
    try {
      await api('cases/' + id + '/turn', { method: 'POST', body });
      accepted = true;
    } catch (error) {
      errorMessage = error.message;
      conflict = error.status === 409;
      if (error.status === 401) setUser(null);
    }
    try {
      const updated = await refreshCase(id);
      if (conflict && updated.active_turn) errorMessage = '';
      if (outgoing && updated.messages.some(m => m.id > outgoing.after &&
          m.author === outgoing.author && m.body === outgoing.body.trim())) accepted = true;
    } catch (error) {
      if (!errorMessage) errorMessage = error.message;
      if (error.status === 401) setUser(null);
    } finally {
      if (outgoing?.image) URL.revokeObjectURL(outgoing.image);
      pendingTurns.current.delete(id);
      setCases(list => list.map(c => c.id === id ? { ...c, outgoing: null, running: false, turnError: errorMessage } : c));
    }
    return accepted;
  }

  function createCase(data) {
    return act(async () => {
      const created = await api('cases', { method: 'POST', body: data });
      const { id, sid, program, session_title, can_reply } = created;
      caseListVersion.current++;
      setCases(list => [{ id, sid, program, session_title, can_manage: can_reply }, ...list]);
      setCasesOpen(false);
      setCaseUrl(created);
      setThread(created);
      setView('thread');
      void turn(id);
    }, { pendingMessage: null, errorTitle: '無法建立調查' });
  }

  function deleteCase(id) {
    return act(async () => {
      await api('cases/' + id, { method: 'DELETE' });
      caseListVersion.current++;
      setCases(list => list.filter(item => item.id !== id));
      if (view === 'thread' && thread?.id === id) {
        setThread(null);
        setView('intake');
        setCaseUrl(null, true);
      }
    });
  }

  function switchView(next) {
    return act(async () => { setPrograms(await api('programs')); setCaseUrl(null); setView(next); }, { pendingMessage: '' });
  }

  function startInvestigation() {
    return switchView('intake');
  }

  function saveFeedback(id, outcome) {
    return act(async () => {
      const { feedback } = await api('cases/' + id + '/feedback', { method: 'PUT',
        headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ outcome }) });
      setThread(current => current?.id === id ? { ...current, feedback } : current);
    });
  }

  function renameCase(id, values) {
    return act(async () => {
      const names = await api('cases/' + id, { method: 'PATCH',
        headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(values) });
      caseListVersion.current++;
      setCases(list => list.map(c => c.id === id ? { ...c, ...names } : c));
      setThread(c => c?.id === id ? { ...c, ...names } : c);
    });
  }

  const showIntakeWarning = user && view === 'intake' && notice && !notice.pending;
  const currentCase = cases.find(c => c.id === thread?.id);
  const inInvestigation = view === 'intake' || view === 'thread';
  const header = <Header inInvestigation={inInvestigation} inThread={view === 'thread'} themePicker={inInvestigation && <IntakeThemePicker
      themes={intakeThemes} value={intakeTheme} onChange={changeIntakeTheme} />} user={user} busy={busy} startInvestigation={startInvestigation}
      openSettings={() => location.assign('setting')}
      logout={() => act(async () => { await api('logout', { method: 'POST' }); location.reload(); })} />;
  return <>
    {!inInvestigation && header}
    <main className={user === undefined ? 'session-pending' : undefined}><p id="status" role="status">{!showIntakeWarning && notice?.message}</p>
      {user === null && <Login />}
      {user && <div id="workspace" data-theme={inInvestigation ? intakeTheme : undefined} className={inInvestigation && !casesOpen ? 'cases-closed' : ''}>
        {showIntakeWarning && <SwipeToast key={notice.id} title={notice.title} message={notice.message}
          onDismiss={() => setNotice(current => current === notice ? null : current)} />}
        <CaseSidebar inInvestigation={inInvestigation} cases={cases} threadId={thread?.id} inThread={view === 'thread'} busy={busy}
          open={casesOpen} onToggle={() => setCasesOpen(!casesOpen)} startInvestigation={startInvestigation}
          openCase={openCase} loadingCase={loadingCase} renameCase={renameCase} deleteCase={deleteCase} onError={setStatus} />
        <article>
          {inInvestigation && header}
          <section id="intake" hidden={view !== 'intake'}><h1 className="intake-heading">開始新的調查</h1>
            <MessageForm draftKey={draftKeyFor(user.id, 'intake')} sites={user.sites} programs={programs} busy={busy} onSend={createCase} onError={setStatus} />
          </section>
          {view === 'thread' && thread && <Thread outgoing={currentCase?.outgoing} draftKey={draftKeyFor(user.id, thread.sid)} key={thread.id} thread={thread} thinking={!!currentCase?.running} turnError={currentCase?.turnError} busy={busy}
            saveFeedback={outcome => saveFeedback(thread.id, outcome)} refresh={() => refreshCase(thread.id)} retry={() => turn(thread.id)} reply={data => turn(thread.id, data)} onError={setStatus} />}
        </article>
      </div>}
    </main>
  </>;
}
