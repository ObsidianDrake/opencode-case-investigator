import { useEffect, useState } from 'react';
import api from '../api';
import './model-picker.css';

const levels = ['尚無資料', '順暢', '正常', '繁忙', '非常繁忙', '極度繁忙'];

export function useModelChoices(site, active) {
  const [result, setResult] = useState(null);
  const [revision, setRevision] = useState(0);

  useEffect(() => {
    if (!active || !site) {
      setResult(null);
      return;
    }
    let initialChoice;
    const controller = new AbortController();
    const { signal } = controller;
    let timer;
    async function refresh() {
      try {
        // This reads only the shared snapshot. Opening a form never starts a probe.
        const data = await api('models?' + new URLSearchParams({ site }), { signal, cache: 'no-store' });
        // A live default change must not switch the radio under an open draft.
        initialChoice ||= data.model;
        if (!signal.aborted) setResult({ ...data, site, initialChoice });
      } catch (error) {
        if (!signal.aborted) setResult({ site, error: error.message || '無法讀取模型。' });
      } finally {
        if (!signal.aborted) timer = setTimeout(refresh, 30000);
      }
    }
    refresh();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [site, active, revision]);

  return [result?.site === site ? result : null, () => setRevision(n => n + 1)];
}

function estimate(seconds) {
  if (seconds == null) return '暫無估計';
  if (seconds < 0.1) return '小於 0.1 秒';
  return '約 ' + seconds.toFixed(1) + ' 秒';
}

export default function ModelPicker({ data, selected, onSelect, retry, disabled, legend = '查案模型' }) {
  if (data && !data.error && !data.models.length) return null;
  const choice = selected || data?.initialChoice;
  const stale = choice && data?.models && !data.models.some(item => item.id === choice);
  return <fieldset className="model-picker" disabled={disabled}>
    <legend>{legend}</legend>
    {!data && <p role="status">讀取模型中…</p>}
    {data?.error && <p role="alert">{data.error} <button type="button" onClick={retry}>重新讀取</button></p>}
    {stale && <p role="alert">原本選擇的模型已停用，請重新選擇。</p>}
    {data?.models && <>
      <div className="model-cards">
        {data.models.map(({ id, description, level, first_text_seconds: seconds }) => {
          const slash = id.indexOf('/');
          const checked = choice === id;
          return <label key={id} className="model-card" data-checked={checked}>
            <span className="model-heading">
              <input type="radio" name="model" value={id} checked={checked} required onChange={() => onSelect(id)} />
              <strong><span>{id.slice(0, slash + 1)}</span>{id.slice(slash + 1)}</strong>
              {id === data.model && <span className="model-default">預設</span>}
            </span>
            <span className="model-description">{description || '尚未提供功能強度說明'}</span>
            <span className="model-metrics">
              <span>預估反應時間 <b>{estimate(seconds)}</b></span>
              <span className="model-level" data-level={level || 0}>
                <span className="model-bars" aria-hidden="true">
                  {[1, 2, 3, 4, 5].map(n => <i key={n} data-filled={n <= level} />)}
                </span>
                {level ? '第 ' + level + ' 級 · ' : ''}{levels[level || 0]}
              </span>
            </span>
          </label>;
        })}
      </div>
      <p>繁忙程度依首次出現文字的等待時間分為 5 級，分級越高等候越久。每 3 分鐘更新。</p>
    </>}
  </fieldset>;
}
