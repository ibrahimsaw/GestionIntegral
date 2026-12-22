from io import BytesIO
from pypdf import PdfReader
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from campaigns.models import Client

from . import calculs
from .models import BrandingDevis, BrandingLigne

# Totaux HT des lignes des trois devis INTEGRAL fournis en exemple, avec les totaux imprimés.
DEVIS_REELS = {
    'JA/YM/2604-0098': (
        [175760, 450000, 209792, 211180, 759280, 202500, 131120, 128535, 180000, 104896,
         36523, 43940, 112500, 50105, 124660, 70000, 320000, 840000, 125000],
        4275791, 769642, 5045433, 'cinq millions quarante-cinq mille quatre cent trente-trois',
    ),
    'JA/YM/2609-0184': (
        [74025, 446000, 112852, 75000, 74025, 62338, 225704, 75000, 912000],
        2056944, 370251, 2427195, 'deux millions quatre cent vingt-sept mille cent quatre-vingt-quinze',
    ),
    'JA/YM/2611-0219': (
        [70875, 4080, 74420, 31500, 50000, 50000, 75000],
        355875, 64058, 419933, 'quatre cent dix-neuf mille neuf cent trente-trois',
    ),
}


class CalculsTests(SimpleTestCase):
    def test_demandes_sans_taxe(self):
        for reference, (lignes, ht, tva, ttc, _) in DEVIS_REELS.items():
            with self.subTest(reference):
                resultat = calculs.totaux(lignes)
                self.assertEqual((resultat['ht'], resultat['tva'], resultat['ttc']), (ht, 0, ht))

    def test_arrondi_demi_superieur(self):
        self.assertEqual(calculs.arrondi('0.5'), 1)
        self.assertEqual(calculs.arrondi('2.5'), 3)
        self.assertEqual(calculs.arrondi('2.49'), 2)

    def test_montants_en_lettres_des_devis_reels(self):
        for reference, (_, _, _, ttc, lettres) in DEVIS_REELS.items():
            with self.subTest(reference):
                self.assertEqual(calculs.montant_en_lettres(ttc), f'{lettres} Francs CFA')

    def test_montants_en_lettres_accords(self):
        cas = {
            0: 'zéro', 21: 'vingt et un', 71: 'soixante et onze', 80: 'quatre-vingts', 91: 'quatre-vingt-onze',
            100: 'cent', 200: 'deux cents', 280: 'deux cent quatre-vingts', 1000: 'mille', 2000: 'deux mille',
            80000: 'quatre-vingt mille', 200000: 'deux cent mille', 1_000_000: 'un million de',
            2_000_200: 'deux millions deux cents', 300_000_000: 'trois cents millions de',
            1_000_000_000: 'un milliard de',
        }
        for nombre, attendu in cas.items():
            with self.subTest(nombre):
                self.assertEqual(calculs.montant_en_lettres(nombre), f'{attendu} Francs CFA')


class BaseTestCase(TestCase):
    def setUp(self):
        User = get_user_model()
        self.admin = User.objects.create_user('adm', password='x', role='admin')
        self.staff = User.objects.create_user('stf', password='x', role='staff')
        self.tech = User.objects.create_user('tec', password='x', role='technicien')
        self.cli_user = User.objects.create_user('cli', password='x', role='client')
        self.client_pub = Client.objects.create(nom='SODIBO', telephone='25325500', email='s@sodibo.bf')

    def devis(self, **kw):
        kw.setdefault('client', self.client_pub)
        kw.setdefault('date_proposition', date(2026, 11, 16))
        return BrandingDevis.objects.create(**kw)

    def ligne(self, devis, prix, qte=1, **kw):
        kw.setdefault('designation', 'Ligne')
        return BrandingLigne.objects.create(devis=devis, prix_unitaire=prix, quantite=qte, **kw)


class ModeleTests(BaseTestCase):
    def test_reference_et_validite_par_defaut(self):
        d = self.devis()
        self.assertEqual(d.reference, 'BRD/2611-0001')
        self.assertEqual(d.date_validite, date(2026, 11, 16) + timedelta(days=15))
        self.assertEqual(self.devis(date_proposition=date(2026, 12, 2)).reference, 'BRD/2612-0002')

    def test_le_compteur_repart_a_un_chaque_annee(self):
        self.devis()
        self.assertEqual(self.devis(date_proposition=date(2027, 1, 5)).reference, 'BRD/2701-0001')

    def test_totaux_recalcules_a_chaque_changement_de_ligne(self):
        d = self.devis()
        for prix, qte in [(70875, 1), (4080, 1), (74420, 1), (15750, 2), (50000, 1), (50000, 1), (75000, 1)]:
            self.ligne(d, prix, qte)
        d.refresh_from_db()
        self.assertEqual((d.total_ht, d.total_tva, d.total_ttc), (355875, 0, 355875))
        d.lignes.last().delete()
        d.refresh_from_db()
        self.assertEqual(d.total_ht, 280875)

    def test_lignes_numerotees_dans_l_ordre_de_saisie(self):
        d = self.devis()
        self.ligne(d, 1000, designation='B', ordre=1)
        self.ligne(d, 2000, designation='A', ordre=0)
        self.assertEqual([(l.numero, l.designation) for l in d.lignes_numerotees()], [(1, 'A'), (2, 'B')])

    def test_dupliquer_copie_les_lignes_en_brouillon(self):
        d = self.devis(statut='accepte')
        self.ligne(d, 5000, 2)
        copie = d.dupliquer(self.staff)
        self.assertEqual(copie.statut, 'brouillon')
        self.assertNotEqual(copie.reference, d.reference)
        self.assertEqual((copie.lignes.count(), copie.total_ht), (1, 10000))
        self.assertEqual(d.lignes.count(), 1)  # l'original n'est pas touché


