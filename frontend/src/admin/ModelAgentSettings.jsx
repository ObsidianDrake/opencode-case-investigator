import { useEffect, useState } from 'react';
import api from '../api';
import InvestigationAgent from './InvestigationAgent';
import SiteSelect from './SiteSelect';

export default function ModelAgentSettings({ sites }) {
  const [site, setSite] = useState(sites[0]);
  return <>
    <div className="model-site-toolbar"><SiteSelect sites={sites} site={site} onChange={setSite} /></div>
    <ModelForm key={site} site={site} />
    <InvestigationAgent key={'agent/' + site} site={site} />
  </>;
}

function ModelForm({ site }) {
  const [model, setModel] = useState(null);
  const [models, setModels] = useState([]);
  const [choice, setChoice] = useState('');
  const [status, setStatus] = useState('');
  const [busy, setBusy] = useState(true);
  const [revision, setRevision] = useState(0);
  const query = '?' + new URLSearchParams({ site });

  useEffect(() => {
    const controller = new AbortController();
    const options = { signal: controller.signal, cache: 'no-store' };
    async function load() {
      setBusy(true);
      setStatus('正在讀取 OpenCode 模型清單…');
      setModels([]);
      setChoice('');
      try {
        const saved = await api('admin/model' + query, options);
        setModel(saved.model);
        const list = await api('admin/models' + query, options);
        setModels(list);
        setChoice(list.some(item => item.id === saved.model) ? saved.model : '');
        setStatus(list.length ? '' : '此主機的 OpenCode 目前未列出模型。');
      } catch (error) {
        if (!controller.signal.aborted) setStatus(error.message);
      } finally {
        if (!controller.signal.aborted) setBusy(false);
      }
    }
    void load();
    return () => controller.abort();
  }, [query, revision]);

  async function saveModel(event) {
    event.preventDefault();
    if (!choice || busy) return;
    setBusy(true);
    setStatus('');
    try {
      const result = await api('admin/model' + query, {
        method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ model: choice })
      });
      setModel(result.model);
      setStatus('已儲存模型設定');
    } catch (error) {
      setStatus(error.message);
    } finally {
      setBusy(false);
    }
  }

  return <form id="model-form" onSubmit={saveModel}>
    <p>目前模型：<strong>{model === null ? '…' : model || '由 OpenCode 選擇'}</strong></p>
    <label>可用模型<select name="model" value={choice}
      onChange={event => setChoice(event.target.value)} required disabled={busy || !models.length}>
      <option value="" disabled>請選擇模型</option>
      {models.map(item => <option key={item.id} value={item.id}>
        {item.id}{item.image_input ? '（支援圖片）' : ''}
      </option>)}
    </select></label>
    {status && <p role="status">{status}</p>}
    <button type="button" disabled={busy} onClick={() => setRevision(n => n + 1)}>重新取得清單</button>
    <p>儲存後，此主機的案件從下一次提問起使用此模型。</p>
    <button type="submit" className="settings-action" disabled={busy || !choice}>
      <svg aria-hidden="true" width="16" height="16" viewBox="0 0 16 16" fill="none">
        <path d="M2 2h9l3 3v9H2zM5 2v4h5V2M5 14V9h6v5" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" />
      </svg>
      儲存模型
    </button>
  </form>;
}
