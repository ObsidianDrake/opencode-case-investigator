import { useEffect, useState } from 'react';
import GlideSelect from './glide-select/GlideSelect';
import Markdown from '../shared/Markdown';

export default function SkillBrowser({ sites, api }) {
  const [site, setSite] = useState(sites[0]);
  const [skills, setSkills] = useState(null);
  const [selected, setSelected] = useState('');
  const [error, setError] = useState('');
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    api('admin/skill-previews?' + new URLSearchParams({ site }), {
      signal: controller.signal, cache: 'no-store'
    }).then(items => {
      if (!controller.signal.aborted) setSkills(items);
    }).catch(err => {
      if (!controller.signal.aborted) setError(err.message);
    });
    return () => controller.abort();
  }, [site, revision, api]);

  function reload(nextSite) {
    setError('');
    setSkills(null);
    setSite(nextSite);
    setRevision(n => n + 1);
  }
  const active = skills?.find(item => item.name === selected) || skills?.[0];
  return <section className="skill-browser">
    <div className="skill-toolbar">
      <h2>已載入的 Skills</h2>
      <div className="skill-host"><span>執行主機</span>
        {sites.length > 1 ? <GlideSelect options={sites} value={site} onChange={reload} ariaLabel="執行主機"
          align="right" menuWidth={230} surfaceColor="#342b3c" highlightColor="#564260" accentColor="#dcc3ed" />
          : <strong className="skill-host-name">{site}</strong>}
      </div>
      <button type="button" onClick={() => reload(site)}>重新讀取</button>
    </div>
    {active ? <div className="skill-layout">
      <nav className="skill-list" aria-label="已載入的 Skills">
        {skills.map(item => <button type="button" key={item.name} aria-current={active.name === item.name}
          onClick={() => setSelected(item.name)}>{item.name}</button>)}
      </nav>
      <section className="skill-document" key={site + '/' + active.name} aria-label={active.name + ' 的內容'}>
        <h3>{active.name}</h3>
        {active.description && <p>{active.description}</p>}
        {active.location && <div className="skill-path">{active.location}</div>}
        {active.content?.trim() ? <Markdown text={active.content} /> : <p role="status">OpenCode 未提供這個 Skill 的正文。</p>}
      </section>
    </div> : <p className="skill-status" data-pending={!skills && !error ? true : undefined} role="status">{error || (skills ? '此主機尚未載入任何 Skill。' : '正在讀取 Skills…')}</p>}
  </section>;
}
