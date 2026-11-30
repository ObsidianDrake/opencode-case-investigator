import { memo, useMemo } from 'react';
import MarkdownIt from 'markdown-it';

const parser = new MarkdownIt({ html: false, breaks: true, linkify: true });
const plainText = new MarkdownIt('zero', { linkify: true }).enable('linkify');
const defaultLinks = plainText.linkify;
parser.linkify.set({ fuzzyLink: false, fuzzyEmail: false }).add('http:', {
  validate(text, pos) {
    const length = defaultLinks.testSchemaAt(text, 'http:', pos);
    // Chinese prose often follows a URL without an intervening space.
    const boundary = text.slice(pos, pos + length).search(/[，。；：！？、（）「」『』【】《》]/u);
    return boundary < 0 ? length : boundary;
  }
});
plainText.linkify = parser.linkify;
plainText.normalizeLinkText = text => text;
parser.renderer.rules.image = (tokens, index) => parser.utils.escapeHtml(tokens[index].content);
const validateLink = parser.validateLink;
for (const format of [parser, plainText]) {
  format.validateLink = url => /^https?:\/\//i.test(url) && validateLink(url);
  format.renderer.rules.link_open = (tokens, index, options, env, renderer) => {
    tokens[index].attrSet('target', '_blank');
    tokens[index].attrSet('rel', 'noopener noreferrer');
    return renderer.renderToken(tokens, index, options);
  };
}

export const LinkedText = memo(function LinkedText({ text }) {
  const markup = useMemo(() => ({ __html: plainText.renderInline(text) }), [text]);
  return <span className="linked-text" dangerouslySetInnerHTML={markup} />;
});

function renderCode(text) {
  return /https?:\/\//i.test(text) ? plainText.renderInline(text) : parser.utils.escapeHtml(text);
}

// Fences keep markdown-it's language classes and the Bash copy wrapper below.
parser.options.highlight = renderCode;
parser.renderer.rules.code_block = (tokens, index) =>
  `<pre><code>${renderCode(tokens[index].content)}</code></pre>\n`;

// Leave code inside an explicit Markdown link to its existing destination.
parser.core.ruler.push('linkify_inline_code', state => {
  for (const block of state.tokens) {
    if (block.type !== 'inline') continue;
    let insideLink = false;
    for (const token of block.children) {
      if (token.type === 'link_open') insideLink = true;
      if (token.type === 'link_close') insideLink = false;
      if (token.type === 'code_inline' && !insideLink) token.type = 'linked_code_inline';
    }
  }
});
parser.renderer.rules.linked_code_inline = (tokens, index) =>
  `<code>${renderCode(tokens[index].content)}</code>`;

const renderFence = parser.renderer.rules.fence;
parser.renderer.rules.fence = (tokens, index, ...args) => {
  const block = renderFence(tokens, index, ...args);
  if (tokens[index].info.trim().split(/\s+/)[0] !== 'bash') return block;
  return `<div class="bash-block"><button type="button" class="copy-bash" title="複製 Bash 指令" aria-label="複製 Bash 指令">
    <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
      <g class="copy-shape"><rect x="8" y="8" width="12" height="13" rx="2"/><path d="M15 8V5a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2v10a2 2 0 0 0 2 2h3"/></g>
      <path class="check-shape" d="m4 12 5 5L20 6"/>
    </svg></button><span class="copy-status" role="status"></span>${block}</div>\n`;
};

function showCopyResult(button, copied) {
  button.dataset.result = copied ? 'success' : 'manual';
  button.nextElementSibling.textContent = copied ? '已複製' : '請手動複製';
  clearTimeout(button.copyTimer);
  button.copyTimer = setTimeout(() => {
    delete button.dataset.result;
    button.nextElementSibling.textContent = '';
  }, 2400);
}

async function copyBash(event) {
  const button = event.target.closest('.copy-bash');
  if (!button) return;
  const code = button.parentElement.querySelector('pre code');
  if (navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(code.textContent);
      showCopyResult(button, true);
      return;
    } catch {
      // Restricted clipboard access can still allow copying a selection.
    }
  }
  const selection = window.getSelection();
  selection.selectAllChildren(code);
  try {
    if (document.execCommand('copy')) {
      selection.removeAllRanges();
      showCopyResult(button, true);
      return;
    }
  } catch {
    // Leave the commands selected for manual copying.
  }
  showCopyResult(button, false);
}

export default memo(function Markdown({ text }) {
  const markup = useMemo(() => ({ __html: parser.render(text) }), [text]);
  return <div className="markdown" onClick={copyBash} dangerouslySetInnerHTML={markup} />;
});
