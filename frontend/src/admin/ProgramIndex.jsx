import { useEffect, useMemo, useRef, useState } from 'react';

import AnimatedList from './animated-list/AnimatedList';
import terminalIcon from '../../assets/terminal.svg';
import SearchPicker from './SearchPicker';
import DeleteConfirmation from '../shared/DeleteConfirmation';

const pageSize = 20;

export default function ProgramIndex({ programs, remove, ...formProps }) {
  const [editor, setEditor] = useState(null);
  const [deleteName, setDeleteName] = useState(null);
  const searchInput = useRef(null);
  const [query, setQuery] = useState('');
  const [repository, setRepository] = useState('');
  const [skill, setSkill] = useState('');
  const [page, setPage] = useState(1);
  const availableSkills = useMemo(() => [...new Set(programs.flatMap(p => p.skills || []))].sort(), [programs]);
  const filtered = useMemo(() => {
    const terms = query.toLowerCase().trim().split(/\s+/).filter(Boolean);
    return programs.filter(p => {
      if (repository && Boolean(p.repo) !== (repository === 'linked')) return false;
      if (skill && !p.skills?.includes(skill)) return false;
      const text = [p.name, p.program_path, p.repo, p.branch, p.entry, ...(p.skills || [])].join(' ').toLowerCase();
      return terms.every(term => text.includes(term));
    });
  }, [programs, query, repository, skill]);
  const pages = Math.max(1, Math.ceil(filtered.length / pageSize));
  const current = Math.min(page, pages);
  const start = (current - 1) * pageSize;
  const visible = useMemo(() => filtered.slice(start, start + pageSize), [filtered, start]);
  const filtering = Boolean(query.trim() || repository || skill);

  function clearFilters() {
    setQuery('');
    setRepository('');
    setSkill('');
    setPage(1);
  }

  return <>
    <section className="program-catalog" id="programs" aria-label="程式索引清單">
      <div className="catalog-controls">
        <label className="catalog-search">關鍵字
          <input ref={searchInput} type="search" value={query} placeholder="搜尋程式名稱、路徑、Repository 或 Skill"
            onChange={event => { setQuery(event.target.value); setPage(1); }} />
        </label>
        <label>Repository<select value={repository} onChange={event => { setRepository(event.target.value); setPage(1); }}>
          <option value="">全部</option><option value="linked">已綁定</option><option value="unlinked">未綁定</option>
        </select></label>
        <label>Skill<select value={skill} onChange={event => { setSkill(event.target.value); setPage(1); }}>
          <option value="">全部</option>
          {(skill && !availableSkills.includes(skill) ? [skill, ...availableSkills] : availableSkills).map(name =>
            <option key={name} value={name}>{name}</option>)}
        </select></label>
        <button type="button" className="settings-action" aria-haspopup="dialog" disabled={formProps.busy} onClick={() => setEditor({})}>
          <svg aria-hidden="true" width="16" height="16" viewBox="0 0 16 16" fill="none">
            <path d="M8 3v10M3 8h10" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" />
          </svg>
          新增程式
        </button>
      </div>
      <div className="catalog-summary">
        <span role="status">{filtering ? `符合 ${filtered.length} / ${programs.length} 筆` : `共 ${programs.length} 筆程式`}</span>
        {filtering && <button type="button" onClick={clearFilters}>清除篩選</button>}
      </div>
      {filtered.length > 0 ? <AnimatedList className="catalog-list" label="程式索引" items={visible}
        getItemKey={p => p.name} width="100%" maxHeight="clamp(260px, 53vh, 600px)" fadeSize={18}
        accentColor="#b79fc9" onItemSelect={p => { if (!formProps.busy) setEditor(p); }}
        renderItem={p => <>
          <div role="gridcell" className="catalog-identity">
            <span className="animated-list__lead" aria-hidden="true"><img src={terminalIcon} alt="" /></span>
            <div><strong>{p.name}</strong><code>{p.program_path || '未記錄路徑'}</code></div>
          </div>
          <div role="gridcell" aria-label="Repository">{p.repo ? <>{p.repo}<code>{p.branch}</code></>
            : <span className="catalog-muted">未綁定 Repository</span>}</div>
          <div role="gridcell" aria-label="Skills" className="catalog-tags">{p.skills?.map(name => <span key={name}>{name}</span>)}</div>
          <div role="gridcell" className="catalog-actions">
            <button disabled={formProps.busy} aria-label={`編輯 ${p.name}`} onClick={() => setEditor(p)}>編輯</button>
            <button type="button" disabled={formProps.busy} aria-haspopup="dialog" aria-label={`刪除 ${p.name}`}
              onClick={() => setDeleteName(p.name)}>刪除</button>
          </div>
        </>} /> : <p className="catalog-empty">{programs.length ? '沒有符合條件的程式。' : '尚未建立程式。'}</p>}
      {pages > 1 && <nav className="catalog-pages" aria-label="索引分頁">
        <button disabled={current === 1} onClick={() => setPage(current - 1)}>上一頁</button>
        <span>第 {current} / {pages} 頁</span>
        <button disabled={current === pages} onClick={() => setPage(current + 1)}>下一頁</button>
      </nav>}
    </section>
    {deleteName !== null && <DeleteConfirmation title="刪除程式索引？" name={deleteName}
      description="刪除後，建立新調查時將無法選用這個程式。既有案件會保留。"
      disabled={formProps.busy} onDismiss={() => setDeleteName(null)} onConfirm={() => {
        setDeleteName(null);
        remove(deleteName);
        requestAnimationFrame(() => searchInput.current?.focus());
      }} />}
    {editor && <ProgramDialog editing={editor} {...formProps} close={() => setEditor(null)} />}
  </>;
}