def payload_ligne(i, **valeurs):
    base = {'designation': 'Ligne', 'quantite': '1', 'prix_unitaire': ''}
    base.update(valeurs)
    return {f'lignes-{i}-{k}': v for k, v in base.items()}


class VuesTests(BaseTestCase):
    def donnees(self, lignes, **extra):
        data = {
            'client': self.client_pub.pk, 'reference_client': 'Branding YOUKI', 'commercial': 'Adiaratou',
            'date_proposition': '2026-11-16', 'date_validite': '', 'conditions_reglement': '50% à la réception',
            'lignes-TOTAL_FORMS': len(lignes), 'lignes-INITIAL_FORMS': 0,
            'lignes-MIN_NUM_FORMS': 1, 'lignes-MAX_NUM_FORMS': 60,
        }
        for i, valeurs in enumerate(lignes):
            data.update(payload_ligne(i, **valeurs))
        data.update(extra)
        return data

    def test_acces_reserve_au_staff_et_admin(self):
        url = reverse('branding_devis_list')
        self.assertEqual(self.client.get(url).status_code, 302)  # anonyme -> connexion
        for user, attendu in [(self.cli_user, 403), (self.tech, 403), (self.staff, 200), (self.admin, 200)]:
            with self.subTest(user.username):
                self.client.force_login(user)
                self.assertEqual(self.client.get(url).status_code, attendu)
        d = self.devis()
        self.client.force_login(self.cli_user)
        for nom in ('branding_devis_detail', 'branding_devis_pdf', 'branding_apercu', 'branding_devis_edit'):
            self.assertEqual(self.client.get(reverse(nom, args=[d.pk])).status_code, 403, nom)
        self.assertEqual(self.client.post(reverse('branding_devis_duplicate', args=[d.pk])).status_code, 403)

    def test_creation_avec_lignes_libres(self):
        self.client.force_login(self.staff)
        reponse = self.client.post(reverse('branding_devis_create'), self.donnees([
            {'designation': 'Impression de bâches\nDim : 9 m x 1,05 m', 'prix_unitaire': '70875'},
            {'designation': 'Changement de spots', 'prix_unitaire': '28213', 'quantite': '4'},
            {'designation': 'Forfait intervention', 'prix_unitaire': '75000'},
        ]))
        devis = BrandingDevis.objects.get()
        self.assertRedirects(reponse, reverse('branding_devis_detail', args=[devis.pk]))
        self.assertEqual(devis.created_by, self.staff)
        self.assertEqual(list(devis.lignes.values_list('prix_unitaire', 'ordre')), [(70875, 0), (28213, 1), (75000, 2)])
        self.assertEqual(devis.total_ht, 70875 + 4 * 28213 + 75000)
        self.assertEqual(devis.total_ttc, devis.total_ht + devis.total_tva)

    def test_ligne_sans_prix_est_refusee(self):
        self.client.force_login(self.staff)
        reponse = self.client.post(reverse('branding_devis_create'), self.donnees([{'designation': 'Sans prix'}]))
        self.assertEqual(reponse.status_code, 200)
        self.assertFalse(BrandingDevis.objects.exists())
        self.assertContains(reponse, 'Ce champ est obligatoire')

    def test_devis_sans_ligne_refuse(self):
        self.client.force_login(self.staff)
        data = self.donnees([{'designation': ''}])  # ligne vide, non modifiée -> ignorée
        reponse = self.client.post(reverse('branding_devis_create'), data)
        self.assertEqual(reponse.status_code, 200)
        self.assertFalse(BrandingDevis.objects.exists())

    def test_modification_suppression_de_ligne_et_reordonnancement(self):
        d = self.devis(created_by=self.staff)
        a = self.ligne(d, 1000, designation='A', ordre=0)
        b = self.ligne(d, 2000, designation='B', ordre=1)
        self.client.force_login(self.staff)
        data = self.donnees([
            {'designation': 'A', 'prix_unitaire': '1000'}, {'designation': 'B', 'prix_unitaire': '2000'},
            {'designation': 'C', 'prix_unitaire': '500', 'quantite': '2'},
        ], **{'lignes-INITIAL_FORMS': 2, 'lignes-0-id': a.pk, 'lignes-0-devis': d.pk,
              'lignes-1-id': b.pk, 'lignes-1-devis': d.pk, 'lignes-1-DELETE': 'on', 'lignes-2-devis': d.pk})
        reponse = self.client.post(reverse('branding_devis_edit', args=[d.pk]), data)
        self.assertRedirects(reponse, reverse('branding_devis_detail', args=[d.pk]))
        d.refresh_from_db()
        self.assertEqual(list(d.lignes.values_list('designation', 'ordre')), [('A', 0), ('C', 1)])
        self.assertEqual(d.total_ht, 2000)

    def test_modifier_depuis_la_liste(self):
        self.client.force_login(self.staff)
        for statut in BrandingDevis.Statut.values:
            devis = self.devis(statut=statut)
            page = self.client.get(reverse('branding_devis_list'))
            lien = reverse('branding_devis_edit', args=[devis.pk])
            if statut == 'brouillon':
                self.assertContains(page, lien)
            else:
                self.assertNotContains(page, lien)

    def test_devis_accepte_verrouille(self):
        d = self.devis(statut='accepte')
        self.ligne(d, 1000)
        self.client.force_login(self.staff)
        url = reverse('branding_devis_edit', args=[d.pk])
        self.assertRedirects(self.client.get(url), reverse('branding_devis_detail', args=[d.pk]))
        self.client.post(url, self.donnees([{'prix_unitaire': '999999'}]))
        d.refresh_from_db()
        self.assertEqual(d.total_ht, 1000)

    def test_changements_de_statut(self):
        d = self.devis()
        self.client.force_login(self.staff)
        url = reverse('branding_devis_statut', args=[d.pk])
        self.client.post(url, {'statut': 'realise'})  # saut interdit
        d.refresh_from_db()
        self.assertEqual(d.statut, 'brouillon')
        self.client.post(url, {'statut': 'envoye'})
        d.refresh_from_db()
        self.assertEqual(d.statut, 'brouillon')
        self.assertNotContains(self.client.get(reverse('branding_devis_list')), 'Envoyé')
        self.client.post(url, {'statut': 'refuse'})
        d.refresh_from_db()
        self.assertEqual(d.statut, 'refuse')
        self.client.post(url, {'statut': 'brouillon'})
        self.client.post(url, {'statut': 'accepte'})
        d.refresh_from_db()
        self.assertEqual(d.statut, 'accepte')

    def test_pdf(self):
        d = self.devis()
        self.ligne(d, 70875, designation='Impression de bâches')
        self.client.force_login(self.staff)
        reponse = self.client.get(reverse('branding_devis_pdf', args=[d.pk]))
        apercu = self.client.get(reverse('branding_apercu', args=[d.pk]))
        self.assertContains(apercu, reverse('branding_devis_pdf', args=[d.pk]))
        self.assertContains(apercu, 'Télécharger PDF')
        self.assertNotContains(apercu, '<iframe')
        self.assertContains(apercu, 'Impression de bâches')
        self.assertContains(apercu, 'Montant total des prestations')
        self.assertTemplateUsed(apercu, 'branding/_document.html')
        contenu = b''.join(reponse.streaming_content)
        self.assertEqual(reponse['Content-Type'], 'application/pdf')
        self.assertTrue(contenu.startswith(b'%PDF'))
        texte = ''.join(page.extract_text() for page in PdfReader(BytesIO(contenu)).pages)
        compact = ''.join(texte.upper().split())
        self.assertIn('70875', compact)
        for mention in ('TVA', 'TTC', 'DEVIS', 'FACTURE'):
            self.assertNotIn(mention, compact)
        self.assertIn('no-store', reponse['Cache-Control'])
        telechargement = self.client.get(reverse('branding_devis_pdf', args=[d.pk]) + '?download=1')
        self.assertIn('attachment', telechargement['Content-Disposition'])
        self.assertIn('BRD-2611-0001.pdf', telechargement['Content-Disposition'])

    def test_pdf_devis_vide_introuvable(self):
        d = self.devis()
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(reverse('branding_devis_pdf', args=[d.pk])).status_code, 404)

    def test_suppression_reservee_a_l_admin_et_en_post(self):
        d = self.devis()
        url = reverse('branding_devis_delete', args=[d.pk])
        self.client.force_login(self.staff)
        self.assertEqual(self.client.post(url).status_code, 403)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(url).status_code, 405)
        self.client.post(url)
        self.assertFalse(BrandingDevis.objects.filter(pk=d.pk).exists())

    def test_pages_de_consultation(self):
        d = self.devis()
        self.ligne(d, 4080, designation='Porte\nDim : 0,68 m x 0,8 m')
        self.client.force_login(self.staff)
        for nom, args in [('branding_devis_list', []), ('branding_devis_detail', [d.pk]), ('branding_devis_edit', [d.pk]),
                          ('branding_devis_create', [])]:
            with self.subTest(nom):
                self.assertEqual(self.client.get(reverse(nom, args=args)).status_code, 200)
        detail = self.client.get(reverse('branding_devis_detail', args=[d.pk]))
        self.assertContains(detail, 'quatre mille quatre-vingts Francs CFA')
        self.assertContains(detail, 'Dim : 0,68 m x 0,8 m')
        liste = self.client.get(reverse('branding_devis_list') + f'?q={d.reference}&statut=brouillon')
        self.assertContains(liste, d.reference)
