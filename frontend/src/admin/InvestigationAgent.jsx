import { useEffect, useState } from 'react';
import api from '../api';
import Markdown from '../shared/Markdown';
import HostTabs, { RefreshButton } from './HostTabs';

export default function InvestigationAgent({ sites }) {
  return <section className="agent-settings">
    <h2>查案指令 <code>investigate-web</code></h2>
    <p>切換主機可預覽該主機的查案指令。實際查案時會從案件的執行目錄載入指令。</p>
    <HostTabs sites={sites}>{site => <AgentPreview site={site} />}</HostTabs>
  </section>;
}

function AgentPreview({ site }) {
  const [revision, setRevision] = useState(0);
  const [prompt, setPrompt] = useState('');
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    setLoading(true);
    setError('');
    api('admin/investigation-agent?' + new URLSearchParams({ site }), { signal, cache: 'no-store' })
      .then(data => { if (!signal.aborted) setPrompt(data.prompt); })
      .catch(reason => { if (!signal.aborted) setError(reason.message); })
      .finally(() => { if (!signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [site, revision]);

  return <>
    <RefreshButton label={site} loading={loading} onClick={() => setRevision(n => n + 1)} />
    <div className="agent-document">
      {error ? <p role="status">{error}</p> : loading ? <p role="status">正在讀取查案指令…</p>
        : <Markdown text={prompt} />}
    </div>
  </>;
}
