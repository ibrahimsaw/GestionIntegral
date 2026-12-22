/* Formulaire de devis : lignes dynamiques et totaux en direct (miroir de branding/calculs.py). */
(function () {
  'use strict';
  var form = document.getElementById('devis-form');
  if (!form) return;
  var conteneur = document.getElementById('lignes');
  var gabarit = document.getElementById('ligne-vide');
  var total = form.querySelector('[name$="-TOTAL_FORMS"]');

  function arrondi(x) { return Math.round(Number(x.toFixed(6))); }   // demi supérieur, comme Decimal
  function fmt(n) { return Math.round(n).toLocaleString('fr-FR').replace(/[\u202f\u00a0]/g, '\u00a0'); }
  function champ(ligne, nom) { return ligne.querySelector('[name$="-' + nom + '"]'); }
  function nombre(el) { var v = parseFloat(el && el.value); return isNaN(v) ? null : v; }
  function ajusterDesignation(textarea) {
    textarea.style.height = 'auto';
    textarea.style.height = textarea.scrollHeight + 'px';
  }

  function calculer() {
    var ht = 0;
    conteneur.querySelectorAll('.br-ligne').forEach(function (ligne) {
      if (ligne.classList.contains('is-deleted')) return;
      var pu = nombre(champ(ligne, 'prix_unitaire'));
      var qte = nombre(champ(ligne, 'quantite')) || 0;
      var lt = pu === null ? 0 : arrondi(pu * qte);
      ligne.querySelector('.br-total').textContent = pu === null ? '—' : fmt(lt) + ' F';
      ht += lt;
    });
    document.getElementById('tot-ht').textContent = fmt(ht) + ' F';
  }

  conteneur.addEventListener('input', function (e) {
    if (e.target.matches('.br-description-field')) ajusterDesignation(e.target);
    calculer();
  });

  conteneur.addEventListener('click', function (e) {
    var bouton = e.target.closest('[data-supprimer-ligne]');
    if (!bouton) return;
    var ligne = bouton.closest('.br-ligne');
    champ(ligne, 'DELETE').checked = true;
    ligne.classList.add('is-deleted');
    calculer();
  });

  document.getElementById('ajouter-ligne').addEventListener('click', function () {
    var index = parseInt(total.value, 10);
    var noeud = document.createElement('div');
    noeud.innerHTML = gabarit.innerHTML.replace(/__prefix__/g, index).trim();
    var ligne = noeud.firstElementChild;
    conteneur.appendChild(ligne);
    total.value = index + 1;
    ajusterDesignation(champ(ligne, 'designation'));
    calculer();
    champ(ligne, 'designation').focus();
  });

  conteneur.querySelectorAll('.br-description-field').forEach(ajusterDesignation);
  window.addEventListener('resize', function () {
    conteneur.querySelectorAll('.br-description-field').forEach(ajusterDesignation);
  });
  calculer();
})();
