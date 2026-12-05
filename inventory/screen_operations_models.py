from django.core.validators import MinValueValidator
from django.db import models
from django.db.models.functions import TruncMonth


class ScreenEquipment(models.Model):
    class Kind(models.TextChoices):
        COMPUTER = 'ordinateur', 'Ordinateur de diffusion'
        SOFTWARE = 'logiciel', 'Logiciel de diffusion'
        KEYBOARD = 'clavier', 'Clavier'
        MOUSE = 'souris', 'Souris'
        MONITOR = 'moniteur', 'Moniteur de l’ordinateur'
        LED_SCREEN = 'ecran_led', 'Écran LED'
        CONTROLLER = 'controleur', 'Contrôleur LED'
        RECEIVERS = 'cartes', 'Cartes de réception'
        MODULES = 'modules', 'Modules LED'
        POWER = 'alimentations', 'Alimentations LED'
        ELECTRICAL = 'materiel_electrique', 'Matériel électrique'
        PANEL = 'tableau', 'Tableau et protections électriques'
        METER = 'compteur', 'Compteur électrique'
        COOLING = 'climatisation', 'Climatisation'
        GENERATOR = 'groupe', 'Groupe électrogène'
        SWITCH = 'inverseur', 'Inverseur de source'

    class Presence(models.TextChoices):
        UNKNOWN = 'a_verifier', 'À vérifier'
        PRESENT = 'installe', 'Installé'
        MISSING = 'manquant', 'Manquant'

    screen = models.ForeignKey('inventory.Support', on_delete=models.CASCADE, related_name='equipment')
    kind = models.CharField(max_length=24, choices=Kind.choices)
    primary = models.BooleanField(default=True)
    presence = models.CharField(max_length=12, choices=Presence.choices, default=Presence.UNKNOWN, verbose_name='Présence')
    name = models.CharField('Identification', max_length=150, blank=True)
    reference = models.CharField('Modèle, série ou version', max_length=150, blank=True)
    notes = models.TextField('Caractéristiques et remarques', blank=True)
    dependencies = models.ManyToManyField('self', symmetrical=False, blank=True, verbose_name='Dépend de')

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['screen', 'kind'], condition=models.Q(primary=True), name='screen_equipment_primary_kind')
        ]

    def __str__(self):
        return self.name or self.get_kind_display()


EQUIPMENT_TYPES = {
    ScreenEquipment.Kind.COMPUTER: [
        ScreenEquipment.Kind.SOFTWARE, ScreenEquipment.Kind.KEYBOARD,
        ScreenEquipment.Kind.MOUSE, ScreenEquipment.Kind.MONITOR,
    ],
    ScreenEquipment.Kind.GENERATOR: [],
    ScreenEquipment.Kind.COOLING: [],
    ScreenEquipment.Kind.LED_SCREEN: [
        ScreenEquipment.Kind.CONTROLLER, ScreenEquipment.Kind.RECEIVERS,
        ScreenEquipment.Kind.MODULES, ScreenEquipment.Kind.POWER,
    ],
    ScreenEquipment.Kind.ELECTRICAL: [
        ScreenEquipment.Kind.PANEL, ScreenEquipment.Kind.METER, ScreenEquipment.Kind.SWITCH,
    ],
}
PARENT_TYPES = {child: parent for parent, children in EQUIPMENT_TYPES.items() for child in children}


class ScreenOperation(models.Model):
    class Kind(models.TextChoices):
        FAILURE = 'panne', 'Panne'
        SIGNAL = 'constat', 'Constat ou signalement'
        SERVICE = 'entretien', 'Entretien'
        FUEL = 'carburant', 'Carburant'
        ELECTRICITY = 'electricite', 'Électricité'
        RUNTIME = 'marche', 'Heures de marche'

    equipment = models.ForeignKey(ScreenEquipment, on_delete=models.CASCADE, related_name='operations')
    maintenance = models.OneToOneField(
        'inventory.Maintenance', on_delete=models.CASCADE, null=True, blank=True,
        related_name='equipment_operation',
    )
    kind = models.CharField(max_length=16, choices=Kind.choices)
    date = models.DateField('Date')
    notes = models.TextField('Description ou travaux réalisés', blank=True)
    affects_broadcast = models.BooleanField('Diffusion touchée', default=False)
    repair_started = models.DateField('Début de réparation', null=True, blank=True)
    restored = models.DateField('Remise en service', null=True, blank=True)
    next_service = models.DateField('Prochain entretien', null=True, blank=True)
    next_service_hours = models.DecimalField('Prochain entretien au compteur horaire', max_digits=12, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)])
    order_reference = models.CharField('Référence du bon de commande', max_length=100, blank=True)
    order_pdf = models.BinaryField(null=True, blank=True)
    order_filename = models.CharField(max_length=255, blank=True)
    supplier = models.CharField('Fournisseur', max_length=150, blank=True)
    ordered_amount = models.DecimalField('Montant commandé', max_digits=14, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)])
    cost = models.DecimalField('Montant final', max_digits=14, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)])
    liters = models.DecimalField('Litres ajoutés', max_digits=12, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0.01)])
    hours = models.DecimalField('Index du compteur horaire', max_digits=12, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)])
    meter_index = models.DecimalField('Index électrique (kWh)', max_digits=14, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)])
    new_meter = models.BooleanField('Nouveau compteur ou index remis à zéro', default=False)

    class Meta:
        ordering = ['-date', '-pk']
        constraints = [
            models.UniqueConstraint(
                models.F('equipment'), TruncMonth('date'),
                condition=models.Q(kind='electricite'), name='screen_electricity_one_per_month',
            ),
        ]
