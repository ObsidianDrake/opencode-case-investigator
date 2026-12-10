import scarecrow from '../../assets/scarecrow.png';

export default function Header({ inInvestigation, inThread, themePicker, user, busy, inSettings, startInvestigation, openSettings, logout }) {
  if (!user) return null;
  return <header>
    {inInvestigation ? <div className="intake-location">{inThread
      ? <><button type="button" className="workspace-home" disabled={busy} onClick={startInvestigation}>查案工作區</button>
        <span aria-hidden="true"> / </span>案件對話</>
      : '查案工作區'}</div> : <button type="button" className="brand" disabled={busy} onClick={startInvestigation}
      aria-label="DRC查案Agent，開始新的調查" title="開始新的調查">
      <img className="brandmark" src={scarecrow} alt="" /><strong>DRC查案Agent</strong>
    </button>}
    {themePicker}
    <span className="account" title={user.login}>{user.login}</span>
    {user.admin && <button type="button" className="header-action" disabled={busy} aria-current={inSettings ? 'page' : undefined}
      onClick={openSettings}>
      <svg aria-hidden="true" viewBox="0 0 24 24"><path d="m9.5 3-.6 2.2-2.1 1.2-2.2-.6-2 3.4 1.6 1.7v2.2l-1.6 1.7 2 3.4 2.2-.6 2.1 1.2.6 2.2h5l.6-2.2 2.1-1.2 2.2.6 2-3.4-1.6-1.7v-2.2l1.6-1.7-2-3.4-2.2.6-2.1-1.2-.6-2.2z"/><circle cx="12" cy="12" r="3"/></svg>
      設定
    </button>}
    <button type="button" className="header-action" disabled={busy} onClick={logout}>
      <svg aria-hidden="true" viewBox="0 0 24 24"><path d="M10 4H5v16h5m-1-8h12m-5-5 5 5-5 5"/></svg>
      登出
    </button>
  </header>;
}
