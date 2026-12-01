from decimal import Decimal

from django.conf import settings
from django.db import models
from django.db.models import F, Q

from .tarification import TYPES_IMPRESSION


class Dossier(models.Model):
    class Etat(models.TextChoices):
        OUVERT = 'ouvert', 'En cours'
        CLOTURE = 'cloture', 'Clôturé'
        ANNULE = 'annule', 'Annulé'

    class BonClient(models.TextChoices):
        ATTENDU = 'attendu', 'Attendu'
        RECU = 'recu', 'Reçu'
        NON_REQUIS = 'non_requis', 'Non requis'

    titre = models.CharField('Intitulé', max_length=180)
    client = models.ForeignKey('Client', models.SET_NULL, blank=True, null=True)
    demande = models.OneToOneField('DemandeReservation', models.CASCADE)
    responsable = models.ForeignKey(settings.AUTH_USER_MODEL, models.SET_NULL, blank=True, null=True)
    etat = models.CharField(max_length=12, choices=Etat.choices, default=Etat.OUVERT)
    notes = models.TextField(blank=True)
    prochaine_action = models.CharField(max_length=240, blank=True)
    echeance = models.DateField('Échéance', blank=True, null=True)
    statut_bc_client = models.CharField('État du bon de commande client', max_length=12, choices=BonClient.choices, default=BonClient.ATTENDU)
    reference_bc_client = models.CharField('Référence du bon de commande client', max_length=100, blank=True)
    date_bc_client = models.DateField('Date du bon de commande client', blank=True, null=True)
    fichier_bc_client = models.BinaryField(blank=True, null=True, editable=False)
    nom_bc_client = models.CharField(max_length=255, blank=True, editable=False)
    cree_le = models.DateTimeField(auto_now_add=True)
    modifie_le = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-modifie_le', '-pk']

    @property
    def reference(self):
        return f'DOS-{self.pk:05d}'

    @property
    def intitule(self):
        return self.demande.nom_campagne or f'Demande {self.demande.reference}'

    @property
    def client_lie(self):
        return (
            self.demande.client or self.client or self.demande.societe or self.demande.nom_contact
        )

    def __str__(self):
        return f'{self.reference} · {self.intitule}'


class Prestataire(models.Model):
    nom = models.CharField(max_length=180, unique=True)
    contact = models.CharField(max_length=180, blank=True)
    telephone = models.CharField('Téléphone', max_length=40, blank=True)
    email = models.EmailField(blank=True)
    adresse = models.TextField(blank=True)

    class Meta:
        ordering = ['nom']

    def __str__(self):
        return self.nom


class NaturePrestation(models.TextChoices):
    IMPRESSION = 'impression', 'Impression'
    POSE = 'pose', 'Pose'


class TarifPrestataire(models.Model):
    prestataire = models.ForeignKey(Prestataire, models.PROTECT, related_name='tarifs')
    nature = models.CharField(max_length=12, choices=NaturePrestation.choices)
    libelle = models.CharField('Prestation', max_length=180)
    type_impression = models.CharField(max_length=12, choices=TYPES_IMPRESSION, blank=True)
    format_support = models.ForeignKey('inventory.FormatSupport', models.SET_NULL, blank=True, null=True, verbose_name='Format')
    ville = models.CharField(max_length=100, blank=True)
    unite = models.CharField('Unité', max_length=30, default='face')
    prix_unitaire = models.DecimalField('Prix unitaire (FCFA)', max_digits=14, decimal_places=2)
    actif = models.BooleanField(default=True)

    class Meta:
        ordering = ['nature', 'libelle', 'pk']
        constraints = [models.CheckConstraint(condition=Q(prix_unitaire__gte=0), name='dossier_tarif_prix_positif')]

    def __str__(self):
        details = [self.libelle, self.get_type_impression_display(), str(self.format_support or ''), self.ville]
        return f"{' · '.join(filter(None, details))} — {self.prix_unitaire:g} FCFA / {self.unite}"


