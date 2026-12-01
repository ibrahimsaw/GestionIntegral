from decimal import Decimal

from django import forms
from django.db.models import Q
from django.utils import timezone
from django.forms import formset_factory

from inventory.models import FacePanneau, FormatSupport

from .dossier_models import (
    CommandeDossier, Dossier, FacturePrestataire, LigneCommandeDossier,
    NaturePrestation, PoseDossier, Prestataire, TarifPrestataire,
)
from .models import Campagne, CampagneVisuel

DATE = forms.DateInput(format='%Y-%m-%d', attrs={'type': 'date'})
ACCEPT_DOCUMENT = '.pdf,.jpg,.jpeg,.png'


def affiches_pretes(campagne):
    if campagne.affiches_client_recues_le and campagne.affiches_client_recues_le <= timezone.localdate():
        return True
    impressions = campagne.commandes_prestataires.filter(nature=NaturePrestation.IMPRESSION)
    return impressions.exists() and not impressions.filter(
        Q(termine_le__isnull=True) | Q(termine_le__gt=timezone.localdate()),
    ).exists()


def choix_affiches(campagne):
    return campagne.visuels.exclude(fichier='').order_by('numero_affiche')


def affiches_posables(campagne):
    affiches = choix_affiches(campagne)
    if campagne.affiches_client_recues_le and campagne.affiches_client_recues_le <= timezone.localdate():
        return affiches
    lignes = LigneCommandeDossier.objects.filter(
        commande__campagne=campagne, commande__nature=NaturePrestation.IMPRESSION,
        commande__termine_le__lte=timezone.localdate(),
    )
    if lignes.filter(visuel__isnull=False).exists():
        return affiches.filter(pk__in=lignes.filter(quantite_realisee__gt=0).values('visuel_id'))
    return affiches


def lire_document(fichier):
    if not fichier:
        return None
    if fichier.size > 10 * 1024 * 1024:
        raise forms.ValidationError('La pièce jointe doit faire au plus 10 Mo.')
    contenu = fichier.read()
    if not contenu.startswith((b'%PDF-', b'\xff\xd8\xff', b'\x89PNG\r\n\x1a\n')):
        raise forms.ValidationError('Joignez un document PDF, JPEG ou PNG.')
    return contenu


class DocumentFormMixin:
    def clean_document(self):
        self.contenu_document = lire_document(self.cleaned_data.get('document'))
        return self.cleaned_data.get('document')


class BonClientDossierForm(DocumentFormMixin, forms.ModelForm):
    document = forms.FileField(
        label='Bon de commande du client', required=False,
        widget=forms.ClearableFileInput(attrs={'accept': ACCEPT_DOCUMENT}),
    )

    class Meta:
        model = Dossier
        fields = ['statut_bc_client', 'reference_bc_client', 'date_bc_client', 'document']
        widgets = {'date_bc_client': DATE}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs['class'] = 'form-select' if isinstance(field.widget, forms.Select) else 'form-control'

    def clean(self):
        data = super().clean()
        if data.get('statut_bc_client') == Dossier.BonClient.ATTENDU and (
            data.get('date_bc_client') or data.get('document')
        ):
            data['statut_bc_client'] = Dossier.BonClient.RECU
        return data

    def save(self, commit=True):
        dossier = super().save(commit=False)
        if self.contenu_document is not None:
            dossier.fichier_bc_client = self.contenu_document
            dossier.nom_bc_client = self.cleaned_data['document'].name
        if commit:
            dossier.save()
        return dossier


class PrestataireForm(forms.ModelForm):
    class Meta:
        model = Prestataire
        fields = ['nom', 'contact', 'telephone', 'email', 'adresse']


