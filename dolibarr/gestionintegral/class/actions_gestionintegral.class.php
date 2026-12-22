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

    public function formDolBanner($parameters, &$object, &$action, $hookmanager)
    {
        global $conf;
        $this->resprints = '';
        $this->restaurerEntete($object);
        if (($object->element ?? '') === 'order_supplier' && !empty($object->id)
            && (int) $conf->entity === (int) (getenv('GI_ENTITY') ?: 1)
            && empty($object->methode_commande_id)) {
            $date = !empty($object->date_commande) ? dol_print_date($object->date_commande, 'day') : 'Non renseignée';
            $this->resprints = '<div class="refidno">Date de commande : '.dol_escape_htmltag($date).'</div>';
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
