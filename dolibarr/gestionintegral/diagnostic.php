<?php
// Diagnostic réservé à la console du serveur. Aucune donnée de tiers.
if (PHP_SAPI !== 'cli') exit;
require __DIR__.'/../../master.inc.php';
$entity = (int) (getenv('GI_ENTITY') ?: 1);
$suffix = $argv[1] ?? '';
if ($suffix !== '' && !preg_match('~^[0-9]{4}-[0-9]{1,12}$~D', $suffix)) exit(1);
foreach (['propal'=>'Devis', 'facture'=>'Facture', 'commande_fournisseur'=>'Commande fournisseur'] as $table=>$label) {
    $achat = $table === 'commande_fournisseur';
    $sql = 'SELECT ref'.($achat ? ', date_commande, date_creation, model_pdf' : '')
        .' FROM '.MAIN_DB_PREFIX.$table.' WHERE entity='.$entity
        .($achat ? " ORDER BY (ref LIKE '%$suffix') DESC, rowid DESC LIMIT 5"
                 : " AND fk_statut > 0 ORDER BY rowid DESC LIMIT 3");
    $res = $db->query($sql);
    if (!$res) {
        echo $label." : lecture impossible\n";
        continue;
    }
    while ($row = $db->fetch_object($res)) {
        echo $label.' | base : '.$row->ref.' | fichier : '.dol_sanitizeFileName($row->ref)."\n";
        if ($achat) {
            echo '  Date de commande : '.($row->date_commande ?: 'absente')
                .' | création : '.$row->date_creation.' | modèle : '.($row->model_pdf ?: 'par défaut')."\n";
        }
    }
}
$db->close();
