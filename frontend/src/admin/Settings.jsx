import { useEffect, useLayoutEffect, useState } from 'react';
import api from '../api';
import ModelAgentSettings from './ModelAgentSettings';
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
      : user && (section === 'model-agent' ? <ModelAgentSettings sites={user.sites} />
        : section === 'skills' ? <SkillBrowser sites={user.sites} api={api} />
        : <ProgramSettings />)}
  </div></main>;
}

function ProgramSettings() {
  const [programs, setPrograms] = useState(null);
  const [busy, setBusy] = useState(true);
  const [status, setStatus] = useState('');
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
    void act(async () => setPrograms(await api('programs')));
  }, []);

  function changeProgram(name, options) {
    return act(async () => {
      await api('programs' + (name ? '?name=' + encodeURIComponent(name) : ''), options);
      setPrograms(await api('programs'));
    });
  }

  return <>
    {status && <p className="settings-status" role="status">{status}</p>}
    {!programs && busy && <p className="settings-pending" role="status">正在載入程式索引…</p>}
    {programs && <ProgramIndex status={status} searchRepos={searchRepos} loadSkills={loadSkills} programs={programs} busy={busy}
      save={(name, values) => changeProgram(name, { method: name ? 'PUT' : 'POST',
        headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(values) })}
      remove={name => changeProgram(name, { method: 'DELETE' })} />}
  </>;
}
