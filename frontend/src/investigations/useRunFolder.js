import { useEffect, useState } from 'react';
import api from '../api';

export default function useRunFolder(id, enabled, rejection) {
  const [reason, setReason] = useState(null);
  const [checking, setChecking] = useState(true);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    if (rejection) setReason(rejection.message);
  }, [rejection]);

  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    let timer;
    let active = false;
    async function check() {
      if (active || document.hidden) return;
      active = true;
      clearTimeout(timer);
      setChecking(true);
      try {
        await api('cases/' + id + '/run-folder', { signal: controller.signal });
        if (!controller.signal.aborted) setReason('');
      } catch (error) {
        if (!controller.signal.aborted) setReason(error.code === 'run_folder_unavailable'
          ? error.message : '暫時無法確認執行目錄，請稍後重新檢查。');
      } finally {
        if (!controller.signal.aborted) {
          active = false;
          setChecking(false);
          timer = setTimeout(check, 30000);
        }
      }
    }
    check();
    document.addEventListener('visibilitychange', check);
    return () => {
      controller.abort();
      clearTimeout(timer);
      document.removeEventListener('visibilitychange', check);
    };
  }, [id, enabled, attempt, rejection]);

  return { reason, checking, recheck: () => setAttempt(n => n + 1) };
}
