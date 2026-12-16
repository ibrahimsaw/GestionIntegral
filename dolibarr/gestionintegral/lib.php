<?php
function giLire($reference)
{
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
        || empty($data['lignes']) || empty($data['client_id'])) {
        throw new RuntimeException($data['erreur'] ?? 'GestionIntegral indisponible ou réponse invalide (HTTP '.$status.').');
    }
    return $data;
}

function giCreer($data, $nature, $soc)
{
    global $db, $user, $conf;
    $facture = $nature === 'facture';
    $ref = $data['reference'];
    $table = MAIN_DB_PREFIX.'gi_import';
    $entity = (int) $conf->entity;
    $where = "entity=".$entity." AND demande='".$db->escape($ref)."' AND nature='".$db->escape($nature)."'";
    $db->begin();
    try {
        $sql = "INSERT INTO ".$table." (entity, demande, nature) VALUES (".$entity.", '".$db->escape($ref)."', '".$db->escape($nature)."')";
        if (!$db->query($sql)) {
            throw new RuntimeException('Import impossible. Vérifiez si un document existe déjà pour cette demande.');
        }
        $doc = $facture ? new Facture($db) : new Propal($db);
        $doc->socid = (int) $soc->id;
        $doc->date = dol_now();
        $doc->ref_ext = $ref;
        $doc->ref_client = $ref;
        $doc->ref_customer = $ref;
        $doc->cond_reglement_id = (int) $soc->cond_reglement_id;
        $doc->mode_reglement_id = (int) $soc->mode_reglement_id;
        $doc->note_public = dol_escape_htmltag($ref.' · '.$data['campagne'].' · '.$data['debut'].' au '.$data['fin']);
        if ($facture) {
            $doc->type = Facture::TYPE_STANDARD;
        } else {
            $doc->duree_validite = getDolGlobalInt('PROPALE_VALIDITY_DURATION', 30);
        }
        $id = $doc->create($user);
        if ($id <= 0 || $doc->fetch($id) <= 0) {
            throw new RuntimeException('Création refusée. Vérifiez le tiers et les paramètres commerciaux.');
        }
        foreach ($data['lignes'] as $ligne) {
            $desc = dol_escape_htmltag($ligne['description']);
            $pu = (float) $ligne['pu_ht'];
            $qty = (float) $ligne['quantite'];
            $tva = (float) $data['tva'];
            $result = $facture
                ? $doc->addline($desc, $pu, $qty, $tva, 0, 0, 0, 0, '', '', 0, 0, 0, 'HT', 0, 1)
                : $doc->addline($desc, $pu, $qty, $tva, 0, 0, 0, 0, 'HT', 0, 0, 1);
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