class RemisePigesForm(forms.ModelForm):
    class Meta:
        model = Campagne
        fields = ['affiches_client_recues_le', 'piges_remises_le']
        widgets = {champ: DATE for champ in fields}

    def clean(self):
        data = super().clean()
        for champ in self.Meta.fields:
            if data.get(champ) and data[champ] > timezone.localdate():
                self.add_error(champ, 'La date ne peut pas être future.')
        remise = data.get('piges_remises_le')
        if remise and remise != self.instance.piges_remises_le:
            poses = self.instance.poses.exclude(etat=PoseDossier.Etat.ANNULEE)
            faces_suivies = self.instance.poses.exclude(face__isnull=True).values('face_id')
            confreres_suivis = set(self.instance.poses.values_list('reference_confrere', flat=True))
            if (
                faces_de_la_campagne(self.instance).exclude(pk__in=faces_suivies).exists()
                or any(reference not in confreres_suivis for reference, _ in faces_confreres_de_la_campagne(self.instance))
                or poses.exclude(etat=PoseDossier.Etat.POSEE).exists()
                or poses.exclude(pige__in=[PoseDossier.Pige.VALIDEE, PoseDossier.Pige.NON_REQUISE]).exists()
                or poses.filter(date_pose__gt=remise).exists()
            ):
                self.add_error('piges_remises_le', 'Confirmez les poses et validez les piges avant de renseigner leur remise.')
        return data

    def save(self, commit=True):
        campagne = super().save(commit=False)
        if commit:
            campagne.save(update_fields=self.Meta.fields)
        return campagne


class TarifPrestataireForm(forms.ModelForm):
    class Meta:
        model = TarifPrestataire
        fields = ['nature', 'libelle', 'type_impression', 'format_support', 'ville', 'unite', 'prix_unitaire', 'actif']

    def clean(self):
        data = super().clean()
        if data.get('nature') == NaturePrestation.POSE and data.get('type_impression'):
            self.add_error('type_impression', 'Le type de matière s’applique aux tarifs d’impression.')
        if data.get('prix_unitaire') is not None and data['prix_unitaire'] < 0:
            self.add_error('prix_unitaire', 'Le prix doit être positif ou nul.')
        return data


class CommandeForm(forms.ModelForm):
    class Meta:
        model = CommandeDossier
        fields = ['nature', 'prestataire', 'prevu_le', 'lieu_livraison', 'instructions']
        widgets = {'prevu_le': DATE, 'instructions': forms.Textarea(attrs={'rows': 3})}

    def __init__(self, *args, campagne, nature, **kwargs):
        super().__init__(*args, **kwargs)
        self.campagne = campagne
        self.nature = nature
        self.fields['nature'].widget = forms.HiddenInput()
        self.fields['nature'].initial = nature
        self.fields['prevu_le'].required = True
        del self.fields['lieu_livraison']

    def clean_nature(self):
        if self.cleaned_data['nature'] != self.nature:
            raise forms.ValidationError('Le type de bon de commande est invalide.')
        if self.nature == NaturePrestation.POSE and not affiches_pretes(self.campagne):
            raise forms.ValidationError('Enregistrez la réception des affiches avant de commander la pose.')
        return self.nature


