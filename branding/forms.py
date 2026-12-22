from django import forms
from django.db.models import Q

from campaigns.models import Client

from .models import BrandingDevis, BrandingLigne

DATE = {'type': 'date', 'class': 'form-control'}


class DevisForm(forms.ModelForm):
    class Meta:
        model = BrandingDevis
        fields = [
            'client', 'reference_client', 'commercial', 'date_proposition',
            'date_validite', 'date_livraison', 'notes',
        ]
        widgets = {
            'client': forms.Select(attrs={'class': 'form-select'}),
            'reference_client': forms.TextInput(attrs={'class': 'form-control'}),
            'commercial': forms.TextInput(attrs={'class': 'form-control'}),
            'date_proposition': forms.DateInput(attrs=DATE, format='%Y-%m-%d'),
            'date_validite': forms.DateInput(attrs=DATE, format='%Y-%m-%d'),
            'date_livraison': forms.DateInput(attrs=DATE, format='%Y-%m-%d'),
            'notes': forms.Textarea(attrs={'class': 'form-control', 'rows': 2}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        actuel = self.instance.client_id
        self.fields['client'].queryset = Client.objects.filter(Q(actif=True) | Q(pk=actuel)).order_by('nom')
        self.fields['client'].empty_label = 'Choisir un client'
        self.fields['date_proposition'].label = 'Date de demande'
        self.fields['date_validite'].required = False
        self.fields['date_validite'].help_text = 'Laissez vide : date de demande + 15 jours.'

    def clean(self):
        data = super().clean()
        debut, fin = data.get('date_proposition'), data.get('date_validite')
        if debut and fin and fin < debut:
            self.add_error('date_validite', 'La validité ne peut pas précéder la date de demande.')
        return data


class LigneForm(forms.ModelForm):
    class Meta:
        model = BrandingLigne
        fields = ['designation', 'prix_unitaire', 'quantite']
        widgets = {
            'designation': forms.Textarea(attrs={
                'class': 'form-control br-description-field',
                'rows': 1,
                'placeholder': 'Description de la prestation',
            }),
            'prix_unitaire': forms.NumberInput(attrs={'class': 'form-control form-control-sm', 'step': '1', 'min': '0'}),
            'quantite': forms.NumberInput(attrs={'class': 'form-control form-control-sm', 'step': '0.01', 'min': '0.01'}),
        }


LigneFormSet = forms.inlineformset_factory(
    BrandingDevis, BrandingLigne, form=LigneForm, extra=0, can_delete=True,
    min_num=1, validate_min=True, max_num=60, validate_max=True,
)
