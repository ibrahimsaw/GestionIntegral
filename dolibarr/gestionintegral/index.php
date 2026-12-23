<?php
require_once __DIR__.'/../../main.inc.php';
require_once DOL_DOCUMENT_ROOT.'/comm/propal/class/propal.class.php';
require_once DOL_DOCUMENT_ROOT.'/compta/facture/class/facture.class.php';
require_once DOL_DOCUMENT_ROOT.'/societe/class/societe.class.php';
require_once DOL_DOCUMENT_ROOT.'/fourn/class/fournisseur.commande.class.php';
require_once __DIR__.'/lib.php';

if (!isModEnabled('gestionintegral') || $user->socid || !$user->hasRight('gestionintegral', 'importer')
    || !$user->hasRight('societe', 'lire') || !$user->hasRight('societe', 'client', 'voir')
    || (int) $conf->entity !== (int) (getenv('GI_ENTITY') ?: 1)) {
    accessforbidden();
}
$choix = array();
if (isModEnabled('propal') && $user->hasRight('propal', 'creer')) $choix['devis'] = 'Devis';
if (isModEnabled('facture') && $user->hasRight('facture', 'creer')) $choix['facture'] = 'Facture';
if (isModEnabled('supplier_order')
    && ($user->hasRight('fournisseur', 'commande', 'lire') || $user->hasRight('supplier_order', 'lire'))
    && ($user->hasRight('fournisseur', 'commande', 'creer') || $user->hasRight('supplier_order', 'creer'))) {
    $choix['commande'] = 'Commande fournisseur';
}
if (!$choix) accessforbidden();
$taux = trim(GETPOST('taux', 'alphanohtml'));
$nature = GETPOST('nature', 'alpha') ?: array_key_first($choix);
$ref = strtoupper(trim(GETPOST('demande', 'alphanohtml')));
$data = null;
$existant = null;
$error = '';
$lecture = $_SERVER['REQUEST_METHOD'] === 'GET' && GETPOSTINT('apercugi') === 1;
if ($_SERVER['REQUEST_METHOD'] === 'POST' || $lecture) {
    if (!isset($choix[$nature]) || (!$lecture && (!currentToken()
        || !hash_equals(currentToken(), GETPOST('token', 'alphanohtml'))))) accessforbidden();
    try {
        $achat = giFournisseur($ref);
        if ($achat !== ($nature === 'commande')) {
            throw new RuntimeException($achat ? 'Sélectionnez Commande fournisseur pour cette fiche.'
                : 'Sélectionnez Devis ou Facture pour cette demande client.');
        }
        $operation = $lecture ? 'chercherpdf' : GETPOST('action', 'alpha');
        $url = $achat ? '/fourn/commande/card.php' : ($nature === 'devis' ? '/comm/propal/card.php' : '/compta/facture/card.php');
        if (in_array($operation, ['chercherpdf', 'regenerer'], true)) {
            if (!$achat && !$user->hasRight($nature === 'devis' ? 'propal' : 'facture', 'lire')) accessforbidden();
            $doc = giDocumentExistant($nature, $ref);
            $correction = $achat ? giCorrectionMaintenance($ref, $doc->ref_supplier) : null;
            $empreinte = hash('sha256', json_encode([$nature, $ref, $doc->id, $doc->ref,
                $doc->socid, $doc->total_ht, $doc->model_pdf, $doc->status, $doc->tms ?? null,
                $doc->ref_supplier ?? null]));
            if ($operation === 'regenerer') {
                $attendu = $_SESSION['gi_pdf'] ?? '';
                unset($_SESSION['gi_pdf']);
                if (!hash_equals($empreinte, $attendu)) {
                    throw new RuntimeException('Document modifié. Recherchez à nouveau le PDF.');
                }
                if ($correction !== null && GETPOSTINT('corrigerref') === 1) {
                    if ($doc->setValueFrom('ref_supplier', $correction, '', null, 'text', '', $user, 'ORDER_SUPPLIER_MODIFY') < 0) {
                        throw new RuntimeException('Dolibarr a refusé la modification de la référence fournisseur.');
                    }
                    $doc->ref_supplier = $correction;
                }
                $pdf = giRegenererPdf($doc, $nature);
                $nom = 'GI-'.$nature.'-'.str_replace('/', '-', $ref).'.pdf';
                while (ob_get_level() > 0 && ob_end_clean()) {}
                header('Content-Type: application/pdf');
                header('Content-Disposition: attachment; filename="'.$nom.'"');
                header('Cache-Control: private, no-store');
                header('X-Content-Type-Options: nosniff');
                echo $pdf;
                exit;
            }
            $_SESSION['gi_pdf'] = $empreinte;
            $existant = $doc;
        } else {
            $taux = giTaux($taux);
            $payload = giLire($ref);
            $payload['tva'] = $taux;
            $role = $achat ? 'fournisseur' : 'client';
            $soc = new Societe($db);
            if ($soc->fetch((int) $payload[$role.'_id']) <= 0 || !$soc->status
                || ($achat ? !$soc->fournisseur : !in_array((int) $soc->client, array(1, 3), true))
                || (int) $soc->entity !== (int) $conf->entity
                || trim((string) $soc->{'code_'.$role}) !== $payload['code_'.$role]
                || trim($soc->name) !== $payload[$role]) {
                throw new RuntimeException('Tiers non reconnu ou modifié. Actualisez l’annuaire et vérifiez le lien.');
            }
            if ($achat) $payload['ref_fournisseur'] = giRefFournisseur($payload);
            $empreinte = hash('sha256', $nature.json_encode($payload));
            if ($operation === 'creer') {
                $attendu = $_SESSION['gi_apercu'] ?? '';
                unset($_SESSION['gi_apercu']);
                if (!hash_equals($empreinte, $attendu)) {
                    throw new RuntimeException('Aperçu absent ou demande modifiée. Rechargez la référence.');
                }
                $id = giCreer($payload, $nature, $soc);
                header('Location: '.DOL_URL_ROOT.$url.'?id='.$id);
                exit;
            }
            $_SESSION['gi_apercu'] = $empreinte;
            $data = $payload;
        }
    } catch (Throwable $e) {
        $error = get_class($e) === 'RuntimeException' ? $e->getMessage() : 'Erreur interne. Vérifiez la configuration du module.';
    }
}
llxHeader('', 'GestionIntegral');
function giHtml($value) { return htmlspecialchars((string) $value, ENT_QUOTES, 'UTF-8'); }
require __DIR__.'/import.php';
llxFooter();
$db->close();
