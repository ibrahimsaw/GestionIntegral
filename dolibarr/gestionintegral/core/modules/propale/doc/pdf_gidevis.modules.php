<?php
/* Copyright (C) 2004-2014 Laurent Destailleur  <eldy@users.sourceforge.net>
 * Copyright (C) 2005-2012 Regis Houssin        <regis.houssin@inodbox.com>
 * Copyright (C) 2008      Raphael Bertrand     <raphael.bertrand@resultic.fr>
 * Copyright (C) 2010-2015 Juanjo Menent        <jmenent@2byte.es>
 * Copyright (C) 2012      Christophe Battarel  <christophe.battarel@altairis.fr>
 * Copyright (C) 2012      Cedric Salvador      <csalvador@gpcsolutions.fr>
 * Copyright (C) 2015      Marcos García        <marcosgdf@gmail.com>
 * Copyright (C) 2017-2018 Ferran Marcet        <fmarcet@2byte.es>
 * Copyright (C) 2018-2024  Frédéric France      <frederic.france@free.fr>
 * Copyright (C) 2019      Pierre Ardoin        <mapiolca@me.com>
 * Copyright (C) 2024       MDW                         <mdeweerd@users.noreply.github.com>
 *
 * This program is free software; you can redistribute it and/or modify
 * it under the terms of the GNU General Public License as published by
 * the Free Software Foundation; either version 3 of the License, or
 * (at your option) any later version.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 * GNU General Public License for more details.
 *
 * You should have received a copy of the GNU General Public License
 * along with this program. If not, see <https://www.gnu.org/licenses/>.
 * or see https://www.gnu.org/
 */
// GestionIntegral, 2026-12-22. En-tête adapté du modèle azur de Dolibarr 20.0.2.
// https://github.com/Dolibarr/dolibarr/blob/20.0.2/htdocs/core/modules/propale/doc/pdf_azur.modules.php
require_once dirname(__DIR__, 4).'/lib.php';
require_once DOL_DOCUMENT_ROOT.'/core/modules/propale/doc/pdf_azur.modules.php';

class pdf_gidevis extends pdf_azur
{
    public function __construct($db)
    {
        parent::__construct($db);
        $this->name = 'gidevis';
        $this->description = 'GestionIntegral · Devis avec en-tête adaptatif';
    }

