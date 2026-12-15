// Copy buttons. No analytics, no network requests.
document.querySelectorAll('[data-copy]').forEach(function (button) {
  button.addEventListener('click', function () {
    var source = document.querySelector(button.getAttribute('data-copy'));
    if (!source || !navigator.clipboard) return;
    navigator.clipboard.writeText(source.textContent.trim()).then(function () {
      var label = button.textContent;
      button.textContent = '已复制';
      button.classList.add('done');
      setTimeout(function () { button.textContent = label; button.classList.remove('done'); }, 1600);
    });
  });
});
