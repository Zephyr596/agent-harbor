const zh = document.documentElement.lang.startsWith('zh');
const text = zh
  ? { copied: '已复制', copyDone: '成功', manual: '请手动复制', selected: '已选中文本，请使用系统复制命令。' }
  : { copied: 'Copied', copyDone: ' succeeded', manual: 'Copy manually', selected: 'Text selected. Use your system copy command.' };

const theme = document.querySelector('.theme-toggle');
const systemTheme = window.matchMedia('(prefers-color-scheme: dark)');
let manualTheme;

try {
  manualTheme = localStorage.getItem('harbor-site-theme');
} catch {
  manualTheme = null;
}

function applyTheme() {
  const mode = manualTheme || (systemTheme.matches ? 'dark' : 'light');
  document.documentElement.dataset.toneMode = mode;
  theme.setAttribute('aria-pressed', String(mode === 'dark'));
}

theme.addEventListener('click', () => {
  manualTheme = document.documentElement.dataset.toneMode === 'dark' ? 'light' : 'dark';
  applyTheme();
  try {
    localStorage.setItem('harbor-site-theme', manualTheme);
  } catch {
    return;
  }
});
systemTheme.addEventListener('change', applyTheme);
applyTheme();
theme.hidden = false;

const tour = document.querySelector('.tour-controls');
const tourTabs = [...tour.querySelectorAll('[role="tab"]')];
const highlight = document.querySelector('.shot-highlight');

function showTourStop(selected) {
  for (const tab of tourTabs) {
    const active = tab === selected;
    tab.setAttribute('aria-selected', String(active));
    tab.tabIndex = active ? 0 : -1;
    document.getElementById(tab.getAttribute('aria-controls')).hidden = !active;
  }
  highlight.dataset.view = selected.id;
}

for (const [index, tab] of tourTabs.entries()) {
  tab.addEventListener('click', () => showTourStop(tab));
  tab.addEventListener('keydown', (event) => {
    const next = {
      ArrowLeft: (index + tourTabs.length - 1) % tourTabs.length,
      ArrowRight: (index + 1) % tourTabs.length,
      Home: 0,
      End: tourTabs.length - 1,
    }[event.key];
    if (event.isComposing || next === undefined) return;
    event.preventDefault();
    showTourStop(tourTabs[next]);
    tourTabs[next].focus();
  });
}

showTourStop(tourTabs[0]);
tour.hidden = false;
highlight.hidden = false;

function openLinkedAnswer() {
  if (window.location.hash === '#faq-session') {
    document.querySelector('#faq-session').open = true;
  }
}

window.addEventListener('hashchange', openLinkedAnswer);
openLinkedAnswer();

const status = document.querySelector('#copy-status');

document.querySelectorAll('[data-copy]').forEach((button) => {
  const source = document.querySelector(button.dataset.copy);
  const label = button.textContent;
  let reset;
  button.hidden = false;
  button.addEventListener('click', async () => {
    clearTimeout(reset);
    status.textContent = '';
    try {
      await navigator.clipboard.writeText(source.textContent.trim());
      button.textContent = text.copied;
      status.textContent = button.getAttribute('aria-label') + text.copyDone;
    } catch {
      const details = source.closest('details');
      if (details) details.open = true;
      const selection = window.getSelection();
      const range = document.createRange();
      range.selectNodeContents(source);
      selection.removeAllRanges();
      selection.addRange(range);
      button.textContent = text.manual;
      status.textContent = text.selected;
    }
    reset = setTimeout(() => {
      button.textContent = label;
    }, 2000);
  });
});
