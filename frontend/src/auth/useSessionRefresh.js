import { useEffect } from 'react';
import api from '../api';

export default function useSessionRefresh(user, caseListVersion, setCases, setUser, setStatus) {
  useEffect(() => {
    if (!user) return;
    let active = true;
    let checking = false;
    function expire() {
      setUser(null);
      setStatus('登入已逾時，請重新登入 Gitea。');
    }
    async function check() {
      if (document.hidden || checking) return;
      checking = true;
      const version = caseListVersion.current;
      try {
        const account = await api('session-status?include=cases', { cache: 'no-store' });
        if (!active) return;
        if (account.id !== user.id) { location.reload(); return; }
        if (version !== caseListVersion.current || !Array.isArray(account.cases)) return;
        setCases(previous => {
          // Preserve optimistic messages and turn state while replacing the server's list.
          const local = new Map(previous.map(item => [item.id, item]));
          return account.cases.map(item => ({ ...local.get(item.id), ...item }));
        });
      } catch {
        // api handles expired sessions. Retry transient network errors on the next check.
      } finally {
        checking = false;
      }
    }
    window.addEventListener('case-login-expired', expire);
    window.addEventListener('focus', check);
    document.addEventListener('visibilitychange', check);
    const timer = setInterval(check, 30000);
    return () => {
      active = false;
      clearInterval(timer);
      window.removeEventListener('case-login-expired', expire);
      window.removeEventListener('focus', check);
      document.removeEventListener('visibilitychange', check);
    };
  }, [user, caseListVersion, setCases, setUser, setStatus]);
}
