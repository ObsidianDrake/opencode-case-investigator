import GlideSelect from '../shared/glide-select/GlideSelect';

const labels = { resolved: '已解決', partial: '部分有幫助', unresolved: '未解決' };
const marks = { resolved: 'm5 12 4 4 10-10', partial: 'M6 12h12', unresolved: 'm7 7 10 10M17 7 7 17' };

function FeedbackIcon({ outcome }) {
  return <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor"
    strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    {outcome ? <><circle cx="12" cy="12" r="10" /><path d={marks[outcome]} /></>
      : <path d="M5 4h14a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H9l-5 4v-4a2 2 0 0 1-1-2V6a2 2 0 0 1 2-2ZM8 9h8M8 13h5" />}
  </svg>;
}

export const feedbackOptions = Object.entries(labels).map(([value, label]) => ({
  value, label, icon: <FeedbackIcon outcome={value} />, reselectTitle: '再次點選以取消回饋'
}));

const filterOptions = [
  ...feedbackOptions,
  { value: 'unrated', label: '尚未回饋', icon: <FeedbackIcon /> }
].map(option => ({ ...option, reselectTitle: '再次點選以清除篩選' }));

export function CaseFeedbackFilter({ value, onChange }) {
  const clear = () => onChange('');
  return <div className="feedback-filter" data-active={Boolean(value)}>
    <GlideSelect ariaLabel="依案件回饋篩選" align="right" menuWidth={172} radius={12}
      triggerIcon={<svg width="16" height="13" viewBox="0 0 16 13" aria-hidden="true"
        fill="none" stroke="currentColor" strokeWidth="1.35" strokeLinecap="round">
        <path d="M1.5 2.5h13M4 6.5h8M6 10.5h4" />
      </svg>}
      surfaceColor="var(--sheet)" textColor="var(--ink)" highlightColor="var(--hover)" accentColor="var(--brick)"
      placeholder="" options={filterOptions} value={value} onChange={onChange} onReselect={clear} />
    {value && <button type="button" className="clear-feedback-filter" onClick={clear}
      aria-label="清除回饋篩選" title="清除回饋篩選">×</button>}
  </div>;
}

export default function CaseFeedback({ compact, value, busy, saving, onSave }) {
  if (!onSave) return <div className="feedback-result" role="status">
    <span className="feedback-label">案件回饋</span>
    <span className="feedback-value" data-rated={Boolean(value)}>
      <FeedbackIcon outcome={value} />{labels[value] || '尚未回饋'}
    </span>
  </div>;

  function choose(outcome) {
    if (!saving) onSave(value === outcome ? null : outcome);
  }

  if (compact) return <div className="compact-feedback" data-rated={Boolean(value)} aria-busy={saving}>
    <GlideSelect options={feedbackOptions} value={value || ''} ariaLabel="案件回饋"
      placeholder={<><FeedbackIcon />案件回饋</>} align="right" menuWidth={168} radius={12}
      surfaceColor="var(--sheet)" textColor="var(--ink)" highlightColor="var(--hover)" accentColor="var(--brick)"
      disabled={busy} onChange={choose} onReselect={() => choose(value)} />
  </div>;

  return <div className="case-feedback" role="group" aria-label="案件回饋" aria-busy={saving}>
    <span className="feedback-label">案件回饋</span>
    {feedbackOptions.map(option =>
      <button key={option.value} type="button" aria-pressed={value === option.value} disabled={busy}
        aria-disabled={saving || undefined} title={value === option.value ? option.reselectTitle : undefined}
        onClick={() => choose(option.value)}>{option.icon}{option.label}</button>)}
  </div>;
}
