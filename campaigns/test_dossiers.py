import datetime
import json
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from PIL import Image
from pypdf import PdfReader

from inventory.models import FacePanneau, FormatSupport, Support
from piges.models import PigeFichier

from .dossier_models import Dossier, FacturePrestataire, PoseDossier, Prestataire, TarifPrestataire
from .models import Campagne, CampagneVisuel, Client, DemandeReservation, LigneCampagne, Reservation, ReservationLigne, STATUT_CONFIRMEE
from .tarification import cle_tarif_ville


@override_settings(SECURE_SSL_REDIRECT=False)
class DossierWorkflowTests(TestCase):
    def setUp(self):
        self.staff = get_user_model().objects.create_user(username='staff-dossier', role='staff')
        self.client.force_login(self.staff)
        self.annonceur = Client.objects.create(nom='Annonceur Dossier')
        self.aujourdhui = datetime.date.today()
        self.format = FormatSupport.objects.create(code='DOSS6', dimensions='3 × 2 m', superficie=6)
        self.campagne = Campagne.objects.create(
            client=self.annonceur, nom='Campagne pour le dossier', type_support='panneau',
            date_debut=self.aujourdhui, date_fin=self.aujourdhui + datetime.timedelta(days=6),
        )
        self.support = Support.objects.create(
            nom='Panneau dossier', code='DOSS-TEST', type_support='panneau',
            latitude=12.34, longitude=-1.52, ville='Ouagadougou', format=self.format.code,
        )
        self.face = FacePanneau.objects.create(label='A', support=self.support)
        LigneCampagne.objects.create(campagne=self.campagne, face=self.face, support=self.support)
        self.affiche = CampagneVisuel.objects.create(campagne=self.campagne, fichier='visuels/affiche-a.png')

    def ouvrir_dossier(self):
        demande = DemandeReservation.objects.create(
            client=self.annonceur, campagne=self.campagne, nom_campagne=self.campagne.nom,
            date_debut_souhaitee=self.campagne.date_debut, date_fin_souhaitee=self.campagne.date_fin,
            traite_par=self.staff,
        )
        dossier = Dossier.objects.get(demande=demande)
        url = reverse('dossier_detail', args=[dossier.pk])
        self.assertContains(self.client.get(url), self.campagne.nom)
        self.assertEqual(self.client.post(url, {
            'responsable': self.staff.pk, 'etat': Dossier.Etat.OUVERT,
            'reference_bc_client': 'CLIENT-17', 'statut_bc_client': Dossier.BonClient.ATTENDU,
            'document': SimpleUploadedFile('client.pdf', b'%PDF-1.7', content_type='application/pdf'),
        }).status_code, 302)
        return dossier

    def tarif(self, prestataire, nature, prix):
        response = self.client.post(reverse('dossier_tarif_create', args=[prestataire.pk]), {
            'libelle': 'Bâche 12 m²' if nature == 'impression' else 'Pose 12 m²',
            'nature': nature, 'type_impression': 'bache' if nature == 'impression' else '',
            'unite': 'face', 'ville': 'Ouagadougou', 'format_support': self.format.pk, 'prix_unitaire': prix, 'actif': 'on',
        })
        self.assertEqual(response.status_code, 302, response.context and response.context['form'].errors)
        return TarifPrestataire.objects.get(nature=nature)

    def commande(self, campagne, tarif, quantite, poses=()):
        url = reverse('dossier_commande_create', args=[campagne.pk])
        page = self.client.get(url, {'nature': tarif.nature})
        self.assertContains(page, 'Lignes du bon')
        response = self.client.post(url, {
            'nature': tarif.nature, 'prestataire': tarif.prestataire_id,
            'prevu_le': self.aujourdhui.isoformat(), 'lieu_livraison': 'Atelier Ouaga',
            'lignes-TOTAL_FORMS': 1, 'lignes-INITIAL_FORMS': page.context['formset'].initial_form_count(),
            'lignes-0-tarif': tarif.pk, 'lignes-0-quantite': quantite, 'lignes-0-visuel': self.affiche.pk,
            'lignes-0-poses': poses, 'lignes-0-complement': 'Recto blanc, verso blanc',
        })
        self.assertEqual(response.status_code, 302, response.context and (
            response.context['form'].errors, response.context['formset'].errors,
        ))
        return campagne.commandes_prestataires.get(nature=tarif.nature)

    def emettre(self, campagne, commande):
        url = reverse('dossier_commande_emettre', args=[campagne.pk, commande.pk])
        self.assertEqual(self.client.post(url).status_code, 302)
        commande.refresh_from_db()
        self.assertIsNotNone(commande.emis_le)
        pdf = self.client.get(reverse('dossier_commande_pdf', args=[campagne.pk, commande.pk]))
        self.assertTrue(pdf.has_header('Content-Disposition'))
        contenu = b''.join(pdf.streaming_content)
        self.assertTrue(contenu.startswith(b'%PDF-'))
        pages = PdfReader(BytesIO(contenu)).pages
        self.assertAlmostEqual(float(pages[0].mediabox.width), 595.28, places=1)
        self.assertAlmostEqual(float(pages[0].mediabox.height), 841.89, places=1)
        texte = '\n'.join(page.extract_text() for page in pages)
        self.assertIn('Date, nom et signature', texte)
        return texte

    def test_du_tarif_a_la_facture_et_aux_piges(self):
        dossier = self.ouvrir_dossier()
        self.assertContains(self.client.get(reverse('dossier_list')), dossier.reference)
        self.assertContains(self.client.get(reverse('dossier_detail', args=[dossier.pk])), 'CLIENT-17')
        campagne = self.campagne
        self.assertNotContains(self.client.get(reverse('dossier_detail', args=[dossier.pk])), 'Commander une impression')
        self.assertContains(self.client.get(reverse('campagne_suivi', args=[campagne.pk])), 'Commander une impression')
        suivi = reverse('dossier_poses_importer', args=[campagne.pk])
        self.assertEqual(self.client.post(suivi).status_code, 302)
        self.assertFalse(campagne.poses.exists())

        self.assertEqual(self.client.post(reverse('dossier_prestataire_create'), {'nom': 'Atelier test'}).status_code, 302)
        prestataire = Prestataire.objects.get()
        tarif_impression = self.tarif(prestataire, 'impression', 12000)
        tarif_pose = self.tarif(prestataire, 'pose', 7500)
        impression = self.commande(campagne, tarif_impression, 2)
        url_suivi = reverse('campagne_suivi', args=[campagne.pk])
        self.assertEqual(
            [jalon['label'] for jalon in self.client.get(url_suivi).context['parcours']['jalons'] if jalon['etat'] == 'actif'],
            ['Impression'],
        )

        tarif_impression.prix_unitaire = 15000
        tarif_impression.save(update_fields=['prix_unitaire'])
        self.assertEqual(impression.total, 24000)
        pdf = self.emettre(campagne, impression)
        for texte in (impression.reference, '12 m² au total', 'Recto blanc, verso blanc'):
            self.assertIn(texte, pdf)

        ligne = impression.lignes.get()
        date = self.aujourdhui.isoformat()
        suivi_impression = reverse('dossier_commande_suivi', args=[campagne.pk, impression.pk])
        self.assertContains(self.client.post(suivi_impression, {
            'termine_le': date, f'realisee_{ligne.pk}': 1,
        }), 'La réception doit suivre le lancement')
        self.assertEqual(self.client.post(reverse('dossier_commande_suivi', args=[campagne.pk, impression.pk]), {
            'bat_valide_le': date, 'lance_le': date, 'termine_le': date, f'realisee_{ligne.pk}': 1,
        }).status_code, 302)
        ligne.refresh_from_db()
        self.assertEqual(ligne.quantite_realisee, 1)
        self.assertEqual(
            [jalon['label'] for jalon in self.client.get(url_suivi).context['parcours']['jalons'] if jalon['etat'] == 'actif'],
            ['Pose'],
        )
        self.assertEqual(self.client.post(suivi).status_code, 302)
        self.assertEqual(self.client.post(suivi).status_code, 302)
        pose = campagne.poses.get(face=self.face)
        self.assertEqual(pose.visuel, self.affiche)
        pose_commande = self.commande(campagne, tarif_pose, 1, poses=[pose.pk])
        pdf = self.emettre(campagne, pose_commande)
        self.assertIn(self.support.code, pdf)
        self.assertIn('Affiche A', pdf)

        url = reverse('dossier_facture_create', args=[campagne.pk, impression.pk])
        data = {'numero': 'FAC-1', 'date': date, 'montant': 24000, 'etat': 'verifier'}
        self.assertEqual(self.client.post(url, {
            **data, 'document': SimpleUploadedFile('facture.pdf', b'%PDF-1.7', content_type='application/pdf'),
        }).status_code, 302)
        self.assertContains(self.client.post(url, data), 'déjà enregistrée')
        facture = FacturePrestataire.objects.get()
        self.assertEqual(impression.ecart_facture, 0)
        self.assertEqual(impression.ecart_facture_realise, 12000)
        self.assertContains(self.client.get(reverse('dossier_commande_detail', args=[campagne.pk, impression.pk])), facture.numero)

        edit_pose = reverse('dossier_pose_edit', args=[campagne.pk, pose.pk])
        url_pige = reverse('campagne_pose_pige', args=[campagne.pk, pose.pk])
        self.assertEqual(self.client.get(url_pige).status_code, 404)
        self.assertEqual(self.client.post(edit_pose, {
            'face': self.face.pk, 'visuel': self.affiche.pk, 'etat': PoseDossier.Etat.POSEE, 'date_pose': date,
        }).status_code, 302)
        self.assertContains(self.client.post(url_pige, {'pige': PoseDossier.Pige.VALIDEE}), 'Ajoutez une photo')
        photo = BytesIO()
        Image.new('RGB', (5, 5)).save(photo, 'PNG')
        self.assertEqual(self.client.post(url_pige, {
            'pige': PoseDossier.Pige.ATTENDUE,
            'photo': SimpleUploadedFile('pige.png', photo.getvalue(), content_type='image/png'),
        }).status_code, 302)
        pose.refresh_from_db()
        self.assertEqual(pose.pige, PoseDossier.Pige.RECUE)
        self.assertEqual(pose.nom_photo, 'pige.png')
        galerie = self.client.get(url_pige)
        self.assertContains(galerie, 'border-info-subtle')
        self.assertContains(galerie, '>Reçue</span>')
        image_pige = self.client.get(reverse('dossier_pose_photo', args=[campagne.pk, pose.pk]), {'apercu': 'miniature'})
        self.assertEqual(image_pige['Content-Type'], 'image/jpeg')
        self.assertContains(self.client.post(reverse('campagne_suivi', args=[campagne.pk]), {
            'piges_remises_le': date,
        }), 'validez les piges')
        self.assertEqual(self.client.post(url_pige, {'pige': PoseDossier.Pige.VALIDEE}).status_code, 302)
        self.assertGreater(campagne.historique_prestations.count(), 5)

        ligne_pose = pose_commande.lignes.get()
        self.assertEqual(self.client.post(reverse('dossier_commande_suivi', args=[campagne.pk, pose_commande.pk]), {
            'termine_le': self.aujourdhui.isoformat(), f'realisee_{ligne_pose.pk}': 1,
        }).status_code, 302)
        self.assertEqual(self.client.post(reverse('campagne_suivi', args=[campagne.pk]), {
            'piges_remises_le': self.aujourdhui.isoformat(),
        }).status_code, 302)
        campagne.refresh_from_db()
        self.assertEqual(campagne.piges_remises_le, self.aujourdhui)

        self.client.force_login(get_user_model().objects.create_user(username='client-dossier', role='client'))
        self.assertEqual(self.client.get(reverse('dossier_detail', args=[dossier.pk])).status_code, 403)
        self.assertEqual(self.client.get(reverse('dossier_facture_document', args=[campagne.pk, impression.pk, facture.pk])).status_code, 403)
        self.assertEqual(self.client.get(reverse('dossier_pose_photo', args=[campagne.pk, pose.pk])).status_code, 403)

    def test_le_dossier_suit_la_campagne_creee_depuis_sa_reservation(self):
        debut = self.aujourdhui + datetime.timedelta(days=20)
        fin = debut + datetime.timedelta(days=5)
        reservation = Reservation.objects.create(
            nom='Réservation liée au dossier', client=self.annonceur, statut=STATUT_CONFIRMEE,
            date_debut=datetime.datetime.combine(debut, datetime.time.min, tzinfo=datetime.timezone.utc),
            date_fin=datetime.datetime.combine(fin, datetime.time.max, tzinfo=datetime.timezone.utc),
        )
        ReservationLigne.objects.create(reservation=reservation, support=self.support, face=self.face)
        demande = DemandeReservation.objects.create(
            client=self.annonceur, reservation=reservation, nom_campagne=reservation.nom,
            date_debut_souhaitee=debut, date_fin_souhaitee=fin,
        )
        dossier = demande.dossier
        self.assertEqual(self.client.get(reverse('campagne_create'), {'reservation': reservation.reference})
                         .context['form'].initial['reservation_reference'], reservation.reference)
        response = self.client.post(f"{reverse('campagne_create')}?reservation={reservation.reference}", {
            'client': self.annonceur.pk,
            'annonceur': self.annonceur.nom, 'nom': 'Campagne issue de la réservation',
            'date_debut': debut.isoformat(), 'date_fin': fin.isoformat(),
            'type_support': 'panneau', 'nombre_visuels': 1,
        })
        self.assertEqual(response.status_code, 302, response.context and response.context['form'].errors)
        campagne = dossier.campagnes.get()
        self.assertEqual(campagne.nom, 'Campagne issue de la réservation')
        self.assertEqual(campagne.reservation_origine, reservation)
        self.assertRedirects(
            self.client.get(reverse('dossier_lie', args=['campagne', campagne.pk])),
            reverse('dossier_detail', args=[dossier.pk]),
        )

    def test_demande_vers_campagne_directe(self):
        debut = self.aujourdhui + datetime.timedelta(days=20)
        fin = debut + datetime.timedelta(days=5)
        demande = DemandeReservation.objects.create(
            client=self.annonceur, nom_campagne='Campagne directe',
            date_debut_souhaitee=debut, date_fin_souhaitee=fin,
        )
        demande.faces_souhaitees.add(self.face)
        dossier_url = reverse('dossier_detail', args=[demande.dossier.pk])
        page = self.client.get(dossier_url)
        self.assertContains(page, reverse('demande_valider', args=[demande.uuid]))
        self.assertContains(page, f"{reverse('campagne_create')}?demande={demande.uuid}")
        response = self.client.post(reverse('campagne_create'), {
            'demande_uuid': demande.uuid, 'reservation_reference': demande.reference,
            'client': self.annonceur.pk, 'annonceur': self.annonceur.nom, 'nom': demande.nom_campagne,
            'date_debut': debut.isoformat(), 'date_fin': fin.isoformat(), 'type_support': 'panneau', 'nombre_visuels': 1,
        })
        self.assertEqual(response.status_code, 302, response.context and response.context['form'].errors)
        demande.refresh_from_db()
        self.assertIsNone(demande.reservation_id)
        self.assertEqual(demande.campagne.dossier_id, demande.dossier.pk)
        self.assertContains(self.client.get(reverse('dossier_detail', args=[demande.dossier.pk])), 'Campagne directe')

    def test_impression_prefill_et_lieux_par_type_format(self):
        affiche_b = CampagneVisuel.objects.create(campagne=self.campagne, fichier='visuels/affiche-b.png')
        face_b = FacePanneau.objects.create(label='B', support=self.support)
        LigneCampagne.objects.create(campagne=self.campagne, face=face_b, support=self.support)
        cle = cle_tarif_ville(self.support.ville, f'parc:{self.format.code}')
        support_bobo = Support.objects.create(
            nom='Panneau Bobo', code='DOSS-BOBO', type_support='panneau',
            latitude=11.18, longitude=-4.29, ville='Bobo-Dioulasso', format=self.format.code,
        )
        face_bobo = FacePanneau.objects.create(label='A', support=support_bobo)
        LigneCampagne.objects.create(campagne=self.campagne, face=face_bobo, support=support_bobo)
        cle_bobo = cle_tarif_ville(support_bobo.ville, f'parc:{self.format.code}')
        self.campagne.frais_faces_par_format = {
            cle: {'impressions': [
                {'type': 'bache', 'quantite': 2, 'prix': '999'},
                {'type': 'vinyle', 'quantite': 1, 'prix': '999'},
            ]},
            cle_bobo: {'impressions': [{'type': 'bache', 'quantite': 3, 'prix': '999'}]},
        }
        self.campagne.save(update_fields=['frais_faces_par_format'])
        prestataire = Prestataire.objects.create(nom='Imprimeur multi-affiches')
        tarif = TarifPrestataire.objects.create(
            prestataire=prestataire, nature='impression', type_impression='bache',
            format_support=self.format, prix_unitaire=5000, libelle='Bâche', unite='face',
        )
        tarif_b = TarifPrestataire.objects.create(
            prestataire=prestataire, nature='impression', type_impression='vinyle',
            format_support=self.format, ville=self.support.ville, prix_unitaire=500,
            libelle='Vinyle à la surface', unite='m²',
        )
        url = reverse('dossier_commande_create', args=[self.campagne.pk])
        sans_prestataire = self.client.get(url, {'nature': 'impression'})
        lignes_initiales = sans_prestataire.context['formset'].initial
        self.assertEqual([ligne['quantite'] for ligne in lignes_initiales], [5, 1])
        self.assertEqual(
            [besoin['nombre_faces'] for besoin in sans_prestataire.context['besoins']],
            [3, 2],
        )
        self.assertEqual(lignes_initiales[0]['format_id'], self.format.pk)
        self.assertEqual(lignes_initiales[0]['ville'], '')
        self.assertEqual(lignes_initiales[0]['surface_unitaire'], self.format.superficie)
        self.assertIn('DOSS-TEST', lignes_initiales[0]['lieux_display'])
        self.assertIn('DOSS-BOBO', lignes_initiales[0]['lieux_display'])
        self.assertEqual(sans_prestataire.context['form']['prevu_le'].value(), self.campagne.date_debut)
        self.assertContains(sans_prestataire, 'Choisissez un prestataire pour afficher les lignes')
        self.assertNotContains(sans_prestataire, 'Affiche de la campagne')
        self.assertNotContains(sans_prestataire, 'Surface par affiche')

        response = self.client.get(url, {'nature': 'impression', 'prestataire': prestataire.pk})
        self.assertEqual([ligne['quantite'] for ligne in response.context['formset'].initial], [5, 1])
        self.assertEqual([ligne['tarif'] for ligne in response.context['formset'].initial], [tarif.pk, tarif_b.pk])
        self.assertNotContains(response, 'Ville:')
        initial = response.context['formset'].initial
        donnees = {
            'nature': 'impression', 'prestataire': prestataire.pk, 'lieu_livraison': 'Dépôt Ouaga',
            'prevu_le': self.campagne.date_debut.isoformat(), 'lignes-TOTAL_FORMS': 2, 'lignes-INITIAL_FORMS': 2,
            'lignes-0-tarif': tarif.pk, 'lignes-0-type_impression': 'bache',
            'lignes-0-format_support': self.format.pk, 'lignes-0-ville': '',
            'lignes-0-surface_unitaire': self.format.superficie, 'lignes-0-lieux': initial[0]['lieux'],
            'lignes-0-quantite': 5,
            'lignes-0-prix_exceptionnel': '4500',
            'lignes-1-tarif': tarif_b.pk, 'lignes-1-type_impression': 'vinyle',
            'lignes-1-format_support': self.format.pk, 'lignes-1-ville': self.support.ville,
            'lignes-1-surface_unitaire': self.format.superficie, 'lignes-1-lieux': initial[1]['lieux'],
            'lignes-1-quantite': 1,
        }
        self.assertContains(self.client.post(url, donnees), 'Indiquez le motif du prix exceptionnel.')
        self.assertEqual(self.client.post(url, {
            **donnees, 'lignes-0-motif_prix': 'Remise convenue',
        }).status_code, 302)
        commande = self.campagne.commandes_prestataires.get()
        a, b = commande.lignes.all()
        self.assertEqual(a.surface_totale, 30)
        self.assertEqual(a.total, 22500)
        self.assertIn('DOSS-BOBO', a.lieux)
        self.assertEqual(b.total, 3000)
        texte = self.emettre(self.campagne, commande)
        self.assertIn('DOSS-TEST', texte)
        self.assertIn('DOSS-BOBO', texte)
        self.assertNotIn('Affiche A', texte)
        date = self.aujourdhui.isoformat()
        self.assertEqual(self.client.post(reverse('dossier_commande_suivi', args=[self.campagne.pk, commande.pk]), {
            'bat_valide_le': date, 'lance_le': date, 'termine_le': date,
            f'realisee_{a.pk}': 2, f'realisee_{b.pk}': 1,
        }).status_code, 302)
        self.client.post(reverse('dossier_poses_importer', args=[self.campagne.pk]))
        poses = []
        for face, affiche in [(self.face, self.affiche), (face_b, affiche_b)]:
            pose = self.campagne.poses.get(face=face)
            self.assertEqual(self.client.post(reverse('dossier_pose_edit', args=[self.campagne.pk, pose.pk]), {
                'face': face.pk, 'visuel': affiche.pk, 'etat': PoseDossier.Etat.PREVUE,
            }).status_code, 302)
            poses.append(pose.pk)
        tarif_pose = self.tarif(prestataire, 'pose', 7500)
        bon_pose = self.commande(self.campagne, tarif_pose, 2, poses=poses)
        texte = self.emettre(self.campagne, bon_pose)
        self.assertIn('Face A', texte)
        self.assertIn('Affiche A', texte)
        self.assertIn('Face B', texte)
        self.assertIn('Affiche B', texte)

    @patch('piges.views.upload_photo', return_value='drive-face-a')
    @patch('piges.views.get_next_photo_number', return_value=1)
    @patch('piges.views.get_or_create_campaign_folder', return_value=SimpleNamespace(
        folder_id='dossier-drive', web_view_link='https://drive.google.com/drive/folders/dossier-drive',
    ))
    @patch('piges.views.get_drive_service')
    def test_photos_drive_rattachees_a_la_pose(self, service, dossier_drive, numero, envoyer):
        self.campagne.affiches_client_recues_le = self.aujourdhui
        self.campagne.save(update_fields=['affiches_client_recues_le'])
        self.client.post(reverse('dossier_poses_importer', args=[self.campagne.pk]))
        pose = self.campagne.poses.get()
        url = reverse('piges:upload_pose', args=[self.campagne.pk, pose.pk])
        self.assertEqual(self.client.get(url).status_code, 404)
        pose.etat, pose.date_pose = PoseDossier.Etat.POSEE, self.aujourdhui
        pose.save(update_fields=['etat', 'date_pose'])
        contenu = BytesIO()
        Image.new('RGB', (5, 5)).save(contenu, 'PNG')
        donnees = {
            'date_prise': self.aujourdhui.isoformat(),
            'photos': SimpleUploadedFile('face-a.png', contenu.getvalue(), content_type='image/png'),
        }
        self.assertRedirects(self.client.post(url, donnees), reverse('campagne_pose_pige', args=[self.campagne.pk, pose.pk]))
        envoyer.assert_called_once()
        photo = PigeFichier.objects.get()
        self.assertEqual(photo.pose, pose)
        self.assertEqual(photo.ligne.face, self.face)
        pose.refresh_from_db()
        self.assertEqual(pose.pige, PoseDossier.Pige.RECUE)

    def test_modification_demande_conserve_le_meme_dossier(self):
        demande = DemandeReservation.objects.create(
            nom_contact='Client sans compte', date_debut_souhaitee=self.campagne.date_debut,
            date_fin_souhaitee=self.campagne.date_fin,
        )
        dossier_pk = demande.dossier.pk
        demande.nom_campagne = 'Intitulé actualisé'
        demande.save(update_fields=['nom_campagne'])
        dossier = Dossier.objects.get(demande=demande)
        self.assertEqual(dossier.pk, dossier_pk)
        self.assertEqual(dossier.intitule, 'Intitulé actualisé')
        response = self.client.get(reverse('dossier_detail', args=[dossier.pk]))
        self.assertContains(response, 'Intitulé actualisé')
        self.assertNotContains(response, 'name="demande"')
        self.assertNotContains(response, 'name="client"')

    def test_prochaine_action_se_met_a_jour_depuis_les_elements_du_dossier(self):
        debut = self.aujourdhui + datetime.timedelta(days=15)
        fin = debut + datetime.timedelta(days=5)
        demande = DemandeReservation.objects.create(
            client=self.annonceur, nom_campagne='Avancement automatique',
            date_debut_souhaitee=debut, date_fin_souhaitee=fin,
        )
        dossier = demande.dossier
        url = reverse('dossier_detail', args=[dossier.pk])
        response = self.client.get(url)
        self.assertContains(response, 'Examiner la demande.')
        self.assertContains(response, 'aria-current="step"', count=1)
        self.assertNotContains(response, 'name="prochaine_action"')
        self.assertNotContains(response, 'name="etat"')

        reservation = Reservation.objects.create(
            nom='Réservation du dossier', client=self.annonceur, dossier=dossier,
            date_debut=datetime.datetime.combine(debut, datetime.time.min, tzinfo=datetime.timezone.utc),
            date_fin=datetime.datetime.combine(fin, datetime.time.max, tzinfo=datetime.timezone.utc),
        )
        self.assertContains(self.client.get(url), 'Confirmer la réservation.')
        Reservation.objects.filter(pk=reservation.pk).update(statut=STATUT_CONFIRMEE)
        self.assertContains(self.client.get(url), 'Créer une campagne depuis la réservation.')
        self.assertNotContains(self.client.get(url), 'Rattacher une campagne')

        Campagne.objects.filter(pk=self.campagne.pk).update(dossier=dossier)
        response = self.client.get(url)
        self.assertContains(response, 'Vérifier si une impression est nécessaire')
        self.assertEqual(response.context['progression']['etape'], 'Campagne')
        self.assertContains(self.client.get(reverse('dossier_list'), {'etape': 'campagnes'}), dossier.reference)
        self.assertNotContains(self.client.get(reverse('dossier_list'), {'etape': 'demande'}), dossier.reference)

        Campagne.objects.filter(pk=self.campagne.pk).update(affiches_client_recues_le=self.aujourdhui)
        self.client.post(reverse('dossier_poses_importer', args=[self.campagne.pk]))
        self.assertContains(self.client.get(url), 'Réaliser ou reprogrammer les poses restantes.')

    def test_dossier_regroupe_plusieurs_reservations_et_campagnes_avec_suivis_separes(self):
        dossier = self.ouvrir_dossier()
        dates = [
            self.aujourdhui + datetime.timedelta(days=20),
            self.aujourdhui + datetime.timedelta(days=30),
        ]
        reservations = [
            Reservation.objects.create(
                nom=f'Réservation supplémentaire {index}', client=self.annonceur, dossier=dossier,
                date_debut=datetime.datetime.combine(debut, datetime.time.min, tzinfo=datetime.timezone.utc),
                date_fin=datetime.datetime.combine(debut + datetime.timedelta(days=4), datetime.time.max, tzinfo=datetime.timezone.utc),
            )
            for index, debut in enumerate(dates, 1)
        ]
        autre_campagne = Campagne.objects.create(
            client=self.annonceur, nom='Autre campagne du dossier', type_support='panneau', dossier=dossier,
            date_debut=dates[0], date_fin=dates[1],
        )
        url = reverse('dossier_detail', args=[dossier.pk])
        self.assertEqual(dossier.demande.dossier.pk, dossier.pk)
        self.assertEqual(dossier.reservations.count(), 2)
        self.assertEqual(dossier.campagnes.count(), 2)
        for objet in [self.campagne, autre_campagne, *reservations]:
            self.assertContains(self.client.get(url), objet.nom)

        Campagne.objects.filter(pk=self.campagne.pk).update(affiches_client_recues_le=self.aujourdhui)
        self.client.post(reverse('dossier_poses_importer', args=[self.campagne.pk]))
        pose = self.campagne.poses.get()
        self.assertEqual(self.client.get(reverse('dossier_pose_edit', args=[autre_campagne.pk, pose.pk])).status_code, 404)
        self.client.post(reverse('campagne_suivi', args=[self.campagne.pk]), {
            'piges_remises_le': self.aujourdhui.isoformat(),
        })
        autre_campagne.refresh_from_db()
        self.assertIsNone(autre_campagne.piges_remises_le)
        self.assertFalse(autre_campagne.poses.exists())

    @patch('portail.views.ReserverEtape3View._send_emails')
    def test_demande_publique_ouvre_un_dossier(self, envoyer_emails):
        self.client.logout()
        debut = self.aujourdhui + datetime.timedelta(days=25)
        response = self.client.post(reverse('portail:reserver_etape1'), {
            'faces_selectionnees': json.dumps([self.face.pk]),
            'date_debut': debut.isoformat(),
            'date_fin': (debut + datetime.timedelta(days=5)).isoformat(),
            'type_client': DemandeReservation.TYPE_CLIENT_NOUVEAU,
            'nom_contact': 'Client portail', 'societe': 'Société portail',
            'email': 'portail@example.test', 'telephone': '70001234',
            'nom_campagne': 'Campagne portail',
        })
        self.assertEqual(response.status_code, 302, response.context and response.context['form'].errors)
        demande = DemandeReservation.objects.get()
        self.assertEqual(demande.dossier.intitule, 'Campagne portail')
        self.assertEqual(demande.dossier.client_lie, 'Société portail')
