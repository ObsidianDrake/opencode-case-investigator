import scarecrow from '../../assets/scarecrow.png';

export default function Header({ user, busy, inSettings, startInvestigation, openSettings, logout }) {
  const brand = <><img className="brandmark" src={scarecrow} alt="" /><strong>DRC查案助手</strong></>;
  return <header>
    {user
      ? <button type="button" className="brand" disabled={busy} onClick={startInvestigation}
          aria-label="DRC查案助手，開始新的調查" title="開始新的調查">{brand}</button>
      : <div className="brand">{brand}</div>}
    {user === null && <span className="login-access"><i aria-hidden="true" />內部使用</span>}
    {user && <>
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
    </>}
  </header>;
}
