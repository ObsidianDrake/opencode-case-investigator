import { useId, useState } from 'react';
import { SelectionIndicator, Tab, TabList, TabPanel, Tabs } from 'react-aria-components';
import './host-tabs.css';

export default function HostTabs({ sites, lockSelection = false, children }) {
  const [site, setSite] = useState(sites[0]);
  const labelId = useId();
  return <Tabs className="host-dashboard" selectedKey={site} onSelectionChange={setSite}>
    <div className="host-bar">
      <span className="host-label" id={labelId}>程式執行位置</span>
      <TabList className="host-tabs" aria-labelledby={labelId}>
        {sites.map(host => <Tab className="host-tab" key={host} id={host} isDisabled={lockSelection && site !== host}>
          {host}<SelectionIndicator className="host-tab-indicator" />
        </Tab>)}
      </TabList>
    </div>
    {sites.map(host => <TabPanel key={host} id={host}>{children(host)}</TabPanel>)}
  </Tabs>;
}

export function HostRefresh({ site, loading, disabled, onClick }) {
  return <button type="button" className="host-refresh" aria-label={'重新讀取 ' + site} disabled={loading || disabled} onClick={onClick}>
    <svg data-loading={loading} aria-hidden="true" viewBox="0 0 24 24">
      <path d="M20 7v5h-5M20 12a8 8 0 1 0-2.3 5.7" />
    </svg>重新讀取
  </button>;
}
