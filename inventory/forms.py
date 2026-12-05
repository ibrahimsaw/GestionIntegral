from django import forms
from django.utils import timezone
from .models import *

W = {'class': 'form-control'}
S = {'class': 'form-select'}
CODE_STYLE = {
    'style': "background-color: #dbeafe; color: var(--color-primary); border-left: 3px solid var(--color-primary); border-width:3px solid var(--color-primary);"
}


class SupportForm(forms.ModelForm):
    categorie_format = forms.ChoiceField(
        required=False,
        choices=[],
        label="Catégorie",
        widget=forms.Select(attrs={**S, 'id': 'id_categorie_format'}),
    )

    nb_faces = forms.IntegerField(
        min_value=1, max_value=10, initial=2,
        required=False,
        label="Nombre de faces",
        widget=forms.NumberInput(attrs={**W, 'min': 1, 'max': 10}),
        help_text=(
            "Un panneau de marché est proposé avec 1 face par défaut ; "
            "vous pouvez modifier ce nombre."
        ),
    )

    class Meta:
        model  = Support
        fields = [
            'code','code_ext','nom','ancien_nom', 'type_support',
            # ← format ici, affiché uniquement pour les panneaux via JS
            'format',
            'latitude', 'longitude',
            'adresse', 'ville', 'quartier',
            'etat', 'actif', 'photo_principale', 'notes',
        ]
        widgets = {
            'code': forms.TextInput(attrs={
                **W, **CODE_STYLE,
                'placeholder': 'Généré automatiquement',
                'readonly': True,
                'data-isauto': 'true',
            }),
            'code_ext': forms.TextInput(attrs={
                **W, 
                'placeholder': 'XXXXX',
            }),
            'nom':          forms.TextInput(attrs=W),
            'ancien_nom':   forms.TextInput(attrs={**W, 'placeholder': 'Nom utilisé auparavant'}),
            'type_support': forms.Select(attrs={**S, 'id': 'id_type_support'}),
            # format — affiché/masqué en JS selon type_support
            'format':       forms.Select(attrs={
                **S,
                'id': 'id_format',
                'data-panneau-only': 'true',  # utilisé par le JS pour show/hide
            }),
            'latitude':  forms.NumberInput(attrs={**W, 'step': '0.0000001', 'id': 'id_latitude'}),
            'longitude': forms.NumberInput(attrs={**W, 'step': '0.0000001', 'id': 'id_longitude'}),
            'adresse':   forms.TextInput(attrs=W),
            'ville':     forms.TextInput(attrs=W),
            'quartier':  forms.TextInput(attrs=W),
            'etat':      forms.Select(attrs=S),
            'actif':     forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'photo_principale': forms.FileInput(attrs={'class': 'form-control'}),
            'notes':     forms.Textarea(attrs={**W, 'rows': 3}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        formats = formats_croissants(FormatSupport.objects.all())
        formats_par_categorie = {}
        for format_support in formats:
            categorie = format_support.categorie.strip() or 'Autre'
            if categorie.casefold() == 'ecran':
                continue
            formats_par_categorie.setdefault(categorie, []).append((
                format_support.code,
                f"{format_support.dimensions} ({format_support.superficie:g}m²)"
                if format_support.superficie
                else format_support.dimensions or format_support.code,
            ))

        self.fields['categorie_format'].choices = [
            ('', 'Toutes les catégories'),
            *[(categorie, categorie) for categorie in sorted(
                formats_par_categorie,
                key=str.casefold,
            )],
        ]
        self.fields['format'].choices = [('', '---------')] + [
            (categorie, choix)
            for categorie, choix in sorted(
                formats_par_categorie.items(),
                key=lambda item: item[0].casefold(),
            )
        ]

        selected_format = (
            self.data.get(self.add_prefix('format'))
            if self.is_bound
            else self.initial.get('format') or getattr(self.instance, 'format', '')
        )
        if selected_format:
            format_support = next(
                (item for item in formats if item.code == selected_format),
                None,
            )
            if format_support:
                self.initial['categorie_format'] = format_support.categorie.strip() or 'Autre'

        # ── Cas ÉDITION ──────────────────────────────────────────────────
        if self.instance and self.instance.pk:
            self.fields['actif'].label = "Support actif et visible"
            self.fields['actif'].help_text = (
                "Décochez pour archiver ce support. Il restera dans la liste des "
                "supports, mais sera masqué des cartes, statistiques et nouvelles réservations."
            )
            # Le type ne peut plus changer
            self.fields['type_support'].disabled = True
            self.fields['type_support'].help_text = (
                "Le type ne peut plus être modifié après création."
            )

            if self.instance.type_support == Support.TYPE_ECRAN:
                # Écran : on retire format et nb_faces, inutiles
                del self.fields['nb_faces']
                del self.fields['format']
                del self.fields['categorie_format']
            else:
                # Panneau : nb_faces initialisé au nombre de faces existantes
                self.fields['nb_faces'].initial = self.instance.faces.count()
                self.fields['format'].required  = True

        # ── Cas CRÉATION ─────────────────────────────────────────────────
        else:
            del self.fields['actif']
            self.fields['nb_faces'].initial = 2
            # format non obligatoire à la création (validé dans clean())
            self.fields['format'].required = False

    # ── Validation ───────────────────────────────────────────────────────
    def clean(self):
        cleaned = super().clean()
        type_support = cleaned.get('type_support')
        fmt          = cleaned.get('format')
        categorie    = cleaned.get('categorie_format')
        nb_faces     = cleaned.get('nb_faces')

        if type_support == Support.TYPE_PANNEAU:
            if not fmt:
                self.add_error('format', "Le format est obligatoire pour un panneau.")
            elif categorie:
                format_support = FormatSupport.objects.filter(code=fmt).first()
                categorie_format = (
                    format_support.categorie.strip() or 'Autre'
                    if format_support
                    else None
                )
                if categorie_format != categorie:
                    self.add_error(
                        'format',
                        "Le format sélectionné ne correspond pas à la catégorie choisie.",
                    )
            if not nb_faces:
                self.add_error('nb_faces', "Le nombre de faces est obligatoire pour un panneau.")

        if type_support == Support.TYPE_ECRAN and fmt:
            # On efface silencieusement le format si l'utilisateur l'a renseigné
            # par erreur pour un écran
            cleaned['format'] = ''

        return cleaned

    def clean_nb_faces(self):
        nb_faces     = self.cleaned_data.get('nb_faces')
        type_support = self.cleaned_data.get('type_support')
        if type_support == Support.TYPE_PANNEAU and not nb_faces:
            raise forms.ValidationError("Nombre de faces requis pour les panneaux.")
        return nb_faces


class MarcheForm(forms.ModelForm):
    """
    Formulaire de création/édition d'un Marché.
    Utilisé avec prefix='marche' dans support_form.html (branche fusionnée
    Panneau/Écran/Marché) pour éviter toute collision de noms de champs
    avec SupportForm (nom, ville, quartier, adresse, latitude, longitude
    existent dans les deux modèles).
    """

    class Meta:
        model = Marche
        fields = ['nom', 'ville', 'quartier', 'adresse', 'latitude', 'longitude', 'rayon_metres', 'description', 'actif']
        widgets = {
            'nom':      forms.TextInput(attrs=W),
            'ville':    forms.TextInput(attrs=W),
            'quartier': forms.TextInput(attrs=W),
            'adresse':  forms.TextInput(attrs=W),
            'latitude':  forms.NumberInput(attrs={**W, 'step': '0.0000001'}),
            'longitude': forms.NumberInput(attrs={**W, 'step': '0.0000001'}),
            'rayon_metres': forms.NumberInput(attrs=W),
            'description':  forms.Textarea(attrs={**W, 'rows': 3}),
            'actif':    forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }


class EmplacementCreateForm(forms.Form):
    nombre = forms.IntegerField(
        required=True,
        min_value=1,
        max_value=500,
        label="Nombre d'emplacements à créer",
        widget=forms.NumberInput(attrs={
            **W,
            'min': 1,
            'max': 500,
            'step': 1,
        }),
        help_text="Saisissez un nombre de 1 à 500.",
    )
    notes = forms.CharField(
        required=False,
        label="Notes et repères physiques",
        widget=forms.Textarea(attrs={**W, 'rows': 3}),
    )


class FacePanneauForm(forms.ModelForm):
    """
    Formulaire d'une face de panneau.
    Le format est porté par le Support — on ne le répète pas ici.
    On gère uniquement l'éclairage et les notes propres à chaque face.
    """

    class Meta:
        model  = FacePanneau
        fields = ['label', 'eclairage', 'notes','photo']
        widgets = {
            'label':    forms.Select(attrs=S),
            'eclairage': forms.Select(attrs=S),
            'notes':    forms.Textarea(attrs={**W, 'rows': 2}),
            'photo':   forms.FileInput(attrs={'class': 'form-control'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Si la face est déjà créée, le label A/B ne peut plus changer
        if self.instance and self.instance.pk:
            self.fields['label'].disabled   = True
            self.fields['label'].help_text  = "Le label ne peut plus être modifié."

class EcranNumeriqueForm(forms.ModelForm):
    class Meta:
        model = EcranNumerique
        # Utilisation des nouveaux noms de champs plus explicites
        fields = ['type_ecran', 'resolution', 'cellule', 'heure_allumage', 'heure_extinction']
        
        widgets = {
            'type_ecran': forms.Select(attrs=S),
            'resolution': forms.Select(attrs=S),
            'cellule': forms.Select(attrs=S),
            # Utilisation de widgets de type TimeInput pour une saisie propre
            'heure_allumage': forms.TimeInput(attrs={**W, 'type': 'time'}),
            'heure_extinction': forms.TimeInput(attrs={**W, 'type': 'time'}),
        }

    def clean(self):
        cleaned_data = super().clean()
        h_allumage = cleaned_data.get("heure_allumage")
        h_extinction = cleaned_data.get("heure_extinction")

        if h_allumage and h_extinction:
            if h_allumage >= h_extinction:
                raise forms.ValidationError(
                    "L'heure d'allumage doit être antérieure à l'heure d'extinction."
                )
        return cleaned_data


class EcranProgrammeForm(forms.Form):
    JOUR_FIELDS = [
        ('lundi', 0, 'Lundi'),
        ('mardi', 1, 'Mardi'),
        ('mercredi', 2, 'Mercredi'),
        ('jeudi', 3, 'Jeudi'),
        ('vendredi', 4, 'Vendredi'),
        ('samedi', 5, 'Samedi'),
        ('dimanche', 6, 'Dimanche'),
    ]

    date_debut = forms.DateField(
        required=False,
        label="Actif à partir du",
        widget=forms.DateInput(attrs={**W, 'type': 'date'}),
    )

    def __init__(self, *args, programme=None, **kwargs):
        self.programme = programme
        super().__init__(*args, **kwargs)
        for field_name, _, label in self.JOUR_FIELDS:
            self.fields[field_name] = forms.CharField(
                required=False,
                label=label,
                help_text="Ex. 06:00-12:00, 13:00-22:00",
                widget=forms.TextInput(attrs={
                    **W,
                    'placeholder': '06:00-12:00, 13:00-22:00',
                    'autocomplete': 'off',
                }),
            )
        if programme:
            self.fields['date_debut'].disabled = True
            self.initial.setdefault('date_debut', programme.date_debut)
            plages_par_jour = {jour: [] for _, jour, _ in self.JOUR_FIELDS}
            for plage in programme.plages.all():
                plages_par_jour[plage.jour_semaine].append(
                    f'{plage.heure_debut:%H:%M}-{plage.heure_fin:%H:%M}'
                )
            for field_name, jour, _ in self.JOUR_FIELDS:
                self.initial.setdefault(
                    field_name,
                    ', '.join(plages_par_jour[jour]),
                )

    def clean(self):
        cleaned_data = super().clean()
        a_enregistrer = any(
            cleaned_data.get(field_name, '').strip()
            for field_name, _, _ in self.JOUR_FIELDS
        )
        cleaned_data['a_enregistrer'] = a_enregistrer
        if not a_enregistrer:
            if self.programme:
                raise forms.ValidationError(
                    "Conservez au moins une plage horaire pour ce programme."
                )
            return cleaned_data

        if not self.programme and not cleaned_data.get('date_debut'):
            self.add_error('date_debut', "Indiquez la date de prise d'effet.")

        plages = []
        total_plages = 0
        for field_name, jour, _ in self.JOUR_FIELDS:
            saisie = cleaned_data.get(field_name, '').strip()
            jour_plages = []
            if saisie:
                for valeur in saisie.split(','):
                    try:
                        debut_str, fin_str = valeur.strip().split('-', 1)
                        debut = datetime.strptime(debut_str.strip(), '%H:%M').time()
                        fin = datetime.strptime(fin_str.strip(), '%H:%M').time()
                    except ValueError:
                        self.add_error(
                            field_name,
                            "Format invalide. Saisissez des plages HH:MM-HH:MM séparées par des virgules.",
                        )
                        break
                    if debut >= fin:
                        self.add_error(
                            field_name,
                            "Chaque plage doit se terminer après son heure de début (pas de passage à minuit).",
                        )
                        break
                    jour_plages.append((debut, fin))

            jour_plages.sort()
            if any(
                jour_plages[index][0] < jour_plages[index - 1][1]
                for index in range(1, len(jour_plages))
            ):
                self.add_error(field_name, "Les plages horaires ne doivent pas se chevaucher.")
            plages.extend((jour, debut, fin) for debut, fin in jour_plages)
            total_plages += len(jour_plages)

        if total_plages == 0:
            raise forms.ValidationError(
                "Ajoutez au moins une plage horaire sur la semaine."
            )
        cleaned_data['plages_validees'] = plages
        return cleaned_data


from collections import defaultdict
from django import forms
from django.contrib.auth import get_user_model
from inventory.models import Maintenance, Support, FacePanneau


class MaintenanceForm(forms.ModelForm):
    equipment = forms.ModelChoiceField(
        queryset=ScreenEquipment.objects.none(), required=False, label='Équipement',
        empty_label='Support entier', widget=forms.Select(attrs={'class': 'form-select'}),
    )
    equipment_kind = forms.ChoiceField(
        choices=[
            ('', 'Choisir un suivi'),
            (ScreenOperation.Kind.FAILURE, 'Panne'),
            (ScreenOperation.Kind.SIGNAL, 'Constat ou signalement'),
            (ScreenOperation.Kind.SERVICE, 'Entretien'),
        ], required=False,
        label='Suivi de l’équipement', widget=forms.Select(attrs={'class': 'form-select'}),
    )
    affects_broadcast = forms.BooleanField(
        required=False, label='Diffusion touchée', widget=forms.CheckboxInput(attrs={'class': 'form-check-input me-1'}),
    )
    restored = forms.DateField(required=False, label='Remise en service', widget=forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}))
    repair_started = forms.DateField(required=False, label='Début de réparation', widget=forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}))
    next_service = forms.DateField(required=False, label='Prochain entretien', widget=forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}))
    next_service_hours = forms.DecimalField(
        required=False, min_value=0, max_digits=12, decimal_places=2,
        label='Prochain entretien au compteur horaire', widget=forms.NumberInput(attrs={'class': 'form-control'}),
    )
    ETAT_CHOICES = tuple(
        (
            state,
            label,
        )
        for state, label in Support.ETAT_CHOICES
        if state in (
            Support.ETAT_BON,
            Support.ETAT_A_MAINTENIR,
            Support.ETAT_PANNE,
        )
    )

    class Meta:
        model  = Maintenance
        fields = ['support', 'equipment', 'effectue_par', 'date_intervention', 'nature', 'etat_apres', 'description', 'photo']
        widgets = {
            'nature'            : forms.Select(attrs={'class': 'form-select'}),
            'support'           : forms.Select(attrs={'class': 'form-select', 'id': 'id_support'}),
            'effectue_par'      : forms.Select(attrs={'class': 'form-select'}),
            'date_intervention' : forms.DateTimeInput(
                attrs={'class': 'form-control', 'type': 'datetime-local'},
                format='%Y-%m-%dT%H:%M'
            ),
            'etat_apres'  : forms.RadioSelect(),
            'description' : forms.Textarea(attrs={'class': 'form-control', 'rows': 4}),
            'photo'       : forms.ClearableFileInput(attrs={'class': 'form-control'}),
        }
        labels = {
            'support'           : 'Support',
            'effectue_par'      : 'Technicien',
            'date_intervention' : "Date d'intervention",
            'etat_apres'        : 'État enregistré',
            'description'       : 'Description',
            'photo'             : 'Photo',
        }

    def __init__(self, *args, **kwargs):
        user       = kwargs.pop('user', None)
        support_pk = kwargs.pop('support_pk', None)
        super().__init__(*args, **kwargs)

        # ── État enregistré après intervention ────────────────────────────
        self.fields['etat_apres'].choices = list(self.ETAT_CHOICES)
        self.fields['nature'].choices = [
            ('', 'Choisissez une nature'),
            *(
                (nature.value, nature.label)
                for nature in (
                    Maintenance.Nature.CONSTAT, Maintenance.Nature.ENTRETIEN,
                    Maintenance.Nature.PANNE, Maintenance.Nature.DEPLACEMENT,
                )
            ),
        ]
        if self.instance.nature == Maintenance.Nature.REPARATION:
            self.initial['nature'] = Maintenance.Nature.PANNE
        elif self.instance.nature == Maintenance.Nature.AUTRE:
            self.initial['nature'] = ''
        if not self.instance.pk and self.initial.get('equipment_kind') == 'panne':
            self.initial['etat_apres'] = Maintenance.ETAT_PANNE

        if self.instance.pk and self.instance.date_intervention:
            self.initial['date_intervention'] = timezone.localtime(self.instance.date_intervention).strftime('%Y-%m-%dT%H:%M')
        else:
            self.initial.setdefault('date_intervention', timezone.localtime().replace(second=0, microsecond=0))

        # ── Support : queryset + regroupement par ville/quartier ──────────
        supports_qs = Support.objects.filter(actif=True).order_by('ville', 'quartier', 'code')
        self.fields['support'].queryset = supports_qs

        grouped = defaultdict(list)
        for s in supports_qs:
            ville = s.ville or 'Non renseignée'
            quartier_txt = f" — {s.quartier}" if s.quartier else ""
            group_label = f"{ville}{quartier_txt}"
            grouped[group_label].append((s.pk, f"{s.code} — {s.nom}"))

        self.fields['support'].choices = [('', '---------')] + [
            (group_label, options) for group_label, options in grouped.items()
        ]

        self.fields['effectue_par'].queryset = get_user_model().objects.filter(
            role__in=['technicien', 'admin']
        ).order_by('first_name', 'last_name')

        active_support_id = None
        if support_pk:
            active_support_id = support_pk
        elif self.data.get('support'):
            active_support_id = self.data.get('support')
        elif self.instance.pk and self.instance.support_id:
            active_support_id = self.instance.support_id

        self.fields['etat_apres'].required = False

        if support_pk:
            self.initial['support']                         = support_pk
            self.fields['support'].initial                  = support_pk
            self.fields['support'].widget.attrs['class']    = 'form-select bg-light text-muted'
            self.fields['support'].widget.attrs['disabled'] = 'disabled'
            self.fields['support'].required                 = False
            self.instance.support_id                        = support_pk

        if user:
            self.initial['effectue_par']                         = user
            self.fields['effectue_par'].initial                  = user
            self.fields['effectue_par'].widget.attrs['class']    = 'form-select bg-light text-muted'
            self.fields['effectue_par'].widget.attrs['disabled'] = 'disabled'
            self.fields['effectue_par'].required                 = False

        self.fields['equipment'].queryset = ScreenEquipment.objects.filter(
            screen_id=active_support_id, presence=ScreenEquipment.Presence.PRESENT,
        )
        if user and not (user.is_staff_regie_role or user.is_technicien_role):
            self.fields['equipment'].queryset = ScreenEquipment.objects.none()
        if self.instance.pk:
            self.fields['equipment'].queryset = ScreenEquipment.objects.filter(pk=self.instance.equipment_id)
            self.fields['equipment'].disabled = True
            if self.instance.face_id or self.instance.equipment_id:
                self.fields['support'].disabled = True
            if self.instance.equipment_id:
                self.fields['etat_apres'].required = False
                operation = self.instance.equipment_operation
                self.initial['equipment_kind'] = operation.kind
                self.fields['equipment_kind'].disabled = True
                for field in ('affects_broadcast', 'restored', 'repair_started', 'next_service', 'next_service_hours'):
                    self.initial[field] = getattr(operation, field)

    def clean(self):
        cleaned_data   = super().clean()
        support        = cleaned_data.get('support')
        # Le support peut être désactivé dans le widget (disabled) → il faut le retrouver manuellement
        if not support:
            support_id = self.data.get('support') or self.instance.support_id
            if support_id:
                support = Support.objects.filter(pk=support_id).first()
                if support:
                    cleaned_data['support'] = support
                    self.instance.support_id = support.pk

        equipment = cleaned_data.get('equipment')
        nature = cleaned_data.get('nature')
        if nature == Maintenance.Nature.CONSTAT:
            cleaned_data['etat_apres'] = Maintenance.ETAT_A_MAINTENIR
        elif nature == Maintenance.Nature.PANNE:
            cleaned_data['etat_apres'] = Maintenance.ETAT_PANNE
        elif nature == Maintenance.Nature.ENTRETIEN:
            cleaned_data['etat_apres'] = ''
        elif nature == Maintenance.Nature.DEPLACEMENT:
            cleaned_data['etat_apres'] = Maintenance.ETAT_DEPLACEMENT
        if equipment and nature == Maintenance.Nature.DEPLACEMENT:
            self.add_error('equipment', 'Ce rapport concerne le support entier.')

        if equipment:
            if not support or support.pk != equipment.screen_id or support.type_support != Support.TYPE_ECRAN:
                self.add_error('equipment', 'Choisissez un équipement du support sélectionné.')
            kind = cleaned_data.get('equipment_kind')
            if nature in (Maintenance.Nature.PANNE, Maintenance.Nature.CONSTAT, Maintenance.Nature.ENTRETIEN):
                if self.instance.pk and nature != kind:
                    self.add_error('nature', 'La nature doit correspondre au suivi déjà enregistré pour cet équipement.')
                kind = cleaned_data['equipment_kind'] = nature
            if not kind:
                self.add_error('equipment_kind', 'Choisissez une nature de rapport pour cet équipement.')
            if kind == 'panne' and not cleaned_data.get('description'):
                self.add_error('description', 'Décrivez la panne constatée.')
            date = cleaned_data.get('date_intervention')
            state = cleaned_data.get('etat_apres')
            if kind == 'panne':
                if not state:
                    self.add_error('etat_apres', 'Choisissez l’état de l’équipement après intervention.')
                elif state == Maintenance.ETAT_PANNE and (
                    nature != Maintenance.Nature.PANNE or not self.instance.pk
                ):
                    cleaned_data['restored'] = None
                elif state != Maintenance.ETAT_PANNE and date and not cleaned_data.get('restored'):
                    intervention_day = timezone.localtime(date).date()
                    cleaned_data['restored'] = max(
                        timezone.localdate() if self.instance.pk else intervention_day,
                        intervention_day,
                        cleaned_data.get('repair_started') or intervention_day,
                    )
            elif kind == 'entretien' and not nature:
                cleaned_data['etat_apres'] = Maintenance.ETAT_BON
            elif kind == ScreenOperation.Kind.SIGNAL:
                cleaned_data['etat_apres'] = Maintenance.ETAT_A_MAINTENIR
            if date:
                date_fields = {
                    ScreenOperation.Kind.FAILURE: ('restored', 'repair_started'),
                    ScreenOperation.Kind.SERVICE: ('next_service',),
                }
                for field in date_fields.get(kind, ()):
                    if cleaned_data.get(field) and cleaned_data[field] < timezone.localtime(date).date():
                        self.add_error(field, 'Cette date doit être postérieure ou égale à la date d’intervention.')
            restored, started = cleaned_data.get('restored'), cleaned_data.get('repair_started')
            if kind == 'panne' and restored and started and restored < started:
                self.add_error('restored', 'La remise en service précède le début de la réparation.')

        if support and not equipment:
            if not cleaned_data.get('etat_apres') and nature != Maintenance.Nature.ENTRETIEN:
                self.add_error('etat_apres', 'Sélectionnez un état pour le support.')
            if not self.instance.pk and nature != Maintenance.Nature.ENTRETIEN:
                state = support.etat
                if support.type_support == Support.TYPE_PANNEAU:
                    state = support.maintenances.filter(
                        face__isnull=True, equipment__isnull=True,
                    ).exclude(etat_apres='').order_by('-date_intervention', '-pk').values_list('etat_apres', flat=True).first()
                if Maintenance.bloque_nouveau_rapport(state, nature):
                    self.add_error('support', 'Terminez le suivi en cours avant de modifier l’état du support.')

        return cleaned_data

    def save_equipment_operation(self, maintenance):
        if not maintenance.equipment_id:
            return
        data = self.cleaned_data
        kind = data['equipment_kind']
        defaults = {
            'equipment': maintenance.equipment, 'kind': kind,
            'date': timezone.localtime(maintenance.date_intervention).date(),
            'notes': maintenance.description,
        }
        fields = {
            ScreenOperation.Kind.FAILURE: ('affects_broadcast', 'restored', 'repair_started'),
            ScreenOperation.Kind.SERVICE: ('next_service', 'next_service_hours'),
        }.get(kind, ())
        defaults.update({field: data.get(field) for field in fields})
        impacted = ScreenOperation.objects.filter(
            equipment__screen_id=maintenance.support_id, kind='panne',
            affects_broadcast=True, restored__isnull=True,
        )
        was_impacted = impacted.exists()
        ScreenOperation.objects.update_or_create(maintenance=maintenance, defaults=defaults)
        if impacted.exists():
            Support.objects.filter(pk=maintenance.support_id).update(etat=Support.ETAT_PANNE)
        elif was_impacted:
            last = Maintenance.objects.filter(
                support_id=maintenance.support_id, equipment__isnull=True, face__isnull=True,
            ).exclude(etat_apres='').order_by('-date_intervention', '-pk').first()
            Support.objects.filter(pk=maintenance.support_id).update(etat=last.etat_apres if last else Support.ETAT_BON)
            
