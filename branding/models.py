from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import IntegrityError, models, transaction
from django.utils import timezone

from . import calculs
from .config import REFERENCE_PREFIX, VALIDITE_JOURS


class BrandingDevis(models.Model):
    class Statut(models.TextChoices):
        BROUILLON = 'brouillon', 'Brouillon'
        ACCEPTE = 'accepte', 'Accepté'
        REFUSE = 'refuse', 'Refusé'
        REALISE = 'realise', 'Réalisé'

    # Statuts d'où l'on peut passer à un autre, et lesquels.
    TRANSITIONS = {
        Statut.BROUILLON: [Statut.ACCEPTE, Statut.REFUSE],
        Statut.ACCEPTE: [Statut.REALISE],
        Statut.REFUSE: [Statut.BROUILLON],
        Statut.REALISE: [],
    }

    reference = models.CharField('Référence', max_length=30, unique=True, editable=False)
    client = models.ForeignKey(
        'campaigns.Client', on_delete=models.PROTECT, related_name='devis_branding', verbose_name='Client',
    )
    reference_client = models.CharField('Réf. client', max_length=150, blank=True,
                                        help_text='Ex. : Branding YOUKI - chez FRANCKY')
    commercial = models.CharField('Commercial', max_length=100, blank=True)
    date_proposition = models.DateField('Date de proposition', default=timezone.localdate)
    date_validite = models.DateField('Date de fin de validité')
    date_livraison = models.DateField('Date de livraison souhaitée', null=True, blank=True)
    conditions_reglement = models.CharField('Conditions de règlement', max_length=200, blank=True,
                                            help_text='Ex. : 50% à la réception')
    statut = models.CharField('Statut', max_length=10, choices=Statut.choices, default=Statut.BROUILLON)
    notes = models.TextField('Notes internes', blank=True)

    # Totaux dénormalisés, recalculés à chaque modification des lignes.
    total_ht = models.DecimalField(max_digits=14, decimal_places=0, default=0, editable=False)
    total_tva = models.DecimalField(max_digits=14, decimal_places=0, default=0, editable=False)
    total_ttc = models.DecimalField(max_digits=14, decimal_places=0, default=0, editable=False)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='+', editable=False,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-date_proposition', '-id']
        verbose_name = 'Demande de branding'
        verbose_name_plural = 'Demandes de branding'

    def __str__(self):
        return self.reference or 'Nouvelle demande'

    @property
    def modifiable(self):
        return self.statut == self.Statut.BROUILLON

    @property
    def statuts_suivants(self):
        return [(s.value, s.label) for s in self.TRANSITIONS.get(self.statut, [])]

    @property
    def montant_en_lettres(self):
        return calculs.montant_en_lettres(self.total_ht)

    # ── Référence ────────────────────────────────────────────────────────────
    def _prochaine_reference(self):
        """<PREFIXE>-<AAMM>-<NNNN>, le compteur NNNN repart à 1 chaque année."""
        date = self.date_proposition or timezone.localdate()
        annee = f'{date:%y}'
        debut = f'{REFERENCE_PREFIX}/{annee}'
        dernier = 0
        for reference in type(self).objects.filter(reference__startswith=debut).values_list('reference', flat=True):
            try:
                dernier = max(dernier, int(reference.rsplit('-', 1)[1]))
            except (IndexError, ValueError):
                continue
        return f'{REFERENCE_PREFIX}/{date:%y%m}-{dernier + 1:04d}'

    def save(self, *args, **kwargs):
        if not self.date_validite:
            self.date_validite = (self.date_proposition or timezone.localdate()) + timedelta(days=VALIDITE_JOURS)
        if self.reference:
            return super().save(*args, **kwargs)
        # Deux créations simultanées peuvent viser la même référence : on réessaie.
        for tentative in range(5):
            self.reference = self._prochaine_reference()
            try:
                with transaction.atomic():
                    return super().save(*args, **kwargs)
            except IntegrityError:
                self.reference = ''
                if tentative == 4:
                    raise

    # ── Totaux ───────────────────────────────────────────────────────────────
    def recalculer(self):
        """Recalcule les totaux depuis les lignes."""
        valeurs = calculs.totaux(ligne.total_ht for ligne in self.lignes.all())
        self.total_ht, self.total_tva, self.total_ttc = valeurs['ht'], valeurs['tva'], valeurs['ttc']
        type(self).objects.filter(pk=self.pk).update(
            total_ht=self.total_ht, total_tva=self.total_tva, total_ttc=self.total_ttc,
        )

    def lignes_numerotees(self):
        """Lignes dans l'ordre de saisie, avec un numéro continu."""
        lignes = list(self.lignes.all())
        for numero, ligne in enumerate(lignes, start=1):
            ligne.numero = numero
        return lignes

    def dupliquer(self, utilisateur=None):
        """Copie en brouillon, à la date du jour, avec les mêmes lignes."""
        lignes = list(self.lignes.all())
        copie = BrandingDevis.objects.create(
            client=self.client, reference_client=self.reference_client, commercial=self.commercial,
            conditions_reglement=self.conditions_reglement,
            date_validite=timezone.localdate() + timedelta(days=VALIDITE_JOURS),
            notes=self.notes, created_by=utilisateur,
        )
        for ligne in lignes:
            ligne.pk = None
            ligne._state.adding = True
            ligne.devis = copie
            ligne.save()
        copie.recalculer()
        return copie


class BrandingLigne(models.Model):
    devis = models.ForeignKey(BrandingDevis, on_delete=models.CASCADE, related_name='lignes')
    ordre = models.PositiveSmallIntegerField(default=0)
    designation = models.TextField('Désignation')
    prix_unitaire = models.DecimalField('P.U. HT', max_digits=12, decimal_places=0,
                                        validators=[MinValueValidator(0)])
    quantite = models.DecimalField('Qté', max_digits=10, decimal_places=2, default=1,
                                   validators=[MinValueValidator(Decimal('0.01'))])

    class Meta:
        ordering = ['ordre', 'id']
        verbose_name = 'Ligne de demande'
        verbose_name_plural = 'Lignes de demande'

    def __str__(self):
        return f'{self.designation[:40]} × {calculs.texte_nombre(self.quantite)}'

    @property
    def total_ht(self):
        return calculs.total_ligne(self.prix_unitaire, self.quantite)

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        self.devis.recalculer()

    def delete(self, *args, **kwargs):
        devis = self.devis
        result = super().delete(*args, **kwargs)
        devis.recalculer()
        return result
