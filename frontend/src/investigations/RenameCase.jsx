import { useEffect, useRef } from 'react';
import { caseTitle, caseSubtitle } from './caseTitles';

export default function RenameCase({ item, busy, save, close }) {
  const dialog = useRef(null);
  useEffect(() => { dialog.current.showModal(); }, []);
  return <dialog className="rename-dialog" ref={dialog} onCancel={close} aria-label="重新命名對話">
    <form onSubmit={event => {
      event.preventDefault();
      const values = Object.fromEntries(new FormData(event.currentTarget));
      if (values.custom_title === item.program) values.custom_title = '';
      if (values.custom_subtitle === item.session_title) values.custom_subtitle = '';
      save(item.id, values);
    }}>
      <h2>重新命名對話</h2>
      <label>主標題<input name="custom_title" defaultValue={caseTitle(item)} placeholder={item.program} maxLength={200} autoFocus /></label>
      <label>副標題<input name="custom_subtitle" defaultValue={caseSubtitle(item)} placeholder={item.session_title || '對話名稱'} maxLength={200} /></label>
      <p>留空會使用原本的標題。</p>
      <div><button type="button" onClick={close}>取消</button> <button className="primary" disabled={busy}>儲存</button></div>
    </form>
  </dialog>;
}
