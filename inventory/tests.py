import datetime
import io
import zipfile
from importlib import import_module
import openpyxl
from django.apps import apps
from django.contrib.auth.models import AnonymousUser
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.contrib.messages import get_messages
from django.core.cache import cache
from django.template.loader import render_to_string
from django.test import RequestFactory, TestCase
from django.urls import reverse
from django.utils import timezone
from unittest.mock import patch

from campaigns.forms import LigneCampagneForm
from campaigns.models import (
    Campagne,
    Client,
    LigneCampagne,
    Reservation,
    ReservationLigne,
    STATUT_CONFIRMEE,
)
from accounts.models import AuditLog
from inventory.forms import (
    EcranNumeriqueForm,
    EcranProgrammeForm,
    MaintenanceForm,
    SupportForm,
)
from inventory.models import (
    Emplacement,
    EcranNumerique,
    EcranPlageHoraire,
    EcranProgramme,
    FacePanneau,
    FormatSupport,
    Marche,
    Maintenance,
    MaintenancePurchaseOrder,
    ObjectifSpotsEcranAnnuel,
    ScreenEquipment,
    ScreenOperation,
    Support,
    SupportDeletionRequest,
)
from inventory.views import (
    CarteView,
    FormatSupportDetailView,
    FormatSupportListView,
    SupportListView,
    SupportDetailView,
)
from inventory.views import _creer_version_horaire
from planning.models import LogDiffusion
from planning.views import _generer_timeline
from campaigns.context_processors import alerts_data
from geoad.context_processors import inventory_villes


class EcranAnnualObjectiveFormTests(TestCase):
    def test_technical_form_has_no_annual_goal_field(self):
        screen_format = FormatSupport.objects.create(
            code='SCR-CELLS',
            dimensions='6x4',
            categorie='Ecran',
        )
        support = Support.objects.create(
            code='SCREEN-ANNUAL-GOAL',
            nom='Écran avec objectif annuel',
            type_support=Support.TYPE_ECRAN,
            latitude=12.34,
            longitude=-1.52,
        )
        screen = EcranNumerique.objects.create(support=support)
        old_goal = ObjectifSpotsEcranAnnuel.objects.create(
            ecran=screen,
            annee=timezone.localdate().year - 1,
            nombre_spots=24000,
        )
        form = EcranNumeriqueForm(
            data={
                'type_ecran': 'exterieur',
                'resolution': 'fullhd',
                'cellule': screen_format.code,
                'heure_allumage': '06:00',
                'heure_extinction': '23:00',
            },
            instance=screen,
        )

        self.assertTrue(form.is_valid(), form.errors)
        self.assertNotIn('objectif_spots_annuel', form.fields)
        form.save()
        old_goal.refresh_from_db()
        self.assertEqual(old_goal.nombre_spots, 24000)
        self.assertFalse(
            screen.objectifs_annuels.filter(annee=timezone.localdate().year).exists()
        )


class EcranProgrammeHoraireTests(TestCase):
    def setUp(self):
        self.support = Support.objects.create(
            code='SCREEN-SCHEDULE',
            nom='Écran horaires programmés',
            type_support=Support.TYPE_ECRAN,
            latitude=12.34,
            longitude=-1.52,
        )
        self.ecran = EcranNumerique.objects.create(support=self.support)

    def form_data(self, date_debut, **horaires):
        data = {
            'programme-activer_programme': 'on',
            'programme-date_debut': date_debut.isoformat(),
        }
        data.update({
            f'programme-{jour}': horaires.get(jour, '')
            for jour in (
                'lundi', 'mardi', 'mercredi', 'jeudi',
                'vendredi', 'samedi', 'dimanche',
            )
        })
        return data

    def save_programme(self, date_debut, **horaires):
        form = EcranProgrammeForm(
            data=self.form_data(date_debut, **horaires),
            prefix='programme',
        )
        self.assertTrue(form.is_valid(), form.errors)
        _creer_version_horaire(self.ecran, form, None)
        return self.ecran.programmes.get(date_debut=date_debut)

    def test_schedule_supports_multiple_daily_windows_and_history(self):
        first_date = datetime.date(2030, 1, 7)
        first = self.save_programme(
            first_date,
            lundi='06:00-12:00, 13:00-22:00',
        )
        second_date = datetime.date(2030, 1, 10)
        second = self.save_programme(
            second_date,
            jeudi='08:00-12:00, 14:00-18:00',
        )

        first.refresh_from_db()
        self.assertEqual(first.date_fin, datetime.date(2030, 1, 9))
        self.assertIsNone(second.date_fin)
        self.assertEqual(
            self.ecran.plages_actives(first_date),
            [
                (datetime.time(6, 0), datetime.time(12, 0)),
                (datetime.time(13, 0), datetime.time(22, 0)),
            ],
        )
        self.assertEqual(self.ecran.secondes_disponibles_jour(first_date), 15 * 3600)
        self.assertEqual(self.ecran.plages_actives(datetime.date(2030, 1, 8)), [])
        self.assertEqual(
            self.ecran.plages_actives(second_date),
            [
                (datetime.time(8, 0), datetime.time(12, 0)),
                (datetime.time(14, 0), datetime.time(18, 0)),
            ],
        )
        self.assertEqual(self.ecran.programmes.count(), 2)

    def test_schedule_rejects_overlapping_or_invalid_periods(self):
        form = EcranProgrammeForm(
            data=self.form_data(
                datetime.date(2030, 1, 7),
                lundi='06:00-12:00, 11:00-14:00',
            ),
            prefix='programme',
        )

        self.assertFalse(form.is_valid())
        self.assertIn('lundi', form.errors)

    def test_screen_spot_count_uses_operating_windows_for_each_day(self):
        date_cible = datetime.date(2030, 1, 7)
        self.save_programme(
            date_cible,
            lundi='06:00-10:00, 13:00-22:00',
        )
        campaign = Campagne.objects.create(
            client=Client.objects.create(
                nom='Client horaires test',
                telephone='00000002',
                email='screen-schedule@example.com',
            ),
            nom='Campagne horaires test',
            type_support='ecran',
            date_debut=date_cible,
            date_fin=date_cible,
            frequence=3600,
            duree_passage=20,
            tranches_horaires='06:00-23:00',
        )
        line = LigneCampagne.objects.create(
            campagne=campaign,
            support=self.support,
        )

        self.assertEqual(
            line.calculer_spots_sur_periode(date_cible, date_cible),
            13,
        )
        self.assertEqual(self.ecran.calculer_occupation_reelle(date_cible), 260)

    def test_planning_timeline_restarts_at_each_activation_window(self):
        date_cible = datetime.date(2030, 1, 7)
        self.save_programme(
            date_cible,
            lundi='06:00-06:01, 13:00-13:01',
        )
        campaign = Campagne.objects.create(
            client=Client.objects.create(
                nom='Client timeline test',
                telephone='00000003',
                email='screen-timeline@example.com',
            ),
            nom='Campagne timeline test',
            type_support='ecran',
            date_debut=date_cible,
            date_fin=date_cible,
            frequence=3600,
            duree_passage=20,
            tranches_horaires='06:00-23:00',
        )
        LigneCampagne.objects.create(campagne=campaign, support=self.support)

        timeline = _generer_timeline(self.ecran, date_cible)
        times = {item['time'] for item in timeline}

        self.assertIn('06:00:00', times)
        self.assertIn('13:00:00', times)
        self.assertNotIn('12:00:00', times)

    def test_schedule_history_is_managed_from_annual_objectives(self):
        debut_programme = timezone.localdate() - datetime.timedelta(days=10)
        self.save_programme(
            debut_programme,
            lundi='06:00-10:00, 13:00-22:00',
        )
        staff = get_user_model().objects.create_user(
            username='screen-schedule-staff',
            password='test-password',
            role='staff',
        )
        self.client.force_login(staff)

        response = self.client.get(
            reverse('support_edit', args=[self.support.uuid])
        )

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'Historique des programmes')

        response = self.client.get(
            reverse('ecran_objectifs_annuels', args=[self.support.uuid])
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Historique des programmes')
        self.assertContains(response, debut_programme.strftime('%d/%m/%Y'))
        self.assertContains(response, 'Programme modifié le')
        self.assertContains(response, '06:00')
        self.assertContains(response, '22:00')

    def test_annual_objective_uses_base_hours_then_replaced_programs_to_date(self):
        debut_ecran = datetime.datetime(2030, 1, 12, 8)
        Support.objects.filter(pk=self.support.pk).update(
            created_at=timezone.make_aware(debut_ecran)
        )
        self.support.refresh_from_db()
        self.ecran.heure_allumage = datetime.time(6)
        self.ecran.heure_extinction = datetime.time(22)
        self.ecran.save()
        self.save_programme(
            datetime.date(2030, 1, 20),
            lundi='08:00-09:00',
            mardi='08:00-09:00',
            mercredi='08:00-09:00',
            jeudi='08:00-09:00',
            vendredi='08:00-09:00',
            samedi='08:00-09:00',
            dimanche='08:00-09:00',
        )

        objectif = self.ecran.calculer_objectif_spots_annuel(
            2030, datetime.date(2030, 3, 12)
        )

        self.assertEqual(objectif, 32400)


class EcranAnnualObjectiveManagementTests(TestCase):
    def setUp(self):
        self.support = Support.objects.create(
            code='SCREEN-OBJECTIVES',
            nom='Écran objectifs annuels',
            type_support=Support.TYPE_ECRAN,
            latitude=12.34,
            longitude=-1.52,
        )
        self.screen = EcranNumerique.objects.create(support=self.support)
        self.url = reverse('ecran_objectifs_annuels', args=[self.support.uuid])
        self.staff = get_user_model().objects.create_user(
            username='screen-objectives-staff',
            password='test-password',
            role='staff',
        )

    def test_page_defaults_new_targets_and_lists_history(self):
        previous = ObjectifSpotsEcranAnnuel.objects.create(
            ecran=self.screen,
            annee=timezone.localdate().year - 1,
            nombre_spots=24000,
        )
        self.client.force_login(self.staff)

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            f'Objectif {timezone.localdate().year} calculé',
        )
        self.assertContains(response, 'Historique des programmes')
        self.assertContains(response, str(timezone.localdate().year))
        self.assertContains(
            response,
            f'>{response.context["objectif_calcule"]}<',
        )
        self.assertContains(response, 'Horaire de base')
        self.assertNotContains(response, 'Historique des objectifs')
        self.assertContains(response, '3 spots par minute')
        self.assertNotIn('form', response.context)
        self.assertEqual(
            response.context['historique_par_annee'][0]['annee'],
            previous.annee + 1,
        )

    def test_year_is_automatic_and_save_updates_current_year_only(self):
        previous = ObjectifSpotsEcranAnnuel.objects.create(
            ecran=self.screen,
            annee=timezone.localdate().year - 1,
            nombre_spots=24000,
        )
        self.client.force_login(self.staff)

        response = self.client.post(self.url, {
            'annee': previous.annee,
        })

        self.assertRedirects(response, self.url)
        previous.refresh_from_db()
        self.assertEqual(previous.nombre_spots, 24000)
        self.assertEqual(
            self.screen.objectifs_annuels.get(
                annee=timezone.localdate().year
            ).nombre_spots,
            self.screen.calculer_objectif_spots_annuel(
                timezone.localdate().year
            ),
        )
        self.assertEqual(
            set(self.screen.objectifs_annuels.values_list('annee', flat=True)),
            {previous.annee, timezone.localdate().year},
        )

    def test_program_saved_here_recalculates_the_target_automatically(self):
        today = timezone.localdate()
        jour_actif = today.weekday()
        data = {
            'annee': today.year,
            'programme-date_debut': today.isoformat(),
        }
        data.update({
            f'programme-{field_name}': (
                '08:00-09:00' if jour == jour_actif else ''
            )
            for field_name, jour, _ in EcranProgrammeForm.JOUR_FIELDS
        })
        self.client.force_login(self.staff)

        response = self.client.post(self.url, data)

        self.assertRedirects(response, self.url)
        programme = self.screen.programmes.get(date_debut=today)
        self.assertEqual(
            self.screen.plages_actives(today),
            [(datetime.time(8, 0), datetime.time(9, 0))],
        )
        objectif = self.screen.objectifs_annuels.get(annee=today.year)
        self.assertEqual(
            objectif.nombre_spots,
            self.screen.calculer_objectif_spots_annuel(today.year, today),
        )
        self.assertEqual(programme.date_fin, None)

    def test_existing_program_can_be_edited_from_history(self):
        today = timezone.localdate()
        programme = EcranProgramme.objects.create(
            ecran=self.screen,
            date_debut=today,
            date_fin=today,
        )
        EcranPlageHoraire.objects.create(
            programme=programme,
            jour_semaine=today.weekday(),
            heure_debut=datetime.time(6, 0),
            heure_fin=datetime.time(8, 0),
        )
        suivant = EcranProgramme.objects.create(
            ecran=self.screen,
            date_debut=today + datetime.timedelta(days=1),
        )
        ObjectifSpotsEcranAnnuel.objects.create(
            ecran=self.screen,
            annee=today.year,
            nombre_spots=1,
        )
        self.client.force_login(self.staff)

        edit_response = self.client.get(
            self.url,
            {'modifier_programme': programme.pk},
        )

        self.assertEqual(edit_response.status_code, 200)
        self.assertContains(edit_response, 'Modifier le programme')
        self.assertContains(
            edit_response,
            f'?modifier_programme={programme.pk}',
        )
        field_name = EcranProgrammeForm.JOUR_FIELDS[today.weekday()][0]
        self.assertEqual(
            edit_response.context['programme_form'].initial[field_name],
            '06:00-08:00',
        )
        data = {
            'programme_id': programme.pk,
            f'programme-{field_name}': '09:00-10:00',
        }
        response = self.client.post(self.url, data)

        self.assertRedirects(response, self.url)
        programme.refresh_from_db()
        suivant.refresh_from_db()
        self.assertEqual(programme.date_debut, today)
        self.assertEqual(programme.date_fin, today)
        self.assertEqual(suivant.date_debut, today + datetime.timedelta(days=1))
        self.assertEqual(
            list(programme.plages.values_list(
                'jour_semaine', 'heure_debut', 'heure_fin'
            )),
            [(today.weekday(), datetime.time(9, 0), datetime.time(10, 0))],
        )
        self.assertEqual(
            self.screen.objectifs_annuels.get(annee=today.year).nombre_spots,
            self.screen.calculer_objectif_spots_annuel(
                today.year,
                datetime.date(today.year, 12, 31),
            ),
        )

    def test_non_staff_cannot_manage_annual_targets(self):
        technician = get_user_model().objects.create_user(
            username='screen-objectives-technician',
            password='test-password',
            role='technicien',
        )
        self.client.force_login(technician)

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 302)
        self.assertFalse(ObjectifSpotsEcranAnnuel.objects.exists())

    def test_screen_detail_shows_dashboard_style_current_and_annual_rates(self):
        today = timezone.localdate()
        client = Client.objects.create(
            nom='Client taux écran',
            telephone='00000001',
            email='screen-rates@example.com',
        )
        campaign = Campagne.objects.create(
            client=client,
            nom='Campagne taux écran',
            type_support='ecran',
            date_debut=today,
            date_fin=today,
            statut=Campagne.STATUT_EN_COURS,
            frequence=120,
            duree_passage=10,
            tranches_horaires='08:00-09:00',
        )
        line = LigneCampagne.objects.create(campagne=campaign, support=self.support)
        line = LigneCampagne.objects.select_related(
            'campagne', 'support__ecran_info'
        ).get(pk=line.pk)
        self.screen.refresh_from_db()
        programme = EcranProgramme.objects.create(
            ecran=self.screen,
            date_debut=today,
        )
        EcranPlageHoraire.objects.create(
            programme=programme,
            jour_semaine=today.weekday(),
            heure_debut=datetime.time(8, 0),
            heure_fin=datetime.time(9, 0),
        )
        self.client.force_login(self.staff)

        response = self.client.get(reverse('support_detail', args=[self.support.uuid]))

        self.assertEqual(response.status_code, 200)
        telemetry_spot = response.context['spots_data'][0]
        self.assertEqual(telemetry_spot['dur'], 20)
        self.assertEqual(telemetry_spot['interval'], 120)
        self.assertEqual(
            response.context['ecran_programme_data'][0]['windows'],
            [['08:00', '09:00']],
        )
        expected_current_rate = round(
            line.calculer_spots_sur_periode(today, today)
            * EcranNumerique.DUREE_SPOT_SECONDES
            / self.screen.secondes_disponibles_jour(today)
            * 100,
            1,
        )
        expected_annual_rate = round(
            line.calculer_spots_sur_periode(today, today)
            / self.screen.calculer_objectif_spots_annuel(today.year, today)
            * 100,
            1,
        )
        self.assertIn(
            ('Taux actuel', 'bi-speedometer2', f'{expected_current_rate}%', 'var(--color-primary)'),
            response.context['ecran_stats'],
        )
        self.assertIn(
            (
                f'Taux annuel {today.year} (01/01 à aujourd’hui)',
                'bi-graph-up',
                f'{expected_annual_rate}%',
                'var(--color-primary)',
            ),
            response.context['ecran_stats'],
        )
        self.assertContains(response, 'Objectifs annuels')


