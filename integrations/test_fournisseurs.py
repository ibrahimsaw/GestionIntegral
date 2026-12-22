import hashlib
import hmac
import time
from datetime import date
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from django.utils import timezone
from branding.models import BrandingDevis, BrandingLigne
from campaigns.models import Client, DemandeReservation, Campagne
from campaigns.exploitation_models import CommandeExploitation
from inventory.models import Maintenance, MaintenancePurchaseOrder
from campaigns.exploitation_models import Prestataire
from inventory.models import Confrere, Support
from .fournisseurs import synchroniser, rapprocher
from .api import DolibarrError
from .models import TiersSynchronise, ClientDolibarr
from .tests import CFG, RAW, TIERS


@override_settings(DOLIBARR_ENABLED=True, DOLIBARR_URL=CFG.base_url, DOLIBARR_INSTANCE=CFG.instance,
                   GI_DEMANDES_SECRET="x"*40, GI_TVA="18", DOLIBARR_API_KEY="test")
class FournisseurIntegrationTests(TestCase):
    def setUp(self):
        self.api = Mock(config=CFG, PAGE_SIZE=50)
        self.api._get.return_value = [dict(RAW, fournisseur="1", code_fournisseur="FO-1")]
        self.assertEqual(synchroniser(self.api), (1, 1))
        self.tiers = TiersSynchronise.objects.get()

    def test_sync(self):
        rapprocher(self.tiers, "nouveau")
        self.api._get.return_value[0]["phone"] = "12345678"
        synchroniser(self.api)
        tiers = TiersSynchronise.objects.get()
        self.assertEqual(tiers.telephone, "12345678")
        self.assertEqual(tiers.fournisseur.telephone, "12345678")
        self.assertFalse(tiers.fournisseur.confirmation_automatique)
        self.assertFalse(ClientDolibarr.objects.exists())

    def test_fournisseur_deux_roles_et_client(self):
        p = Prestataire.objects.create(nom="Imprimeur", telephone="ancien", ifu="ancien")
        c = Confrere.objects.get(pk=p.pk)
        client = Client.objects.create(nom="Annonceur", email="autre@example.org", telephone="11111111")
        ClientDolibarr.objects.create(client=client, source=CFG.source, dolibarr_id=42)
        self.api._get.return_value[0].update(idprof1="RCCM-42", idprof2="IFU-42")
        synchroniser(self.api)
        self.tiers.refresh_from_db()
        self.client.force_login(get_user_model().objects.create_user("gestion", role="admin"))
        url = reverse("dolibarr:fournisseurs")
        self.client.post(url, {"choix": p.pk, "tiers": self.tiers.pk,
                               "action": "associate",
                               "confirm": "1",
                               "version": self.tiers.synchronise_le.isoformat()})
        for obj in (p, c):
            obj.refresh_from_db()
            self.assertEqual((obj.rccm, obj.ifu, obj.telephone), ("RCCM-42", "IFU-42", RAW["phone"]))
        self.assertEqual(c.ville, RAW["town"])
        self.assertIn(RAW["address"], p.adresse)
        self.assertEqual((p.nom, c.nom), ("Imprimeur", "Imprimeur"))
        self.assertEqual(Confrere.objects.count(), 1)
        self.api._get.return_value[0].update(phone="76543210", idprof2="")
        synchroniser(self.api)
        for obj in (p, c, client):
            obj.refresh_from_db()
            self.assertEqual(obj.telephone, "76543210")
        self.assertEqual(p.ifu, "IFU-42")

    def test_pagination(self):
        self.api.PAGE_SIZE = 1
        with self.assertRaises(DolibarrError):
            synchroniser(self.api)
        self.assertEqual(TiersSynchronise.objects.count(), 1)

    def demande(self):
        client = Client.objects.create(nom="Client GI", email="test@example.org", telephone="12345678")
        ClientDolibarr.objects.create(client=client, source=CFG.source, dolibarr_id=42)
        return DemandeReservation.objects.create(client=client, statut="en_cours",
            date_debut_souhaitee=date(2026, 1, 1), date_fin_souhaitee=date(2026, 2, 15),
            panneau_confrere=[{"nom":"Partenaire", "format":"12m2", "nombre_faces":3}],
            prix_faces_par_format={"confrere:12m2":"1000"},
            remises_faces_par_format={"confrere:12m2":{"valeur":"10","unite":"pourcentage"}},
            frais_faces_par_format={"confrere:12m2":{"prix_affichage":"20",
                "impressions":[{"type":"bache","prix":"100","quantite":2}]}})

    def lire(self, d, delta=0):
        stamp = str(int(time.time()) + delta)
        sig = hmac.new(b"x"*40, f"{stamp}:{d.reference}".encode(), hashlib.sha256).hexdigest()
        return self.client.get(reverse("dolibarr:demande_api", args=[d.reference]), secure=True,
                               HTTP_X_GI_TIME=stamp, HTTP_X_GI_SIGNATURE=sig)

    def test_import_branding(self):
        demande = BrandingDevis.objects.create(client=self.demande().client, notes="Interne")
        BrandingLigne.objects.create(devis=demande, designation="Vinyle", quantite=2, prix_unitaire=12500)
        data = self.lire(demande).json()
        self.assertEqual(data["client_id"], 42)
        self.assertEqual(data["total_ht"], "25000")
        self.assertEqual(data["lignes"][0]["description"], "Vinyle")
        self.assertNotIn("Interne", str(data))
        self.client.force_login(get_user_model().objects.create_user("admin-branding", role="admin"))
        page = self.client.get(reverse("dolibarr:dashboard"), {"demande": demande.reference})
        self.assertContains(page, "Vinyle")
        self.assertContains(page, "TVA à saisir dans Dolibarr")
        self.assertNotIn("tva", data)
        self.assertEqual(self.lire(demande, -180).status_code, 403)
        demande.statut = "refuse"
        demande.save(update_fields=["statut"])
        self.assertEqual(self.lire(demande).status_code, 422)

    def test_fiches_impression_pose(self):
        campagne = Campagne.objects.create(client=self.demande().client, nom="Test",
            type_support="panneau", date_debut=date(2026, 1, 1), date_fin=date(2026, 1, 31))
        rapprocher(self.tiers, "nouveau")
        self.tiers.refresh_from_db()
        for nature, unite, total in [("impression", "m²", "12000.00"), ("pose", "face", "2000.00")]:
            fiche = CommandeExploitation.objects.create(campagne=campagne, nature=nature,
                prestataire=self.tiers.fournisseur)
            fiche.lignes.create(description="Prestation", quantite=2, prix_unitaire=1000,
                surface_unitaire=6, unite=unite, type_impression="vinyle" if nature == "impression" else "")
            self.assertEqual(self.lire(fiche).status_code, 422)
            fiche.emis_le = timezone.now()
            fiche.save()
            data = self.lire(fiche).json()
            self.assertEqual(data["fournisseur_id"], 42)
            self.assertNotIn("client_id", data)
            self.assertEqual(data["total_ht"], total)
            if nature == "impression":
                self.assertEqual(data["lignes"][0]["type_impression"], "vinyle")
            fiche.annulee_le = timezone.now()
            fiche.save()
            self.assertEqual(self.lire(fiche).status_code, 422)

    def test_fiche_maintenance(self):
        support = Support.objects.create(code="MAINT", nom="Support", latitude=12, longitude=-1)
        maintenance = Maintenance.objects.create(support=support, etat_apres=Support.ETAT_PANNE)
        fiche = MaintenancePurchaseOrder.objects.create(maintenance=maintenance, supplier="Test",
            lines=[dict(designation="Courroie", quantity=2, price="25.50", amount="51")], total=51)
        self.assertEqual(self.lire(fiche).status_code, 422)
        rapprocher(self.tiers, "nouveau")
        self.tiers.refresh_from_db()
        fiche.prestataire = self.tiers.fournisseur
        fiche.save()
        data = self.lire(fiche).json()
        self.assertEqual(data["total_ht"], "51.00")
        self.assertTrue(data["lignes"][0]["produit"])
        fiche.total = 55
        fiche.save()
        self.assertEqual(self.lire(fiche).status_code, 422)

    def demande_ecran(self):
        d = self.demande()
        ecrans = [Support.objects.create(nom=nom, code=nom, type_support="ecran",
                                        latitude=12, longitude=-1) for nom in ("LED1", "LED2")]
        d.supports_souhaites.set(ecrans)
        d.panneau_confrere = {}
        d.configuration_ecran = dict(supports=[s.pk for s in ecrans], nombre_spots=500,
                                     duree_passage=15, frequence=120, tranches_horaires="08:00-18:00",
                                     prix_unitaire_spot="12.50", chiffre_affaires_estime="6250.00")
        d.save()
        return d

    def test_ecran_tarif_spot_et_forfait(self):
        d = self.demande_ecran()
        data = self.lire(d).json()
        ligne, = data["lignes"]
        self.assertEqual((ligne["quantite"], ligne["pu_ht"], data["total_ht"]), (500, "12.50", "6250.00"))
        self.assertIn("LED2", ligne["description"])
        d.configuration_ecran.update(prix_global="6000.00", mode_chiffre_affaires="cible")
        d.save()
        data = self.lire(d).json()
        ligne, = data["lignes"]
        self.assertEqual((ligne["quantite"], ligne["pu_ht"], data["total_ht"]), (1, "6000.00", "6000.00"))

    def test_ecran_montant_incoherent_ou_contrat(self):
        d = self.demande_ecran()
        d.configuration_ecran["nombre_spots"] = 501
        d.save()
        self.assertEqual(self.lire(d).status_code, 422)
        d.configuration_ecran["contrat_id"] = 1
        d.save()
        self.assertContains(self.lire(d), "contrat", status_code=422)

    def test_tarifs(self):
        d = self.demande()
        r = self.lire(d)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["total_ht"], "5660.00")
        self.assertEqual(r.json()["client_id"], 42)
        self.assertEqual(len(r.json()["lignes"]), 3)
        with self.settings(GI_TVA="17,5"):
            self.assertEqual(self.lire(d).json()["tva"], "17.5")

    def test_acces(self):
        d = self.demande()
        self.assertEqual(self.lire(d, -180).status_code, 403)
        self.assertEqual(self.client.get(reverse("dolibarr:demande_api", args=[d.reference])).status_code, 403)
        d.prix_faces_par_format = {}
        d.save()
        self.assertEqual(self.lire(d).status_code, 422)
        ClientDolibarr.objects.all().delete()
        self.assertContains(self.lire(d), "Rapprochez", status_code=422)

    def test_pages(self):
        d = self.demande()
        self.client.force_login(get_user_model().objects.create_user("gi-admin", role="admin"))
        self.assertContains(self.client.get(reverse("dolibarr:dashboard"), {"demande": d.reference}), "5660.00")
        with patch("integrations.fournisseurs.DolibarrAPI", return_value=self.api):
            response = self.client.get(reverse("dolibarr:fournisseurs"), {
                "q": "FO-1", "sort": "telephone", "dir": "desc",
            })
        self.assertContains(response, "Fournisseurs Dolibarr")
        self.assertContains(response, "FO-1")
        self.assertContains(response, "bi-arrow-down-up sort-icon-idle")
        self.assertContains(response, "?q=FO-1&amp;sort=nom&amp;dir=asc")
        self.assertContains(response, "Synchroniser Dolibarr")
        self.assertContains(response, "Examiner")
        self.assertContains(response, reverse("dolibarr:fournisseur_detail", args=[self.tiers.pk]))
        self.assertNotContains(response, 'name="choix"')
        self.assertNotContains(response, "Aucun fournisseur trouvé")
        self.api.clients.return_value = [TIERS]
        with patch("integrations.views.DolibarrAPI", return_value=self.api):
            clients = self.client.get(reverse("dolibarr:clients"), {
                "sort": "id", "dir": "desc", "page": 2,
            })
        self.api.clients.assert_called_once_with(1, "id", "desc")
        self.assertContains(clients, "bi-arrow-down-up sort-icon-idle")
        self.assertContains(clients, "?sort=id&amp;dir=desc&amp;page=1")
        with patch("integrations.fournisseurs.DolibarrAPI", return_value=self.api):
            detail = self.client.get(reverse("dolibarr:fournisseur_detail", args=[self.tiers.pk]))
        self.assertContains(detail, "Examiner")
        self.assertContains(detail, "Rapprochement sécurisé")
        self.assertContains(detail, "Associer un fournisseur local")
        self.assertContains(detail, "Aucune correspondance détectée")
        self.assertContains(detail, "Rechercher un fournisseur local")
        self.assertContains(detail, 'name="choix"')
        self.assertContains(detail, "Créer un nouveau fournisseur")
        self.assertNotContains(detail, "<details")

    def test_fournisseur_candidats_et_recherche_manuelle(self):
        local = Prestataire.objects.create(
            nom=RAW["name"],
            telephone=RAW["phone"],
            email=RAW["email"],
        )
        self.client.force_login(get_user_model().objects.create_user("supplier-admin", role="admin"))
        with patch("integrations.fournisseurs.DolibarrAPI", return_value=self.api):
            detail = self.client.get(reverse("dolibarr:fournisseur_detail", args=[self.tiers.pk]))
            search = self.client.get(
                reverse("dolibarr:fournisseur_detail", args=[self.tiers.pk]),
                {"q": "Société"},
            )
        self.assertContains(detail, "Correspondances détectées")
        self.assertContains(detail, "Nom, E-mail, Téléphone")
        self.assertContains(detail, f'name="choix" value="{local.pk}"')
        self.assertContains(detail, "Création bloquée")
        self.assertContains(search, "Résultats de recherche")
        self.assertContains(search, "Recherche manuelle")

    def test_creation_fournisseur_exige_confirmation(self):
        self.client.force_login(get_user_model().objects.create_user("create-admin", role="admin"))
        url = reverse("dolibarr:fournisseurs")
        payload = {
            "action": "associate",
            "tiers": self.tiers.pk,
            "version": self.tiers.synchronise_le.isoformat(),
            "choix": "nouveau",
        }
        with patch("integrations.fournisseurs.DolibarrAPI", return_value=self.api):
            rejected = self.client.post(url, payload)
            self.assertRedirects(
                rejected,
                reverse("dolibarr:fournisseur_detail", args=[self.tiers.pk]),
                fetch_redirect_response=False,
            )
            self.assertFalse(Prestataire.objects.filter(nom=RAW["name"]).exists())
            payload["confirm"] = "1"
            response = self.client.post(url, payload)
        self.assertRedirects(
            response,
            reverse("dolibarr:fournisseur_detail", args=[self.tiers.pk]),
            fetch_redirect_response=False,
        )
        self.tiers.refresh_from_db()
        self.assertEqual(self.tiers.fournisseur.nom, RAW["name"])

    def test_synchroniser_depuis_page_fournisseurs(self):
        self.client.force_login(get_user_model().objects.create_user("sync-admin", role="admin"))
        with patch("integrations.fournisseurs.DolibarrAPI", return_value=self.api):
            response = self.client.post(reverse("dolibarr:fournisseurs"), {"action": "sync"})
        self.assertRedirects(response, reverse("dolibarr:fournisseurs"), fetch_redirect_response=False)
        self.assertContains(self.client.get(reverse("dolibarr:fournisseurs")), "FO-1")
