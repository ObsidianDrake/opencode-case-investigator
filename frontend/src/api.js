export default async function api(path, options = {}) {
  const response = await fetch('api/' + path, {
    ...options, headers: { 'X-Case-Request': '1', ...options.headers }
  });
  if (!response.ok) {
    if (response.status === 401) {
      const home = new URL('./', document.baseURI);
      if (window.location.pathname !== home.pathname) window.location.replace(home.href);
      else window.dispatchEvent(new Event('case-login-expired'));
    }
    if (response.status === 413 && options.body instanceof FormData) {
      throw Object.assign(new Error('文字與附件總大小超過上傳限制，請縮小圖片或分次傳送。'), { status: 413 });
    }
    const details = await response.json().catch(() => ({}));
    const error = new Error(response.status === 401
      ? (path === 'me' ? '' : '登入已逾時，請重新登入 Gitea。')
      : details.error || '服務無法回應。');
    error.status = response.status;
    error.code = details.code;
    throw error;
  }
  return response.status === 204 ? null : response.json();
}