class SupportDetailReservationDisplayTests(TestCase):
    def test_support_detail_shows_reserving_client(self):
        support = Support.objects.create(
            code='SUPPORT-RESERVATION-CLIENT',
            nom='Support avec réservation',
            type_support=Support.TYPE_PANNEAU,
            latitude=12.34,
            longitude=-1.52,
        )
        face = FacePanneau.objects.create(support=support, label='A')
        client = Client.objects.create(
            nom='Client réservation support',
            telephone='00000000',
            email='support-reservation-client@example.com',
        )
        now = timezone.now()
        reservation = Reservation.objects.create(
            client=client,
            nom='Réservation panneau test',
            date_debut=now - datetime.timedelta(days=1),
            date_fin=now + datetime.timedelta(days=1),
            statut=STATUT_CONFIRMEE,
        )
        ReservationLigne.objects.create(
            reservation=reservation,
            support=support,
            face=face,
        )
        staff = get_user_model().objects.create_user(
            username='support-reservation-staff',
            password='test-password',
            role='staff',
        )
        self.client.force_login(staff)

        response = self.client.get(reverse('support_detail', args=[support.uuid]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, client.nom)


class PanelOccupancyRateTests(TestCase):
    def test_panel_detail_shows_current_and_annual_occupancy_rates(self):
        today = timezone.localdate()
        support = Support.objects.create(
            code='PANEL-RATES',
            nom='Panneau avec taux',
            type_support=Support.TYPE_PANNEAU,
            latitude=12.34,
            longitude=-1.52,
        )
        face_a = FacePanneau.objects.create(support=support, label='A')
        face_b = FacePanneau.objects.create(support=support, label='B')
        client = Client.objects.create(
            nom='Client taux panneau',
            telephone='00000000',
            email='panel-rates@example.com',
        )
        completed_campaign = Campagne.objects.create(
            client=client,
            nom='Campagne terminée panneau',
            date_debut=today.replace(month=1, day=1),
            date_fin=today.replace(month=1, day=2),
            statut=Campagne.STATUT_TERMINEE,
            type_support='12m2',
        )
        future_campaign = Campagne.objects.create(
            client=client,
            nom='Campagne future panneau',
            date_debut=today + datetime.timedelta(days=1),
            date_fin=today + datetime.timedelta(days=2),
            statut=Campagne.STATUT_A_VENIR,
            type_support='12m2',
        )
        LigneCampagne.objects.create(
            campagne=completed_campaign,
            support=support,
            face=face_a,
        )
        LigneCampagne.objects.create(
            campagne=future_campaign,
            support=support,
            face=face_b,
        )
        staff = get_user_model().objects.create_user(
            username='panel-rates-staff',
            password='test-password',
            role='staff',
        )
        self.client.force_login(staff)

        response = self.client.get(reverse('support_detail', args=[support.uuid]))

        self.assertEqual(response.status_code, 200)
        year_days = (
            today.replace(month=12, day=31)
            - today.replace(month=1, day=1)
        ).days + 1
        elapsed_days = (today - today.replace(month=1, day=1)).days + 1
        self.assertEqual(
            response.context['panneau_stats'],
            [
                (
                    'Taux actuel',
                    'bi-speedometer2',
                    f'{round(2 / (2 * elapsed_days) * 100, 1)}%',
                    'var(--color-primary)',
                ),
                (
                    f'Taux annuel {today.year}',
                    'bi-graph-up',
                    f'{round(4 / (2 * year_days) * 100, 1)}%',
                    'var(--color-primary)',
                ),
            ],
        )
        face_stats = {
            face.label: (face.taux_actuel, face.taux_annuel)
            for face in response.context['faces']
        }
        self.assertEqual(
            face_stats['A'],
            (
                round(2 / elapsed_days * 100, 1),
                round(2 / year_days * 100, 1),
            ),
        )
        self.assertEqual(face_stats['B'], (0.0, round(2 / year_days * 100, 1)))
        self.assertContains(response, "Taux d'occupation")
        self.assertContains(response, f'Taux annuel {today.year}')
        self.assertContains(response, 'Taux actuel :</strong>')


class RepairStartTrackingTests(TestCase):
    def test_technician_cannot_manage_another_users_completed_maintenance(self):
        technician = get_user_model().objects.create_user(
            username='maintenance-read-only-tech',
            password='test-password',
            role='technicien',
        )
        owner = get_user_model().objects.create_user(
            username='maintenance-owner',
            password='test-password',
            role='staff',
        )
        support = Support.objects.create(
            code='MAINTENANCE-READ-ONLY',
            nom='Support consultation seule',
            type_support=Support.TYPE_ECRAN,
            latitude=12.34,
            longitude=-1.52,
        )
        maintenance = Maintenance.objects.create(
            support=support,
            effectue_par=owner,
            etat_apres=Support.ETAT_BON,
        )
        self.client.force_login(technician)

        detail_url = reverse('maintenance_detail', args=[maintenance.pk])
        list_response = self.client.get(reverse('maintenance_list'))
        response = self.client.get(detail_url)

        self.assertContains(list_response, maintenance.support.code)
        self.assertNotContains(
            list_response,
            reverse('maintenance_update', args=[maintenance.pk]),
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, maintenance.support.code)
        self.assertNotContains(response, reverse('maintenance_update', args=[maintenance.pk]))
        self.assertNotContains(
            response,
            reverse('maintenance_quick_repair', args=[maintenance.pk]),
        )
        self.assertEqual(
            self.client.get(reverse('maintenance_update', args=[maintenance.pk])).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                reverse('maintenance_quick_repair', args=[maintenance.pk]),
                {'etat_apres': Support.ETAT_BON},
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                reverse('maintenance_start_repair', args=[maintenance.pk]),
            ).status_code,
            404,
        )
        maintenance.refresh_from_db()
        self.assertEqual(maintenance.etat_apres, Support.ETAT_BON)
        self.assertEqual(Maintenance.objects.filter(support=support).count(), 1)

    def test_maintenance_creation_is_audited_with_actor_and_values(self):
        technician = get_user_model().objects.create_user(
            username='maintenance-audit-create',
            password='test-password',
            role='technicien',
        )
        support = Support.objects.create(
            code='MAINTENANCE-AUDIT-CREATE',
            nom='Support audit création',
            type_support=Support.TYPE_ECRAN,
            latitude=12.34,
            longitude=-1.52,
        )
        self.client.force_login(technician)

        response = self.client.post(
            reverse('maintenance_create'),
            {
                'support': support.pk,
                'date_intervention': '2026-10-24T10:00',
                'etat_apres': Support.ETAT_PANNE,
                'description': 'Panne détectée sur site',
            },
        )

        self.assertEqual(response.status_code, 302)
        maintenance = Maintenance.objects.get(support=support)
        audit = AuditLog.objects.get(
            user=technician,
            action=AuditLog.ACTION_CREATE,
            object_id=maintenance.pk,
        )
        self.assertIn(support.code, audit.detail)
        self.assertEqual(audit.changes['etat_apres']['apres'], Support.ETAT_PANNE)
        self.assertEqual(audit.changes['description']['apres'], 'Panne détectée sur site')

    def test_maintenance_update_is_audited_with_changed_fields(self):
        technician = get_user_model().objects.create_user(
            username='maintenance-audit-update',
            password='test-password',
            role='technicien',
        )
        support = Support.objects.create(
            code='MAINTENANCE-AUDIT-UPDATE',
            nom='Support audit modification',
            type_support=Support.TYPE_ECRAN,
            latitude=12.34,
            longitude=-1.52,
        )
        maintenance = Maintenance.objects.create(
            support=support,
            effectue_par=technician,
            etat_apres=Support.ETAT_PANNE,
            description='Ancienne description',
        )
        self.client.force_login(technician)

        response = self.client.post(
            reverse('maintenance_update', args=[maintenance.pk]),
            {
                'support': support.pk,
                'date_intervention': maintenance.date_intervention.strftime('%Y-%m-%dT%H:%M'),
                'etat_apres': Support.ETAT_BON,
                'description': 'Panne réparée',
            },
        )

        self.assertEqual(response.status_code, 302)
        audit = AuditLog.objects.get(
            user=technician,
            action=AuditLog.ACTION_ETAT_CHANGE,
            object_id=maintenance.pk,
        )
        self.assertEqual(
            audit.changes['etat_apres'],
            {'avant': Support.ETAT_PANNE, 'apres': Support.ETAT_BON},
        )
        self.assertEqual(
            audit.changes['description'],
            {'avant': 'Ancienne description', 'apres': 'Panne réparée'},
        )

    def test_quick_repair_and_repair_start_are_audited(self):
        technician = get_user_model().objects.create_user(
            username='maintenance-audit-repair',
            password='test-password',
            role='technicien',
        )
        support = Support.objects.create(
            code='MAINTENANCE-AUDIT-REPAIR',
            nom='Support audit réparation',
            type_support=Support.TYPE_ECRAN,
            latitude=12.34,
            longitude=-1.52,
        )
        maintenance = Maintenance.objects.create(
            support=support,
            effectue_par=technician,
            etat_apres=Support.ETAT_PANNE,
        )
        self.client.force_login(technician)

        response = self.client.post(
            reverse('maintenance_quick_repair', args=[maintenance.pk]),
            {
                'etat_apres': Support.ETAT_BON,
                'description': 'Écran remis en service',
            },
        )

        self.assertEqual(response.status_code, 302)
        maintenance.refresh_from_db()
        self.assertEqual(Maintenance.objects.filter(support=support).count(), 1)
        progress_audit = AuditLog.objects.get(
            user=technician,
            action=AuditLog.ACTION_ETAT_CHANGE,
            object_id=maintenance.pk,
        )
        self.assertEqual(
            progress_audit.changes['etat_apres'],
            {'avant': Support.ETAT_PANNE, 'apres': Support.ETAT_BON},
        )
        self.assertEqual(maintenance.etat_apres, Support.ETAT_BON)
        self.assertEqual(maintenance.reparee_par, technician)
        self.assertIsNotNone(maintenance.reparee_le)
        self.assertEqual(maintenance.resolue_par, technician)
        self.assertIsNotNone(maintenance.resolue_le)

        second_support = Support.objects.create(
            code='MAINTENANCE-AUDIT-START',
            nom='Support audit démarrage',
            type_support=Support.TYPE_ECRAN,
            latitude=12.35,
            longitude=-1.53,
        )
        open_maintenance = Maintenance.objects.create(
            support=second_support,
            effectue_par=technician,
            etat_apres=Support.ETAT_PANNE,
        )
        response = self.client.post(
            reverse('maintenance_start_repair', args=[open_maintenance.pk]),
        )

        self.assertEqual(response.status_code, 302)
        start_audit = AuditLog.objects.get(
            user=technician,
            action=AuditLog.ACTION_UPDATE,
            object_id=open_maintenance.pk,
        )
        self.assertIn('Démarrage de la réparation', start_audit.detail)
        self.assertEqual(
            start_audit.changes['reparation_commencee_par']['apres'],
            str(technician),
        )

    def test_client_cannot_manage_maintenance(self):
        client_user = get_user_model().objects.create_user(
            username='maintenance-read-only-client',
            password='test-password',
            role='client',
        )
        owner = get_user_model().objects.create_user(
            username='maintenance-client-test-owner',
            password='test-password',
            role='staff',
        )
        support = Support.objects.create(
            code='MAINTENANCE-CLIENT-READ-ONLY',
            nom='Support client lecture seule',
            type_support=Support.TYPE_ECRAN,
            latitude=12.34,
            longitude=-1.52,
        )
        maintenance = Maintenance.objects.create(
            support=support,
            effectue_par=owner,
            etat_apres=Support.ETAT_PANNE,
        )
        self.client.force_login(client_user)

        list_response = self.client.get(reverse('maintenance_list'))
        detail_response = self.client.get(
            reverse('maintenance_detail', args=[maintenance.pk]),
        )

        self.assertNotContains(
            list_response,
            reverse('maintenance_update', args=[maintenance.pk]),
        )
        self.assertEqual(detail_response.status_code, 200)
        self.assertNotContains(
            detail_response,
            reverse('maintenance_update', args=[maintenance.pk]),
        )
        for route_name in (
            'maintenance_update',
            'maintenance_quick_repair',
            'maintenance_start_repair',
        ):
            with self.subTest(route=route_name):
                url = reverse(route_name, args=[maintenance.pk])
                response = (
                    self.client.get(url)
                    if route_name == 'maintenance_update'
                    else self.client.post(url, {'etat_apres': Support.ETAT_BON})
                )
                self.assertEqual(response.status_code, 404)

        self.assertEqual(Maintenance.objects.filter(support=support).count(), 1)

    def test_technician_can_start_an_open_repair_without_changing_support_state(self):
        technician = get_user_model().objects.create_user(
            username='repair-start-tech',
            password='test-password',
            role='technicien',
        )
        support = Support.objects.create(
            code='REPAIR-START',
            nom='Support réparation',
            type_support=Support.TYPE_ECRAN,
            latitude=12.34,
            longitude=-1.52,
        )
        maintenance = Maintenance.objects.create(
            support=support,
            effectue_par=technician,
            etat_apres=Support.ETAT_PANNE,
        )
        self.client.force_login(technician)

        response = self.client.post(
            reverse('maintenance_start_repair', args=[maintenance.pk]),
        )

        self.assertRedirects(
            response,
            reverse('maintenance_detail', args=[maintenance.pk]),
        )
        maintenance.refresh_from_db()
        support.refresh_from_db()
        self.assertIsNotNone(maintenance.reparation_commencee_le)
        self.assertEqual(maintenance.reparation_commencee_par, technician)
        self.assertEqual(support.etat, Support.ETAT_PANNE)

        detail = self.client.get(reverse('maintenance_detail', args=[maintenance.pk]))
        self.assertContains(detail, 'En cours de réparation')
        self.assertNotContains(detail, 'Démarrer la réparation')

    def test_technician_can_take_over_another_users_started_repair(self):
        technician = get_user_model().objects.create_user(
            username='repair-takeover-tech',
            password='test-password',
            role='technicien',
        )
        owner = get_user_model().objects.create_user(
            username='repair-takeover-owner',
            password='test-password',
            role='staff',
        )
        support = Support.objects.create(
            code='REPAIR-TAKEOVER',
            nom='Support reprise réparation',
            type_support=Support.TYPE_ECRAN,
            latitude=12.35,
            longitude=-1.53,
        )
        maintenance = Maintenance.objects.create(
            support=support,
            effectue_par=owner,
            etat_apres=Support.ETAT_PANNE,
            reparation_commencee_le=datetime.datetime(
                2026, 10, 28, 10, 0, tzinfo=datetime.timezone.utc,
            ),
            reparation_commencee_par=owner,
            description='Diagnostic initial',
        )
        self.client.force_login(technician)

        update_url = reverse('maintenance_update', args=[maintenance.pk])
        list_response = self.client.get(reverse('maintenance_list'))
        self.assertContains(list_response, update_url)
        self.assertEqual(self.client.get(update_url).status_code, 200)
        response = self.client.post(
            update_url,
            {
                'support': support.pk,
                'date_intervention': maintenance.date_intervention.strftime('%Y-%m-%dT%H:%M'),
                'etat_apres': Support.ETAT_PANNE,
                'description': 'Diagnostic repris et complété',
            },
        )
        self.assertEqual(response.status_code, 302)
        maintenance.refresh_from_db()
        self.assertEqual(maintenance.description, 'Diagnostic repris et complété')
        self.assertEqual(maintenance.reparation_commencee_par, owner)

        response = self.client.post(
            reverse('maintenance_quick_repair', args=[maintenance.pk]),
            {
                'etat_apres': Support.ETAT_BON,
                'description': 'Réparation terminée par le technicien repreneur',
            },
        )
        self.assertEqual(response.status_code, 302)
        maintenance.refresh_from_db()
        self.assertEqual(Maintenance.objects.filter(support=support).count(), 1)
        self.assertEqual(maintenance.etat_apres, Support.ETAT_BON)
        self.assertEqual(maintenance.resolue_par, technician)
        self.assertEqual(
            maintenance.description.splitlines()[-1],
            '[Suivi du ' + timezone.localtime(maintenance.resolue_le).strftime('%d/%m/%Y à %H:%M') +
            ' — ' + technician.username + '] Réparation terminée par le technicien repreneur',
        )

    def test_technician_can_start_an_unassigned_open_repair(self):
        technician = get_user_model().objects.create_user(
            username='repair-start-unassigned-tech',
            password='test-password',
            role='technicien',
        )
        support = Support.objects.create(
            code='REPAIR-START-UNASSIGNED',
            nom='Support réparation non attribué',
            type_support=Support.TYPE_ECRAN,
            latitude=12.35,
            longitude=-1.53,
        )
        maintenance = Maintenance.objects.create(
            support=support,
            etat_apres=Support.ETAT_PANNE,
        )
        self.client.force_login(technician)

        response = self.client.post(
            reverse('maintenance_start_repair', args=[maintenance.pk]),
        )

        self.assertEqual(response.status_code, 302)
        maintenance.refresh_from_db()
        self.assertIsNotNone(maintenance.reparation_commencee_le)
        self.assertEqual(maintenance.reparation_commencee_par, technician)

    def test_staff_can_start_a_repair(self):
        staff_user = get_user_model().objects.create_user(
            username='repair-start-staff',
            password='test-password',
            role='staff',
        )
        support = Support.objects.create(
            code='REPAIR-START-STAFF',
            nom='Support réparation staff',
            type_support=Support.TYPE_ECRAN,
            latitude=12.36,
            longitude=-1.54,
        )
        maintenance = Maintenance.objects.create(
            support=support,
            etat_apres=Support.ETAT_A_MAINTENIR,
        )
        self.client.force_login(staff_user)

        response = self.client.post(
            reverse('maintenance_start_repair', args=[maintenance.pk]),
        )

        self.assertEqual(response.status_code, 302)
        maintenance.refresh_from_db()
        self.assertIsNotNone(maintenance.reparation_commencee_le)
        self.assertEqual(maintenance.reparation_commencee_par, staff_user)


