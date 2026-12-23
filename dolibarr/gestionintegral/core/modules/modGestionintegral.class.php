<?php
require_once DOL_DOCUMENT_ROOT.'/core/modules/DolibarrModules.class.php';

class modGestionintegral extends DolibarrModules
{
    public function __construct($db)
    {
        global $conf;
        $this->db = $db;
        $this->numero = 506842;
        $this->rights_class = 'gestionintegral';
        $this->family = 'interface';
        $this->name = 'Gestionintegral';
        $this->description = 'Créer des brouillons de devis, factures et commandes fournisseurs depuis GestionIntegral';
        $this->version = '1.1.12';
        $this->module_parts = array('models'=>1, 'hooks'=>array('pdfgeneration', 'ordersuppliercard', 'propalcard', 'invoicecard'));
        $this->const_name = 'MAIN_MODULE_GESTIONINTEGRAL';
        $this->picto = 'propal';
        $this->phpmin = array(7, 4);
        $this->need_dolibarr_version = array(20, 0);
        $this->depends = array('modSociete');
        $this->rights = array();
        $this->rights[0] = array(506843, 'Importer les demandes GestionIntegral', '', 0, 'importer');
        $this->menu = array(array(
            'fk_menu'=>'', 'type'=>'top', 'titre'=>'GestionIntegral',
            'mainmenu'=>'gestionintegral', 'leftmenu'=>'', 'url'=>'/gestionintegral/index.php',
            'langs'=>'', 'position'=>1050, 'enabled'=>'isModEnabled("gestionintegral")',
            'perms'=>'$user->hasRight("gestionintegral", "importer")', 'target'=>'', 'user'=>0
        ));
    }

    public function init($options = '')
    {
        if ($this->_load_tables('/gestionintegral/sql/') < 0) return -1;
        return $this->_init(array(), $options);
    }

    public function remove($options = '')
    {
        return $this->_remove(array(), $options);
    }
}
