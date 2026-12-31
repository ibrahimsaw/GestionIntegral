import datetime
import json
import re
import uuid
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client as TestClient, TestCase
from django.urls import reverse
from django.utils import timezone

from campaigns.forms import DemandeGestionContactForm
from campaigns.tarification import cle_tarif_ville, coefficient_tarif_mensuel
from campaigns.models import (
    Campagne,
    Client,
    DemandeReservation,
    LigneCampagne,
    Reservation,
    ReservationLigne,
    STATUT_CONFIRMEE,
)
from inventory.confrere_catalogue import ligne_support_confrere
from inventory.models import Confrere, FacePanneau, FormatSupport, Support, SupportConfrere
from portail.forms import Etape1Form


class DemandHoldTests(TestCase):
    def setUp(self):
        self.panel = Support.objects.create(
            code='HOLD-FACE-PANEL',
            nom='Panneau blocage test',
            type_support=Support.TYPE_PANNEAU,
            latitude=12.40,
            longitude=-1.50,
            ville='Ouagadougou',
        )
        self.face = FacePanneau.objects.create(
            support=self.panel,
            label=FacePanneau.LABEL_A,
        )
        self.start = datetime.date.today() + datetime.timedelta(days=12)
        self.end = self.start + datetime.timedelta(days=6)

    def test_active_demand_hold_blocks_face_for_other_requests(self):
        demande = DemandeReservation.objects.create(
            nom_contact='Prospect A',
            societe='Société A',
            email='a@example.com',
            telephone='70000000',
            date_debut_souhaitee=self.start,
            date_fin_souhaitee=self.end,
            date_debut_blocage=timezone.localdate(),
            date_fin_blocage=timezone.localdate() + datetime.timedelta(days=3),
            statut=DemandeReservation.STATUT_EN_COURS,
        )
        demande.faces_souhaitees.add(self.face)

        self.assertTrue(demande.is_hold_active_on(demande.date_debut_blocage))
        self.assertFalse(self.face.is_disponibles(self.start, self.end))

        form = Etape1Form(
            data={
                'faces_selectionnees': json.dumps([self.face.pk]),
                'supports_selectionnees': '[]',
                'date_debut': self.start.isoformat(),
                'date_fin': self.end.isoformat(),
            },
            show_occupant=True,
        )
        self.assertFalse(form.is_valid())
        self.assertIn('plus disponibles', form.non_field_errors()[0])
        self.assertIn(self.start.strftime('%d/%m/%Y'), form.non_field_errors()[0])
        self.assertIn(self.end.strftime('%d/%m/%Y'), form.non_field_errors()[0])
        public_form = Etape1Form(data={
            'faces_selectionnees': json.dumps([self.face.pk]),
            'supports_selectionnees': '[]',
            'date_debut': self.start.isoformat(),
            'date_fin': self.end.isoformat(),
        })
        self.assertFalse(public_form.is_valid())
        self.assertNotIn(demande.societe, public_form.non_field_errors()[0])

    def test_demand_hold_can_be_extended(self):
        demande = DemandeReservation.objects.create(
            nom_contact='Prospect B',
            societe='Société B',
            email='b@example.com',
            telephone='70000001',
            date_debut_souhaitee=self.start,
            date_fin_souhaitee=self.end,
            date_debut_blocage=timezone.localdate(),
            date_fin_blocage=timezone.localdate() + datetime.timedelta(days=3),
            statut=DemandeReservation.STATUT_EN_COURS,
        )
        demande.faces_souhaitees.add(self.face)

        original_end = demande.date_fin_blocage
        demande.prolonger_blocage(4)

        self.assertGreater(demande.date_fin_blocage, original_end)
        self.assertTrue(demande.is_hold_active_on(original_end + datetime.timedelta(days=1)))

    def test_staff_can_enable_extend_and_release_hold_from_demand_detail(self):
        staff = get_user_model().objects.create_user(
            username='hold-staff',
            password='test-password',
            role='staff',
        )
        self.client.force_login(staff)

        demande = DemandeReservation.objects.create(
            nom_contact='Prospect C',
            societe='Société C',
            email='c@example.com',
            telephone='70000002',
            date_debut_souhaitee=self.start,
            date_fin_souhaitee=self.end,
            statut=DemandeReservation.STATUT_EN_COURS,
        )
        demande.faces_souhaitees.add(self.face)
        self.assertTrue(self.face.is_disponibles(self.start, self.end))
        url = reverse('demande_prolonger_blocage', kwargs={'uuid': demande.uuid})
        self.client.post(url, {'jours': '3'})
        demande.refresh_from_db()
        self.assertEqual(demande.date_debut_blocage, timezone.localdate())
        self.assertEqual(demande.jours_blocage_restants, 3)
        self.assertFalse(self.face.is_disponibles(self.start, self.end))
        jour_suivant = self.end + datetime.timedelta(days=1)
        self.assertTrue(self.face.is_disponibles(jour_suivant, jour_suivant))
        original_end = demande.date_fin_blocage

        response = self.client.post(url, {'jours': '5'}, follow=True)

        demande.refresh_from_db()
        self.assertEqual(response.status_code, 200)
        for jours in (3, 5, 7):
            self.assertContains(response, f'+{jours} jours')
        self.assertEqual(demande.date_fin_blocage, original_end + datetime.timedelta(days=5))
        self.assertEqual(demande.jours_blocage_restants, 8)
        with patch('campaigns.models.timezone.now', return_value=demande.expiration_blocage):
            self.assertFalse(demande.is_hold_active_on())
            self.assertEqual(demande.jours_blocage_restants, 0)
        self.assertContains(response, '8 jours')
        self.client.post(url, {'action': 'lever'})
        demande.refresh_from_db()
        self.assertIsNone(demande.date_fin_blocage)
        self.assertEqual(demande.jours_blocage_restants, 0)
        self.assertTrue(self.face.is_disponibles(self.start, self.end))

    def test_staff_can_edit_and_sync_locations_for_a_finished_campaign(self):
        staff = get_user_model().objects.create_user(
            username='locations-staff',
            password='test-password',
            role='staff',
        )
        client = Client.objects.create(nom='Client emplacements')
        demande = DemandeReservation.objects.create(
            client=client,
            nom_campagne='Campagne conservée',
            date_debut_souhaitee=self.start,
            date_fin_souhaitee=self.end,
            statut=DemandeReservation.STATUT_VALIDEE,
        )
        demande.faces_souhaitees.add(self.face)

        campagne = Campagne.objects.create(
            exploitation=demande.exploitation,
            client=client,
            nom='Campagne terminée',
            type_support='panneau',
            date_debut=self.start,
            date_fin=self.end,
            statut=Campagne.STATUT_TERMINEE,
        )
        LigneCampagne.objects.create(campagne=campagne, support=self.panel, face=self.face)
        reservation = Reservation.objects.create(
            exploitation=demande.exploitation,
            client=client,
            nom='Réservation active',
            date_debut=timezone.make_aware(datetime.datetime.combine(self.start, datetime.time.min)),
            date_fin=timezone.make_aware(datetime.datetime.combine(self.end, datetime.time.min)),
            statut=STATUT_CONFIRMEE,
        )
        ReservationLigne.objects.create(
            reservation=reservation,
            support=self.panel,
            face=self.face,
        )
        demande.campagne = campagne
        demande.reservation = reservation
        demande.save(update_fields=['campagne', 'reservation'])

        self.assertTrue(demande.peut_modifier_emplacements)
        self.client.force_login(staff)
        response = self.client.get(
            reverse('demande_modifier', kwargs={'uuid': demande.uuid}),
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Modifiez les dates et les emplacements demandés')
        self.assertNotContains(response, 'name="contact"')
        self.assertContains(response, f'id="date-debut" value="{self.start.isoformat()}"')
        self.assertNotContains(
            response,
            f'id="date-debut" value="{self.start.isoformat()}" disabled',
        )
        availability = self.client.get(
            reverse('api_check_dispo', args=[0]),
            {'date_debut': self.start.isoformat(), 'date_fin': self.end.isoformat()},
        )
        self.assertEqual(availability.json()['faces'][str(self.face.pk)]['statut'], 'libre')
        updated_start = self.start + datetime.timedelta(days=2)
        updated_end = self.end + datetime.timedelta(days=2)
        form = Etape1Form(
            data={
                'faces_selectionnees': json.dumps([self.face.pk]),
                'supports_selectionnees': '[]',
                'date_debut': updated_start.isoformat(),
                'date_fin': updated_end.isoformat(),
            },
            exclude_demande_id=demande.pk,
            exclude_reservation_ids=[reservation.pk],
            exclude_campagne_ids=[campagne.pk],
            is_edit_mode=True,
            locations_only=True,
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertFalse(form.fields['date_debut'].disabled)

        other_support = Support.objects.create(
            code='HOLD-OTHER-PANEL',
            nom='Panneau de remplacement',
            type_support=Support.TYPE_PANNEAU,
            latitude=12.41,
            longitude=-1.51,
            ville='Ouagadougou',
        )
        other_face = FacePanneau.objects.create(
            support=other_support,
            label=FacePanneau.LABEL_A,
        )
        step1_response = self.client.post(reverse('demande_creation'), {
            'faces_selectionnees': json.dumps([self.face.pk, other_face.pk]),
            'supports_selectionnees': '[]',
            'date_debut': updated_start.isoformat(),
            'date_fin': updated_end.isoformat(),
            'panneaux_confreres': '[]',
            'tarifs_faces_par_format': '{}',
            'remises_faces_par_format': '{}',
            'frais_faces_par_format': '{}',
        })
        self.assertRedirects(
            step1_response,
            reverse('demande_creation_etape2'),
            fetch_redirect_response=False,
        )
        recap_response = self.client.post(reverse('demande_creation_etape2'))
        self.assertEqual(recap_response.status_code, 302)

        demande.refresh_from_db()
        campagne.refresh_from_db()
        reservation.refresh_from_db()
        expected_faces = {self.face.pk, other_face.pk}
        self.assertEqual(set(demande.faces_souhaitees.values_list('pk', flat=True)), expected_faces)
        self.assertEqual(set(campagne.lignes.values_list('face_id', flat=True)), expected_faces)
        self.assertEqual(set(reservation.lignes.values_list('face_id', flat=True)), expected_faces)
        self.assertEqual(demande.nom_campagne, 'Campagne conservée')
        self.assertEqual(demande.date_debut_souhaitee, updated_start)
        self.assertEqual(demande.date_fin_souhaitee, updated_end)
        self.assertEqual(campagne.date_debut, updated_start)
        self.assertEqual(campagne.date_fin, updated_end)
        self.assertEqual(
            reservation.date_debut,
            timezone.make_aware(datetime.datetime.combine(updated_start, datetime.time.min)),
        )
        self.assertEqual(
            reservation.date_fin,
            timezone.make_aware(datetime.datetime.combine(updated_end, datetime.time.max)),
        )

    def test_tarification_demande_validee_conserve_periodes_des_campagnes(self):
        self.client.force_login(get_user_model().objects.create_user(username='tarifs-staff', role='staff'))
        client = Client.objects.create(nom='Client des tarifs')
        self.panel.format = FormatSupport.objects.create(code='G12', dimensions='12 m²').code
        self.panel.save(update_fields=['format'])
        cle = cle_tarif_ville(self.panel.ville, self.panel.format)
        frais = cle_tarif_ville(self.panel.ville, 'parc:G12')
        demande = DemandeReservation.objects.create(
            client=client, nom_campagne='Nom conservé', statut=DemandeReservation.STATUT_VALIDEE,
            date_debut_souhaitee=self.start, date_fin_souhaitee=self.end,
            prix_faces_par_format={cle: '25000'}, tarif_mensuel_demande=True, tarif_faces_par_periode=True,
        )
        demande.faces_souhaitees.add(self.face)
        reservation = Reservation.objects.create(
            client=client, exploitation=demande.exploitation, statut=STATUT_CONFIRMEE,
            date_debut=timezone.make_aware(datetime.datetime.combine(self.start, datetime.time.min)),
            date_fin=timezone.make_aware(datetime.datetime.combine(self.end, datetime.time.max)),
        )
        ReservationLigne.objects.create(reservation=reservation, support=self.panel, face=self.face)
        for i in range(2):
            debut = self.start + datetime.timedelta(days=i * 3)
            campagne = Campagne.objects.create(
                client=client, nom=f'Campagne {i}', type_support='panneau', exploitation=demande.exploitation,
                reservation_origine=reservation, statut=Campagne.STATUT_TERMINEE,
                date_debut=debut, date_fin=debut + datetime.timedelta(days=2),
            )
            LigneCampagne.objects.create(campagne=campagne, support=self.panel, face=self.face)
        page = self.client.get(reverse('demande_modifier', args=[demande.uuid]), follow=True)
        self.assertContains(page, 'id="sec-tarif" open')
        self.assertNotContains(page, 'name="contact"')
        self.assertEqual(page.context['initial_tarifs_faces'][cle], '25000')
        data = {
            'date_debut': self.start.isoformat(), 'date_fin': self.end.isoformat(),
            'faces_selectionnees': json.dumps([self.face.pk]), 'supports_selectionnees': '[]',
            'panneaux_confreres': '[]', 'nom_campagne': 'Autre nom',
            'tarifs_faces_par_format': json.dumps({cle: '100000'}),
            'remises_faces_par_format': json.dumps({cle: {'unite': 'pourcentage', 'valeur': '10'}}),
            'frais_faces_par_format': json.dumps({frais: {'prix_affichage': '5000', 'prix_impression': '15000'}}),
        }
        invalide = {**data, 'frais_faces_par_format': json.dumps({frais: {'prix_affichage': '-5000'}})}
        self.assertContains(self.client.post(reverse('demande_creation'), invalide), 'Vérifiez les frais de pose')
        self.assertEqual(self.client.post(reverse('demande_creation'), data).status_code, 302)
        recap = reverse('demande_creation_etape2')
        self.assertEqual(self.client.get(recap).context['total_estimatif'], 130000)
        self.assertEqual(self.client.post(recap).status_code, 302)
        demande.refresh_from_db()
        reservation.refresh_from_db()
        self.assertEqual(demande.nom_campagne, 'Nom conservé')
        self.assertEqual(demande.prix_faces_par_format[cle], '100000')
        self.assertEqual(Decimal(reservation.prix_faces_par_format[cle]), 90000)
        for i, campagne in enumerate(demande.exploitation.campagnes.order_by('pk')):
            self.assertEqual(campagne.date_debut, self.start + datetime.timedelta(days=i * 3))
            self.assertEqual(Decimal(campagne.frais_faces_par_format[frais]['prix_affichage']), 5000)
            self.assertEqual(Decimal(campagne.frais_faces_par_format[frais]['prix_impression']), 15000)

    def test_validated_request_with_only_a_finished_campaign_can_be_edited(self):
        client = Client.objects.create(nom='Client campagne terminée')
        demande = DemandeReservation.objects.create(
            client=client,
            date_debut_souhaitee=self.start,
            date_fin_souhaitee=self.end,
            statut=DemandeReservation.STATUT_VALIDEE,
        )
        campagne = Campagne.objects.create(
            exploitation=demande.exploitation,
            client=client,
            nom='Campagne terminée sans réservation',
            type_support='panneau',
            date_debut=self.start,
            date_fin=self.end,
            statut=Campagne.STATUT_TERMINEE,
        )
        demande.campagne = campagne
        demande.save(update_fields=['campagne'])

        self.assertTrue(demande.peut_modifier_emplacements)

    def test_pending_draft_request_has_no_hold_by_default(self):
        demande = DemandeReservation.objects.create(
            nom_contact='Prospect D',
            societe='Société D',
            email='d@example.com',
            telephone='70000003',
            date_debut_souhaitee=self.start,
            date_fin_souhaitee=self.end,
            statut=DemandeReservation.STATUT_BROUILLON,
        )
        demande.faces_souhaitees.add(self.face)

        self.assertIsNone(demande.date_debut_blocage)
        self.assertIsNone(demande.date_fin_blocage)
        self.assertEqual(demande.jours_blocage_restants, 0)
        self.assertTrue(self.face.is_disponibles(self.start, self.end))

    def test_past_start_date_requires_edit_mode_or_allow_flag(self):
        previous = timezone.localdate() - datetime.timedelta(days=3)
        data = {'date_debut': previous.isoformat(), 'date_fin': self.end.isoformat()}
        creation = Etape1Form(data=data, has_external_panel=True)
        self.assertIn('date_debut', creation.errors)
        staff_creation = Etape1Form(
            data=data, allow_past_dates=True, has_external_panel=True,
        )
        self.assertTrue(staff_creation.is_valid(), staff_creation.errors)
        edition = Etape1Form(data=data, is_edit_mode=True, has_external_panel=True)
        self.assertTrue(edition.is_valid(), edition.errors)
        edition = Etape1Form(
            data={**data, 'date_fin': previous.isoformat()},
            is_edit_mode=True, has_external_panel=True,
        )
        self.assertIn('date_fin', edition.errors)

    def test_edit_mode_invalid_selection_mentions_modification(self):
        demande = DemandeReservation.objects.create(
            nom_contact='Prospect E',
            societe='Société E',
            email='e@example.com',
            telephone='70000004',
            date_debut_souhaitee=self.start,
            date_fin_souhaitee=self.end,
            statut=DemandeReservation.STATUT_EN_COURS,
        )
        demande.faces_souhaitees.add(self.face)

        form = Etape1Form(
            data={
                'faces_selectionnees': json.dumps([self.face.pk]),
                'supports_selectionnees': '[]',
                'date_debut': self.start.isoformat(),
                'date_fin': self.end.isoformat(),
            },
            is_edit_mode=True,
            exclude_demande_id=demande.pk,
        )

        self.assertTrue(form.is_valid(), form.errors)

    def test_api_check_dispo_blocks_faces_with_active_pending_demand_overlap(self):
        demande = DemandeReservation.objects.create(
            nom_contact='Prospect E',
            societe='Société E',
            email='e@example.com',
            telephone='70000004',
            date_debut_souhaitee=self.start,
            date_fin_souhaitee=self.end,
            date_debut_blocage=timezone.localdate(),
            date_fin_blocage=timezone.localdate() + datetime.timedelta(days=3),
            statut=DemandeReservation.STATUT_NOUVELLE,
        )
        demande.faces_souhaitees.add(self.face)

        url = reverse('api_check_dispo', args=[0])
        dates = {'date_debut': self.start.isoformat(), 'date_fin': self.end.isoformat()}
        response = self.client.get(url, dates)

        self.assertEqual(response.status_code, 200)
        public_status = {'statut': 'occupe', 'info': 'Occupé à cette période'}
        self.assertEqual(response.json()['faces'][str(self.face.pk)], public_status)

        staff = get_user_model().objects.create_user(username='dispo-staff', role='staff')
        self.client.force_login(staff)
        response = self.client.get(url, dates)
        self.assertIn(demande.societe, response.json()['faces'][str(self.face.pk)]['info'])
        self.assertIn(
            f"du {self.start:%d/%m/%Y} au {self.end:%d/%m/%Y}",
            response.json()['faces'][str(self.face.pk)]['info'],
        )
        response = self.client.get(url, {**dates, 'statuts_seuls': '1'})
        self.assertEqual(response.json()['faces'][str(self.face.pk)], public_status)

    def test_api_check_dispo_includes_campaign_and_reservation_periods(self):
        staff = get_user_model().objects.create_user(
            username='occupancy-staff',
            role='staff',
        )
        client = Client.objects.create(nom='Client occupation')
        campaign = Campagne.objects.create(
            client=client,
            nom='Campagne période connue',
            type_support='panneau',
            date_debut=self.start,
            date_fin=self.end,
            statut=Campagne.STATUT_EN_COURS,
        )
        LigneCampagne.objects.create(
            campagne=campaign,
            support=self.panel,
            face=self.face,
        )
        other_support = Support.objects.create(
            code='HOLD-RESERVED-PANEL',
            nom='Panneau réservation date',
            type_support=Support.TYPE_PANNEAU,
            latitude=12.42,
            longitude=-1.52,
            ville='Ouagadougou',
        )
        other_face = FacePanneau.objects.create(
            support=other_support,
            label=FacePanneau.LABEL_A,
        )
        reservation = Reservation.objects.create(
            client=client,
            nom='Réservation période connue',
            date_debut=timezone.make_aware(
                datetime.datetime.combine(self.start, datetime.time.min),
            ),
            date_fin=timezone.make_aware(
                datetime.datetime.combine(self.end, datetime.time.max),
            ),
            statut=STATUT_CONFIRMEE,
        )
        ReservationLigne.objects.create(
            reservation=reservation,
            support=other_support,
            face=other_face,
        )

        self.client.force_login(staff)
        response = self.client.get(
            reverse('api_check_dispo', args=[0]),
            {'date_debut': self.start.isoformat(), 'date_fin': self.end.isoformat()},
        )

        self.assertIn(
            f"du {self.start:%d/%m/%Y} au {self.end:%d/%m/%Y}",
            response.json()['faces'][str(self.face.pk)]['info'],
        )
        self.assertIn(
            f"du {self.start:%d/%m/%Y} au {self.end:%d/%m/%Y}",
            response.json()['faces'][str(other_face.pk)]['info'],
        )

    def test_api_check_dispo_excludes_own_hold_for_the_shared_request(self):
        token = uuid.uuid4()
        demande = DemandeReservation.objects.create(
            nom_contact='Prospect',
            societe='Société',
            email='prospect@example.com',
            telephone='70000004',
            date_debut_souhaitee=self.start,
            date_fin_souhaitee=self.end,
            date_debut_blocage=timezone.localdate(),
            date_fin_blocage=timezone.localdate() + datetime.timedelta(days=3),
            statut=DemandeReservation.STATUT_BROUILLON,
            token_partage=token,
        )
        demande.faces_souhaitees.add(self.face)
        url = reverse('api_check_dispo', args=[0])
        params = {
            'date_debut': self.start.isoformat(),
            'date_fin': self.end.isoformat(),
            'demande_partage': str(token),
        }
        response = self.client.get(url, params)
        self.assertEqual(response.json()['faces'][str(self.face.pk)]['statut'], 'occupe')

        self.client.get(reverse('portail:demande_partage', kwargs={'token': token}))
        response = self.client.get(url, params)
        self.assertEqual(response.json()['faces'][str(self.face.pk)]['statut'], 'libre')


class DemandeCreationViewTests(TestCase):
    def setUp(self):
        self.staff = get_user_model().objects.create_user(
            username='demande-creation-staff',
            password='test-password',
            role='staff',
        )
        self.client.force_login(self.staff)
        self.panel = Support.objects.create(
            code='DEMANDE-CREATE-PANEL',
            nom='Panneau test demande',
            type_support=Support.TYPE_PANNEAU,
            latitude=12.34,
            longitude=-1.52,
            ville='Ouagadougou',
        )
        self.face = FacePanneau.objects.create(
            support=self.panel,
            label=FacePanneau.LABEL_A,
        )
        self.start = datetime.date.today() + datetime.timedelta(days=10)
        self.end = self.start + datetime.timedelta(days=5)

    def test_reconduire_campagne_prefills_new_request_without_dates(self):
        annonceur = Client.objects.create(nom='Annonceur')
        agence = Client.objects.create(nom='Agence', type_entite=Client.TYPE_AGENCE)
        confrere = Confrere.objects.create(nom='Réseau test')
        support = SupportConfrere.objects.create(confrere=confrere, ville='Banfora', nombre_faces=2)
        panneau = ligne_support_confrere(support, ['B'])
        campagne = Campagne.objects.create(
            client=annonceur, agence=agence, nom='Campagne à reconduire',
            date_debut=self.start, date_fin=self.end, type_support='panneau',
            panneaux_confreres=[panneau],
        )
        LigneCampagne.objects.create(campagne=campagne, face=self.face)
        renew_url = reverse('campagne_reconduire', args=[campagne.pk])

        response = self.client.post(renew_url, follow=True)

        self.assertRedirects(response, reverse('demande_creation'))
        form = response.context['form']
        self.assertIsNone(form.initial['date_debut'])
        self.assertIsNone(form.initial['date_fin'])
        self.assertEqual(json.loads(form.initial['faces_selectionnees']), [self.face.pk])
        self.assertEqual(response.context['panneaux_confreres'], [panneau])
        self.assertEqual(response.context['nom_campagne'], campagne.nom)
        self.assertEqual(response.context['contact_form'].initial['client'], str(annonceur.pk))
        self.assertEqual(response.context['contact_form'].initial['agence'], str(agence.pk))
        self.assertFalse(DemandeReservation.objects.exists())

    def complete_step_one(self, **overrides):
        data = {
            'faces_selectionnees': json.dumps([self.face.pk]),
            'supports_selectionnees': '[]',
            'date_debut': self.start.isoformat(),
            'date_fin': self.end.isoformat(),
            'contact': 'Moussa Prospect',
            'societe': 'Nouvelle société',
            'email': 'moussa@example.com',
            'telephone': '71000000',
            'whatsapp': '72000000',
            'accepte_contact': 'on',
        }
        data.update(overrides)
        return self.client.post(reverse('demande_creation'), data)

    def complete_step_two(self):
        return self.client.post(reverse('demande_creation_etape2'), {})

    def test_nouvelle_demande_et_reconduction_preinitialisent_sans_modifier_la_source(self):
        FormatSupport.objects.create(code='REPRISE')
        self.panel.format = 'REPRISE'
        self.panel.save(update_fields=['format'])
        cle_frais = cle_tarif_ville(self.panel.ville, 'parc:REPRISE')
        annonceur = Client.objects.create(nom='Annonceur source')
        agence = Client.objects.create(nom='Agence source', type_entite=Client.TYPE_AGENCE)
        source = DemandeReservation.objects.create(
            client=annonceur,
            agence=agence,
            nom_contact='Contact source',
            societe='Société source',
            email='source@example.com',
            telephone='70000001',
            whatsapp='71000001',
            date_debut_souhaitee=self.start,
            date_fin_souhaitee=self.end,
            nom_campagne='Projet source',
            message='Message source',
            statut=DemandeReservation.STATUT_EN_COURS,
            prix_faces_par_format={'REPRISE': '12345'},
            remises_faces_par_format={'REPRISE': {'unite': 'pourcentage', 'valeur': '10'}},
            prix_affichage=2500,
            prix_impression=1500,
            frais_faces_par_format={
                cle_frais: {'prix_affichage': '2500', 'prix_impression': '1500'},
            },
            tarif_mensuel_demande=False,
        )
        source.faces_souhaitees.add(self.face)
        source.visuels.create(nom='visuel-source.png', contenu=b'visuel source')
        snapshot = {
            'dates': (source.date_debut_souhaitee, source.date_fin_souhaitee),
            'projet': (source.nom_campagne, source.message),
            'tarifs': (
                source.prix_faces_par_format,
                source.remises_faces_par_format,
                source.prix_affichage,
                source.prix_impression,
                source.frais_faces_par_format,
            ),
            'faces': list(source.faces_souhaitees.values_list('pk', flat=True)),
        }

        base_url = reverse('demande_creation')
        nouvelle = self.client.get(
            f'{base_url}?source={source.uuid}&mode=nouvelle',
            follow=True,
        )
        self.assertEqual(nouvelle.status_code, 200)
        self.assertEqual(nouvelle.context['contact_form'].initial['client'], str(annonceur.pk))
        self.assertEqual(nouvelle.context['contact_form'].initial['agence'], str(agence.pk))
        self.assertNotIn('contact', nouvelle.context['contact_form'].initial)
        self.assertEqual(nouvelle.context['form'].initial['faces_selectionnees'], '[]')
        self.assertEqual(nouvelle.context['nom_campagne'], '')

        reconduction = self.client.get(
            f'{base_url}?source={source.uuid}&mode=reconduction',
            follow=True,
        )
        self.assertEqual(reconduction.status_code, 200)
        self.assertEqual(reconduction.context['contact_form'].initial['contact'], source.nom_contact)
        self.assertEqual(reconduction.context['contact_form'].initial['telephone'], source.telephone)
        self.assertEqual(
            json.loads(reconduction.context['form'].initial['faces_selectionnees']),
            [self.face.pk],
        )
        self.assertEqual(reconduction.context['form'].initial['date_debut'], self.start.isoformat())
        self.assertEqual(reconduction.context['nom_campagne'], source.nom_campagne)
        self.assertEqual(reconduction.context['message'], source.message)
        self.assertEqual([visuel['nom'] for visuel in reconduction.context['visuels_demande']], ['visuel-source.png'])
        session = self.client.session
        self.assertEqual(session['gestion_demande_prix_faces'], source.prix_faces_par_format)
        self.assertEqual(session['gestion_demande_remises_faces'], source.remises_faces_par_format)
        self.assertEqual(session['gestion_demande_frais_formats'], source.frais_faces_par_format)
        self.assertFalse(session['gestion_demande_tarif_mensuel_avec_quinzaine'])

        nouveau_debut = self.start + datetime.timedelta(days=2)
        nouveau_fin = self.end + datetime.timedelta(days=2)
        self.assertRedirects(
            self.complete_step_one(
                date_debut=nouveau_debut.isoformat(),
                date_fin=nouveau_fin.isoformat(),
                nom_campagne=source.nom_campagne,
                message=source.message,
                tarifs_faces_par_format=json.dumps(source.prix_faces_par_format),
                remises_faces_par_format=json.dumps(source.remises_faces_par_format),
                frais_faces_par_format=json.dumps(source.frais_faces_par_format),
            ),
            reverse('demande_creation_etape2'),
        )
        self.assertEqual(self.complete_step_two().status_code, 302)
        copie = DemandeReservation.objects.exclude(pk=source.pk).get()
        self.assertEqual((copie.date_debut_souhaitee, copie.date_fin_souhaitee), (nouveau_debut, nouveau_fin))
        self.assertEqual(copie.nom_campagne, source.nom_campagne)
        self.assertEqual(copie.faces_souhaitees.get(), self.face)
        self.assertEqual(copie.prix_faces_par_format, source.prix_faces_par_format)
        self.assertEqual(copie.remises_faces_par_format, source.remises_faces_par_format)
        self.assertEqual(copie.frais_faces_par_format, source.frais_faces_par_format)
        self.assertEqual(copie.tarif_mensuel_demande, source.tarif_mensuel_demande)
        self.assertEqual(copie.visuels.get().contenu, b'visuel source')
        self.assertEqual(source.visuels.count(), 1)
        source.refresh_from_db()
        self.assertEqual((source.date_debut_souhaitee, source.date_fin_souhaitee), snapshot['dates'])
        self.assertEqual((source.nom_campagne, source.message), snapshot['projet'])
        self.assertEqual(
            (
                source.prix_faces_par_format,
                source.remises_faces_par_format,
                source.prix_affichage,
                source.prix_impression,
                source.frais_faces_par_format,
            ),
            snapshot['tarifs'],
        )
        self.assertEqual(list(source.faces_souhaitees.values_list('pk', flat=True)), snapshot['faces'])

    def test_actions_nouvelle_demande_et_reconduction_sur_details_staff(self):
        source = DemandeReservation.objects.create(
            nom_contact='Contact actions',
            societe='Société actions',
            email='actions@example.com',
            telephone='70000002',
            date_debut_souhaitee=self.start,
            date_fin_souhaitee=self.end,
            statut=DemandeReservation.STATUT_EN_COURS,
        )
        # Le détail staff redirige une demande liée vers son exploitation.
        source.exploitation.delete()
        demande_response = self.client.get(
            reverse('demande_detail', kwargs={'uuid': source.uuid}),
        )
        self.assertContains(demande_response, f'source={source.uuid}&amp;mode=nouvelle')
        self.assertContains(demande_response, f'source={source.uuid}&amp;mode=reconduction')

        from .exploitation_models import Exploitation

        exploitation = Exploitation.objects.create(
            demande=source,
            titre='Exploitation actions',
        )
        exploitation_response = self.client.get(
            reverse('exploitation_detail', kwargs={'pk': exploitation.pk}),
        )
        self.assertContains(exploitation_response, f'source={source.uuid}&amp;mode=nouvelle')
        self.assertContains(exploitation_response, f'source={source.uuid}&amp;mode=reconduction')

        self.client.force_login(get_user_model().objects.create_user(
            username='client-actions', role='client',
        ))
        self.assertEqual(
            self.client.get(
                f"{reverse('demande_creation')}?source={source.uuid}&mode=reconduction",
            ).status_code,
            403,
        )
        self.assertNotContains(
            self.client.get(reverse('demande_detail', kwargs={'uuid': source.uuid})),
            'mode=reconduction',
        )

    def test_demand_detail_sorts_requested_faces_and_screens_by_code(self):
        face_codes = ['OUA-013', 'BOB-019', 'OUA-008', 'BOB-014', 'BOB-021', 'OUA-024']
        faces = {}
        for code in face_codes:
            support = Support.objects.create(
                code=code,
                nom=f'Panneau {code}',
                type_support=Support.TYPE_PANNEAU,
                latitude=12.34,
                longitude=-1.52,
                ville='Ouagadougou',
            )
            faces[code] = FacePanneau.objects.create(support=support, label='A')
        screen_10 = Support.objects.create(
            code='SCREEN-010',
            nom='Écran 10',
            type_support=Support.TYPE_ECRAN,
            latitude=12.36,
            longitude=-1.54,
            ville='Ouagadougou',
        )
        screen_2 = Support.objects.create(
            code='SCREEN-002',
            nom='Écran 2',
            type_support=Support.TYPE_ECRAN,
            latitude=12.37,
            longitude=-1.55,
            ville='Ouagadougou',
        )
        demande = DemandeReservation.objects.create(
            nom_contact='Contact tri',
            societe='Société tri',
            email='tri@example.com',
            telephone='70000000',
            date_debut_souhaitee=self.start,
            date_fin_souhaitee=self.end,
            statut=DemandeReservation.STATUT_EN_COURS,
        )
        demande.faces_souhaitees.add(*(faces[code] for code in face_codes))
        demande.supports_souhaites.add(screen_10, screen_2)

        response = self.client.get(
            reverse('demande_detail', kwargs={'uuid': demande.uuid}),
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        codes_ordonnes = ['BOB-014', 'BOB-019', 'BOB-021', 'OUA-008', 'OUA-013', 'OUA-024']
        self.assertEqual(
            [face.support.code for face, _, _ in response.context['faces_chiffrees']],
            codes_ordonnes,
        )
        self.assertEqual(
            [support.code for support in response.context['supports_souhaites_tries']],
            ['SCREEN-002', 'SCREEN-010'],
        )
        content = response.content.decode()
        self.assertEqual(
            [content.index(code) for code in codes_ordonnes],
            sorted(content.index(code) for code in codes_ordonnes),
        )
        self.assertLess(content.index('SCREEN-002'), content.index('SCREEN-010'))

    def test_staff_can_create_or_edit_a_request_with_past_dates(self):
        create_page = self.client.get(reverse('demande_creation'))
        self.assertEqual(create_page.status_code, 200)
        for field_id in ('date-debut', 'date-fin'):
            match = re.search(
                rf'<input\b[^>]*\bid="{field_id}"[^>]*>',
                create_page.content.decode(),
            )
            self.assertIsNotNone(match)
            self.assertNotRegex(match.group(0), r'\bmin=')

        start = timezone.localdate() - datetime.timedelta(days=10)
        end = start + datetime.timedelta(days=5)
        response = self.complete_step_one(
            date_debut=start.isoformat(),
            date_fin=end.isoformat(),
        )
        self.assertRedirects(response, reverse('demande_creation_etape2'))

        demande = DemandeReservation.objects.create(
            nom_contact='Contact demande à modifier',
            societe='Société demande à modifier',
            email='modification-demande@example.com',
            telephone='70000000',
            date_debut_souhaitee=start,
            date_fin_souhaitee=end,
            statut=DemandeReservation.STATUT_EN_COURS,
        )
        demande.faces_souhaitees.add(self.face)
        edit_page = self.client.get(
            reverse('demande_modifier', kwargs={'uuid': demande.uuid}),
            follow=True,
        )
        self.assertEqual(edit_page.status_code, 200)
        for field_id in ('date-debut', 'date-fin'):
            match = re.search(
                rf'<input\b[^>]*\bid="{field_id}"[^>]*>',
                edit_page.content.decode(),
            )
            self.assertIsNotNone(match)
            self.assertNotRegex(match.group(0), r'\bmin=')
        response = self.complete_step_one(
            date_debut=start.isoformat(),
            date_fin=end.isoformat(),
        )
        self.assertRedirects(response, reverse('demande_creation_etape2'))

    def test_staff_can_add_missing_tariff_from_exploitation_detail(self):
        format_support = FormatSupport.objects.create(
            code='DEMANDE-EXPLOITATION-TARIF',
            categorie='Standard',
            dimensions='4m x 3m',
        )
        self.panel.format = format_support.code
        self.panel.save(update_fields=['format'])

        self.assertRedirects(
            self.complete_step_one(),
            reverse('demande_creation_etape2'),
        )
        self.assertEqual(self.complete_step_two().status_code, 302)
        demande = DemandeReservation.objects.get()
        detail_url = reverse('exploitation_detail', kwargs={'pk': demande.exploitation.pk})

        response = self.client.get(detail_url)
        self.assertTrue(response.context['tarifs_editables'])
        self.assertTrue(response.context['tarification_form'].table_rows)
        self.assertEqual(response.context['tarification']['tarifs_lignes'], [])
        self.assertContains(response, 'Modifier les tarifs')
        self.assertEqual(response.context['tarification_form'].table_rows[0]['tarif_form'].value(), None)

        form_data = {'action': 'modifier_tarification'}
        for field_name in response.context['tarification_form'].fields:
            if field_name.startswith('remise_unite_'):
                form_data[field_name] = 'pourcentage'
            elif field_name.startswith('tarif_'):
                form_data[field_name] = '-1'
            else:
                form_data[field_name] = ''

        invalid_response = self.client.post(detail_url, form_data)
        self.assertEqual(invalid_response.status_code, 200)
        self.assertTrue(invalid_response.context['tarification_form'].errors)
        self.assertContains(
            invalid_response,
            'id="tarification-demande" class="dr-tarif-disclosure" open',
        )
        demande.refresh_from_db()
        self.assertEqual(demande.prix_faces_par_format, {})

        form_data['tarif_0'] = '12500'
        response = self.client.post(detail_url, form_data)
        self.assertRedirects(response, detail_url, fetch_redirect_response=False)
        demande.refresh_from_db()
        self.assertEqual(list(demande.prix_faces_par_format.values()), ['12500'])
        self.assertTrue(
            demande.exploitation.historique.filter(
                description='Tarification de la demande modifiée',
            ).exists(),
        )

    def test_visuel_de_demande_est_conserve_et_telechargeable(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        contenu = b'%PDF-1.7\n'.ljust(10 * 1024 * 1024, b' ')
        fichier = SimpleUploadedFile('affiche.pdf', contenu, content_type='application/pdf')
        recap_url = reverse('demande_creation_etape2')
        self.assertRedirects(self.complete_step_one(visuels_demande=[fichier]), recap_url)
        self.assertContains(self.client.get(recap_url), 'affiche.pdf')
        self.assertEqual(self.complete_step_two().status_code, 302)
        demande = DemandeReservation.objects.get()
        visuel = demande.visuels.get()
        response = self.client.get(reverse('demande_visuel', args=[demande.uuid, visuel.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(b''.join(response.streaming_content), contenu)

    def test_apercu_du_visuel_dans_le_recap_reserve_a_la_session(self):
        from base64 import b64decode
        from django.core.files.uploadedfile import SimpleUploadedFile

        contenu = b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/l2sAAAAASUVORK5CYII=')
        fichier = SimpleUploadedFile('affiche.png', contenu, content_type='image/png')
        recap_url = reverse('demande_creation_etape2')
        self.assertRedirects(self.complete_step_one(visuels_demande=[fichier]), recap_url)
        recap = self.client.get(recap_url)
        url = reverse('demande_visuel_apercu', args=[recap.context['visuels_demande'][0]['pk']])
        self.assertContains(recap, f'src="{url}"')
        apercu = self.client.get(url)
        self.assertEqual(apercu['Content-Type'], 'image/png')
        self.assertEqual(apercu.content, contenu)
        autre_session = self.client_class()
        autre_session.force_login(self.staff)
        self.assertEqual(autre_session.get(url).status_code, 404)
        self.assertEqual(self.complete_step_two().status_code, 302)
        demande = DemandeReservation.objects.get()
        campagne_form = self.client.get(reverse('campagne_create', query={'demande': demande.uuid}))
        visuel = demande.visuels.get()
        url_enregistre = reverse('demande_visuel', args=[demande.uuid, visuel.pk])
        self.assertContains(campagne_form, f'src="{url_enregistre}?apercu=1"')
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as repertoire, self.settings(MEDIA_ROOT=repertoire):
            creation = self.client.post(reverse('campagne_create', query={'demande': demande.uuid}), {
                'nom': 'Campagne avec affiche', 'date_debut': self.start.isoformat(),
                'date_fin': self.end.isoformat(),
            })
            self.assertEqual(creation.status_code, 302)
            campagne = demande.exploitation.campagnes.get()
            with campagne.visuels.get().fichier.open('rb') as copie:
                self.assertEqual(copie.read(), contenu)
            self.client.post(reverse('campagne_suivi', args=[campagne.pk]), {'action': 'reprendre_visuels_demande'})
            self.assertEqual(campagne.visuels.count(), 1)

    def test_modifier_demande_ne_duplique_pas_un_visuel_identique(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        contenu = b'%PDF-1.7\n'
        recap_url = reverse('demande_creation_etape2')
        self.assertRedirects(self.complete_step_one(
            visuels_demande=[SimpleUploadedFile('affiche.pdf', contenu)],
        ), recap_url)
        self.assertEqual(self.complete_step_two().status_code, 302)
        demande = DemandeReservation.objects.get()

        self.assertEqual(self.client.get(reverse('demande_modifier', args=[demande.uuid])).status_code, 302)
        self.assertRedirects(self.complete_step_one(
            visuels_demande=[SimpleUploadedFile('affiche-copie.pdf', contenu)],
        ), recap_url)
        self.assertEqual(len(self.client.get(recap_url).context['visuels_demande']), 1)
        self.assertEqual(self.complete_step_two().status_code, 302)
        self.assertEqual(demande.visuels.count(), 1)

    def test_gerer_les_visuels_depuis_le_detail_de_la_demande(self):
        from tempfile import TemporaryDirectory
        from django.core.files.uploadedfile import SimpleUploadedFile

        self.complete_step_one()
        self.complete_step_two()
        demande = DemandeReservation.objects.get()
        url = reverse('demande_visuels_gerer', args=[demande.uuid])

        def ajouter(**contexte):
            fichier = SimpleUploadedFile('visuel.pdf', b'%PDF-1.7\n')
            return self.client.post(url, {'action': 'ajouter', 'visuels_demande': [fichier], **contexte})

        self.assertEqual(ajouter().status_code, 302)
        visuel = demande.visuels.get()
        self.assertEqual(self.client.post(url, {
            'action': 'supprimer', 'source': 'demande', 'visuel': visuel.pk,
        }).status_code, 302)
        self.assertFalse(demande.visuels.exists())

        campagne = Campagne.objects.create(
            nom='Campagne du dossier', client=demande.client, exploitation=demande.exploitation,
            date_debut=self.start, date_fin=self.end, type_support='panneau',
        )
        with TemporaryDirectory() as repertoire, self.settings(MEDIA_ROOT=repertoire):
            self.assertEqual(ajouter(campagne=campagne.pk).status_code, 302)
            visuel = campagne.visuels.get()
            with self.captureOnCommitCallbacks(execute=True):
                self.assertEqual(self.client.post(url, {
                    'action': 'supprimer', 'source': 'campagne', 'visuel': visuel.pk, 'campagne': campagne.pk,
                }).status_code, 302)
            self.assertFalse(campagne.visuels.exists())

    def test_tarif_de_quinze_jours_applique_uniquement_la_remise_saisie(self):
        format_support = FormatSupport.objects.create(code='QUINZAINE-12', dimensions='4 m × 3 m')
        self.panel.format = format_support.code
        self.panel.save(update_fields=['format'])
        periode = {
            'date_fin': (self.start + datetime.timedelta(days=14)).isoformat(),
            'tarifs_faces_par_format': json.dumps({self.panel.format: '10000'}),
        }
        recap_url = reverse('demande_creation_etape2')
        self.assertRedirects(self.complete_step_one(**periode), recap_url)
        self.assertEqual(self.client.get(recap_url).context['total_faces'], 10000)
        self.assertRedirects(self.complete_step_one(
            **periode, remises_faces_par_format=json.dumps({self.panel.format: {'unite': 'pourcentage', 'valeur': '35'}}),
        ), recap_url)
        recap = self.client.get(reverse('demande_creation_etape2'))
        self.assertEqual(recap.context['total_faces'], 6500)
        self.assertEqual(self.complete_step_two().status_code, 302)
        demande = DemandeReservation.objects.get()
        self.assertEqual(demande.prix_faces_par_format[self.panel.format], '10000')
        self.assertEqual(self.client.post(reverse('demande_valider', args=[demande.uuid])).status_code, 302)
        self.assertEqual(Reservation.objects.get().montant_total(), 6500)

    def test_trois_mois_calendaires_sont_factures_trois_mois(self):
        self.assertEqual(coefficient_tarif_mensuel(datetime.date(2027, 3, 1), datetime.date(2027, 5, 31)), 3)

    def test_impression_par_type_et_quantite_sur_une_demande(self):
        format_support = FormatSupport.objects.create(
            code='IMPRESSION-12M2', categorie='Standard', dimensions='12 m²',
        )
        self.panel.format = format_support.code
        self.panel.save(update_fields=['format'])
        faces = [self.face.pk]
        for index in range(4):
            support = Support.objects.create(
                code=f'IMPRESSION-{index}', type_support=Support.TYPE_PANNEAU,
                format=format_support.code, ville=self.panel.ville,
                latitude=12.34, longitude=-1.52,
            )
            faces.append(FacePanneau.objects.create(support=support, label=FacePanneau.LABEL_A).pk)
        cle = cle_tarif_ville(self.panel.ville, f'parc:{format_support.code}')
        impressions = [
            {'type': 'dos_bleu', 'quantite': 2, 'prix': '5000'},
            {'type': 'bache', 'quantite': 3, 'prix': '12000'},
        ]
        frais = json.dumps({cle: {'impressions': impressions}})

        refus = self.complete_step_one(
            faces_selectionnees=json.dumps(faces[:-1]), frais_faces_par_format=frais,
        )
        self.assertContains(refus, 'Le nombre de faces à imprimer ne peut pas dépasser')
        response = self.complete_step_one(
            faces_selectionnees=json.dumps(faces), frais_faces_par_format=frais,
        )
        self.assertRedirects(response, reverse('demande_creation_etape2'))
        recap = self.client.get(reverse('demande_creation_etape2'))
        self.assertEqual(recap.context['total_impression'], 46000)
        self.assertContains(recap, 'Dos bleu')
        self.assertContains(recap, 'Bâche')

        self.assertEqual(self.complete_step_two().status_code, 302)
        demande = DemandeReservation.objects.get()
        self.assertEqual(demande.frais_faces_par_format[cle]['impressions'], impressions)
        exploitation = demande.exploitation
        self.assertEqual(exploitation.responsable, self.staff)
        self.assertRedirects(
            self.client.get(reverse('demande_detail', args=[demande.uuid])),
            reverse('exploitation_detail', args=[exploitation.pk]),
        )
        fiche = self.client.get(reverse('exploitation_detail', args=[exploitation.pk]))
        self.assertNotContains(fiche, 'Impression groupée')
        self.assertEqual(
            sorted(frais['impression'] for _, _, frais in fiche.context['faces_chiffrees']),
            [5000, 5000, 12000, 12000, 12000],
        )
        self.assertEqual(self.client.post(reverse('demande_valider', args=[demande.uuid])).status_code, 302)
        reservation = Reservation.objects.get()
        self.assertEqual(reservation.statut, STATUT_CONFIRMEE)
        exploitation.refresh_from_db()
        self.assertEqual(reservation.exploitation_id, exploitation.pk)
        fiche = self.client.get(reverse('exploitation_detail', args=[exploitation.pk]))
        self.assertContains(fiche, f"{reverse('campagne_create')}?reservation={reservation.reference}")
        self.assertEqual(reservation.montant_total(), 46000)
        response = self.client.post(reverse('campagne_create'), {
            'reservation_reference': reservation.reference,
            'client': str(reservation.client_id),
            'annonceur': reservation.client.nom,
            'nom': 'Campagne impression par type',
            'date_debut': self.start.isoformat(),
            'date_fin': self.end.isoformat(),
            'type_support': 'panneau',
            'nombre_visuels': '1',
        })
        self.assertEqual(response.status_code, 302)
        campagne = Campagne.objects.get()
        self.assertEqual(campagne.montant_total_impression(), 46000)
        self.client.force_login(get_user_model().objects.create_user(username='client-impression', role='client'))
        detail = self.client.get(reverse('campagne_detail', args=[campagne.pk]))
        self.assertEqual(detail.context['totaux_campagne']['impression'], 46000)
        self.assertContains(detail, 'Impression Dos bleu')

    def test_prospect_form_allows_account_type_client_or_agency(self):
        form = DemandeGestionContactForm(data={
            'type_client': DemandeReservation.TYPE_CLIENT_NOUVEAU,
            'type_compte': Client.TYPE_AGENCE,
            'nom_contact': 'Agence SARL',
            'societe': 'Agence SARL',
            'email': 'agence@example.com',
            'telephone': '70000009',
            'adresse': 'Ouagadougou',
            'agence': '',
            'accepte_contact': 'on',
        })

        self.assertIn('type_compte', form.fields)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data['type_compte'], Client.TYPE_AGENCE)

    def test_contact_form_allows_empty_accounts_and_creates_new_client_data(self):
        form = DemandeGestionContactForm(data={
            'client': '',
            'agence': '',
            'contact': 'Nouveau Contact',
            'telephone': '70000019',
            'email': 'nouveau@example.com',
            'societe': 'Nouvelle Société SARL',
            'accepte_contact': 'on',
        })

        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data['type_client'], DemandeReservation.TYPE_CLIENT_NOUVEAU)
        self.assertEqual(form.cleaned_data['primary'], 'client')
        self.assertEqual(form.cleaned_data['new_client']['nom'], 'Nouvelle Société SARL')
        self.assertEqual(form.cleaned_data['new_client']['type_entite'], Client.TYPE_CLIENT)

    def test_contact_form_allows_agency_without_client_selection(self):
        agence = Client.objects.create(
            nom='Agence sans client',
            type_entite=Client.TYPE_AGENCE,
            email='agence-only@example.com',
            telephone='70000020',
        )

        form = DemandeGestionContactForm(data={
            'client': '',
            'agence': agence.pk,
            'contact': 'Contact agence',
            'telephone': '70000021',
            'email': 'contact-agence@example.com',
            'societe': '',
            'accepte_contact': 'on',
        })

        self.assertTrue(form.is_valid(), form.errors)
        self.assertIsNone(form.cleaned_data['new_client'])
        self.assertEqual(form.cleaned_data['societe'], 'Agence sans client')

    def test_client_and_agency_selectors_accept_either_account_but_require_distinct_accounts(self):
        client = Client.objects.create(
            nom='Client sélectionnable comme agence',
            type_entite=Client.TYPE_CLIENT,
            email='client-agence@example.com',
            telephone='70000022',
        )
        agence = Client.objects.create(
            nom='Agence sélectionnable comme client',
            type_entite=Client.TYPE_AGENCE,
            email='agence-client@example.com',
            telephone='70000023',
        )
        data = {
            'client': agence.pk,
            'agence': client.pk,
            'contact': 'Contact principal',
            'telephone': '70000024',
            'email': 'contact@example.com',
        }

        form = DemandeGestionContactForm(data=data)

        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data['client'], agence)
        self.assertEqual(form.cleaned_data['agence'], client)

        duplicate_data = {**data, 'agence': agence.pk}
        duplicate_form = DemandeGestionContactForm(data=duplicate_data)

        self.assertFalse(duplicate_form.is_valid())
        self.assertIn('agence', duplicate_form.errors)

    def test_cross_role_accounts_prefill_and_save_on_demand(self):
        client = Client.objects.create(
            nom='Client sélectionné comme agence',
            type_entite=Client.TYPE_CLIENT,
            email='client-agence@example.com',
            telephone='70000025',
            contact_nom='Contact client',
        )
        agence = Client.objects.create(
            nom='Agence sélectionnée comme client',
            type_entite=Client.TYPE_AGENCE,
            email='agence-client@example.com',
            telephone='70000026',
            contact_nom='Contact agence',
        )

        response = self.client.get(reverse('demande_creation'))
        self.assertEqual(response.status_code, 200)
        client_profiles = json.loads(response.context['client_contact_data'])
        agency_profiles = json.loads(response.context['agence_contact_data'])
        for account in (client, agence):
            self.assertEqual(
                client_profiles[str(account.pk)]['contact_nom'],
                account.contact_nom,
            )
            self.assertEqual(
                agency_profiles[str(account.pk)]['contact_nom'],
                account.contact_nom,
            )

        response = self.complete_step_one(
            client=agence.pk,
            agence=client.pk,
        )
        self.assertRedirects(response, reverse('demande_creation_etape2'))
        response = self.complete_step_two()
        demande = DemandeReservation.objects.get()
        self.assertRedirects(
            response,
            reverse('demande_detail', kwargs={'uuid': demande.uuid}),
            fetch_redirect_response=False,
        )
        self.assertEqual(demande.client, agence)
        self.assertEqual(demande.agence, client)

    def test_contact_form_preserves_existing_company_name_without_function_field(self):
        client = Client.objects.create(
            nom='Client société',
            type_entite=Client.TYPE_CLIENT,
            email='client@example.com',
            telephone='70000013',
            contact_nom='Jean Client',
        )

        form = DemandeGestionContactForm(data={
            'client': client.pk,
            'contact': 'Amina Contact',
            'telephone': '70000014',
            'email': 'amina@example.com',
            'societe': 'Société propre',
            'accepte_contact': 'on',
        })

        self.assertTrue(form.is_valid(), form.errors)
        self.assertNotIn('fonction', form.fields)
        self.assertEqual(form.cleaned_data['societe'], 'Société propre')

    def test_demand_allows_linking_an_agency(self):
        agence = Client.objects.create(
            nom='Agence de test',
            type_entite=Client.TYPE_AGENCE,
            email='agence-test@example.com',
            telephone='70000011',
        )

        demande = DemandeReservation.objects.create(
            nom_contact='Client Test',
            societe='Société Test',
            email='client-test@example.com',
            telephone='70000012',
            date_debut_souhaitee=self.start,
            date_fin_souhaitee=self.end,
            statut=DemandeReservation.STATUT_NOUVELLE,
            agence=agence,
        )

        self.assertEqual(demande.agence, agence)
        self.assertEqual(demande.agence_id, agence.pk)

    def test_form_uses_selected_client_or_agency_name_as_company(self):
        agence = Client.objects.create(
            nom='Agence commerciale SARL',
            type_entite=Client.TYPE_AGENCE,
            email='agence-company@example.com',
            telephone='70000015',
        )
        client = Client.objects.create(
            nom='Client entreprise SA',
            type_entite=Client.TYPE_CLIENT,
            email='client-company@example.com',
            telephone='70000016',
        )

        client_form = DemandeGestionContactForm(data={
            'client': client.pk,
            'agence': agence.pk,
            'contact': 'Sonia Contact',
            'telephone': '70000018',
            'email': 'sonia@example.com',
            'accepte_contact': 'on',
        })
        self.assertTrue(client_form.is_valid(), client_form.errors)
        self.assertEqual(client_form.cleaned_data['societe'], 'Client entreprise SA')

        agency_only_form = DemandeGestionContactForm(data={
            'client': client.pk,
            'agence': agence.pk,
            'contact': 'Amina Contact',
            'telephone': '70000017',
            'email': 'amina@example.com',
            'societe': '',
            'accepte_contact': 'on',
        })
        self.assertTrue(agency_only_form.is_valid(), agency_only_form.errors)
        self.assertEqual(agency_only_form.cleaned_data['societe'], 'Client entreprise SA')

    def test_same_format_has_distinct_prices_and_fees_by_city(self):
        standard = FormatSupport.objects.create(code='CITY-PRICE', categorie='12m²', dimensions='4m x 3m')
        self.panel.format = standard.code
        self.panel.save(update_fields=['format'])
        autre_support = Support.objects.create(
            code='CITY-PRICE-BOBO', nom='Panneau Bobo', type_support=Support.TYPE_PANNEAU,
            format=standard.code, latitude=11.18, longitude=-4.29, ville='Bobo-Dioulasso',
        )
        autre_face = FacePanneau.objects.create(support=autre_support, label=FacePanneau.LABEL_A)
        ouaga = cle_tarif_ville(self.panel.ville, standard.code)
        bobo = cle_tarif_ville(autre_support.ville, standard.code)
        prix = {ouaga: '100000', bobo: '60000'}
        frais = {
            cle_tarif_ville(self.panel.ville, f'parc:{standard.code}'): {'prix_affichage': '5000'},
            cle_tarif_ville(autre_support.ville, f'parc:{standard.code}'): {'prix_affichage': '2000'},
        }
        response = self.complete_step_one(
            faces_selectionnees=json.dumps([self.face.pk, autre_face.pk]),
            tarifs_faces_par_format=json.dumps(prix),
            remises_faces_par_format=json.dumps({bobo: {'unite': 'fcfa', 'valeur': '2000'}}),
            frais_faces_par_format=json.dumps(frais),
        )
        self.assertRedirects(response, reverse('demande_creation_etape2'))
        recap = self.client.get(reverse('demande_creation_etape2'))
        self.assertEqual(recap.context['total_estimatif'], 165000)
        self.assertEqual({ligne['prix_net'] for ligne in recap.context['tarifs_lignes']}, {100000, 58000})
        self.complete_step_two()
        demande = DemandeReservation.objects.get()
        self.assertEqual(demande.prix_faces_par_format, prix)
        detail = self.client.get(reverse('demande_detail', kwargs={'uuid': demande.uuid}), follow=True)
        self.assertEqual(detail.context['tarification']['total_estimatif'], 165000)
        self.assertNotContains(detail, 'Tarification par ville et format')
        self.assertContains(detail, 'Total par prestation')
        self.assertContains(detail, '>Pose</span>')
        self.assertContains(detail, '>Impression</span>')
        self.assertEqual(
            {face.support.ville: montant for face, montant, _ in detail.context['faces_chiffrees']},
            {'Ouagadougou': 100000, 'Bobo-Dioulasso': 58000},
        )
        campagne_form = self.client.get(reverse('campagne_create'), {'demande': demande.uuid})
        self.assertEqual(
            {ligne['ville']: ligne['prix'] for ligne in campagne_form.context['tarifs_demande_par_format']},
            {'Ouagadougou': 100000, 'Bobo-Dioulasso': 58000},
        )
        self.assertEqual(campagne_form.context['totaux_tarifs_categories'], [('12m²', 165000)])
        self.assertEqual(campagne_form.context['total_tarifs_estimatif'], 165000)
        self.assertNotContains(campagne_form, '>Tarification</h2>')
        self.client.post(reverse('demande_valider', kwargs={'uuid': demande.uuid}))
        reservation = Reservation.objects.get()
        self.assertEqual(reservation.montant_total(), 165000)
        detail = self.client.get(reverse('reservation_detail', args=[reservation.client_id, reservation.pk]), follow=True)
        self.assertEqual(detail.context['exploitation'].pk, reservation.exploitation_id)
        self.assertEqual(detail.context['tarification']['total_estimatif'], 165000)
        response = self.client.post(reverse('campagne_create'), {
            'reservation_reference': reservation.reference,
            'client': str(reservation.client_id),
            'annonceur': reservation.client.nom,
            'nom': 'Campagne tarifs par ville',
            'date_debut': self.start.isoformat(),
            'date_fin': self.end.isoformat(),
            'type_support': 'panneau',
            'nombre_visuels': '1',
        })
        self.assertEqual(response.status_code, 302, response.context['form'].errors if response.status_code == 200 else '')
        campagne = Campagne.objects.get(nom='Campagne tarifs par ville')
        self.assertEqual(campagne.prix_faces_par_format, reservation.prix_faces_par_format)
        self.client.force_login(get_user_model().objects.create_user(username='client-tarifs', role='client'))
        detail = self.client.get(reverse('campagne_detail', args=[campagne.pk]))
        self.assertEqual(
            {ligne['support'].ville: ligne['prix_unitaire'] for ligne in detail.context['support_rows']},
            {'Ouagadougou': 100000, 'Bobo-Dioulasso': 58000},
        )
        self.assertEqual(detail.context['totaux_campagne']['total'], 165000)

    def test_format_prices_and_discounts_flow_from_demand_to_reservation(self):
        standard = FormatSupport.objects.create(
            code='DEMANDE-PRICE-STANDARD',
            categorie='Standard',
            dimensions='4m x 3m',
        )
        geant = FormatSupport.objects.create(
            code='DEMANDE-PRICE-GEANT',
            categorie='Géant',
            dimensions='8m x 4m',
        )
        self.panel.format = standard.code
        self.panel.save(update_fields=['format'])
        other_panel = Support.objects.create(
            code='DEMANDE-PRICE-PANEL-2',
            nom='Panneau grand format',
            type_support=Support.TYPE_PANNEAU,
            format=geant.code,
            latitude=12.35,
            longitude=-1.53,
            ville='Ouagadougou',
        )
        other_face = FacePanneau.objects.create(
            support=other_panel,
            label=FacePanneau.LABEL_A,
        )
        tarifs = {
            standard.code: '12500',
            geant.code: '21000',
        }
        remises = {
            standard.code: {'unite': 'pourcentage', 'valeur': '10'},
            geant.code: {'unite': 'fcfa', 'valeur': '2000'},
        }

        frais = {
            f'parc:{standard.code}': {'prix_affichage': '1500', 'prix_impression': '2000'},
            f'parc:{geant.code}': {'prix_affichage': '2500', 'prix_impression': '3500'},
        }
        response = self.complete_step_one(
            faces_selectionnees=json.dumps([self.face.pk, other_face.pk]),
            tarifs_faces_par_format=json.dumps(tarifs),
            remises_faces_par_format=json.dumps(remises),
            date_fin=(self.start + datetime.timedelta(days=44)).isoformat(),
            frais_faces_par_format=json.dumps(frais),
        )
        self.assertRedirects(response, reverse('demande_creation_etape2'))
        recap = self.client.get(reverse('demande_creation_etape2'))
        self.assertEqual(recap.context['total_faces'], 60500)
        self.assertEqual(recap.context['total_affichage'], 4000)
        self.assertEqual(recap.context['total_impression'], 5500)
        self.assertEqual(recap.context['total_estimatif'], 70000)
        self.assertRedirects(
            self.complete_step_two(),
            reverse(
                'demande_detail',
                kwargs={'uuid': DemandeReservation.objects.get().uuid},
            ),
            fetch_redirect_response=False,
        )
        demande = DemandeReservation.objects.get()
        self.assertEqual(demande.prix_faces_par_format, tarifs)
        self.assertEqual(demande.remises_faces_par_format, remises)
        self.assertEqual(demande.frais_faces_par_format, frais)
        campagne_form = self.client.get(f"{reverse('campagne_create')}?demande={demande.uuid}")
        self.assertContains(campagne_form, 'Tarifs repris de la demande par format')
        self.assertIsNone(campagne_form.context['form'].initial['prix'])
        self.assertEqual(
            {ligne['prix'] for ligne in campagne_form.context['tarifs_demande_par_format']},
            {22500, 38000},
        )

        response = self.client.post(
            reverse('demande_valider', kwargs={'uuid': demande.uuid}),
        )
        self.assertRedirects(
            response,
            reverse('demande_detail', kwargs={'uuid': demande.uuid}),
            fetch_redirect_response=False,
        )
        reservation = Reservation.objects.get()
        self.assertEqual(reservation.prix_faces_par_format, {
            standard.code: '22500.00',
            geant.code: '38000.00',
        })
        self.assertEqual(reservation.nombre_mois_factures(), 2)
        self.assertTrue(reservation.tarif_faces_par_periode)
        self.assertEqual(reservation.montant_total(), 70000)
        self.assertEqual(reservation.frais_faces_par_format, frais)
        detail_response = self.client.get(
            reverse(
                'reservation_detail',
                kwargs={
                    'client_pk': reservation.client_id,
                    'resa_pk': reservation.pk,
                },
            ),
            follow=True,
        )
        self.assertEqual(detail_response.status_code, 200)
        self.assertContains(detail_response, 'Tarif / face')

    def test_format_price_is_optional_and_retained_when_contact_is_invalid(self):
        format_support = FormatSupport.objects.create(
            code='DEMANDE-PRICE-REQUIRED',
            categorie='Standard',
            dimensions='4m x 3m',
        )
        self.panel.format = format_support.code
        self.panel.save(update_fields=['format'])

        response = self.complete_step_one()

        self.assertRedirects(response, reverse('demande_creation_etape2'))

        response = self.complete_step_one(
            email='adresse-invalide',
            tarifs_faces_par_format=json.dumps({format_support.code: '15000'}),
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'montant mensuel valide')
        self.assertContains(response, '15000')

    def test_campaign_months_use_thirty_day_billing_periods(self):
        debut = datetime.date(2026, 1, 1)
        self.assertEqual(
            Campagne(
                date_debut=debut,
                date_fin=debut + datetime.timedelta(days=14),
            ).nombre_mois_factures(),
            1,
        )
        self.assertEqual(
            Campagne(
                date_debut=debut,
                date_fin=debut + datetime.timedelta(days=34),
            ).nombre_mois_factures(),
            2,
        )
        self.assertEqual(
            Reservation(
                date_debut=timezone.make_aware(
                    datetime.datetime.combine(debut, datetime.time.min)
                ),
                date_fin=timezone.make_aware(
                    datetime.datetime.combine(
                        debut + datetime.timedelta(days=14),
                        datetime.time.max,
                    )
                ),
            ).nombre_mois_factures(),
            1,
        )
        self.assertEqual(
            Reservation(
                date_debut=timezone.make_aware(
                    datetime.datetime.combine(debut, datetime.time.min)
                ),
                date_fin=timezone.make_aware(
                    datetime.datetime.combine(
                        debut + datetime.timedelta(days=34),
                        datetime.time.max,
                    )
                ),
            ).nombre_mois_factures(),
            2,
        )

    def test_staff_location_filters_are_before_broadcast_period(self):
        response = self.client.get(reverse('demande_creation'))
        content = response.content.decode()
        self.assertLess(
            content.index('Filtres des emplacements'),
            content.index('Période de diffusion'),
        )

    def test_staff_tariff_controls_are_below_period_and_outside_selection_panel(self):
        response = self.client.get(reverse('demande_creation'))
        content = response.content.decode()
        period_index = content.index('Période de diffusion')
        tariff_index = content.index('id="tarification-faces"')
        locations_index = content.index('>Emplacements</h2>')
        selection_form_index = content.index('<form method="post" id="form-etape1">')

        self.assertLess(period_index, tariff_index)
        self.assertLess(tariff_index, locations_index)
        self.assertLess(tariff_index, selection_form_index)

    def test_default_demands_list_shows_every_status(self):
        statuts = [statut for statut, _ in DemandeReservation.STATUT_CHOICES]
        for index, statut in enumerate(statuts):
            DemandeReservation.objects.create(
                type_client=DemandeReservation.TYPE_CLIENT_NOUVEAU,
                nom_contact=f'Prospect {index}',
                email=f'prospect-{index}@example.com',
                telephone=f'7100000{index}',
                date_debut_souhaitee=self.start,
                date_fin_souhaitee=self.end,
                statut=statut,
            )
        for index in range(16):
            DemandeReservation.objects.create(
                type_client=DemandeReservation.TYPE_CLIENT_NOUVEAU,
                nom_contact=f'Autre prospect {index}',
                email=f'autre-prospect-{index}@example.com',
                telephone=f'720000{index:02d}',
                date_debut_souhaitee=self.start,
                date_fin_souhaitee=self.end,
                statut=DemandeReservation.STATUT_NOUVELLE,
            )

        response = self.client.get(reverse('demandes_liste'))
        nombre_demandes = len(statuts) + 16

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['demandes'].count(), nombre_demandes)
        self.assertEqual(response.context['compteurs']['total'], nombre_demandes)
        self.assertContains(response, 'data-client-pagination data-page-size="20"')
        self.assertContains(response, 'data-client-pagination-controls')
        self.assertEqual(
            response.content.decode().count('data-client-page-item>'),
            nombre_demandes,
        )
        for statut in statuts:
            self.assertContains(response, f'dl-row dl-st-{statut}')

        filtered_response = self.client.get(
            reverse('demandes_liste'),
            {'statut': DemandeReservation.STATUT_VALIDEE},
        )
        self.assertEqual(filtered_response.context['demandes'].count(), 1)

    def test_confirmation_page_renders_the_styled_status_header(self):
        demande = DemandeReservation.objects.create(
            type_client=DemandeReservation.TYPE_CLIENT_NOUVEAU,
            nom_contact='Prospect confirmation',
            societe='Société confirmation',
            email='confirmation@example.com',
            telephone='70000000',
            date_debut_souhaitee=self.start,
            date_fin_souhaitee=self.end,
            statut=DemandeReservation.STATUT_NOUVELLE,
            token_partage=uuid.uuid4(),
        )
        demande.faces_souhaitees.add(self.face)

        response = self.client.get(
            reverse('portail:confirmation', kwargs={'uuid': demande.uuid})
        )

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'portail/confirmation.html')
        self.assertTrue(response.context['hide_portal_navigation'])
        self.assertContains(response, 'class="confirmation confirmation-header"')
        self.assertContains(response, 'Demande envoyée avec succès !')
        self.assertContains(response, 'Référence de demande')
        self.assertNotContains(response, 'alt="Logo"')
        self.assertNotContains(response, 'class="nav-label">Menu')
        self.assertNotContains(response, 'Suivre une autre demande')
        self.assertNotContains(response, 'Obtenir un devis gratuit')
        self.assertNotContains(response, 'class="cta-final"')
        self.assertContains(response, 'class="main-wrap no-sidebar"')

    def test_client_can_update_and_confirm_shared_request_before_staff_approval(self):
        standard_format = FormatSupport.objects.create(
            code='DEMANDE-CLIENT-STANDARD',
            categorie='Standard',
            dimensions='4m x 3m',
        )
        self.panel.format = standard_format.code
        self.panel.save(update_fields=['format'])
        client_obj = Client.objects.create(
            nom='Annonceur existant',
            contact_nom='Awa Contact',
            telephone='70000000',
            email='awa@example.com',
        )

        self.assertRedirects(
            self.complete_step_one(
                client=client_obj.pk,
                contact='Awa Contact',
                societe='',
                email='awa@example.com',
                telephone='70000000',
                accepte_contact='on',
            ),
            reverse('demande_creation_etape2'),
        )
        recap_response = self.client.get(reverse('demande_creation_etape2'))
        self.assertContains(recap_response, 'Awa Contact')
        self.assertContains(recap_response, '70000000')
        self.assertContains(recap_response, 'awa@example.com')

        response = self.complete_step_two()

        self.assertRedirects(
            response,
            reverse('demande_detail', kwargs={'uuid': DemandeReservation.objects.get().uuid}),
            fetch_redirect_response=False,
        )
        demande = DemandeReservation.objects.get()
        self.assertEqual(demande.statut, DemandeReservation.STATUT_EN_COURS)
        self.assertEqual(demande.traite_par, self.staff)
        self.assertEqual(demande.client, client_obj)
        self.assertEqual(demande.reference_client_saisie, client_obj.reference)
        self.assertEqual(demande.nom_contact, 'Awa Contact')
        self.assertEqual(demande.societe, 'Annonceur existant')
        self.assertEqual(demande.nom_campagne, '')
        self.assertEqual(demande.message, '')
        self.assertTrue(demande.accepte_contact)
        self.assertEqual(list(demande.faces_souhaitees.all()), [self.face])

        detail_response = self.client.get(
            reverse('demande_detail', kwargs={'uuid': demande.uuid}), follow=True
        )
        self.assertContains(detail_response, 'Autoriser la modification client')
        self.assertContains(detail_response, 'Autoriser la modification client')
        self.assertContains(detail_response, 'Créer une réservation')
        self.assertContains(detail_response, 'Refuser la demande')
        self.assertNotContains(detail_response, 'id="demande-share-url"')
        self.assertRedirects(
            self.client.get(
                reverse('portail:demande_partage', kwargs={'token': demande.token_partage})
            ),
            reverse('portail:confirmation', kwargs={'uuid': demande.uuid}),
        )
        response = self.client.post(
            reverse('demande_autoriser_modification', kwargs={'uuid': demande.uuid}),
        )
        self.assertRedirects(
            response,
            reverse('demande_detail', kwargs={'uuid': demande.uuid}),
            fetch_redirect_response=False,
        )
        demande.refresh_from_db()
        self.assertEqual(demande.statut, DemandeReservation.STATUT_BROUILLON)
        detail_response = self.client.get(
            reverse('demande_detail', kwargs={'uuid': demande.uuid}), follow=True
        )
        self.assertContains(detail_response, 'id="demande-share-url"')
        self.assertContains(detail_response, 'Désactiver la modification client')
        self.assertNotContains(detail_response, 'Modification gestionnaire')
        self.assertNotContains(detail_response, 'Créer une réservation')
        self.assertNotContains(detail_response, 'Refuser la demande')
        self.assertRedirects(
            self.client.get(
                reverse('demande_modifier', kwargs={'uuid': demande.uuid})
            ),
            reverse('demande_detail', kwargs={'uuid': demande.uuid}),
            fetch_redirect_response=False,
        )
        self.client.post(
            reverse('demande_autoriser_modification', kwargs={'uuid': demande.uuid}),
        )
        demande.refresh_from_db()
        self.assertEqual(demande.statut, DemandeReservation.STATUT_EN_COURS)
        detail_response = self.client.get(
            reverse('demande_detail', kwargs={'uuid': demande.uuid}), follow=True
        )
        self.assertContains(detail_response, 'Autoriser la modification client')
        self.assertContains(detail_response, 'Modifier')
        self.assertRedirects(
            self.client.get(
                reverse('portail:demande_partage', kwargs={'token': demande.token_partage})
            ),
            reverse('portail:confirmation', kwargs={'uuid': demande.uuid}),
        )
        self.client.post(
            reverse('demande_autoriser_modification', kwargs={'uuid': demande.uuid}),
        )
        demande.refresh_from_db()
        self.assertEqual(demande.statut, DemandeReservation.STATUT_BROUILLON)

        other_panel = Support.objects.create(
            code='DEMANDE-CLIENT-EDIT-PANEL',
            nom='Panneau modifié par le client',
            type_support=Support.TYPE_PANNEAU,
            format=standard_format.code,
            latitude=12.35,
            longitude=-1.53,
            ville='Ouagadougou',
        )
        other_face = FacePanneau.objects.create(
            support=other_panel,
            label=FacePanneau.LABEL_A,
        )
        other_category_format = FormatSupport.objects.create(
            code='DEMANDE-CLIENT-SUCETTE',
            categorie='Sucette',
            dimensions='1m x 2m',
        )
        other_category_panel = Support.objects.create(
            code='DEMANDE-CLIENT-OTHER-CATEGORY',
            nom='Panneau autre catégorie',
            type_support=Support.TYPE_PANNEAU,
            format=other_category_format.code,
            latitude=12.36,
            longitude=-1.54,
            ville='Ouagadougou',
        )
        other_category_face = FacePanneau.objects.create(
            support=other_category_panel,
            label=FacePanneau.LABEL_A,
        )
        updated_start = self.start + datetime.timedelta(days=2)
        updated_end = updated_start + datetime.timedelta(days=7)
        token = demande.token_partage

        self.client.logout()
        shared_page = self.client.get(
            reverse('portail:demande_partage', kwargs={'token': token})
        )
        self.assertEqual(shared_page.status_code, 200)
        self.assertTrue(shared_page.context['shared_edit_mode'])
        self.assertNotContains(shared_page, 'Modification de la demande')
        self.assertNotContains(shared_page, 'Vos coordonnées et la période sont affichées sans modification possible.')
        self.assertNotContains(shared_page, '<div class="cta-final">')
        self.assertContains(shared_page, 'Vos coordonnées')
        self.assertContains(shared_page, 'Nom du contact')
        self.assertContains(shared_page, 'Catégorie fixe')
        self.assertContains(shared_page, 'Standard')
        self.assertContains(shared_page, 'id="initial-selected-faces"')
        self.assertContains(shared_page, f'"id": "{self.face.pk}"')
        self.assertLess(
            shared_page.content.index(b'id="initial-selected-faces"'),
            shared_page.content.index(b'<script>\n  "use strict";'),
        )
        self.assertNotContains(shared_page, 'id="filter-categorie"')
        self.assertNotContains(shared_page, 'id="list-filter-categorie"')
        self.assertNotContains(shared_page, 'step-circle">3')
        self.assertNotContains(shared_page, 'name="nom_contact"')
        self.assertNotContains(shared_page, 'name="type_client"')
        self.assertContains(shared_page, 'id="date-debut"')
        self.assertContains(shared_page, 'disabled aria-label="Date de début non modifiable"')
        self.assertNotContains(shared_page, 'Choisir une catégorie')
        self.assertNotContains(shared_page, '<aside class="sidebar"')
        self.assertNotContains(shared_page, '<header class="topbar">')
        category_change_response = self.client.post(
            reverse('portail:demande_partage', kwargs={'token': token}),
            {
                'faces_selectionnees': json.dumps([other_category_face.pk]),
                'supports_selectionnees': '[999999]',
                'date_debut': updated_start.isoformat(),
                'date_fin': updated_end.isoformat(),
                'type_client': DemandeReservation.TYPE_CLIENT_NOUVEAU,
                'nom_contact': 'Coordonnée interdite',
                'societe': 'Nouvelle société',
                'email': 'adresse-invalide',
                'telephone': '71111111',
            },
        )
        self.assertEqual(category_change_response.status_code, 200)
        self.assertContains(
            category_change_response,
            'Vous ne pouvez sélectionner que des faces de la catégorie',
        )

        response = self.client.post(
            reverse('portail:demande_partage', kwargs={'token': token}),
            {
                'faces_selectionnees': json.dumps([other_face.pk]),
                'supports_selectionnees': '[999999]',
                'date_debut': updated_start.isoformat(),
                'date_fin': updated_end.isoformat(),
                'type_client': DemandeReservation.TYPE_CLIENT_NOUVEAU,
                'nom_contact': 'Coordonnée interdite',
                'societe': 'Nouvelle société',
                'email': 'adresse-invalide',
                'telephone': '71111111',
            },
        )
        self.assertRedirects(
            response,
            reverse('portail:demande_partage_etape2', kwargs={'token': token}),
        )
        recap_response = self.client.get(
            reverse('portail:demande_partage_etape2', kwargs={'token': token})
        )
        self.assertTemplateUsed(recap_response, 'portail/demande_partage_recap.html')
        self.assertContains(recap_response, 'Vérifiez le récapitulatif de votre demande')
        self.assertNotContains(recap_response, '<div class="cta-final">')
        self.assertContains(recap_response, 'aria-label="Étapes de création de la demande"')
        self.assertContains(recap_response, 'Client, période &amp; emplacements')
        self.assertContains(recap_response, 'Récapitulatif &amp; validation')
        self.assertContains(recap_response, 'aria-current="step"')
        self.assertContains(recap_response, 'Awa Contact')
        self.assertNotContains(recap_response, 'Coordonnée interdite')
        self.assertNotContains(recap_response, 'Nouvelle société')
        self.assertContains(recap_response, self.start.isoformat())
        self.assertNotContains(recap_response, updated_start.isoformat())
        self.assertNotContains(recap_response, 'Informations sur votre campagne')
        response = self.client.post(
            reverse('portail:demande_partage_etape2', kwargs={'token': token}),
            {},
        )
        self.assertRedirects(
            response,
            reverse('portail:confirmation', kwargs={'uuid': demande.uuid}),
        )

        demande.refresh_from_db()
        self.assertEqual(demande.statut, DemandeReservation.STATUT_NOUVELLE)
        self.assertEqual(demande.client, client_obj)
        self.assertEqual(
            demande.type_client,
            DemandeReservation.TYPE_CLIENT_EXISTANT,
        )
        self.assertEqual(demande.date_debut_souhaitee, self.start)
        self.assertEqual(demande.date_fin_souhaitee, self.end)
        self.assertEqual(demande.nom_campagne, '')
        self.assertEqual(demande.nom_contact, 'Awa Contact')
        self.assertEqual(demande.email, 'awa@example.com')
        self.assertEqual(demande.telephone, '70000000')
        self.assertFalse(demande.supports_souhaites.exists())
        self.assertEqual(list(demande.faces_souhaitees.all()), [other_face])
        self.assertFalse(Reservation.objects.exists())
        self.assertRedirects(
            self.client.get(
                reverse('portail:demande_partage', kwargs={'token': token})
            ),
            reverse('portail:confirmation', kwargs={'uuid': demande.uuid}),
        )

        self.client.force_login(self.staff)
        detail_response = self.client.get(
            reverse('demande_detail', kwargs={'uuid': demande.uuid}), follow=True
        )
        self.assertContains(detail_response, 'Créer une réservation')
        self.assertContains(detail_response, 'Refuser la demande')
        self.assertContains(detail_response, 'Autoriser la modification client')
        self.assertNotContains(detail_response, 'id="demande-share-url"')
        self.client.post(
            reverse('demande_autoriser_modification', kwargs={'uuid': demande.uuid}),
        )
        detail_response = self.client.get(
            reverse('demande_detail', kwargs={'uuid': demande.uuid}), follow=True
        )
        self.assertNotContains(detail_response, 'Modification gestionnaire')
        self.assertContains(detail_response, 'Désactiver la modification client')
        self.assertRedirects(
            self.client.get(
                reverse('demande_modifier', kwargs={'uuid': demande.uuid})
            ),
            reverse('demande_detail', kwargs={'uuid': demande.uuid}),
            fetch_redirect_response=False,
        )
        self.client.post(
            reverse('demande_autoriser_modification', kwargs={'uuid': demande.uuid}),
        )
        demande.refresh_from_db()
        self.assertEqual(demande.statut, DemandeReservation.STATUT_EN_COURS)
        self.client.post(
            reverse('demande_autoriser_modification', kwargs={'uuid': demande.uuid}),
        )
        self.assertEqual(
            self.client.get(
                reverse('portail:demande_partage', kwargs={'token': demande.token_partage})
            ).status_code,
            200,
        )
        demande.refresh_from_db()
        self.assertEqual(demande.statut, DemandeReservation.STATUT_BROUILLON)

        second_start = updated_start + datetime.timedelta(days=1)
        second_end = second_start + datetime.timedelta(days=3)
        response = self.client.post(
            reverse('portail:demande_partage', kwargs={'token': token}),
            {
                'faces_selectionnees': json.dumps([other_face.pk]),
                'supports_selectionnees': '[]',
                'date_debut': second_start.isoformat(),
                'date_fin': second_end.isoformat(),
                'type_client': DemandeReservation.TYPE_CLIENT_NOUVEAU,
                'nom_contact': 'Awa mise à jour',
                'societe': 'Nouvelle société',
                'email': 'awa.updated@example.com',
                'telephone': '71111111',
            },
        )
        self.assertRedirects(
            response,
            reverse('portail:demande_partage_etape2', kwargs={'token': token}),
        )
        response = self.client.post(
            reverse('portail:demande_partage_etape2', kwargs={'token': token}),
            {},
        )
        self.assertRedirects(
            response,
            reverse('portail:confirmation', kwargs={'uuid': demande.uuid}),
        )
        demande.refresh_from_db()
        self.assertEqual(demande.statut, DemandeReservation.STATUT_NOUVELLE)
        self.assertEqual(demande.date_debut_souhaitee, self.start)

        response = self.client.post(
            reverse('demande_valider', kwargs={'uuid': demande.uuid}),
        )
        self.assertRedirects(
            response,
            reverse('demande_detail', kwargs={'uuid': demande.uuid}),
            fetch_redirect_response=False,
        )
        demande.refresh_from_db()
        self.assertEqual(demande.statut, DemandeReservation.STATUT_VALIDEE)
        self.assertTrue(Reservation.objects.filter(pk=demande.reservation_id).exists())

    def test_staff_creates_prospect_request_in_progress_until_shared(self):
        self.assertRedirects(
            self.complete_step_one(),
            reverse('demande_creation_etape2'),
        )
        response = self.complete_step_two()

        demande = DemandeReservation.objects.get()
        self.assertRedirects(
            response,
            reverse('demande_detail', kwargs={'uuid': demande.uuid}),
            fetch_redirect_response=False,
        )
        self.assertEqual(demande.statut, DemandeReservation.STATUT_EN_COURS)
        self.assertIsNotNone(demande.client)
        self.assertEqual(demande.type_client, DemandeReservation.TYPE_CLIENT_NOUVEAU)
        self.assertEqual(demande.client.type_entite, Client.TYPE_CLIENT)
        self.assertEqual(demande.client.nom, 'Nouvelle société')
        self.assertEqual(demande.client.contact_nom, 'Moussa Prospect')
        self.assertEqual(demande.client.email, 'moussa@example.com')
        self.assertEqual(demande.client.telephone, '71000000')
        self.assertEqual(demande.whatsapp, '72000000')
        self.assertTrue(demande.accepte_contact)
        self.assertEqual(demande.nom_contact, 'Moussa Prospect')
        self.assertEqual(demande.nom_campagne, '')
        self.assertEqual(list(demande.faces_souhaitees.all()), [self.face])
        detail_response = self.client.get(
            reverse('demande_detail', kwargs={'uuid': demande.uuid}), follow=True
        )
        self.assertContains(detail_response, 'Créer une réservation')
        self.assertContains(detail_response, 'Refuser la demande')
        self.assertFalse(Reservation.objects.exists())

    def test_request_approval_reuses_automatically_created_client(self):
        Client.objects.create(
            nom='Ancien compte avec le même e-mail',
            contact_nom='Autre contact',
            telephone='70000001',
            email='moussa@example.com',
        )
        self.assertRedirects(
            self.complete_step_one(),
            reverse('demande_creation_etape2'),
        )
        self.complete_step_two()
        demande = DemandeReservation.objects.get()
        client_cree = demande.client
        self.assertIsNotNone(client_cree)

        response = self.client.post(
            reverse('demande_valider', kwargs={'uuid': demande.uuid}),
        )

        self.assertRedirects(
            response,
            reverse('demande_detail', kwargs={'uuid': demande.uuid}),
            fetch_redirect_response=False,
        )
        demande.refresh_from_db()
        self.assertEqual(demande.client, client_cree)
        self.assertEqual(demande.reservation.client, client_cree)
        self.assertEqual(Client.objects.count(), 2)

    def test_staff_can_edit_confirmed_request_without_reenabling_client_link(self):
        demande = DemandeReservation.objects.create(
            type_client=DemandeReservation.TYPE_CLIENT_NOUVEAU,
            nom_contact='Client prospect',
            societe='Société initiale',
            email='client@example.com',
            telephone='70000000',
            date_debut_souhaitee=self.start,
            date_fin_souhaitee=self.end,
            nom_campagne='Campagne initiale',
            message='Informations déjà enregistrées',
            statut=DemandeReservation.STATUT_NOUVELLE,
            token_partage=uuid.uuid4(),
        )
        standard_format = FormatSupport.objects.create(
            code='DEMANDE-GESTIONNAIRE-STANDARD',
            categorie='Standard',
            dimensions='4m x 3m',
        )
        self.panel.format = standard_format.code
        self.panel.save(update_fields=['format'])
        demande.faces_souhaitees.add(self.face)
        detail_url = reverse('demande_detail', kwargs={'uuid': demande.uuid})
        token = demande.token_partage

        self.assertContains(self.client.get(detail_url, follow=True), 'Modifier')
        self.assertRedirects(
            self.client.get(reverse('portail:demande_partage', kwargs={'token': token})),
            reverse('portail:confirmation', kwargs={'uuid': demande.uuid}),
        )
        self.assertRedirects(
            self.client.get(reverse('demande_modifier', kwargs={'uuid': demande.uuid})),
            f"{reverse('demande_creation')}?edit=1",
        )
        response = self.client.get(reverse('demande_creation') + '?edit=1')
        self.assertContains(response, 'Modifier la demande')
        self.assertContains(response, 'aria-label="Étapes de création de la demande"')
        self.assertContains(response, 'aria-current="step"')
        self.assertContains(response, '1. Saisie de la demande')
        self.assertContains(response, '2. Récapitulatif et validation')
        self.assertContains(response, 'id="sec-tarif" open')
        self.assertContains(response, 'id="initial-selected-faces"')
        self.assertContains(response, f'"id": "{self.face.pk}"')
        self.assertEqual(response.context['filtres']['categorie'], 'Standard')
        self.assertEqual(response.context['filtres']['format'], standard_format.code)
        response = self.client.post(
            reverse('demande_creation'),
            {
                'faces_selectionnees': json.dumps([self.face.pk]),
                'supports_selectionnees': '[]',
                'date_debut': (self.start + datetime.timedelta(days=1)).isoformat(),
                'date_fin': (self.end + datetime.timedelta(days=1)).isoformat(),
                'type_client': DemandeReservation.TYPE_CLIENT_NOUVEAU,
                'nom_contact': 'Nom corrigé par le gestionnaire',
                'societe': 'Société corrigée',
                'email': 'corrige@example.com',
                'telephone': '71111111',
                'accepte_contact': 'on',
            },
        )
        self.assertRedirects(response, reverse('demande_creation_etape2'))
        self.assertContains(self.client.get(reverse('demande_creation_etape2')), 'Modifier les informations')
        response = self.complete_step_two()

        self.assertRedirects(response, detail_url, fetch_redirect_response=False)
        demande.refresh_from_db()
        self.assertEqual(demande.nom_contact, 'Nom corrigé par le gestionnaire')
        self.assertEqual(demande.societe, 'Société corrigée')
        self.assertEqual(demande.email, 'corrige@example.com')
        self.assertEqual(demande.nom_campagne, 'Campagne initiale')
        self.assertEqual(demande.message, 'Informations déjà enregistrées')
        self.assertEqual(
            demande.date_debut_souhaitee,
            self.start + datetime.timedelta(days=1),
        )
        self.assertEqual(demande.statut, DemandeReservation.STATUT_NOUVELLE)
        self.assertRedirects(
            self.client.get(reverse('portail:demande_partage', kwargs={'token': token})),
            reverse('portail:confirmation', kwargs={'uuid': demande.uuid}),
        )

    def test_create_new_request_clears_a_previous_edit_session(self):
        existing = DemandeReservation.objects.create(
            type_client=DemandeReservation.TYPE_CLIENT_NOUVEAU,
            nom_contact='Prospect existant',
            societe='Société existante',
            email='existant@example.com',
            telephone='70000000',
            date_debut_souhaitee=self.start,
            date_fin_souhaitee=self.end,
            statut=DemandeReservation.STATUT_NOUVELLE,
            token_partage=uuid.uuid4(),
        )
        existing.faces_souhaitees.add(self.face)
        self.client.get(reverse('demande_modifier', kwargs={'uuid': existing.uuid}))
        edit_page = self.client.get(reverse('demande_creation') + '?edit=1')
        self.assertTrue(edit_page.context['editing_request'])

        new_page = self.client.get(reverse('demande_creation'))
        self.assertFalse(new_page.context['editing_request'])
        self.assertFalse(self.client.session.get('gestion_demande_edit_uuid'))

        self.assertRedirects(
            self.complete_step_one(),
            reverse('demande_creation_etape2'),
        )
        response = self.complete_step_two()
        created = DemandeReservation.objects.exclude(pk=existing.pk).get()

        self.assertRedirects(
            response,
            reverse('demande_detail', kwargs={'uuid': created.uuid}),
            fetch_redirect_response=False,
        )
        existing.refresh_from_db()
        self.assertEqual(existing.nom_contact, 'Prospect existant')
        self.assertEqual(existing.statut, DemandeReservation.STATUT_NOUVELLE)

    def test_steps_render_the_portal_wizard_for_staff(self):
        response = self.client.get(reverse('demande_creation'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Informations client, période et emplacements')
        self.assertContains(response, 'Client et coordonnées')
        self.assertContains(response, 'name="type_client"')
        self.assertContains(response, 'name="nom_campagne"')
        self.assertContains(response, 'Nom de la campagne')
        self.assertNotContains(response, 'Message / précisions')
        self.assertNotContains(response, 'Tous les quartiers')
        self.assertNotContains(response, 'Tous états')
        self.assertContains(response, 'Choisir une catégorie')
        self.assertContains(response, 'aria-required="true"')
        self.assertContains(response, 'id="filter-format-wrap"')
        self.assertContains(response, 'id="list-filter-format-wrap"')
        self.assertTrue(response.context['contact_form']['accepte_contact'].value())
        self.assertContains(response, 'Carte Interactive')
        self.assertNotContains(response, 'Nos Supports')

        self.assertRedirects(self.complete_step_one(), reverse('demande_creation_etape2'))
        response = self.client.get(reverse('demande_creation_etape2'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Récapitulatif de la demande')
        self.assertContains(response, 'Nouveau prospect')
        self.assertContains(response, 'Valider et envoyer la demande')
        self.assertNotContains(response, 'Modifier les informations du demandeur')

        list_response = self.client.get(reverse('demandes_liste'))
        self.assertContains(list_response, 'Créer une demande')

    def test_wizard_displays_city_filters_for_map_and_list(self):
        response = self.client.get(reverse('demande_creation'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="filter-ville"')
        self.assertContains(response, 'id="list-filter-ville"')

    def test_staff_can_save_a_request_without_contact_details(self):
        response = self.complete_step_one(
            contact='', societe='', telephone='', email='', whatsapp='',
        )
        self.assertRedirects(response, reverse('demande_creation_etape2'))

        response = self.complete_step_two()
        demande = DemandeReservation.objects.get()
        self.assertRedirects(response, reverse('demande_detail', kwargs={'uuid': demande.uuid}), fetch_redirect_response=False)
        self.assertEqual((demande.nom_contact, demande.telephone, demande.email, demande.whatsapp), ('', '', '', ''))

    def test_staff_can_save_a_request_with_a_partner_panel_only(self):
        panneau = {
            'nom': 'Régie partenaire',
            'ville': 'Koudougou',
            'emplacement': 'Avenue principale',
            'format': '4 × 3 m',
            'nombre_faces': 2,
        }
        panneaux = [panneau, {**panneau, 'format': '8 × 4 m', 'nombre_faces': 1}]
        tarifs = {'confrere:4 × 3 m': '10000', 'confrere:8 × 4 m': '15000'}
        remises = {
            'confrere:4 × 3 m': {'unite': 'pourcentage', 'valeur': '10'},
            'confrere:8 × 4 m': {'unite': 'fcfa', 'valeur': '2000'},
        }
        response = self.complete_step_one(
            faces_selectionnees='[]', panneaux_confreres=json.dumps(panneaux),
            tarifs_faces_par_format=json.dumps(tarifs),
            remises_faces_par_format=json.dumps(remises),
        )
        self.assertRedirects(response, reverse('demande_creation_etape2'))
        recap = self.client.get(reverse('demande_creation_etape2'))
        self.assertContains(recap, panneau['emplacement'])
        self.assertEqual(recap.context['total_estimatif'], 31000)
        self.assertEqual(self.client.get(reverse('demande_creation')).context['panneaux_confreres'], panneaux)

        response = self.complete_step_two()
        demande = DemandeReservation.objects.get()
        self.assertRedirects(response, reverse('demande_detail', kwargs={'uuid': demande.uuid}), fetch_redirect_response=False)
        self.assertEqual(demande.panneaux_confreres, panneaux)
        self.assertEqual(demande.prix_faces_par_format, tarifs)
        self.assertEqual(demande.remises_faces_par_format, remises)
        self.assertEqual(demande.nb_emplacements(), 3)
        self.assertFalse(demande.faces_souhaitees.exists())
        demande.panneau_confrere = panneau
        self.assertEqual(demande.panneaux_confreres, [panneau])

    def test_invalid_contact_keeps_the_user_on_the_combined_first_step(self):
        response = self.complete_step_one(email='adresse-invalide')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'adresse-invalide')
        self.assertContains(response, 'id="initial-selected-faces"')
        self.assertContains(response, f'"id": "{self.face.pk}"')
        self.assertTrue(response.context['contact_form'].errors['email'])
        self.assertFalse(DemandeReservation.objects.exists())
        session = self.client.session
        self.assertEqual(session['gestion_demande_faces'], [self.face.pk])
        self.assertEqual(
            session['gestion_demande_periode']['date_debut'],
            self.start.isoformat(),
        )

    def test_catalogue_confrere_creates_a_private_dossier_with_the_selected_faces(self):
        self.end = self.start + datetime.timedelta(days=44)
        confrere = Confrere.objects.create(nom='Faso Affichage')
        format_support = FormatSupport.objects.create(code='cf-4x3', dimensions='4 × 3 m', categorie='12m²')
        support = confrere.supports.create(
            nom='Zone du Bois', ville='Ouagadougou', nombre_faces=2, format=format_support,
            faces_selectionnees=['A', 'C'],
        )
        for invalid_faces in (['B'], ['A', 'A']):
            response = self.complete_step_one(
                faces_selectionnees='[]',
                panneaux_confreres=json.dumps([{'support_id': support.pk, 'faces': invalid_faces}]),
            )
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.context['form'].non_field_errors())

        response = self.complete_step_one(
            faces_selectionnees='[]',
            panneaux_confreres=json.dumps([{
                'support_id': support.pk, 'faces': ['C'], 'nom': 'Nom modifié côté navigateur',
            }]),
            tarifs_faces_par_format=json.dumps({f'confrere:{format_support.dimensions}': '100000'}),
            frais_faces_par_format=json.dumps({
                f'confrere:{format_support.dimensions}': {'prix_affichage': '5000', 'prix_impression': '2500'},
            }),
        )
        self.assertRedirects(response, reverse('demande_creation_etape2'))
        self.complete_step_two()

        demande = DemandeReservation.objects.get()
        dossier = demande.dossiers_confreres.get()
        self.assertEqual(dossier.confrere, confrere)
        self.assertEqual(dossier.lignes[0]['nom'], confrere.nom)
        self.assertEqual(dossier.lignes[0]['faces'], ['C'])
        self.assertEqual(demande.nb_emplacements(), 1)
        disponibilite_url = reverse('api_check_dispo', args=[0])
        dates = {'date_debut': self.start.isoformat(), 'date_fin': self.end.isoformat()}
        face_key = f'{support.pk}:C'
        occupations = self.client.get(disponibilite_url, dates).json()['faces_confreres']
        self.assertNotIn(face_key, occupations)
        hold_url = reverse('demande_prolonger_blocage', args=[demande.uuid])
        self.client.post(hold_url, {'jours': '3'})
        occupations = self.client.get(disponibilite_url, dates).json()['faces_confreres']
        self.assertIn(demande.reference, occupations[face_key]['info'])
        self.assertNotIn(f'{support.pk}:A', occupations)
        future = self.end + datetime.timedelta(days=40)
        dates_sans_conflit = {'date_debut': future.isoformat(), 'date_fin': (future + datetime.timedelta(days=2)).isoformat()}
        self.assertNotIn(face_key, self.client.get(disponibilite_url, dates_sans_conflit).json()['faces_confreres'])
        self.assertRedirects(self.complete_step_one(
            faces_selectionnees='[]',
            panneaux_confreres=json.dumps([{'support_id': support.pk, 'faces': ['C']}]),
        ), reverse('demande_creation_etape2'))
        self.complete_step_two()
        self.assertEqual(DemandeReservation.objects.count(), 1)
        self.assertEqual(dossier.reponse_confrere, 'automatique')
        self.assertIsNotNone(dossier.repondu_le)
        demande.statut = DemandeReservation.STATUT_EN_COURS
        demande.save(update_fields=['statut'])
        detail_url = reverse('demande_detail', args=[demande.uuid])
        approval_url = reverse('demande_valider', args=[demande.uuid])
        self.assertContains(self.client.get(detail_url, follow=True), 'Créer une réservation')
        dossier_url = reverse('confrere_dossier', args=[dossier.pk])
        mode_url = reverse('confrere_mode_confirmation', args=[dossier.pk])
        fiche_url = reverse('confrere_detail', args=[confrere.pk])
        mode_fiche_url = reverse('confrere_fiche_mode_confirmation', args=[confrere.pk])
        self.assertContains(self.client.get(fiche_url), mode_fiche_url)
        self.assertRedirects(self.client.post(mode_fiche_url, {'mode': 'lien'}), fiche_url)
        confrere.refresh_from_db()
        self.assertFalse(confrere.confirmation_automatique)
        dossier.refresh_from_db()
        self.assertFalse(dossier.confirmation_automatique)
        self.assertEqual(dossier.reponse_confrere, 'en_attente')
        old_token = dossier.token_validation
        self.assertRedirects(self.client.post(mode_url, {'mode': 'automatique'}), dossier_url)
        dossier.refresh_from_db()
        self.assertTrue(dossier.confirmation_automatique)
        self.assertEqual(dossier.reponse_confrere, 'automatique')
        self.assertNotEqual(dossier.token_validation, old_token)
        self.assertRedirects(self.client.post(mode_url, {'mode': 'lien'}), dossier_url)
        dossier.refresh_from_db()
        self.assertContains(self.client.get(detail_url, follow=True), 'En attente de la confirmation de tous les confrères')
        self.assertRedirects(self.client.post(approval_url), detail_url, fetch_redirect_response=False)
        self.assertFalse(Reservation.objects.exists())
        self.assertContains(self.client.get(reverse('confrere_detail', args=[confrere.pk])), dossier_url)
        self.assertContains(self.client.get(dossier_url), support.reference)

        response = self.client.post(
            dossier_url, {'document': SimpleUploadedFile('devis.txt', b'Devis confrere')},
        )
        self.assertRedirects(response, dossier_url)
        document = dossier.documents.get()
        document_url = reverse('confrere_document', args=[dossier.pk, document.pk])
        response = self.client.get(document_url)
        self.assertEqual(response.content, b'Devis confrere')
        self.assertIn('attachment', response.headers['Content-Disposition'])
        bon_url = reverse('confrere_bon_commande', args=[dossier.pk])
        self.assertContains(self.client.get(bon_url), support.reference)
        validation_url = reverse('confrere_validation', args=[dossier.token_validation])
        self.assertContains(self.client.get(dossier_url), validation_url)
        self.client.logout()
        for url in (dossier_url, document_url, bon_url):
            self.assertEqual(self.client.get(url).status_code, 302)
        partner_browser = TestClient(enforce_csrf_checks=True)
        validation = partner_browser.get(validation_url)
        self.assertContains(validation, support.reference)
        self.assertNotContains(validation, document.nom)
        self.assertEqual(validation.headers['Referrer-Policy'], 'same-origin')
        csrf_token = partner_browser.cookies[settings.CSRF_COOKIE_NAME].value
        data = {'decision': 'confirmee', 'csrfmiddlewaretoken': csrf_token}
        self.assertEqual(partner_browser.post(validation_url, data, HTTP_ORIGIN='null').status_code, 403)
        self.assertRedirects(
            partner_browser.post(validation_url, data, HTTP_ORIGIN='http://testserver'),
            validation_url,
        )
        dossier.refresh_from_db()
        self.assertEqual(dossier.reponse_confrere, 'confirmee')
        self.assertIsNotNone(dossier.repondu_le)
        self.client.post(validation_url, {'decision': 'refusee'})
        dossier.refresh_from_db()
        self.assertEqual(dossier.reponse_confrere, 'confirmee')
        self.client.force_login(self.staff)
        confirmed = self.client.get(detail_url, follow=True)
        self.assertContains(confirmed, 'Disponibilité confirmée')
        self.assertContains(confirmed, 'Créer une réservation')
        self.assertRedirects(self.client.post(approval_url), detail_url, fetch_redirect_response=False)
        demande.refresh_from_db()
        self.assertEqual(demande.statut, DemandeReservation.STATUT_VALIDEE)
        reservation = demande.reservation
        self.assertEqual(reservation.nb_faces(), 1)
        self.assertEqual(reservation.nb_supports(), len(reservation.panneaux_confreres_reserves))
        self.assertEqual(reservation.montant_total(), 207500)
        self.assertFalse(reservation.lignes.exists())
        self.assertEqual(reservation.panneaux_confreres_reserves, dossier.lignes)
        occupations = self.client.get(disponibilite_url, dates).json()['faces_confreres']
        self.assertIn(reservation.reference, occupations[face_key]['info'])
        self.assertContains(
            self.client.get(reverse('reservation_detail', args=[reservation.client_id, reservation.pk]), follow=True),
            support.reference,
        )
        campaign_url = f"{reverse('campagne_create')}?reservation={reservation.reference}"
        self.assertContains(self.client.get(detail_url, follow=True), campaign_url)
        formulaire = self.client.get(campaign_url)
        self.assertEqual(formulaire.status_code, 200)
        self.assertEqual(formulaire.context['form'].initial['reservation_reference'], reservation.reference)
        response = self.client.post(campaign_url, {
            'client': str(reservation.client_id),
            'nom': 'Campagne confrère',
            'date_debut': self.start.isoformat(),
            'date_fin': self.end.isoformat(),
            'type_support': format_support.categorie,
            'nombre_visuels': '1',
            'reservation_reference': reservation.reference,
        })
        self.assertEqual(response.status_code, 302, response.context['form'].errors if response.status_code == 200 else '')
        demande.refresh_from_db()
        self.assertEqual(demande.reservation_id, reservation.pk)
        campagne = Campagne.objects.get(reservation_origine=reservation)
        self.assertEqual(campagne.exploitation_id, demande.exploitation.pk)
        self.assertEqual(
            [{cle: valeur for cle, valeur in ligne.items() if cle != 'reservation_source_id'}
             for ligne in campagne.panneaux_confreres],
            dossier.lignes,
        )
        self.assertEqual(campagne.montant_total(), 200000)
        self.assertEqual(campagne.frais_faces_par_format, reservation.frais_faces_par_format)
        occupations = self.client.get(disponibilite_url, dates).json()['faces_confreres']
        self.assertIn(campagne.reference, occupations[face_key]['info'])
        self.assertContains(self.client.get(response.url, follow=True), support.reference)
        support_url = reverse('confrere_support_detail', args=[confrere.pk, support.pk])
        self.assertContains(self.client.get(fiche_url), support_url)
        for historique_url in (fiche_url, support_url):
            historique = self.client.get(historique_url)
            self.assertContains(historique, dossier_url)
            self.assertContains(historique, reservation.reference)
            self.assertContains(historique, campagne.reference)
        autre_support = confrere.supports.create(nom='Autre support')
        autre_historique = self.client.get(reverse('confrere_support_detail', args=[confrere.pk, autre_support.pk]))
        self.assertNotContains(autre_historique, reservation.reference)
        self.assertNotContains(autre_historique, campagne.reference)

    def test_confrere_catalogue_groups_formats_and_keeps_multiple_partners_in_one_request(self):
        standard = FormatSupport.objects.create(code='standard-test', dimensions='4 × 3 m', categorie='12m²')
        geant = FormatSupport.objects.create(code='geant-test', dimensions='8 × 4 m', categorie='Géant')
        premier = Confrere.objects.create(nom='Premier confrère')
        second = Confrere.objects.create(nom='Second confrère')
        support_a = premier.supports.create(format=standard, ville='Ouagadougou')
        support_b = second.supports.create(format=geant, ville='Bobo-Dioulasso')
        catalogue = self.client.get(reverse('demande_creation')).context['catalogue_confreres']
        self.assertEqual(
            [(item['id'], [(s['support_id'], s['categorie'], s['format_code']) for s in item['supports']]) for item in catalogue],
            [(premier.pk, [(support_a.pk, '12m²', standard.code)]), (second.pk, [(support_b.pk, 'Géant', geant.code)])],
        )
        response = self.complete_step_one(
            faces_selectionnees='[]',
            panneaux_confreres=json.dumps([
                {'support_id': support_a.pk, 'faces': ['A']},
                {'support_id': support_b.pk, 'faces': ['A']},
            ]),
        )
        self.assertRedirects(response, reverse('demande_creation_etape2'))
        recap = self.client.get(reverse('demande_creation_etape2'))
        self.assertContains(recap, support_a.reference)
        self.assertContains(recap, support_b.reference)
        self.assertEqual([ligne['face'] for ligne in recap.context['confreres_lignes']], ['A', 'A'])
        self.complete_step_two()
        demande = DemandeReservation.objects.get()
        self.assertEqual(demande.nb_emplacements(), 2)
        self.assertEqual(set(demande.dossiers_confreres.values_list('confrere_id', flat=True)), {premier.pk, second.pk})

    def test_invalid_dates_keep_selected_faces_for_correction(self):
        response = self.complete_step_one(date_fin=self.start.isoformat())

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context['form'].errors['date_fin'])
        self.assertContains(response, 'id="initial-selected-faces"')
        self.assertContains(response, f'"id": "{self.face.pk}"')
        self.assertEqual(
            self.client.session['gestion_demande_faces'],
            [self.face.pk],
        )
        self.assertFalse(DemandeReservation.objects.exists())

    def test_public_step_three_keeps_its_reference_based_client_flow(self):
        session = self.client.session
        session['demande_faces_uuids'] = [self.face.pk]
        session['demande_supports_uuids'] = []
        session['demande_periode'] = {
            'date_debut': self.start.isoformat(),
            'date_fin': self.end.isoformat(),
        }
        session['demande_etape2'] = {}
        session.save()

        response = self.client.get(reverse('portail:reserver_etape3'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="reference_client_saisie"')
        self.assertNotContains(response, 'Client enregistré')

    def test_public_reservation_keeps_optional_category_filter(self):
        response = self.client.get(reverse('portail:reserver_etape1'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Toutes catégories')
        self.assertNotContains(response, 'aria-required="true"')

    def test_non_staff_cannot_access_any_creation_step(self):
        self.client.logout()
        client_user = get_user_model().objects.create_user(
            username='demande-creation-client',
            password='test-password',
            role='client',
        )
        self.client.force_login(client_user)

        for route_name in (
            'demande_creation',
            'demande_creation_etape2',
            'demande_creation_etape3',
        ):
            with self.subTest(route=route_name):
                response = self.client.get(reverse(route_name))
                self.assertEqual(response.status_code, 403)

    def test_screen_request_is_not_partially_validated_as_panel_reservation(self):
        screen = Support.objects.create(
            code='DEMANDE-CREATE-SCREEN',
            nom='Écran test demande',
            type_support=Support.TYPE_ECRAN,
            latitude=12.34,
            longitude=-1.52,
            ville='Ouagadougou',
        )
        demande = DemandeReservation.objects.create(
            type_client=DemandeReservation.TYPE_CLIENT_NOUVEAU,
            nom_contact='Écran Prospect',
            societe='Société écran',
            email='screen@example.com',
            telephone='72000000',
            date_debut_souhaitee=self.start,
            date_fin_souhaitee=self.end,
        )
        demande.supports_souhaites.add(screen)

        detail_url = reverse('demande_detail', kwargs={'uuid': demande.uuid})
        detail_response = self.client.get(detail_url, follow=True)
        self.assertContains(
            detail_response,
            'Cette demande comprend un écran numérique',
        )
        self.assertNotContains(detail_response, 'Créer une réservation')

        response = self.client.post(
            reverse('demande_valider', kwargs={'uuid': demande.uuid}),
        )

        self.assertRedirects(response, detail_url, fetch_redirect_response=False)
        demande.refresh_from_db()
        self.assertEqual(demande.statut, DemandeReservation.STATUT_EN_COURS)
        self.assertFalse(Reservation.objects.exists())

    def test_creation_campagne_conserve_les_comptes_choisis_dans_la_demande(self):
        client = Client.objects.create(nom='Compte agence utilisé comme client', type_entite=Client.TYPE_AGENCE)
        agence = Client.objects.create(nom='Compte client utilisé comme agence', type_entite=Client.TYPE_CLIENT)
        demande = DemandeReservation.objects.create(
            client=client, agence=agence, statut=DemandeReservation.STATUT_EN_COURS,
            date_debut_souhaitee=self.start, date_fin_souhaitee=self.end,
        )
        demande.faces_souhaitees.add(self.face)
        url = reverse('campagne_create', query={'demande': demande.uuid})
        response = self.client.post(url, {
            'nom': 'Campagne avec les comptes de la demande',
            'date_debut': self.start.isoformat(),
            'date_fin': self.end.isoformat(),
        })
        self.assertEqual(response.status_code, 302, response.context and response.context['form'].errors)
        campagne = Campagne.objects.get()
        self.assertEqual(campagne.client, client)
        self.assertEqual(campagne.agence, agence)

    def test_creation_campagne_conserve_les_donnees_de_la_demande(self):
        agency = Client.objects.create(
            nom='Agence de la demande',
            contact_nom='Awa Contact',
            telephone='70000000',
            email='agency@example.com',
        )
        other_agency = Client.objects.create(
            nom='Autre agence',
            telephone='70000001',
            email='other-agency@example.com',
        )
        format_support = FormatSupport.objects.create(
            code='DEMANDE-CAMPAGNE-FORMAT',
            categorie='Standard',
            dimensions='4m x 3m',
        )
        self.panel.format = format_support.code
        self.panel.save(update_fields=['format'])
        other_panel = Support.objects.create(
            code='DEMANDE-OTHER-PANEL',
            nom='Panneau autre agence',
            type_support=Support.TYPE_PANNEAU,
            format=format_support.code,
            latitude=12.35,
            longitude=-1.53,
            ville='Ouagadougou',
        )
        other_face = FacePanneau.objects.create(
            support=other_panel,
            label=FacePanneau.LABEL_A,
        )
        reservation_start = timezone.make_aware(
            datetime.datetime.combine(
                self.start - datetime.timedelta(days=1),
                datetime.time.min,
            )
        )
        reservation_end = timezone.make_aware(
            datetime.datetime.combine(
                self.end + datetime.timedelta(days=1),
                datetime.time.max,
            )
        )
        reservation = Reservation.objects.create(
            nom='Réservation existante agence',
            client=agency,
            date_debut=reservation_start,
            date_fin=reservation_end,
            statut=STATUT_CONFIRMEE,
        )
        ReservationLigne.objects.create(
            reservation=reservation,
            support=self.panel,
            face=self.face,
        )
        other_reservation = Reservation.objects.create(
            nom='Réservation autre agence',
            client=other_agency,
            date_debut=reservation_start,
            date_fin=reservation_end,
            statut=STATUT_CONFIRMEE,
        )
        ReservationLigne.objects.create(
            reservation=other_reservation,
            support=other_panel,
            face=other_face,
        )
        demande = DemandeReservation.objects.create(
            type_client=DemandeReservation.TYPE_CLIENT_EXISTANT,
            client=agency,
            nom_contact='Awa Contact',
            societe=agency.nom,
            email=agency.email,
            telephone=agency.telephone,
            nom_campagne='Campagne depuis demande',
            date_debut_souhaitee=self.start,
            date_fin_souhaitee=self.end,
            statut=DemandeReservation.STATUT_EN_COURS,
            prix_faces_par_format={format_support.code: '12500'},
        )
        face_demande = FacePanneau.objects.create(support=self.panel, label='B')
        demande.faces_souhaitees.add(face_demande)

        detail_response = self.client.get(
            reverse('demande_detail', kwargs={'uuid': demande.uuid}), follow=True
        )
        self.assertContains(detail_response, 'Réservations du client sur cette période')
        self.assertContains(detail_response, reservation.reference)
        self.assertContains(detail_response, 'Face A')
        self.assertContains(detail_response, 'Créer une campagne')

        campaign_url = f"{reverse('campagne_create')}?demande={demande.uuid}"
        form_response = self.client.get(campaign_url)
        self.assertEqual(form_response.status_code, 200)
        self.assertNotContains(form_response, 'Hiérarchie de la campagne')
        self.assertNotContains(form_response, '>Tarification</h2>')
        self.assertNotContains(form_response, 'name="reservation_reference"')
        self.assertContains(form_response, 'name="visuels_multiples"')

        response = self.client.post(
            campaign_url,
            {
                'demande_uuid': str(demande.uuid),
                'client': str(other_agency.pk),
                'annonceur': agency.nom,
                'nom': 'Campagne depuis demande',
                'date_debut': self.start.isoformat(),
                'date_fin': self.end.isoformat(),
                'type_support': 'Standard',
                'nombre_visuels': '1',
                'reservation_reference': other_reservation.reference,
                'prix': '99000',
                'est_mere': 'on',
            },
        )
        self.assertEqual(response.status_code, 302)

        campagne = Campagne.objects.get(nom='Campagne depuis demande')
        self.assertRedirects(
            response,
            reverse('campagne_detail', kwargs={'pk': campagne.pk}),
            fetch_redirect_response=False,
        )
        demande.refresh_from_db()
        reservation.refresh_from_db()
        self.assertEqual(demande.statut, DemandeReservation.STATUT_VALIDEE)
        self.assertEqual(demande.campagne, campagne)
        self.assertEqual(demande.reservation, campagne.reservation_origine)
        self.assertTrue(demande.reservation.auto_generee)
        self.assertEqual(demande.reservation.statut, STATUT_CONFIRMEE)
        self.assertEqual(campagne.client, agency)
        self.assertFalse(campagne.est_mere)
        self.assertEqual(campagne.reservation_origine, demande.reservation)
        self.assertEqual(
            campagne.prix_faces_par_format,
            {format_support.code: '12500'},
        )
        self.assertEqual(campagne.montant_total(), 12500)
        self.assertTrue(LigneCampagne.objects.filter(campagne=campagne, face=face_demande).exists())
        self.assertEqual(
            list(demande.reservation.lignes.values_list('face_id', flat=True)),
            [face_demande.pk],
        )
        self.assertEqual(reservation.lignes.count(), 1)
        self.assertEqual(Reservation.objects.count(), 3)
        self.assertContains(
            self.client.get(reverse('demande_detail', kwargs={'uuid': demande.uuid}), follow=True),
            campagne.reference,
        )

    def test_demand_reference_in_reservation_field_prefills_campaign(self):
        agency = Client.objects.create(
            nom='Agence demande saisie',
            contact_nom='Mariam Contact',
            telephone='70000002',
            email='mariam@example.com',
        )
        format_support = FormatSupport.objects.create(
            code='DREF-4X3',
            categorie='Standard',
            dimensions='4m x 3m',
        )
        support = Support.objects.create(
            code='DEMANDE-REFERENCE-PANEL',
            nom='Panneau demande référence',
            type_support=Support.TYPE_PANNEAU,
            format=format_support.code,
            latitude=12.34,
            longitude=-1.52,
            ville='Bobo-Dioulasso',
        )
        face = FacePanneau.objects.create(
            support=support,
            label=FacePanneau.LABEL_A,
        )
        demande = DemandeReservation.objects.create(
            type_client=DemandeReservation.TYPE_CLIENT_EXISTANT,
            client=agency,
            nom_contact='Mariam Contact',
            societe=agency.nom,
            email=agency.email,
            telephone=agency.telephone,
            nom_campagne='Campagne demande référence',
            date_debut_souhaitee=self.start,
            date_fin_souhaitee=self.end,
            statut=DemandeReservation.STATUT_EN_COURS,
        )
        format_marche = FormatSupport.objects.create(code='DREF-MARCHE', categorie='Marché')
        panneau_marche = Support.objects.create(
            code='DREF-MARCHE-OUA', nom='Panneau du marche',
            type_support=Support.TYPE_PANNEAU, format=format_marche.code,
            latitude=12.34, longitude=-1.52, ville='Ouagadougou',
        )
        face_marche = FacePanneau.objects.create(support=panneau_marche, label=FacePanneau.LABEL_A)
        demande.faces_souhaitees.add(face, face_marche)

        campaign_url = reverse('campagne_create')
        form_response = self.client.get(campaign_url)
        self.assertContains(form_response, demande.reference)
        self.assertNotContains(form_response, 'id_lieu')
        self.assertNotContains(form_response, 'id_categorie_support')
        self.assertEqual(
            list(form_response.context['form'].fields['type_support'].choices),
            [('', 'Choisir un type'), ('panneau', 'Panneau'), ('ecran', 'Écran')],
        )

        response = self.client.post(
            campaign_url,
            {
                'reservation_reference': demande.reference,
                'client': str(agency.pk),
                'annonceur': agency.nom,
                'nom': demande.nom_campagne,
                'date_debut': self.start.isoformat(),
                'date_fin': self.end.isoformat(),
                'type_support': 'panneau',
                'nombre_visuels': '1',
            },
        )

        self.assertEqual(
            response.status_code,
            302,
            response.context['form'].errors if response.status_code == 200 else '',
        )
        campagne = Campagne.objects.get(nom=demande.nom_campagne)
        demande.refresh_from_db()
        self.assertEqual(campagne.client, agency)
        self.assertEqual(campagne.lieu, '')
        self.assertEqual(campagne.date_debut, self.start)
        self.assertEqual(campagne.date_fin, self.end)
        self.assertEqual(campagne.type_support, 'panneau')
        self.assertEqual(demande.campagne, campagne)
        self.assertEqual(demande.statut, DemandeReservation.STATUT_VALIDEE)
        self.assertEqual(
            set(LigneCampagne.objects.filter(campagne=campagne).values_list('face_id', flat=True)),
            {face.pk, face_marche.pk},
        )
