from dataclasses import replace, asdict
from unittest.mock import patch, Mock

from django.contrib.auth import get_user_model
from django.core import signing
from django.db import IntegrityError, transaction
from django.db.models.deletion import ProtectedError
from django.test import TestCase, SimpleTestCase, override_settings, Client as Browser
from django.urls import reverse

from campaigns.models import Client
from .api import Config, DolibarrAPI, DolibarrError, Tiers, configuration
from .models import ClientDolibarr, JournalDolibarr
from .services import apply, candidates, local_clients
from .views import SALT

CFG = Config("https://dolibarr.example", "test-api-key", "integral")
RAW = {"id": "42", "name": "Société Exemple", "client": "1", "status": "1",
       "code_client": "CU-42", "email": "contact@example.com", "phone": "+226 70 12 34 56",
       "address": "Pissy", "town": "Ouagadougou"}
TIERS = Tiers.from_json(RAW)


class APITests(SimpleTestCase):
    @override_settings(DOLIBARR_ENABLED=False)
    def test_disabled(self):
        with self.assertRaises(DolibarrError):
            configuration()

    @override_settings(DOLIBARR_ENABLED=True, DOLIBARR_URL="http://example.com",
                       DOLIBARR_API_KEY="abc", DOLIBARR_INSTANCE="integral")
    def test_https_required(self):
        with self.assertRaises(DolibarrError):
            configuration()

    @patch("integrations.api.requests.get")
    def test_api_read_headers_pagination(self, get):
        get.return_value = Mock(status_code=200)
        get.return_value.json.return_value = [RAW]
        self.assertEqual(DolibarrAPI(CFG).clients(2), [TIERS])
        args, kwargs = get.call_args
        self.assertEqual(args[0], "https://dolibarr.example/api/index.php/thirdparties")
        self.assertEqual(kwargs["params"], {"mode": 1, "limit": 50, "page": 2})
        self.assertEqual(kwargs["headers"]["DOLAPIKEY"], CFG.key)
        self.assertFalse(kwargs["allow_redirects"])
        self.assertTrue(kwargs["verify"])

    @patch("integrations.api.requests.get")
    def test_api_clients_sorting(self, get):
        get.return_value = Mock(status_code=200)
        get.return_value.json.return_value = [RAW]
        self.assertEqual(DolibarrAPI(CFG).clients(1, "nom", "desc"), [TIERS])
        self.assertEqual(get.call_args.kwargs["params"], {
            "mode": 1, "limit": 50, "page": 1,
            "sortfield": "t.nom", "sortorder": "DESC",
        })
        with self.assertRaises(DolibarrError):
            DolibarrAPI(CFG).clients(1, "nom); DROP TABLE", "desc")

    @patch("integrations.api.requests.get")
    def test_failure_no_key_or_body(self, get):
        get.return_value = Mock(status_code=403, text=CFG.key)
        with self.assertRaises(DolibarrError) as error:
            DolibarrAPI(CFG).clients()
        self.assertNotIn(CFG.key, str(error.exception))

    @patch("integrations.api.requests.get")
    def test_non_customer_rejected(self, get):
        get.return_value = Mock(status_code=200)
        get.return_value.json.return_value = dict(RAW, client="2")
        with self.assertRaises(DolibarrError):
            DolibarrAPI(CFG).client(42)

    @patch("integrations.api.requests.get")
    def test_empty_list_vs_wrong_route(self, get):
        get.return_value = Mock(status_code=404)
        get.return_value.json.return_value = {"error": {"message": "No thirdparty found"}}
        self.assertEqual(DolibarrAPI(CFG).clients(), [])
        get.return_value.json.return_value = {"error": {"message": "Not Found"}}
        with self.assertRaises(DolibarrError):
            DolibarrAPI(CFG).clients()


class ServiceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_user("operator", role="admin")

    def test_import_generates_reference_and_no_portal_account(self):
        client = apply(CFG, TIERS, self.admin, "import", type_entite="agence")
        self.assertTrue(client.reference.startswith("AGE-"))
        self.assertEqual(client.liaison_dolibarr.dolibarr_id, 42)
        self.assertFalse(get_user_model().objects.filter(client_profile=client).exists())
        with self.assertRaises(DolibarrError):
            apply(CFG, TIERS, self.admin, "import", type_entite="agence")
        self.assertEqual(Client.objects.count(), 1)

    def test_reconcile_corrects_coordinates_and_blocks_duplicate(self):
        client = Client.objects.create(nom="SOCIETE EXEMPLE", email="other@example.com", telephone="70123456")
        self.assertTrue(candidates(TIERS, local_clients()))
        with self.assertRaises(DolibarrError):
            apply(CFG, TIERS, self.admin, "import", type_entite="client")
        ref = client.reference
        apply(CFG, TIERS, self.admin, "link", local_id=client.pk)
        client.refresh_from_db()
        self.assertEqual(client.reference, ref)
        self.assertEqual(client.email, TIERS.email)
        self.assertEqual(client.nom, "SOCIETE EXEMPLE")
        self.assertEqual(apply(CFG, TIERS, self.admin, "link", local_id=client.pk).pk, client.pk)
        with self.assertRaises(DolibarrError):
            apply(CFG, replace(TIERS, id=99), self.admin, "link", local_id=client.pk)
        with self.assertRaises(ProtectedError):
            client.delete()

    def test_duplicate_remote_identity_different_id_blocks_import(self):
        apply(CFG, TIERS, self.admin, "import", type_entite="client")
        with self.assertRaises(DolibarrError):
            apply(CFG, replace(TIERS, id=44), self.admin, "import", type_entite="client")

    def test_missing_contact_fields_inactive_and_internal(self):
        imported = apply(
            CFG, replace(TIERS, email="", telephone=""), self.admin, "import",
            type_entite="client",
        )
        self.assertEqual((imported.email, imported.telephone), ("", ""))
        with self.assertRaises(DolibarrError):
            apply(CFG, replace(TIERS, statut="0"), self.admin, "import", type_entite="client")
        client = Client.get_client_interne()
        with self.assertRaises(DolibarrError):
            apply(CFG, replace(TIERS, id=43), self.admin, "link", local_id=client.pk)

    def test_invalid_optional_contact_fields_are_omitted(self):
        imported = apply(
            CFG, replace(TIERS, email="not-an-email", telephone="1" * 31),
            self.admin, "import", type_entite="client",
        )
        self.assertEqual((imported.email, imported.telephone), ("", ""))

    def test_refresh_preserves_missing_fields_and_portal(self):
        client = Client.objects.create(nom="Existing", email="other@example.com", telephone="11111111")
        user = get_user_model().objects.get(client_profile=client)
        apply(CFG, TIERS, self.admin, "link", local_id=client.pk)
        apply(CFG, replace(TIERS, telephone="87654321", email="", adresse=""), self.admin, "refresh", local_id=client.pk)
        user.refresh_from_db()
        user.save()
        client.refresh_from_db()
        user.refresh_from_db()
        self.assertEqual(client.email, TIERS.email)
        self.assertEqual(client.telephone, "87654321")
        self.assertEqual(client.adresse, TIERS.adresse)
        self.assertEqual(user.email, "other@example.com")

    def test_db_uniqueness(self):
        c1 = Client.objects.create(nom="One", email="a@example.com", telephone="11111111")
        c2 = Client.objects.create(nom="Two", email="b@example.com", telephone="22222222")
        ClientDolibarr.objects.create(client=c1, source=CFG.source, dolibarr_id=42)
        with self.assertRaises(IntegrityError), transaction.atomic():
            ClientDolibarr.objects.create(client=c2, source=CFG.source, dolibarr_id=42)


@override_settings(DOLIBARR_ENABLED=True, DOLIBARR_URL="https://dolibarr.example",
                   DOLIBARR_API_KEY="test-api-key", DOLIBARR_INSTANCE="integral")
class ViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_user("admin-role", role="admin")
        cls.staff = get_user_model().objects.create_user("staff-role", role="staff")

    def test_admin_role_and_secret_hidden(self):
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(reverse("dolibarr:dashboard")).status_code, 403)
        self.client.force_login(self.admin)
        response = self.client.get(reverse("dolibarr:dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, CFG.key)

    @patch("integrations.views.DolibarrAPI.clients", return_value=[TIERS])
    def test_list_template(self, clients):
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse("dolibarr:clients")), TIERS.nom)
        self.assertContains(
            self.client.get(reverse("dolibarr:clients")),
            "?sort=rapprochement&amp;dir=asc",
        )

    def test_bulk_clients_template_exposes_selection_and_actions(self):
        self.client.force_login(self.admin)
        with patch("integrations.views.DolibarrAPI.clients", return_value=[TIERS]):
            response = self.client.get(reverse("dolibarr:clients"))
        self.assertContains(response, 'id="dolibarr-select-all"')
        self.assertContains(response, 'name="selected_ids"')
        self.assertContains(response, 'value="link"')
        self.assertContains(response, 'value="import"')
        self.assertContains(response, 'data-bulk-status="review"')
        self.assertContains(response, 'data-bulk-status="new"')

    @patch("integrations.views.DolibarrAPI.client")
    def test_bulk_create_and_link(self, remote):
        remote.side_effect = [
            TIERS,
            replace(TIERS, id=43, nom="Nouvelle société 43", code="CU-43",
                    email="", telephone=""),
        ]
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse("dolibarr:bulk_apply"),
            {
                "action": "import",
                "confirm": "1",
                "selected_ids": ["42", "43"],
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(ClientDolibarr.objects.count(), 2)
        self.assertTrue(
            JournalDolibarr.objects.filter(
                succes=True,
                action="import",
            ).count() >= 2
        )

    @patch("integrations.views.DolibarrAPI.clients")
    def test_sort_by_reconciliation_across_remote_pages(self, clients):
        self.client.force_login(self.admin)
        local = Client.objects.create(
            nom=TIERS.nom,
            email=TIERS.email,
            telephone=TIERS.telephone,
        )
        ClientDolibarr.objects.create(client=local, source=CFG.source, dolibarr_id=TIERS.id)
        linked, candidate, new = (
            TIERS,
            replace(TIERS, id=43),
            replace(TIERS, id=44, nom="Sans correspondance", email="", telephone=""),
        )
        clients.side_effect = [[linked, candidate], [new]]

        with patch("integrations.views.DolibarrAPI.PAGE_SIZE", 2):
            ascending = self.client.get(
                reverse("dolibarr:clients"),
                {"sort": "rapprochement", "dir": "asc"},
            )
        self.assertEqual(
            [row["status_key"] for row in ascending.context["rows"]],
            ["linked", "review"],
        )
        self.assertContains(ascending, 'class="dl-row dl-row-linked"')
        self.assertContains(ascending, 'class="dl-row dl-row-review"')
        self.assertEqual(clients.call_count, 2)

        clients.reset_mock()
        clients.side_effect = [[linked, candidate], [new]]
        with patch("integrations.views.DolibarrAPI.PAGE_SIZE", 2):
            ascending_next = self.client.get(
                reverse("dolibarr:clients"),
                {"sort": "rapprochement", "dir": "asc", "page": 2},
            )
        self.assertEqual(
            [row["status_key"] for row in ascending_next.context["rows"]],
            ["new"],
        )
        self.assertContains(ascending_next, 'class="dl-row dl-row-new"')

        clients.reset_mock()
        clients.side_effect = [[linked, candidate], [new]]
        with patch("integrations.views.DolibarrAPI.PAGE_SIZE", 2):
            descending = self.client.get(
                reverse("dolibarr:clients"),
                {"sort": "rapprochement", "dir": "desc"},
            )
        self.assertEqual(
            [row["status_key"] for row in descending.context["rows"]],
            ["new", "review"],
        )
        self.assertEqual(clients.call_count, 2)

    @patch("integrations.views.DolibarrAPI.client", return_value=TIERS)
    def test_detail_post_signature_and_import(self, remote):
        self.client.force_login(self.admin)
        detail = self.client.get(reverse("dolibarr:detail", args=[42]))
        self.assertContains(detail, TIERS.nom)
        url = reverse("dolibarr:apply", args=[42])
        self.assertEqual(self.client.get(url).status_code, 405)
        self.client.post(url, {"action": "import", "type_entite": "client", "confirm": "1", "token": "invalid"})
        self.assertFalse(ClientDolibarr.objects.exists())
        self.client.post(url, {"action": "import", "type_entite": "client", "confirm": "1", "token": detail.context["token"]})
        self.assertEqual(ClientDolibarr.objects.count(), 1)
        self.assertTrue(JournalDolibarr.objects.filter(succes=True, action="import").exists())
        self.assertContains(self.client.get(reverse("dolibarr:detail", args=[42])), "Déjà lié")

    @patch("integrations.views.DolibarrAPI.client")
    def test_import_missing_coordinates_needs_only_create_button(self, remote):
        remote.return_value = replace(TIERS, telephone="", email="")
        self.client.force_login(self.admin)
        detail = self.client.get(reverse("dolibarr:detail", args=[42]))
        self.assertContains(detail, "téléphone absent, e-mail absent")
        self.assertContains(detail, "Créer et lier le compte")
        self.assertNotContains(detail, 'name="telephone"')
        self.assertNotContains(detail, 'name="email"')
        url = reverse("dolibarr:apply", args=[42])
        post_data = {
            "action": "import",
            "type_entite": "client",
            "confirm": "1",
            "token": detail.context["token"],
        }
        response = self.client.post(url, post_data)
        self.assertEqual(response.status_code, 302)
        imported = ClientDolibarr.objects.get(source=CFG.source, dolibarr_id=TIERS.id).client
        self.assertEqual(imported.type_entite, Client.TYPE_CLIENT)
        self.assertEqual((imported.telephone, imported.email), ("", ""))

    def test_csrf(self):
        browser = Browser(enforce_csrf_checks=True)
        browser.force_login(self.admin)
        response = browser.post(reverse("dolibarr:test"))
        self.assertEqual(response.status_code, 403)

    @patch("integrations.views.DolibarrAPI.client", return_value=TIERS)
    def test_force_delete_linked_account_blocked(self, remote):
        client = apply(CFG, TIERS, self.admin, "import", type_entite="client")
        self.client.force_login(self.admin)
        response = self.client.post(reverse("client_delete", args=[client.pk]), {"force_delete": "1"})
        self.assertEqual(response.status_code, 302)
        self.assertTrue(Client.objects.filter(pk=client.pk).exists())
        self.assertTrue(ClientDolibarr.objects.filter(client=client).exists())
