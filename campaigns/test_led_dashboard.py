import calendar
import datetime
from decimal import Decimal
from io import BytesIO

from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone
from django.contrib.auth import get_user_model
from django.urls import reverse
from pypdf import PdfReader

from branding.models import BrandingDevis
from campaigns.models import (
    Campagne,
    Client,
    Contrat,
    DemandeReservation,
    EcranBilanMensuel,
    EcranParametresExploitation,
    LigneCampagne,
    PackageEcran,
    Reservation,
    ReservationLigne,
    STATUT_CONFIRMEE,
)
from campaigns.views import DashboardView
from inventory.models import (
    EcranNumerique,
    Emplacement,
    FacePanneau,
    FormatSupport,
    Marche,
    Support,
)
from planning.models import LogDiffusion


class LedDashboardDataTests(TestCase):
    def test_dashboard_defaults_to_12m2_and_keeps_category_donut_value_large(self):
        format_support = FormatSupport.objects.create(
            code='DASH-DEFAULT-12',
            categorie='12m²',
            dimensions='4m × 3m',
        )
        for index, ville in enumerate(('Ouagadougou', 'Bobo-Dioulasso')):
            support = Support.objects.create(
                code=f'DASH-DEFAULT-{index}',
                nom=f'Support dashboard {index}',
                type_support=Support.TYPE_PANNEAU,
                format=format_support.code,
                latitude=12.34 + index,
                longitude=-1.52,
                ville=ville,
            )
            FacePanneau.objects.create(support=support, label='A')

        user = get_user_model().objects.create_user(
            username='dashboard-default-category',
            password='test-password',
            role='admin',
        )
        self.client.force_login(user)
        cache.clear()

        for ville in ('Ouagadougou', 'Bobo-Dioulasso'):
            with self.subTest(ville=ville):
                response = self.client.get(reverse('dashboard'), {'ville': ville})

                self.assertEqual(response.status_code, 200)
                self.assertContains(response, "tab.dataset.label === '12m²'")
                self.assertContains(
                    response,
                    '.pg-donutinner > span { font-size: 10px; color: var(--muted); }',
                )

    def test_all_faces_dashboard_data_keeps_category_boundaries(self):
        formats = (
            FormatSupport.objects.create(
                code='DASH-GROUP-12',
                categorie='12m²',
                dimensions='4m × 3m',
            ),
            FormatSupport.objects.create(
                code='DASH-GROUP-SUC',
                categorie='Sucette',
                dimensions='1m × 2m',
            ),
        )
        for index, format_support in enumerate(formats):
            support = Support.objects.create(
                code=f'DASH-GROUP-{index}',
                nom=f'Support dashboard groupe {index}',
                type_support=Support.TYPE_PANNEAU,
                format=format_support.code,
                latitude=12.34 + index,
                longitude=-1.52,
                ville='Ouagadougou',
            )
            FacePanneau.objects.create(support=support, label='A')

        user = get_user_model().objects.create_user(
            username='dashboard-face-categories',
            password='test-password',
            role='admin',
        )
        self.client.force_login(user)
        cache.clear()

        response = self.client.get(reverse('dashboard'), {'ville': 'Ouagadougou'})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [face['categorie'] for face in response.context['parc_global']['faces']],
            ['12m²', 'Sucette'],
        )
        self.assertEqual(
            {face['ville'] for face in response.context['parc_global']['faces']},
            {'Ouagadougou'},
        )
        self.assertContains(response, 'function groupFacesByCategoryAndCity(items)')
        self.assertContains(response, 'class="pg-face-category-row"')
        self.assertContains(response, 'class="pg-face-city-row"')
        self.assertContains(response, "return count + (count > 1 ? ' faces' : ' face');")

    def test_dashboard_lists_branding_quotes_for_staff(self):
        client = Client.objects.create(
            nom='Client devis branding',
            telephone='00000000',
            email='branding-dashboard@example.com',
        )
        devis = BrandingDevis.objects.create(
            client=client,
            date_validite=timezone.localdate(),
        )
        user = get_user_model().objects.create_user(
            username='branding-dashboard-admin',
            password='test-password',
            role='admin',
        )
        self.client.force_login(user)
        cache.clear()

        response = self.client.get(reverse('dashboard'))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['branding_devis_count'], 1)
        self.assertEqual(response.context['branding_devis'], [devis])
        self.assertContains(response, devis.reference)
        self.assertContains(response, 'ne sont donc pas filtrés par le périmètre sélectionné')

    def test_dashboard_hides_branding_quotes_from_technicians(self):
        client = Client.objects.create(
            nom='Client devis privé',
            telephone='00000000',
            email='branding-private@example.com',
        )
        devis = BrandingDevis.objects.create(
            client=client,
            date_validite=timezone.localdate(),
        )
        user = get_user_model().objects.create_user(
            username='branding-dashboard-technician',
            password='test-password',
            role='technicien',
        )
        self.client.force_login(user)
        cache.clear()

        response = self.client.get(reverse('dashboard'))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['branding_devis'], [])
        self.assertNotContains(response, devis.reference)
        self.assertNotContains(response, 'data-target="cat-branding"')

    def test_dashboard_counts_distinct_supports_for_total_and_occupied_faces(self):
        today = timezone.localdate()
        client = Client.objects.create(
            nom='Client face-count test',
            telephone='00000000',
            email='face-count-test@example.com',
        )
        format_support = FormatSupport.objects.create(
            code='FACE-COUNT-12',
            categorie='12m²',
            dimensions='4m × 3m',
        )
        support = Support.objects.create(
            code='FACE-COUNT-A',
            nom='Support FACE-COUNT-A',
            type_support=Support.TYPE_PANNEAU,
            format=format_support.code,
            latitude=12.34,
            longitude=-1.52,
            ville='Ouagadougou',
        )
        other_support = Support.objects.create(
            code='FACE-COUNT-B',
            nom='Support FACE-COUNT-B',
            type_support=Support.TYPE_PANNEAU,
            format=format_support.code,
            latitude=12.35,
            longitude=-1.53,
            ville='Ouagadougou',
        )
        archived_support = Support.objects.create(
            code='FACE-COUNT-ARCHIVED',
            nom='Support archivé FACE-COUNT',
            type_support=Support.TYPE_PANNEAU,
            format=format_support.code,
            latitude=12.36,
            longitude=-1.54,
            ville='Ouagadougou',
            actif=False,
        )
        face_a = FacePanneau.objects.create(support=support, label='A')
        face_b = FacePanneau.objects.create(support=support, label='B')
        FacePanneau.objects.create(support=other_support, label='A')
        FacePanneau.objects.create(support=archived_support, label='A')
        FacePanneau.objects.create(support=archived_support, label='B')
        campaign = Campagne.objects.create(
            client=client,
            nom='Campagne des faces du jour',
            date_debut=today,
            date_fin=today,
            statut=Campagne.STATUT_EN_COURS,
        )
        LigneCampagne.objects.create(campagne=campaign, face=face_a)
        LigneCampagne.objects.create(campagne=campaign, face=face_b)
        user = get_user_model().objects.create_user(
            username='face-count-dashboard-admin',
            password='test-password',
            role='admin',
        )
        self.client.force_login(user)
        cache.clear()

        response = self.client.get(reverse('dashboard'), {'ville': 'Ouagadougou'})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['total_faces'], 3)
        self.assertEqual(response.context['total_supports'], 2)
        self.assertEqual(response.context['total_faces_occupe'], 2)
        self.assertEqual(response.context['total_supports_occupe'], 1)
        category = response.context['parc_categories'][0]
        self.assertEqual(category['nb_faces'], 3)
        self.assertEqual(category['nb_supports'], 2)
        self.assertEqual(category['nb_occupe'], 2)
        self.assertEqual(category['nb_supports_occupe'], 1)
        self.assertContains(response, '3 <small>faces</small> / 2 <small>supports</small>')
        self.assertContains(response, '2 <small>faces</small> / 1 <small>supports</small>')

    def test_occupied_face_displays_client_only_to_regie_staff(self):
        client_obj = Client.objects.create(
            nom='Client face occupée',
            telephone='00000000',
            email='occupied-face-client@example.com',
        )
        format_support = FormatSupport.objects.create(
            code='OCCUPIED-CLIENT-12',
            categorie='12m²',
            dimensions='4m × 3m',
        )
        support = Support.objects.create(
            code='OCCUPIED-CLIENT-A',
            nom='Support client occupé',
            type_support=Support.TYPE_PANNEAU,
            format=format_support.code,
            latitude=12.34,
            longitude=-1.52,
            ville='Ouagadougou',
        )
        face = FacePanneau.objects.create(support=support, label='A')
        reservation_face = FacePanneau.objects.create(support=support, label='B')
        today = timezone.localdate()
        campaign = Campagne.objects.create(
            client=client_obj,
            nom='Campagne face occupée',
            date_debut=today,
            date_fin=today,
            statut=Campagne.STATUT_EN_COURS,
        )
        LigneCampagne.objects.create(campagne=campaign, face=face)
        reservation_client = Client.objects.create(
            nom='Client réservation active',
            telephone='00000001',
            email='active-reservation-occupied-face@example.com',
        )
        now = timezone.now()
        reservation = Reservation.objects.create(
            client=reservation_client,
            nom='Réservation face occupée',
            date_debut=now - datetime.timedelta(days=1),
            date_fin=now + datetime.timedelta(days=1),
            statut=STATUT_CONFIRMEE,
        )
        ReservationLigne.objects.create(
            reservation=reservation,
            support=support,
            face=reservation_face,
        )

        staff_user = get_user_model().objects.create_user(
            username='occupied-face-dashboard-staff',
            password='test-password',
            role='staff',
        )
        self.client.force_login(staff_user)
        cache.clear()
        staff_response = self.client.get(
            reverse('dashboard'),
            {'ville': 'Ouagadougou'},
        )
        self.assertEqual(staff_response.status_code, 200)
        staff_face = next(
            row
            for category in staff_response.context['parc_categories']
            for row in category['faces']
            if row['id'] == face.pk
        )
        self.assertEqual(staff_face['client_occupe'], client_obj.nom)
        self.assertEqual(
            [annee['annee'] for annee in staff_face['annees']],
            list(range(today.year - 10, today.year + 6)),
        )
        self.assertEqual(len(staff_face['annees'][10]['mois']), 12)
        current_year = next(
            annee for annee in staff_face['annees']
            if annee['annee'] == today.year
        )
        self.assertEqual(
            set(current_year['clients'][today.month - 1]),
            {client_obj.nom},
        )
        staff_reservation_face = next(
            row
            for category in staff_response.context['parc_categories']
            for row in category['faces']
            if row['id'] == reservation_face.pk
        )
        self.assertEqual(staff_reservation_face['client_occupe'], reservation_client.nom)
        reservation_year = next(
            annee for annee in staff_reservation_face['annees']
            if annee['annee'] == today.year
        )
        self.assertEqual(
            reservation_year['clients'][today.month - 1],
            [reservation_client.nom],
        )

        client_user = get_user_model().objects.create_user(
            username='occupied-face-dashboard-client',
            password='test-password',
            role='client',
        )
        self.client.force_login(client_user)
        cache.clear()
        client_response = self.client.get(
            reverse('dashboard'),
            {'ville': 'Ouagadougou'},
        )
        self.assertEqual(client_response.status_code, 200)
        client_face = next(
            row
            for category in client_response.context['parc_categories']
            for row in category['faces']
            if row['id'] == face.pk
        )
        self.assertEqual(client_face['client_occupe'], '')
        client_current_year = next(
            annee for annee in client_face['annees']
            if annee['annee'] == today.year
        )
        self.assertEqual(client_current_year['clients'][today.month - 1], [])

    def test_dashboard_counts_confirmed_active_reservations_as_occupied(self):
        client = Client.objects.create(
            nom='Client réservations actives',
            telephone='00000000',
            email='active-reservation-dashboard@example.com',
        )
        format_support = FormatSupport.objects.create(
            code='ACTIVE-RESERVATION-12',
            categorie='12m²',
            dimensions='4m × 3m',
        )
        support = Support.objects.create(
            code='ACTIVE-RESERVATION-A',
            nom='Support réservations actives',
            type_support=Support.TYPE_PANNEAU,
            format=format_support.code,
            latitude=12.34,
            longitude=-1.52,
            ville='Ouagadougou',
        )
        active_face = FacePanneau.objects.create(support=support, label='A')
        future_face = FacePanneau.objects.create(support=support, label='B')
        now = timezone.now()
        active_reservation = Reservation.objects.create(
            client=client,
            nom='Réservation active',
            date_debut=now - datetime.timedelta(days=1),
            date_fin=now + datetime.timedelta(days=1),
            statut='confirmee',
        )
        future_reservation = Reservation.objects.create(
            client=client,
            nom='Réservation future',
            date_debut=now + datetime.timedelta(days=2),
            date_fin=now + datetime.timedelta(days=3),
            statut='confirmee',
        )
        ReservationLigne.objects.create(
            reservation=active_reservation,
            support=support,
            face=active_face,
        )
        ReservationLigne.objects.create(
            reservation=future_reservation,
            support=support,
            face=future_face,
        )
        user = get_user_model().objects.create_user(
            username='active-reservation-dashboard-admin',
            password='test-password',
            role='admin',
        )
        self.client.force_login(user)
        cache.clear()

        response = self.client.get(reverse('dashboard'), {'ville': 'Ouagadougou'})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['total_faces_occupe'], 1)
        self.assertEqual(response.context['total_faces_reserve'], 1)
        category = response.context['parc_categories'][0]
        faces_by_id = {face['id']: face for face in category['faces']}
        self.assertEqual(faces_by_id[active_face.pk]['statut'], 'occupee')
        self.assertGreaterEqual(faces_by_id[active_face.pk]['jours'], 1)
        self.assertEqual(faces_by_id[future_face.pk]['statut'], 'reservee')
        self.assertEqual(category['nb_occupe'], 1)
        self.assertEqual(category['nb_reserve'], 1)
        self.assertEqual(response.context['parc_global']['nb_occupe'], 1)
        self.assertEqual(response.context['parc_global']['nb_reserve'], 1)

    def test_dashboard_month_details_expose_campaigns_and_face_status(self):
        today = timezone.localdate()
        client = Client.objects.create(
            nom='Client mois détail',
            telephone='00000000',
            email='month-detail@example.com',
        )
        format_support = FormatSupport.objects.create(
            code='MONTH-DETAIL-12',
            categorie='12m²',
            dimensions='4m × 3m',
        )
        support = Support.objects.create(
            code='MONTH-DETAIL-A',
            nom='Support mois détail',
            type_support=Support.TYPE_PANNEAU,
            format=format_support.code,
            latitude=12.34,
            longitude=-1.52,
            ville='Ouagadougou',
        )
        occupied_face = FacePanneau.objects.create(support=support, label='A')
        free_face = FacePanneau.objects.create(support=support, label='B')
        campaign = Campagne.objects.create(
            client=client,
            nom='Campagne du mois',
            date_debut=datetime.date(today.year, today.month, 1),
            date_fin=datetime.date(today.year, today.month, 20),
            statut=Campagne.STATUT_EN_COURS,
        )
        LigneCampagne.objects.create(campagne=campaign, face=occupied_face)

        user = get_user_model().objects.create_user(
            username='month-detail-dashboard-admin',
            password='test-password',
            role='admin',
        )
        self.client.force_login(user)
        cache.clear()

        response = self.client.get(reverse('dashboard'), {'ville': 'Ouagadougou'})

        self.assertEqual(response.status_code, 200)
        category = response.context['parc_categories'][0]
        month_index = today.month - 1
        self.assertIn('month_details', category)
        month_detail = category['month_details'][month_index]
        self.assertEqual(month_detail['campaigns'][0]['nom'], 'Campagne du mois')
        self.assertTrue(month_detail['occupied_count'] == 1)
        self.assertIn('url', month_detail['campaigns'][0])
        self.assertIn('/campaigns/', month_detail['campaigns'][0]['url'])

        other_month_index = 0 if month_index else 1
        other_month_detail = category['month_details'][other_month_index]
        self.assertEqual(other_month_detail['occupied_count'], 0)

    def test_led_views_remain_visible_without_screens(self):
        user = get_user_model().objects.create_user(
            username='led-empty-dashboard-admin',
            password='test-password',
            role='admin',
        )
        self.client.force_login(user)

        response = self.client.get(reverse('dashboard'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-target="cat-ecrans"')
        for view_name in (
            'vue', 'fiche', 'historique', 'contrats', 'finance', 'energie',
        ):
            self.assertContains(response, f'data-led-tab="{view_name}"')
        self.assertContains(response, 'Aucun écran numérique n’est enregistré')

    def test_park_category_tabs_follow_requested_order(self):
        categories = (
            ('12m2', '12m²', '4m × 3m'),
            ('sucette', 'Sucette', '1m × 2m'),
            ('geant', 'Géant', '8m × 6m'),
            ('mural', 'Support Mural', 'Mural'),
            ('marche', 'Marché', 'Marché'),
        )
        for code, category, dimensions in categories:
            format_support = FormatSupport.objects.create(
                code=f'TAB-{code.upper()}',
                categorie=category,
                dimensions=dimensions,
            )
            support = Support.objects.create(
                code=f'TAB-SUPPORT-{code.upper()}',
                nom=f'Support {category}',
                type_support=Support.TYPE_PANNEAU,
                format=format_support.code,
                latitude=12.34,
                longitude=-1.52,
                ville='Ouagadougou',
            )
            FacePanneau.objects.create(support=support, label='A')

        screen_support = Support.objects.create(
            code='TAB-SCREEN',
            nom='Écran du parc',
            ancien_nom='Ancien écran du parc',
            type_support=Support.TYPE_ECRAN,
            latitude=12.35,
            longitude=-1.53,
            ville='Ouagadougou',
        )
        EcranNumerique.objects.create(support=screen_support)
        user = get_user_model().objects.create_user(
            username='park-tab-order-admin',
            password='test-password',
            role='admin',
        )
        self.client.force_login(user)
        cache.clear()

        response = self.client.get(reverse('dashboard'), {'ville': 'Ouagadougou'})

        self.assertEqual(response.status_code, 200)
        tabs = response.content.decode().split(
            '<nav class="pg-tabs"', 1
        )[1].split('</nav>', 1)[0]
        ordered_labels = [
            '12m²', 'Sucette', 'Géant', 'Support Mural',
            'Écrans', 'Marché', 'Branding',
        ]
        positions = [tabs.index(f'data-label="{label}"') for label in ordered_labels]
        self.assertEqual(positions, sorted(positions))
        all_position = tabs.index('data-target="cat-toutes"')
        self.assertLess(all_position, positions[0])
        self.assertIn(
            'data-target="cat-toutes" data-label="Toutes les catégories" aria-selected="true"',
            tabs,
        )
        self.assertIn(
            "return tab.dataset.target === 'cat-toutes';",
            response.content.decode(),
        )
        html = response.content.decode()
        for footer_id, pagination_id in (
            ('led-overview-count', 'led-overview-pagination'),
            ('led-screen-campaigns-count', 'led-screen-campaigns-pagination'),
            ('led-hourly-schedule-count', 'led-hourly-schedule-pagination'),
            ('led-history-count', 'led-history-pagination'),
            ('led-contract-count', 'led-contract-pagination'),
            ('led-finance-count', 'led-finance-pagination'),
            ('led-energy-count', 'led-energy-pagination'),
        ):
            self.assertIn(f'id="{footer_id}"', html)
            self.assertIn(f'id="{pagination_id}"', html)
        self.assertIn('var LED_TABLE_PAGE_SIZE = 20;', html)
        self.assertIn('<th>Écran(s)</th><th>Campagne</th>', html)
        self.assertNotIn('<th class="num">Logs</th>', html)
        self.assertIn('function groupHistoryCampaigns(rows)', html)
        self.assertIn('data-led-tab="fiche"', html)
        self.assertIn("var isAllScreens = screenSelect.value === 'all';", html)
        self.assertIn('ficheTab.hidden = isAllScreens;', html)
        self.assertNotIn('<select class="pg-select" id="led-screen"', html)
        self.assertIn('<input type="hidden" id="led-screen" name="ecran_id"', html)
        self.assertIn('data-screen-option="all"', html)
        self.assertIn("screenSelect.dispatchEvent(new Event('change'", html)
        screen_picker = html.split('<div class="pg-screen-picker"', 1)[1].split(
            '</div>', 1
        )[0]
        self.assertIn('Ancien écran du parc', screen_picker)
        self.assertNotIn('TAB-SCREEN', screen_picker)
        contract_panel = html.split('data-led-panel="contrats"', 1)[1].split(
            'data-led-panel="finance"', 1
        )[0]
        self.assertIn('class="pg-table pg-contract-table"', contract_panel)
        self.assertIn(
            '<th>Contrat</th><th>Client</th><th>Période / statut</th>'
            '<th class="num">Spots contrat</th><th class="num">Spots programmés</th>'
            '<th>Package</th><th>Campagnes liées</th>',
            contract_panel,
        )
        self.assertNotIn('Informations du package', contract_panel)
        self.assertNotIn('data-package-edit', contract_panel)
        self.assertIn('contract.prix_unitaire_package', html)
        self.assertNotIn('Solde package', contract_panel)
        energy_panel = html.split('data-led-panel="energie"', 1)[1].split('</section>', 1)[0]
        self.assertIn('<th>Écran</th>', energy_panel)
        self.assertNotIn('<th>État inventaire</th>', energy_panel)
        self.assertNotIn('<th>Allumage configuré</th>', energy_panel)
        self.assertNotIn('<th>Extinction configurée</th>', energy_panel)

    def test_campaign_type_modal_groups_campaigns_by_type_category_and_period(self):
        today = timezone.localdate()
        client = Client.objects.create(
            nom='Client modal campagnes',
            telephone='00000000',
            email='campaign-type-modal@example.com',
        )
        format_support = FormatSupport.objects.create(
            code='CAMPAIGN-MODAL-12',
            categorie='12m²',
            dimensions='4m × 3m',
        )
        panneau = Support.objects.create(
            code='CAMPAIGN-MODAL-PANEL',
            nom='Panneau modal',
            type_support=Support.TYPE_PANNEAU,
            format=format_support.code,
            latitude=12.34,
            longitude=-1.52,
            ville='Ouagadougou',
        )
        face = FacePanneau.objects.create(support=panneau, label='A')
        ecran = Support.objects.create(
            code='CAMPAIGN-MODAL-SCREEN',
            nom='Écran modal',
            type_support=Support.TYPE_ECRAN,
            latitude=12.35,
            longitude=-1.53,
            ville='Ouagadougou',
        )

        def create_campaign(name, status, start, end, *, support_face=None, support=None):
            campaign = Campagne.objects.create(
                client=client,
                nom=name,
                date_debut=start,
                date_fin=end,
                statut=status,
            )
            LigneCampagne.objects.create(
                campagne=campaign,
                face=support_face,
                support=support,
            )
            return campaign

        create_campaign(
            'Panneau en cours',
            Campagne.STATUT_EN_COURS,
            today,
            today + datetime.timedelta(days=2),
            support_face=face,
        )
        create_campaign(
            'Panneau en pause',
            Campagne.STATUT_EN_PAUSE,
            today,
            today + datetime.timedelta(days=3),
            support_face=face,
        )
        create_campaign(
            'Panneau à venir',
            Campagne.STATUT_A_VENIR,
            today + datetime.timedelta(days=4),
            today + datetime.timedelta(days=6),
            support_face=face,
        )
        create_campaign(
            'Panneau terminée',
            Campagne.STATUT_TERMINEE,
            today - datetime.timedelta(days=6),
            today - datetime.timedelta(days=3),
            support_face=face,
        )
        create_campaign(
            'Écran à venir',
            Campagne.STATUT_A_VENIR,
            today + datetime.timedelta(days=7),
            today + datetime.timedelta(days=8),
            support=ecran,
        )

        user = get_user_model().objects.create_user(
            username='campaign-type-modal-admin',
            password='test-password',
            role='admin',
        )
        self.client.force_login(user)
        cache.clear()

        response = self.client.get(reverse('dashboard'))

        self.assertEqual(response.status_code, 200)
        groups = {
            group['key']: group
            for group in response.context['campaign_type_modal_groups']
        }
        panneaux = {
            status['key']: status for status in groups['statique']['statuses']
        }
        self.assertEqual(panneaux['en_cours']['count'], 2)
        self.assertEqual(panneaux['a_venir']['count'], 1)
        self.assertEqual(panneaux['terminee']['count'], 1)
        current_campaigns = [
            campaign
            for category in panneaux['en_cours']['categories']
            for campaign in category['campagnes']
        ]
        self.assertEqual(
            {campaign.nom for campaign in current_campaigns},
            {'Panneau en cours', 'Panneau en pause'},
        )
        screens = {
            status['key']: status for status in groups['ecrans']['statuses']
        }
        self.assertEqual(screens['a_venir']['count'], 1)

        html = response.content.decode()
        self.assertIn('data-campaign-type-trigger="statique"', html)
        self.assertIn('data-campaign-type-trigger="ecrans"', html)
        self.assertIn('Campagnes par catégorie', html)
        self.assertIn('<details class="pg-campaign-category" open>', html)
        self.assertNotIn('id="pg-campaign-groups-title"', html)
        self.assertNotIn('Campagnes récentes', html)

    def test_market_tab_exposes_market_filter_and_selected_statistics(self):
        today = timezone.localdate()
        format_support = FormatSupport.objects.create(
            code='MARKET-DASHBOARD-FORMAT',
            categorie='Marché',
            dimensions='Marché',
        )
        markets = (
            Marche.objects.create(nom='Marché Dashboard A', ville='Ouagadougou'),
            Marche.objects.create(nom='Marché Dashboard B', ville='Ouagadougou'),
        )
        supports = []
        for index, market in enumerate(markets, start=1):
            emplacement = Emplacement.objects.create(
                marche=market,
                code=f'MD-{index:02d}',
            )
            support = Support.objects.create(
                code=f'MARKET-DASHBOARD-SUPPORT-{index}',
                nom=f'Panneau {market.nom}',
                type_support=Support.TYPE_PANNEAU,
                format=format_support.code,
                emplacement=emplacement,
                latitude=12.34 + index / 100,
                longitude=-1.52,
                ville='Ouagadougou',
            )
            supports.append(support)

        occupied_face = FacePanneau.objects.create(support=supports[0], label='A')
        FacePanneau.objects.create(support=supports[0], label='B')
        FacePanneau.objects.create(support=supports[1], label='A')
        client = Client.objects.create(
            nom='Client marché dashboard',
            telephone='00000000',
            email='market-dashboard@example.com',
        )
        campaign = Campagne.objects.create(
            client=client,
            nom='Campagne marché du jour',
            date_debut=today,
            date_fin=today,
            statut=Campagne.STATUT_EN_COURS,
        )
        LigneCampagne.objects.create(campagne=campaign, face=occupied_face)
        user = get_user_model().objects.create_user(
            username='market-dashboard-admin',
            password='test-password',
            role='admin',
        )
        self.client.force_login(user)
        cache.clear()

        response = self.client.get(reverse('dashboard'), {'ville': 'Ouagadougou'})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.context['marches_stats_totals'],
            {
                'nb_panneaux': 2,
                'nb_faces': 3,
                'nb_faces_occupees': 1,
                'nb_faces_reservees': 0,
                'nb_faces_libres': 2,
            },
        )
        market_category = next(
            category
            for category in response.context['parc_categories']
            if category['categorie'] == 'Marché'
        )
        self.assertEqual(
            {face['marche_id'] for face in market_category['faces']},
            {market.pk for market in markets},
        )
        self.assertContains(response, 'data-market-category-tab="true"')
        self.assertContains(response, 'class="pg-market-filter"')
        self.assertContains(response, 'class="pg-market-filter-button is-active"')
        self.assertNotContains(response, 'pg-tab pg-market-filter-button')
        self.assertContains(response, 'id="pg-market-filter"')
        self.assertContains(response, 'aria-label="Filtrer par marché"')
        self.assertNotContains(response, 'Choisir un marché :')
        self.assertContains(response, f'data-market-id="{markets[0].pk}"')
        self.assertContains(response, 'data-market-category="true"')
        self.assertContains(response, 'data-market-analytics="annuel_realise"')
        self.assertContains(response, 'Tous')

    def test_list_modals_show_all_categories_for_each_record(self):
        client = Client.objects.create(
            nom='Client des catégories',
            telephone='00000000',
            email='categories-dashboard@example.com',
        )
        faces = []
        for code, category in (('MODAL-12', '12m²'), ('MODAL-SUC', 'Sucette')):
            format_support = FormatSupport.objects.create(
                code=code,
                categorie=category,
                dimensions=code,
            )
            support = Support.objects.create(
                code=f'SUPPORT-{code}',
                nom=f'Support {category}',
                type_support=Support.TYPE_PANNEAU,
                format=format_support.code,
                latitude=12.34,
                longitude=-1.52,
                ville='Ouagadougou',
            )
            faces.append(FacePanneau.objects.create(support=support, label='A'))

        screen = Support.objects.create(
            code='SUPPORT-MODAL-SCREEN',
            nom='Écran de la demande',
            type_support=Support.TYPE_ECRAN,
            latitude=12.35,
            longitude=-1.53,
            ville='Ouagadougou',
        )
        demande = DemandeReservation.objects.create(
            nom_contact='Contact test',
            societe='Société test',
            email='demande-categories@example.com',
            telephone='00000000',
            date_debut_souhaitee=timezone.localdate(),
            date_fin_souhaitee=timezone.localdate() + datetime.timedelta(days=1),
            statut=DemandeReservation.STATUT_EN_COURS,
            client=client,
        )
        demande.faces_souhaitees.add(*faces)
        demande.supports_souhaites.add(screen)

        campagne = Campagne.objects.create(
            client=client,
            nom='Campagne des catégories',
            date_debut=timezone.localdate(),
            date_fin=timezone.localdate() + datetime.timedelta(days=1),
            statut=Campagne.STATUT_EN_COURS,
            type_support='panneau',
        )
        for face in faces:
            LigneCampagne.objects.create(campagne=campagne, face=face)

        now = timezone.now()
        Reservation.objects.create(
            client=client,
            nom='Réservation des catégories',
            date_debut=now - datetime.timedelta(days=1),
            date_fin=now + datetime.timedelta(days=1),
            statut='confirmee',
            panneaux_confreres_reserves=[
                {'categorie': '12m²'},
                {'categorie': 'Sucette'},
            ],
        )

        user = get_user_model().objects.create_user(
            username='park-modal-categories-admin',
            password='test-password',
            role='admin',
        )
        self.client.force_login(user)
        cache.clear()

        response = self.client.get(reverse('dashboard'))

        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        modals = {
            'demandes': html.split('id="pg-demandes-modal"', 1)[1].split(
                'id="pg-campaigns-modal"', 1
            )[0],
            'campagnes': html.split('id="pg-campaigns-modal"', 1)[1].split(
                'id="pg-reservations-modal"', 1
            )[0],
            'reservations': html.split('id="pg-reservations-modal"', 1)[1],
        }
        for modal_name, modal in modals.items():
            with self.subTest(modal=modal_name):
                self.assertIn('class="pg-modal-category">12m²</span>', modal)
                self.assertIn('class="pg-modal-category">Sucette</span>', modal)
                self.assertIn('data-pg-modal-category-filters', modal)
                self.assertIn(
                    'data-modal-category="" aria-pressed="true">Toutes</button>',
                    modal,
                )
                self.assertIn(
                    'data-modal-category="12m²" aria-pressed="false">12m²</button>',
                    modal,
                )
                self.assertNotIn('<select', modal)
        self.assertIn('class="pg-modal-category">Écrans</span>', modals['demandes'])

    def test_scheduled_spots_are_separate_from_diffusion_logs(self):
        today = timezone.localdate()
        client = Client.objects.create(
            nom='Client LED test',
            telephone='00000000',
            email='led-dashboard-test@example.com',
        )
        support = Support.objects.create(
            code='LED-REAL-TEST',
            nom='Écran LED réel',
            ancien_nom='Ancien écran LED réel',
            type_support=Support.TYPE_ECRAN,
            latitude=12.34,
            longitude=-1.52,
            ville='Ouagadougou',
        )
        Support.objects.filter(pk=support.pk).update(
            created_at=timezone.make_aware(
                datetime.datetime(today.year, 1, 1)
            )
        )
        support.refresh_from_db()
        screen = EcranNumerique.objects.create(support=support)
        contract = Contrat.objects.create(
            client=client,
            nom='Contrat écran réel',
            date_debut=datetime.date(today.year, 1, 1),
            date_fin=today + datetime.timedelta(days=30),
            nb_spots=1000,
        )
        campaign = Campagne.objects.create(
            client=client,
            nom='Campagne LED réelle',
            date_debut=datetime.date(today.year, 1, 1),
            date_fin=today,
            statut=Campagne.STATUT_EN_COURS,
            type_support='ecran',
            prix='5.00',
            duree_passage=10,
            frequence=120,
            contrat=contract,
        )
        line = LigneCampagne.objects.create(
            campagne=campaign,
            support=support,
            tranches_horaires='09:00-10:00',
        )
        LogDiffusion.objects.create(
            ecran=screen,
            ligne=line,
            campagne=campaign,
            client=client,
            timestamp=timezone.make_aware(
                datetime.datetime.combine(today, datetime.time(9, 30))
            ),
            duree_sec=10,
        )
        screen_stats = {
            support.pk: {
                'objectif_spots_annuel': 500,
                'spots_aujourdhui': 2,
                'taux_actuel': 1.0,
                'taux_annuel': 0.4,
                'secondes_reservees_aujourdhui': 20,
                'secondes_disponibles_aujourdhui': 61200,
            },
        }

        data = DashboardView._build_led_dashboard_data(
            'Ouagadougou', today, screen_stats
        )

        self.assertEqual(
            data['ecran_dashboard_screens'][0]['ancien_nom'],
            'Ancien écran LED réel',
        )
        self.assertEqual(data['ecran_dashboard_screens'][0]['spots_diffuses'], 1)
        self.assertEqual(
            data['ecran_dashboard_screens'][0]['capacite_spots_jour'],
            3060,
        )
        self.assertEqual(
            data['ecran_dashboard_screens'][0]['taux_jour'],
            1.0,
        )
        self.assertEqual(
            data['ecran_dashboard_screens'][0]['spots_programmes_jour'],
            30,
        )
        self.assertEqual(data['ecran_dashboard_monthly'][today.month - 1]['spots'], 1)
        self.assertEqual(data['ecran_dashboard_campaigns'][0]['spots_diffuses'], 1)
        self.assertEqual(
            data['ecran_dashboard_campaigns'][0]['mensuel_diffuse'][today.month - 1],
            1,
        )
        hourly_schedule = data['ecran_dashboard_screens'][0][
            'programmation_horaire'
        ]
        nine_am_slot = next(
            slot for slot in hourly_schedule if slot['heure'] == '09:00'
        )
        self.assertEqual(nine_am_slot['spots'], 30)
        self.assertEqual(nine_am_slot['capacite'], 180)
        self.assertEqual(nine_am_slot['campagnes'][0]['nom'], campaign.nom)
        self.assertEqual(
            nine_am_slot['campagnes'][0]['url'],
            reverse('campagne_detail', args=[campaign.pk]),
        )
        opening_hours = data['ecran_dashboard_screens'][0]['heures_ouverture']
        self.assertIn(10, opening_hours)
        self.assertNotIn(0, opening_hours)
        self.assertFalse(any(slot['heure'] == '10:00' for slot in hourly_schedule))
        monday = today - datetime.timedelta(days=today.weekday())
        week = data['ecran_dashboard_screens'][0]['semaine_horaire']
        self.assertEqual(
            [day['date'] for day in week],
            [(monday + datetime.timedelta(days=index)).isoformat() for index in range(7)],
        )
        self.assertEqual(week[today.weekday()]['programmation_horaire'], hourly_schedule)
        for day in week[today.weekday() + 1:]:
            self.assertEqual(day['programmation_horaire'], [])
        staff = get_user_model().objects.create_user(username='planning-pdf-staff', role='staff')
        self.client.force_login(staff)
        filters = {
            'ecran_annee': today.year,
            'ecran_date': today.isoformat(),
            'ecran_id': support.pk,
        }
        preview = self.client.get(reverse('dashboard'), {**filters, 'export': 'planning_preview'})
        self.assertTemplateUsed(preview, 'campaigns/planning_ecrans_apercu.html')
        self.assertContains(preview, campaign.nom)
        self.assertContains(preview, f'ecran_id={support.pk}&amp;export=planning_pdf')
        export = self.client.get(reverse('dashboard'), {**filters, 'export': 'planning_pdf'})
        self.assertEqual(export.status_code, 200)
        self.assertEqual(export['Content-Type'], 'application/pdf')
        self.assertEqual(
            export['Content-Disposition'],
            f'attachment; filename="planning-ecrans-{monday.isoformat()}.pdf"',
        )
        self.assertTrue(export.content.startswith(b'%PDF-'))
        pages = PdfReader(BytesIO(export.content)).pages
        content = ' '.join(page.extract_text() for page in pages)
        self.assertIn(support.code, content)
        self.assertIn(campaign.nom, content)
        self.assertIn('De 09:00 à 10:00', content)
        self.assertIn('Toutes les 2 min', content)
        filtres_sans_tableaux = {**filters, 'tableaux_campagnes': 'masquer'}
        preview = self.client.get(reverse('dashboard'), {**filtres_sans_tableaux, 'export': 'planning_preview'})
        self.assertContains(preview, 'Jour / heure')
        self.assertContains(preview, 'data-planning-tables hidden')
        self.assertContains(preview, 'tableaux_campagnes=masquer&amp;export=planning_pdf')
        pdf = self.client.get(reverse('dashboard'), {**filtres_sans_tableaux, 'export': 'planning_pdf'})
        content = ' '.join(page.extract_text() for page in PdfReader(BytesIO(pdf.content)).pages)
        self.assertIn('Jour / heure', content)
        self.assertNotIn(campaign.nom, content)

        second_support = Support.objects.create(
            code='LED-PLANNING-2', nom='Deuxième écran', type_support=Support.TYPE_ECRAN,
            latitude=12.34, longitude=-1.52, ville='Ouagadougou',
        )
        EcranNumerique.objects.create(support=second_support)
        pdf = self.client.get(reverse('dashboard'), {
            **filtres_sans_tableaux, 'ecran_id': 'all', 'export': 'planning_pdf',
        })
        pages = PdfReader(BytesIO(pdf.content)).pages
        self.assertEqual(len(pages), 1)
        self.assertIn(support.code, pages[0].extract_text())
        self.assertIn(second_support.code, pages[0].extract_text())
        self.assertGreater(
            data['ecran_dashboard_screens'][0]['mensuel_programme'][today.month - 1],
            data['ecran_dashboard_screens'][0]['mensuel_diffuse'][today.month - 1],
        )
        self.assertEqual(
            data['ecran_dashboard_screens'][0]['mensuel_duree_diffusee'][today.month - 1],
            10,
        )
        monthly_screen = data['ecran_dashboard_screens'][0]
        expected_monthly_capacity = (
            calendar.monthrange(today.year, today.month)[1]
            * 17
            * 60
            * 3
        )
        self.assertEqual(
            monthly_screen['mensuel_capacite'][today.month - 1],
            expected_monthly_capacity,
        )
        self.assertEqual(
            data['ecran_dashboard_monthly'][today.month - 1]['capacite'],
            expected_monthly_capacity,
        )
        self.assertEqual(
            monthly_screen['mensuel_programme'][0],
            31 * 30,
        )
        self.assertGreater(monthly_screen['mensuel_programme'][0], 0)
        self.assertGreater(
            monthly_screen['mensuel_programme'][today.month - 1], 0
        )
        self.assertGreater(
            data['ecran_dashboard_monthly'][0]['taux_programme'], 0
        )
        self.assertGreater(
            data['ecran_dashboard_monthly'][today.month - 1]['taux_programme'],
            0,
        )
        self.assertGreater(
            data['ecran_dashboard_campaigns'][0]['spots_programmes'],
            data['ecran_dashboard_campaigns'][0]['spots_diffuses'],
        )
        self.assertTrue(data['ecran_dashboard_campaigns'][0]['prix_renseigne'])
        self.assertEqual(data['ecran_dashboard_contracts'][0]['nb_spots'], 1000)

    def test_dashboard_saves_led_parameters_bilans_and_packages(self):
        today = timezone.localdate()
        user = get_user_model().objects.create_user(
            username='led-dashboard-admin',
            password='test-password',
            role='admin',
        )
        self.client.force_login(user)
        client = Client.objects.create(
            nom='Client LED formulaires',
            telephone='00000000',
            email='led-forms@example.com',
        )
        support = Support.objects.create(
            code='LED-FORM-TEST',
            nom='Écran pour formulaires',
            type_support=Support.TYPE_ECRAN,
            latitude=12.34,
            longitude=-1.52,
            ville='Ouagadougou',
        )
        EcranNumerique.objects.create(support=support)
        contract = Contrat.objects.create(
            client=client,
            nom='Contrat package test',
            date_debut=today,
            date_fin=today + datetime.timedelta(days=30),
            nb_spots=100,
        )
        dashboard_url = reverse('dashboard')
        preserved_filters = {
            'ville': 'Ouagadougou',
            'ecran_id': str(support.pk),
            'ecran_annee': str(today.year),
            'ecran_date': today.isoformat(),
        }

        response = self.client.post(
            dashboard_url,
            {
                **preserved_filters,
                'led_action': 'exploitation',
                'puissance_kw': '1.250',
                'mode_commande': 'distance',
                'cout_intervention_fcfa': '',
                'seuil_extinction_heures': '',
                'notes': '',
            },
        )
        self.assertEqual(response.status_code, 302)
        exploitation = EcranParametresExploitation.objects.get(ecran__support=support)
        self.assertEqual(exploitation.puissance_kw, Decimal('1.250'))
        self.assertEqual(exploitation.cout_intervention_fcfa, None)

        response = self.client.post(
            dashboard_url,
            {
                **preserved_filters,
                'led_action': 'bilan',
                'annee': str(today.year),
                'mois': str(today.month),
                'consommation_kwh': '100',
                'tarif_energie_fcfa_kwh': '5',
                'taxes_publicitaires_fcfa': '',
                'loyer_site_fcfa': '',
                'maintenance_fcfa': '',
                'frais_techniques_fcfa': '',
                'autres_charges_fcfa': '',
                'encaissements_fcfa': '25000',
                'notes': '',
            },
        )
        self.assertEqual(response.status_code, 302)
        bilan = EcranBilanMensuel.objects.get(ecran__support=support)
        self.assertIsNone(bilan.total_charges_fcfa)
        self.assertEqual(bilan.encaissements_fcfa, Decimal('25000'))

        response = self.client.post(
            dashboard_url,
            {
                **preserved_filters,
                'led_action': 'bilan',
                'annee': str(today.year),
                'mois': str(today.month),
                'consommation_kwh': '100',
                'tarif_energie_fcfa_kwh': '5',
                'taxes_publicitaires_fcfa': '10',
                'loyer_site_fcfa': '20',
                'maintenance_fcfa': '30',
                'frais_techniques_fcfa': '40',
                'autres_charges_fcfa': '5',
                'encaissements_fcfa': '25000',
                'notes': '',
            },
        )
        self.assertEqual(response.status_code, 302)
        bilan.refresh_from_db()
        self.assertEqual(bilan.total_charges_fcfa, Decimal('605.00'))

        response = self.client.post(
            dashboard_url,
            {
                **preserved_filters,
                'led_action': 'package',
                'contrat': str(contract.pk),
                'agence': 'Agence test',
                'annonceur': 'Annonceur test',
                'prix_unitaire_fcfa': '125',
                'notes': '',
            },
        )
        self.assertEqual(response.status_code, 302)
        package = PackageEcran.objects.get(contrat=contract)
        self.assertEqual(package.agence, 'Agence test')
        self.assertEqual(package.prix_unitaire_fcfa, Decimal('125.00'))

        response = self.client.get(
            dashboard_url,
            {
                **preserved_filters,
                'package_contrat_id': str(contract.pk),
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['ecran_form_package'].instance, package)
