import CircuitField from './CircuitField';
import StarBorder from './star-border/StarBorder';

import DecryptedText from './DecryptedText';

export default function Login() {
  return <section id="login" aria-labelledby="login-title">
    <CircuitField />
    <div className="login-copy">
      <h1 id="login-title">
        <DecryptedText text="DRC查案Agent" animateOn="inViewHover" sequential speed={84} />
      </h1>
      <p className="login-intro">
        <DecryptedText text="描述異常或貼上截圖，一起找出程式出錯的原因。" animateOn="inViewHover"
          sequential speed={58} initialDelay={588} />
      </p>
      <StarBorder as="a" className="login-button" href={'auth/login' + location.search}
        color="#c8ffeb" trailColor="#61dcba" borderColor="#548f7d" backgroundColor="#152c25"
        textColor="#e9fff6" radius={8} thickness={1.5}>
        使用 Gitea 登入<span aria-hidden="true">→</span>
      </StarBorder>
    </div>
  </section>;
}