class PreventiveMaintenanceStateTests(TestCase):
    def test_screen_signal_can_target_an_installed_equipment(self):
        admin = get_user_model().objects.create_user(username='screen-signal-admin', role='admin')
        self.client.force_login(admin)
        screen = Support.objects.create(
            code='SCREEN-SIGNAL', nom='Écran test', type_support=Support.TYPE_ECRAN,
            latitude=12.34, longitude=-1.52,
        )
        equipment = ScreenEquipment.objects.create(
            screen=screen, kind=ScreenEquipment.Kind.COMPUTER,
            presence=ScreenEquipment.Presence.PRESENT, name='Ordinateur de test',
        )
        url = reverse('maintenance_create', args=[screen.pk])
        response = self.client.get(url)
        self.assertContains(response, 'Ordinateur de test')
        response = self.client.post(url, {
            'support': screen.pk, 'equipment': equipment.pk, 'nature': Maintenance.Nature.CONSTAT,
            'effectue_par': admin.pk, 'date_intervention': '2026-10-24T10:00',
        })
        report = screen.maintenances.get()
        self.assertRedirects(response, reverse('maintenance_detail', args=[report.pk]))
        self.assertEqual(report.equipment, equipment)
        self.assertEqual(report.etat_apres, Maintenance.ETAT_A_MAINTENIR)
        self.assertEqual(report.equipment_operation.kind, ScreenOperation.Kind.SIGNAL)
        screen.refresh_from_db()
        self.assertEqual(screen.etat, Support.ETAT_BON)

    def test_new_maintenance_applies_to_the_whole_panel(self):
        panel = Support.objects.create(
            code='MAINT-WHOLE-PANEL', nom='Panneau', type_support=Support.TYPE_PANNEAU,
            latitude=12.34, longitude=-1.52,
        )
        face = FacePanneau.objects.create(support=panel, label='A')
        FacePanneau.objects.create(support=panel, label='B')
        user = get_user_model().objects.create_user(username='maintenance-whole-panel', role='admin')
        self.client.force_login(user)
        url = reverse('maintenance_create', args=[panel.pk])
        form = self.client.get(url)
        self.assertContains(form, 'Nature du rapport')
        self.assertContains(form, 'Rapport et ')
        self.assertNotContains(form, 'Face A')
        self.assertNotContains(form, 'etat_face_')
        fields = {
            'support': panel.pk, 'effectue_par': user.pk, 'date_intervention': '2026-10-24T10:00',
            'nature': Maintenance.Nature.PANNE,
            'face': face.pk, f'etat_face_{face.pk}': Support.ETAT_PANNE,
        }
        fields['etat_apres'] = Support.ETAT_BON
        self.assertEqual(self.client.post(url, fields).status_code, 302)
        report = panel.maintenances.get()
        self.assertIsNone(report.face_id)
        self.assertEqual(report.nature, Maintenance.Nature.PANNE)
        self.assertEqual(report.etat_apres, Maintenance.ETAT_PANNE)
        panel.refresh_from_db()
        self.assertEqual(panel.etat, Support.ETAT_PANNE)

    def test_report_nature_controls_state_and_movement_blocks_faces_until_finished(self):
        user = get_user_model().objects.create_user(username='maintenance-nature-admin', role='admin')
        self.client.force_login(user)
        panel = Support.objects.create(
            code='MAINT-MOVE', nom='Panneau', type_support=Support.TYPE_PANNEAU,
            latitude=12.34, longitude=-1.52,
        )
        faces = [FacePanneau.objects.create(support=panel, label=label) for label in ('A', 'B')]
        url = reverse('maintenance_create', args=[panel.pk])
        form = self.client.get(url)
        self.assertNotContains(form, '<option value="reparation"')
        self.assertNotContains(form, '<option value="autre"')
        self.assertContains(form, 'id="bloc-etat-global" hidden')
        payload = {'support': panel.pk, 'effectue_par': user.pk, 'date_intervention': '2026-10-24T10:00'}

        response = self.client.post(
            url,
            {**payload, 'nature': Maintenance.Nature.CONSTAT},
        )
        self.assertEqual(response.status_code, 302)
        signal = panel.maintenances.get(nature=Maintenance.Nature.CONSTAT)
        for nature in (Maintenance.Nature.ENTRETIEN, Maintenance.Nature.PANNE):
            with self.subTest(nature=nature):
                response = self.client.post(url, {**payload, 'nature': nature})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(panel.maintenances.count(), 1)

        self.client.post(
            reverse('maintenance_quick_repair', args=[signal.pk]),
            {'etat_apres': Support.ETAT_BON, 'description': 'Signalement résolu'},
        )
        panel.refresh_from_db()
        self.assertEqual(panel.etat, Support.ETAT_BON)
        self.assertEqual(panel.maintenances.count(), 1)

        response = self.client.post(
            url,
            {**payload, 'nature': Maintenance.Nature.ENTRETIEN},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(panel.maintenances.get(nature=Maintenance.Nature.ENTRETIEN).etat_apres, '')

        response = self.client.post(
            url,
            {**payload, 'nature': Maintenance.Nature.DEPLACEMENT},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(panel.maintenances.count(), 3)
        for face in faces:
            face.refresh_from_db()
            self.assertEqual(face.etat, Support.ETAT_BON)
            self.assertFalse(face.is_disponible())
            self.assertFalse(face.is_disponibles())

        move = panel.maintenances.get(nature=Maintenance.Nature.DEPLACEMENT)
        self.assertContains(self.client.get(reverse('maintenance_detail', args=[move.pk])), 'Terminer le déplacement')
        self.assertEqual(self.client.post(reverse('maintenance_quick_repair', args=[move.pk])).status_code, 302)
        panel.refresh_from_db()
        self.assertEqual(panel.etat, Support.ETAT_BON)
        for face in faces:
            face.refresh_from_db()
            self.assertTrue(face.is_disponibles())

    def test_maintenance_form_offers_only_the_three_intervention_states(self):
        self.assertEqual(
            dict(Support.ETAT_CHOICES)[Support.ETAT_A_MAINTENIR],
            'Signal',
        )
        self.assertNotIn('ETAT_MAINTENANCE', Support.__dict__)
        form = MaintenanceForm()
        self.assertEqual(
            list(form.fields['etat_apres'].choices),
            list(MaintenanceForm.ETAT_CHOICES),
        )
        self.assertNotIn(
            'maintenance',
            [state for state, _ in form.fields['etat_apres'].choices],
        )
        self.assertIn(
            (Support.ETAT_A_MAINTENIR, 'Signal'),
            form.fields['etat_apres'].choices,
        )

    def test_maintenance_marks_screen_functional_but_due_for_maintenance(self):
        screen = Support.objects.create(
            code='MAINT-SCREEN',
            nom='Écran à entretenir',
            type_support=Support.TYPE_ECRAN,
            latitude=12.34,
            longitude=-1.52,
        )

        Maintenance.objects.create(
            support=screen,
            etat_apres=Support.ETAT_A_MAINTENIR,
        )

        screen.refresh_from_db()
        self.assertEqual(screen.etat, Support.ETAT_A_MAINTENIR)

    def test_signal_maintenance_detail_offers_quick_repair(self):
        user = get_user_model().objects.create_user(
            username='maintenance-signal-repair',
            password='test-password',
            role='admin',
        )
        self.client.force_login(user)
        screen = Support.objects.create(
            code='MAINT-SIGNAL-REPAIR',
            nom='Écran avec signal',
            type_support=Support.TYPE_ECRAN,
            latitude=12.34,
            longitude=-1.52,
        )
        maintenance = Maintenance.objects.create(
            support=screen,
            etat_apres=Support.ETAT_A_MAINTENIR,
        )

        response = self.client.get(
            reverse('maintenance_detail', args=[maintenance.pk]),
        )

        self.assertContains(response, 'Signal — Équipement fonctionnel')
        self.assertContains(response, 'Avancement de la réparation')
        self.assertContains(response, 'data-bs-target="#modalReparationRapide"', count=1)
        self.assertContains(response, 'Parcours du dossier')
        self.assertContains(response, 'aria-current="step"')
        self.assertContains(response, 'name="etat_apres"')
        self.assertContains(response, 'État actuel :')
        self.assertContains(response, '<div class="fw-bold text-dark">Signal</div>')
        self.assertNotContains(response, '<option value="a_maintenir"')
        self.assertContains(
            response,
            f'action="{reverse("maintenance_quick_repair", args=[maintenance.pk])}"',
        )

        response = self.client.post(
            reverse('maintenance_quick_repair', args=[maintenance.pk]),
            {'etat_apres': Support.ETAT_A_MAINTENIR},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Maintenance.objects.filter(support=screen).count(), 1)
        screen.refresh_from_db()
        self.assertEqual(screen.etat, Support.ETAT_A_MAINTENIR)

        response = self.client.post(
            reverse('maintenance_quick_repair', args=[maintenance.pk]),
            {'etat_apres': Support.ETAT_BON},
        )

        self.assertEqual(response.status_code, 302)
        maintenance.refresh_from_db()
        self.assertEqual(Maintenance.objects.filter(support=screen).count(), 1)
        self.assertEqual(maintenance.etat_apres, Support.ETAT_BON)
        self.assertIsNotNone(maintenance.resolue_le)
        self.assertEqual(maintenance.suivi_etat_initial, Support.ETAT_A_MAINTENIR)
        detail = self.client.get(reverse('maintenance_detail', args=[maintenance.pk]))
        self.assertContains(detail, 'Parcours du dossier')
        self.assertContains(detail, 'Terminé')
        self.assertNotContains(detail, 'Enregistrer une réparation')
        screen.refresh_from_db()
        self.assertEqual(screen.etat, Support.ETAT_BON)

    def test_previous_face_signal_does_not_replace_whole_panel_workflow(self):
        user = get_user_model().objects.create_user(username='maintenance-legacy-face', role='admin')
        self.client.force_login(user)
        panel = Support.objects.create(
            code='MAINT-LEGACY-FACE', nom='Panneau', type_support=Support.TYPE_PANNEAU,
            latitude=12.34, longitude=-1.52,
        )
        face = FacePanneau.objects.create(support=panel, label='A')
        face_report = Maintenance.objects.create(support=panel, face=face, etat_apres=Support.ETAT_A_MAINTENIR)
        url = reverse('maintenance_create', args=[panel.pk])
        form = self.client.get(url)
        self.assertNotContains(form, 'Face A')
        self.assertNotContains(form, 'etat_face_')
        self.assertContains(form, 'Nature du rapport')
        self.assertNotContains(form, 'name="cout_deplacement_fcfa"')
        self.assertNotContains(form, 'name="cout_reparation_fcfa"')
        payload = {
            'support': panel.pk, 'effectue_par': user.pk, 'date_intervention': '2026-10-24T10:00',
            'etat_apres': Support.ETAT_PANNE, 'nature': Maintenance.Nature.CONSTAT,
        }
        self.assertEqual(self.client.post(url, payload).status_code, 302)
        report = panel.maintenances.get(face__isnull=True)
        self.assertContains(self.client.get(url), reverse('maintenance_detail', args=[report.pk]))
        self.assertEqual(self.client.post(url, payload).status_code, 200)
        face_report.refresh_from_db()
        self.assertEqual(face_report.face_id, face.pk)
        self.assertEqual(face_report.etat_apres, Support.ETAT_A_MAINTENIR)

    def test_blocked_support_cannot_receive_new_maintenance_until_repaired(self):
        user = get_user_model().objects.create_user(
            username='maintenance-blocked-create',
            password='test-password',
            role='admin',
        )
        self.client.force_login(user)

        for index, state in enumerate(
            (Support.ETAT_A_MAINTENIR, Support.ETAT_PANNE),
            start=1,
        ):
            with self.subTest(state=state):
                screen = Support.objects.create(
                    code=f'MAINT-BLOCKED-{index}',
                    nom='Écran à réparer',
                    type_support=Support.TYPE_ECRAN,
                    etat=state,
                    latitude=12.34,
                    longitude=-1.52,
                )
                existing = Maintenance.objects.create(
                    support=screen,
                    etat_apres=state,
                )
                initial_count = Maintenance.objects.filter(
                    support=screen,
                ).count()

                response = self.client.get(
                    reverse('maintenance_create', args=[screen.pk]),
                )
                self.assertContains(response, screen.get_etat_display())
                self.assertContains(response, 'Réparez ce support')
                self.assertContains(response, 'disabled')

                response = self.client.post(
                    reverse('maintenance_create', args=[screen.pk]),
                    {
                        'support': screen.pk,
                        'effectue_par': user.pk,
                        'date_intervention': '2026-10-24T10:00',
                        'etat_apres': Support.ETAT_BON,
                    },
                )
                self.assertEqual(response.status_code, 200)
                self.assertEqual(
                    Maintenance.objects.filter(support=screen).count(),
                    initial_count,
                )
                self.assertContains(response, 'Réparez ce support')

                self.client.post(
                    reverse('maintenance_quick_repair', args=[existing.pk]),
                )
                screen.refresh_from_db()
                self.assertEqual(screen.etat, Support.ETAT_BON)

                response = self.client.post(
                    reverse('maintenance_create', args=[screen.pk]),
                    {
                        'support': screen.pk,
                        'effectue_par': user.pk,
                        'date_intervention': '2026-10-24T10:00',
                        'etat_apres': Support.ETAT_BON,
                    },
                )
                self.assertEqual(response.status_code, 302)

    def test_panel_state_tracks_preventive_and_failed_faces(self):
        panel = Support.objects.create(
            code='MAINT-PANEL',
            nom='Panneau à entretenir',
            type_support=Support.TYPE_PANNEAU,
            latitude=12.34,
            longitude=-1.52,
        )
        face_a = FacePanneau.objects.create(support=panel, label='A')
        face_b = FacePanneau.objects.create(support=panel, label='B')

        Maintenance.objects.create(
            support=panel,
            face=face_a,
            etat_apres=Support.ETAT_A_MAINTENIR,
        )
        panel.refresh_from_db()
        self.assertEqual(panel.etat, Support.ETAT_A_MAINTENIR)

        Maintenance.objects.create(
            support=panel,
            face=face_b,
            etat_apres=Support.ETAT_PANNE,
        )
        panel.refresh_from_db()
        self.assertEqual(panel.etat, Support.ETAT_A_MAINTENIR)

        Maintenance.objects.create(
            support=panel,
            face=face_a,
            etat_apres=Support.ETAT_PANNE,
        )
        panel.refresh_from_db()
        self.assertEqual(panel.etat, Support.ETAT_PANNE)

    def test_signal_state_reports_functional_face_needing_attention(self):
        panel = Support.objects.create(
            code='MAINT-PANEL-ACTIVE',
            nom='Panneau avec signal',
            type_support=Support.TYPE_PANNEAU,
            latitude=12.34,
            longitude=-1.52,
        )
        face_a = FacePanneau.objects.create(support=panel, label='A')
        FacePanneau.objects.create(support=panel, label='B')

        Maintenance.objects.create(
            support=panel,
            face=face_a,
            etat_apres=Support.ETAT_A_MAINTENIR,
        )

        panel.refresh_from_db()
        self.assertEqual(panel.etat, Support.ETAT_A_MAINTENIR)

    def test_signal_and_panne_form_one_period_until_bon_state(self):
        panel = Support.objects.create(
            code='MAINT-SIGNAL-PERIOD',
            nom='Panneau avec signal puis panne',
            type_support=Support.TYPE_PANNEAU,
            latitude=12.34,
            longitude=-1.52,
        )
        face = FacePanneau.objects.create(support=panel, label='A')
        signal_at = datetime.datetime(2025, 1, 1, 12, tzinfo=datetime.timezone.utc)
        panne_at = datetime.datetime(2025, 1, 2, 12, tzinfo=datetime.timezone.utc)
        bon_at = datetime.datetime(2025, 1, 3, 12, tzinfo=datetime.timezone.utc)
        Maintenance.objects.create(
            support=panel,
            face=face,
            etat_apres=Support.ETAT_A_MAINTENIR,
            date_intervention=signal_at,
        )
        Maintenance.objects.create(
            support=panel,
            face=face,
            etat_apres=Support.ETAT_PANNE,
            date_intervention=panne_at,
        )
        Maintenance.objects.create(
            support=panel,
            face=face,
            etat_apres=Support.ETAT_BON,
            date_intervention=bon_at,
        )

        periods = panel.get_periodes_panne()

        self.assertEqual(len(periods), 1)
        self.assertEqual(periods[0]['debut'], signal_at)
        self.assertEqual(periods[0]['fin'], bon_at)
        self.assertEqual(periods[0]['etat_debut'], Support.ETAT_A_MAINTENIR)
        self.assertEqual(periods[0]['etat_incident'], Support.ETAT_PANNE)
        self.assertEqual(
            face.jours_disponibles_sur_periode(
                datetime.date(2025, 1, 1),
                datetime.date(2025, 1, 3),
            ),
            1,
        )

    def test_global_periods_page_includes_open_signal(self):
        user = get_user_model().objects.create_user(
            username='maintenance-periods-admin',
            password='test-password',
            role='admin',
        )
        self.client.force_login(user)
        screen = Support.objects.create(
            code='MAINT-GLOBAL-SIGNAL',
            nom='Écran signalé',
            type_support=Support.TYPE_ECRAN,
            latitude=12.34,
            longitude=-1.52,
        )
        signal = Maintenance.objects.create(
            support=screen,
            etat_apres=Support.ETAT_A_MAINTENIR,
            description='Signalement à vérifier',
        )

        list_url = reverse('maintenance_list')
        detail_url = reverse('maintenance_detail', args=[signal.pk])
        self.assertRedirects(self.client.get(reverse('periodes_panne_liste')), list_url)
        self.assertRedirects(
            self.client.get(reverse('periode_panne_detail', args=[signal.pk])),
            detail_url,
        )
        self.assertRedirects(
            self.client.get(reverse('support_periodes_panne', args=[screen.pk])),
            f'{list_url}?support={screen.pk}',
        )
        self.assertContains(self.client.get(list_url), detail_url)
        detail = self.client.get(detail_url)
        self.assertEqual(detail.context['parcours_maintenance']['debut'], signal)
        self.assertIsNone(detail.context['parcours_maintenance']['fin'])
        self.assertContains(detail, 'Parcours du dossier')

    def test_maintenance_list_includes_signals_and_failures_with_pagination(self):
        user = get_user_model().objects.create_user(
            username='maintenance-periods-pagination',
            password='test-password',
            role='admin',
        )
        self.client.force_login(user)

        for index in range(22):
            screen = Support.objects.create(
                code=f'PERIOD-SIGNAL-{index:02d}',
                nom='Écran avec signal à réparer',
                type_support=Support.TYPE_ECRAN,
                latitude=12.34,
                longitude=-1.52,
            )
            Maintenance.objects.create(
                support=screen,
                etat_apres=Support.ETAT_A_MAINTENIR,
            )

        panne_screens = []
        for index in range(2):
            screen = Support.objects.create(
                code=f'PERIOD-PANNE-{index:02d}',
                nom='Écran en panne',
                type_support=Support.TYPE_ECRAN,
                latitude=12.34,
                longitude=-1.52,
            )
            panne_screens.append(screen)
            Maintenance.objects.create(
                support=screen,
                etat_apres=Support.ETAT_PANNE,
            )

        response = self.client.get(reverse('maintenance_list'))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['kpi_operationnels'], 0)
        self.assertEqual(response.context['page_obj'].paginator.count, 24)
        self.assertCountEqual(
            [item.support for item in response.context['maintenances'] if item.etat_apres == Support.ETAT_PANNE],
            panne_screens,
        )
        self.assertContains(response, 'data-client-pagination')
        self.assertContains(response, 'data-client-page-item', count=24)

    def test_period_report_filters_overlapping_periods_and_exports_pdf_excel(self):
        user = get_user_model().objects.create_user(
            username='maintenance-period-report',
            password='test-password',
            role='admin',
        )
        self.client.force_login(user)
        window_start = datetime.datetime(2025, 4, 10, tzinfo=datetime.timezone.utc)
        window_end = datetime.datetime(2025, 4, 12, 23, 59, tzinfo=datetime.timezone.utc)

        periods = [
            ('REPORT-OVERLAP-BEFORE', Support.ETAT_PANNE,
             datetime.datetime(2025, 4, 9, tzinfo=datetime.timezone.utc),
             datetime.datetime(2025, 4, 11, tzinfo=datetime.timezone.utc)),
            ('REPORT-OVERLAP-AFTER', Support.ETAT_A_MAINTENIR,
             datetime.datetime(2025, 4, 12, tzinfo=datetime.timezone.utc),
             datetime.datetime(2025, 4, 13, tzinfo=datetime.timezone.utc)),
            ('REPORT-OUTSIDE', Support.ETAT_PANNE,
             datetime.datetime(2025, 4, 13, tzinfo=datetime.timezone.utc),
             datetime.datetime(2025, 4, 14, tzinfo=datetime.timezone.utc)),
        ]
        for code, incident_state, incident_at, repaired_at in periods:
            screen = Support.objects.create(
                code=code,
                nom='Écran pour rapport',
                type_support=Support.TYPE_ECRAN,
                latitude=12.34,
                longitude=-1.52,
            )
            Maintenance.objects.create(
                support=screen,
                etat_apres=incident_state,
                date_intervention=incident_at,
                description='Constat initial',
            )
            Maintenance.objects.create(
                support=screen,
                etat_apres=Support.ETAT_BON,
                date_intervention=repaired_at,
                description='Réparation effectuée',
            )

        filters = {
            'date_debut': window_start.date().isoformat(),
            'date_fin': window_end.date().isoformat(),
        }
        pdf_response = self.client.get(
            reverse('pannes_report_pdf'),
            filters,
        )
        self.assertEqual(pdf_response.status_code, 200)
        self.assertEqual(pdf_response['Content-Type'], 'application/pdf')
        self.assertTrue(pdf_response.content.startswith(b'%PDF'))

        excel_response = self.client.get(
            reverse('pannes_report_excel'),
            filters,
        )
        self.assertEqual(excel_response.status_code, 200)
        workbook = openpyxl.load_workbook(io.BytesIO(excel_response.content))
        self.assertEqual(workbook.active.max_row, 3)
        self.assertEqual(
            {workbook.active.cell(row=row, column=1).value for row in (2, 3)},
            {'REPORT-OVERLAP-BEFORE', 'REPORT-OVERLAP-AFTER'},
        )

        preview_response = self.client.get(
            reverse('pannes_report_preview'),
            filters,
        )
        self.assertEqual(preview_response.status_code, 200)
        self.assertEqual(preview_response.context['nb_total'], 2)
        self.assertContains(preview_response, 'Télécharger PDF')
        self.assertContains(preview_response, 'Excel')

    def test_legacy_maintenance_values_are_migrated_to_signal(self):
        panel = Support.objects.create(
            code='MAINT-LEGACY',
            nom='Panneau état historique',
            type_support=Support.TYPE_PANNEAU,
            latitude=12.34,
            longitude=-1.52,
        )
        face = FacePanneau.objects.create(support=panel, label='A')
        maintenance = Maintenance.objects.create(
            support=panel,
            face=face,
            etat_apres=Support.ETAT_BON,
        )
        Support.objects.filter(pk=panel.pk).update(etat='maintenance')
        FacePanneau.objects.filter(pk=face.pk).update(etat='maintenance')
        Maintenance.objects.filter(pk=maintenance.pk).update(
            etat_apres='maintenance',
        )

        migration = import_module(
            'inventory.migrations.0021_signal_support_state',
        )
        migration.migrate_maintenance_state_to_signal(apps, None)

        panel.refresh_from_db()
        face.refresh_from_db()
        maintenance.refresh_from_db()
        self.assertEqual(panel.etat, Support.ETAT_A_MAINTENIR)
        self.assertEqual(face.etat, Support.ETAT_A_MAINTENIR)
        self.assertEqual(maintenance.etat_apres, Support.ETAT_A_MAINTENIR)

    def test_preventive_state_remains_selectable_for_campaigns(self):
        screen = Support.objects.create(
            code='MAINT-BOOKABLE',
            nom='Écran réservable',
            type_support=Support.TYPE_ECRAN,
            etat=Support.ETAT_A_MAINTENIR,
            latitude=12.34,
            longitude=-1.52,
        )

        form = LigneCampagneForm(data={'type_support': Support.TYPE_ECRAN})

        self.assertIn(screen, form.fields['support'].queryset)


class SupportFormCategoryFilterTests(TestCase):
    def setUp(self):
        self.geant_format = FormatSupport.objects.create(
            code='FORM-GEANT',
            dimensions='8m × 6m',
            superficie=48,
            categorie='Géant',
        )
        self.sucette_format = FormatSupport.objects.create(
            code='FORM-SUCETTE',
            dimensions='1m × 2m',
            superficie=2,
            categorie='Sucette',
        )
        self.screen_format = FormatSupport.objects.create(
            code='FORM-ECRAN',
            dimensions='6 × 4',
            categorie='Ecran',
        )
        self.market_format = FormatSupport.objects.create(
            code='FORM-MARCHE',
            dimensions='Marché',
            categorie='Marché',
        )

    def test_form_lists_categories_and_groups_formats_by_category(self):
        form = SupportForm()
        choices = form.fields['format'].choices

        self.assertIn(('Géant', [('FORM-GEANT', '8m × 6m (48m²)')]), choices)
        self.assertIn(('Sucette', [('FORM-SUCETTE', '1m × 2m (2m²)')]), choices)
        self.assertIn(('Géant', 'Géant'), form.fields['categorie_format'].choices)
        self.assertIn(('Sucette', 'Sucette'), form.fields['categorie_format'].choices)
        self.assertIn(('Marché', 'Marché'), form.fields['categorie_format'].choices)
        self.assertNotIn(('Ecran', 'Ecran'), form.fields['categorie_format'].choices)
        self.assertNotIn(
            ('Ecran', [('FORM-ECRAN', '6 × 4')]),
            choices,
        )

    def test_selected_category_must_match_selected_format(self):
        form = SupportForm(data={
            'categorie_format': 'Géant',
            'format': self.sucette_format.code,
            'type_support': Support.TYPE_PANNEAU,
            'nb_faces': 2,
        })

        self.assertIn('format', form.errors)
        self.assertIn('ne correspond pas à la catégorie', form.errors['format'][0])


class SupportArchiveVisibilityTests(TestCase):
    def setUp(self):
        staff = get_user_model().objects.create_user(
            username='support-archive-staff',
            password='test-password',
            role='staff',
        )
        self.client.force_login(staff)
        archive_format = FormatSupport.objects.create(
            code='SUPPORT-ARCHIVE-FORMAT',
            dimensions='4m x 3m',
            superficie=12,
            categorie='Standard',
        )
        self.active_support = Support.objects.create(
            code='SUPPORT-ACTIVE-TEST',
            nom='Support actif de test',
            type_support=Support.TYPE_PANNEAU,
            format=archive_format.code,
            latitude=12.35,
            longitude=-1.53,
            ville='Ville active',
        )
        FacePanneau.objects.create(
            support=self.active_support,
            label=FacePanneau.LABEL_A,
        )
        self.support = Support.objects.create(
            code='SUPPORT-ARCHIVE-TEST',
            nom='Support archivé de test',
            type_support=Support.TYPE_ECRAN,
            latitude=12.34,
            longitude=-1.52,
            ville='Ville archive',
            actif=False,
        )

    def test_archived_support_stays_in_inventory_list_but_not_map_or_stats(self):
        response = self.client.get(reverse('support_list'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.support.code)
        self.assertContains(response, 'Archivé')
        self.assertContains(response, 'value="archiver"')
        self.assertContains(response, 'value="reactiver"')

        geojson = self.client.get(reverse('api_geojson'))
        self.assertEqual(geojson.status_code, 200)
        feature_ids = {
            feature['properties']['id']
            for feature in geojson.json()['features']
        }
        self.assertIn(self.active_support.pk, feature_ids)
        self.assertNotIn(self.support.pk, feature_ids)

        view = CarteView()
        view.request = RequestFactory().get('/inventory/carte/')
        view.args = ()
        view.kwargs = {}
        self.assertEqual(view.get_context_data()['stats']['total'], 1)

    def test_existing_support_form_can_archive_and_restore_but_creation_cannot(self):
        form = SupportForm(instance=self.support)
        self.assertIn('actif', form.fields)
        self.assertNotIn('actif', SupportForm().fields)

        form = SupportForm(
            data={
                'code': self.support.code,
                'nom': self.support.nom,
                'latitude': '12.34',
                'longitude': '-1.52',
                'ville': self.support.ville,
                'etat': self.support.etat,
            },
            instance=self.support,
        )

        self.assertTrue(form.is_valid(), form.errors)
        self.assertFalse(form.cleaned_data['actif'])
        form.save()
        self.support.refresh_from_db()
        self.assertFalse(self.support.actif)

        form = SupportForm(
            data={
                'code': self.support.code,
                'nom': self.support.nom,
                'latitude': '12.34',
                'longitude': '-1.52',
                'ville': self.support.ville,
                'etat': self.support.etat,
                'actif': 'on',
            },
            instance=self.support,
        )
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        self.support.refresh_from_db()
        self.assertTrue(self.support.actif)

    def test_archived_support_is_not_offered_for_new_campaigns(self):
        form = LigneCampagneForm(data={'type_support': Support.TYPE_ECRAN})

        self.assertNotIn(self.support, form.fields['support'].queryset)

    def test_bulk_archive_and_restore_keep_support_in_inventory(self):
        response = self.client.post(
            reverse('support_bulk_action'),
            {
                'action': 'archiver',
                'selected_ids': [self.active_support.pk],
            },
        )

        self.assertRedirects(response, reverse('support_list'))
        self.active_support.refresh_from_db()
        self.assertFalse(self.active_support.actif)
        self.assertContains(self.client.get(reverse('support_list')), self.active_support.code)

        response = self.client.post(
            reverse('support_bulk_action'),
            {
                'action': 'reactiver',
                'selected_ids': [self.active_support.pk],
            },
        )

        self.assertRedirects(response, reverse('support_list'))
        self.active_support.refresh_from_db()
        self.assertTrue(self.active_support.actif)


class SupportMarketPlacementDefaultsTests(TestCase):
    def setUp(self):
        self.market = Marche.objects.create(nom='Marché sans emplacement')
        self.market_format = FormatSupport.objects.create(
            code='MARKET-PANEL-FORMAT',
            dimensions='Emplacement marché',
            superficie=1,
            categorie='Marché',
        )
        staff = get_user_model().objects.create_user(
            username='market-panel-create-staff',
            password='test-password',
            role='staff',
        )
        self.client.force_login(staff)

    def test_new_support_form_exposes_market_and_editable_market_face_default(self):
        response = self.client.get(reverse('support_create'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="id_marche_select" name="marche"')
        self.assertContains(response, "nbFacesInput.value = '1'")
        self.assertContains(response, 'marketFaceDefaultApplied = true;')
        self.assertContains(response, 'updateFaces();')
        self.assertContains(response, 'premierEmplacementLibre')
        self.assertContains(response, 'supportSubmitButton.disabled = blocked;')
        self.assertContains(response, 'Ce marché n’a aucun emplacement libre.')

    def test_cannot_create_panel_in_market_without_free_location(self):
        response = self.client.post(reverse('support_create'), {
            'type_choice': Support.TYPE_PANNEAU,
            'type_support': Support.TYPE_PANNEAU,
            'code': 'MARKET-PANEL-NO-SLOT',
            'nom': 'Panneau marché sans emplacement',
            'format': self.market_format.code,
            'categorie_format': 'Marché',
            'nb_faces': 1,
            'latitude': '12.3400000',
            'longitude': '-1.5200000',
            'ville': 'Ouagadougou',
            'etat': Support.ETAT_BON,
            'marche': str(self.market.pk),
            'emplacement': '',
        })

        self.assertEqual(response.status_code, 200)
        self.assertIn(
            "Ce marché n'a plus d'emplacement libre",
            response.context['form'].non_field_errors()[0],
        )
        self.assertFalse(
            Support.objects.filter(code='MARKET-PANEL-NO-SLOT').exists()
        )

    def test_market_emplacements_include_availability_in_code_order(self):
        market = Marche.objects.create(nom='Marché des emplacements')
        occupied = Emplacement.objects.create(marche=market, code='A-01')
        first_free = Emplacement.objects.create(marche=market, code='A-02')
        Emplacement.objects.create(marche=market, code='A-03')
        Support.objects.create(
            code='MARKET-OCCUPIED',
            nom='Support déjà installé',
            type_support=Support.TYPE_PANNEAU,
            emplacement=occupied,
            latitude=12.34,
            longitude=-1.52,
        )
        response = self.client.get(
            reverse('api_emplacements_marche', args=[market.pk])
        )

        self.assertEqual(response.status_code, 200)
        emplacements = response.json()['emplacements']
        self.assertEqual(
            [emplacement['code'] for emplacement in emplacements],
            ['A-01', 'A-02', 'A-03'],
        )
        self.assertFalse(emplacements[0]['libre'])
        self.assertEqual(
            next(emplacement['id'] for emplacement in emplacements if emplacement['libre']),
            first_free.pk,
        )

    def test_market_panel_is_included_in_supports_geojson(self):
        market = Marche.objects.create(
            nom='Marché visible sur la carte',
            latitude=12.345,
            longitude=-1.523,
        )
        emplacement = Emplacement.objects.create(marche=market, code='B-01')
        support = Support.objects.create(
            code='MARKET-PANEL-GEOJSON',
            nom='Panneau du marché',
            type_support=Support.TYPE_PANNEAU,
            format=self.market_format.code,
            emplacement=emplacement,
            latitude=12.345,
            longitude=-1.523,
        )
        second_emplacement = Emplacement.objects.create(marche=market, code='B-02')
        second_support = Support.objects.create(
            code='MARKET-PANEL-GEOJSON-2',
            nom='Deuxième panneau du marché',
            type_support=Support.TYPE_PANNEAU,
            format=self.market_format.code,
            emplacement=second_emplacement,
            latitude=0,
            longitude=0,
        )

        response = self.client.get(reverse('api_geojson'))

        self.assertEqual(response.status_code, 200)
        features = {
            feature['properties']['id']: feature
            for feature in response.json()['features']
        }
        feature = features[support.pk]
        second_feature = features[second_support.pk]
        self.assertEqual(feature['geometry']['coordinates'], [-1.523, 12.345])
        self.assertEqual(feature['properties']['marche'], market.nom)
        self.assertEqual(feature['properties']['marche_id'], market.pk)
        self.assertEqual(feature['properties']['emplacement_code'], emplacement.code)
        self.assertEqual(second_feature['geometry']['coordinates'], [-1.523, 12.345])
        self.assertEqual(second_feature['properties']['marche_id'], market.pk)

    def test_market_panel_can_be_excluded_from_supports_geojson(self):
        market = Marche.objects.create(
            nom='Marché exclu de la carte',
            latitude=12.345,
            longitude=-1.523,
        )
        emplacement = Emplacement.objects.create(marche=market, code='C-01')
        market_support = Support.objects.create(
            code='MARKET-PANEL-HIDDEN',
            nom='Panneau de marché masqué',
            type_support=Support.TYPE_PANNEAU,
            format=self.market_format.code,
            emplacement=emplacement,
            latitude=12.345,
            longitude=-1.523,
        )
        regular_support = Support.objects.create(
            code='REGULAR-PANEL-VISIBLE',
            nom='Panneau standard',
            type_support=Support.TYPE_PANNEAU,
            format=self.market_format.code,
            latitude=12.35,
            longitude=-1.52,
        )

        response = self.client.get(
            reverse('api_geojson'),
            {'sans_marche': '1'},
        )

        self.assertEqual(response.status_code, 200)
        feature_ids = {
            feature['properties']['id']
            for feature in response.json()['features']
        }
        self.assertNotIn(market_support.pk, feature_ids)
        self.assertIn(regular_support.pk, feature_ids)


class FormatSupportDetailViewTests(TestCase):
    def test_detail_shows_format_details_and_matching_supports(self):
        format_support = FormatSupport.objects.create(
            code='DETAIL-4X3',
            dimensions='4m × 3m',
            superficie=12,
            categorie='Standard',
        )
        support = Support.objects.create(
            code='DETAIL-SUPPORT',
            nom='Panneau du format',
            type_support=Support.TYPE_PANNEAU,
            format=format_support.code,
            latitude=12.34,
            longitude=-1.52,
            ville='Ouagadougou',
            quartier='Centre',
        )

        request = RequestFactory().get(reverse(
            'format_support_detail', args=[format_support.pk]
        ))
        request.user = AnonymousUser()
        view = FormatSupportDetailView()
        view.setup(request, pk=format_support.pk)
        view.object = format_support
        context = view.get_context_data(object=format_support)
        rendered = render_to_string(view.template_name, context, request=request)

        self.assertEqual(context['support_count'], 1)
        self.assertEqual(list(context['supports']), [support])
        self.assertIn('4m × 3m', rendered)
        self.assertIn('Panneau du format', rendered)

    def test_detail_hides_empty_category(self):
        format_support = FormatSupport.objects.create(
            code='DETAIL-NO-CATEGORY',
            dimensions='4m × 3m',
            categorie='',
        )
        request = RequestFactory().get(reverse(
            'format_support_detail', args=[format_support.pk]
        ))
        request.user = AnonymousUser()
        view = FormatSupportDetailView()
        view.setup(request, pk=format_support.pk)
        view.object = format_support
        context = view.get_context_data(object=format_support)
        rendered = render_to_string(view.template_name, context, request=request)

        self.assertNotIn('Sans catégorie', rendered)
        self.assertNotIn('bi-tag-fill', rendered)
        self.assertNotIn('>Catégorie</dt>', rendered)

    def test_format_used_by_panel_cannot_be_deleted(self):
        format_support = FormatSupport.objects.create(
            code='DELETE-PROTECTED',
            dimensions='4m × 3m',
            superficie=12,
            categorie='Standard',
        )
        Support.objects.create(
            code='DELETE-PROTECTED-PANEL',
            nom='Panneau utilisant le format',
            type_support=Support.TYPE_PANNEAU,
            format=format_support.code,
            latitude=12.34,
            longitude=-1.52,
        )
        user = get_user_model().objects.create_user(
            username='format-delete-test',
            password='test-password',
            role='staff',
        )
        self.client.force_login(user)

        response = self.client.post(reverse('format_delete', args=[format_support.pk]))

        self.assertRedirects(
            response,
            reverse('format_support_detail', args=[format_support.pk]),
        )
        self.assertTrue(FormatSupport.objects.filter(pk=format_support.pk).exists())
        self.assertIn(
            'au moins un panneau l’utilise',
            str(list(get_messages(response.wsgi_request))),
        )

    def test_unused_format_can_still_be_deleted(self):
        format_support = FormatSupport.objects.create(
            code='DELETE-UNUSED',
            dimensions='4m × 3m',
            superficie=12,
            categorie='Standard',
        )
        user = get_user_model().objects.create_user(
            username='format-delete-unused-test',
            password='test-password',
            role='staff',
        )
        self.client.force_login(user)

        response = self.client.post(reverse('format_delete', args=[format_support.pk]))

        self.assertRedirects(response, reverse('format_list'))
        self.assertFalse(FormatSupport.objects.filter(pk=format_support.pk).exists())

    def test_detail_supports_use_client_side_pagination(self):
        format_support = FormatSupport.objects.create(
            code='DETAIL-PAGED',
            dimensions='4m × 3m',
            categorie='Standard',
        )
        for number in range(21):
            Support.objects.create(
                code=f'DETAIL-PAGED-{number:02d}',
                nom=f'Panneau {number:02d}',
                type_support=Support.TYPE_PANNEAU,
                format=format_support.code,
                latitude=12.34,
                longitude=-1.52,
                ville='Ouagadougou',
            )

        request = RequestFactory().get(
            reverse('format_support_detail', args=[format_support.pk]),
            {'page': '2'},
        )
        request.user = AnonymousUser()
        view = FormatSupportDetailView()
        view.setup(request, pk=format_support.pk)
        view.object = format_support
        context = view.get_context_data(object=format_support)
        rendered = render_to_string(view.template_name, context, request=request)

        self.assertEqual(context['paginator'].count, 21)
        self.assertEqual(context['page_obj'].number, 1)
        self.assertEqual(len(context['supports']), 21)
        self.assertIn('data-client-pagination', rendered)
        self.assertIn('data-client-page-item', rendered)
        self.assertIn('data-client-pagination-controls', rendered)

    def test_format_list_uses_client_side_pagination_and_reports_total_count(self):
        for number in range(21):
            FormatSupport.objects.create(
                code=f'LIST-PAGED-{number:02d}',
                dimensions='4m × 3m',
                categorie='Standard',
            )

        request = RequestFactory().get(reverse('format_list'), {'page': '2'})
        request.user = AnonymousUser()
        view = FormatSupportListView()
        view.setup(request)
        object_list = view.get_queryset()
        context = view.get_context_data(object_list=object_list)
        rendered = render_to_string(view.template_name, context, request=request)

        self.assertEqual(context['paginator'].count, 21)
        self.assertEqual(context['page_obj'].number, 1)
        self.assertEqual(len(context['formats']), 21)
        self.assertIn('21 format', rendered)
        self.assertIn('data-client-pagination-controls', rendered)

    def test_format_list_is_sorted_by_category_then_measure_and_code(self):
        formats = [
            ('SORT-LARGE', '8m × 6m', 48, 'Géant'),
            ('SORT-SMALL', '1m × 2m', 2, 'Sucette'),
            ('SORT-MIDDLE', '4m × 3m', 12, 'Standard'),
            ('SORT-DERIVED', '9m × 5m', None, 'Géant'),
            ('SORT-UNKNOWN', 'Personnalisé', None, 'Marché'),
        ]
        for code, dimensions, superficie, categorie in formats:
            FormatSupport.objects.create(
                code=code,
                dimensions=dimensions,
                superficie=superficie,
                categorie=categorie,
            )

        view = FormatSupportListView()
        view.setup(RequestFactory().get(
            reverse('format_list'),
            {'sort': 'code', 'dir': 'desc'},
        ))

        self.assertEqual(
            [format_support.code for format_support in view.get_queryset()],
            [
                'SORT-DERIVED',
                'SORT-LARGE',
                'SORT-UNKNOWN',
                'SORT-MIDDLE',
                'SORT-SMALL',
            ],
        )

    def test_format_list_defaults_to_category_then_superficie_order(self):
        expected = [
            ('ORDER-GEANT-SMALL', 2, 'Géant'),
            ('ORDER-GEANT-LARGE', 48, 'Géant'),
            ('ORDER-STANDARD', 12, 'Standard'),
            ('ORDER-SUCETTE', 1, 'Sucette'),
        ]
        for code, superficie, categorie in expected:
            FormatSupport.objects.create(
                code=code,
                dimensions=f'{superficie}m²',
                superficie=superficie,
                categorie=categorie,
            )

        view = FormatSupportListView()
        view.setup(RequestFactory().get(reverse('format_list')))

        ordered_formats = [
            item for item in view.get_queryset()
            if item.code.startswith('ORDER-')
        ]
        self.assertEqual(
            [(item.code, item.superficie) for item in ordered_formats],
            [(code, superficie) for code, superficie, _ in expected],
        )


class SupportDeletionApprovalTests(TestCase):
    def setUp(self):
        self.support = Support.objects.create(
            code='DELETE-APPROVAL',
            nom='Support à supprimer',
            type_support=Support.TYPE_ECRAN,
            latitude=12.34,
            longitude=-1.52,
        )
        self.requester = get_user_model().objects.create_user(
            username='deletion-requester',
            password='test-password',
            role='staff',
        )
        self.reviewer = get_user_model().objects.create_user(
            username='deletion-reviewer',
            password='test-password',
            role='staff',
        )
        self.admin = get_user_model().objects.create_user(
            username='deletion-admin',
            password='test-password',
            role='admin',
        )
        self.url = reverse('support_delete', args=[self.support.uuid])

    def test_second_staff_user_must_approve_and_cannot_be_requester(self):
        self.client.force_login(self.requester)

        confirmation_response = self.client.get(self.url)
        self.assertContains(confirmation_response, 'un autre compte utilisateur')

        first_response = self.client.post(self.url)

        self.assertRedirects(
            first_response,
            reverse('support_detail', args=[self.support.uuid]),
        )
        deletion_request = SupportDeletionRequest.objects.get(support=self.support)
        self.assertEqual(deletion_request.requested_by, self.requester)
        cache.clear()
        reviewer_request = RequestFactory().get('/')
        reviewer_request.user = self.reviewer
        reviewer_alerts = alerts_data(reviewer_request)['alertes']
        self.assertTrue(any(self.support.code in alert['msg'] for alert in reviewer_alerts))
        requester_request = RequestFactory().get('/')
        requester_request.user = self.requester
        requester_alerts = alerts_data(requester_request)['alertes']
        self.assertFalse(any(self.support.code in alert['msg'] for alert in requester_alerts))

        self.client.post(self.url)
        self.assertTrue(Support.objects.filter(pk=self.support.pk).exists())
        self.assertEqual(
            SupportDeletionRequest.objects.get(pk=deletion_request.pk).status,
            SupportDeletionRequest.STATUS_PENDING,
        )

        self.client.force_login(self.reviewer)
        queue_response = self.client.get(reverse('support_deletion_requests'))
        self.assertContains(queue_response, self.support.code)
        support_list_response = self.client.get(reverse('support_list'))
        self.assertContains(support_list_response, '1 demande à approuver')
        self.assertContains(support_list_response, 'Suppression en attente')
        approval_response = self.client.post(self.url)

        self.assertRedirects(approval_response, reverse('support_list'))
        self.assertFalse(Support.objects.filter(pk=self.support.pk).exists())
        deletion_request.refresh_from_db()
        self.assertIsNone(deletion_request.support)
        self.assertEqual(deletion_request.status, SupportDeletionRequest.STATUS_APPROVED)
        self.assertEqual(deletion_request.approved_by, self.reviewer)

    def test_admin_can_delete_support_without_second_approval(self):
        self.client.force_login(self.admin)

        response = self.client.post(self.url)

        self.assertRedirects(response, reverse('support_list'))
        self.assertFalse(Support.objects.filter(pk=self.support.pk).exists())
        self.assertFalse(SupportDeletionRequest.objects.filter(support_code=self.support.code).exists())

    def test_panel_also_requires_two_distinct_staff_users(self):
        panel = Support.objects.create(
            code='DELETE-PANEL-APPROVAL',
            nom='Panneau à supprimer',
            type_support=Support.TYPE_PANNEAU,
            format='4x3',
            latitude=12.34,
            longitude=-1.52,
        )
        panel_url = reverse('support_delete', args=[panel.uuid])
        self.client.force_login(self.requester)
        self.client.post(panel_url)
        self.client.force_login(self.reviewer)

        response = self.client.post(panel_url)

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('support_list'))
        self.assertFalse(Support.objects.filter(pk=panel.pk).exists())

    def test_support_linked_to_campaign_cannot_be_deleted_even_by_admin(self):
        client = Client.objects.create(
            nom='Client suppression',
            telephone='00000000',
            email='delete-campaign@example.com',
        )
        campaign = Campagne.objects.create(
            client=client,
            nom='Campagne liée',
            date_debut=datetime.date.today(),
            date_fin=datetime.date.today() + datetime.timedelta(days=1),
        )
        LigneCampagne.objects.create(campagne=campaign, support=self.support)
        self.client.force_login(self.admin)

        response = self.client.post(self.url)

        self.assertRedirects(
            response,
            reverse('support_detail', args=[self.support.uuid]),
        )
        self.assertTrue(Support.objects.filter(pk=self.support.pk).exists())
        self.assertFalse(SupportDeletionRequest.objects.filter(support=self.support).exists())

    def test_admin_can_delete_directly_and_cancels_pending_request(self):
        self.client.force_login(self.requester)
        self.client.post(self.url)
        self.client.force_login(self.admin)

        response = self.client.post(self.url)

        self.assertRedirects(response, reverse('support_list'))
        self.assertFalse(Support.objects.filter(pk=self.support.pk).exists())
        deletion_request = SupportDeletionRequest.objects.get(support_code=self.support.code)
        self.assertEqual(deletion_request.status, SupportDeletionRequest.STATUS_CANCELLED)


class SupportListCategoryFilterTests(TestCase):
    def setUp(self):
        self.geant_format = FormatSupport.objects.create(
            code='FILTER-GEANT',
            dimensions='8m × 6m',
            categorie='Géant',
        )
        self.sucette_format = FormatSupport.objects.create(
            code='FILTER-SUCETTE',
            dimensions='1m × 2m',
            categorie='Sucette',
        )
        self.screen_format = FormatSupport.objects.create(
            code='FILTER-ECRAN',
            dimensions='6 × 4',
            categorie='Ecran',
        )
        self.geant = Support.objects.create(
            code='FILTER-PANEL-GEANT',
            nom='Panneau géant',
            type_support=Support.TYPE_PANNEAU,
            format=self.geant_format.code,
            latitude=12.34,
            longitude=-1.52,
        )
        self.sucette = Support.objects.create(
            code='FILTER-PANEL-SUCETTE',
            nom='Panneau sucette',
            type_support=Support.TYPE_PANNEAU,
            format=self.sucette_format.code,
            latitude=12.34,
            longitude=-1.52,
            ville='Bobo-Dioulasso',
        )
        self.screen = Support.objects.create(
            code='FILTER-SCREEN',
            nom='Écran numérique',
            type_support=Support.TYPE_ECRAN,
            latitude=12.34,
            longitude=-1.52,
        )
        EcranNumerique.objects.create(
            support=self.screen,
            cellule=self.screen_format.code,
        )

    def get_view(self, query):
        request = RequestFactory().get(reverse('support_list'), query)
        view = SupportListView()
        view.setup(request)
        return view

    def test_category_filter_returns_supports_of_selected_category(self):
        view = self.get_view({'categorie': 'Géant'})

        self.assertEqual(list(view.get_queryset()), [self.geant])

    def test_12m2_menu_category_matches_standard_formats(self):
        standard_format = FormatSupport.objects.create(
            code='FILTER-STANDARD',
            dimensions='4m × 3m',
            superficie=12,
            categorie='Standard',
        )
        standard = Support.objects.create(
            code='FILTER-PANEL-STANDARD',
            nom='Panneau standard',
            type_support=Support.TYPE_PANNEAU,
            format=standard_format.code,
            latitude=12.34,
            longitude=-1.52,
        )

        for categorie in ('12m2', '12m²'):
            with self.subTest(categorie=categorie):
                view = self.get_view({'categorie': categorie})
                self.assertEqual(list(view.get_queryset()), [standard])

    def test_screen_category_filters_by_screen_cell_format(self):
        legacy_screen = Support.objects.create(
            code='FILTER-SCREEN-LEGACY',
            nom='Écran sans fiche technique',
            type_support=Support.TYPE_ECRAN,
            latitude=12.34,
            longitude=-1.52,
        )
        view = self.get_view({'categorie': 'Ecran'})

        self.assertEqual(set(view.get_queryset()), {self.screen, legacy_screen})

    def test_unknown_screen_cell_format_remains_filterable(self):
        screen = Support.objects.create(
            code='FILTER-SCREEN-UNKNOWN',
            nom='Écran format non catalogué',
            type_support=Support.TYPE_ECRAN,
            latitude=12.34,
            longitude=-1.52,
        )
        EcranNumerique.objects.create(support=screen, cellule='9x5')

        view = self.get_view({
            'categorie': 'Ecran',
            'type_panneau': '9x5',
        })
        context = view.get_context_data(object_list=view.get_queryset())

        self.assertEqual(list(view.get_queryset()), [screen])
        self.assertIn(('9x5', '9x5'), context['type_panneau_choices'])

    def test_categories_and_formats_are_limited_to_selected_city(self):
        view = self.get_view({
            'ville': 'Bobo-Dioulasso',
            'categorie': 'Sucette',
        })
        context = view.get_context_data(object_list=view.get_queryset())

        self.assertEqual(context['category_choices'], ['Sucette'])
        self.assertEqual(
            context['type_panneau_choices'],
            [('FILTER-SUCETTE', '1m × 2m')],
        )
        self.assertEqual(list(view.get_queryset()), [self.sucette])

    def test_filter_options_only_include_values_with_matching_supports(self):
        view = self.get_view({'ville': 'Bobo-Dioulasso'})
        context = view.get_context_data(object_list=view.get_queryset())

        self.assertEqual(context['villes'], ['Bobo-Dioulasso', 'Ouagadougou'])
        self.assertEqual(context['category_choices'], ['Sucette'])
        self.assertEqual(
            context['type_panneau_choices'],
            [('FILTER-SUCETTE', '1m × 2m')],
        )
        self.assertEqual(context['etat_choices'], [(Support.ETAT_BON, 'Bon état')])
        self.assertEqual(
            context['occupation_choices'],
            {'libre': 'Libre', 'non_reserve': 'Non réservé'},
        )

    def test_format_and_occupation_do_not_restrict_cities_or_categories(self):
        view = self.get_view({
            'ville': 'Ouagadougou',
            'type_panneau': self.geant_format.code,
            'occupation': 'occupe',
        })
        context = view.get_context_data(object_list=view.get_queryset())

        self.assertEqual(context['villes'], ['Bobo-Dioulasso', 'Ouagadougou'])
        self.assertEqual(context['category_choices'], ['Ecran', 'Géant'])
        self.assertEqual(context['type_panneau_choices'], [])
        occupation = next(f for f in context['filtres_supports'] if f['nom'] == 'occupation')
        self.assertEqual(occupation['onglets'][0], ('', 'Toutes', 1))

    def test_occupation_filter_preserves_city_menu_scope(self):
        self.geant.ville = 'Koudougou'
        self.geant.save(update_fields=['ville'])
        scope = {
            'ville': 'Koudougou', 'categorie': 'Géant',
            'type_panneau': self.geant_format.code, 'desactif': 'ville',
        }
        view = self.get_view(scope)
        context = view.get_context_data(object_list=view.get_queryset())

        self.assertEqual(context['filtres_supports_masques'], scope)
        self.assertEqual([f['nom'] for f in context['filtres_supports']], ['occupation'])
        view = self.get_view({**context['filtres_supports_masques'], 'occupation': 'libre'})
        context = view.get_context_data(object_list=view.get_queryset())
        self.assertEqual(list(context['supports']), [self.geant])
        self.assertEqual([f['nom'] for f in context['filtres_supports']], ['occupation'])

    def test_category_choices_and_formats_are_exposed_to_filter(self):
        view = self.get_view({'categorie': 'Géant'})
        queryset = view.get_queryset()
        context = view.get_context_data(object_list=queryset)
        view.request.user = AnonymousUser()
        rendered = render_to_string(
            view.template_name,
            context,
            request=view.request,
        )

        self.assertIn('Géant', context['category_choices'])
        self.assertEqual(context['category_f'], 'Géant')
        self.assertEqual(
            context['type_panneau_choices'],
            [('FILTER-GEANT', '8m × 6m')],
        )
        self.assertIn('name="categorie"', rendered)
        self.assertRegex(
            rendered,
            r'type="radio" name="categorie" id="support-category-\d+" value="Géant" checked',
        )
        self.assertNotIn('<select id="support-category"', rendered)
        self.assertNotIn('id="support-filter-type_panneau-label"', rendered)
        self.assertNotIn('Tous les types', rendered)


class InventoryNavigationTests(TestCase):
    def test_menu_keeps_standard_and_giant_by_city_and_globalizes_sucette_screen(self):
        geant_format = FormatSupport.objects.create(
            code='MENU-GEANT',
            dimensions='8m × 6m',
            superficie=48,
            categorie='Géant',
        )
        standard_format = FormatSupport.objects.create(
            code='MENU-STANDARD',
            dimensions='4m × 3m',
            superficie=12,
            categorie='Standard',
        )
        sucette_format = FormatSupport.objects.create(
            code='MENU-SUCETTE',
            dimensions='1m × 2m',
            superficie=2,
            categorie='Sucette',
        )
        Support.objects.create(
            code='MENU-PANEL-GEANT',
            nom='Panneau géant',
            type_support=Support.TYPE_PANNEAU,
            format=geant_format.code,
            latitude=12.34,
            longitude=-1.52,
            ville='Ouagadougou',
        )
        Support.objects.create(
            code='MENU-PANEL-STANDARD',
            nom='Panneau standard',
            type_support=Support.TYPE_PANNEAU,
            format=standard_format.code,
            latitude=12.34,
            longitude=-1.52,
            ville='Ouagadougou',
        )
        Support.objects.create(
            code='MENU-PANEL-SUCETTE',
            nom='Panneau sucette',
            type_support=Support.TYPE_PANNEAU,
            format=sucette_format.code,
            latitude=12.34,
            longitude=-1.52,
            ville='Bobo-Dioulasso',
        )
        for number in range(3):
            Support.objects.create(
                code=f'MENU-PANEL-BOBO-{number}',
                nom=f'Panneau géant {number}',
                type_support=Support.TYPE_PANNEAU,
                format=geant_format.code,
                latitude=12.34,
                longitude=-1.52,
                ville='Bobo-Dioulasso',
            )
        screen_format = FormatSupport.objects.create(
            code='MENU-ECRAN',
            dimensions='6 × 4',
            categorie='Ecran',
        )
        smaller_screen_format = FormatSupport.objects.create(
            code='MENU-ECRAN-2',
            dimensions='2 × 1',
            superficie=2,
            categorie='Ecran',
        )
        screen = Support.objects.create(
            code='MENU-SCREEN',
            nom='Écran de Ouagadougou',
            type_support=Support.TYPE_ECRAN,
            latitude=12.34,
            longitude=-1.52,
            ville='Ouagadougou',
        )
        EcranNumerique.objects.create(support=screen, cellule=screen_format.code)
        smaller_screen = Support.objects.create(
            code='MENU-SCREEN-2',
            nom='Petit écran de Koudougou',
            type_support=Support.TYPE_ECRAN,
            latitude=12.34,
            longitude=-1.52,
            ville='Koudougou',
        )
        EcranNumerique.objects.create(
            support=smaller_screen,
            cellule=smaller_screen_format.code,
        )

        navigation = inventory_villes(RequestFactory().get('/'))
        self.assertEqual(
            [city['ville'] for city in navigation['inventory_categories']],
            ['Bobo-Dioulasso', 'Ouagadougou'],
        )
        self.assertEqual(
            [city['support_count'] for city in navigation['inventory_categories']],
            [3, 2],
        )
        ouagadougou = next(
            city for city in navigation['inventory_categories']
            if city['ville'] == 'Ouagadougou'
        )
        categories = {
            category['label']: category['formats']
            for category in ouagadougou['categories']
        }

        self.assertEqual(set(categories), {'12m²', 'Géant'})
        self.assertEqual(
            categories['12m²'],
            [{'code': 'MENU-STANDARD', 'label': '4m × 3m (12 m²)'}],
        )
        self.assertEqual(
            categories['Géant'],
            [{'code': 'MENU-GEANT', 'label': '8m × 6m (48 m²)'}],
        )
        global_categories = {
            category['label']: category['formats']
            for category in navigation['inventory_global_categories']
        }
        self.assertEqual(
            global_categories['Ecran'],
            [
                {'code': 'MENU-ECRAN-2', 'label': '2 × 1 (2 Cellules)'},
                {'code': 'MENU-ECRAN', 'label': '6 × 4'},
            ],
        )
        self.assertEqual(
            global_categories['Sucette'],
            [{'code': 'MENU-SUCETTE', 'label': '1m × 2m (2 m²)'}],
        )

        request = RequestFactory().get(
            reverse('support_list'),
            {'ville': 'Ouagadougou', 'categorie': 'Géant'},
        )
        request.user = get_user_model().objects.create_user(
            username='inventory-menu-test',
            password='test-password',
        )
        rendered_menu = render_to_string('base.html', {}, request=request)

        supports = reverse('support_list')
        self.assertIn(f'href="{supports}?type=ecran"', rendered_menu)
        self.assertIn(f'href="{supports}?categorie=Sucette"', rendered_menu)
        for ville in ('Bobo-Dioulasso', 'Koudougou', 'Ouagadougou'):
            self.assertIn(f'href="{supports}?ville={ville}"', rendered_menu)
        self.assertNotIn('type_panneau=MENU-', rendered_menu)
        self.assertIn(f'href="{reverse("format_list")}"', rendered_menu)



class EmplacementBulkCreateTests(TestCase):
    def setUp(self):
        self.marche = Marche.objects.create(nom='Grand Marché')
        self.user = get_user_model().objects.create_user(
            username='emplacement-bulk-staff',
            password='test-password',
            role='staff',
        )
        self.client.force_login(self.user)
        self.url = reverse('emplacement_create', args=[self.marche.pk])

    def test_market_update_accepts_fields_from_shared_support_form(self):
        url = reverse('marche_update', args=[self.marche.pk])
        self.assertContains(self.client.get(url), 'name="marche-nom"')

        response = self.client.post(url, {
            'type_choice': 'marche',
            'marche-nom': 'Marché central',
            'marche-ville': 'Ouagadougou',
            'marche-latitude': '12.34',
            'marche-longitude': '-1.52',
            'marche-rayon_metres': '100',
            'marche-actif': 'on',
        })

        self.assertRedirects(response, reverse('marche_detail', args=[self.marche.pk]))
        self.marche.refresh_from_db()
        self.assertEqual(self.marche.nom, 'Marché central')

    def test_creates_requested_count_using_market_sequence(self):
        Emplacement.objects.create(marche=self.marche, code='GM-04')

        response = self.client.post(self.url, {'nombre': 3, 'notes': 'Allée nord'})

        self.assertRedirects(response, reverse('marche_detail', args=[self.marche.pk]))
        created = list(self.marche.emplacements.order_by('code'))
        self.assertEqual(
            [emplacement.code for emplacement in created],
            ['GM-04', 'GM-05', 'GM-06', 'GM-07'],
        )
        self.assertEqual(
            {emplacement.notes for emplacement in created if emplacement.code != 'GM-04'},
            {'Allée nord'},
        )

    def test_market_name_generates_expected_code_prefix_and_preview(self):
        response = self.client.get(self.url)

        self.assertEqual(response.context['code_prefix'], 'GM')
        self.assertEqual(response.context['code_start'], 1)
        self.assertContains(response, 'data-prefix="GM"')
        self.assertContains(response, 'data-start="1"')

        other_market = Marche.objects.create(nom='Marché de 10')
        other_response = self.client.get(
            reverse('emplacement_create', args=[other_market.pk])
        )
        self.assertEqual(other_response.context['code_prefix'], 'M10')
        creation_response = self.client.post(
            reverse('emplacement_create', args=[other_market.pk]),
            {'nombre': 2},
        )
        self.assertRedirects(
            creation_response,
            reverse('marche_detail', args=[other_market.pk]),
        )
        self.assertEqual(
            list(other_market.emplacements.order_by('code').values_list('code', flat=True)),
            ['M10-01', 'M10-02'],
        )

    def test_next_code_endpoint_uses_market_prefix_and_sequence(self):
        Emplacement.objects.create(marche=self.marche, code='GM-08')

        response = self.client.get(
            reverse('emplacement_next_code', args=[self.marche.pk])
        )

        self.assertEqual(response.json(), {'code': 'GM-09'})

    def test_count_is_required_and_must_stay_within_bounds(self):
        for data in ({}, {'nombre': 0}, {'nombre': 501}, {'nombre': 'abc'}):
            with self.subTest(data=data):
                response = self.client.post(self.url, data)
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, 'nombre')
                self.assertEqual(self.marche.emplacements.count(), 0)

    def test_code_collision_returns_explicit_error_without_partial_creation(self):
        Emplacement.objects.create(marche=self.marche, code='GM-01')
        with patch('inventory.views.generer_prochain_code_emplacement', return_value='GM-01'):
            response = self.client.post(self.url, {'nombre': 2})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'codes suivants existent déjà')
        self.assertEqual(self.marche.emplacements.count(), 1)

    def test_non_staff_cannot_create_market_emplacements(self):
        client_user = get_user_model().objects.create_user(
            username='emplacement-bulk-technicien',
            password='test-password',
            role='technicien',
        )
        self.client.force_login(client_user)

        response = self.client.post(self.url, {'nombre': 1})

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('login'))
        self.assertEqual(self.marche.emplacements.count(), 0)


