<?php
// Contrôle local, en lecture seule sauf option explicite pour un brouillon GI.
if (PHP_SAPI !== 'cli') exit;
$giId = filter_var($argv[1] ?? '', FILTER_VALIDATE_INT, ['options'=>['min_range'=>1]]);
$giOption = $argv[2] ?? '';
if (!$giId || !in_array($giOption, ['', '--muscadet'], true) || count($argv) > 3) {
    exit("Usage : php controle_commande.php ID [--muscadet]\n");
}
require __DIR__.'/../../master.inc.php';
$entity = (int) (getenv('GI_ENTITY') ?: 1);
$table = MAIN_DB_PREFIX.'commande_fournisseur';
$where = 'c.rowid='.(int) $giId.' AND c.entity='.$entity;
$res = $db->query("SELECT c.rowid, c.ref, c.fk_statut, c.model_pdf, c.date_commande, i.demande"
    ." FROM ".$table." c LEFT JOIN ".MAIN_DB_PREFIX."gi_import i ON i.document_id=c.rowid"
    ." AND i.entity=c.entity AND i.nature='commande' WHERE ".$where);
if (!$res || !($row = $db->fetch_object($res))) {
    exit("Lecture impossible ou commande introuvable dans cette entité. Aucun changement.\n");
}
echo "Commande ".$row->rowid." | ".$row->ref." | GI : ".($row->demande ?: 'non liée')."\n";
echo "Statut : ".((int) $row->fk_statut === 0 ? 'brouillon' : $row->fk_statut)
    ." | modèle : ".($row->model_pdf ?: 'par défaut')." | date : ".($row->date_commande ?: 'absente')."\n";
echo "Modèle par défaut : ".(getDolGlobalString('COMMANDE_SUPPLIER_ADDON_PDF') ?: 'aucun')."\n";
if ($giOption === '') exit("Lecture seule. Aucun changement.\n");
if (!$row->demande || (int) $row->fk_statut !== 0 || $row->model_pdf !== 'giachat'
    || !is_readable(DOL_DOCUMENT_ROOT.'/core/modules/supplier_order/doc/pdf_muscadet.modules.php')) {
    exit("Aucun changement. Il faut un brouillon GI utilisant giachat et le modèle Muscadet disponible.\n");
}
// Répéter toutes les conditions à l’écriture en cas de validation simultanée.
$sql = "UPDATE ".$table." c INNER JOIN ".MAIN_DB_PREFIX."gi_import i ON i.document_id=c.rowid"
    ." AND i.entity=c.entity AND i.nature='commande' AND i.demande='".$db->escape($row->demande)."'"
    ." SET c.model_pdf='muscadet' WHERE ".$where." AND c.fk_statut=0 AND c.model_pdf='giachat'";
$result = $db->query($sql);
if (!$result || $db->affected_rows($result) !== 1) exit("Changement non confirmé. Relancez le contrôle en lecture seule.\n");
echo "Modèle du brouillon ".$row->rowid." passé de giachat à muscadet. Aucune validation effectuée.\n";
