import { useEffect, useId, useState } from 'react';
import { motion, useReducedMotion } from 'motion/react';
import Markdown from '../shared/Markdown';
import HostTabs, { RefreshButton } from './HostTabs';

export default function SkillBrowser({ sites, api }) {
  return <HostTabs sites={sites}>{site => <HostSkills site={site} api={api} />}</HostTabs>;
}

function HostSkills({ site, api }) {
  const [skills, setSkills] = useState(null);
  const [selected, setSelected] = useState('');
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    setLoading(true);
    setError('');
    api('admin/skill-previews?' + new URLSearchParams({ site }), { signal, cache: 'no-store' })
      .then(items => {
        if (signal.aborted) return;
        setSkills(items);
        setSelected(name => items.some(item => item.name === name) ? name : items[0]?.name || '');
      })
      .catch(err => { if (!signal.aborted) setError(err.message); })
      .finally(() => { if (!signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [site, revision, api]);

  const active = skills?.find(item => item.name === selected);
  return <>
    <RefreshButton label={site} loading={loading} onClick={() => setRevision(n => n + 1)} />
    <div className="skill-layout">
      <section className="skill-card">
        <div className="skill-list-heading"><h2>已載入的 Skills</h2>
          {skills && <span>{skills.length} 項</span>}
        </div>
        {error && <p className="skill-status" role="alert">{error}</p>}
        {skills?.length > 0 ? <SkillList skills={skills} selected={selected} onSelect={setSelected} />
          : !error && <p className="skill-status" role="status" data-pending={!skills || undefined}>
          {skills ? '此主機尚未載入任何 Skill。' : '正在讀取 Skills…'}
        </p>}
      </section>
      <section className="skill-card skill-preview" aria-label="Skill 文件">
        <h2>{active?.name || 'Skill 文件'}</h2>
        {active && <div className="skill-document" key={active.name}>
          {active.description && <p>{active.description}</p>}
          {active.location && <div className="skill-path">{active.location}</div>}
          {active.content?.trim() ? <Markdown text={active.content} /> : <p role="status">OpenCode 未提供這個 Skill 的正文。</p>}
        </div>}
      </section>
    </div>
  </>;
}

function SkillList({ skills, selected, onSelect }) {
  const [preview, setPreview] = useState(null);
  const highlightId = useId();
  const reduced = useReducedMotion();
  const highlighted = skills.some(item => item.name === preview) ? preview : selected;

  return <motion.nav layoutScroll className="skill-list" aria-label="已載入的 Skills"
    onPointerLeave={() => setPreview(null)} onBlur={() => setPreview(null)}>
    {skills.map(({ name }) => <button type="button" key={name} aria-current={selected === name}
      onPointerEnter={() => setPreview(name)} onFocus={() => setPreview(name)} onClick={() => onSelect(name)}>
      {highlighted === name && <motion.span className="skill-list-highlight" aria-hidden="true"
        layoutId={highlightId} transition={{ duration: reduced ? 0 : 0.22, ease: [0.23, 1, 0.32, 1] }} />}
      <span className="skill-list-name">{name}</span>
      <svg className="skill-list-check" aria-hidden="true" viewBox="0 0 16 16">
        <path d="m3 8 3 3 7-7" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
      </svg>
    </button>)}
  </motion.nav>;
}