class CommandeDossier(models.Model):
    campagne = models.ForeignKey('Campagne', models.PROTECT, related_name='commandes_prestataires')
    prestataire = models.ForeignKey(Prestataire, models.PROTECT)
    nature = models.CharField(max_length=12, choices=NaturePrestation.choices)
    instructions = models.TextField('Instructions et lieux de livraison ou de pose', blank=True)
    lieu_livraison = models.CharField('Lieu(x) de livraison', max_length=300, blank=True)
    prevu_le = models.DateField('Date prévue', blank=True, null=True)
    emis_le = models.DateTimeField(blank=True, null=True)
    envoye_le = models.DateField('Envoyé le', blank=True, null=True)
    bat_valide_le = models.DateField('BAT validé le', blank=True, null=True)
    lance_le = models.DateField('Travaux lancés le', blank=True, null=True)
    termine_le = models.DateField('Réception ou fin de travaux le', blank=True, null=True)
    reception = models.TextField('Réception, écarts et reprises', blank=True)
    pdf = models.BinaryField(blank=True, null=True, editable=False)
    cree_le = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-pk']

    @property
    def reference(self):
        return f'BC-{self.pk:05d}'

    @property
    def etape_prestation(self):
        if self.termine_le:
            return 'Reçu' if self.nature == NaturePrestation.IMPRESSION else 'Terminé'
        if self.lance_le:
            return 'Lancé'
        if self.bat_valide_le:
            return 'BAT validé'
        if self.envoye_le:
            return 'Envoyé'
        return 'Émis' if self.emis_le else 'Brouillon'

    @property
    def total(self):
        return sum((ligne.total for ligne in self.lignes.all()), Decimal('0'))

    @property
    def total_facture(self):
        return sum((facture.montant for facture in self.factures.all()), Decimal('0'))

    @property
    def ecart_facture(self):
        return self.total_facture - self.total

    @property
    def montant_realise(self):
        return sum((ligne.montant(ligne.quantite_realisee) for ligne in self.lignes.all()), Decimal('0'))

    @property
    def ecart_facture_realise(self):
        return self.total_facture - self.montant_realise

    def __str__(self):
        return f'{self.reference} · {self.get_nature_display()}'


class LigneCommandeDossier(models.Model):
    commande = models.ForeignKey(CommandeDossier, models.CASCADE, related_name='lignes')
    tarif = models.ForeignKey(TarifPrestataire, models.PROTECT)
    visuel = models.ForeignKey('CampagneVisuel', models.SET_NULL, null=True, blank=True)
    affiche_libelle = models.CharField(max_length=300, blank=True)
    format_support = models.ForeignKey('inventory.FormatSupport', models.SET_NULL, null=True, blank=True)
    format_libelle = models.CharField(max_length=100, blank=True)
    ville = models.CharField(max_length=100, blank=True)
    lieux = models.TextField('Lieux demandés', blank=True)
    type_impression = models.CharField(max_length=12, choices=TYPES_IMPRESSION, blank=True)
    surface_unitaire = models.DecimalField(max_digits=9, decimal_places=2, null=True, blank=True)
    description = models.CharField(max_length=400)
    complement = models.CharField('Visuel, faces ou précision', max_length=240, blank=True)
    unite = models.CharField(max_length=30)
    quantite = models.PositiveIntegerField('Quantité')
    quantite_realisee = models.PositiveIntegerField('Quantité réalisée', default=0)
    prix_unitaire = models.DecimalField(max_digits=14, decimal_places=2)
    motif_prix = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ['pk']
        constraints = [
            models.CheckConstraint(condition=Q(quantite__gt=0), name='dossier_commande_quantite_positive'),
            models.CheckConstraint(condition=Q(prix_unitaire__gte=0), name='dossier_commande_prix_positif'),
            models.CheckConstraint(condition=Q(quantite_realisee__lte=F('quantite')), name='dossier_commande_quantite_realisee'),
        ]

    @property
    def total(self):
        return self.montant(self.quantite)

    @property
    def surface_totale(self):
        return self.quantite * self.surface_unitaire if self.surface_unitaire is not None else None

    def montant(self, quantite):
        facteur = self.surface_unitaire if self.unite.lower() in {'m2', 'm²'} and self.surface_unitaire else 1
        return (quantite * facteur * self.prix_unitaire).quantize(Decimal('0.01'))


