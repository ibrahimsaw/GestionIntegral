<?php
require_once __DIR__.'/../../main.inc.php';
require_once DOL_DOCUMENT_ROOT.'/comm/propal/class/propal.class.php';
require_once DOL_DOCUMENT_ROOT.'/compta/facture/class/facture.class.php';
require_once DOL_DOCUMENT_ROOT.'/societe/class/societe.class.php';
require_once __DIR__.'/lib.php';

if (!isModEnabled('gestionintegral') || $user->socid || !$user->hasRight('gestionintegral', 'importer')
    || !$user->hasRight('societe', 'lire') || !$user->hasRight('societe', 'client', 'voir')
    || (int) $conf->entity !== (int) (getenv('GI_ENTITY') ?: 1)) {
    accessforbidden();
}
$choix = array();
if (isModEnabled('propal') && $user->hasRight('propal', 'creer')) $choix['devis'] = 'Devis';
if (isModEnabled('facture') && $user->hasRight('facture', 'creer')) $choix['facture'] = 'Facture';
if (!$choix) accessforbidden();
$nature = GETPOST('nature', 'alpha') ?: array_key_first($choix);
$ref = strtoupper(trim(GETPOST('demande', 'alphanohtml')));
$data = null;
$error = '';
if ($_SERVER['REQUEST_METHOD'] === 'POST') {
    if (!isset($choix[$nature]) || !currentToken()
        || !hash_equals(currentToken(), GETPOST('token', 'alphanohtml'))) accessforbidden();
    try {
        if (!preg_match('/^DEM-[0-9]{4}-[A-Z0-9]{6}$/D', $ref)) {
            throw new RuntimeException('Référence attendue au format DEM-2026-A3F9K2.');
        }
        $payload = giLire($ref);
        $soc = new Societe($db);
        if ($soc->fetch((int) $payload['client_id']) <= 0 || !$soc->status
            || !in_array((int) $soc->client, array(1, 3), true)
            || (int) $soc->entity !== (int) $conf->entity
            || trim((string) $soc->code_client) !== $payload['code_client']
            || trim($soc->name) !== $payload['client']) {
            throw new RuntimeException('Client non reconnu ou modifié. Actualisez l’annuaire et vérifiez le lien.');
        }
        $empreinte = hash('sha256', $nature.json_encode($payload));
        if (GETPOST('action', 'alpha') === 'creer') {
            $attendu = $_SESSION['gi_apercu'] ?? '';
            unset($_SESSION['gi_apercu']);
            if (!hash_equals($empreinte, $attendu)) {
                throw new RuntimeException('Aperçu absent ou demande modifiée. Rechargez la référence.');
            }
            $id = giCreer($payload, $nature, $soc);
            $url = $nature === 'devis' ? '/comm/propal/card.php' : '/compta/facture/card.php';
            header('Location: '.DOL_URL_ROOT.$url.'?id='.$id);
            exit;
        }
        $_SESSION['gi_apercu'] = $empreinte;
        $data = $payload;
    } catch (Throwable $e) {
        $error = get_class($e) === 'RuntimeException' ? $e->getMessage() : 'Erreur interne. Vérifiez la configuration du module.';
    }
}
llxHeader('', 'GestionIntegral');
print load_fiche_titre('Importer une demande GestionIntegral');
function giHtml($value) { return htmlspecialchars((string) $value, ENT_QUOTES, 'UTF-8'); }
?>
<form method="post">
<input type="hidden" name="token" value="<?= giHtml(newToken()) ?>">
<label>Référence <input required name="demande" maxlength="50" placeholder="DEM-2026-A3F9K2" value="<?= giHtml($ref) ?>"></label>
<select name="nature">
<?php foreach ($choix as $key=>$label) { ?>
<option value="<?= $key ?>" <?= $nature === $key ? 'selected' : '' ?>><?= $label ?></option>
<?php } ?>
</select>
<button class="button" name="action" value="lire">Charger la demande</button>
</form>
<?php if ($error) { ?><p class="error"><?= giHtml($error) ?></p><?php } ?>
<?php if ($data) { ?>
<h2><?= giHtml($data['client']) ?> · <?= giHtml($data['code_client']) ?></h2>
<p><?= giHtml($data['campagne']) ?> · <?= giHtml($data['debut']) ?> au <?= giHtml($data['fin']) ?></p>
<table class="liste centpercent"><tr class="liste_titre"><th>Prestation</th><th>Quantité</th><th>PU net HT</th><th>Total HT</th></tr>
<?php foreach ($data['lignes'] as $line) { ?>
<tr class="oddeven"><td><?= giHtml($line['description']) ?></td><td><?= giHtml($line['quantite']) ?></td>
<td><?= price($line['pu_ht']) ?></td><td><?= price($line['total_ht']) ?></td></tr>
<?php } ?>
</table>
<p>Total HT <strong><?= price($data['total_ht']) ?> <?= giHtml($conf->currency) ?></strong> · TVA <?= giHtml($data['tva']) ?> %</p>
<p>Vérifiez les documents existants avant confirmation. Si un devis a déjà été accepté, utilisez sa conversion native pour le facturer.</p>
<form method="post">
<input type="hidden" name="token" value="<?= giHtml(newToken()) ?>">
<input type="hidden" name="nature" value="<?= $nature ?>">
<input type="hidden" name="demande" value="<?= giHtml($ref) ?>">
<button class="button" name="action" value="creer">Créer le brouillon · <?= $choix[$nature] ?> <?= giHtml($ref) ?></button>
</form>
<?php }
llxFooter();
$db->close();
