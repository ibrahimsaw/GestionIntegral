function lireMontantBon(valeur) {
  return Number(String(valeur || '').replace(/\s/g, '').replace(',', '.')) || 0;
}

(() => {
  const selecteur = 'input[data-montant-bon]';

  function formaterMontant(champ) {
    const texte = champ.value;
    const valeur = texte.replace(/\s/g, '');
    if (!/^\d+(?:[.,]\d*)?$/.test(valeur)) return;

    const avantCurseur = texte.slice(0, champ.selectionStart ?? texte.length).replace(/\s/g, '').length;
    const [entier, decimales] = valeur.split(/[.,]/);
    const groupe = entier.replace(/\B(?=(\d{3})+(?!\d))/g, '\u202f');
    const affichage = decimales === undefined ? groupe : `${groupe},${decimales}`;
    if (affichage === texte) return;

    champ.value = affichage;
    if (document.activeElement !== champ) return;
    let curseur = 0;
    let lus = 0;
    while (curseur < affichage.length && lus < avantCurseur) {
      if (!/\s/.test(affichage[curseur])) lus++;
      curseur++;
    }
    champ.setSelectionRange(curseur, curseur);
  }

  document.addEventListener('input', event => {
    if (event.target.matches(selecteur) && !event.isComposing) formaterMontant(event.target);
  }, true);
  document.addEventListener('DOMContentLoaded', () => {
    document.querySelectorAll(selecteur).forEach(formaterMontant);
  });
})();
