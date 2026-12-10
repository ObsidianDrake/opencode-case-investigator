import GlideSelect from './glide-select/GlideSelect';

export default function SiteSelect({ sites, site, onChange }) {
  return <div className="skill-host"><span>執行主機</span>
    {sites.length > 1 ? <GlideSelect options={sites} value={site} onChange={onChange} ariaLabel="執行主機"
      align="right" menuWidth={230} surfaceColor="#342b3c" highlightColor="#564260" accentColor="#dcc3ed" />
      : <strong className="skill-host-name">{site}</strong>}
  </div>;
}
