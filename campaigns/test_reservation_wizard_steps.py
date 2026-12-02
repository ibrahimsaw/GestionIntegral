from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from campaigns.models import Client, Reservation


class ReservationDepuisDemandeTests(TestCase):
    def setUp(self):
        self.client_obj = Client.objects.create(
            nom='Client réservation étapes',
            telephone='00000000',
            email='reservation-steps@example.com',
        )
        staff = get_user_model().objects.create_user(
            username='reservation-steps-staff',
            password='test-password',
            role='staff',
        )
        self.client.force_login(staff)

    def test_anciennes_urls_ouvrent_une_demande(self):
        demande = reverse('demande_creation')
        for nom in ('reservation_wizard_etape1', 'reservation_wizard_etape2',
                    'reservation_wizard_etape3', 'reservation_select_client'):
            with self.subTest(nom=nom):
                self.assertRedirects(self.client.get(reverse(nom)), demande)
        ancienne_etape = reverse('reservation_wizard_etape3')
        self.assertRedirects(self.client.post(ancienne_etape, {'action': 'confirmer'}), demande)
        self.assertFalse(Reservation.objects.exists())

    def test_anciens_liens_client_preselectionnent_le_client_dans_la_demande(self):
        for nom in ('reservation_wizard_etape1', 'reservation_create'):
            with self.subTest(nom=nom):
                response = self.client.get(reverse(nom, args=[self.client_obj.pk]), follow=True)
                self.assertEqual(response.status_code, 200)
                self.assertTemplateUsed(response, 'portail/reserver_etape1.html')
                self.assertEqual(response.request['PATH_INFO'], reverse('demande_creation'))
                self.assertEqual(self.client.session['gestion_demande_contact']['client'], str(self.client_obj.pk))