function ProgramDialog({ editing, busy, save, status, close, loadSkills, searchRepos }) {
  const dialog = useRef(null);
  const [repo, setRepo] = useState(editing.repo || '');
  const [saveFailed, setSaveFailed] = useState(false);
  const [catalog, setCatalog] = useState([]);
  const [error, setError] = useState('');
  const [selected, setSelected] = useState(editing.skills || []);
  const [query, setQuery] = useState('');
  useEffect(() => { dialog.current.showModal(); }, []);
  useEffect(() => {
    let active = true;
    loadSkills().then(names => { if (active) setCatalog(names); })
      .catch(err => { if (active) setError(err.message); });
    return () => { active = false; };
  }, [loadSkills]);

  async function submit(event) {
    event.preventDefault();
    const values = Object.fromEntries(new FormData(event.currentTarget));
    values.skills = selected;
    setSaveFailed(false);
    if (await save(editing.name, values)) close();
    else setSaveFailed(true);
  }

  return <dialog className="program-dialog" ref={dialog} aria-labelledby="program-dialog-title"
    onCancel={event => { event.preventDefault(); if (!busy) close(); }}>
    <form id="mapping" onSubmit={submit}>
      <h2 id="program-dialog-title">{editing.name ? '編輯程式' : '新增程式'}</h2>
      <label>程式名稱（必填）<input name="name" placeholder="例如：DRC 規則檢查（正式版）" defaultValue={editing?.name} required /></label>
      <label>程式路徑（必填，含檔名的絕對路徑）<input name="program_path" required pattern=".*\S.*" placeholder="/twhome/techfile/bin/" defaultValue={editing?.program_path || ''} /></label>
      <SearchPicker name="repo" label="Gitea repository" prompt="選擇 repository"
        placeholder="輸入 repository 名稱搜尋" emptyMessage="沒有符合的 repository" value={repo}
        onChange={setRepo} search={searchRepos} />
      {repo && <div key={repo}>
        <label>分支（必填）<select name="branch" required defaultValue={repo === editing?.repo ? editing.branch : ''}>
          <option value="">請選擇分支</option><option>main</option><option>master</option>
        </select></label>
        <label>入口檔（選填）<input name="entry" placeholder="repository 內相對路徑"
          defaultValue={repo === editing?.repo ? editing.entry : ''} /></label>
      </div>}
      <fieldset className="skill-picker">
        <legend>查案 Skills（選填）</legend>
        <input type="search" aria-label="搜尋 Skill" placeholder="搜尋 Skill" value={query} onChange={event => setQuery(event.target.value)} />
        {error && <p role="alert">{error}</p>}
        <div>{[...new Set([...selected, ...catalog])].sort().filter(name => name.includes(query.trim().toLowerCase())).map(name =>
          <label key={name}><input type="checkbox" checked={selected.includes(name)}
            onChange={event => setSelected(event.target.checked ? [...selected, name] : selected.filter(item => item !== name))} />{name}</label>
        )}</div>
        {!repo && selected.includes('gitea-api') &&
          <small>選擇 Gitea repository 後，新案件即可授權助手自動執行唯讀查詢。</small>}
      </fieldset>
      {saveFailed && status && <p role="alert">{status}</p>}
      <div className="program-actions"><button type="button" disabled={busy} onClick={close}>取消</button>
        <button className="primary" disabled={busy}>儲存</button></div>
    </form>
  </dialog>;
}
