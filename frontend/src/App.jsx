import { useCallback, useEffect, useRef, useState } from 'react';
import api from './api';
import Login from './auth/Login';
import useSessionRefresh from './auth/useSessionRefresh';
import FeedbackReminder from './investigations/FeedbackReminder';
import CaseActions, { CaseDialogs } from './investigations/CaseActions';
import CaseSidebar from './investigations/CaseSidebar';
import MessageForm, { draftKeyFor, EnterPreferenceProvider } from './investigations/MessageForm';
import IntakePreloader from './investigations/IntakePreloader';
import IntakeHeading from './investigations/IntakeHeading';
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
  const dismissReminder = useCallback(() => setUser(current => current && { ...current, reminders: [] }), []);
  const [caseAction, setCaseAction] = useState(null);
  const [cases, setCases] = useState([]);
  const [programs, setPrograms] = useState([]);
  const [casesOpen, setCasesOpen] = useState(() => window.innerWidth > 760);
  const [view, setView] = useState('intake');
  const [thread, setThread] = useState(null);
  const [operation, setOperation] = useState(null);
  const busy = operation !== null;
  const preparingCase = operation === 'create-case';
  const [reveal, setReveal] = useState(false);
  const showingCurtain = preparingCase || reveal;
  const pendingTurns = useRef(new Set());
  const [pendingFeedback, setPendingFeedback] = useState({});
  const caseListVersion = useRef(0);
  const selectedCase = useRef(null);
  const caseRequest = useRef(null);
  const programRequest = useRef(null);
  const [loadingCase, setLoadingCase] = useState(null);
  const detailVersion = useRef(0);
  const [notice, setNotice] = useState(null);
  const noticeId = useRef(0);
  const setStatus = useCallback((message, title = '操作提示') => {
    setNotice(message ? { id: ++noticeId.current, message, title } : null);
  }, []);
  const locked = useRef(false);

  useEffect(() => {
    if (!reveal) return;
    // Background tabs can suppress the animationend event.
    const timer = setTimeout(() => setReveal(false), 850);
    return () => clearTimeout(timer);
  }, [reveal]);

  useSessionRefresh(user, caseListVersion, setCases, setUser, setStatus);

  function cancelCaseRequest() {
    caseRequest.current?.abort();
    caseRequest.current = null;
    setLoadingCase(null);
  }

  async function act(work, { errorTitle, onFailure, operation = 'working' } = {}) {
    if (locked.current) return false;
    cancelCaseRequest();
    locked.current = true;
    setOperation(operation);
    setStatus('');
    try {
      await work();
      return true;
    } catch (error) {
      if (error.status === 401) setUser(null);
      if (onFailure && error.status !== 401) onFailure(error.message);
      else setStatus(error.message, errorTitle);
      return false;
    } finally {
      locked.current = false;
      setOperation(null);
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

  function updateCaseListItem(id, fields) {
    caseListVersion.current++;
    setCases(list => list.map(c => c.id === id ? { ...c, ...fields } : c));
  }

  async function refreshCase(id) {
    const version = selectedCase.current === id ? ++detailVersion.current : null;
    const data = await api('cases/' + id);
    if (selectedCase.current === id && version === detailVersion.current) setThread({ ...data, id });
    updateCaseListItem(id, { session_title: data.session_title, feedback: data.feedback });
    return data;
  }

  function showCase(item, data, replace) {
    detailVersion.current++;
    setCaseUrl(item, replace);
    setThread({ ...data, id: item.id });
    setView('thread');
    updateCaseListItem(item.id, { session_title: data.session_title, feedback: data.feedback });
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
      const me = await api('me?include=feedback-reminders');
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
    });
  }, []);

  useEffect(() => {
    const restorePage = () => {
      setCaseAction(null);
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

  useEffect(() => () => {
    caseRequest.current?.abort();
    programRequest.current?.abort();
  }, [user]);

  async function turn(id, body) {
    if (pendingTurns.current.has(id)) return false;
    pendingTurns.current.add(id);
    const outgoing = body ? { id: 'outgoing', after: thread.messages.at(-1)?.id,
      author: user.login, body: body.get('text'), images: body.getAll('image') } : null;
    setCases(list => list.map(c => c.id === id ? { ...c, outgoing, running: true, turnError: null } : c));
    let accepted = false;
    let turnError = null;
    try {
      await api('cases/' + id + '/turn', { method: 'POST', body });
      accepted = true;
    } catch (error) {
      turnError = error;
      if (error.status === 401) setUser(null);
    }
    try {
      if (turnError?.code === 'run_folder_unavailable') return false;
      const updated = await refreshCase(id);
      if (turnError?.status === 409 && updated.active_turn) turnError = null;
      if (outgoing && updated.messages.some(m => m.id > outgoing.after &&
          m.author === outgoing.author && m.body === outgoing.body.trim())) accepted = true;
    } catch (error) {
      if (!turnError) turnError = error;
      if (error.status === 401) setUser(null);
    } finally {
      pendingTurns.current.delete(id);
      setCases(list => list.map(c => c.id === id ? { ...c, outgoing: null, running: false, turnError } : c));
    }
    return accepted;
  }

  function createCase(data, sourceId, onFailure) {
    return act(async () => {
      const path = sourceId ? 'cases/' + sourceId + '/reinvestigate' : 'cases';
      const created = await api(path, { method: 'POST', body: data });
      setCaseAction(null);
      setReveal(true);
      const { id, sid, program, session_title, can_reply, model, parent_case_id } = created;
      caseListVersion.current++;
      setCases(list => [{ id, sid, program, session_title, model, parent_case_id, feedback: created.feedback, can_manage: can_reply }, ...list]);
      setCasesOpen(false);
      setCaseUrl(created);
      setThread(created);
      setView('thread');
      void turn(id);
    }, { operation: 'create-case', errorTitle: '無法建立調查', onFailure });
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

  async function startInvestigation() {
    if (locked.current) return;
    cancelCaseRequest();
    setStatus('');
    setCaseUrl(null);
    setView('intake');

    if (programRequest.current) return;
    const request = new AbortController();
    programRequest.current = request;
    try {
      const mappings = await api('programs', { signal: request.signal });
      if (!request.signal.aborted) setPrograms(mappings);
    } catch (error) {
      if (request.signal.aborted) return;
      if (error.status === 401) setUser(null);
      if (selectedCase.current === null || error.status === 401) setStatus(error.message, '無法更新程式清單');
    } finally {
      programRequest.current = null;
    }
  }

  async function saveFeedback(id, outcome, fromReminder = false) {
    if (Object.hasOwn(pendingFeedback, id)) return;
    setPendingFeedback(current => ({ ...current, [id]: outcome }));
    try {
      const { feedback } = await api('cases/' + id + '/feedback', { method: 'PUT',
        headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ outcome }) });
      updateCaseListItem(id, { feedback });
      setThread(current => current?.id === id ? { ...current, feedback } : current);
    } catch (error) {
      if (error.status === 401) setUser(null);
      if (fromReminder) throw error;
      if (selectedCase.current === id || error.status === 401) setStatus(error.message, '無法儲存案件回饋');
    } finally {
      setPendingFeedback(current => {
        const remaining = { ...current };
        delete remaining[id];
        return remaining;
      });
    }
  }

  function renameCase(id, values) {
    return act(async () => {
      const names = await api('cases/' + id, { method: 'PATCH',
        headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(values) });
      updateCaseListItem(id, names);
      setThread(c => c?.id === id ? { ...c, ...names } : c);
    });
  }

  const warning = notice && <SwipeToast key={notice.id} title={notice.title} message={notice.message}
    onDismiss={() => setNotice(current => current === notice ? null : current)} />;
  const currentCase = cases.find(c => c.id === thread?.id);
  return <main className={user === undefined ? 'session-pending' : undefined}>
    {!user && warning}
    {user === null && <Login />}
    {user && showingCurtain && <IntakePreloader theme={intakeTheme} reveal={reveal} onRevealed={() => setReveal(false)} />}
    {user && <div id="workspace" inert={showingCurtain} aria-busy={preparingCase || undefined} data-theme={intakeTheme} className={casesOpen ? '' : 'cases-closed'}>
      {warning}
      {user.reminders?.length > 0 && <FeedbackReminder reminders={user.reminders} cases={cases}
        saveFeedback={(id, value) => saveFeedback(id, value, true)}
        onDismiss={dismissReminder} />}
      {caseAction && <CaseDialogs action={caseAction} item={cases.find(c => c.id === caseAction.id)}
        busy={busy} close={() => setCaseAction(null)} renameCase={renameCase} deleteCase={deleteCase} createCase={createCase} />}
      <CaseSidebar cases={cases} threadId={thread?.id} inThread={view === 'thread'} busy={busy}
        open={casesOpen} onToggle={() => setCasesOpen(!casesOpen)} startInvestigation={startInvestigation}
        openCase={openCase} loadingCase={loadingCase} onAction={setCaseAction} onError={setStatus} />
      <article>
        <EnterPreferenceProvider key={user.id} userId={user.id}>
          <Header inThread={view === 'thread'} user={user} busy={busy} startInvestigation={startInvestigation}
            themePicker={<IntakeThemePicker themes={intakeThemes} value={intakeTheme} onChange={changeIntakeTheme} />}
            openSettings={() => location.assign('setting')}
            logout={() => act(async () => { await api('logout', { method: 'POST' }); location.reload(); })} />
          <div className="workspace-content">
            <section id="intake" hidden={view !== 'intake'}>
              <IntakeHeading />
              <MessageForm active={view === 'intake'} draftKey={draftKeyFor(user.id, 'intake')} sites={user.sites} programs={programs} busy={busy} onSend={createCase} onError={setStatus} />
            </section>
            {view === 'thread' && thread && <Thread outgoing={currentCase?.outgoing} draftKey={draftKeyFor(user.id, thread.sid)} key={thread.id} thread={thread} thinking={!!currentCase?.running} turnError={currentCase?.turnError} busy={busy}
              actions={currentCase?.can_manage ? <CaseActions item={currentCase} onAction={setCaseAction} busy={busy} onError={setStatus} /> : null}
              related={cases.filter(c => c.id === thread.parent_case_id || c.parent_case_id === thread.id)} openCase={openCase}
              onFeedbackChange={feedback => updateCaseListItem(thread.id, { feedback })}
              pendingFeedback={pendingFeedback[thread.id]} saveFeedback={outcome => saveFeedback(thread.id, outcome)} refresh={() => refreshCase(thread.id)} retry={() => turn(thread.id)} reply={data => turn(thread.id, data)} onError={setStatus} />}
          </div>
        </EnterPreferenceProvider>
      </article>
    </div>}
  </main>;
}
