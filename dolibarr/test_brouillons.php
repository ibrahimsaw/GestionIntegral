<?php
// Exécution locale uniquement, sans base Dolibarr.
if (PHP_SAPI !== 'cli') exit;
require __DIR__.'/gestionintegral/lib.php';
define('MAIN_DB_PREFIX', 'llx_');
function dol_now() { return time(); }
function dol_print_date($value, $format) { return date('d/m/Y', $value); }
function getDolGlobalInt($k, $default) { return $default; }
function dol_escape_htmltag($s) { return htmlspecialchars($s); }
class FakeDB {
    public $commits = 0, $rollbacks = 0;
    public function begin() {}
    public $previous = null, $exists = false, $expectedTable, $updated = false;
    public $modele, $documentId = 15;
    public function query($sql) {
        if (strpos($sql, 'SELECT d.rowid') === 0) {
            if (strpos($sql, 'd.entity=i.entity WHERE i.entity=1') === false) throw new LogicException($sql);
            return new ArrayObject([(object) ['rowid'=>$this->documentId]]);
        }
        if (strpos($sql, ' SET model_pdf=') !== false) {
            $this->modele = $sql;
            return true;
        }
        if (strpos($sql, 'SELECT document_id') === 0) {
            return new ArrayObject($this->previous === null ? [] : [(object) ['document_id'=>$this->previous]]);
        }
        if (strpos($sql, 'SELECT rowid') === 0) {
            if ($sql !== 'SELECT rowid FROM llx_'.$this->expectedTable.' WHERE rowid=12 FOR UPDATE') {
                throw new LogicException($sql);
            }
            if ($this->exists === null) return false;
            return new ArrayObject($this->exists ? [(object) ['rowid'=>12]] : []);
        }
        if ($this->previous !== null && strpos($sql, 'INSERT') === 0) throw new LogicException($sql);
        if (strpos($sql, 'UPDATE llx_gi_import SET document_id=15 WHERE ') === 0) $this->updated = true;
        return true;
    }
    public function num_rows($res) { return count($res); }
    public function fetch_object($res) { return $res[0]; }
    public function escape($v) { return $v; }
    public function commit() { $this->commits++; }
    public function rollback() { $this->rollbacks++; }
}
class Propal extends stdClass {
    public $total_ht = 0;
    public function create($u) { return 15; }
    public function fetch($id) { $this->entity = 1; $this->id = $id; return $id; }
    public function fetch_thirdparty() { $this->thirdparty = (object) ['name'=>'Test']; return 1; }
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
        $materiel = $this->ref_supplier === 'BC-MAINT-000001 · Maintenance';
        $expected = ['BC-00001'=>"Pose d'affiches", 'BC-00002'=>"Impression d'affiches",
                     'BC-MAINT-000001'=>'BC-MAINT-000001 · Maintenance'];
        $ref = explode(' · ', $this->note_public)[0];
        if ($this->ref_supplier !== $expected[$ref]) throw new LogicException('Référence fournisseur');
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
    $data['libelle'] = $materiel ? 'Maintenance · ECR-001' :
        ($ref === 'BC-00001' ? 'Pose · Impression grand format' : 'Impression · Pose de panneaux');
    $data['lignes'][0]['produit'] = $materiel;
    $data['tva'] = giTaux($materiel ? '0' : '17,5');
    if (giCreer($data, 'commande', $soc) !== 15) exit(1);
}
foreach (['', '101', '-1', '1e2', '18 %', '0.0001'] as $invalid) {
    try { giTaux($invalid); exit(1); } catch (RuntimeException $e) {}
}
try { giCreer($data, 'facture', $soc); exit(1); } catch (RuntimeException $e) {}
if ($db->commits !== 7 || $db->rollbacks !== 1) exit(1);
foreach (['devis'=>'propal', 'facture'=>'facture', 'commande'=>'commande_fournisseur'] as $nature=>$table) {
    $db = new FakeDB();
    $db->expectedTable = $table;
    $db->previous = 12;
    $data['reference'] = $nature === 'commande' ? 'BC-MAINT-000001' : 'BRD/2612-0001';
    $data['tva'] = $nature === 'commande' ? '0' : '18';
    foreach ([true, null] as $exists) {
        $db->exists = $exists;
        try { giCreer($data, $nature, $soc); exit(1); } catch (RuntimeException $e) {}
    }
    if ($db->updated || $db->rollbacks !== 2) exit(1);
    $db->exists = false;
    if (giCreer($data, $nature, $soc) !== 15 || !$db->updated || $db->commits !== 1) exit(1);
    if ($db->modele !== null) throw new LogicException('Modèle Dolibarr écrasé');
    $doc = giDocumentExistant($nature, $data['reference']);
    if ($doc->id !== 15 || $db->commits !== 1) exit(1);
    $db->documentId = 0;
    try { giDocumentExistant($nature, $data['reference']); exit(1); } catch (RuntimeException $e) {}
}
echo "Réimport après suppression, doublons et erreur de lecture OK\n";
echo "Demandes, branding, commandes fournisseurs, taux et contrôle HT OK\n";

