<?php
function giFournisseur($reference)
{
    if (preg_match('~^BC-(?:[0-9]{5,18}|MAINT-[0-9]{6,18})$~D', $reference)) return true;
    if (preg_match('~^(?:DEM-[0-9]{4}-[A-Z0-9]{6}|[A-Z0-9_-]+/[0-9]{4}-[0-9]{4,12})$~D', $reference)) return false;
    throw new RuntimeException('Référence attendue : DEM-2026-A3F9K2, BRD/2612-0001, BC-00001 ou BC-MAINT-000001.');
}

function giTaux($valeur)
{
    $taux = str_replace(',', '.', trim((string) $valeur));
    if (!preg_match('/^[0-9]{1,3}(?:[.][0-9]{1,3})?$/D', $taux) || (float) $taux > 100) {
        throw new RuntimeException('Saisissez un taux de TVA entre 0 et 100, par exemple 0 ou 17,5.');
    }
    return $taux;
}

function giLibelle($data)
{
    return $data['libelle'] ?? ($data['campagne'].' · '.$data['debut'].' au '.$data['fin']);
}

function giRefFournisseur($data)
{
    if (strpos($data['reference'], 'BC-MAINT-') === 0) return $data['reference'].' · Maintenance';
    // GI 1.1.0 place la nature avant le nom de la campagne.
    $nature = trim(explode(' · ', $data['libelle'] ?? '', 2)[0]);
    if ($nature === 'Pose') return "Pose d'affiches";
    if ($nature === 'Impression') {
        $types = array();
        foreach ($data['lignes'] as $ligne) {
            $type = $ligne['type_impression'] ?? null;
            // Anciennes versions GI : le type est un élément séparé du descriptif.
            if ($type === null) {
                $details = explode(' · ', $ligne['description']);
                $type = in_array('Vinyle', $details, true) ? 'vinyle' : '';
            }
            $types[$type] = true;
        }
        if (count($types) === 1 && isset($types['vinyle'])) return 'Impression de vinyle';
        return "Impression d'affiches";
    }
    throw new RuntimeException('Nature de la fiche inconnue. Vérifiez la prestation dans GestionIntegral.');
}

function giLire($reference)
{
    $achat = giFournisseur($reference);
    $secret = (string) getenv('GI_DEMANDES_SECRET');
    if (strlen($secret) < 32 || !function_exists('curl_init')) {
        throw new RuntimeException('Vérifiez le secret GI_DEMANDES_SECRET et PHP cURL sur le serveur Dolibarr.');
    }
    $time = time();
    $signature = hash_hmac('sha256', $time.':'.$reference, $secret);
    $url = 'https://integralcarte.regies.tech/gestion/integrations/dolibarr/demandes/'.$reference.'/';
    $ch = curl_init($url);
    curl_setopt_array($ch, array(CURLOPT_RETURNTRANSFER=>true, CURLOPT_FOLLOWLOCATION=>false,
        CURLOPT_CONNECTTIMEOUT=>5, CURLOPT_TIMEOUT=>20, CURLOPT_SSL_VERIFYPEER=>true,
        CURLOPT_SSL_VERIFYHOST=>2, CURLOPT_HTTPHEADER=>array('Accept: application/json',
        'X-GI-Time: '.$time, 'X-GI-Signature: '.$signature)));
    $data = json_decode((string) curl_exec($ch), true);
    $status = curl_getinfo($ch, CURLINFO_HTTP_CODE);
    curl_close($ch);
    if ($status !== 200 || !is_array($data) || ($data['reference'] ?? '') !== $reference
        || empty($data['lignes']) || empty($data[$achat ? 'fournisseur_id' : 'client_id'])) {
        throw new RuntimeException($data['erreur'] ?? 'GestionIntegral indisponible ou réponse invalide (HTTP '.$status.').');
    }
    return $data;
}