class FacturePrestataire(models.Model):
    class Etat(models.TextChoices):
        VERIFIER = 'verifier', 'À vérifier'
        VALIDEE = 'validee', 'Validée'
        PAYEE = 'payee', 'Payée'

    commande = models.ForeignKey(CommandeDossier, models.PROTECT, related_name='factures')
    numero = models.CharField('Numéro de facture', max_length=100)
    date = models.DateField('Date de facture')
    echeance = models.DateField('Échéance', blank=True, null=True)
    montant = models.DecimalField('Montant facturé (FCFA)', max_digits=14, decimal_places=2)
    etat = models.CharField(max_length=12, choices=Etat.choices, default=Etat.VERIFIER)
    notes = models.TextField(blank=True)
    fichier = models.BinaryField(blank=True, null=True, editable=False)
    nom_fichier = models.CharField(max_length=255, blank=True, editable=False)

    class Meta:
        ordering = ['-date', '-pk']
        constraints = [
            models.UniqueConstraint(fields=['commande', 'numero'], name='dossier_facture_numero_unique'),
            models.CheckConstraint(condition=Q(montant__gte=0), name='dossier_facture_montant_positif'),
        ]


class PoseDossier(models.Model):
    class Etat(models.TextChoices):
        PREVUE = 'prevue', 'Prévue'
        POSEE = 'posee', 'Posée'
        REPORTEE = 'reportee', 'Reportée'
        REPRISE = 'reprise', 'À reprendre'
        ANNULEE = 'annulee', 'Annulée'

    class Pige(models.TextChoices):
        ATTENDUE = 'attendue', 'Attendue'
        RECUE = 'recue', 'Reçue'
        VALIDEE = 'validee', 'Validée'
        REPRISE = 'reprise', 'À reprendre'
        NON_REQUISE = 'non_requise', 'Non requise'

    campagne = models.ForeignKey('Campagne', models.CASCADE, related_name='poses')
    face = models.ForeignKey('inventory.FacePanneau', models.SET_NULL, blank=True, null=True)
    reference_confrere = models.CharField(max_length=100, blank=True, null=True, editable=False)
    emplacement = models.CharField('Emplacement / face', max_length=220)
    commande = models.ForeignKey(CommandeDossier, models.SET_NULL, blank=True, null=True)
    ligne_commande = models.ForeignKey(LigneCommandeDossier, models.SET_NULL, blank=True, null=True, related_name='poses_tarifees')
    visuel = models.ForeignKey('CampagneVisuel', models.SET_NULL, blank=True, null=True)
    intervenant = models.CharField('Équipe / intervenant', max_length=160, blank=True)
    date_prevue = models.DateField('Date prévue', blank=True, null=True)
    date_pose = models.DateField('Date réelle de pose', blank=True, null=True)
    etat = models.CharField(max_length=12, choices=Etat.choices, default=Etat.PREVUE)
    pige = models.CharField('État de la pige', max_length=12, choices=Pige.choices, default=Pige.ATTENDUE)
    photo_pige = models.BinaryField(blank=True, null=True, editable=False)
    nom_photo = models.CharField(max_length=255, blank=True, editable=False)
    notes = models.TextField('Observations', blank=True)

    class Meta:
        ordering = ['date_prevue', 'pk']
        constraints = [
            models.UniqueConstraint(fields=['campagne', 'face'], name='campagne_pose_face_unique'),
            models.UniqueConstraint(fields=['campagne', 'reference_confrere'], name='campagne_pose_confrere_unique'),
        ]


    def __str__(self):
        return self.emplacement


class EvenementDossier(models.Model):
    dossier = models.ForeignKey(Dossier, models.CASCADE, related_name='historique', null=True, blank=True)
    campagne = models.ForeignKey('Campagne', models.CASCADE, related_name='historique_prestations', null=True, blank=True)
    auteur = models.ForeignKey(settings.AUTH_USER_MODEL, models.SET_NULL, blank=True, null=True)
    description = models.CharField(max_length=400)
    cree_le = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-cree_le', '-pk']
        constraints = [
            models.CheckConstraint(
                condition=Q(dossier__isnull=False, campagne__isnull=True) | Q(dossier__isnull=True, campagne__isnull=False),
                name='evenement_dossier_ou_campagne',
            ),
        ]

