import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react';

export default function IntakeThemePicker({ themes, value, onChange }) {
  const keys = Object.keys(themes);
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(value);
  const root = useRef(null);
  const trigger = useRef(null);
  const list = useRef(null);
  const id = useId();

  function show() {
    setActive(value);
    setOpen(true);
  }

  function close() {
    trigger.current.focus();
    setOpen(false);
  }

  function choose(theme) {
    onChange(theme);
    close();
  }

  useLayoutEffect(() => {
    if (open) list.current.focus({ preventScroll: true });
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const dismiss = event => {
      if (!root.current.contains(event.target)) setOpen(false);
    };
    document.addEventListener('pointerdown', dismiss);
    return () => document.removeEventListener('pointerdown', dismiss);
  }, [open]);

  function navigate(event) {
    const index = keys.indexOf(active);
    switch (event.key) {
      case 'ArrowDown': setActive(keys[(index + 1) % keys.length]); break;
      case 'ArrowUp': setActive(keys[(index + keys.length - 1) % keys.length]); break;
      case 'Home': setActive(keys[0]); break;
      case 'End': setActive(keys[keys.length - 1]); break;
      case 'Escape': close(); break;
      case 'Enter':
      case ' ': choose(active); break;
      default: return;
    }
    event.preventDefault();
  }

  return <div className="intake-theme-picker" ref={root} onBlur={event => {
    if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false);
  }}>
    <button className="theme-trigger" ref={trigger} type="button" aria-haspopup="listbox"
      aria-expanded={open} aria-controls={open ? id : undefined} aria-label={'切換配色，目前為' + themes[value]}
      onClick={() => open ? close() : show()} onKeyDown={event => {
        if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
          event.preventDefault();
          show();
        }
      }}>
      <span className="theme-swatch" data-swatch={value} aria-hidden="true" />{themes[value]}
      <span className="theme-chevron" aria-hidden="true" />
    </button>
    {open && <div className="theme-list" id={id} ref={list} role="listbox" tabIndex={-1}
      aria-label="調查頁面配色" aria-activedescendant={id + active} onKeyDown={navigate}
      style={{ '--active-row': keys.indexOf(active) }}>
      {keys.map((key, index) => <div key={key} id={id + key} role="option"
        aria-selected={key === value} className="theme-option" style={{ '--row': index }}
        onMouseDown={event => event.preventDefault()} onPointerMove={() => setActive(key)} onClick={() => choose(key)}>
        <span className="theme-swatch" data-swatch={key} aria-hidden="true" />
        {themes[key]}{key === value && <span className="theme-check" aria-hidden="true">✓</span>}
      </div>)}
    </div>}
  </div>;
}
