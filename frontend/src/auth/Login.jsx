export default function Login() {
  return <section id="login" aria-labelledby="login-title"><div className="login-stage">
    <div className="login-copy">
      <p className="login-label"><span aria-hidden="true" />AI 查案助手</p>
      <h1 id="login-title">城堡還在走，<br /><em>哪裡鬆了？</em></h1>
      <p className="login-intro">程式跑起來怪怪的？描述你看到的現象，或貼上截圖。查案助手會陪你循著線索，一步步找出原因。</p>
      <a className="login-button" href={'auth/login' + location.search}>使用 Gitea 登入<span aria-hidden="true">→</span></a>
    </div>
    <div className="login-art" role="img" aria-label="拼著鐵板與老屋的移動城堡正邁步穿過草地，路旁站著一個小稻草人。" />
  </div></section>;
}
