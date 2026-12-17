// Keep the text selected for manual copying when clipboard access is restricted.
export default async function copyText(element) {
  if (navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(element.textContent);
      return true;
    } catch {
      // Some deployments only allow copying the current selection.
    }
  }
  if (!element.isConnected) return false;
  const selection = window.getSelection();
  selection.selectAllChildren(element);
  try {
    if (document.execCommand('copy')) {
      selection.removeAllRanges();
      return true;
    }
  } catch {
    // The caller displays the manual copy hint.
  }
  return false;
}