function giReserverImport($db, $table, $where, $entity, $ref, $nature)
{
    // Garder le verrou jusqu’à l’enregistrement du nouvel identifiant.
    $res = $db->query("SELECT document_id FROM ".$table." WHERE ".$where." FOR UPDATE");
    if (!$res) throw new RuntimeException('Registre des imports inaccessible. Vérifiez la table gi_import.');
    if ((int) $db->num_rows($res) === 0) {
        $sql = "INSERT INTO ".$table." (entity, demande, nature) VALUES (".$entity.", '".$db->escape($ref)."', '".$db->escape($nature)."')";
        if (!$db->query($sql)) {
            throw new RuntimeException('Réservation impossible. Vérifiez les imports en cours et le registre gi_import.');
        }
        return;
    }
    $row = $db->fetch_object($res);
    $id = (int) ($row->document_id ?? 0);
    if ($id <= 0) throw new RuntimeException('Import incomplet. Faites vérifier le registre avant de recommencer.');

    // Une absence de droits ou une erreur de lecture ne prouve pas une suppression.
    $tables = ['devis'=>'propal', 'facture'=>'facture', 'commande'=>'commande_fournisseur'];
    $res = $db->query('SELECT rowid FROM '.MAIN_DB_PREFIX.$tables[$nature].' WHERE rowid='.$id.' FOR UPDATE');
    if (!$res) throw new RuntimeException('Impossible de vérifier le document précédent. Import suspendu.');
    if ($db->num_rows($res) !== 0) {
        throw new RuntimeException('Un document de ce type existe déjà pour '.$ref.' (ID '.$id.'). Ouvrez-le dans Dolibarr.');
    }
    // Le document a disparu. Réutiliser sa ligne sans effacer le registre.
}

function giReferenceTitre($ref)
{
    // Masque Integral uniquement. Conserver les autres références et le nom du fichier.
    return preg_replace('~^N__JA_YM_([0-9]{4}-[0-9]{4,})$~D', 'N°:JA/YM/$1', $ref);
}

function giModelePdf($nature)
{
    $modeles = [
        'commande'=>['commande_fournisseur', 'supplier_order', 'giachat'],
        'devis'=>['propal', 'propale', 'gidevis'],
        'facture'=>['facture', 'facture', 'gifac'],
    ];
    if (!isset($modeles[$nature])) throw new RuntimeException('Type de document inconnu.');
    return $modeles[$nature];
}

function giDocumentExistant($nature, $ref)
{
    global $db, $conf;
    if (giFournisseur($ref) !== ($nature === 'commande')) {
        throw new RuntimeException('Vérifiez le type de document et la référence GI.');
    }
    list($table) = giModelePdf($nature);
    $sql = 'SELECT d.rowid FROM '.MAIN_DB_PREFIX.'gi_import i INNER JOIN '.MAIN_DB_PREFIX.$table
        .' d ON d.rowid=i.document_id AND d.entity=i.entity WHERE i.entity='.(int) $conf->entity
        ." AND i.nature='".$db->escape($nature)."' AND i.demande='".$db->escape($ref)."'";
    $res = $db->query($sql);
    if (!$res) throw new RuntimeException('Impossible de consulter le registre des imports.');
    $row = $db->fetch_object($res);
    if (!$row) throw new RuntimeException('Aucun document importé pour cette référence et ce type.');
    $doc = $nature === 'commande' ? new CommandeFournisseur($db) :
        ($nature === 'facture' ? new Facture($db) : new Propal($db));
    if ($doc->fetch((int) $row->rowid) <= 0 || (int) $doc->entity !== (int) $conf->entity
        || $doc->fetch_thirdparty() <= 0) {
        throw new RuntimeException('Document ou tiers indisponible.');
    }
    return $doc;
}

function giCorrectionMaintenance($ref, $actuelle)
{
    if (!preg_match('/^BC-MAINT-[0-9]{6,18}$/D', $ref)
        || !in_array(trim((string) $actuelle), ['', 'Maintenance', $ref], true)) return null;
    return giRefFournisseur(['reference'=>$ref]);
}

