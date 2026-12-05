export function caseTitle(c) { return c.custom_title || c.program; }
export function caseSubtitle(c) { return c.custom_subtitle || c.session_title || ''; }
