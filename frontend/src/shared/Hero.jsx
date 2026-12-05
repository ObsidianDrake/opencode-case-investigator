export default function Hero({ label, title, children }) {
  return <div className="hero">
    <span className="section-label">{label}</span><h1>{title}</h1>{children}
  </div>;
}