class LigneCommandeForm(forms.Form):
    tarif = forms.ModelChoiceField(queryset=TarifPrestataire.objects.none())
    quantite = forms.IntegerField(label='Quantité', min_value=1, max_value=100000)
    type_impression = forms.CharField(required=False, widget=forms.HiddenInput())
    visuel = forms.ModelChoiceField(label='Affiche de la campagne', queryset=CampagneVisuel.objects.none())
    format_support = forms.ModelChoiceField(label='Format', queryset=FormatSupport.objects.all(), required=False)
    ville = forms.CharField(label='Ville', max_length=100, required=False)
    lieux = forms.CharField(required=False, widget=forms.HiddenInput())
    surface_unitaire = forms.DecimalField(
        label='Surface par affiche (m²)', required=False, min_value=Decimal('0.01'), max_digits=9, decimal_places=2,
        help_text='Laissez vide pour reprendre la surface du format.',
    )
    poses = forms.ModelMultipleChoiceField(label='Faces et affiches à poser', queryset=PoseDossier.objects.none())
    complement = forms.CharField(label='Recto, verso, finition ou précision', required=False, max_length=240)
    prix_exceptionnel = forms.DecimalField(
        label='Prix exceptionnel (FCFA)', required=False, min_value=0, max_digits=14, decimal_places=2,
    )
    motif_prix = forms.CharField(label='Motif du prix exceptionnel', required=False, max_length=200)

    def __init__(self, *args, tarifs, campagne, nature, commande, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['tarif'].queryset = tarifs
        self.nature = nature
        if nature == NaturePrestation.IMPRESSION:
            self.fields['tarif'].label_from_instance = lambda tarif: (
                f'{tarif.libelle} · {tarif.prix_unitaire:g} FCFA / {tarif.unite}'
            )
            del self.fields['poses']
            del self.fields['visuel']
            self.fields['quantite'].label = 'Quantité à imprimer'
            self.fields['quantite'].help_text = 'Préremplie depuis la demande ; modifiez-la si nécessaire.'
            self.fields['format_support'].label_from_instance = lambda format_support: format_support.dimensions or format_support.code
            self.fields['format_support'].widget = forms.HiddenInput()
            self.fields['ville'].widget = forms.HiddenInput()
            self.fields['surface_unitaire'].widget = forms.HiddenInput()
            self.fields['lieux'].widget = forms.HiddenInput()
            villes = set(campagne.lignes.filter(face__isnull=False).values_list('face__support__ville', flat=True))
            villes.update(panneau.get('ville') for panneau in campagne.panneaux_confreres)
            self.villes = {ville.casefold(): ville for ville in villes if ville}
        else:
            for champ in ['visuel', 'format_support', 'ville', 'lieux', 'surface_unitaire', 'quantite', 'type_impression']:
                del self.fields[champ]
            disponibles = Q(commande__isnull=True)
            if commande:
                disponibles |= Q(commande=commande)
            self.fields['poses'].queryset = campagne.poses.filter(
                disponibles, visuel__isnull=False,
            ).exclude(etat=PoseDossier.Etat.ANNULEE).select_related('face__support', 'visuel')
            self.fields['poses'].label_from_instance = lambda pose: f'{pose.emplacement} · {pose.visuel.nom_affiche}'

    def clean(self):
        data = super().clean()
        if data.get('prix_exceptionnel') is not None and not data.get('motif_prix'):
            self.add_error('motif_prix', 'Indiquez le motif du prix exceptionnel.')
        tarif = data.get('tarif')
        if not tarif:
            return data
        if self.nature == NaturePrestation.IMPRESSION:
            if data.get('lieux', '') != self.initial.get('lieux', ''):
                self.add_error(None, 'Les lieux de cette ligne sont repris de la demande.')
            if data.get('type_impression') and tarif.type_impression != data['type_impression']:
                self.add_error('tarif', 'Le tarif ne correspond pas au type d’impression prévu.')
            format_initial = self.initial.get('format_id')
            format_support = data.get('format_support')
            if format_initial and (
                not format_support or str(format_initial) != str(format_support.pk)
            ):
                self.add_error('format_support', 'Le format de cette ligne ne peut pas être modifié.')
            ville = data.get('ville') or tarif.ville
            if not ville and len(self.villes) == 1:
                ville = next(iter(self.villes.values()))
            if (ville and self.villes and ville.casefold() not in self.villes) or (
                tarif.ville and ville and tarif.ville.casefold() != ville.casefold()
            ):
                self.add_error('ville', 'Choisissez une ville de la campagne correspondant au tarif.')
            villes_ligne = {valeur.casefold() for valeur in self.initial.get('villes', ())}
            if tarif.ville and villes_ligne and tarif.ville.casefold() not in villes_ligne:
                self.add_error('tarif', 'Le tarif ne correspond pas aux lieux de cette ligne.')
            data['ville'] = ville
            format_support = format_support or tarif.format_support
            if tarif.format_support_id and format_support != tarif.format_support:
                self.add_error('format_support', 'Ce format ne correspond pas au tarif sélectionné.')
            if not tarif.type_impression:
                self.add_error('tarif', 'Choisissez un tarif Dos bleu, Vinyle ou Bâche.')
            if not format_support:
                self.add_error('format_support', 'Indiquez le format de cette affiche.')
            else:
                data['format_support'] = format_support
                if format_support.superficie:
                    surface = Decimal(str(format_support.superficie))
                    if surface.is_finite() and 0 < surface < 10000000:
                        data['surface_unitaire'] = surface.quantize(Decimal('0.01'))
            if not data.get('surface_unitaire'):
                self.add_error('surface_unitaire', 'Indiquez la surface d’une affiche.')
        elif data.get('poses'):
            data['quantite'] = len(data['poses'])
            for pose in data['poses']:
                if pose.face_id and (
                    (tarif.format_support_id and pose.face.support.format != tarif.format_support.code)
                    or (tarif.ville and pose.face.support.ville.casefold() != tarif.ville.casefold())
                ):
                    self.add_error('poses', 'Le format et la ville des faces doivent correspondre au tarif choisi.')
                    break
        return data


LignesCommandeFormSet = formset_factory(
    LigneCommandeForm, extra=0, min_num=1, validate_min=True,
    max_num=40, validate_max=True, can_delete=True,
)


class SuiviCommandeForm(forms.ModelForm):
    class Meta:
        model = CommandeDossier
        fields = ['envoye_le', 'bat_valide_le', 'lance_le', 'termine_le', 'reception']
        widgets = {champ: DATE for champ in ['envoye_le', 'bat_valide_le', 'lance_le', 'termine_le']}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.nature != NaturePrestation.IMPRESSION:
            del self.fields['bat_valide_le']
        for ligne in self.instance.lignes.all():
            self.fields[f'realisee_{ligne.pk}'] = forms.IntegerField(
                label=f'Quantité réalisée · {ligne.description}',
                min_value=0, max_value=ligne.quantite, initial=ligne.quantite_realisee,
            )

    def clean(self):
        data = super().clean()
        emise = timezone.localdate(self.instance.emis_le)
        bat, lance, fin = (data.get(champ) for champ in ('bat_valide_le', 'lance_le', 'termine_le'))
        if self.instance.nature == NaturePrestation.IMPRESSION:
            if lance and (not bat or lance < bat):
                self.add_error('lance_le', 'Le lancement doit suivre la validation du BAT.')
            if fin and (not lance or fin < lance):
                self.add_error('termine_le', 'La réception doit suivre le lancement de l’impression.')
        for champ, date in [('bat_valide_le', bat), ('lance_le', lance), ('termine_le', fin)]:
            if date and (date < emise or date > timezone.localdate()):
                self.add_error(champ, 'Indiquez une date entre l’émission du bon et aujourd’hui.')
        return data


class FactureForm(DocumentFormMixin, forms.ModelForm):
    document = forms.FileField(
        label='Facture du prestataire', required=False,
        widget=forms.ClearableFileInput(attrs={'accept': ACCEPT_DOCUMENT}),
    )

    class Meta:
        model = FacturePrestataire
        fields = ['numero', 'date', 'echeance', 'montant', 'etat', 'document', 'notes']
        widgets = {'date': DATE, 'echeance': DATE, 'notes': forms.Textarea(attrs={'rows': 3})}

    def clean_numero(self):
        numero = self.cleaned_data['numero']
        if FacturePrestataire.objects.filter(commande=self.instance.commande, numero=numero).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError('Cette facture est déjà enregistrée pour ce bon de commande.')
        return numero

    def clean_montant(self):
        montant = self.cleaned_data['montant']
        if montant < 0:
            raise forms.ValidationError('Le montant doit être positif ou nul.')
        return montant

    def save(self, commit=True):
        facture = super().save(commit=False)
        if self.contenu_document is not None:
            facture.fichier = self.contenu_document
            facture.nom_fichier = self.cleaned_data['document'].name
        if commit:
            facture.save()
        return facture


def faces_de_la_campagne(campagne):
    return FacePanneau.objects.filter(lignes_campagne__campagne=campagne).distinct()


def faces_confreres_de_la_campagne(campagne):
    panneaux = campagne.panneaux_confreres
    for panneau in panneaux:
        if panneau.get('support_id'):
            nom = panneau.get('nom_support') or panneau.get('reference') or panneau['nom']
            for face in panneau.get('faces', ()):
                yield f"{panneau['support_id']}:{face}", f"{nom} · {panneau['ville']} · Face {face}"


class PoseForm(forms.ModelForm):
    class Meta:
        model = PoseDossier
        fields = ['face', 'emplacement', 'visuel', 'intervenant', 'date_prevue', 'date_pose', 'etat', 'notes']
        widgets = {'date_prevue': DATE, 'date_pose': DATE, 'notes': forms.Textarea(attrs={'rows': 3})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['emplacement'].required = False
        self.fields['face'].queryset = FacePanneau.objects.filter(
            Q(pk__in=faces_de_la_campagne(self.instance.campagne)) | Q(pk=self.instance.face_id),
        ).select_related('support').order_by('support__code', 'label')
        if self.instance.reference_confrere:
            self.fields['face'].disabled = True
        affiches = affiches_posables(self.instance.campagne)
        self.fields['visuel'].queryset = (
            affiches | choix_affiches(self.instance.campagne).filter(pk=self.instance.visuel_id)
        )
        self.fields['visuel'].label_from_instance = lambda visuel: visuel.nom_affiche
        self.fields['visuel'].required = True
        self.fields['visuel'].help_text = 'Les affiches reçues sont proposées.'
        if self.instance.commande_id and self.instance.commande.emis_le:
            self.fields['visuel'].disabled = True
            self.fields['face'].disabled = True
            self.fields['emplacement'].disabled = True

    def clean(self):
        data = super().clean()
        face = data.get('face')
        if face:
            if not data.get('emplacement'):
                data['emplacement'] = str(face)
            if self.instance.campagne.poses.filter(face=face).exclude(pk=self.instance.pk).exists():
                self.add_error('face', 'Cette face figure déjà dans le suivi des poses.')
        elif not data.get('emplacement'):
            self.add_error('emplacement', 'Choisissez une face ou indiquez l’emplacement.')
        if data.get('etat') == PoseDossier.Etat.POSEE and not data.get('date_pose'):
            self.add_error('date_pose', 'Indiquez la date réelle de pose.')
        if data.get('date_pose') and data['date_pose'] > timezone.localdate():
            self.add_error('date_pose', 'La date de pose ne peut pas être future.')
        if self.instance.pk and self.instance.pige in (PoseDossier.Pige.RECUE, PoseDossier.Pige.VALIDEE) and data.get('etat') != PoseDossier.Etat.POSEE:
            self.add_error('etat', 'La pose comporte une pige. Corrigez le suivi de la pige avant de modifier cet état.')
        if data.get('etat') in (PoseDossier.Etat.REPORTEE, PoseDossier.Etat.ANNULEE, PoseDossier.Etat.REPRISE) and not data.get('notes'):
            self.add_error('notes', 'Indiquez le motif du report, de l’annulation ou de la reprise.')
        return data


class PigePoseForm(forms.ModelForm):
    photo = forms.ImageField(
        label='Photo de pige', required=False, widget=forms.ClearableFileInput(attrs={'accept': '.jpg,.jpeg,.png'}),
    )

    class Meta:
        model = PoseDossier
        fields = ['pige', 'photo']

    def clean(self):
        data = super().clean()
        photo = data.get('photo')
        if photo:
            if photo.size > 10 * 1024 * 1024 or photo.image.format not in {'JPEG', 'PNG'}:
                self.add_error('photo', 'Joignez une photo JPEG ou PNG de 10 Mo au maximum.')
            else:
                data['pige'] = PoseDossier.Pige.RECUE
        if data.get('pige') in (PoseDossier.Pige.RECUE, PoseDossier.Pige.VALIDEE) and not (
            photo or self.instance.nom_photo or self.instance.photos_drive.exists()
        ):
            self.add_error('pige', 'Ajoutez une photo avant de recevoir ou valider la pige.')
        if data.get('pige') == PoseDossier.Pige.VALIDEE and self.instance.pige not in (
            PoseDossier.Pige.RECUE, PoseDossier.Pige.VALIDEE,
        ):
            self.add_error('pige', 'Marquez d’abord la pige comme reçue.')
        return data

    def save(self, commit=True):
        pose = super().save(commit=False)
        if photo := self.cleaned_data.get('photo'):
            pose.photo_pige = photo.read()
            pose.nom_photo = photo.name
        if commit:
            champs = ['pige', 'photo_pige', 'nom_photo'] if photo else ['pige']
            pose.save(update_fields=champs)
        return pose