function giRegenererPdf($doc, $nature)
{
    global $db, $langs, $conf;
    list($table, $dossier, $modele) = giModelePdf($nature);
    require_once __DIR__.'/core/modules/'.$dossier.'/doc/pdf_'.$modele.'.modules.php';
    $classe = 'pdf_'.$modele;
    $generateur = new $classe($db);
    $langue = $langs;
    if (getDolGlobalInt('MAIN_MULTILANGS', 0) && !empty($doc->thirdparty->default_lang)) {
        $langue = new Translate('', $conf);
        $langue->setDefaultLang($doc->thirdparty->default_lang);
    }
    if ($generateur->write_file($doc, $langue) <= 0) {
        throw new RuntimeException('Génération du PDF impossible. Vérifiez les droits du dossier Documents.');
    }
    // Le rendu ponctuel GI ne doit pas changer le modèle de validation Dolibarr.
    $chemin = $generateur->result['fullpath'] ?? '';
    if (!$chemin || !is_file($chemin) || !is_readable($chemin)) {
        throw new RuntimeException('Fichier PDF GestionIntegral introuvable après génération.');
    }
    $pdf = file_get_contents($chemin);
    if ($pdf === false || strncmp($pdf, '%PDF-', 5) !== 0) {
        throw new RuntimeException('Le fichier produit est illisible. Vérifiez le dossier Documents.');
    }
    return $pdf;
}

function giCreer($data, $nature, $soc)
{
    global $db, $user, $conf;
    $facture = $nature === 'facture';
    $ref = $data['reference'];
    $achat = giFournisseur($ref);
    if (($achat && $nature !== 'commande') || (!$achat && !in_array($nature, ['devis', 'facture'], true))) {
        throw new RuntimeException('Document incompatible avec cette référence.');
    }
    $tva = (float) giTaux($data['tva'] ?? '');
    $table = MAIN_DB_PREFIX.'gi_import';
    $entity = (int) $conf->entity;
    $where = "entity=".$entity." AND demande='".$db->escape($ref)."' AND nature='".$db->escape($nature)."'";
    $db->begin();
    try {
        giReserverImport($db, $table, $where, $entity, $ref, $nature);
        $doc = $achat ? new CommandeFournisseur($db) : ($facture ? new Facture($db) : new Propal($db));
        $doc->socid = (int) $soc->id;
        $doc->date = dol_now();
        $doc->note_public = dol_escape_htmltag($ref.' · '.giLibelle($data));
        if ($achat) {
            $doc->ref_supplier = giRefFournisseur($data);
            $doc->cond_reglement_id = (int) $soc->cond_reglement_supplier_id;
            $doc->mode_reglement_id = (int) $soc->mode_reglement_supplier_id;
        } else {
            $doc->ref_ext = $ref;
            $doc->ref_client = $ref;
            $doc->ref_customer = $ref;
            $doc->cond_reglement_id = (int) $soc->cond_reglement_id;
            $doc->mode_reglement_id = (int) $soc->mode_reglement_id;
            if ($facture) {
                $doc->type = Facture::TYPE_STANDARD;
            } else {
                $doc->duree_validite = getDolGlobalInt('PROPALE_VALIDITY_DURATION', 30);
            }
        }
        $id = $doc->create($user);
        if ($id <= 0 || $doc->fetch($id) <= 0) {
            throw new RuntimeException('Création refusée. Vérifiez le tiers et les paramètres commerciaux.');
        }
        foreach ($data['lignes'] as $ligne) {
            $desc = dol_escape_htmltag($ligne['description']);
            $pu = (float) $ligne['pu_ht'];
            $qty = (float) $ligne['quantite'];
            if ($achat) {
                $type = empty($ligne['produit']) ? 1 : 0;
                $result = $doc->addline($desc, $pu, $qty, $tva, 0, 0, 0, 0, '', 0, 'HT', 0, $type);
            } elseif ($facture) {
                $result = $doc->addline($desc, $pu, $qty, $tva, 0, 0, 0, 0, '', '', 0, 0, 0, 'HT', 0, 1);
            } else {
                $result = $doc->addline($desc, $pu, $qty, $tva, 0, 0, 0, 0, 'HT', 0, 0, 1);
            }
            if ($result <= 0) throw new RuntimeException('Ligne refusée par Dolibarr. Import annulé.');
        }
        if ($doc->fetch($id) <= 0 || abs((float) $doc->total_ht - (float) $data['total_ht']) > 0.004
            || !$db->query('UPDATE '.$table.' SET document_id='.(int) $id.' WHERE '.$where)) {
            throw new RuntimeException('Écart de total HT ou erreur de sauvegarde. Import annulé.');
        }
        $db->commit();
        return (int) $id;
    } catch (Throwable $e) {
        $db->rollback();
        throw $e;
    }
}
