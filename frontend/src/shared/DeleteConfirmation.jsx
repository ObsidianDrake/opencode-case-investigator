import { useId, useLayoutEffect, useRef } from 'react';
import './delete-confirmation.css';

export default function DeleteConfirmation({ title, name, description, disabled, onDismiss, onConfirm }) {
  const id = useId();
  const dialog = useRef(null);
  useLayoutEffect(() => {
    const node = dialog.current;
    node.showModal();
    return () => node.close();
  }, []);

  return <dialog ref={dialog} className="delete-dialog" role="alertdialog"
    aria-labelledby={id + "-title"} aria-describedby={id + "-name " + id + "-description"}
    onCancel={event => { event.preventDefault(); onDismiss(); }}
    onClick={event => {
      if (event.target !== event.currentTarget) return;
      const rect = event.currentTarget.getBoundingClientRect();
      if (event.clientX < rect.left || event.clientX > rect.right ||
        event.clientY < rect.top || event.clientY > rect.bottom) onDismiss();
    }}>
    <div className="delete-icon" aria-hidden="true">
      <svg viewBox="0 0 24 24"><path d="M3 6h18M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7m4-7v7" /></svg>
    </div>
    <h2 id={id + "-title"}>{title}</h2>
    <strong className="delete-name" id={id + "-name"}>{name}</strong>
    <p className="delete-description" id={id + "-description"}>{description}</p>
    <div className="delete-actions">
      <button type="button" autoFocus onClick={onDismiss}>取消</button>
      <button type="button" className="delete-confirm" disabled={disabled} onClick={onConfirm}>刪除</button>
    </div>
  </dialog>;
}
