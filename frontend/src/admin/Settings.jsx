import { useState } from 'react';
import api from '../api';
import Hero from '../shared/Hero';
import InvestigationAgent from './InvestigationAgent';
import ProgramIndex from './ProgramIndex';
import SkillBrowser from './SkillBrowser';

const searchRepos = (q, page) => api('admin/repositories?' + new URLSearchParams({ q, page }));
const loadSkills = () => api('admin/skills');

export default function Settings({ view, setView, sites, programs, changeProgram,
  openPrograms, act, busy, status, setStatus }) {
  const [model, setModel] = useState('');
  const [models, setModels] = useState([]);
  const [choice, setChoice] = useState('');
  const [catalogStatus, setCatalogStatus] = useState('');

  function openModelSettings() {
    return act(async () => {
      const saved = (await api('admin/model')).model;
      setModel(saved);
      setChoice('');
      setModels([]);
      setCatalogStatus('正在讀取 OpenCode 模型清單…');
      setView('model');
      try {
        const list = await api('admin/models');
        setModels(list);
        setChoice(list.some(item => item.id === saved) ? saved : '');
        setCatalogStatus(list.length ? '' : 'OpenCode 目前未列出模型。');
      } catch (error) {
        if (error.status === 401 || error.status === 403) throw error;
        setCatalogStatus('無法取得 OpenCode 模型清單。' + error.message);
      }
    });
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

  return <section id="admin">
    <Hero label="管理員" title="設定" />
    <div className="settings-sections" role="group" aria-label="設定分類">
      <button type="button" aria-pressed={view === 'admin'} disabled={busy} onClick={openPrograms}>管理程式索引</button>
      <button type="button" aria-pressed={view === 'model'} disabled={busy} onClick={openModelSettings}>模型與 Agent</button>
      <button type="button" aria-pressed={view === 'skills'} disabled={busy} onClick={() => setView('skills')}>Skills</button>
      <button type="button" disabled={busy} onClick={() => location.assign('monitor')}>系統監測</button>
    </div>
    {view === 'admin' && <ProgramIndex status={status} searchRepos={searchRepos} loadSkills={loadSkills} programs={programs} busy={busy}
      save={(name, values) => changeProgram(name, { method: name ? 'PUT' : 'POST',
        headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(values) })}
      remove={name => changeProgram(name, { method: 'DELETE' })} />}
    {view === 'skills' && <SkillBrowser sites={sites} api={api} />}
    {view === 'model' && <>
    <form id="model-form" onSubmit={saveModel}>
      <p>目前模型：<strong>{model || '由 OpenCode 選擇'}</strong></p>
      <label>可用模型<select name="model" value={choice}
        onChange={event => setChoice(event.target.value)} required disabled={busy || !models.length}>
        <option value="" disabled>請選擇模型</option>
        {models.map(item => <option key={item.id} value={item.id}>
          {item.id}{item.image_input ? '（支援圖片）' : ''}
        </option>)}
      </select></label>
      {catalogStatus && <p role="status">{catalogStatus}</p>}
      <button type="button" disabled={busy} onClick={openModelSettings}>重新取得清單</button>
      <p>儲存後，所有案件從下一次提問起使用此模型。</p>
      <button className="primary" disabled={busy || !choice}>儲存模型</button>
    </form>
    <InvestigationAgent sites={sites} />
    </>}
  </section>;
}
