export const historyLabel = model => model || '未記錄模型';
export const shortModel = model => model?.split('/').pop() || 'OpenCode 預設';
export const caseUrl = row => './?case=' + encodeURIComponent(row.sid);
export const tones = ['#b296ff', '#57e1cd', '#8cbeff', '#efc283', '#ee92c5'];

export function flowGroups(live, site) {
  const active = live.active.filter(r => !site || r.site === site);
  const hosts = live.sites.map((host, i) => ({
    ...host, tone: tones[i % tones.length], cases: active.filter(r => r.site === host.name)
  }));
  const configured = hosts.filter(h => !site || h.name === site);
  const names = new Set((active.length ? active : configured).map(r => r.model));
  const models = Array.from(names, name => {
    const cases = active.filter(r => r.model === name);
    const rate = cases.some(r => r.rate == null) ? null : cases.reduce((sum,r) => sum + r.rate, 0);
    return {name, cases, rate};
  });
  return {active, hosts, models, filtered: !active.length && !!live.active.length};
}

// Model identity includes the provider and the complete model path. The
// historical filter is independent of live routing and never changes a case.
export function historyScope(rows, site, wanted, live) {
  const scoped = site ? rows.filter(r => r.site === site) : rows;
  const names = [...new Set(scoped.map(r => r.model))];
  const preferred = [...live.active, ...live.sites.map(h => ({site:h.name, model:h.model}))]
    .find(r => (!site || r.site === site) && r.model && names.includes(r.model));
  const model = names.includes(wanted) ? wanted : preferred?.model || names.find(Boolean) || '';
  return {model, names, rows:scoped.filter(r => r.model === model)};
}

export function calendarDays(start, rows) {
  const first = Date.parse(start + 'T00:00:00Z');
  const days = Array.from({ length:365 }, (_,i) => ({
    day:new Date(first+i*86400000).toISOString().slice(0,10), cases:0, tokens:0, known:false
  }));
  for (const row of rows) {
    const d = days[(Date.parse(row.day + 'T00:00:00Z') - first) / 86400000];
    if (d) {
      d.cases += row.cases;
      d.tokens += row.tokens ?? 0;
      d.known ||= row.tokens != null;
    }
  }
  return days;
}
