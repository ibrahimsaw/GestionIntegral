from django import forms
from django.utils import timezone

from .models import ScreenEquipment, ScreenOperation
from .screen_operations_models import PARENT_TYPES


class EquipmentForm(forms.ModelForm):
    class Meta:
        model = ScreenEquipment
        fields = ['presence', 'name', 'reference', 'notes']

    parent = forms.ModelChoiceField(queryset=ScreenEquipment.objects.none(), label='Équipement principal', required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        parent_kind = PARENT_TYPES.get(self.instance.kind)
        if not parent_kind:
            del self.fields['parent']
            return
        parents = ScreenEquipment.objects.filter(screen=self.instance.screen, kind=parent_kind)
        self.fields['parent'].queryset = parents
        current_parent = self.instance.dependencies.filter(kind=parent_kind).first() if self.instance.pk else None
        self.initial.setdefault('parent', current_parent or parents.filter(primary=True).first())

    def clean(self):
        data = super().clean()
        if 'parent' in self.fields and not data.get('parent') and 'parent' not in self.errors:
            self.add_error('parent', 'Sélectionne l’équipement principal auquel rattacher cet élément.')
        return data

    def save(self, commit=True):
        item = super().save(commit=commit)
        if commit and 'parent' in self.fields:
            item.dependencies.set([self.cleaned_data['parent']])
        return item


K = ScreenOperation.Kind
OPERATION_FIELDS = {
    K.FUEL: ['date', 'liters', 'cost', 'notes'],
    K.ELECTRICITY: ['date', 'meter_index', 'new_meter', 'cost', 'notes'],
    K.RUNTIME: ['date', 'hours', 'notes'],
}


class OperationForm(forms.ModelForm):
    class Meta:
        model = ScreenOperation
        fields = list(dict.fromkeys(field for fields in OPERATION_FIELDS.values() for field in fields))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        fields = OPERATION_FIELDS[self.instance.kind]
        self.fields = {name: self.fields[name] for name in fields}
        if not self.instance.pk:
            self.initial['date'] = timezone.localdate()
        self.fields['date'].widget = forms.DateInput(format='%Y-%m-%d', attrs={'type': 'date'})
        for name, label, required in {
            K.FUEL: ('liters', 'Montant payé', True),
            K.ELECTRICITY: ('meter_index', 'Montant de la facture', False),
        }.values():
            if name in self.fields:
                self.fields[name].required = True
                self.fields['cost'].label = label
                self.fields['cost'].required = required
        if 'hours' in self.fields:
            self.fields['hours'].required = True

    def clean(self):
        data = super().clean()
        date = data.get('date')
        if not date:
            return data
        if self.instance.kind == K.ELECTRICITY:
            readings = self.instance.equipment.operations.filter(kind=K.ELECTRICITY).exclude(pk=self.instance.pk)
            if readings.filter(date__year=date.year, date__month=date.month).exists():
                self.add_error('date', 'Un relevé existe déjà pour ce mois.')
            index = data.get('meter_index')
            if index is not None:
                previous = readings.filter(date__lt=date).first()
                following = readings.filter(date__gt=date).order_by('date').first()
                if previous and not data.get('new_meter') and index < previous.meter_index:
                    self.add_error('meter_index', 'Index inférieur au relevé précédent. Indique un nouveau compteur si nécessaire.')
                if following and not following.new_meter and index > following.meter_index:
                    self.add_error('meter_index', 'Index supérieur au relevé suivant.')
        return data

    def save(self, commit=True):
        if commit and self.instance.pk:
            self.instance.save(update_fields=list(self.fields))
            return self.instance
        return super().save(commit=commit)


class ScreenOrderForm(forms.ModelForm):
    class Meta:
        model = ScreenOperation
        fields = ['supplier', 'ordered_amount']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.required = True
