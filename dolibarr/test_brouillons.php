<?php
// Exécution locale uniquement, sans base Dolibarr.
if (PHP_SAPI !== 'cli') exit;
require __DIR__.'/gestionintegral/lib.php';
define('MAIN_DB_PREFIX', 'llx_');
function dol_now() { return time(); }
function getDolGlobalInt($k, $default) { return $default; }
function dol_escape_htmltag($s) { return htmlspecialchars($s); }
class FakeDB {
    public $commits = 0, $rollbacks = 0;
    public function begin() {}
    public function query($sql) { return true; }
    public function escape($v) { return $v; }
    public function commit() { $this->commits++; }
    public function rollback() { $this->rollbacks++; }
}
class Propal extends stdClass {
    public $total_ht = 0;
    public function create($u) { return 15; }
    public function fetch($id) { return $id; }
    public function addline(...$args) {
        $index = $this instanceof Facture ? 15 : 11;
        if ($args[$index] !== 1 || $args[$index - ($index === 15 ? 2 : 3)] !== 'HT'
            || $args[3] !== 18.0 || $this->socid !== 42) throw new LogicException();
        $this->total_ht += $args[1] * $args[2];
        return 1;
    }
}
class CommandeFournisseur extends Propal {
    public function addline(...$args) {
        $materiel = strpos($this->ref_supplier, 'BC-MAINT-') === 0;
        if ($args[10] !== 'HT' || $args[12] !== ($materiel ? 0 : 1)
            || $args[3] !== ($materiel ? 0.0 : 17.5) || $this->socid !== 42
            || $this->cond_reglement_id !== 4) throw new LogicException();
        $this->total_ht += $args[1] * $args[2];
        return 1;
    }
}
class Facture extends Propal { const TYPE_STANDARD = 0; }
$db = new FakeDB();
$user = new stdClass();
$conf = (object) ['entity'=>1];
$soc = (object) ['id'=>42, 'cond_reglement_id'=>1, 'mode_reglement_id'=>2];
$data = ['reference'=>'DEM-2026-ABC123', 'campagne'=>'Test', 'debut'=>'2026-04-01', 'fin'=>'2026-04-30',
    'lignes'=>[['description'=>'Location', 'pu_ht'=>'500', 'quantite'=>2]], 'total_ht'=>'1000', 'tva'=>'18'];
foreach (['devis', 'facture'] as $nature) {
    if (giCreer($data, $nature, $soc) !== 15) exit(1);
}
$data['total_ht'] = '1200';
try { giCreer($data, 'devis', $soc); } catch (RuntimeException $e) {}
if ($db->commits !== 2 || $db->rollbacks !== 1) exit(1);
$soc->cond_reglement_supplier_id = 4;
$soc->mode_reglement_supplier_id = 5;
$data['total_ht'] = '1000';
$data['reference'] = 'BRD/2612-0001';
$data['libelle'] = 'Branding';
foreach (['devis', 'facture'] as $nature) {
    if (giCreer($data, $nature, $soc) !== 15) exit(1);
}
foreach (['BC-00001', 'BC-00002', 'BC-MAINT-000001'] as $ref) {
    $data['reference'] = $ref;
    $materiel = strpos($ref, 'MAINT') !== false;
    $data['lignes'][0]['produit'] = $materiel;
    $data['tva'] = giTaux($materiel ? '0' : '17,5');
    if (giCreer($data, 'commande', $soc) !== 15) exit(1);
}
foreach (['', '101', '-1', '1e2', '18 %', '0.0001'] as $invalid) {
    try { giTaux($invalid); exit(1); } catch (RuntimeException $e) {}
}
try { giCreer($data, 'facture', $soc); exit(1); } catch (RuntimeException $e) {}
if ($db->commits !== 7 || $db->rollbacks !== 1) exit(1);
echo "Demandes, branding, commandes fournisseurs, taux et contrôle HT OK\n";