    protected function _pagehead(&$pdf, $object, $showaddress, $outputlangs, $outputlangsbis = null)
    {
        global $conf, $langs;

        $ltrdirection = 'L';
        if ($outputlangs->trans("DIRECTION") == 'rtl') {
            $ltrdirection = 'R';
        }

        // Load traductions files required by page
        $outputlangs->loadLangs(array("main", "propal", "companies", "bills"));

        $default_font_size = pdf_getPDFFontSize($outputlangs);

        pdf_pagehead($pdf, $outputlangs, $this->page_hauteur);

        $pdf->SetTextColor(0, 0, 60);
        $pdf->SetFont('', 'B', $default_font_size + 3);

        $w = 100;

        $posy = $this->marge_haute;
        $posx = $this->page_largeur - $this->marge_droite - $w;

        $pdf->SetXY($this->marge_gauche, $posy);

        // Logo
        if (!getDolGlobalInt('PDF_DISABLE_MYCOMPANY_LOGO')) {
            if ($this->emetteur->logo) {
                $logodir = $conf->mycompany->dir_output;
                if (!empty($conf->mycompany->multidir_output[$object->entity])) {
                    $logodir = $conf->mycompany->multidir_output[$object->entity];
                }
                if (!getDolGlobalInt('MAIN_PDF_USE_LARGE_LOGO')) {
                    $logo = $logodir.'/logos/thumbs/'.$this->emetteur->logo_small;
                } else {
                    $logo = $logodir.'/logos/'.$this->emetteur->logo;
                }
                if (is_readable($logo)) {
                    $height = pdf_getHeightForLogo($logo);
                    $pdf->Image($logo, $this->marge_gauche, $posy, 0, $height); // width=0 (auto)
                } else {
                    $pdf->SetTextColor(200, 0, 0);
                    $pdf->SetFont('', 'B', $default_font_size - 2);
                    $pdf->MultiCell($w, 3, $outputlangs->transnoentities("ErrorLogoFileNotFound", $logo), 0, 'L');
                    $pdf->MultiCell($w, 3, $outputlangs->transnoentities("ErrorGoToGlobalSetup"), 0, 'L');
                }
            } else {
                $text = $this->emetteur->name;
                $pdf->MultiCell($w, 4, $outputlangs->convToOutputCharset($text), 0, $ltrdirection);
            }
        }

        $pdf->SetFont('', 'B', $default_font_size + 3);
        $pdf->SetXY($posx, $posy);
        $pdf->SetTextColor(0, 0, 60);
        $title = $outputlangs->transnoentities("PdfCommercialProposalTitle");
        $title .= ' '.$outputlangs->convToOutputCharset(giReferenceTitre($object->ref));
        if ($object->statut == $object::STATUS_DRAFT) {
            $pdf->SetTextColor(128, 0, 0);
            $title .= ' - '.$outputlangs->transnoentities("NotValidated");
        }
        // Adapter la taille au titre puis suivre le bas réel de chaque cellule.
        $size = $default_font_size + 3;
        while ($size > 9 && $pdf->GetStringWidth($title) > $w - 4) {
            $size -= 0.5;
            $pdf->SetFont('', 'B', $size);
        }
        $pdf->MultiCell($w, 4, $title, '', 'R');


        $pdf->SetFont('', 'B', $default_font_size);



        $pdf->SetFont('', '', $default_font_size - 2);

        if ($object->ref_client) {

            $pdf->SetXY($posx, $pdf->GetY() + 0.65);
            $pdf->SetTextColor(0, 0, 60);
            $pdf->MultiCell($w, 3, $outputlangs->transnoentities("RefCustomer")." : ".$outputlangs->convToOutputCharset($object->ref_client), '', 'R');
        }

        if (getDolGlobalString('PDF_SHOW_PROJECT_TITLE')) {
            $object->fetch_projet();
            if (!empty($object->project->ref)) {

                $pdf->SetXY($posx, $pdf->GetY() + 0.65);
                $pdf->SetTextColor(0, 0, 60);
                $pdf->MultiCell($w, 3, $outputlangs->transnoentities("Project")." : ".(empty($object->project->title) ? '' : $object->project->title), '', 'R');
            }
        }

        if (getDolGlobalString('PDF_SHOW_PROJECT')) {
            $object->fetch_projet();
            if (!empty($object->project->ref)) {
                $outputlangs->load("projects");

                $pdf->SetXY($posx, $pdf->GetY() + 0.65);
                $pdf->SetTextColor(0, 0, 60);
                $pdf->MultiCell($w, 3, $outputlangs->transnoentities("RefProject")." : ".(empty($object->project->ref) ? '' : $object->project->ref), '', 'R');
            }
        }

        if (getDolGlobalString('MAIN_PDF_DATE_TEXT')) {
            $displaydate = "daytext";
        } else {
            $displaydate = "day";
        }

        //
        $posy = $pdf->getY();
        $pdf->SetXY($posx, $pdf->GetY() + 0.65);
        $pdf->SetTextColor(0, 0, 60);
        $pdf->MultiCell($w, 3, $outputlangs->transnoentities("DatePropal")." : ".dol_print_date($object->date, $displaydate, false, $outputlangs, true), '', 'R');

        $pdf->SetXY($posx, $pdf->GetY() + 0.65);
        $pdf->SetTextColor(0, 0, 60);
        $pdf->MultiCell($w, 3, $outputlangs->transnoentities("DateEndPropal")." : ".dol_print_date($object->fin_validite, $displaydate, false, $outputlangs, true), '', 'R');

        if (!getDolGlobalString('MAIN_PDF_HIDE_CUSTOMER_CODE') && $object->thirdparty->code_client) {

            $pdf->SetXY($posx, $pdf->GetY() + 0.65);
            $pdf->SetTextColor(0, 0, 60);
            $pdf->MultiCell($w, 3, $outputlangs->transnoentities("CustomerCode")." : ".$outputlangs->transnoentities($object->thirdparty->code_client), '', 'R');
        }

        // Get contact
        if (getDolGlobalString('DOC_SHOW_FIRST_SALES_REP')) {
            $arrayidcontact = $object->getIdContact('internal', 'SALESREPFOLL');
            if (count($arrayidcontact) > 0) {
                $usertmp = new User($this->db);
                $usertmp->fetch($arrayidcontact[0]);

                $pdf->SetXY($posx, $pdf->GetY() + 0.65);
                $pdf->SetTextColor(0, 0, 60);
                $pdf->MultiCell($w, 3, $outputlangs->trans("SalesRepresentative")." : ".$usertmp->getFullName($langs), '', 'R');
            }
        }


        $posy = $pdf->GetY() + 0.65;
        $top_shift = 0;
        // Show list of linked objects
        $current_y = $pdf->getY();
        $posy = pdf_writeLinkedObjects($pdf, $object, $outputlangs, $posx, $posy, $w, 3, 'R', $default_font_size);
        if ($current_y < $pdf->getY()) {
            $top_shift = $pdf->getY() - $current_y;
        }

        // Décaler aussi les adresses et le tableau si les références sont longues.
        $top_shift = max($top_shift, $pdf->GetY() - 36);
        if ($showaddress) {
            // Sender properties
            $carac_emetteur = '';
            // Add internal contact of object if defined
            $arrayidcontact = $object->getIdContact('internal', 'SALESREPFOLL');
            if (count($arrayidcontact) > 0) {
                $object->fetch_user($arrayidcontact[0]);
                $labelbeforecontactname = ($outputlangs->transnoentities("FromContactName") != 'FromContactName' ? $outputlangs->transnoentities("FromContactName") : $outputlangs->transnoentities("Name"));
                $carac_emetteur .= ($carac_emetteur ? "\n" : '').$labelbeforecontactname." ".$outputlangs->convToOutputCharset($object->user->getFullName($outputlangs));
                $carac_emetteur .= (getDolGlobalInt('PDF_SHOW_PHONE_AFTER_USER_CONTACT') || getDolGlobalInt('PDF_SHOW_EMAIL_AFTER_USER_CONTACT')) ? ' (' : '';
                $carac_emetteur .= (getDolGlobalInt('PDF_SHOW_PHONE_AFTER_USER_CONTACT') && !empty($object->user->office_phone)) ? $object->user->office_phone : '';
                $carac_emetteur .= (getDolGlobalInt('PDF_SHOW_PHONE_AFTER_USER_CONTACT') && getDolGlobalInt('PDF_SHOW_EMAIL_AFTER_USER_CONTACT')) ? ', ' : '';
                $carac_emetteur .= (getDolGlobalInt('PDF_SHOW_EMAIL_AFTER_USER_CONTACT') && !empty($object->user->email)) ? $object->user->email : '';
                $carac_emetteur .= (getDolGlobalInt('PDF_SHOW_PHONE_AFTER_USER_CONTACT') || getDolGlobalInt('PDF_SHOW_EMAIL_AFTER_USER_CONTACT')) ? ')' : '';
                $carac_emetteur .= "\n";
            }

            $carac_emetteur .= pdf_build_address($outputlangs, $this->emetteur, $object->thirdparty, '', 0, 'source', $object);

            // Show sender
            $posy = 42 + $top_shift;
            $posx = $this->marge_gauche;
            if (getDolGlobalString('MAIN_INVERT_SENDER_RECIPIENT')) {
                $posx = $this->page_largeur - $this->marge_droite - 80;
            }
            $hautcadre = 40;

            // Show sender frame
            if (!getDolGlobalString('MAIN_PDF_NO_SENDER_FRAME')) {
                $pdf->SetTextColor(0, 0, 0);
                $pdf->SetFont('', '', $default_font_size - 2);
                $pdf->SetXY($posx, $posy - 5);
                $pdf->MultiCell(80, 5, $outputlangs->transnoentities("BillFrom"), 0, $ltrdirection);
                $pdf->SetXY($posx, $posy);
                $pdf->SetFillColor(230, 230, 230);
                $pdf->MultiCell(82, $hautcadre, "", 0, 'R', 1);
                $pdf->SetTextColor(0, 0, 60);
            }

            // Show company name
            if (!getDolGlobalString('MAIN_PDF_HIDE_SENDER_NAME')) {
                $pdf->SetXY($posx + 2, $posy + 3);
                $pdf->SetFont('', 'B', $default_font_size);
                $pdf->MultiCell(80, 4, $outputlangs->convToOutputCharset($this->emetteur->name), 0, $ltrdirection);
                $posy = $pdf->getY();
            }

            // Show sender information
            $pdf->SetXY($posx + 2, $posy);
            $pdf->SetFont('', '', $default_font_size - 1);
            $pdf->MultiCell(80, 4, $carac_emetteur, 0, $ltrdirection);


            // If CUSTOMER contact defined, we use it
            $usecontact = false;
            $arrayidcontact = $object->getIdContact('external', 'CUSTOMER');
            if (count($arrayidcontact) > 0) {
                $usecontact = true;
                $result = $object->fetch_contact($arrayidcontact[0]);
            }

            // Recipient name
            if ($usecontact && ($object->contact->socid != $object->thirdparty->id && (!isset($conf->global->MAIN_USE_COMPANY_NAME_OF_CONTACT) || getDolGlobalString('MAIN_USE_COMPANY_NAME_OF_CONTACT')))) {
                $thirdparty = $object->contact;
            } else {
                $thirdparty = $object->thirdparty;
            }

            $carac_client_name = pdfBuildThirdpartyName($thirdparty, $outputlangs);

            $mode =  'target';
            $carac_client = pdf_build_address($outputlangs, $this->emetteur, $object->thirdparty, ($usecontact ? $object->contact : ''), $usecontact, $mode, $object);

            // Show recipient
            $widthrecbox = 100;
            if ($this->page_largeur < 210) {
                $widthrecbox = 84; // To work with US executive format
            }
            $posy = 42 + $top_shift;
            $posx = $this->page_largeur - $this->marge_droite - $widthrecbox;
            if (getDolGlobalString('MAIN_INVERT_SENDER_RECIPIENT')) {
                $posx = $this->marge_gauche;
            }

            // Show recipient frame
            if (!getDolGlobalString('MAIN_PDF_NO_RECIPENT_FRAME')) {
                $pdf->SetTextColor(0, 0, 0);
                $pdf->SetFont('', '', $default_font_size - 2);
                $pdf->SetXY($posx + 2, $posy - 5);
                $pdf->MultiCell($widthrecbox, 5, $outputlangs->transnoentities("BillTo"), 0, $ltrdirection);
                $pdf->Rect($posx, $posy, $widthrecbox, $hautcadre);
            }

            // Show recipient name
            $pdf->SetXY($posx + 2, $posy + 3);
            $pdf->SetFont('', 'B', $default_font_size);
            // @phan-suppress-next-line PhanPluginSuspiciousParamOrder
            $pdf->MultiCell($widthrecbox, 4, $carac_client_name, 0, $ltrdirection);

            $posy = $pdf->getY();

            // Show recipient information
            $pdf->SetFont('', '', $default_font_size - 1);
            $pdf->SetXY($posx + 2, $posy);
            // @phan-suppress-next-line PhanPluginSuspiciousParamOrder
            $pdf->MultiCell($widthrecbox, 4, $carac_client, 0, $ltrdirection);
        }

        $pdf->SetTextColor(0, 0, 0);

        return $top_shift;
    }
}