require __DIR__.'/gestionintegral/class/actions_gestionintegral.class.php';
function dol_sanitizeFileName($ref) { return str_replace(['°', ':', '/'], '_', $ref); }
if (giReferenceTitre('N__JA_YM_2612-0157') !== 'N°:JA/YM/2612-0157') exit(1);
if (giReferenceTitre('AUTRE_2612-0157') !== 'AUTRE_2612-0157') exit(1);
class PdfDB {
    public $row;
    public $table = 'commande_fournisseur';
    public function query($sql) {
        if (strpos($sql, ' FROM llx_'.$this->table.' c WHERE c.rowid=157 AND c.entity=1') === false) {
            throw new LogicException($sql);
        }
        return true;
    }
    public function fetch_object($res) { return $this->row; }
    public function jdate($value) { return strtotime($value); }
}
$db = new PdfDB();
$hook = new ActionsGestionintegral($db);
$action = '';
$order = (object) ['element'=>'order_supplier', 'id'=>157, 'ref'=>'N__JA_YM_2612-0157'];
$hook->beforePDFCreation([], $order, $action, null);
if ($order->ref !== 'N__JA_YM_2612-0157') exit(1);
$db->row = (object) ['ref'=>'N°:JA/YM/2612-0157', 'date_commande'=>null];
$hook->beforePDFCreation([], $order, $action, null);
if ($order->ref !== $db->row->ref || isset($order->date_commande)) exit(1);
$hook->formDolBanner([], $order, $action, null);
if (strpos($hook->resprints, 'Date de commande : Non renseignée') === false) exit(1);
$db->row->date_commande = '2026-12-04 12:00:00';
$hook->beforePDFCreation([], $order, $action, null);
if (date('d/m/Y', $order->date_commande) !== '04/12/2026') exit(1);
$hook->formDolBanner([], $order, $action, null);
if (strpos($hook->resprints, 'Date de commande : 04/12/2026') === false) exit(1);
foreach (['order_supplier'=>'commande_fournisseur', 'facture'=>'facture', 'propal'=>'propal'] as $element=>$table) {
    $db->table = $table;
    foreach (['formDolBanner', 'beforePDFCreation'] as $method) {
        $doc = (object) ['element'=>$element, 'id'=>157, 'ref'=>'N__JA_YM_2612-0157'];
        $hook->$method([], $doc, $action, null);
        if ($doc->ref !== $db->row->ref || isset($doc->date_commande) !== ($element === 'order_supplier')) exit(1);
        $doc->ref = 'AUTRE_0157';
        $hook->$method([], $doc, $action, null);
        if ($doc->ref !== 'AUTRE_0157') exit(1);
    }
}
echo "Bandeaux et PDF des devis, factures et commandes OK\n";
$data = ['reference'=>'BC-00002', 'libelle'=>'Impression · Campagne',
    'lignes'=>[['description'=>'Format · Vinyle · Ville']]];
if (giRefFournisseur($data) !== 'Impression de vinyle') exit(1);
$data['lignes'] = [['type_impression'=>'vinyle']];
if (giRefFournisseur($data) !== 'Impression de vinyle') exit(1);
$data['lignes'][] = ['type_impression'=>'bache'];
if (giRefFournisseur($data) !== "Impression d'affiches") exit(1);
echo "Référence PDF, date de commande et vinyle OK\n";
if (giCorrectionMaintenance('BC-MAINT-000001', 'Maintenance') !== 'BC-MAINT-000001 · Maintenance') exit(1);
if (giCorrectionMaintenance('BC-MAINT-000002', 'BC-MAINT-000002 · Maintenance') !== null) exit(1);
if (giCorrectionMaintenance('BC-MAINT-000003', 'Réf. personnalisée') !== null) exit(1);
if (giCorrectionMaintenance('BC-00001', 'Maintenance') !== null) exit(1);

define('DOL_DOCUMENT_ROOT', __DIR__);
define('DOL_URL_ROOT', '/erp');
function newToken() { return 'test'; }
function giHtml($value) { return htmlspecialchars((string) $value, ENT_QUOTES, 'UTF-8'); }
$choix = ['commande'=>'Commande fournisseur'];
$achat = true;
$nature = 'commande';
$url = '/fourn/commande/card.php';
$ref = 'BC-MAINT-000001';
$existant = (object) ['id'=>3635, 'ref'=>'(PROV3635)', 'status'=>0, 'thirdparty'=>(object) ['name'=>'BFTD']];
$error = $taux = '';
$data = null;
ob_start();
require __DIR__.'/gestionintegral/import.php';
$html = ob_get_clean();
foreach (['/erp/fourn/commande/card.php?id=3635', '/erp/fourn/commande/list.php?search_ref=PROV3635', 'Brouillon ·'] as $expected) {
    if (strpos($html, $expected) === false) throw new RuntimeException($expected);
}
echo "Accès à la commande et recherche OK\n";