class EmplacementBulkActionTests(TestCase):
    def setUp(self):
        self.marche = Marche.objects.create(nom='Marché actions')
        self.other_marche = Marche.objects.create(nom='Autre marché')
        self.user = get_user_model().objects.create_user(
            username='emplacement-actions-staff',
            password='test-password',
            role='staff',
        )
        self.client.force_login(self.user)
        self.url = reverse('emplacement_bulk_action', args=[self.marche.pk])
        self.first = Emplacement.objects.create(
            marche=self.marche,
            code='MA-01',
            notes='Ancienne note',
        )
        self.second = Emplacement.objects.create(
            marche=self.marche,
            code='MA-02',
            notes='Autre note',
        )

    def test_bulk_edit_updates_notes_only_for_selected_market_emplacements(self):
        foreign = Emplacement.objects.create(
            marche=self.other_marche,
            code='AM-01',
            notes='Ne pas modifier',
        )

        response = self.client.post(self.url, {
            'action': 'edit_notes',
            'selected_ids': [self.first.pk, self.second.pk],
            'notes': 'Note commune',
        })

        self.assertRedirects(response, reverse('marche_detail', args=[self.marche.pk]))
        self.first.refresh_from_db()
        self.second.refresh_from_db()
        foreign.refresh_from_db()
        self.assertEqual(self.first.notes, 'Note commune')
        self.assertEqual(self.second.notes, 'Note commune')
        self.assertEqual(foreign.notes, 'Ne pas modifier')

    def test_market_detail_renders_select_all_and_per_row_checkboxes_inside_action_form(self):
        response = self.client.get(reverse('marche_detail', args=[self.marche.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="select-all-emplacements"')
        self.assertContains(response, f'value="{self.first.pk}"')
        self.assertContains(response, f'value="{self.second.pk}"')
        form_start = response.content.decode().index('id="emplacement-bulk-form"')
        checkbox = response.content.decode().index(
            f'value="{self.first.pk}"',
            form_start,
        )
        form_end = response.content.decode().index('</form>', form_start)
        self.assertLess(checkbox, form_end)

    def test_market_detail_paginates_emplacements_and_links_installed_panel(self):
        for number in range(3, 22):
            Emplacement.objects.create(
                marche=self.marche,
                code=f'MA-{number:02d}',
            )
        format_support = FormatSupport.objects.create(
            code='MARKET-DETAIL-FORMAT',
            dimensions='4m × 3m',
            superficie=12,
            categorie='Standard',
        )
        panel = Support.objects.create(
            code='MARKET-DETAIL-PANEL',
            nom='Panneau installé au marché',
            type_support=Support.TYPE_PANNEAU,
            format=format_support.code,
            latitude=12.34,
            longitude=-1.52,
            emplacement=self.first,
        )
        client = Client.objects.create(nom='Client campagnes marché')
        campaign = Campagne.objects.create(
            client=client,
            nom='Campagne emplacements marché',
            type_support='panneau',
            date_debut=timezone.localdate(),
            date_fin=timezone.localdate(),
        )
        emplacement_line = LigneCampagne.objects.create(
            campagne=campaign,
            emplacement=self.second,
        )
        support_line = LigneCampagne.objects.create(
            campagne=campaign,
            support=panel,
        )

        first_page = self.client.get(reverse('marche_detail', args=[self.marche.pk]))

        self.assertEqual(first_page.status_code, 200)
        self.assertEqual(first_page.context['paginator'].count, 21)
        self.assertEqual(len(first_page.context['emplacements_page']), 21)
        self.assertEqual(
            {line.pk for line in first_page.context['lignes_actives']},
            {emplacement_line.pk, support_line.pk},
        )
        self.assertContains(first_page, '<tr data-client-page-item>', count=21)
        self.assertContains(first_page, reverse('support_detail', args=[panel.uuid]))
        self.assertContains(first_page, 'title="Voir le panneau associé"')

        second_page = self.client.get(
            reverse('marche_detail', args=[self.marche.pk]),
            {'page': 2},
        )
        self.assertEqual(second_page.status_code, 200)
        self.assertEqual(second_page.context['page_obj'].number, 1)
        self.assertEqual(len(second_page.context['emplacements_page']), 21)

    def test_bulk_delete_is_admin_only(self):
        self.client.raise_request_exception = False
        response = self.client.post(self.url, {
            'action': 'delete',
            'selected_ids': [self.first.pk],
        })

        self.assertEqual(response.status_code, 403)
        self.assertTrue(Emplacement.objects.filter(pk=self.first.pk).exists())

    def test_admin_can_bulk_delete_selected_emplacements(self):
        admin = get_user_model().objects.create_user(
            username='emplacement-actions-admin',
            password='test-password',
            role='admin',
        )
        self.client.force_login(admin)

        response = self.client.post(self.url, {
            'action': 'delete',
            'selected_ids': [self.first.pk],
        })

        self.assertRedirects(response, reverse('marche_detail', args=[self.marche.pk]))
        self.assertFalse(Emplacement.objects.filter(pk=self.first.pk).exists())
        self.assertTrue(Emplacement.objects.filter(pk=self.second.pk).exists())

    def test_bulk_delete_skips_emplacements_with_installed_support(self):
        admin = get_user_model().objects.create_user(
            username='emplacement-actions-admin-installed',
            password='test-password',
            role='admin',
        )
        self.client.force_login(admin)
        support = Support.objects.create(
            code='BULK-INSTALLED',
            nom='Panneau installé',
            type_support=Support.TYPE_PANNEAU,
            latitude=12.34,
            longitude=-1.52,
            ville='Ouagadougou',
            emplacement=self.first,
        )

        response = self.client.post(self.url, {
            'action': 'delete',
            'selected_ids': [self.first.pk, self.second.pk],
        }, follow=True)

        self.assertRedirects(response, reverse('marche_detail', args=[self.marche.pk]))
        self.assertTrue(Emplacement.objects.filter(pk=self.first.pk).exists())
        self.assertTrue(Support.objects.filter(pk=support.pk).exists())
        self.assertFalse(Emplacement.objects.filter(pk=self.second.pk).exists())
        self.assertContains(response, 'panneau installé')

    @patch('reports.views._build_context_emplacement_detail', return_value={})
    @patch('reports.views.HTML')
    def test_bulk_download_returns_zip_with_one_report_per_selected_item(
        self,
        html_mock,
        context_mock,
    ):
        html_mock.return_value.write_pdf.return_value = b'%PDF-test'

        response = self.client.post(self.url, {
            'action': 'download',
            'selected_ids': [self.first.pk, self.second.pk],
        })

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/zip')
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            self.assertEqual(
                archive.namelist(),
                [
                    f'rapport_emplacement_ma-01_{self.first.pk}.pdf',
                    f'rapport_emplacement_ma-02_{self.second.pk}.pdf',
                ],
            )
            self.assertEqual(archive.read(archive.namelist()[0]), b'%PDF-test')
        self.assertEqual(context_mock.call_count, 2)


class MaintenanceBulkDeleteTests(TestCase):
    def setUp(self):
        self.supports = []
        self.maintenances = []
        for index in range(3):
            support = Support.objects.create(
                code=f'MAINT-DELETE-{index}',
                nom='Support à supprimer',
                type_support=Support.TYPE_ECRAN,
                latitude=12.34 + index / 100,
                longitude=-1.52,
            )
            self.supports.append(support)
            self.maintenances.append(Maintenance.objects.create(
                support=support,
                etat_apres=Support.ETAT_PANNE,
            ))
        self.url = reverse('maintenance_bulk_delete')

    def test_admin_can_delete_one_or_multiple_maintenance_reports(self):
        admin = get_user_model().objects.create_user(
            username='maintenance-delete-admin',
            password='test-password',
            role='admin',
        )
        self.client.force_login(admin)

        list_response = self.client.get(reverse('maintenance_list'))
        self.assertEqual(list_response.status_code, 200)
        self.assertContains(list_response, 'maintenance-select-all')
        self.assertContains(list_response, 'name="selected_ids"', count=3)

        response = self.client.post(self.url, {
            'selected_ids': [self.maintenances[0].pk, self.maintenances[1].pk],
        })

        self.assertRedirects(response, reverse('maintenance_list'))
        self.assertFalse(Maintenance.objects.filter(
            pk__in=[self.maintenances[0].pk, self.maintenances[1].pk],
        ).exists())
        self.assertTrue(Maintenance.objects.filter(pk=self.maintenances[2].pk).exists())
        self.assertEqual(
            AuditLog.objects.filter(
                action=AuditLog.ACTION_DELETE,
                object_id__in=[str(self.maintenances[0].pk), str(self.maintenances[1].pk)],
            ).count(),
            2,
        )

        response = self.client.post(self.url, {
            'selected_ids': [self.maintenances[2].pk],
        })

        self.assertRedirects(response, reverse('maintenance_list'))
        self.assertFalse(Maintenance.objects.filter(pk=self.maintenances[2].pk).exists())

    def test_non_admin_cannot_delete_maintenance_reports(self):
        staff_user = get_user_model().objects.create_user(
            username='maintenance-delete-staff',
            password='test-password',
            role='staff',
        )
        self.client.force_login(staff_user)
        self.client.raise_request_exception = False

        response = self.client.post(self.url, {
            'selected_ids': [self.maintenances[0].pk],
        })

        self.assertEqual(response.status_code, 403)
        self.assertTrue(Maintenance.objects.filter(pk=self.maintenances[0].pk).exists())

    def test_deleting_face_report_recalculates_face_and_support_states(self):
        admin = get_user_model().objects.create_user(
            username='maintenance-delete-face-admin',
            password='test-password',
            role='admin',
        )
        self.client.force_login(admin)
        panel = Support.objects.create(
            code='MAINT-DELETE-FACE',
            nom='Panneau à rétablir',
            type_support=Support.TYPE_PANNEAU,
            latitude=12.40,
            longitude=-1.60,
        )
        face_a = FacePanneau.objects.create(support=panel, label='A')
        FacePanneau.objects.create(support=panel, label='B')
        report = Maintenance.objects.create(
            support=panel,
            face=face_a,
            etat_apres=Support.ETAT_PANNE,
        )

        response = self.client.post(self.url, {'selected_ids': [report.pk]})

        self.assertRedirects(response, reverse('maintenance_list'))
        self.assertFalse(Maintenance.objects.filter(pk=report.pk).exists())
        face_a.refresh_from_db()
        panel.refresh_from_db()
        self.assertEqual(face_a.etat, Support.ETAT_BON)
        self.assertEqual(panel.etat, Support.ETAT_BON)


class MaintenanceListPresentationTests(TestCase):
    def test_staff_list_shows_states_and_expense_total_without_actor_details(self):
        admin = get_user_model().objects.create_user(
            username='maintenance-list-admin',
            password='test-password',
            role='admin',
        )
        reporter = get_user_model().objects.create_user(username='maintenance-reporter', role='staff')
        starter = get_user_model().objects.create_user(username='maintenance-starter', role='technicien')
        repairer = get_user_model().objects.create_user(username='maintenance-repairer', role='technicien')
        resolver = get_user_model().objects.create_user(username='maintenance-resolver', role='staff')
        support = Support.objects.create(
            code='MAINT-LIST-PRESENTATION',
            nom='Support avec suivi complet',
            type_support=Support.TYPE_ECRAN,
            latitude=12.45,
            longitude=-1.65,
        )
        maintenance = Maintenance.objects.create(
            support=support,
            effectue_par=reporter,
            etat_apres=Support.ETAT_BON,
            suivi_etat_initial=Support.ETAT_PANNE,
            reparation_commencee_par=starter,
            reparation_commencee_le=timezone.now(),
            reparee_par=repairer,
            reparee_le=timezone.now(),
            resolue_par=resolver,
            resolue_le=timezone.now(),
            cout_deplacement_fcfa=300,
            cout_reparation_fcfa=950,
            description='Détail réservé à la fiche',
        )
        MaintenancePurchaseOrder.objects.create(
            maintenance=maintenance,
            supplier='Fournisseur test',
            lines=[],
            total=500,
        )
        MaintenancePurchaseOrder.objects.create(
            maintenance=maintenance,
            supplier='Bon annulé',
            lines=[],
            total=900,
            cancelled_at=timezone.now(),
        )
        self.client.force_login(admin)

        response = self.client.get(reverse('maintenance_list'))

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'Intervenants et actions')
        self.assertContains(response, 'État signalé')
        self.assertContains(response, 'Progression')
        self.assertContains(response, 'Dépenses')
        self.assertNotContains(response, 'Face / Écran')
        self.assertNotContains(response, 'Signalé par :')
        self.assertNotContains(response, 'Réparation démarrée par :')
        self.assertNotContains(response, 'Réparation effectuée par :')
        self.assertNotContains(response, 'Remis en service par :')
        self.assertContains(response, 'En panne')
        self.assertContains(response, 'Bon état')
        self.assertContains(response, '1\xa0750 FCFA')
        self.assertNotContains(response, 'Déplacement :')
        self.assertNotContains(response, 'Réparation :')
        self.assertNotContains(response, 'Détail réservé à la fiche')

        detail_response = self.client.get(
            reverse('maintenance_detail', kwargs={'pk': maintenance.pk})
        )

        self.assertEqual(detail_response.status_code, 200)
        self.assertContains(detail_response, 'Signalé par')
        self.assertContains(detail_response, 'maintenance-reporter')
        self.assertContains(detail_response, 'Réparation démarrée par')
        self.assertContains(detail_response, 'maintenance-starter')
        self.assertContains(detail_response, 'Réparation effectuée par')
        self.assertContains(detail_response, 'maintenance-repairer')
        self.assertContains(detail_response, 'Remis en service par')
        self.assertContains(detail_response, 'maintenance-resolver')
        self.assertContains(detail_response, 'Dépenses totales')
        self.assertContains(detail_response, '1\xa0750 FCFA')

    def test_clients_do_not_see_maintenance_expenses(self):
        client_user = get_user_model().objects.create_user(
            username='maintenance-list-client',
            password='test-password',
            role='client',
        )
        self.client.force_login(client_user)

        response = self.client.get(reverse('maintenance_list'))

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'Dépenses')
