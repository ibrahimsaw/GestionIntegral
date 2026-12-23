<?php
if (!defined('DOL_DOCUMENT_ROOT')) exit;
$icons = [
    'devis'=>'M5 3h10l4 4v14H5z M14 3v5h5 M9 12h6 M9 16h4',
    'facture'=>'M5 3h14v18l-4-2-3 2-3-2-4 2z M9 8h6 M9 12h6',
    'commande'=>'M2 4h3l3 12h11l3-9H6 M10 20h.1 M18 20h.1',
];
?>
<style>
#gi-import{--red:#902e2d;--ink:#202b3c;--muted:#556477;--line:#dce2e9;max-width:1100px;margin:18px auto 36px;font:14px/1.5 system-ui,sans-serif;color:var(--ink);container-type:inline-size}
#gi-import *{box-sizing:border-box}
#gi-import .gi-head{position:relative;overflow:hidden;background:linear-gradient(110deg,#752224,#a93834);color:white;padding:26px 30px;border-radius:16px}
#gi-import .gi-head:after{content:"";position:absolute;right:-64px;top:-144px;width:325px;height:325px;border:36px solid #ffffff0d;box-shadow:0 0 0 35px #ffffff0a;border-radius:50%;pointer-events:none}
#gi-import .gi-brand{font-size:11px;letter-spacing:1.8px;text-transform:uppercase;font-weight:700;color:#ffe3db}
#gi-import h1,#gi-import h2{margin:0;padding:0;border:0;color:inherit;font:700 19px/1.3 system-ui,sans-serif;letter-spacing:-.3px}
#gi-import h1{font-size:clamp(21px,3vw,27px);margin:5px 0}
#gi-import form{margin:0}
#gi-import .gi-panel{background:#fff;padding:24px 28px;border-radius:15px;border:1px solid var(--line);margin-top:18px;box-shadow:0 4px 15px #15273a08}
#gi-import .gi-options,#gi-import .gi-fields{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,210px),1fr));gap:12px;margin:16px 0 22px}
#gi-import .gi-option{position:relative;display:block;margin:0;cursor:pointer}
#gi-import .gi-option input{position:absolute;top:calc(50% - 8px);right:14px;margin:0;width:16px;height:16px;accent-color:var(--red);z-index:1}
#gi-import .gi-option span{display:flex;align-items:center;gap:10px;padding:14px 38px 14px 14px;border:1px solid var(--line);border-radius:10px;font-weight:600;min-height:60px;height:100%;color:var(--ink)}
#gi-import .gi-option input:checked+span{color:var(--red);background:#fff6f4;border-color:var(--red);box-shadow:inset 0 0 0 1px var(--red)}
#gi-import .gi-option input:focus-visible+span{outline:2px solid #3678ba;outline-offset:2px}
#gi-import .gi-option svg{flex:none}
#gi-import .gi-fields{grid-template-columns:minmax(0,1fr) 150px auto;align-items:end;margin-bottom:10px}
#gi-import .gi-fields label{display:block;font-weight:600;color:var(--ink);margin:0}
#gi-import .gi-fields input{display:block;margin:6px 0 0;width:100%;max-width:none;min-width:0;height:44px;padding:0 12px;font:inherit;font-weight:400;color:var(--ink);border:1px solid #bbc6d1;border-radius:8px;background:white}
#gi-import .gi-fields input:focus{outline:2px solid #902e2d40;border-color:var(--red)}
#gi-import button{margin:0;background:var(--red);color:white;border:0;border-radius:8px;font:600 14px system-ui;cursor:pointer;min-height:44px;padding:10px 20px;white-space:nowrap}
#gi-import button:hover{background:#742324}
#gi-import button.gi-secondary{background:white;color:var(--red);border:1px solid var(--red)}
#gi-import .gi-help{color:var(--muted);font-size:13px;overflow-wrap:anywhere}
#gi-import .gi-error{padding:14px 16px;background:#fff1ef;border-left:4px solid var(--red);color:#852525;margin-top:16px}
#gi-import .gi-row{display:flex;align-items:center;justify-content:space-between;gap:14px;flex-wrap:wrap}
#gi-import .gi-tag{padding:5px 12px;background:#f3f5f8;border-radius:16px;font-weight:600}
#gi-import .gi-info{margin:16px 0;display:grid;gap:16px;grid-template-columns:repeat(auto-fit,minmax(min(100%,220px),1fr));overflow-wrap:anywhere}
#gi-import .gi-info strong{display:block;font-size:15px}
#gi-import .gi-scroll{overflow-x:auto;border:1px solid var(--line);border-radius:10px}
#gi-import table{width:100%;border-collapse:collapse;font:inherit;background:white;color:var(--ink)}
#gi-import th,#gi-import td{padding:12px;text-align:right;white-space:nowrap;border:0;border-bottom:1px solid var(--line)}
#gi-import th{background:#253247;color:white;font-size:13px}
#gi-import :is(th,td):first-child{text-align:left;white-space:pre-line;min-width:180px;overflow-wrap:anywhere}
#gi-import tfoot td{background:#fff6f4;font-weight:700;color:var(--red);border:0}
#gi-import .gi-confirm{margin-top:20px}
#gi-import .gi-confirm .gi-help{flex:1 1 290px}
@container (max-width:730px){
 #gi-import .gi-head,#gi-import .gi-panel{padding:17px}
 #gi-import .gi-options,#gi-import .gi-fields{grid-template-columns:1fr}
 #gi-import button{width:100%}
}
@container (max-width:540px){
 #gi-import :is(table,tbody,tfoot){display:block}
 #gi-import thead{display:none}
 #gi-import tr{display:grid;grid-template-columns:1fr 1fr 1fr}
 #gi-import td{padding:10px 6px;font-size:13px;white-space:normal;overflow-wrap:anywhere}
 #gi-import tbody td:first-child{grid-column:1/-1;background:#f3f5f8;font-weight:600}
 #gi-import tbody td[data-label]:before{display:block;content:attr(data-label);color:var(--muted);font-size:11px}
 #gi-import tfoot tr{grid-template-columns:auto auto 1fr}
 #gi-import tfoot td:first-child{min-width:0}
}
</style>
<div id="gi-import">
  <div class="gi-head">
    <div class="gi-brand">GestionIntegral</div>
    <h1>Importer une demande ou une fiche</h1>
    Vérifiez les lignes et les montants avant de créer un brouillon dans Dolibarr.
  </div>
  <form method="post" action="<?= giHtml(DOL_URL_ROOT.'/custom/gestionintegral/index.php') ?>">
    <input type="hidden" name="token" value="<?= giHtml(newToken()) ?>">
    <section class="gi-panel">
      <h2 id="gi-type">Type de document</h2>
      <div class="gi-options" role="radiogroup" aria-labelledby="gi-type">
        <?php foreach ($choix as $key=>$label) { ?>
        <label class="gi-option">
          <input type="radio" name="nature" required value="<?= giHtml($key) ?>" <?= $nature === $key ? 'checked' : '' ?>>
          <span><svg aria-hidden="true" width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="<?= $icons[$key] ?>"/></svg><?= giHtml($label) ?></span>
        </label>
        <?php } ?>
      </div>
      <div class="gi-fields">
        <label>Référence GestionIntegral
          <input required name="demande" maxlength="50" aria-describedby="gi-formats" placeholder="Référence de la demande ou de la fiche" value="<?= giHtml($ref) ?>">
        </label>
        <label>TVA (%)<input name="taux" required inputmode="decimal" maxlength="7" placeholder="Ex. 17,5" value="<?= giHtml($taux) ?>"></label>
        <button type="submit" name="action" value="lire">Afficher l’aperçu</button>
      </div>
      <div class="gi-help" id="gi-formats">Clients · DEM-2026-A3F9K2 ou BRD/2612-0001 &nbsp; &nbsp; Fournisseurs · BC-00001 ou BC-MAINT-000001</div>
      <div class="gi-row gi-confirm">
        <div class="gi-help">Document déjà créé ? Indiquez sa référence GI. La TVA et les lignes enregistrées dans Dolibarr seront conservées.</div>
        <button class="gi-secondary" type="submit" name="action" value="chercherpdf" formnovalidate>Retrouver le PDF</button>
      </div>
      <?php if ($error) { ?><div class="gi-error" role="alert"><?= giHtml($error) ?></div><?php } ?>
    </section>
    <?php if (!empty($existant)) { ?>
    <section class="gi-panel">
      <h2><?= giHtml($choix[$nature]) ?> · <?= giHtml($existant->ref) ?></h2>
      <?php if ($achat) { ?>
      <div class="gi-row">
        <a href="<?= giHtml(DOL_URL_ROOT.$url.'?id='.(int) $existant->id) ?>">Ouvrir la commande</a>
        <a href="<?= giHtml(DOL_URL_ROOT.'/fourn/commande/list.php?search_ref='.rawurlencode(trim($existant->ref, '()'))) ?>">Rechercher dans les commandes fournisseurs</a>
      </div>
      <?php if ((int) ($existant->status ?? $existant->statut ?? -1) === 0) { ?>
      <p class="gi-help">Brouillon · Si la liste est vide, effacez les filtres de date et de statut puis recherchez <?= giHtml(trim($existant->ref, '()')) ?> dans la colonne Réf.</p>
      <?php } } ?>
      <div class="gi-info">
        <div>Tiers<strong><?= giHtml($existant->thirdparty->name) ?></strong></div>
        <div>Référence GI<strong><?= giHtml($ref) ?></strong></div>
        <div>Modèle pour cette génération<strong><?= giHtml(giModelePdf($nature)[2]) ?></strong></div>
      </div>
      <?php if (!empty($correction)) { ?>
      <label><input type="checkbox" name="corrigerref" value="1">
        Enregistrer dans Dolibarr la réf. fournisseur <strong><?= giHtml($correction) ?></strong> avant de générer le PDF
      </label>
      <?php } ?>
      <div class="gi-row gi-confirm">
        <div class="gi-help">Le nouveau PDF remplacera le fichier actuel. Dolibarr conserve son modèle pour les validations suivantes. Conservez une copie si celui-ci est signé. Le document ne sera ni recréé ni envoyé.</div>
        <button type="submit" name="action" value="regenerer" formnovalidate>Régénérer et télécharger le PDF GI</button>
      </div>
    </section>
    <?php } ?>
    <?php if ($data) { ?>
    <section class="gi-panel">
      <div class="gi-row"><h2>Aperçu · <?= giHtml($choix[$nature]) ?></h2><span class="gi-tag"><?= giHtml($ref) ?></span></div>
      <div class="gi-info">
        <div><span class="gi-help"><?= $achat ? 'Fournisseur' : 'Client' ?> · <?= giHtml($data['code_'.$role]) ?></span><strong><?= giHtml($data[$role]) ?></strong></div>
        <?php if ($achat) { ?><div><span class="gi-help">Réf. fournisseur</span><strong><?= giHtml($data['ref_fournisseur']) ?></strong></div><?php } ?>
        <div><span class="gi-help">Détail de la demande</span><strong><?= giHtml(giLibelle($data)) ?></strong></div>
      </div>
      <div class="gi-scroll">
        <table>
          <thead><tr><th>Désignation</th><th>Quantité</th><th>PU net HT</th><th>Total HT</th></tr></thead>
          <tbody>
          <?php foreach ($data['lignes'] as $line) { ?>
          <tr><td><?= giHtml($line['description']) ?></td><td data-label="Quantité"><?= giHtml($line['quantite']) ?></td>
          <td data-label="PU net HT"><?= price($line['pu_ht']) ?></td><td data-label="Total HT"><?= price($line['total_ht']) ?></td></tr>
          <?php } ?>
          </tbody>
          <tfoot><tr><td>TVA · <?= giHtml($data['tva']) ?> %</td><td colspan="2">Total HT</td><td><?= price($data['total_ht']) ?> <?= giHtml($conf->currency) ?></td></tr></tfoot>
        </table>
      </div>
      <div class="gi-row gi-confirm">
        <div class="gi-help">Vérifiez les documents existants avant de confirmer.<?php if ($nature === 'facture') { ?> Pour facturer un devis accepté, utilisez sa conversion dans Dolibarr.<?php } ?></div>
        <button type="submit" name="action" value="creer">Créer le brouillon</button>
      </div>
    </section>
    <?php } ?>
  </form>
</div>
