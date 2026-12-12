import Markdown from '../shared/Markdown';

export default function InvestigationAgent({ prompt, error }) {
  return <section className="agent-settings">
    <h2>查案指令 <code>investigate-web</code></h2>
    <p>顯示此主機在預設工作目錄載入的指令。個別案件使用該案的執行目錄。</p>
    <div className="agent-document">
      {error && <p role="status">{error}</p>}
      {prompt ? <Markdown text={prompt} /> : !error && <p role="status">正在讀取查案指令…</p>}
    </div>
  </section>;
}
