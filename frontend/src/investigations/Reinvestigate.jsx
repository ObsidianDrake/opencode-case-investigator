import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import api from '../api';
import ImageGallery from '../shared/ImageGallery';
import ModelPicker, { useModelChoices } from './ModelPicker';
import './reinvestigate.css';

export default function Reinvestigate({ item, busy, close, createCase }) {
  const dialog = useRef(null);
  const [source, setSource] = useState(null);
  const [error, setError] = useState('');
  const [selected, setSelected] = useState(null);
  const [choices, reload] = useModelChoices(source?.site, true);
  const alternatives = choices?.models?.filter(option => option.id !== source?.model);
  const valid = alternatives?.some(option => option.id === selected);

  // Preselect a sole alternative once. A refresh must not silently change it.
  useEffect(() => {
    if (selected === null && alternatives) {
      setSelected(alternatives.length === 1 ? alternatives[0].id : '');
    }
  }, [alternatives, selected]);

  useLayoutEffect(() => {
    const node = dialog.current;
    node.showModal();
    return () => node.close();
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    api('cases/' + item.id + '/reinvestigate', { signal: controller.signal, cache: 'no-store' })
      .then(data => { if (!controller.signal.aborted) setSource(data); })
      .catch(reason => { if (!controller.signal.aborted) setError(reason.message); });
    return () => controller.abort();
  }, [item.id]);

  function submit(event) {
    event.preventDefault();
    if (busy || !valid) return;
    setError('');
    createCase(new URLSearchParams({ model: selected }), item.id, message => {
      setError(message);
      reload();
    });
  }

  return <dialog className="reinvestigate" ref={dialog} aria-labelledby="reinvestigate-title"
    onCancel={event => {
      event.preventDefault();
      if (!busy && !dialog.current.querySelector('.case-viewer')) close();
    }}>
    <form onSubmit={submit}>
      <div className="reinvestigate-heading">
        <h2 id="reinvestigate-title">使用其他模型重新調查</h2>
        <button type="button" disabled={busy} aria-label="關閉" onClick={close}>×</button>
      </div>
      <p>新案件只帶入首次提問與附件，並重新讀取執行目錄。原案對話會完整保留。</p>
      {!source && !error && <p role="status">正在讀取原案…</p>}
      {source && <>
        <section className="original-case" aria-label="原案資料">
          <div className="original-heading">
            <span>原案 #{item.id}</span>
            <strong>{source.program}</strong>
            <code>{source.model || '原模型未記錄'}</code>
          </div>
          <div className="original-location"><b>{source.site}</b><code>{source.folder}</code></div>
          <div className="original-question">
            <strong>首次提問</strong>
            {source.text && <p>{source.text}</p>}
            {source.images.length > 0 && <div className="original-images">
              <ImageGallery images={source.images} renderItem={(thumbnail, index) =>
                <div key={index}>{thumbnail}</div>} />
              <span>共 {source.images.length} 張圖片</span>
            </div>}
          </div>
        </section>
        {!source.model && <p>找不到原案的模型紀錄，選擇前請先確認要使用的模型。</p>}
        {alternatives?.length === 0
          ? <p role="status">此主機目前沒有其他可用模型，請聯絡管理員開放更多模型。</p>
          : <ModelPicker legend="新案件的模型" disabled={busy} selected={selected}
              data={choices && { ...choices, models: alternatives, initialChoice: '' }}
              retry={reload} onSelect={id => { setSelected(id); setError(''); }} />}
      </>}
      {error && <p role="alert">{error}</p>}
      <div className="reinvestigate-actions">
        <button type="button" onClick={close} disabled={busy}>取消</button>
        <button type="submit" className="primary" disabled={busy || !valid}>
          {busy ? '正在建立新案件…' : '建立新案件並調查 ↗'}
        </button>
      </div>
    </form>
  </dialog>;
}
