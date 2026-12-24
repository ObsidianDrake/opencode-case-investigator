import { useEffect, useState } from 'react';
import { RefreshButton } from './HostTabs';
import api from '../api';
import InvestigationAgent from './InvestigationAgent';
import GlideSelect from '../shared/glide-select/GlideSelect';
import './model-agent.css';

export default function ModelAgentSettings({ sites }) {
  const [saving, setSaving] = useState(false);
  const [revision, setRevision] = useState(0);
  const [loading, setLoading] = useState(true);
  const [saved, setSaved] = useState(null);
  const [models, setModels] = useState([]);
  const [draft, setDraft] = useState(null);
  const [status, setStatus] = useState('');
  const choices = draft?.models ?? [];
  const available = models.filter(item => !choices.some(choice => choice.id === item.id));
  const missing = choices.some(choice => !models.some(item => item.id === choice.id));
  const disabled = saving || loading;
  const changed = JSON.stringify(saved) !== JSON.stringify(draft);

  function edit(options, preferred = draft.model) {
    const model = options.some(item => item.id === preferred) ? preferred : options[0]?.id || '';
    setDraft({ model, models: options });
    setStatus('');
  }

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    const options = { signal, cache: 'no-store' };
    setLoading(true);
    setStatus('');
    Promise.all([api('models', options), api('admin/models', options)])
      .then(([settings, list]) => {
        if (signal.aborted) return;
        const config = { model: settings.model, models: settings.models.map(({ id, description }) => ({ id, description })) };
        setSaved(config);
        setDraft(config);
        setModels(list);
        if (!list.length) setStatus('OpenCode 目前未列出模型。');
      })
      .catch(error => { if (!signal.aborted) setStatus(error.message); })
      .finally(() => { if (!signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [revision]);

  async function saveModel(event) {
    event.preventDefault();
    if (!draft?.model || !changed || disabled || missing) return;
    setSaving(true);
    setStatus('');
    try {
      await api('admin/model', {
        method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(draft)
      });
      setSaved(draft);
      setStatus('已儲存模型設定');
    } catch (error) {
      setStatus(error.message);
    } finally {
      setSaving(false);
    }
  }

  return <div className="model-columns">
    <form id="model-form" onSubmit={saveModel}>
      <div className="model-heading-row">
        <h2>共用模型設定</h2>
        <RefreshButton label="模型清單" loading={loading} disabled={saving} onClick={() => setRevision(n => n + 1)} />
      </div>
      <p>所有執行主機共用模型清單、功能強度與預設模型。已建立的案件會沿用原先選定的模型。</p>
      <label htmlFor="model-choice">加入模型</label>
      <GlideSelect triggerId="model-choice" className="model-choice" ariaLabel="加入模型"
        placeholder={loading ? '讀取中…' : available.length ? '從 OpenCode 清單加入' : '沒有其他可加入的模型'}
        size="lg" value="" disabled={!available.length || disabled}
        options={available.map(item => ({ value: item.id, label: item.id, tag: item.image_input ? '支援圖片' : '' }))}
        surfaceColor="#302a37" highlightColor="#514159" accentColor="var(--mint)"
        onChange={id => edit([...choices, { id, description: '' }])} />
      <div className="model-options">
        {choices.map(item => {
          const entry = models.find(model => model.id === item.id);
          return <div className="model-option" key={item.id}>
            <strong>{item.id}</strong>
            <div className="model-option-tools">
              <label><input type="radio" name="default-model" checked={draft.model === item.id}
                aria-label={'預設模型 ' + item.id} disabled={disabled} onChange={() => edit(choices, item.id)} />預設</label>
              {entry?.image_input && <span>支援圖片</span>}
              {!entry && <span role="alert">已不在清單中，請移除</span>}
              <button type="button" aria-label={'移除 ' + item.id} disabled={disabled}
                onClick={() => edit(choices.filter(choice => choice.id !== item.id))}>移除</button>
            </div>
            <label>功能強度
              <textarea rows={2} maxLength={200} disabled={disabled} value={item.description}
                aria-label={item.id + ' 功能強度'} placeholder="簡述模型擅長的任務與適用情境（限 200 字）"
                onChange={event => edit(choices.map(choice => choice.id === item.id
                  ? { ...choice, description: event.target.value } : choice))} />
            </label>
          </div>;
        })}
      </div>
      <button type="submit" className="settings-action" disabled={disabled || !choices.length || missing || !changed}>儲存模型</button>
      {status && <p role="status">{status}</p>}
    </form>
    <InvestigationAgent sites={sites} />
  </div>;
}
