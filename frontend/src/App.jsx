import { useEffect, useRef, useState } from 'react';
import api from './api';
import Login from './auth/Login';
import useSessionRefresh from './auth/useSessionRefresh';
import Settings from './admin/Settings';
import CaseSidebar from './investigations/CaseSidebar';
import MessageForm, { draftKeyFor } from './investigations/MessageForm';
import Thread from './investigations/Thread';
import Header from './shared/Header';
import Hero from './shared/Hero';

export default function App() {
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
  const detailVersion = useRef(0);
  const [status, setStatus] = useState('');
  const locked = useRef(false);

  useSessionRefresh(user, caseListVersion, setCases, setUser, setStatus);

  async function act(work) {
    if (locked.current) return false;
    locked.current = true;
    setBusy(true);
    setStatus('處理中…');
    try {
      await work();
      setStatus('');
      return true;
    } catch (error) {
      if (error.status === 401) setUser(null);
      setStatus(error.message);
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

  async function refreshCase(id) {
    const version = selectedCase.current === id ? ++detailVersion.current : null;
    const data = await api('cases/' + id);
    if (selectedCase.current === id && version === detailVersion.current) setThread({ ...data, id });
    caseListVersion.current++;
    setCases(list => list.map(c => c.id === id ? { ...c, session_title: data.session_title } : c));
    return data;
  }

  async function openCase(item, replace = false) {
    const id = item.id;
    setCaseUrl(item, replace);
    setThread(current => current?.id === id ? current : null);
    setView('thread');
    await refreshCase(id);
  }

  useEffect(() => {
    act(async () => {
      const me = await api('me');
      const [list, mappings] = await Promise.all([api('cases'), api('programs')]);
      setCases(list);
      setPrograms(mappings);
      setUser(me);
      if (me.admin && new URLSearchParams(location.search).get('view') === 'settings') setView('admin');
      const requested = new URLSearchParams(location.search).get('case');
      if (requested !== null) {
        const selected = list.find(item => item.sid === requested);
        if (!selected) throw new Error('找不到此案件，請確認分享網址。');
        await openCase(selected, true);
      }
    });
    const restorePage = () => location.reload();
    window.addEventListener('popstate', restorePage);
    return () => window.removeEventListener('popstate', restorePage);
  }, []);

  async function turn(id, body) {
    if (pendingTurns.current.has(id)) return false;
    pendingTurns.current.add(id);
    const image = body?.get('image');
    const outgoing = body ? { id: 'outgoing', after: thread.messages.at(-1)?.id,
      author: user.login, body: body.get('text'), image: image ? URL.createObjectURL(image) : null } : null;
    setCases(list => list.map(c => c.id === id ? { ...c, outgoing, running: true, turnError: '' } : c));
    let accepted = false;
    let errorMessage = '';
    try {
      await api('cases/' + id + '/turn', { method: 'POST', body });
      accepted = true;
    } catch (error) {
      errorMessage = error.message;
      if (error.status === 401) setUser(null);
    }
    try {
      const updated = await refreshCase(id);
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
    });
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
    return act(async () => { setPrograms(await api('programs')); setCaseUrl(null); setView(next); });
  }

  function changeProgram(name, options) {
    return act(async () => {
      await api('programs' + (name ? '?name=' + encodeURIComponent(name) : ''), options);
      setPrograms(await api('programs'));
    });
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

  const inSettings = ['admin', 'model', 'skills'].includes(view);
  const currentCase = cases.find(c => c.id === thread?.id);
  return <>
    <Header user={user} busy={busy} inSettings={inSettings} startInvestigation={startInvestigation}
      openSettings={() => { if (!inSettings) switchView('admin'); }}
      logout={() => act(async () => { await api('logout', { method: 'POST' }); location.reload(); })} />
    <main><p id="status" role="status">{status}</p>
      {user === null && <Login />}
      {user && <div id="workspace" className={view === 'thread' && !casesOpen ? 'cases-closed' : ''}>
        <CaseSidebar cases={cases} threadId={thread?.id} inThread={view === 'thread'} busy={busy}
          open={casesOpen} onToggle={() => setCasesOpen(!casesOpen)} startInvestigation={startInvestigation}
          openCase={item => act(() => openCase(item))} renameCase={renameCase} deleteCase={deleteCase} onError={setStatus} />
        <article>
          {inSettings && user.admin && <Settings view={view} setView={setView} sites={user.sites}
            programs={programs} changeProgram={changeProgram} openPrograms={() => switchView('admin')}
            act={act} busy={busy} status={status} setStatus={setStatus} />}
          <section id="intake" hidden={view !== 'intake'}><Hero label="查案助理" title="開始新的調查" />
            <MessageForm draftKey={draftKeyFor(user.id, 'intake')} sites={user.sites} programs={programs} busy={busy} onSend={createCase} onError={setStatus} />
          </section>
          {view === 'thread' && thread && <Thread outgoing={currentCase?.outgoing} draftKey={draftKeyFor(user.id, thread.sid)} key={thread.id} thread={thread} thinking={!!currentCase?.running} turnError={currentCase?.turnError} busy={busy}
            saveFeedback={outcome => saveFeedback(thread.id, outcome)} refresh={() => refreshCase(thread.id)} retry={() => turn(thread.id)} reply={data => turn(thread.id, data)} onError={setStatus} />}
        </article>
      </div>}
    </main>
  </>;
}
