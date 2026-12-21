import datetime
from decimal import Decimal
from urllib.parse import parse_qs, urlsplit

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from campaigns.models import Campagne, Client as ClientModel, Contrat, DemandeReservation, LigneCampagne
from inventory.models import Support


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

    def get_edit_simulation(
        self,
        demande,
        support=None,
        days=3,
        chiffre_affaires_cible=None,
        prix_unitaire_spot=None,
    ):
        support = support or self.support
        params = {
            "modifier_demande": str(demande.uuid),
            "duree_passage": "15",
            "date_debut": self.date_debut.isoformat(),
            "nb_jours": str(days),
            "frequence": "180",
            "tranches_horaires": "09:00-18:00",
            "nombre_visuels": "2",
            "ecrans": [str(support.pk)],
        }
        if chiffre_affaires_cible is not None and prix_unitaire_spot is not None:
            params.update({
                "chiffre_affaires_cible": chiffre_affaires_cible,
                "prix_unitaire_spot": prix_unitaire_spot,
                "scenario_applique": "1",
            })
        response = self.client.get(reverse("simulation_ecran"), params)
        self.assertEqual(response.status_code, 200)
        return response

    def submit_edit_simulation(self, demande, simulation):
        return self.client.post(reverse("demande_ecran_simulation"), {
            "modifier_demande": str(demande.uuid),
            "configuration": simulation.context["resultats"]["configuration_demande"],
            "retour": simulation.context["simulation_url"],
            "client": str(self.client_obj.pk),
            "nom_campagne": "Projet écran modifié",
            "message": "Configuration mise à jour",
        })

    def create_overlapping_screen_campaign(self):
        campagne = Campagne.objects.create(
            client=self.client_obj,
            nom="Campagne écran déjà programmée",
            type_support=Support.TYPE_ECRAN,
            date_debut=self.date_debut,
            date_fin=self.date_fin,
            statut=Campagne.STATUT_A_VENIR,
        )
        LigneCampagne.objects.create(
            campagne=campagne,
            support=self.support,
            date_debut=self.date_debut,
            date_fin=self.date_fin,
            duree_passage=10,
            frequence=120,
            tranches_horaires="08:00-20:00",
        )
        return campagne

    def test_new_simulator_defaults_only_to_one_hundred_per_spot(self):
        response = self.client.get(reverse("simulation_ecran"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.context["form"]["chiffre_affaires_cible"].value(),
            None,
        )
        self.assertEqual(
            response.context["form"]["prix_unitaire_spot"].value(),
            Decimal("100"),
        )
        self.assertIsNone(response.context["form"]["nb_spots_cible_total"].value())
        self.assertEqual(
            response.context["form"]["mode_chiffre_affaires"].value(),
            "estime",
        )

    def test_screen_demand_can_be_saved_with_only_one_pricing_amount(self):
        self.client.force_login(self.staff)
        base_params = {
            "duree_passage": "10",
            "date_debut": self.date_debut.isoformat(),
            "nb_jours": "2",
            "frequence": "120",
            "tranches_horaires": "08:00-20:00",
            "ecrans": [str(self.support.pk)],
            "scenario_applique": "1",
        }

        for suffix, pricing_params in (
            ("target-only", {"chiffre_affaires_cible": "6000"}),
            ("unit-only", {"prix_unitaire_spot": "100"}),
        ):
            with self.subTest(suffix=suffix):
                simulation_params = {**base_params, **pricing_params}
                simulation = self.client.get(
                    reverse("simulation_ecran"),
                    simulation_params,
                )
                self.assertEqual(simulation.status_code, 200)
                self.assertTrue(simulation.context["form"].is_valid())
                self.assertIsNotNone(simulation.context["resultats"])

                response = self.client.post(reverse("demande_ecran_simulation"), {
                    "configuration": simulation.context["resultats"]["configuration_demande"],
                    "retour": simulation.context["simulation_url"],
                    "client": str(self.client_obj.pk),
                    "nom_campagne": f"Campagne {suffix}",
                })

                demande = DemandeReservation.objects.get(nom_campagne=f"Campagne {suffix}")
                self.assertRedirects(
                    response,
                    reverse("demande_detail", kwargs={"uuid": demande.uuid}),
                    fetch_redirect_response=False,
                )
                if suffix == "target-only":
                    self.assertEqual(
                        Decimal(demande.configuration_ecran["chiffre_affaires_cible"]),
                        Decimal("6000"),
                    )
                    self.assertNotIn("prix_unitaire_spot", demande.configuration_ecran)
                else:
                    self.assertNotIn("chiffre_affaires_cible", demande.configuration_ecran)
                    self.assertEqual(
                        Decimal(demande.configuration_ecran["prix_unitaire_spot"]),
                        Decimal("100"),
                    )
                    self.assertEqual(
                        Decimal(demande.configuration_ecran["chiffre_affaires_estime"]),
                        Decimal("100") * simulation.context["resultats"]["spots_total_tous"],
                    )

    def test_simulator_calculates_revenue_from_unit_price_and_spot_objective(self):
        response = self.client.get(reverse("simulation_ecran"), {
            "duree_passage": "10",
            "date_debut": self.date_debut.isoformat(),
            "nb_jours": "2",
            "frequence": "120",
            "tranches_horaires": "08:00-20:00",
            "ecrans": [str(self.support.pk)],
            "prix_unitaire_spot": "100",
            "nb_spots_cible_total": "500",
            "scenario_applique": "1",
        })

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].is_valid())
        self.assertEqual(
            response.context["form"].cleaned_data["chiffre_affaires_cible"],
            Decimal("50000"),
        )
        self.assertIsNotNone(response.context["resultats"])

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
            "chiffre_affaires_cible": "6000",
            "prix_unitaire_spot": "12.5",
            "scenario_applique": "1",
        })

        self.assertEqual(response.status_code, 200)
        self.assertIsNotNone(response.context["resultats"])
        spots_total = response.context["resultats"]["spots_total_tous"]
        self.assertFalse(response.context["formulaire_demande"].selection_client)
        self.assertContains(response, "Envoyer une demande de campagne écran")
        self.assertContains(response, "Chiffre d’affaires cible")
        self.assertContains(response, "Prix unitaire par spot")
        self.assertContains(response, "Chiffre d’affaires estimé")
        self.assertEqual(response.context["form"].cleaned_data["nb_spots_cible_total"], 480)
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

        demande = DemandeReservation.objects.get(email="public-screen@example.com")
        self.assertRedirects(
            response,
            reverse("portail:confirmation", kwargs={"uuid": demande.uuid}),
            fetch_redirect_response=False,
        )
        self.assertEqual(demande.statut, DemandeReservation.STATUT_NOUVELLE)
        self.assertEqual(demande.date_debut_souhaitee, self.date_debut)
        self.assertEqual(demande.configuration_ecran["frequence"], 120)
        self.assertEqual(
            Decimal(demande.configuration_ecran["chiffre_affaires_cible"]),
            Decimal("6000"),
        )
        self.assertEqual(
            Decimal(demande.configuration_ecran["chiffre_affaires_estime"]),
            Decimal("12.50") * spots_total,
        )
        self.assertEqual(demande.configuration_ecran["objectif_total_spots"], 480)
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
        self.assertContains(simulation, 'data-search-placeholder="Rechercher un client..."')
        self.assertNotContains(simulation, 'name="nom_contact"')

        self.create_overlapping_screen_campaign()
        response = self.client.post(reverse("demande_ecran_simulation"), {
            "configuration": simulation.context["resultats"]["configuration_demande"],
            "retour": simulation.context["simulation_url"],
            "client": str(self.client_obj.pk),
            "nom_campagne": "Campagne écran du client local",
        })

        demande = DemandeReservation.objects.get(nom_campagne="Campagne écran du client local")
        self.assertRedirects(
            response,
            reverse("demande_detail", kwargs={"uuid": demande.uuid}),
            fetch_redirect_response=False,
        )
        self.assertEqual(demande.client, self.client_obj)
        self.assertEqual(demande.societe, self.client_obj.nom)
        self.assertEqual(demande.email, self.client_obj.email)
        self.assertEqual(demande.telephone, self.client_obj.telephone)

    def test_staff_can_select_contract_in_simulator_and_prefill_screen_campaign(self):
        self.client.force_login(self.staff)
        contrat = Contrat.objects.create(
            client=self.client_obj,
            nom="Contrat écran facultatif",
            date_debut=self.date_debut - datetime.timedelta(days=1),
            date_fin=self.date_fin + datetime.timedelta(days=1),
            nb_spots=100000,
        )
        simulation = self.client.get(reverse("simulation_ecran"), {
            "duree_passage": "10",
            "date_debut": self.date_debut.isoformat(),
            "nb_jours": "2",
            "frequence": "120",
            "tranches_horaires": "08:00-20:00",
            "ecrans": [str(self.support.pk)],
            "scenario_applique": "1",
            "chiffre_affaires_cible": "100000",
        })

        self.assertEqual(simulation.status_code, 200)
        self.assertIsNotNone(simulation.context["resultats"])
        self.assertTrue(simulation.context["formulaire_demande"].selection_client)
        self.assertContains(simulation, "Contrat associé (facultatif)")
        demande_response = self.client.post(reverse("demande_ecran_simulation"), {
            "configuration": simulation.context["resultats"]["configuration_demande"],
            "retour": simulation.context["simulation_url"],
            "client": str(self.client_obj.pk),
            "contrat": str(contrat.pk),
            "nom_campagne": "Projet écran sous contrat",
        })

        demande = DemandeReservation.objects.get(nom_campagne="Projet écran sous contrat")
        self.assertRedirects(
            demande_response,
            reverse("demande_detail", kwargs={"uuid": demande.uuid}),
            fetch_redirect_response=False,
        )
        self.assertEqual(demande.configuration_ecran["contrat_id"], contrat.pk)
        self.assertNotIn("chiffre_affaires_cible", demande.configuration_ecran)
        self.assertNotIn("prix_unitaire_spot", demande.configuration_ecran)
        dossier = self.client.get(
            reverse("demande_detail", kwargs={"uuid": demande.uuid}),
            follow=True,
        )
        nombre_spots_demande = demande.configuration_ecran["nombre_spots"]
        nombre_spots_formate = f"{nombre_spots_demande:,}".replace(",", " ")
        self.assertContains(dossier, "Contrat sélectionné")
        self.assertContains(dossier, contrat.reference)
        self.assertContains(dossier, "Nombre de spots")
        self.assertContains(dossier, f"{nombre_spots_formate} spots")
        self.assertNotContains(dossier, "100 000 spots")
        dossier_prix = self.client.get(
            reverse("exploitation_dossier_prix", kwargs={"pk": demande.exploitation.pk}),
        )
        self.assertContains(dossier_prix, "Contrat écran facultatif")
        self.assertContains(dossier_prix, f"{nombre_spots_formate} spots")

        create_url = f"{reverse('campagne_create')}?demande={demande.uuid}"
        campaign_form = self.client.get(create_url)
        self.assertEqual(campaign_form.status_code, 200)
        self.assertEqual(campaign_form.context["form"].initial["contrat"], contrat.pk)
        self.assertIsNone(campaign_form.context["form"].initial["prix"])
        self.assertIsNone(campaign_form.context["form"].initial["prix_global"])

        create_response = self.client.post(create_url, {
            "demande_uuid": str(demande.uuid),
            "nom": "Campagne liée au contrat écran",
            "contrat": str(contrat.pk),
        })
        self.assertEqual(create_response.status_code, 302)
        campagne = Campagne.objects.get(nom="Campagne liée au contrat écran")
        self.assertEqual(campagne.contrat_id, contrat.pk)
        self.assertIsNone(campagne.prix_global)
        self.assertEqual(campagne.prix, Decimal("0.00"))

    def test_staff_opens_screen_demand_editing_in_the_simulator(self):
        demande = self.create_screen_demand()
        self.client.force_login(self.staff)

        response = self.client.get(reverse("demande_modifier", kwargs={"uuid": demande.uuid}))

        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("simulation_ecran"), response["Location"])
        self.assertIn(f"modifier_demande={demande.uuid}", response["Location"])
        self.assertIn(f"ecrans={self.support.pk}", response["Location"])

    def test_editing_target_revenue_does_not_change_the_simulated_spot_objective(self):
        demande = self.create_screen_demand()
        demande.configuration_ecran.update({
            "prix_global": "10000",
            "chiffre_affaires_cible": "10000",
            "prix_unitaire_spot": "100",
            "mode_chiffre_affaires": "cible",
        })
        campagne = Campagne.objects.create(
            client=self.client_obj,
            nom=demande.nom_campagne,
            type_support=Support.TYPE_ECRAN,
            date_debut=self.date_debut,
            date_fin=self.date_fin,
            duree_passage=10,
            frequence=120,
            nombre_visuels=1,
            tranches_horaires="08:00-20:00",
            statut=Campagne.STATUT_A_VENIR,
            prix_global=Decimal("10000"),
        )
        LigneCampagne.objects.create(
            campagne=campagne,
            support=self.support,
            date_debut=self.date_debut,
            date_fin=self.date_fin,
            duree_passage=10,
            frequence=120,
            tranches_horaires="08:00-20:00",
        )
        demande.campagne = campagne
        demande.statut = DemandeReservation.STATUT_VALIDEE
        demande.save(update_fields=["campagne", "statut", "configuration_ecran"])
        self.client.force_login(self.staff)

        edit_response = self.client.get(
            reverse("demande_modifier", kwargs={"uuid": demande.uuid})
        )
        self.assertEqual(edit_response.status_code, 302)
        self.assertIn("chiffre_affaires_cible=10000", edit_response["Location"])
        self.assertIn("prix_unitaire_spot=100", edit_response["Location"])
        self.assertIn("mode_chiffre_affaires=cible", edit_response["Location"])
        simulation = self.client.get(f"{edit_response['Location']}&scenario_applique=1")
        self.assertEqual(simulation.status_code, 200)
        self.assertEqual(
            Decimal(str(simulation.context["form"]["chiffre_affaires_cible"].value())),
            Decimal("10000"),
        )
        self.assertEqual(
            Decimal(str(simulation.context["form"]["prix_unitaire_spot"].value())),
            Decimal("100"),
        )
        self.assertIsNone(simulation.context["form"]["nb_spots_cible_total"].value())
        self.assertNotEqual(
            simulation.context["resultats"]["spots_total_tous"],
            100,
        )

        response = self.submit_edit_simulation(demande, simulation)

        self.assertRedirects(
            response,
            reverse("demande_detail", kwargs={"uuid": demande.uuid}),
            fetch_redirect_response=False,
        )
        demande.refresh_from_db()
        campagne.refresh_from_db()
        self.assertEqual(
            Decimal(demande.configuration_ecran["prix_global"]),
            Decimal("10000"),
        )
        self.assertEqual(demande.configuration_ecran["mode_chiffre_affaires"], "cible")
        self.assertEqual(
            Decimal(demande.configuration_ecran["chiffre_affaires_cible"]),
            Decimal("10000"),
        )
        self.assertEqual(
            Decimal(demande.configuration_ecran["prix_unitaire_spot"]),
            Decimal("100"),
        )
        self.assertEqual(campagne.prix, Decimal("0.00"))
        self.assertEqual(campagne.prix_global, Decimal("10000"))

    def test_target_revenue_choice_is_saved_as_the_campaign_global_amount(self):
        self.client.force_login(self.staff)
        simulation = self.client.get(reverse("simulation_ecran"), {
            "duree_passage": "10",
            "date_debut": self.date_debut.isoformat(),
            "nb_jours": "2",
            "frequence": "120",
            "tranches_horaires": "08:00-20:00",
            "ecrans": [str(self.support.pk)],
            "chiffre_affaires_cible": "6000",
            "prix_unitaire_spot": "100",
            "mode_chiffre_affaires": "cible",
            "scenario_applique": "1",
        })

        self.assertEqual(simulation.status_code, 200)
        self.assertTrue(simulation.context["form"].is_valid())
        self.assertContains(simulation, "Retenir le chiffre d’affaires cible saisi")
        self.assertContains(simulation, 'role="switch"')
        self.assertEqual(
            simulation.content.decode().count('id="id_mode_chiffre_affaires"'),
            1,
        )
        campaign_params = parse_qs(
            urlsplit(simulation.context["resultats"]["url_creer_campagne"]).query
        )
        self.assertEqual(Decimal(campaign_params["prix_global"][0]), Decimal("6000"))
        self.assertNotIn("prix", campaign_params)
        direct_campaign_form = self.client.get(
            simulation.context["resultats"]["url_creer_campagne"]
        )
        self.assertEqual(direct_campaign_form.status_code, 200)
        self.assertEqual(
            Decimal(str(direct_campaign_form.context["form"].initial["prix_global"])),
            Decimal("6000"),
        )
        self.assertIsNone(direct_campaign_form.context["form"].initial["prix"])

        response = self.client.post(reverse("demande_ecran_simulation"), {
            "configuration": simulation.context["resultats"]["configuration_demande"],
            "retour": simulation.context["simulation_url"],
            "client": str(self.client_obj.pk),
            "nom_campagne": "Campagne au chiffre d’affaires cible",
        })
        demande = DemandeReservation.objects.get(
            nom_campagne="Campagne au chiffre d’affaires cible",
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(demande.configuration_ecran["mode_chiffre_affaires"], "cible")
        self.assertEqual(
            Decimal(demande.configuration_ecran["prix_global"]),
            Decimal("6000"),
        )

        create_url = f"{reverse('campagne_create')}?demande={demande.uuid}"
        campaign_form = self.client.get(create_url)
        self.assertEqual(campaign_form.status_code, 200)
        self.assertEqual(
            Decimal(str(campaign_form.context["form"].initial["prix_global"])),
            Decimal("6000"),
        )
        self.assertIsNone(campaign_form.context["form"].initial["prix"])

        create_response = self.client.post(create_url, {
            "demande_uuid": str(demande.uuid),
            "nom": "Campagne au chiffre d’affaires cible",
            "prix_global": "6000",
        })
        self.assertEqual(create_response.status_code, 302)
        campagne = Campagne.objects.get(nom="Campagne au chiffre d’affaires cible")
        self.assertEqual(campagne.prix_global, Decimal("6000"))
        self.assertEqual(campagne.prix, Decimal("0.00"))

    def test_demand_submission_uses_the_current_revenue_switch_value(self):
        self.client.force_login(self.staff)
        simulation = self.client.get(reverse("simulation_ecran"), {
            "duree_passage": "10",
            "date_debut": self.date_debut.isoformat(),
            "nb_jours": "2",
            "frequence": "120",
            "tranches_horaires": "08:00-20:00",
            "ecrans": [str(self.support.pk)],
            "chiffre_affaires_cible": "6000",
            "prix_unitaire_spot": "100",
            "scenario_applique": "1",
        })

        self.assertEqual(simulation.status_code, 200)
        self.assertEqual(
            simulation.context["resultats"]["mode_chiffre_affaires"],
            "estime",
        )
        self.assertContains(simulation, "Chiffre d’affaires estimé retenu")
        response = self.client.post(reverse("demande_ecran_simulation"), {
            "configuration": simulation.context["resultats"]["configuration_demande"],
            "mode_chiffre_affaires": "cible",
            "retour": simulation.context["simulation_url"],
            "client": str(self.client_obj.pk),
            "nom_campagne": "Demande avec le chiffre d’affaires cible",
        })

        demande = DemandeReservation.objects.get(
            nom_campagne="Demande avec le chiffre d’affaires cible",
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(demande.configuration_ecran["mode_chiffre_affaires"], "cible")
        self.assertEqual(
            Decimal(demande.configuration_ecran["prix_global"]),
            Decimal("6000"),
        )

    def test_target_revenue_entered_after_simulation_does_not_require_rerunning_it(self):
        self.client.force_login(self.staff)
        simulation = self.client.get(reverse("simulation_ecran"), {
            "duree_passage": "10",
            "date_debut": self.date_debut.isoformat(),
            "nb_jours": "2",
            "frequence": "120",
            "tranches_horaires": "08:00-20:00",
            "ecrans": [str(self.support.pk)],
            "scenario_applique": "1",
        })

        self.assertEqual(simulation.status_code, 200)
        self.assertTrue(simulation.context["form"].is_valid())
        nombre_spots_simulation = simulation.context["resultats"]["spots_total_tous"]
        response = self.client.post(reverse("demande_ecran_simulation"), {
            "configuration": simulation.context["resultats"]["configuration_demande"],
            "mode_chiffre_affaires": "cible",
            "chiffre_affaires_cible": "6000",
            "retour": simulation.context["simulation_url"],
            "client": str(self.client_obj.pk),
            "nom_campagne": "Demande sans relancer la simulation",
        })

        demande = DemandeReservation.objects.get(
            nom_campagne="Demande sans relancer la simulation",
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(demande.configuration_ecran["mode_chiffre_affaires"], "cible")
        self.assertEqual(
            Decimal(demande.configuration_ecran["prix_global"]),
            Decimal("6000"),
        )
        self.assertEqual(
            demande.configuration_ecran["nombre_spots"],
            nombre_spots_simulation,
        )

    def test_selected_target_revenue_can_differ_from_simulation_spot_objective(self):
        self.client.force_login(self.staff)
        simulation = self.client.get(reverse("simulation_ecran"), {
            "duree_passage": "10",
            "date_debut": self.date_debut.isoformat(),
            "nb_jours": "2",
            "frequence": "120",
            "tranches_horaires": "08:00-20:00",
            "ecrans": [str(self.support.pk)],
            "chiffre_affaires_cible": "6000",
            "prix_unitaire_spot": "100",
            "scenario_applique": "1",
        })

        self.assertEqual(simulation.status_code, 200)
        self.assertTrue(simulation.context["form"].is_valid())
        nombre_spots_simulation = simulation.context["resultats"]["spots_total_tous"]
        response = self.client.post(reverse("demande_ecran_simulation"), {
            "configuration": simulation.context["resultats"]["configuration_demande"],
            "mode_chiffre_affaires": "cible",
            "chiffre_affaires_cible": "7000",
            "retour": simulation.context["simulation_url"],
            "client": str(self.client_obj.pk),
            "nom_campagne": "Demande avec cible indépendante de l’objectif",
        })

        demande = DemandeReservation.objects.get(
            nom_campagne="Demande avec cible indépendante de l’objectif",
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(demande.configuration_ecran["mode_chiffre_affaires"], "cible")
        self.assertEqual(
            Decimal(demande.configuration_ecran["prix_global"]),
            Decimal("7000"),
        )
        self.assertEqual(
            demande.configuration_ecran["objectif_total_spots"],
            60,
        )
        self.assertEqual(
            demande.configuration_ecran["nombre_spots"],
            nombre_spots_simulation,
        )

    def test_screen_demand_detail_shows_simulator_calendar_and_impact_analysis(self):
        demande = self.create_screen_demand(additional_block=True)
        demande.configuration_ecran["prix_global"] = "42000"
        demande.save(update_fields=["configuration_ecran"])
        self.client.force_login(self.staff)

        response = self.client.get(
            reverse("demande_detail", kwargs={"uuid": demande.uuid}),
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Calendrier de diffusion")
        self.assertContains(response, "Saturation du Parc d")
        self.assertContains(response, "Bloc 1")
        self.assertContains(response, "Bloc 2")
        self.assertContains(response, "timeline-24h")
        self.assertEqual(len(response.context["resultats_ecran"]["timeline_hours"]), 24)
        self.assertEqual(response.context["resultats_ecran"]["spots_total_tous"], 816)
        self.assertEqual(len(response.context["resultats_ecran"]["details_ecrans"]), 2)
        self.assertNotContains(response, "Emplacements demandés")
        self.assertNotContains(response, "Blocage temporaire")
        self.assertContains(response, "Tarification de la campagne écran")
        self.assertContains(response, "42 000 FCFA")

    def test_demands_list_labels_screen_and_panel_requests(self):
        self.client.force_login(self.staff)
        self.create_screen_demand()
        DemandeReservation.objects.create(
            nom_contact="Contact panneau",
            societe="Client panneau",
            email="panel-list@example.com",
            telephone="70000002",
            date_debut_souhaitee=self.date_debut,
            date_fin_souhaitee=self.date_fin,
            nom_campagne="Demande panneau",
        )

        response = self.client.get(reverse("demandes_liste"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "dl-avatar dl-type-ecran")
        self.assertContains(response, 'aria-label="Demande écran"')
        self.assertContains(response, "dl-avatar dl-type-panneau")
        self.assertContains(response, 'aria-label="Demande panneau"')
        self.assertContains(response, "panneaux")

    def test_customer_demand_detail_hides_duplicate_screen_list(self):
        demande = self.create_screen_demand()
        client_user = get_user_model().objects.create_user(
            username="screen-flow-client",
            password="test-password",
            role="client",
        )
        self.client.force_login(client_user)

        response = self.client.get(
            reverse("demande_detail", kwargs={"uuid": demande.uuid})
        )

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Emplacements demandés")
        self.assertContains(response, "Tarification de la campagne écran")
        self.assertContains(response, "Aucun tarif n’a été saisi dans la simulation")

    def test_staff_updates_screen_demand_configuration_and_pricing_inputs(self):
        demande = self.create_screen_demand()
        second_support = Support.objects.create(
            code="SCREEN-FLOW-02",
            nom="Second écran du parcours",
            type_support=Support.TYPE_ECRAN,
            latitude=12.35,
            longitude=-1.53,
            ville="Ouagadougou",
        )
        self.client.force_login(self.staff)
        simulation = self.get_edit_simulation(
            demande,
            support=second_support,
            chiffre_affaires_cible="135000",
            prix_unitaire_spot="125",
        )

        response = self.submit_edit_simulation(demande, simulation)

        self.assertRedirects(
            response,
            reverse("demande_detail", kwargs={"uuid": demande.uuid}),
            fetch_redirect_response=False,
        )
        demande.refresh_from_db()
        self.assertEqual(demande.nom_campagne, "Projet écran modifié")
        self.assertEqual(demande.message, "Configuration mise à jour")
        self.assertEqual(demande.date_fin_souhaitee, self.date_debut + datetime.timedelta(days=2))
        self.assertEqual(demande.configuration_ecran["duree_passage"], 15)
        self.assertEqual(demande.configuration_ecran["frequence"], 180)
        self.assertEqual(demande.configuration_ecran["nombre_visuels"], 2)
        self.assertEqual(demande.configuration_ecran["nombre_spots"], 1080)
        self.assertEqual(
            Decimal(demande.configuration_ecran["chiffre_affaires_cible"]),
            Decimal("135000"),
        )
        self.assertEqual(
            Decimal(demande.configuration_ecran["prix_unitaire_spot"]),
            Decimal("125"),
        )
        self.assertEqual(demande.configuration_ecran["objectif_total_spots"], 1080)
        self.assertEqual(list(demande.supports_souhaites.all()), [second_support])
        campagne_form = self.client.get(
            f"{reverse('campagne_create')}?demande={demande.uuid}"
        )
        self.assertEqual(
            Decimal(str(campagne_form.context["form"].initial["prix"])),
            Decimal("125"),
        )
        self.assertIsNone(campagne_form.context["form"].initial["prix_global"])

    def test_simulation_unit_spot_price_estimates_revenue_and_prefills_campaign(self):
        demande = self.create_screen_demand()
        self.client.force_login(self.staff)
        simulation = self.get_edit_simulation(
            demande,
            chiffre_affaires_cible="135000",
            prix_unitaire_spot="125",
        )
        spots_total = simulation.context["resultats"]["spots_total_tous"]

        response = self.client.post(reverse("demande_ecran_simulation"), {
            "modifier_demande": str(demande.uuid),
            "configuration": simulation.context["resultats"]["configuration_demande"],
            "retour": simulation.context["simulation_url"],
            "client": str(self.client_obj.pk),
            "nom_campagne": "Campagne tarifée au spot",
        })

        self.assertRedirects(
            response,
            reverse("demande_detail", kwargs={"uuid": demande.uuid}),
            fetch_redirect_response=False,
        )
        demande.refresh_from_db()
        self.assertEqual(
            Decimal(demande.configuration_ecran["chiffre_affaires_cible"]),
            Decimal("135000"),
        )
        self.assertEqual(
            Decimal(demande.configuration_ecran["prix_unitaire_spot"]),
            Decimal("125.00"),
        )
        self.assertEqual(demande.configuration_ecran["objectif_total_spots"], 1080)
        self.assertEqual(
            Decimal(demande.configuration_ecran["chiffre_affaires_estime"]),
            Decimal("125.00") * spots_total,
        )

        direct_campaign_form = self.client.get(
            simulation.context["resultats"]["url_creer_campagne"]
        )
        self.assertEqual(
            Decimal(str(direct_campaign_form.context["form"].initial["prix"])),
            Decimal("125"),
        )

        detail = self.client.get(
            reverse("demande_detail", kwargs={"uuid": demande.uuid}),
            follow=True,
        )
        self.assertContains(detail, "Prix unitaire par spot")
        self.assertContains(
            detail,
            f"{format(spots_total * 125, ',').replace(',', ' ')} FCFA",
        )

        create_url = f"{reverse('campagne_create')}?demande={demande.uuid}"
        campaign_form = self.client.get(create_url)
        self.assertEqual(
            Decimal(str(campaign_form.context["form"].initial["prix"])),
            Decimal("125.00"),
        )
        create_response = self.client.post(create_url, {
            "demande_uuid": str(demande.uuid),
            "nom": "Campagne écran au spot",
            "prix": "125",
        })
        self.assertEqual(create_response.status_code, 302)
        campagne = Campagne.objects.get(nom="Campagne écran au spot")
        self.assertEqual(campagne.prix, Decimal("125.00"))
        self.assertIsNone(campagne.prix_global)
        self.assertEqual(campagne.montant_total(), Decimal("125.00") * spots_total)
        campagne_detail = self.client.get(
            reverse("demande_detail", kwargs={"uuid": demande.uuid}),
            follow=True,
        )
        self.assertContains(campagne_detail, "Prix unitaire par spot")
        self.assertContains(
            campagne_detail,
            f"{format(spots_total * 125, ',').replace(',', ' ')} FCFA",
        )

    def test_staff_edit_synchronizes_upcoming_screen_campaign_and_its_lines(self):
        demande = self.create_screen_demand()
        campagne = Campagne.objects.create(
            client=self.client_obj,
            nom=demande.nom_campagne,
            type_support=Support.TYPE_ECRAN,
            date_debut=self.date_debut,
            date_fin=self.date_fin,
            duree_passage=10,
            frequence=120,
            nombre_visuels=1,
            tranches_horaires="08:00-20:00",
            statut=Campagne.STATUT_A_VENIR,
            prix_global=Decimal("10000"),
        )
        LigneCampagne.objects.create(
            campagne=campagne,
            support=self.support,
            date_debut=self.date_debut,
            date_fin=self.date_fin,
            duree_passage=10,
            frequence=120,
            tranches_horaires="08:00-20:00",
        )
        demande.campagne = campagne
        demande.statut = DemandeReservation.STATUT_VALIDEE
        demande.save(update_fields=["campagne", "statut"])
        second_support = Support.objects.create(
            code="SCREEN-FLOW-03",
            nom="Écran synchronisé",
            type_support=Support.TYPE_ECRAN,
            latitude=12.36,
            longitude=-1.54,
            ville="Ouagadougou",
        )
        self.client.force_login(self.staff)
        simulation = self.get_edit_simulation(
            demande,
            support=second_support,
            chiffre_affaires_cible="135000",
            prix_unitaire_spot="125",
        )

        response = self.submit_edit_simulation(demande, simulation)

        self.assertRedirects(
            response,
            reverse("demande_detail", kwargs={"uuid": demande.uuid}),
            fetch_redirect_response=False,
        )
        campagne.refresh_from_db()
        self.assertEqual(campagne.nom, "Projet écran modifié")
        self.assertEqual(campagne.date_fin, self.date_debut + datetime.timedelta(days=2))
        self.assertEqual(campagne.duree_passage, 15)
        self.assertEqual(campagne.frequence, 180)
        self.assertEqual(campagne.nombre_visuels, 2)
        self.assertEqual(campagne.tranches_horaires, "09:00-18:00")
        self.assertIsNone(campagne.prix_global)
        self.assertEqual(campagne.prix, Decimal("125.00"))
        lignes = list(campagne.lignes.all())
        self.assertEqual(len(lignes), 1)
        self.assertEqual(lignes[0].support, second_support)
        self.assertEqual(lignes[0].date_fin, self.date_debut + datetime.timedelta(days=2))

    def test_simulator_can_attach_contract_to_existing_screen_campaign(self):
        self.client.force_login(self.staff)
        demande = self.create_screen_demand()
        campagne = Campagne.objects.create(
            client=self.client_obj,
            nom=demande.nom_campagne,
            type_support=Support.TYPE_ECRAN,
            date_debut=self.date_debut,
            date_fin=self.date_fin,
            duree_passage=10,
            frequence=120,
            nombre_visuels=1,
            tranches_horaires="08:00-20:00",
            statut=Campagne.STATUT_A_VENIR,
            prix=Decimal("100"),
        )
        LigneCampagne.objects.create(
            campagne=campagne,
            support=self.support,
            date_debut=self.date_debut,
            date_fin=self.date_fin,
            duree_passage=10,
            frequence=120,
            tranches_horaires="08:00-20:00",
        )
        demande.campagne = campagne
        demande.statut = DemandeReservation.STATUT_VALIDEE
        demande.save(update_fields=["campagne", "statut"])
        contrat = Contrat.objects.create(
            client=self.client_obj,
            nom="Contrat écran synchronisé",
            date_debut=self.date_debut - datetime.timedelta(days=1),
            date_fin=self.date_fin + datetime.timedelta(days=2),
            nb_spots=100000,
        )
        simulation = self.get_edit_simulation(demande)

        response = self.client.post(reverse("demande_ecran_simulation"), {
            "modifier_demande": str(demande.uuid),
            "configuration": simulation.context["resultats"]["configuration_demande"],
            "retour": simulation.context["simulation_url"],
            "client": str(self.client_obj.pk),
            "contrat": str(contrat.pk),
            "nom_campagne": demande.nom_campagne,
        })

        self.assertRedirects(
            response,
            reverse("demande_detail", kwargs={"uuid": demande.uuid}),
            fetch_redirect_response=False,
        )
        demande.refresh_from_db()
        campagne.refresh_from_db()
        self.assertEqual(demande.configuration_ecran["contrat_id"], contrat.pk)
        self.assertEqual(campagne.contrat_id, contrat.pk)
        self.assertIsNone(campagne.prix_global)
        self.assertEqual(campagne.prix, Decimal("0.00"))

    def test_staff_cannot_edit_demand_after_linked_campaign_has_started(self):
        demande = self.create_screen_demand()
        campagne = Campagne.objects.create(
            client=self.client_obj,
            nom=demande.nom_campagne,
            type_support=Support.TYPE_ECRAN,
            date_debut=self.date_debut,
            date_fin=self.date_fin,
            statut=Campagne.STATUT_EN_COURS,
        )
        demande.campagne = campagne
        demande.statut = DemandeReservation.STATUT_VALIDEE
        demande.save(update_fields=["campagne", "statut"])
        self.client.force_login(self.staff)

        response = self.client.get(
            reverse("demande_modifier", kwargs={"uuid": demande.uuid}),
            follow=True,
        )

        self.assertContains(response, "La campagne écran est déjà lancée")
        demande.refresh_from_db()
        self.assertEqual(demande.nom_campagne, "Campagne écran demandée")

    def test_simulation_keeps_overlapping_screen_in_operational_screen_pool(self):
        self.create_overlapping_screen_campaign()

        response = self.client.get(reverse("simulation_ecran"), {
            "duree_passage": "10",
            "date_debut": self.date_debut.isoformat(),
            "nb_jours": "2",
            "frequence": "120",
            "tranches_horaires": "08:00-20:00",
            "nb_ecrans_cible": "1",
        })

        self.assertEqual(response.status_code, 200)
        self.assertIsNotNone(response.context["resultats"])
        self.assertEqual(response.context["resultats"]["nb_ecrans"], 1)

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

    def test_staff_creates_screen_campaign_from_demand_using_global_price(self):
        demande = self.create_screen_demand(additional_block=True)
        self.client.force_login(self.staff)
        self.create_overlapping_screen_campaign()

        detail = self.client.get(
            reverse("demande_detail", kwargs={"uuid": demande.uuid}),
            follow=True,
        )
        self.assertContains(detail, "Examiner et créer la campagne")

        create_url = f"{reverse('campagne_create')}?demande={demande.uuid}"
        form_response = self.client.get(create_url)
        self.assertEqual(form_response.status_code, 200)
        self.assertEqual(form_response.context["form"].initial["type_support"], "ecran")
        self.assertContains(form_response, "Chiffre d’affaires global (FCFA)")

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

    def test_screen_exploitation_parcours_contains_only_request_campaign_and_proof(self):
        demande = self.create_screen_demand()
        self.client.force_login(self.staff)

        exploitation_id = demande.exploitation.pk
        dossier_url = reverse("exploitation_detail", kwargs={"pk": exploitation_id})
        demande_page = self.client.get(dossier_url)
        self.assertEqual(
            [jalon["code"] for jalon in demande_page.context["jalons"]],
            ["demande", "campagne", "pige"],
        )
        self.assertContains(demande_page, 'style="--dr-step-columns: 3;"')
        self.assertNotContains(demande_page, 'id="reservations"')
        self.assertNotContains(demande_page, "Prix unitaire")
        self.assertNotContains(demande_page, 'class="dr-price-label">Impression')
        self.assertNotContains(demande_page, 'class="dr-price-label">Pose')
        self.assertNotContains(demande_page, "Emplacements demandés")
        self.assertNotContains(demande_page, "Blocage temporaire")
        self.assertContains(demande_page, "Tarification de la campagne écran")
        self.assertContains(demande_page, "Modifier la demande")
        rendered_page = demande_page.content.decode()
        self.assertLess(
            rendered_page.index("<strong>Campagne</strong>"),
            rendered_page.index("Examiner et créer la campagne"),
        )
        self.assertLess(
            rendered_page.index("Examiner et créer la campagne"),
            rendered_page.index("<strong>Pige</strong>"),
        )
        self.assertContains(
            demande_page,
            reverse("demande_modifier", kwargs={"uuid": demande.uuid}),
            count=2,
        )

        response = self.client.post(
            f"{reverse('campagne_create')}?demande={demande.uuid}",
            {
                "demande_uuid": str(demande.uuid),
                "nom": "Campagne écran du parcours dossier",
                "prix_global": "25000",
            },
        )
        self.assertEqual(response.status_code, 302)
        campagne = Campagne.objects.get(nom="Campagne écran du parcours dossier")
        suivi_url = reverse(
            "exploitation_detail",
            kwargs={"pk": exploitation_id},
            query={"campagne": campagne.pk},
        )
        campagne_page = self.client.get(suivi_url)
        self.assertEqual(campagne_page.context["prix_client"], Decimal("25000.00"))
        self.assertEqual(
            [jalon["code"] for jalon in campagne_page.context["jalons"]],
            ["demande", "campagne", "pige"],
        )
        self.assertEqual(
            [jalon["etat"] for jalon in campagne_page.context["jalons"]],
            ["termine", "actif", "attente"],
        )
        self.assertNotContains(campagne_page, 'id="reservations"')
        self.assertNotContains(campagne_page, 'id="impression"')
        self.assertNotContains(campagne_page, "Commander une pose")
        self.assertNotContains(campagne_page, "Commander une impression")

        campagne.statut = Campagne.STATUT_TERMINEE
        campagne.save(update_fields=["statut"])
        pige_page = self.client.get(suivi_url)
        self.assertEqual(
            [jalon["etat"] for jalon in pige_page.context["jalons"]],
            ["termine", "termine", "actif"],
        )
        self.assertContains(pige_page, "Ajouter des piges")

    def test_screen_campaign_creation_action_is_hidden_when_campaign_is_already_linked(self):
        demande = self.create_screen_demand()
        campagne = self.create_overlapping_screen_campaign()
        demande.campagne = campagne
        demande.statut = DemandeReservation.STATUT_EN_COURS
        demande.save(update_fields=["campagne", "statut"])
        self.client.force_login(self.staff)

        response = self.client.get(
            reverse("exploitation_detail", kwargs={"pk": demande.exploitation.pk})
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(demande.peut_etre_traitee)
        self.assertNotContains(response, "Examiner et créer la campagne")

    def test_creating_campaign_from_linked_screen_demand_shows_clear_error(self):
        demande = self.create_screen_demand()
        campagne = self.create_overlapping_screen_campaign()
        demande.campagne = campagne
        demande.save(update_fields=["campagne"])
        self.client.force_login(self.staff)

        response = self.client.post(
            f"{reverse('campagne_create')}?demande={demande.uuid}",
            {
                "demande_uuid": str(demande.uuid),
                "nom": "Campagne écran en doublon",
                "prix_global": "25000",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Une campagne est déjà associée à cette demande.")
        self.assertFalse(Campagne.objects.filter(nom="Campagne écran en doublon").exists())

    def test_screen_exploitation_kpi_uses_estimated_revenue_before_campaign_creation(self):
        demande = self.create_screen_demand()
        demande.configuration_ecran.update({
            "nombre_spots": 8500,
            "chiffre_affaires_cible": "1000000",
            "prix_unitaire_spot": "100",
            "chiffre_affaires_estime": "850000",
        })
        demande.save(update_fields=["configuration_ecran"])
        self.client.force_login(self.staff)

        response = self.client.get(
            reverse("exploitation_detail", kwargs={"pk": demande.exploitation.pk})
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["prix_client"], Decimal("850000"))
        self.assertContains(response, "850 000 FCFA")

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
