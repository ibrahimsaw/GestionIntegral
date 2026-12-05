from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from campaigns.exploitation_models import Prestataire

from .models import Maintenance, MaintenancePurchaseOrder, Support


class MaintenancePurchaseTests(TestCase):
    def setUp(self):
        admin = get_user_model().objects.create_user(username='maintenance-admin', role='admin')
        self.client.force_login(admin)
        support = Support.objects.create(code='BC-TEST', nom='Support test', latitude=12, longitude=-1)
        self.maintenance = Maintenance.objects.create(support=support, etat_apres=Support.ETAT_PANNE)
        self.create_url = reverse('maintenance_purchase_create', args=[self.maintenance.pk])

    def test_order_with_multiple_articles_and_pdf(self):
        self.assertContains(self.client.get(self.create_url), 'Créer un bon de commande')
        prestataire = Prestataire.objects.create(nom='Fournisseur test')
        response = self.client.post(self.create_url, {
            'prestataire': prestataire.pk,
            'form-TOTAL_FORMS': '2', 'form-INITIAL_FORMS': '0',
            'form-0-designation': 'Perceuse', 'form-0-quantity': '2', 'form-0-price': '12500',
            'form-1-designation': 'Courroie', 'form-1-quantity': '3', 'form-1-price': '1500.50',
        })
        order = MaintenancePurchaseOrder.objects.get(maintenance=self.maintenance)
        self.assertEqual(order.prestataire, prestataire)
        self.assertEqual(order.supplier, prestataire.nom)
        self.assertEqual(order.total, Decimal('29501.50'))
        self.assertRedirects(response, reverse('maintenance_detail', args=[self.maintenance.pk]))
        download_url = reverse('maintenance_purchase_pdf', args=[self.maintenance.pk, order.pk])
        pdf = self.client.get(download_url)
        self.assertEqual(pdf.status_code, 200)
        self.assertTrue(b''.join(pdf.streaming_content).startswith(b'%PDF'))

        client = get_user_model().objects.create_user(username='maintenance-client', role='client')
        self.client.force_login(client)
        self.assertEqual(self.client.get(self.create_url).status_code, 404)
        self.assertEqual(self.client.get(download_url).status_code, 404)

    def test_edit_cancel_and_delete_order(self):
        supplier = Prestataire.objects.create(nom='Fournisseur révision')
        order = MaintenancePurchaseOrder.objects.create(
            maintenance=self.maintenance, prestataire=supplier, supplier=supplier.nom,
            lines=[{'designation': 'Courroie', 'quantity': 1, 'price': '100', 'amount': '100'}],
            total=100,
        )
        args = [self.maintenance.pk, order.pk]
        detail = reverse('maintenance_detail', args=[self.maintenance.pk])
        inline_order = f'{detail}#maintenance-order-{order.pk}'
        edit = reverse('maintenance_purchase_edit', args=args)
        cancel = reverse('maintenance_purchase_cancel', args=args)
        delete = reverse('maintenance_purchase_delete', args=args)
        self.assertContains(self.client.get(detail), 'Courroie')
        self.assertRedirects(
            self.client.get(reverse('maintenance_purchase_detail', args=args)),
            inline_order,
        )
        self.assertContains(self.client.get(edit), 'value="Courroie"')
        payload = {
            'prestataire': supplier.pk, 'form-TOTAL_FORMS': '1', 'form-INITIAL_FORMS': '1',
            'form-0-designation': 'Courroie', 'form-0-quantity': '2', 'form-0-price': '150',
        }
        self.assertRedirects(self.client.post(edit, payload), inline_order)
        order.refresh_from_db()
        self.assertEqual(order.total, 300)
        admin = get_user_model().objects.get(username='maintenance-admin')
        staff = get_user_model().objects.create_user(username='maintenance-staff', role='staff')
        self.client.force_login(staff)
        self.assertEqual(self.client.post(cancel).status_code, 403)
        self.assertEqual(self.client.post(delete).status_code, 403)
        self.client.force_login(admin)
        self.assertEqual(self.client.post(cancel).status_code, 302)
        self.assertContains(self.client.get(detail), 'Annulé')
        self.assertRedirects(self.client.post(edit, payload), inline_order)
        self.assertEqual(self.client.post(delete).status_code, 302)
        self.assertFalse(MaintenancePurchaseOrder.objects.filter(pk=order.pk).exists())
