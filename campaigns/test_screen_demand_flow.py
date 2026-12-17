import datetime
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from campaigns.models import Campagne, Client as ClientModel, Contrat, DemandeReservation, LigneCampagne
from inventory.models import EcranNumerique, Support


class ScreenDemandFlowTests(TestCase):
    def setUp(self):
        self.date_debut = timezone.localdate() + datetime.timedelta(days=30)
        self.date_fin = self.date_debut + datetime.timedelta(days=1)
        self.support = Support.objects.create(
            code="SCREEN-FLOW-01",
            nom="Écran du parcours",
            type_support=Support.TYPE_ECRAN,
            latitude=12.34,
            longitude=-1.52,
            ville="Ouagadougou",
        )
        self.client_obj = ClientModel.objects.create(
            nom="Client écran test",
            telephone="70000000",
            email="screen-flow@example.com",
        )
        self.staff = get_user_model().objects.create_user(
            username="screen-flow-staff",
            password="test-password",
            role="staff",
        )

    def create_screen_demand(self, additional_block=False):
        date_fin = self.date_fin + datetime.timedelta(days=1) if additional_block else self.date_fin
        configuration = {
            "date_debut": self.date_debut.isoformat(),
            "date_fin": date_fin.isoformat(),
            "date_fin_principal": self.date_fin.isoformat(),
            "duree_passage": 10,
            "frequence": 120,
            "nombre_visuels": 1,
            "tranches_horaires": "08:00-20:00",
            "supports": [self.support.pk],
            "jours_ajout": 1 if additional_block else 0,
            "frequence_ajout": 300 if additional_block else 0,
            "tranches_ajout": "09:00-17:00" if additional_block else "",
            "supports_bloc2": [self.support.pk] if additional_block else [],
        }
        demande = DemandeReservation.objects.create(
            client=self.client_obj,
            nom_contact="Contact écran",
            societe=self.client_obj.nom,
            email=self.client_obj.email,
            telephone=self.client_obj.telephone,
            date_debut_souhaitee=self.date_debut,
            date_fin_souhaitee=date_fin,
            nom_campagne="Campagne écran demandée",
            statut=DemandeReservation.STATUT_NOUVELLE,
            configuration_ecran=configuration,
        )
        demande.supports_souhaites.add(self.support)
        return demande

    @override_settings(
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
        CONTACT_EMAIL1="staff@example.com",
        CONTACT_EMAIL2="staff2@example.com",
    )
    def test_public_simulation_submits_a_screen_demand_with_its_configuration(self):
        url = reverse("simulation_ecran")
        response = self.client.get(url, {
            "duree_passage": "10",
            "date_debut": self.date_debut.isoformat(),
            "nb_jours": "2",
            "frequence": "120",
            "tranches_horaires": "08:00-20:00",
            "ecrans": [str(self.support.pk)],
        })

        self.assertEqual(response.status_code, 200)
        self.assertIsNotNone(response.context["resultats"])
        self.assertFalse(response.context["formulaire_demande"].selection_client)
        self.assertContains(response, "Envoyer une demande de campagne écran")
        self.assertNotContains(response, "Client existant")

        response = self.client.post(reverse("demande_ecran_simulation"), {
            "configuration": response.context["resultats"]["configuration_demande"],
            "retour": response.context["simulation_url"],
            "nom_contact": "Contact public",
            "societe": "Société publique",
            "email": "public-screen@example.com",
            "telephone": "70000001",
            "nom_campagne": "Campagne publique écran",
            "message": "Merci de vérifier les écrans.",
        })

        self.assertEqual(response.status_code, 302)
        demande = DemandeReservation.objects.get(email="public-screen@example.com")
        self.assertEqual(demande.statut, DemandeReservation.STATUT_NOUVELLE)
        self.assertEqual(demande.date_debut_souhaitee, self.date_debut)
        self.assertEqual(demande.configuration_ecran["frequence"], 120)
        self.assertEqual(list(demande.supports_souhaites.all()), [self.support])

    def test_staff_selects_existing_client_without_retyping_contact_details(self):
        self.client.force_login(self.staff)
        simulation = self.client.get(reverse("simulation_ecran"), {
            "duree_passage": "10",
            "date_debut": self.date_debut.isoformat(),
            "nb_jours": "2",
            "frequence": "120",
            "tranches_horaires": "08:00-20:00",
            "ecrans": [str(self.support.pk)],
        })

        self.assertEqual(simulation.status_code, 200)
        self.assertTrue(simulation.context["formulaire_demande"].selection_client)
        self.assertContains(simulation, "Client existant")
        self.assertNotContains(simulation, 'name="nom_contact"')

        response = self.client.post(reverse("demande_ecran_simulation"), {
            "configuration": simulation.context["resultats"]["configuration_demande"],
            "retour": simulation.context["simulation_url"],
            "client": str(self.client_obj.pk),
            "nom_campagne": "Campagne écran du client local",
        })

        self.assertEqual(response.status_code, 302)
        demande = DemandeReservation.objects.get(nom_campagne="Campagne écran du client local")
        self.assertEqual(demande.client, self.client_obj)
        self.assertEqual(demande.societe, self.client_obj.nom)
        self.assertEqual(demande.email, self.client_obj.email)
        self.assertEqual(demande.telephone, self.client_obj.telephone)

    def test_invalid_signed_screen_configuration_shows_validation_reason(self):
        from django.core import signing

        response = self.client.post(reverse("demande_ecran_simulation"), {
            "configuration": signing.dumps(
                {"invalid": True},
                salt="campaigns.demande_ecran_simulation",
            ),
            "retour": reverse("simulation_ecran"),
            "nom_contact": "Contact public",
            "societe": "Société publique",
            "email": "invalid-screen@example.com",
            "telephone": "70000002",
        }, follow=True)

        self.assertContains(response, "Période de diffusion invalide.")
        self.assertFalse(DemandeReservation.objects.filter(email="invalid-screen@example.com").exists())

    def test_existing_campaign_does_not_make_screen_unavailable_if_capacity_remains(self):
        EcranNumerique.objects.create(support=self.support)
        campagne_existante = Campagne.objects.create(
            client=self.client_obj,
            nom="Campagne écran déjà planifiée",
            type_support=Support.TYPE_ECRAN,
            date_debut=self.date_debut,
            date_fin=self.date_fin,
            statut=Campagne.STATUT_A_VENIR,
            duree_passage=10,
            frequence=120,
            tranches_horaires="08:00-20:00",
        )
        LigneCampagne.objects.create(campagne=campagne_existante, support=self.support)

        self.client.force_login(self.staff)
        simulation = self.client.get(reverse("simulation_ecran"), {
            "duree_passage": "10",
            "date_debut": self.date_debut.isoformat(),
            "nb_jours": "2",
            "frequence": "120",
            "tranches_horaires": "08:00-20:00",
            "ecrans": [str(self.support.pk)],
        })
        self.assertEqual(simulation.status_code, 200)
        self.assertIsNotNone(simulation.context["resultats"])

        response = self.client.post(reverse("demande_ecran_simulation"), {
            "configuration": simulation.context["resultats"]["configuration_demande"],
            "retour": simulation.context["simulation_url"],
            "client": str(self.client_obj.pk),
            "nom_campagne": "Nouvelle demande écran disponible",
        })
        self.assertEqual(response.status_code, 302)
        demande = DemandeReservation.objects.get(nom_campagne="Nouvelle demande écran disponible")
        self.assertEqual(demande.client, self.client_obj)
        self.assertEqual(list(demande.supports_souhaites.all()), [self.support])

        creation = self.client.post(
            f"{reverse('campagne_create')}?demande={demande.uuid}",
            {
                "demande_uuid": str(demande.uuid),
                "nom": "Nouvelle campagne écran disponible",
                "prix_global": "25000",
            },
        )
        self.assertEqual(creation.status_code, 302)
        self.assertTrue(Campagne.objects.filter(nom="Nouvelle campagne écran disponible").exists())

    def test_request_is_rejected_when_existing_campaigns_saturate_screen(self):
        EcranNumerique.objects.create(support=self.support)
        for index in range(5):
            campagne_existante = Campagne.objects.create(
                client=self.client_obj,
                nom=f"Campagne écran saturée {index}",
                type_support=Support.TYPE_ECRAN,
                date_debut=self.date_debut,
                date_fin=self.date_fin,
                statut=Campagne.STATUT_A_VENIR,
                duree_passage=20,
                frequence=60,
                tranches_horaires="08:00-20:00",
            )
            LigneCampagne.objects.create(campagne=campagne_existante, support=self.support)

        simulation = self.client.get(reverse("simulation_ecran"), {
            "duree_passage": "10",
            "date_debut": self.date_debut.isoformat(),
            "nb_jours": "2",
            "frequence": "120",
            "tranches_horaires": "08:00-20:00",
            "ecrans": [str(self.support.pk)],
        })
        self.assertEqual(simulation.status_code, 200)

        response = self.client.post(reverse("demande_ecran_simulation"), {
            "configuration": simulation.context["resultats"]["configuration_demande"],
            "retour": simulation.context["simulation_url"],
            "nom_contact": "Contact public",
            "societe": "Société publique",
            "email": "saturated-screen@example.com",
            "telephone": "70000004",
        }, follow=True)

        self.assertContains(response, "n’a pas assez de capacité")
        self.assertFalse(DemandeReservation.objects.filter(email="saturated-screen@example.com").exists())

    def test_staff_creates_screen_campaign_from_demand_using_global_price(self):
        demande = self.create_screen_demand(additional_block=True)
        self.client.force_login(self.staff)

        detail = self.client.get(
            reverse("demande_detail", kwargs={"uuid": demande.uuid}),
            follow=True,
        )
        self.assertContains(detail, "Examiner et créer la campagne")

        create_url = f"{reverse('campagne_create')}?demande={demande.uuid}"
        form_response = self.client.get(create_url)
        self.assertEqual(form_response.status_code, 200)
        self.assertEqual(form_response.context["form"].initial["type_support"], "ecran")
        self.assertContains(form_response, "Forfait global de la campagne")

        invalid_response = self.client.post(create_url, {
            "demande_uuid": str(demande.uuid),
            "nom": "Campagne écran sans tarification",
        })
        self.assertEqual(invalid_response.status_code, 200)
        self.assertContains(invalid_response, "Choisissez soit un forfait global")
        self.assertFalse(Campagne.objects.filter(nom="Campagne écran sans tarification").exists())

        response = self.client.post(create_url, {
            "demande_uuid": str(demande.uuid),
            "nom": "Campagne écran globale",
            "prix_global": "25000",
        })

        self.assertEqual(response.status_code, 302)
        campagne = Campagne.objects.get(nom="Campagne écran globale")
        demande.refresh_from_db()
        self.assertEqual(demande.campagne_id, campagne.pk)
        self.assertEqual(campagne.type_support, Support.TYPE_ECRAN)
        self.assertEqual(campagne.prix_global, Decimal("25000.00"))
        self.assertEqual(campagne.prix, Decimal("0.00"))
        self.assertEqual(campagne.prix_affichage, Decimal("0.00"))
        self.assertEqual(campagne.prix_impression, Decimal("0.00"))
        self.assertEqual(campagne.montant_total(), Decimal("25000.00"))
        self.assertEqual(campagne.montant_total_affichage(), Decimal("0.00"))
        self.assertEqual(campagne.montant_total_impression(), Decimal("0.00"))
        campagne.exploitation = None
        campagne.save(update_fields=["exploitation"])
        detail_response = self.client.get(reverse("campagne_detail", kwargs={"pk": campagne.pk}))
        self.assertContains(detail_response, "Inclus dans le forfait global")
        self.assertNotContains(detail_response, "Prix unit. / spot")
        lignes = list(LigneCampagne.objects.filter(campagne=campagne, support=self.support).order_by("date_debut"))
        self.assertEqual(len(lignes), 2)
        self.assertEqual(lignes[0].duree_passage, 10)
        self.assertEqual(lignes[0].frequence, 120)
        self.assertEqual(lignes[0].tranches_horaires, "08:00-20:00")
        self.assertEqual(lignes[1].date_debut, self.date_fin + datetime.timedelta(days=1))
        self.assertEqual(lignes[1].frequence, 300)
        self.assertEqual(lignes[1].tranches_horaires, "09:00-17:00")

    def test_contract_campaign_counts_upcoming_screen_spots_against_quota(self):
        contrat = Contrat.objects.create(
            client=self.client_obj,
            nom="Contrat écran",
            date_debut=self.date_debut - datetime.timedelta(days=1),
            date_fin=self.date_fin + datetime.timedelta(days=1),
            nb_spots=100000,
        )
        demande = self.create_screen_demand()
        self.client.force_login(self.staff)
        create_url = f"{reverse('campagne_create')}?demande={demande.uuid}"

        invalid_response = self.client.post(create_url, {
            "demande_uuid": str(demande.uuid),
            "nom": "Campagne écran double tarif",
            "contrat": str(contrat.pk),
            "prix_global": "1000",
        })
        self.assertEqual(invalid_response.status_code, 200)
        self.assertContains(invalid_response, "Choisissez soit un forfait global")
        self.assertFalse(Campagne.objects.filter(nom="Campagne écran double tarif").exists())

        response = self.client.post(create_url, {
            "demande_uuid": str(demande.uuid),
            "nom": "Campagne écran sous contrat",
            "contrat": str(contrat.pk),
        })

        self.assertEqual(response.status_code, 302)
        campagne = Campagne.objects.get(nom="Campagne écran sous contrat")
        contrat.refresh_from_db()
        self.assertEqual(campagne.contrat_id, contrat.pk)
        self.assertIsNone(campagne.prix_global)
        self.assertGreater(campagne.calculer_nombre_spots(), 0)
        self.assertEqual(contrat.spots_utilises(), campagne.calculer_nombre_spots())
        campagne.exploitation = None
        campagne.save(update_fields=["exploitation"])
        detail_response = self.client.get(reverse("campagne_detail", kwargs={"pk": campagne.pk}))
        self.assertContains(detail_response, "Spots imputés au contrat")
        self.assertNotContains(detail_response, "Prix unit. / spot")

        campagne.prix = Decimal("100.00")
        campagne.save(update_fields=["prix"])
        legacy_detail_response = self.client.get(reverse("campagne_detail", kwargs={"pk": campagne.pk}))
        self.assertContains(legacy_detail_response, "Prix unit. / spot")
