import RubberNav from './RubberNav';
import terminalIcon from '../../assets/terminal.svg';
import brainIcon from '../../assets/brain.svg';
import bookIcon from '../../assets/open-book.svg';
import monitorIcon from '../../assets/monitor-pulse.svg';

export const settingsSections = {
  'program-catalog': { label: 'Program Catalog', title: '程式索引設定', icon: terminalIcon },
  'model-agent': { label: 'Model & Agent', title: 'Model & Agent', icon: brainIcon },
  skills: { label: 'Skills', title: 'Skills', icon: bookIcon },
  monitor: { label: 'System Monitor', title: '系統監測', icon: monitorIcon }
};

export function currentSettingsSection() {
  const basePath = new URL('./', document.baseURI).pathname;
  return Object.keys(settingsSections).find(slug => location.pathname === basePath + 'setting/' + slug);
}

export default function SettingsHeader({ section, user, busy, logout, status, navigate }) {
  return <header className="mon-top settings-top">
    <div><strong>DRC查案Agent</strong>　/　<a href="./">回到查案工作區</a></div>
    <RubberNav section={section} sections={settingsSections} navigate={navigate} />
    {user && <div className="settings-account"><span title={user.login}>{user.login}</span>
      <button disabled={busy} onClick={logout}>登出</button></div>}
    {status && <p className="settings-status" role="status">{status}</p>}
  </header>;
}
