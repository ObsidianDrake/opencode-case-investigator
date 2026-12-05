import { useEffect, useState } from 'react';
import api from '../api';
import Markdown from '../shared/Markdown';

export default function InvestigationAgent({ sites }) {
  const [site, setSite] = useState(sites[0]);
  const [revision, setRevision] = useState(0);
  const [result, setResult] = useState(null);
  useEffect(() => {
    const controller = new AbortController();
    api('admin/investigation-agent?' + new URLSearchParams({ site }), {
      signal: controller.signal, cache: 'no-store'
    }).then(data => {
      if (!controller.signal.aborted) setResult(data);
    }).catch(error => {
      if (!controller.signal.aborted) setResult({ error: error.message });
    });
    return () => controller.abort();
  }, [site, revision]);

  return <section className="agent-settings">
    <h2>investigate-web 查案指令</h2>
    <p>顯示所選主機在預設工作目錄載入的 agent 指令。個別案件使用該案的執行目錄。</p>
    {sites.length > 1 ? <label>執行主機<select value={site} onChange={event => {
      setResult(null); setSite(event.target.value);
    }}>{sites.map(name => <option key={name}>{name}</option>)}</select></label> : <p>執行主機：{site}</p>}
    <button type="button" onClick={() => { setResult(null); setRevision(n => n + 1); }}>重新讀取指令</button>
    {result?.prompt ? <Markdown text={result.prompt} /> : <p role="status">{result?.error || '正在讀取查案指令…'}</p>}
  </section>;
}
