import { useEffect, useLayoutEffect, useState } from 'react';
import api from '../api';
import InvestigationAgent from './InvestigationAgent';
import ProgramIndex from './ProgramIndex';
import SkillBrowser from './SkillBrowser';
import SettingsHeader, { currentSettingsSection, settingsSections } from './SettingsHeader';
import Monitor from './Monitor';
import ElectricLogo from './ElectricLogo';

const searchRepos = (q, page) => api('admin/repositories?' + new URLSearchParams({ q, page }));
const loadSkills = () => api('admin/skills');

export default function Settings({ initialSection }) {
  const [section, setSection] = useState(initialSection);
  const [navigated, setNavigated] = useState(false);
  const [headingDetails, setHeadingDetails] = useState(null);
  const [headingActions, setHeadingActions] = useState(null);
  const [user, setUser] = useState(null);
  const [loggingOut, setLoggingOut] = useState(false);
  const [accountError, setAccountError] = useState('');

  useEffect(() => {
    const controller = new AbortController();
    api('me', { signal: controller.signal }).then(account => {
      if (!account.admin) location.replace(document.baseURI);
      else setUser(account);
    }).catch(error => { if (!controller.signal.aborted) setAccountError(error.message); });
    return () => controller.abort();
  }, []);

  useEffect(() => {
    function restore() {
      const next = currentSettingsSection();
      if (!next) { location.reload(); return; }
      setNavigated(true);
      setSection(next);
    }
    window.addEventListener('popstate', restore);
    return () => window.removeEventListener('popstate', restore);
  }, []);

  useLayoutEffect(() => { document.title = settingsSections[section].title; }, [section]);

  function navigate(next, href) {
    history.pushState(null, '', href);
    setNavigated(true);
    setSection(next);
  }

  async function logout() {
    setLoggingOut(true);
    try {
      await api('logout', { method: 'POST' });
      location.replace(document.baseURI);
    } catch (error) {
      setAccountError(error.message);
      setLoggingOut(false);
    }
  }

  const monitor = section === 'monitor';
  const { title, icon } = settingsSections[section];
  return <main className={monitor ? 'monitor' : 'settings-page'}><div className="mon-wrap">
    <SettingsHeader section={section} navigate={navigate} user={user} busy={loggingOut} status={accountError} logout={logout} />
    <div className="mon-line mon-heading">
      <div>
        <h1><ElectricLogo src={icon} />{title}</h1>
        <div className="settings-heading-details" ref={setHeadingDetails} />
      </div>
      {monitor && <div className="mon-period-actions" ref={setHeadingActions} />}
    </div>
    {monitor
      ? <Monitor inlineLoading={navigated} headingDetails={headingDetails} headingActions={headingActions} />
      : user && <SettingsContent key={section} section={section} user={user} />}
  </div></main>;
}

function SettingsContent({ section, user }) {
  const [programs, setPrograms] = useState(null);
  const [busy, setBusy] = useState(true);
  const [status, setStatus] = useState('');
  const [model, setModel] = useState(null);
  const [models, setModels] = useState([]);
  const [choice, setChoice] = useState('');
  const [catalogStatus, setCatalogStatus] = useState('');

  async function act(work) {
    setBusy(true);
    setStatus('');
    try {
      await work();
      return true;
    } catch (error) {
      setStatus(error.message);
      return false;
    } finally {
      setBusy(false);
    }
  }

  useEffect(() => {
    void act(async () => {
      if (section === 'program-catalog') setPrograms(await api('programs'));
      if (section === 'model-agent') await loadModel();
    });
  }, [section]);

  function changeProgram(name, options) {
    return act(async () => {
      await api('programs' + (name ? '?name=' + encodeURIComponent(name) : ''), options);
      setPrograms(await api('programs'));
    });
  }

  async function loadModel() {
    const saved = (await api('admin/model')).model;
    setModel(saved);
    setChoice('');
    setModels([]);
    setCatalogStatus('正在讀取 OpenCode 模型清單…');
    try {
      const list = await api('admin/models');
      setModels(list);
      setChoice(list.some(item => item.id === saved) ? saved : '');
      setCatalogStatus(list.length ? '' : 'OpenCode 目前未列出模型。');
    } catch (error) {
      if (error.status === 401 || error.status === 403) throw error;
      setCatalogStatus('無法取得 OpenCode 模型清單。' + error.message);
    }
  }

  async function saveModel(event) {
    event.preventDefault();
    if (!choice) return;
    if (await act(async () => {
      const result = await api('admin/model', {
        method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ model: choice })
      });
      setModel(result.model);
    })) setStatus('已儲存模型設定');
  }

  return <>
    {status && <p className="settings-status" role="status">{status}</p>}
    {section === 'program-catalog' && !programs && busy && <p className="settings-pending" role="status">正在載入程式索引…</p>}
    {section === 'program-catalog' && programs && <ProgramIndex status={status} searchRepos={searchRepos} loadSkills={loadSkills} programs={programs} busy={busy}
      save={(name, values) => changeProgram(name, { method: name ? 'PUT' : 'POST',
        headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(values) })}
      remove={name => changeProgram(name, { method: 'DELETE' })} />}
    {section === 'skills' && <SkillBrowser sites={user.sites} api={api} />}
    {section === 'model-agent' && <>
    <form id="model-form" onSubmit={saveModel}>
      <p>目前模型：<strong>{model === null ? '…' : model || '由 OpenCode 選擇'}</strong></p>
      <label>可用模型<select name="model" value={choice}
        onChange={event => setChoice(event.target.value)} required disabled={busy || !models.length}>
        <option value="" disabled>請選擇模型</option>
        {models.map(item => <option key={item.id} value={item.id}>
          {item.id}{item.image_input ? '（支援圖片）' : ''}
        </option>)}
      </select></label>
      {catalogStatus && <p role="status">{catalogStatus}</p>}
      <button type="button" disabled={busy} onClick={() => act(loadModel)}>重新取得清單</button>
      <p>儲存後，所有案件從下一次提問起使用此模型。</p>
      <button type="submit" className="settings-action" disabled={busy || !choice}>
        <svg aria-hidden="true" width="16" height="16" viewBox="0 0 16 16" fill="none">
          <path d="M2 2h9l3 3v9H2zM5 2v4h5V2M5 14V9h6v5" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" />
        </svg>
        儲存模型
      </button>
    </form>
    <InvestigationAgent sites={user.sites} />
    </>}
  </>;
}
