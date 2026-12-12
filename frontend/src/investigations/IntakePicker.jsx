import { useLayoutEffect, useMemo, useRef, useState } from 'react';
import './intake-picker.css';

export default function IntakePicker({ name, label, placeholder, names, value, onChange, disabled, error }) {
  const id = 'intake-' + name;
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState(false);
  const [active, setActive] = useState(-1);
  const input = useRef(null);
  const list = useRef(null);
  const scrollToActive = useRef(false);
  const matches = useMemo(() => {
    if (!editing && names.includes(value)) return names;
    const query = value.trim().toLowerCase();
    return names.filter(name => name.toLowerCase().includes(query));
  }, [names, value, editing]);

  useLayoutEffect(() => {
    if (open && scrollToActive.current) list.current?.children[active]?.scrollIntoView({ block: 'nearest' });
    scrollToActive.current = false;
  }, [active, open]);

  function expand() {
    if (open) return;
    scrollToActive.current = true;
    setActive(matches.indexOf(value));
    setOpen(true);
  }

  function close() {
    setOpen(false);
    setEditing(false);
    setActive(-1);
  }

  function choose(name) {
    onChange(name);
    close();
  }

  function keyDown(event) {
    if (event.nativeEvent.isComposing) return;
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      scrollToActive.current = true;
      setOpen(true);
      setActive(event.key === 'ArrowDown' ? Math.min(active + 1, matches.length - 1)
        : active < 0 ? matches.length - 1 : Math.max(active - 1, 0));
    } else if (open && event.key === 'Escape') {
      event.preventDefault();
      close();
    } else if (open && event.key === 'Enter') {
      event.preventDefault();
      const match = matches[active] ?? matches.find(name => name === value) ?? (matches.length === 1 && matches[0]);
      if (match) choose(match);
    }
  }

  return <div className="program-input">
    <label htmlFor={id}>{label} <small>必填</small></label>
    <div className="intake-picker-control">
      <input ref={input} id={id} name={name} role="combobox" aria-autocomplete="list" autoComplete="off"
        aria-expanded={open} aria-controls={id + '-list'}
        aria-activedescendant={open && matches[active] !== undefined ? id + '-option-' + active : undefined}
        aria-invalid={error ? true : undefined} aria-describedby={error ? id + '-error' : undefined}
        placeholder={placeholder} value={value} required disabled={disabled}
        onFocus={expand} onClick={expand} onBlur={close} onKeyDown={keyDown}
        onChange={event => { onChange(event.target.value); setEditing(true); setActive(-1); setOpen(true); }} />
      <button type="button" className="intake-picker-toggle" tabIndex={-1} disabled={disabled}
        aria-label={(open ? '收合' : '展開') + label} aria-controls={id + '-list'} aria-expanded={open}
        onMouseDown={event => event.preventDefault()}
        onClick={() => { input.current.focus(); if (open) close(); else expand(); }}>
        <span aria-hidden="true" className="theme-chevron" />
      </button>
      <div hidden={!open} className="intake-picker-menu">
        <ul id={id + '-list'} role="listbox" aria-label={label} ref={list}
          data-highlight={matches[active] !== undefined || undefined} style={{ '--row': Math.max(active, 0) }}>
          {open && matches.map((option, i) => <li key={option} id={id + '-option-' + i} role="option"
            aria-selected={option === value} onPointerMove={() => setActive(i)}
            onMouseDown={event => event.preventDefault()} onClick={() => choose(option)}>
            <span title={option}>{option}</span>
            {option === value && <span className="intake-picker-check" aria-hidden="true">✓</span>}
          </li>)}
        </ul>
        {matches.length === 0 && <p role="status">沒有符合的選項</p>}
      </div>
    </div>
    {error && <p id={id + '-error'} role="alert">{error}</p>}
  </div>;
}
