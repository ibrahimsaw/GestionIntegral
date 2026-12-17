from decimal import Decimal
from io import BytesIO

from django import forms
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied
from django.http import FileResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.views import View
from weasyprint import HTML

from campaigns.exploitation_models import Prestataire

from .models import MaintenancePurchaseOrder
from .views import _maintenance_management_queryset


class PurchaseOrderForm(forms.Form):
    prestataire = forms.ModelChoiceField(
        label='Prestataire', queryset=Prestataire.objects.filter(archive=False),
        empty_label='Choisir un prestataire',
        widget=forms.Select(attrs={'class': 'form-select'}),
    )


class PurchaseLineForm(forms.Form):
    designation = forms.CharField(
        label='Matériel, pièce ou prestation', max_length=200,
        widget=forms.TextInput(attrs={'class': 'form-control'}),
    )
    quantity = forms.IntegerField(
        label='Quantité', min_value=1, max_value=9999,
        widget=forms.NumberInput(attrs={'class': 'form-control'}),
    )
    price = forms.DecimalField(
        label='Prix unitaire (FCFA)', min_value=0, max_digits=12, decimal_places=2,
        widget=forms.NumberInput(attrs={'class': 'form-control'}),
    )


PurchaseLines = forms.formset_factory(
    PurchaseLineForm, extra=0, min_num=1, validate_min=True,
    max_num=20, validate_max=True, absolute_max=20, can_delete=True,
)


def purchase_order_or_404(request, pk, order_pk):
    return get_object_or_404(
        MaintenancePurchaseOrder.objects.select_related('maintenance__support'),
        pk=order_pk, maintenance_id=pk,
        maintenance__in=_maintenance_management_queryset(request.user),
    )


def purchase_order_url(pk, order_pk):
    return f"{reverse('maintenance_detail', args=[pk])}#maintenance-order-{order_pk}"


class MaintenancePurchaseCreateView(LoginRequiredMixin, View):
    def get(self, request, pk, order_pk=None):
        return self.process(request, pk, order_pk)

    def post(self, request, pk, order_pk=None):
        return self.process(request, pk, order_pk, request.POST)

    def process(self, request, pk, order_pk, data=None):
        order = purchase_order_or_404(request, pk, order_pk) if order_pk else None
        if order and order.cancelled_at:
            messages.error(request, 'Ce bon de commande est annulé.')
            return redirect(purchase_order_url(pk, order.pk))
        maintenance = order.maintenance if order else get_object_or_404(
            _maintenance_management_queryset(request.user).select_related('support'), pk=pk,
        )
        form = PurchaseOrderForm(data, initial={'prestataire': order.prestataire_id} if order else None)
        lines = PurchaseLines(data, initial=order.lines if order else None)
        if data is not None and form.is_valid() and lines.is_valid():
            articles = []
            total = Decimal('0')
            for line in lines.cleaned_data:
                if not line or line.get('DELETE'):
                    continue
                amount = line['quantity'] * line['price']
                total += amount
                articles.append({
                    'designation': line['designation'], 'quantity': line['quantity'],
                    'price': str(line['price']), 'amount': str(amount),
                })
            prestataire = form.cleaned_data['prestataire']
            values = dict(prestataire=prestataire, supplier=prestataire.nom, lines=articles, total=total)
            if order:
                updated = MaintenancePurchaseOrder.objects.filter(pk=order.pk, cancelled_at__isnull=True).update(**values)
                if updated:
                    messages.success(request, f'Bon de commande {order.reference} modifié.')
                else:
                    messages.error(request, 'Ce bon de commande a été annulé ou supprimé entre-temps.')
                    return redirect('maintenance_detail', pk=pk)
                return redirect(purchase_order_url(pk, order.pk))
            order = MaintenancePurchaseOrder.objects.create(maintenance=maintenance, **values)
            messages.success(request, f'Bon de commande {order.reference} créé.')
            return redirect('maintenance_detail', pk=maintenance.pk)
        return render(request, 'inventory/maintenance_purchase_form.html', {
            'maintenance': maintenance, 'form': form, 'lines': lines, 'order': order,
        })


class MaintenancePurchaseDetailView(LoginRequiredMixin, View):
    def get(self, request, pk, order_pk):
        order = purchase_order_or_404(request, pk, order_pk)
        return redirect(purchase_order_url(pk, order.pk))


class MaintenancePurchaseCancelView(LoginRequiredMixin, View):
    def post(self, request, pk, order_pk):
        if not request.user.is_admin:
            raise PermissionDenied
        order = purchase_order_or_404(request, pk, order_pk)
        if MaintenancePurchaseOrder.objects.filter(pk=order.pk, cancelled_at__isnull=True).update(cancelled_at=timezone.now()):
            messages.success(request, f'Bon de commande {order.reference} annulé.')
        return redirect('maintenance_detail', pk=pk)


class MaintenancePurchaseDeleteView(LoginRequiredMixin, View):
    def post(self, request, pk, order_pk):
        if not request.user.is_admin:
            raise PermissionDenied
        order = purchase_order_or_404(request, pk, order_pk)
        reference = order.reference
        order.delete()
        messages.success(request, f'Bon de commande {reference} supprimé.')
        return redirect('maintenance_detail', pk=pk)


class MaintenancePurchaseDownloadView(LoginRequiredMixin, View):
    def get(self, request, pk, order_pk):
        order = purchase_order_or_404(request, pk, order_pk)
        html = render_to_string('inventory/maintenance_purchase_pdf.html', {'order': order})
        response = FileResponse(
            BytesIO(HTML(string=html).write_pdf()), as_attachment=True,
            filename=f'{order.reference}.pdf', content_type='application/pdf',
        )
        response['Cache-Control'] = 'private, no-store'
        return response
