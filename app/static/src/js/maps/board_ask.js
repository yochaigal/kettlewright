// Ask before a change that affects everyone. The website asks with confirm(); a browser shows none in another site's
// frame, and answers no, so inside a Discord Activity the board asks in a dialog of its own (#682).
export function ask(message, doc = document) {
  const dialog = doc.getElementById('board-ask');
  if (!dialog) return Promise.resolve(confirm(message));
  if (dialog.open) return Promise.resolve(false);
  doc.getElementById('board-ask-message').textContent = message;
  dialog.returnValue = '';
  return new Promise((resolve) => {
    for (const button of dialog.querySelectorAll('[data-answer]'))
      button.onclick = () => dialog.close(button.dataset.answer);
    doc.getElementById('close-ask').onclick = () => dialog.close('');
    dialog.addEventListener('close', () => resolve(dialog.returnValue === 'yes'), { once: true });
    dialog.showModal();
  });
}
