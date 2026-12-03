from datetime import timedelta
from tempfile import TemporaryDirectory

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from inventory.models import FacePanneau, Support

from .models import Campagne, CampagneVisuel, Client, LigneCampagne


class CampagneReconductionTests(TestCase):
    def setUp(self):
        self.client.force_login(get_user_model().objects.create_user(username='regie-reconduction', role='staff'))
        self.date_debut = timezone.localdate()
        self.date_fin = self.date_debut + timedelta(days=9)
        self.campagne = Campagne.objects.create(
            client=Client.objects.create(nom='Client reconduction'),
            nom='Programme printemps', type_support='ecran', duree_passage=10, frequence=120,
            tranches_horaires='08:00-12:00', date_debut=self.date_debut, date_fin=self.date_fin,
            lien_piges='https://drive.google.com/drive/folders/ancienne-campagne',
        )
        self.support = Support.objects.create(
            code='SUP-RECONDUCTION', nom='Support du programme', type_support='ecran',
            latitude=12.34, longitude=-1.52,
        )
        self.url = reverse('campagne_reconduction', args=[self.campagne.pk])

    def test_reconduit_programme_et_visuels_avec_nouvelle_reference(self):
        debut = self.date_fin + timedelta(days=1)
        fin = debut + timedelta(days=9)
        self.assertContains(self.client.get(self.url), debut.isoformat())
        ligne = LigneCampagne.objects.create(
            campagne=self.campagne, support=self.support, date_debut=self.date_debut + timedelta(days=2),
            date_fin=self.date_fin, frequence=180, tranches_horaires='09:00-11:00',
        )
        with TemporaryDirectory() as media, self.settings(MEDIA_ROOT=media):
            visuel = CampagneVisuel.objects.create(
                campagne=self.campagne, fichier=SimpleUploadedFile('affiche.jpg', b'visuel original'),
            )
            response = self.client.post(self.url, {'date_debut': debut.isoformat(), 'date_fin': fin.isoformat()})
            nouvelle = Campagne.objects.exclude(pk=self.campagne.pk).get()
            self.assertRedirects(response, reverse('campagne_detail', args=[nouvelle.pk]), fetch_redirect_response=False)
            copie = nouvelle.visuels.get()
            self.assertNotEqual(copie.fichier.name, visuel.fichier.name)
            with copie.fichier.open('rb') as fichier:
                self.assertEqual(fichier.read(), b'visuel original')

        self.assertNotEqual(nouvelle.reference, self.campagne.reference)
        self.assertEqual((nouvelle.date_debut, nouvelle.date_fin), (debut, fin))
        self.assertEqual(nouvelle.statut, Campagne.STATUT_BROUILLON)
        self.assertEqual(nouvelle.tranches_horaires, self.campagne.tranches_horaires)
        self.assertEqual(nouvelle.lien_piges, '')
        self.assertFalse(nouvelle.commandes_prestataires.exists())
        ligne_copie = nouvelle.lignes.get()
        self.assertEqual(ligne_copie.support_id, ligne.support_id)
        self.assertEqual(ligne_copie.frequence, ligne.frequence)
        self.assertEqual(ligne_copie.tranches_horaires, ligne.tranches_horaires)
        self.assertEqual((ligne_copie.date_debut, ligne_copie.date_fin), (debut + timedelta(days=2), fin))
        self.campagne.refresh_from_db()
        self.assertEqual((self.campagne.date_debut, self.campagne.date_fin), (self.date_debut, self.date_fin))

    def test_ne_cree_aucune_campagne_si_la_face_est_occupee(self):
        self.campagne.type_support = 'panneau'
        self.campagne.save(update_fields=['type_support'])
        self.support.type_support = 'panneau'
        self.support.save(update_fields=['type_support'])
        face = FacePanneau.objects.create(support=self.support, label='A')
        LigneCampagne.objects.create(campagne=self.campagne, face=face, support=self.support)
        response = self.client.post(self.url, {
            'date_debut': self.date_debut.isoformat(),
            'date_fin': (self.date_fin + timedelta(days=2)).isoformat(),
        })
        self.assertContains(response, 'Emplacements indisponibles')
        self.assertEqual(Campagne.objects.count(), 1)
