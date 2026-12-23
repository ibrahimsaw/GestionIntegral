import json
from decimal import Decimal

from django import forms
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone
from datetime import datetime
from .models import (
    Client,
    Campagne,
    Contrat,
    LigneCampagne,
    CampagneVisuel,
    PreuveDiffusion,
    EcranParametresExploitation,
    EcranBilanMensuel,
    PackageEcran,
    DemandeReservation,
)
from inventory.models import (
    Support,
    FacePanneau,
    FormatSupport,
    normaliser_categorie_format,
)

W = {'class': 'form-control'}
S = {'class': 'form-select'}
D = {'class': 'form-control', 'type': 'date'}


class ClientForm(forms.ModelForm):
    class Meta:
        model = Client
        fields = [
            'type_entite', 'nom', 'contact_nom', 'telephone', 'email',
            'adresse', 'logo', 'notes', 'actif',
        ]
        widgets = {
            'type_entite': forms.RadioSelect(attrs={'class': 'form-check-input'}),
            'nom': forms.TextInput(attrs=W),
            'contact_nom': forms.TextInput(attrs=W),
            'telephone': forms.TextInput(attrs=W),
            'email': forms.EmailInput(attrs=W),
            'adresse': forms.Textarea(attrs={**W, 'rows': 2}),
            'logo': forms.FileInput(attrs={'class': 'form-control'}),
            'notes': forms.Textarea(attrs={**W, 'rows': 3}),
            'actif': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['type_entite'].label = "Type de compte"
        self.fields['type_entite'].help_text = (
            "Choisissez un client ou une agence."
            if not self.instance.pk
            else "Le type de compte est fixé à la création."
        )
        if self.instance.pk:
            self.fields['type_entite'].disabled = True


class ContratForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['client'].queryset = Client.objects.filter(
            type_entite=Client.TYPE_CLIENT
        )
        # Si client est déjà défini (édition ou création pour client spécifique), masquer le champ
        if self.instance and self.instance.pk and self.instance.client:
            self.fields['client'].widget = forms.HiddenInput()
        elif self.initial.get('client'):
            self.fields['client'].widget = forms.HiddenInput()

    class Meta:
        model = Contrat
        fields = [
            'client', 'type_document', 'reference', 'nom', 'type_contrat',
            'date_debut', 'date_fin', 'nb_spots', 'document', 'actif', 'notes',
        ]
        widgets = {
            'client': forms.Select(attrs=S),
            'type_document': forms.Select(attrs=S),
            'reference': forms.TextInput(attrs={**W, 'placeholder': 'Généré automatiquement si laissé vide'}),
            'nom': forms.TextInput(attrs=W),
            'type_contrat': forms.Select(attrs=S),
            'date_debut': forms.DateInput(attrs=D),
            'date_fin': forms.DateInput(attrs=D),
            'nb_spots': forms.NumberInput(attrs={**W, 'min': 0}),
            'document': forms.ClearableFileInput(attrs={'class': 'form-control', 'accept': 'application/pdf,.pdf'}),
            'notes': forms.Textarea(attrs={**W, 'rows': 3}),
            'actif': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }

    def clean_document(self):
        document = self.cleaned_data.get('document')
        if document and document.size > 15 * 1024 * 1024:
            raise forms.ValidationError("Le PDF ne doit pas dépasser 15 Mo.")
        return document


class EcranParametresExploitationForm(forms.ModelForm):
    class Meta:
        model = EcranParametresExploitation
        fields = [
            'puissance_kw', 'mode_commande', 'cout_intervention_fcfa',
            'seuil_extinction_heures', 'notes',
        ]
        widgets = {
            'puissance_kw': forms.NumberInput(attrs={**W, 'step': '0.001', 'min': '0'}),
            'mode_commande': forms.Select(attrs=S),
            'cout_intervention_fcfa': forms.NumberInput(attrs={**W, 'step': '0.01', 'min': '0'}),
            'seuil_extinction_heures': forms.NumberInput(attrs={**W, 'step': '0.5', 'min': '0'}),
            'notes': forms.Textarea(attrs={**W, 'rows': 2}),
        }


class EcranBilanMensuelForm(forms.ModelForm):
    class Meta:
        model = EcranBilanMensuel
        fields = [
            'consommation_kwh', 'tarif_energie_fcfa_kwh',
            'taxes_publicitaires_fcfa', 'loyer_site_fcfa',
            'maintenance_fcfa', 'frais_techniques_fcfa',
            'autres_charges_fcfa', 'encaissements_fcfa', 'notes',
        ]
        widgets = {
            'consommation_kwh': forms.NumberInput(attrs={**W, 'step': '0.001', 'min': '0'}),
            'tarif_energie_fcfa_kwh': forms.NumberInput(attrs={**W, 'step': '0.01', 'min': '0'}),
            'taxes_publicitaires_fcfa': forms.NumberInput(attrs={**W, 'step': '0.01', 'min': '0'}),
            'loyer_site_fcfa': forms.NumberInput(attrs={**W, 'step': '0.01', 'min': '0'}),
            'maintenance_fcfa': forms.NumberInput(attrs={**W, 'step': '0.01', 'min': '0'}),
            'frais_techniques_fcfa': forms.NumberInput(attrs={**W, 'step': '0.01', 'min': '0'}),
            'autres_charges_fcfa': forms.NumberInput(attrs={**W, 'step': '0.01', 'min': '0'}),
            'encaissements_fcfa': forms.NumberInput(attrs={**W, 'step': '0.01', 'min': '0'}),
            'notes': forms.Textarea(attrs={**W, 'rows': 2}),
        }


class PackageEcranForm(forms.ModelForm):
    class Meta:
        model = PackageEcran
        fields = ['contrat', 'agence', 'annonceur', 'prix_unitaire_fcfa', 'notes']
        widgets = {
            'contrat': forms.Select(attrs=S),
            'agence': forms.TextInput(attrs=W),
            'annonceur': forms.TextInput(attrs=W),
            'prix_unitaire_fcfa': forms.NumberInput(attrs={**W, 'step': '0.01', 'min': '0'}),
            'notes': forms.Textarea(attrs={**W, 'rows': 2}),
        }


class MultipleFileInput(forms.ClearableFileInput):
    allow_multiple_selected = True

class MultipleFileField(forms.FileField):
    """FileField qui accepte plusieurs fichiers."""
    def __init__(self, *args, **kwargs):
        kwargs.setdefault("widget", MultipleFileInput())
        super().__init__(*args, **kwargs)

    def clean(self, data, initial=None):
        # Si aucun fichier soumis et champ non requis → OK
        if not data:
            return []
        # Si un seul fichier, on le met dans une liste
        if not isinstance(data, (list, tuple)):
            data = [data]
        return [super(MultipleFileField, self).clean(d, initial) for d in data]


# En haut du fichier forms.py, ajoutez si absent :
from inventory.models import Support

from django import forms
from inventory.models import Support
from .models import (
    Campagne,
    Contrat,
    CampagneVisuel,
    Reservation,
    ReservationLigne,
    STATUT_CONFIRMEE,
    STATUT_EN_ATTENTE,
    STATUT_EXPIREE,
)
# adaptez les imports ci-dessus selon vos vrais chemins (MultipleFileField, MultipleFileInput, S, W, D)


class CampagneReconductionForm(forms.Form):
    date_debut = forms.DateField(label='Nouvelle date de début', widget=forms.DateInput(
        format='%Y-%m-%d', attrs={'type': 'date', 'class': 'form-control'},
    ))
    date_fin = forms.DateField(label='Nouvelle date de fin', widget=forms.DateInput(
        format='%Y-%m-%d', attrs={'type': 'date', 'class': 'form-control'},
    ))

    def clean(self):
        data = super().clean()
        debut, fin = data.get('date_debut'), data.get('date_fin')
        if debut and fin and fin < debut:
            self.add_error('date_fin', 'La date de fin doit être égale ou postérieure à la date de début.')
        return data


class CampagneForm(forms.ModelForm):
    nombre_faces_temporaire = forms.IntegerField(
        required=False,
        min_value=1,
        label="Nombre de faces à sélectionner automatiquement",
        widget=forms.NumberInput(attrs={**W, 'min': 1, 'step': 1}),
        help_text=(
            "Les faces seront choisies au hasard parmi les panneaux disponibles sur la période."
        ),
    )

    reservation_reference = forms.CharField(
        required=False,
        label="Référence de réservation ou de demande",
        widget=forms.TextInput(attrs={
            **W,
            'list': 'reservations-agence',
            'placeholder': 'Ex. RES-2026-ABC123 ou DEM-2026-ABC123',
            'autocomplete': 'off',
        }),
        help_text=(
            "Toutes les faces de la réservation ou de la demande sélectionnée seront importées."
        ),
    )

    # Champ de choix dynamique pour le type / format de campagne
    type_support = forms.ChoiceField(
        required=False,
        choices=[('', 'Choisir un type'), ('panneau', 'Panneau'), ('ecran', 'Écran')],
        widget=forms.Select(attrs=S),
        label="Type de support"
    )

    # Ajout du champ virtuel pour la sélection multiple
    visuels_multiples = MultipleFileField(
        widget=MultipleFileInput(attrs={
            'multiple': True,
            'class': 'form-control',
            'accept': 'image/*,video/*'
        }),
        label="Visuels / Affiches (Sélectionnez plusieurs fichiers)",
        required=False,
        help_text="Vous pouvez sélectionner plusieurs photos ou vidéos à la fois."
    )

    class Meta:
        model = Campagne
        fields = [
            'client', 'agence', 'nom', 'prix', 'prix_affichage', 'prix_impression',
            'prix_global',
            'date_debut', 'date_fin', 'statut',
            'type_support', 'nombre_faces_temporaire',
            'duree_passage', 'frequence', 'nombre_visuels',
            'tranches_horaires', 'notes', 'contrat', 'bon_commande_en_attente'
        ]
        widgets = {
            'client': forms.Select(attrs=S),
            'agence': forms.Select(attrs=S),
            'nom': forms.TextInput(attrs=W),
            'prix': forms.TextInput(attrs={**W, 'inputmode': 'decimal', 'data-currency-input': 'true'}),
            'prix_affichage': forms.TextInput(attrs={**W, 'inputmode': 'decimal', 'data-currency-input': 'true'}),
            'prix_impression': forms.TextInput(attrs={**W, 'inputmode': 'decimal', 'data-currency-input': 'true'}),
            'prix_global': forms.TextInput(attrs={**W, 'inputmode': 'decimal', 'data-currency-input': 'true'}),
            'date_debut': forms.DateInput(attrs=D, format='%Y-%m-%d'),
            'date_fin': forms.DateInput(attrs=D, format='%Y-%m-%d'),
            'statut': forms.Select(attrs=S),
            'type_support': forms.Select(attrs=S),
            'duree_passage': forms.Select(attrs=S),
            'frequence': forms.Select(attrs=S),
            'nombre_visuels': forms.NumberInput(attrs={**W, 'min': 1}),
            'tranches_horaires': forms.TextInput(attrs=W),
            'notes': forms.Textarea(attrs={**W, 'rows': 3}),
            'contrat': forms.Select(attrs=S),
            'bon_commande_en_attente': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }

    def __init__(self, *args, **kwargs):
        self.demande_source = kwargs.pop('demande', None)
        self.face_selection_format = ''
        self.face_selection_ville = ''
        submitted_data = kwargs.get('data')
        data_in_args = bool(args) and args[0] is not None
        if submitted_data is not None or data_in_args:
            data = (submitted_data if submitted_data is not None else args[0]).copy()
            value = data.get('type_support')
            if value:
                self.face_selection_format = (
                    normaliser_categorie_format(value)
                    if value not in {'panneau', 'ecran', 'marche'}
                    else ''
                )
                value = normaliser_categorie_format(value)
                if value not in ('panneau', 'ecran') and value in dict(Campagne.get_type_support_choices()):
                    value = 'panneau'
                data['type_support'] = value
            self.face_selection_ville = data.get('lieu', '').strip()
            for field_name in ('prix', 'prix_affichage', 'prix_impression', 'prix_global'):
                price = data.get(field_name)
                if isinstance(price, str):
                    price = ''.join(price.split())
                    if ',' in price and '.' not in price:
                        price = price.replace(',', '.')
                    data[field_name] = price
            if submitted_data is not None:
                kwargs['data'] = data
            else:
                args = (data, *args[1:])

        super().__init__(*args, **kwargs)
        if self.initial.get('type_support') not in ('', None, 'panneau', 'ecran'):
            self.initial['type_support'] = 'panneau'
        client_id_existant = self.demande_source.client_id if self.demande_source else self.instance.client_id
        self.fields['client'].queryset = Client.objects.filter(
            Q(type_entite=Client.TYPE_CLIENT) | Q(pk=client_id_existant)
        )
        agence_id = self.demande_source.agence_id if self.demande_source else self.instance.agence_id
        self.fields['agence'].queryset = Client.objects.filter(
            Q(type_entite=Client.TYPE_AGENCE, actif=True) | Q(pk=agence_id)
        ).order_by('nom')
        if not self.is_bound:
            for field_name in ('prix', 'prix_affichage', 'prix_impression', 'prix_global'):
                initial_price = self.initial.get(
                    field_name,
                    self.fields[field_name].initial,
                )
                if initial_price in (None, 0):
                    self.initial[field_name] = None
                    self.fields[field_name].initial = None
        self.demande_client = None
        if self.demande_source:
            self.demande_client = self.demande_source.client or (
                Client.objects.filter(
                    email__iexact=self.demande_source.email or '\0',
                    type_entite=Client.TYPE_CLIENT,
                )
                .order_by('pk')
                .first()
            )
        reservations_qs = (
            Reservation.objects
            .filter(statut__in=[STATUT_EN_ATTENTE, STATUT_CONFIRMEE, STATUT_EXPIREE], auto_generee=False)
            .filter(Q(lignes__face__isnull=False) | ~Q(panneaux_confreres_reserves=[]))
            .select_related('client')
            .distinct()
            .order_by('client__nom', '-created_at')
        )
        if self.demande_source:
            if self.demande_client:
                reservations_qs = reservations_qs.filter(
                    client=self.demande_client,
                    date_debut__date__lte=self.demande_source.date_fin_souhaitee,
                    date_fin__date__gte=self.demande_source.date_debut_souhaitee,
                )
            else:
                reservations_qs = reservations_qs.none()
        reservations = list(reservations_qs)
        self.reservations_existantes = reservations
        demandes_qs = DemandeReservation.objects.filter(
            statut__in=(
                DemandeReservation.STATUT_NOUVELLE,
                DemandeReservation.STATUT_EN_COURS,
            ),
        ).select_related('client').prefetch_related(
            'faces_souhaitees__support',
            'supports_souhaites',
        ).order_by('-created_at')
        self.demandes_existantes = list(demandes_qs)
        if self.demande_source and all(demande.pk != self.demande_source.pk for demande in self.demandes_existantes):
            self.demandes_existantes.append(self.demande_source)
        for demande in self.demandes_existantes:
            demande.client_formulaire = demande.client or Client.objects.filter(
                email__iexact=demande.email or '\0', type_entite=Client.TYPE_CLIENT,
            ).order_by('pk').first()
        statuts_geres_par_actions = {
            Campagne.STATUT_EN_PAUSE,
            Campagne.STATUT_ANNULEE,
        }
        if self.instance.pk and self.instance.statut in statuts_geres_par_actions:
            self.fields['statut'].disabled = True
        else:
            self.fields['statut'].choices = [
                choice for choice in self.fields['statut'].choices
                if choice[0] not in statuts_geres_par_actions
            ]
        self.formulaire_simplifie = bool(self.demande_source or self.instance.exploitation_id)
        demande_periode = self.demande_source or (
            self.instance.exploitation.demande if self.instance.exploitation_id else None
        )
        if demande_periode and not self.instance.reservation_origine_id:
            for field in ('date_debut', 'date_fin'):
                self.fields[field].widget.attrs.update({
                    'min': demande_periode.date_debut_souhaitee.isoformat(),
                    'max': demande_periode.date_fin_souhaitee.isoformat(),
                })
        if self.formulaire_simplifie:
            champs_modifiables = {'nom', 'date_debut', 'date_fin', 'visuels_multiples'}
            if self.demande_source and self.demande_source.configuration_ecran:
                champs_modifiables.update({'prix', 'prix_global', 'contrat'})
                champs_modifiables.discard('date_debut')
                champs_modifiables.discard('date_fin')
            for nom, champ in self.fields.items():
                if nom not in champs_modifiables:
                    champ.disabled = True
        else:
            self.fields['date_fin'].widget.attrs['readonly'] = True
        self.reservation_source = None
        self.demande_reference_selected = False

        client_id = (
            (None if self.demande_source else self.data.get('client'))
            or (self.instance.client_id if self.instance.pk else None)
            or self.initial.get('client')
        )

        if client_id:
            qs = Contrat.objects.filter(client_id=client_id, actif=True)
            self.fields['contrat'].queryset = qs
            self.fields['contrat'].label_from_instance = lambda contrat: (
                f"{contrat.reference} — {contrat.nom or contrat.get_type_document_display()} "
                f"({contrat.date_debut:%d/%m/%Y} – {contrat.date_fin:%d/%m/%Y})"
            )
        else:
            self.fields['contrat'].queryset = Contrat.objects.none()

    def clean_visuels_multiples(self):
        return self.cleaned_data.get('visuels_multiples', [])

    def faces_disponibles_pour_selection(self, date_debut, date_fin):
        campagnes_en_conflit = LigneCampagne.objects.filter(
            face_id=OuterRef('pk'),
        ).filter(
            Q(
                campagne__statut__in=(
                    Campagne.STATUT_EN_COURS,
                    Campagne.STATUT_A_VENIR,
                    Campagne.STATUT_TERMINEE,
                ),
                campagne__date_debut__lte=date_fin,
                campagne__date_fin__gte=date_debut,
            )
            | Q(
                campagne__statut=Campagne.STATUT_EN_PAUSE,
                campagne__date_debut__lte=date_fin,
                campagne__date_mise_en_pause__lte=date_fin,
            )
        )
        reservations_en_conflit = ReservationLigne.objects.filter(
            face_id=OuterRef('pk'),
            reservation__statut__in=(
                STATUT_EN_ATTENTE,
                STATUT_CONFIRMEE,
                STATUT_EXPIREE,
            ),
            reservation__date_debut__date__lte=date_fin,
            reservation__date_fin__date__gte=date_debut,
        )
        demandes_en_conflit = DemandeReservation.blocages_sur_periode(date_debut, date_fin).filter(
            faces_souhaitees=OuterRef('pk'),
        )
        faces_disponibles = (
            FacePanneau.objects
            .filter(
                support__type_support=Support.TYPE_PANNEAU,
                support__actif=True,
                support__etat__in=Support.ETATS_OPERATIONNELS,
                etat__in=Support.ETATS_OPERATIONNELS,
            )
            .annotate(
                _campagne_en_conflit=Exists(campagnes_en_conflit),
                _reservation_en_conflit=Exists(reservations_en_conflit),
                _demande_en_conflit=Exists(demandes_en_conflit),
            )
            .filter(
                _campagne_en_conflit=False,
                _reservation_en_conflit=False,
                _demande_en_conflit=False,
            )
            .select_related('support')
        )
        if self.face_selection_format:
            formats = FormatSupport.hors_ecran()
            codes_formats = formats.filter(
                Q(code__iexact=self.face_selection_format)
                | Q(categorie__iexact=self.face_selection_format)
            ).values_list('code', flat=True)
            faces_disponibles = faces_disponibles.filter(
                support__format__in=codes_formats,
            )
        if self.face_selection_ville:
            faces_disponibles = faces_disponibles.filter(
                support__ville__iexact=self.face_selection_ville,
            )
        return faces_disponibles

    def clean(self):
        cleaned = super().clean()
        for field_name in ('prix', 'prix_affichage', 'prix_impression'):
            if field_name in cleaned and cleaned[field_name] is None:
                cleaned[field_name] = Decimal('0')
        d1 = cleaned.get('date_debut')
        d2 = cleaned.get('date_fin')
        type_support = cleaned.get('type_support')
        contrat = cleaned.get('contrat')
        bon_commande_en_attente = cleaned.get('bon_commande_en_attente')
        reservation_reference = cleaned.get('reservation_reference', '').strip()
        client = cleaned.get('client')
        nombre_faces_temporaire = cleaned.get('nombre_faces_temporaire')
        demande_ecran = bool(
            self.demande_source and self.demande_source.configuration_ecran
        )
        demande_reference_selected = bool(
            self.demande_source
            and not demande_ecran
            and reservation_reference.casefold() == self.demande_source.reference.casefold()
        )
        self.demande_reference_selected = demande_reference_selected

        if (
            not self.instance.pk
            and not self.demande_source
            and not reservation_reference
            and type_support not in {'ecran', 'marche'}
            and d1
            and d2
            and (d2 - d1).days > 366
        ):
            self.add_error(
                'date_fin',
                "La réservation automatique des panneaux ne peut pas dépasser un an.",
            )

        if self.demande_source:
            if self.demande_client and client != self.demande_client:
                self.add_error(
                    'client',
                    "La campagne doit rester rattachée au client de la demande.",
                )
            elif not self.demande_client and client:
                self.add_error(
                    'client',
                    "Le client de cette demande sera créé automatiquement.",
                )

            if d1 and not self.demande_source.date_debut_souhaitee <= d1 <= self.demande_source.date_fin_souhaitee:
                self.add_error(
                    'date_debut',
                    "La date de début doit être comprise dans la période demandée.",
                )
            if d2 and not self.demande_source.date_debut_souhaitee <= d2 <= self.demande_source.date_fin_souhaitee:
                self.add_error(
                    'date_fin',
                    "La date de fin doit être comprise dans la période demandée.",
                )
            if (
                not demande_ecran
                and
                self.reservations_existantes
                and not reservation_reference
                and not demande_reference_selected
            ):
                self.add_error(
                    'reservation_reference',
                    "Choisissez une réservation du client pour reprendre ses faces réservées.",
                )

        if demande_reference_selected:
            if type_support != 'panneau':
                self.add_error('type_support', "La reprise des faces de la demande requiert le type Panneau.")
            elif not self.demande_source.faces_souhaitees.exists() and not self.demande_source.panneau_confrere:
                self.add_error('reservation_reference', "Cette demande ne contient aucune face de panneau.")
            cleaned['reservation_reference'] = ''

        elif reservation_reference:
            if not client:
                self.add_error(
                    'reservation_reference',
                    "Sélectionnez d’abord le client propriétaire de la réservation.",
                )
            elif cleaned.get('type_support') in {'ecran', 'marche'}:
                self.add_error(
                    'reservation_reference',
                    "Les faces d’une réservation ne peuvent être importées que dans une campagne de panneaux.",
                )
            else:
                reservation = (
                    Reservation.objects
                    .filter(
                        reference__iexact=reservation_reference,
                        client=client,
                        statut__in=[STATUT_EN_ATTENTE, STATUT_CONFIRMEE, STATUT_EXPIREE],
                        auto_generee=False,
                    )
                    .prefetch_related('lignes__face')
                    .first()
                )
                if (
                    reservation
                    and self.demande_source
                    and not Reservation.objects.filter(
                        pk=reservation.pk,
                        date_debut__date__lte=self.demande_source.date_fin_souhaitee,
                        date_fin__date__gte=self.demande_source.date_debut_souhaitee,
                    ).exists()
                ):
                    reservation = None
                if not reservation:
                    self.add_error(
                        'reservation_reference',
                        "Aucune réservation utilisable ne correspond à cette référence pour le client sélectionné.",
                    )
                elif not reservation.lignes.filter(face__isnull=False).exists() and not reservation.panneaux_confreres_reserves:
                    self.add_error(
                        'reservation_reference',
                        "Cette réservation ne contient aucune face de panneau à importer.",
                    )
                else:
                    self.reservation_source = reservation
                    reservation_debut = timezone.localdate(reservation.date_debut)
                    reservation_fin = timezone.localdate(reservation.date_fin)
                    if d1 and d1 < reservation_debut:
                        self.add_error(
                            'date_debut',
                            f"La date de début doit être au plus tôt le {reservation_debut:%d/%m/%Y}, "
                            "selon la période de la réservation.",
                        )
                    if d2 and d2 > reservation_fin:
                        self.add_error(
                            'date_fin',
                            f"La date de fin ne peut pas dépasser le {reservation_fin:%d/%m/%Y}, "
                            "selon la période de la réservation.",
                        )

        if bon_commande_en_attente and contrat:
            self.add_error(
                'contrat',
                "Retirez le contrat associé si la fiche est encore en attente.",
            )

        if nombre_faces_temporaire:
            if self.instance.pk:
                self.add_error(
                    'nombre_faces_temporaire',
                    "La sélection automatique est disponible uniquement à la création.",
                )
            elif type_support in {'ecran', 'marche'}:
                self.add_error(
                    'nombre_faces_temporaire',
                    "La sélection automatique concerne les faces de panneaux, pas les écrans ni les emplacements de marché.",
                )
            elif reservation_reference or demande_reference_selected:
                self.add_error(
                    'nombre_faces_temporaire',
                    "La sélection automatique ne peut pas être combinée avec l’import d’une réservation ou d’une demande.",
                )
            elif not type_support:
                self.add_error(
                    'type_support',
                    "Choisissez le type Panneau pour sélectionner automatiquement des faces.",
                )
            elif not d1 or not d2:
                self.add_error(
                    'nombre_faces_temporaire',
                    "Renseignez les dates de début et de fin avant de sélectionner des faces.",
                )
            elif d1 <= d2:
                faces_disponibles = self.faces_disponibles_pour_selection(
                    d1, d2,
                )
                nombre_disponible = faces_disponibles.count()
                if nombre_disponible < nombre_faces_temporaire:
                    self.add_error(
                        'nombre_faces_temporaire',
                        f"Seulement {nombre_disponible} face(s) sont disponibles "
                        "pour cette catégorie, cette ville et cette période.",
                    )

        # 1. Validation des dates de campagne
        if d1 and d2 and d1 > d2:
            raise forms.ValidationError("La date de fin doit être après la date de début.")

        # 2. Validation spécifique au support écran
        if type_support == 'ecran':
            prix_global = cleaned.get('prix_global')
            prix_unitaire_spot = cleaned.get('prix')
            tarif_unitaire_renseigne = (
                prix_unitaire_spot is not None and prix_unitaire_spot > 0
            )
            campagne_ecran_nouvelle = (
                demande_ecran
                or prix_global is not None
                or tarif_unitaire_renseigne
                or self.instance.prix_global is not None
            )
            nombre_tarifs = (
                int(bool(contrat))
                + int(prix_global is not None)
                + int(tarif_unitaire_renseigne)
            )
            if campagne_ecran_nouvelle and nombre_tarifs != 1:
                self.add_error(
                    'prix_global',
                    "Choisissez soit un forfait global, soit un prix unitaire par spot, soit un contrat associé.",
                )
            if prix_global is not None or contrat or not tarif_unitaire_renseigne:
                cleaned['prix'] = Decimal('0')
            if campagne_ecran_nouvelle:
                cleaned['prix_affichage'] = Decimal('0')
                cleaned['prix_impression'] = Decimal('0')
            if d1 and d2 and contrat:
                if d1 < contrat.date_debut or d2 > contrat.date_fin:
                    raise forms.ValidationError(
                        f"Les dates de la campagne doivent être comprises dans la période du contrat "
                        f"({contrat.date_debut.strftime('%d/%m/%Y')} au {contrat.date_fin.strftime('%d/%m/%Y')})."
                    )
        elif cleaned.get('prix_global') is not None:
            self.add_error('prix_global', "Le forfait global est réservé aux campagnes écran.")

        if self.instance.pk and self.instance.type_support == 'marche' and type_support == 'panneau':
            cleaned['type_support'] = 'marche'
        return cleaned
class LigneCampagneForm(forms.ModelForm):
    TYPE_SUPPORT_CHOICES = [
        ('', '--- Sélectionner un type ---'),
        (Support.TYPE_PANNEAU, 'Panneau Statique'),
        (Support.TYPE_ECRAN, 'Écran Numérique'),
    ]

    type_support = forms.ChoiceField(
        choices=TYPE_SUPPORT_CHOICES,
        widget=forms.Select(attrs=S),
        required=True,
        label="Type d'affichage"
    )

    class Meta:
        model = LigneCampagne
        fields = [
            'type_support', 'support', 'face',
            'ordre_dans_boucle', 'visuel', 'notes',
            # ✅ NOUVEAU — champs spécifiques par écran
            'date_debut', 'date_fin',
            'duree_passage', 'frequence', 'tranches_horaires',
        ]
        widgets = {
            'support':           forms.Select(attrs={**S, 'id': 'id_support'}),
            'face':              forms.Select(attrs={**S, 'id': 'id_face'}),
            'ordre_dans_boucle': forms.NumberInput(attrs={**W, 'min': 0}),
            'visuel':            forms.FileInput(attrs={'class': 'form-control'}),
            'notes':             forms.Textarea(attrs={**W, 'rows': 2}),
            # ✅ NOUVEAU
            'date_debut':        forms.DateInput(attrs={**W, 'type': 'date'}),
            'date_fin':          forms.DateInput(attrs={**W, 'type': 'date'}),
            'duree_passage':     forms.Select(attrs=S),
            'frequence':         forms.Select(attrs=S),
            'tranches_horaires': forms.TextInput(attrs={**W, 'placeholder': 'Ex: 08:00-12:00, 14:00-18:00'}),
        }

    def __init__(self, *args, campagne=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.campagne = campagne

        # Les supports fonctionnels restent réservables même si une maintenance est à prévoir.
        supports_qs = Support.objects.filter(
            actif=True,
            etat__in=Support.ETATS_OPERATIONNELS,
        ).order_by('code')
        if self.instance.pk and self.instance.support_id:
            supports_qs = supports_qs | Support.objects.filter(
                pk=self.instance.support_id,
            )

        # Gestion du type sélectionné (via POST ou instance existante)
        selected_type = self.data.get('type_support')
        if not selected_type and self.instance.pk:
            selected_type = self.instance.support.type_support

        if selected_type:
            self.fields['support'].queryset = supports_qs.filter(type_support=selected_type)
        else:
            self.fields['support'].queryset = supports_qs
        self.fields['support'].label_from_instance = lambda support: (
            f"{support.code} — {support.nom}"
            + (f" (Ancien nom : {support.ancien_nom})" if support.ancien_nom else "")
        )

        # Gestion dynamique des faces pour les panneaux
        self.fields['face'].queryset = FacePanneau.objects.none()
        support_id = self.data.get('support') or (self.instance.support_id if self.instance.pk else None)
        if support_id:
            try:
                self.fields['face'].queryset = FacePanneau.objects.filter(support_id=support_id)
            except (ValueError, TypeError):
                pass

        # ✅ Les champs écran sont optionnels (ils héritent de la campagne si vides)
        for field in ['date_debut', 'date_fin', 'duree_passage', 'frequence', 'tranches_horaires']:
            self.fields[field].required = False

        # ✅ Afficher les valeurs par défaut de la campagne en placeholder/help_text
        if campagne:
            self.fields['date_debut'].widget.attrs['placeholder'] = str(campagne.date_debut)
            self.fields['date_fin'].widget.attrs['placeholder'] = str(campagne.date_fin)
            self.fields['tranches_horaires'].widget.attrs['placeholder'] = (
                f"Par défaut : {campagne.tranches_horaires or 'non défini'}"
            )
            self.fields['duree_passage'].help_text = (
                f"Laisser vide pour hériter de la campagne ({campagne.get_duree_passage_display() if campagne.duree_passage else 'non défini'})"
            )
            self.fields['frequence'].help_text = (
                f"Laisser vide pour hériter de la campagne ({campagne.get_frequence_display() if campagne.frequence else 'non défini'})"
            )

        # ✅ Masquer les champs écran si type panneau sélectionné (via CSS/JS côté template)
        if selected_type == Support.TYPE_PANNEAU:
            for field in ['duree_passage', 'frequence', 'tranches_horaires', 'date_debut', 'date_fin']:
                self.fields[field].widget.attrs['class'] = self.fields[field].widget.attrs.get('class', '') + ' d-none'

    def clean(self):
        cleaned = super().clean()
        type_support    = cleaned.get('type_support')
        support         = cleaned.get('support')
        face            = cleaned.get('face')
        date_debut      = cleaned.get('date_debut')
        date_fin        = cleaned.get('date_fin')
        duree           = cleaned.get('duree_passage') or (self.campagne.duree_passage if self.campagne else None)
        frequence       = cleaned.get('frequence') or (self.campagne.frequence if self.campagne else None)
        tranches        = cleaned.get('tranches_horaires') or (self.campagne.tranches_horaires if self.campagne else None)

        # Dates effectives (ligne ou campagne)
        date_debut_eff  = date_debut or (self.campagne.date_debut if self.campagne else None)
        date_fin_eff    = date_fin or (self.campagne.date_fin if self.campagne else None)

        # 1. Cohérence Type vs Support
        if support and type_support and support.type_support != type_support:
            raise forms.ValidationError("Le support sélectionné ne correspond pas au type choisi.")

        # 2. Validation des dates si fournies sur la ligne
        if date_debut and date_fin:
            if date_debut >= date_fin:
                raise forms.ValidationError("La date de début doit être antérieure à la date de fin.")
            # Vérifier que les dates de la ligne sont dans la période de la campagne
            if self.campagne:
                if date_debut < self.campagne.date_debut:
                    self.add_error('date_debut', "La date ne peut pas être avant le début de la campagne.")
                if date_fin > self.campagne.date_fin:
                    self.add_error('date_fin', "La date ne peut pas dépasser la fin de la campagne.")

        # 3. Validation Panneau
        if support and support.type_support == Support.TYPE_PANNEAU:
            if not face:
                self.add_error('face', "Veuillez choisir une face pour ce panneau.")

        # 4. Validation Écran
        if support and support.type_support == Support.TYPE_ECRAN:
            if not duree or not frequence:
                raise forms.ValidationError(
                    "Durée et fréquence sont obligatoires pour un écran "
                    "(définissez-les sur la ligne ou sur la campagne)."
                )
            if not tranches:
                raise forms.ValidationError(
                    "Les tranches horaires sont obligatoires pour un écran."
                )
            if not date_debut_eff or not date_fin_eff:
                raise forms.ValidationError(
                    "Les dates de diffusion sont obligatoires pour un écran."
                )

            # Disponibilité réelle sur l'écran
            if hasattr(support, 'ecran_info'):
                ecran = support.ecran_info
                is_ok, message = ecran.peut_accueillir_spot(
                    duree_sec=duree,
                    frequence_min=(frequence / 60),
                    date_debut=date_debut_eff,
                    date_fin=date_fin_eff
                )
                if not is_ok:
                    raise forms.ValidationError(f"Disponibilité insuffisante : {message}")

        return cleaned


class PreuveDiffusionForm(forms.ModelForm):
    date_heure = forms.DateTimeField(
        input_formats=['%Y-%m-%dT%H:%M', '%Y-%m-%dT%H:%M:%S'],
        widget=forms.DateTimeInput(
            attrs={'class': 'form-control', 'type': 'datetime-local'},
            format='%Y-%m-%dT%H:%M',
        ),
        label="Date et heure de diffusion",
    )

    class Meta:
        model = PreuveDiffusion
        fields = ['ligne', 'date_heure', 'photo', 'observations']
        widgets = {
            'ligne': forms.Select(attrs={'class': 'form-select'}),
            'photo': forms.ClearableFileInput(attrs={
                'class': 'form-control',
                'accept': 'image/*',
                'capture': 'environment',
            }),
            'observations': forms.Textarea(attrs={
                'class': 'form-control',
                'rows': 3,
                'placeholder': 'Observations facultatives sur la diffusion',
            }),
        }

    def __init__(self, *args, campagne, **kwargs):
        super().__init__(*args, **kwargs)
        self.campagne = campagne
        self.instance.campagne = campagne
        lignes = LigneCampagne.objects.filter(campagne=campagne).select_related(
            'support', 'face__support', 'emplacement__marche'
        )
        lignes = lignes.filter(
            Q(preuves_diffusion__isnull=True)
            | Q(preuves_diffusion__pk=self.instance.pk)
        ).distinct()
        self.fields['ligne'].queryset = lignes
        self.fields['ligne'].label_from_instance = self._label_ligne
        if self.instance.pk:
            self.fields['photo'].required = False
        if not self.is_bound and not self.instance.pk:
            now = timezone.localtime()
            date_diffusion = min(max(now.date(), campagne.date_debut), campagne.date_fin)
            self.initial.setdefault(
                'date_heure',
                timezone.make_aware(
                    datetime.combine(date_diffusion, now.time().replace(second=0, microsecond=0)),
                    timezone.get_current_timezone(),
                ),
            )

    @staticmethod
    def _label_ligne(ligne):
        if ligne.face_id:
            support = ligne.face.support
            return f"{support.code} — {support.nom} · Face {ligne.face.label}"
        if ligne.support_id:
            return f"{ligne.support.code} — {ligne.support.nom}"
        if ligne.emplacement_id:
            return f"{ligne.emplacement.marche.nom} · {ligne.emplacement.code}"
        return str(ligne)

    def clean_photo(self):
        photo = self.cleaned_data.get('photo')
        if photo and photo.size > 10 * 1024 * 1024:
            raise forms.ValidationError("La photo ne doit pas dépasser 10 Mo.")
        return photo

    def clean(self):
        cleaned_data = super().clean()
        ligne = cleaned_data.get('ligne')
        if ligne and ligne.campagne_id != self.campagne.pk:
            self.add_error('ligne', "Choisissez un support rattaché à cette campagne.")
        return cleaned_data

class FraisDiffusionForm(forms.Form):
    prix_affichage = forms.DecimalField(label="Affichage par face (FCFA)", required=False, min_value=0, max_digits=14, decimal_places=2)
    prix_impression = forms.DecimalField(label="Impression par face (FCFA)", required=False, min_value=0, max_digits=14, decimal_places=2)


class PanneauConfrereForm(forms.Form):
    nom = forms.CharField(label="Nom du confrère", max_length=150, required=False)
    ville = forms.CharField(label="Ville / localité", max_length=150, required=False)
    emplacement = forms.CharField(label="Emplacement du panneau", max_length=250, required=False)
    format = forms.CharField(
        label="Format", max_length=80, required=False,
        widget=forms.TextInput(attrs={'placeholder': 'Ex. 4 × 3 m'}),
    )
    nombre_faces = forms.IntegerField(label="Nombre de faces", min_value=1, required=False)

    def clean(self):
        data = super().clean()
        if self.has_changed():
            for field in self.fields:
                if field not in self.errors and data.get(field) in (None, ''):
                    self.add_error(field, "Renseignez ce champ pour le panneau du confrère.")
        return data


class DemandeGestionContactForm(forms.Form):
    """
    Étape « Client et agence » de la création d'une demande (staff).

    Formulaire à plat :
      - client (facultatif) : compte existant de type « client »
      - agence (facultative) : compte existant de type « agence »
      - coordonnées du demandeur (facultatives)
    Si aucun compte n'est sélectionné, les informations saisies permettent de créer
    automatiquement un nouveau compte client lors de l'enregistrement de la demande.
    """

    client = forms.ModelChoiceField(
        queryset=Client.objects.none(), required=False, label="Client",
        empty_label="— Aucun client sélectionné —",
        widget=forms.Select(attrs={'class': 'form-control-e3'}),
    )
    agence = forms.ModelChoiceField(
        queryset=Client.objects.none(), required=False, label="Agence",
        empty_label="— Aucune agence —",
        widget=forms.Select(attrs={'class': 'form-control-e3'}),
    )
    contact = forms.CharField(
        max_length=150, required=False, label="Contact principal",
        widget=forms.TextInput(attrs={'class': 'form-control-e3'}),
    )
    societe = forms.CharField(
        max_length=200, required=False, label="Nom de la société",
        widget=forms.TextInput(attrs={'class': 'form-control-e3'}),
    )
    telephone = forms.CharField(
        max_length=30, required=False, label="Téléphone",
        widget=forms.TextInput(attrs={'class': 'form-control-e3', 'type': 'tel'}),
    )
    email = forms.EmailField(
        required=False, label="E-mail",
        widget=forms.EmailInput(attrs={'class': 'form-control-e3'}),
    )
    whatsapp = forms.CharField(
        max_length=30, required=False, label="WhatsApp",
        widget=forms.TextInput(attrs={'class': 'form-control-e3', 'type': 'tel'}),
    )
    accepte_contact = forms.BooleanField(
        required=False, initial=True,
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}),
    )

    def __init__(self, *args, ignore_account_pks=(), **kwargs):
        super().__init__(*args, **kwargs)
        # Conservé pour compatibilité avec les vues (plus utilisé : plus de création de comptes).
        self.ignore_account_pks = {pk for pk in ignore_account_pks if pk}
        self.fields['client'].queryset = Client.objects.filter(
            actif=True,
        ).order_by('nom')
        self.fields['client'].label_from_instance = (
            lambda client: client.nom
        )
        self.fields['agence'].queryset = Client.objects.filter(
            actif=True,
        ).order_by('nom')
        self.fields['agence'].label_from_instance = (
            lambda client: client.nom
        )

    # ── Aides pour les vues ──────────────────────────────────────────────────
    def apply_staff_widget_attrs(self, form_id='form-etape1'):
        """Rattache chaque champ au <form> de l'étape (les champs sont rendus hors du <form>)."""
        for field in self.fields.values():
            widget = field.widget
            widget.attrs['form'] = form_id
            if not isinstance(widget, (forms.RadioSelect, forms.CheckboxInput)):
                widget.attrs['class'] = 'form-control-e3 staff-field-control'

    def session_payload(self):
        """Valeurs brutes à conserver en session entre l'étape 1 et le récapitulatif."""
        payload = {}
        for name in self.fields:
            value = self.cleaned_data.get(name)
            if isinstance(value, Client):
                value = str(value.pk)
            elif value is None:
                value = ''
            payload[name] = value
        return payload

    def clean(self):
        cleaned = super().clean()
        client = cleaned.get('client')
        agence = cleaned.get('agence')
        if client and agence and client.pk == agence.pk:
            self.add_error('agence', "Sélectionnez un compte différent du client.")

        contact = (cleaned.get('contact') or '').strip()
        societe = (cleaned.get('societe') or '').strip()
        telephone = (cleaned.get('telephone') or '').strip()
        whatsapp = (cleaned.get('whatsapp') or '').strip()
        email = (cleaned.get('email') or '').strip()

        principal = client or agence
        cleaned['new_client'] = None
        cleaned['new_agence'] = None

        if client:
            cleaned['primary'] = 'client'
            cleaned['type_compte'] = Client.TYPE_CLIENT
            cleaned['type_client'] = DemandeReservation.TYPE_CLIENT_EXISTANT
        elif agence:
            cleaned['primary'] = 'agence'
            cleaned['type_compte'] = Client.TYPE_AGENCE
            cleaned['type_client'] = DemandeReservation.TYPE_CLIENT_EXISTANT
        else:
            cleaned['primary'] = 'client'
            cleaned['type_compte'] = Client.TYPE_CLIENT
            cleaned['type_client'] = DemandeReservation.TYPE_CLIENT_NOUVEAU
            cleaned['new_client'] = {
                'nom': societe or contact or 'Nouvel établissement',
                'contact_nom': contact,
                'email': email,
                'telephone': telephone,
                'adresse': '',
                'actif': True,
                'type_entite': Client.TYPE_CLIENT,
            }

        cleaned['societe'] = societe or (principal.nom if principal else cleaned['new_client']['nom'])
        cleaned['nom_contact'] = contact or (client.contact_nom if client else '') or (principal.nom if principal else '')
        cleaned['email'] = email
        cleaned['telephone'] = telephone
        cleaned['whatsapp'] = whatsapp
        cleaned['adresse'] = client.adresse if client else (agence.adresse if agence else '')
        return cleaned
