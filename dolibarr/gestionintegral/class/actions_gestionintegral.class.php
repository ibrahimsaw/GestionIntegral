<?php
class ActionsGestionintegral
{
    private $db;
    public $error = '';
    public $errors = array();
    public $results = array();
    public $resprints = '';

    public function __construct($db)
    {
        $this->db = $db;
    }

    public function beforePDFCreation($parameters, &$object, &$action, $hookmanager)
    {
        return $this->restaurerEntete($object);
    }

    // Dolibarr 20 transmet le générateur comme objet et la pièce dans les paramètres.
    public function afterPDFCreation($parameters, &$object, &$action, $hookmanager)
    {
        global $conf;
        static $active = false;
        if ($active || !is_object($object) || empty($parameters['file'])
            || empty($parameters['outputlangs']) || (int) $conf->entity !== (int) (getenv('GI_ENTITY') ?: 1)) return 0;
        // Uniquement les classes natives exactes, jamais leurs dérivés ou les modèles GI.
        $types = ['pdf_muscadet'=>'commande', 'pdf_azur'=>'devis', 'pdf_crabe'=>'facture'];
        $nature = $types[get_class($object)] ?? null;
        $doc = $parameters['object'] ?? null;
        if (!$nature || empty($doc->id) || (int) ($doc->entity ?? 0) !== (int) $conf->entity) return 0;

        // Le hook ne reçoit pas les options de masquage. Les reprendre de l'appel
        // natif ou conserver le PDF initial si cet appel ne peut pas être identifié.
        $args = null;
        foreach (debug_backtrace(DEBUG_BACKTRACE_PROVIDE_OBJECT, 8) as $frame) {
            if (($frame['object'] ?? null) === $object && $frame['function'] === 'write_file'
                && ($frame['args'][0] ?? null) === $doc) {
                $args = $frame['args'];
                break;
            }
        }
        if ($args === null) return 0;
        $sql = 'SELECT demande FROM '.MAIN_DB_PREFIX.'gi_import WHERE entity='.(int) $conf->entity
            ." AND nature='".$nature."' AND document_id=".(int) $doc->id;
        $res = $this->db->query($sql);
        if (!$res || !$this->db->fetch_object($res)) return 0;
        $active = true;
        try {
            require_once dirname(__DIR__).'/lib.php';
            list(, $dir, $name) = giModelePdf($nature);
            require_once dirname(__DIR__).'/core/modules/'.$dir.'/doc/pdf_'.$name.'.modules.php';
            $class = 'pdf_'.$name;
            $model = new $class($this->db);
            $copy = clone $doc;
            if ($model->write_file($copy, $parameters['outputlangs'], $args[2] ?? '',
                $args[3] ?? 0, $args[4] ?? 0, $args[5] ?? 0) <= 0
                || ($model->result['fullpath'] ?? '') !== $parameters['file']) {
                throw new RuntimeException('Sortie PDF inattendue');
            }
        } catch (Throwable $e) {
            dol_syslog('GestionIntegral PDF '.$nature.' #'.(int) $doc->id.' : '.$e->getMessage(), LOG_ERR);
            setEventMessages('La génération du PDF GestionIntegral a échoué. Vérifiez le fichier avant envoi.', null, 'warnings');
        } finally {
            $active = false;
        }
        return 0;
    }

    public function formDolBanner($parameters, &$object, &$action, $hookmanager)
    {
        global $conf, $user;
        $this->resprints = '';
        $this->restaurerEntete($object);
        if (($object->element ?? '') === 'order_supplier' && !empty($object->id)
            && (int) $conf->entity === (int) (getenv('GI_ENTITY') ?: 1)
            && empty($object->methode_commande_id)) {
            $date = !empty($object->date_commande) ? dol_print_date($object->date_commande, 'day') : 'Non renseignée';
            $this->resprints = '<div class="refidno">Date de commande : '.dol_escape_htmltag($date).'</div>';
        }
        $types = ['order_supplier'=>'commande', 'propal'=>'devis', 'facture'=>'facture'];
        $type = $types[$object->element ?? ''] ?? '';
        if ($type && !empty($object->id) && !empty($user->id) && empty($user->socid)
            && (int) $conf->entity === (int) (getenv('GI_ENTITY') ?: 1)
            && $user->hasRight('gestionintegral', 'importer')) {
            $sql = 'SELECT demande FROM '.MAIN_DB_PREFIX.'gi_import WHERE entity='.(int) $conf->entity
                ." AND nature='".$type."' AND document_id=".(int) $object->id;
            $res = $this->db->query($sql);
            if ($res && ($row = $this->db->fetch_object($res))) {
                $url = DOL_URL_ROOT.'/custom/gestionintegral/index.php?'.http_build_query([
                    'nature'=>$type, 'demande'=>$row->demande, 'apercugi'=>1
                ]);
                $this->resprints .= '<div class="refidno"><a href="'.htmlspecialchars($url, ENT_QUOTES, 'UTF-8')
                    .'">PDF GestionIntegral</a></div>';
            }
        }
        return 0;
    }

    private function restaurerEntete($object)
    {
        global $conf;
        $tables = ['order_supplier'=>'commande_fournisseur', 'propal'=>'propal', 'facture'=>'facture'];
        $element = $object->element ?? '';
        if (!isset($tables[$element]) || empty($object->id) || empty($object->ref)
            || (int) $conf->entity !== (int) (getenv('GI_ENTITY') ?: 1)) return 0;
        $commande = $element === 'order_supplier';
        if (strpos($object->ref, '_') === false && (!$commande || !empty($object->date_commande))) return 0;

        // Une référence de fichier peut perdre plusieurs caractères distincts.
        // Seule la référence officielle permet de les restituer sans ambiguïté.
        $sql = 'SELECT c.ref'.($commande ? ', c.date_commande' : '')
            .' FROM '.MAIN_DB_PREFIX.$tables[$element].' c'
            .' WHERE c.rowid='.(int) $object->id.' AND c.entity='.(int) $conf->entity;
        $res = $this->db->query($sql);
        if (!$res || !($row = $this->db->fetch_object($res))) return 0;
        if ($object->ref !== $row->ref && $object->ref !== dol_sanitizeFileName($row->ref)) return 0;
        $object->ref = $row->ref;
        if ($commande && empty($object->date_commande) && !empty($row->date_commande)) {
            $object->date_commande = $this->db->jdate($row->date_commande);
        }
        return 0;
    }
}
