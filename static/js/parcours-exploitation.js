(() => {
  document.addEventListener('click', event => {
    const imageLink = event.target.closest('a[data-agrandir]');
    if (!imageLink || event.ctrlKey || event.metaKey || event.shiftKey) return;
    const dialogue = document.getElementById('gp-dialog-photo');
    if (!dialogue?.showModal) return;
    event.preventDefault();
    const photo = dialogue.querySelector('img');
    photo.src = imageLink.href;
    photo.alt = imageLink.querySelector('img')?.alt || 'Aperçu';
    dialogue.querySelector('[data-description]').textContent = photo.alt;
    dialogue.showModal();
  });
})();
