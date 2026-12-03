(() => {
  const picker = document.querySelector('[data-excel-picker]');
  if (!picker) return;

  const input = picker.querySelector('input[type="file"]');
  const submit = input.form.querySelector('.import-upload-submit');
  const selection = picker.querySelector('[data-excel-selection]');
  const filename = picker.querySelector('[data-excel-filename]');

  function showSelection() {
    const file = input.files.item(0);
    filename.textContent = file?.name ?? '';
    selection.hidden = !file;
    submit.disabled = !file;
  }

  input.addEventListener('change', showSelection);
  window.addEventListener('pageshow', showSelection);
  picker.querySelector('[data-excel-clear]').addEventListener('click', () => {
    input.value = '';
    showSelection();
    input.focus();
  });
  picker.querySelector('.import-file-trigger').hidden = false;
  picker.dataset.enhanced = '';
  showSelection();
})();
