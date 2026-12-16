import { useEffect, useState } from 'react';
import HostTabs, { HostRefresh } from './HostTabs';
import api from '../api';
import InvestigationAgent from './InvestigationAgent';
import GlideSelect from '../shared/glide-select/GlideSelect';
import './model-agent.css';

export default function ModelAgentSettings({ sites }) {
  const [saving, setSaving] = useState(false);
  return <HostTabs sites={sites} lockSelection={saving}>
    {site => <HostSettings site={site} saving={saving} setSaving={setSaving} />}
  </HostTabs>;
}

function HostSettings({ site, saving, setSaving }) {
  const [revision, setRevision] = useState(0);
  const [loading, setLoading] = useState(true);
  const [model, setModel] = useState(null);
  const [models, setModels] = useState([]);
  const [draft, setDraft] = useState(null);
  const [status, setStatus] = useState('');
  const [prompt, setPrompt] = useState('');
  const [agentError, setAgentError] = useState('');
  const query = '?' + new URLSearchParams({ site });
  const choice = draft ?? (models.some(item => item.id === model) ? model : '');

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    const options = { signal, cache: 'no-store' };
    setLoading(true);
    setStatus('');
    setAgentError('');
    const readModels = Promise.all([api('admin/model' + query, options), api('admin/models' + query, options)])
      .then(([saved, list]) => {
        if (signal.aborted) return;
        setModel(saved.model);
        setModels(list);
        setDraft(current => list.some(item => item.id === current) ? current : null);
        if (!list.length) setStatus('此主機的 OpenCode 目前未列出模型。');
      }).catch(error => { if (!signal.aborted) setStatus(error.message); });
    const readAgent = api('admin/investigation-agent' + query, options)
      .then(data => { if (!signal.aborted) setPrompt(data.prompt); })
      .catch(error => { if (!signal.aborted) setAgentError(error.message); });
    Promise.all([readModels, readAgent]).then(() => { if (!signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [query, revision]);

  async function saveModel(event) {
    event.preventDefault();
    if (!choice || choice === model || loading || saving) return;
    setSaving(true);
    setStatus('');
    try {
      const result = await api('admin/model' + query, {
        method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ model: choice })
      });
      setModel(result.model);
      setDraft(null);
      setStatus('已儲存模型設定');
    } catch (error) {
      setStatus(error.message);
    } finally {
      setSaving(false);
    }
  }

  return <>
    <HostRefresh site={site} loading={loading} disabled={saving} onClick={() => setRevision(n => n + 1)} />
    <div className="model-columns">
      <form id="model-form" onSubmit={saveModel}>
        <h2>模型設定</h2>
        <div className="model-current"><span>目前模型</span>
          <strong>{model === null ? (loading ? '讀取中…' : '無法取得') : model || '由 OpenCode 選擇'}</strong>
        </div>
        <label htmlFor="model-choice">可用模型</label>
        <GlideSelect triggerId="model-choice" className="model-choice" ariaLabel="可用模型"
          placeholder="請選擇模型" size="lg" value={choice} disabled={!models.length || saving}
          options={models.map(item => ({ value: item.id, label: item.id, tag: item.image_input ? '支援圖片' : '' }))}
          surfaceColor="#302a37" highlightColor="#514159" accentColor="var(--mint)"
          onChange={id => { setDraft(id); setStatus(''); }} />
        <p>儲存後，此主機的案件從下一次提問起使用此模型。</p>
        <button type="submit" className="settings-action" disabled={loading || saving || !choice || choice === model}>儲存模型</button>
        {status && <p role="status">{status}</p>}
      </form>
      <InvestigationAgent prompt={prompt} error={agentError} />
    </div>
  </>;
}
