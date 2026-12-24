import ImageGallery from '../shared/ImageGallery';
import { createContext, useContext, useMemo, useRef, useState } from 'react';

import ModelPicker, { useModelChoices } from './ModelPicker';
import IntakePicker from './IntakePicker';
import SquishSwitch from './squish-switch/SquishSwitch';
import JellyRadio from './jelly-radio/JellyRadio';

const programOrder = new Intl.Collator('en', { sensitivity: 'base' });

export function draftKeyFor(userId, scope) {
  return JSON.stringify(['case-draft', location.pathname, userId, scope]);
}

export function readDraft(key) {
  try { return JSON.parse(sessionStorage.getItem(key)); } catch { return null; }
}

const EnterPreference = createContext(null);

export function EnterPreferenceProvider({ userId, children }) {
  const key = 'enter-to-send:' + draftKeyFor(userId, 'intake');
  const [enabled, setEnabled] = useState(() => {
    try { return localStorage.getItem(key) === 'true'; }
    catch { return false; }
  });
  function change(value) {
    setEnabled(value);
    try { localStorage.setItem(key, String(value)); }
    catch { /* Keep the preference for this visit. */ }
  }
  return <EnterPreference.Provider value={[enabled, change]}>{children}</EnterPreference.Provider>;
}

export default function MessageForm({ draftKey, programs, sites = [], busy, onSend, onError, draftRef, beam, hidden, active = true }) {
  const intake = programs !== undefined;
  const [enterToSend, changeEnterPreference] = useContext(EnterPreference);
  const programNames = useMemo(
    () => (programs || []).map(program => program.name).sort(programOrder.compare),
    [programs]
  );
  const [initial] = useState(() => readDraft(draftKey) || {});
  const draft = useRef({ ...initial });
  function saveField(name, value) {
    draft.current[name] = value;
    try {
      if (Object.values(draft.current).some(Boolean)) sessionStorage.setItem(draftKey, JSON.stringify(draft.current));
      else sessionStorage.removeItem(draftKey);
    } catch { onError('瀏覽器無法暫存草稿，請先複製文字備份。'); }
  }
  const [program, setProgram] = useState(initial.program || '');
  const [site, setSite] = useState(initial.site || '');
  const [model, setModel] = useState(initial.model || '');
  const host = sites.length === 1 ? sites[0] : site;
  const [choices, reloadModels] = useModelChoices(host, intake && active);
  const [invalidField, setInvalidField] = useState('');
  const [attachments, setAttachments] = useState([]);
  const files = useMemo(() => attachments.map(item => item.file), [attachments]);
  const nextId = useRef(0);
  const localDraft = useRef(null);
  const textarea = draftRef || localDraft;

  function addImages(files) {
    if (busy || !files.length) return;
    if (files.some(file => !['image/png', 'image/jpeg'].includes(file.type))) {
      onError('請選擇 PNG 或 JPEG 圖片。');
      return;
    }
    const added = files.map(file => ({ id: nextId.current++, file }));
    setAttachments(current => [...current, ...added]);
  }

  function removeImage(id) {
    setAttachments(current => current.filter(item => item.id !== id));
    textarea.current.focus();
  }

  function draftKeyDown(event) {
    if (!enterToSend || event.key !== 'Enter' || event.shiftKey || event.ctrlKey || event.altKey || event.metaKey) return;
    if (event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229) return;
    event.preventDefault();
    if (!busy && !event.repeat) event.currentTarget.form.requestSubmit();
  }

  function preventImplicitSubmit(event) {
    // A single-line input can activate the form's submit button on Enter.
    if (!enterToSend && event.key === 'Enter' && event.target.type === 'text'
      && !event.nativeEvent.isComposing && event.nativeEvent.keyCode !== 229) {
      event.preventDefault();
    }
  }

  async function submit(event) {
    event.preventDefault();
    if (busy) return;
    const form = event.currentTarget;
    const data = new FormData(form);
    if (intake && !programNames.includes(program)) {
      setInvalidField('program');
      form.querySelector('#intake-program').focus();
      return;
    }
    if (intake && sites.length > 1 && !sites.includes(site)) {
      setInvalidField('site');
      form.querySelector('.intake-host [role="radio"][tabindex="0"]').focus();
      return;
    }
    if (intake && (!choices || choices.error)) {
      onError(choices?.error || '請稍候，正在讀取模型。');
      return;
    }
    if (intake && !attachments.length && !textarea.current.value.trim()) {
      onError('請描述遇到的狀況，或附上圖片。');
      textarea.current.focus();
      return;
    }
    for (const { file } of attachments) data.append('image', file, file.name || 'capture.png');
    if (await onSend(data)) {
      draft.current = {};
      sessionStorage.removeItem(draftKey);
      form.reset();
      form.elements.text.value = '';
      if (intake) form.elements.folder.value = '';
      setProgram('');
      setSite('');
      setModel('');
      setInvalidField('');
      setAttachments([]);
    } else if (intake) reloadModels();
  }

  const editor = <>
    <div className="draft">
      <textarea defaultValue={initial.text || ''} readOnly={busy} onInput={e => saveField('text', e.target.value)} ref={textarea} id={intake ? 'description' : undefined} name="text" required={!intake || !attachments.length} maxLength={16000}
        onKeyDown={draftKeyDown}
        aria-label={intake ? undefined : '補充訊息'}
        placeholder={intake ? '描述你看到的現象，或直接貼上截圖…' : '補充訊息，或直接貼上截圖…'}
        onPaste={event => {
          const images = Array.from(event.clipboardData.files).filter(file => file.type.startsWith('image/'));
          if (images.length) { event.preventDefault(); addImages(images); }
        }} />
    </div>
    {attachments.length > 0 && <div className="draft-images" aria-label="待送出的圖片">
      <ImageGallery images={files} renderItem={(thumbnail, index) => {
        const { id, file } = attachments[index];
        return <div className="draft-image" key={id}>
          {thumbnail}
          <span title={file.name}>第 {index + 1} 張</span>
          <button type="button" className="remove-image" disabled={busy}
            aria-label={`移除第 ${index + 1} 張圖片`} onClick={() => removeImage(id)}>×</button>
        </div>;
      }} />
    </div>}
    <div className="tools">
      <label className="attach" title={intake ? undefined : '附上圖片'}>
        <svg aria-hidden="true" viewBox="0 0 24 24">
          <path d="m8.5 13.5 6-6a2.1 2.1 0 0 1 3 3L10 18a4 4 0 0 1-5.7-5.7l8.3-8.3a5.5 5.5 0 0 1 7.8 7.8l-8.1 8.1" />
        </svg>
        <span className="filename">附上圖片</span>
        <input type="file" multiple aria-label="附上圖片" accept="image/png,image/jpeg" disabled={busy} onChange={event => {
          addImages(Array.from(event.target.files));
          event.target.value = '';
        }} />
      </label>
      <SquishSwitch className="enter-preference" label="Enter 送出" checked={enterToSend}
        disabled={busy} onChange={changeEnterPreference} width={36} height={20}
        trackColor="var(--line)" thumbColor="var(--ink)" trackOnColor="var(--brick)" thumbOnColor="var(--on-action)" />
      <span className="draft-send">
        <button type="submit" className="primary" disabled={busy} aria-keyshortcuts={enterToSend ? 'Enter' : undefined}
          aria-describedby={intake ? 'intake-send-hint' : 'reply-send-hint'}>{intake ? '開始調查 ↗' : '送出 ↑'}</button>
        <span role="tooltip" id={intake ? 'intake-send-hint' : 'reply-send-hint'}>{enterToSend ? 'Shift+Enter 換行輸入' : 'Enter 換行輸入'}</span>
      </span>
    </div>
  </>;

  return <form hidden={hidden} id={intake ? 'report' : 'reply'} onSubmit={submit} onKeyDown={intake ? preventImplicitSubmit : undefined}>
    {intake && <>
      <IntakePicker name="program" label="執行的程式" placeholder="輸入程式名稱搜尋"
        names={programNames} value={program} disabled={busy}
        error={invalidField === 'program' && '請從清單選擇已登錄的程式。'}
        onChange={name => { saveField('program', name); setProgram(name); setInvalidField(''); }} />
      {sites.length > 1 && <fieldset className="intake-host" disabled={busy}>
        <legend>程式執行位置 <small>必填</small></legend>
        <input type="hidden" name="site" value={site} />
        <JellyRadio items={sites} value={site} ariaLabel="程式執行位置" required disabled={busy}
          chipColor="var(--sheet)" activeColor="var(--brick)" textColor="var(--ink)" activeTextColor="var(--on-action)"
          invalid={invalidField === 'site'} describedBy={invalidField === 'site' ? 'intake-site-error' : undefined}
          onChange={name => {
            if (name !== site) { saveField('model', ''); setModel(''); }
            saveField('site', name); setSite(name); setInvalidField('');
          }} />
        {invalidField === 'site' && <p id="intake-site-error" role="alert">請選擇程式執行位置。</p>}
      </fieldset>}
      <label>程式執行路徑 <small>必填</small>
        <span className="path-field">
          <svg aria-hidden="true" viewBox="0 0 24 24">
            <path d="M3 7V5.5A1.5 1.5 0 0 1 4.5 4h5l2 2H19a2 2 0 0 1 2 2v2M3 8h17a1 1 0 0 1 1 1.2l-1.3 8.2a2 2 0 0 1-2 1.6H5a2 2 0 0 1-2-2Z" />
          </svg>
          <input name="folder" defaultValue={initial.folder || ''} disabled={busy} onInput={e => saveField('folder', e.target.value)}
            placeholder="/work/project/run_03" title="執行目錄絕對路徑（需可讀取與進入）" spellCheck={false} required />
        </span>
      </label>
      {host && <ModelPicker data={choices} selected={model} retry={reloadModels} disabled={busy}
        onSelect={id => { saveField('model', id); setModel(id); }} />}
      <label htmlFor="description">遇到什麼狀況 <small>文字或圖片擇一</small></label>
    </>}
    <div className="prompt-box">
      {editor}
      {beam && <svg key={beam} className="reply-send-beam" aria-hidden="true">
        <rect pathLength="100" rx="14" />
      </svg>}
    </div>
  </form>;
}
