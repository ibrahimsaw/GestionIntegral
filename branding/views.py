import base64
from io import BytesIO

from django.conf import settings
from django.contrib import messages
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.views import View
from django.views.generic import ListView
from weasyprint import HTML

from accounts.decorators import AdminRequiredMixin, StaffRequiredMixin
from campaigns.models import Client

from .config import DEVISE, EMETTEUR
from .forms import DevisForm, LigneFormSet
from .models import BrandingDevis


class DevisListView(StaffRequiredMixin, ListView):
    template_name = 'branding/devis_list.html'
    context_object_name = 'devis_list'
    paginate_by = 20

    def get_queryset(self):
        qs = BrandingDevis.objects.select_related('client')
        q = self.request.GET.get('q', '').strip()
        if q:
            qs = qs.filter(
                Q(reference__icontains=q) | Q(reference_client__icontains=q) | Q(client__nom__icontains=q)
                | Q(lignes__designation__icontains=q)
               
            ).distinct()
        statut = self.request.GET.get('statut', '')
        if statut in BrandingDevis.Statut.values:
            qs = qs.filter(statut=statut)
        client = self.request.GET.get('client', '')
        if client.isdigit():
            qs = qs.filter(client_id=client)
        return qs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        resume = {
            ligne['statut']: ligne
            for ligne in BrandingDevis.objects.values('statut').annotate(n=Count('id'), ttc=Sum('total_ht'))
        }
        ctx.update({
            'statuts': BrandingDevis.Statut.choices,
            'resume': [
                (valeur, libelle, resume.get(valeur, {}).get('n', 0), resume.get(valeur, {}).get('ttc') or 0)
                for valeur, libelle in BrandingDevis.Statut.choices
            ],
            'clients': Client.objects.filter(devis_branding__isnull=False).distinct().order_by('nom'),
            'filtres': {
                'q': self.request.GET.get('q', ''), 'statut': self.request.GET.get('statut', ''),
                'client': self.request.GET.get('client', ''),
            },
            'devise': DEVISE,
        })
        return ctx


class DevisSaveView(StaffRequiredMixin, View):
    """Création et modification d'un devis avec ses lignes."""

    template_name = 'branding/devis_form.html'

    def get_devis(self, pk):
        return get_object_or_404(BrandingDevis, pk=pk) if pk else None

    def get(self, request, pk=None):
        devis = self.get_devis(pk)
        if devis and not devis.modifiable:
            return self.verrouille(request, devis)
        initial = {}
        if devis is None:
            initial['commercial'] = request.user.get_full_name() or request.user.get_username()
            if request.GET.get('client', '').isdigit():
                initial['client'] = int(request.GET['client'])
        form = DevisForm(instance=devis, initial=initial)
        return self.rendu(request, devis, form, LigneFormSet(instance=devis))

    def post(self, request, pk=None):
        devis = self.get_devis(pk)
        if devis and not devis.modifiable:
            return self.verrouille(request, devis)
        form = DevisForm(request.POST, instance=devis)
        formset = LigneFormSet(request.POST, instance=devis or BrandingDevis())
        if form.is_valid() and formset.is_valid():
            with transaction.atomic():
                devis = form.save(commit=False)
                if devis.pk is None:
                    devis.created_by = request.user
                devis.save()
                formset.instance = devis
                formset.save(commit=False)  # prépare formset.deleted_objects
                for ligne in formset.deleted_objects:
                    ligne.delete()
                ordre = 0
                for sous_form in formset.forms:
                    if not sous_form.cleaned_data or sous_form.cleaned_data.get('DELETE'):
                        continue
                    ligne = sous_form.save(commit=False)
                    ligne.devis = devis
                    if sous_form.has_changed() or ligne.ordre != ordre or ligne.pk is None:
                        ligne.ordre = ordre
                        ligne.save()
                    ordre += 1
                devis.recalculer()
            messages.success(request, f'Demande {devis.reference} enregistrée.')
            return redirect('branding_devis_detail', pk=devis.pk)
        return self.rendu(request, devis, form, formset)

    def verrouille(self, request, devis):
        messages.error(request, 'Cette demande est verrouillée. Dupliquez-la pour en faire une nouvelle version.')
        return redirect('branding_devis_detail', pk=devis.pk)

    def rendu(self, request, devis, form, formset):
        return render(request, self.template_name, {
            'devis': devis, 'form': form, 'formset': formset,
            'devise': DEVISE,
        })


class DevisDetailView(StaffRequiredMixin, View):
    def get(self, request, pk):
        devis = get_object_or_404(BrandingDevis.objects.select_related('client', 'created_by'), pk=pk)
        return render(request, 'branding/devis_detail.html', {
            'devis': devis, 'lignes': devis.lignes_numerotees(), 'devise': DEVISE,
        })


class DevisStatutView(StaffRequiredMixin, View):
    def post(self, request, pk):
        devis = get_object_or_404(BrandingDevis, pk=pk)
        nouveau = request.POST.get('statut', '')
        if nouveau in dict(devis.statuts_suivants):
            devis.statut = nouveau
            devis.save(update_fields=['statut', 'updated_at'])
            messages.success(request, f'Demande {devis.reference} : {devis.get_statut_display().lower()}.')
        else:
            messages.error(request, 'Changement de statut impossible depuis le statut actuel.')
        return redirect('branding_devis_detail', pk=devis.pk)


class DevisDuplicateView(StaffRequiredMixin, View):
    def post(self, request, pk):
        copie = get_object_or_404(BrandingDevis, pk=pk).dupliquer(request.user)
        messages.success(request, f'Nouveau brouillon {copie.reference} créé à partir de la demande {pk}.')
        return redirect('branding_devis_edit', pk=copie.pk)


class DevisDeleteView(AdminRequiredMixin, View):
    def post(self, request, pk):
        devis = get_object_or_404(BrandingDevis, pk=pk)
        reference = devis.reference
        devis.delete()
        messages.success(request, f'Demande {reference} supprimée.')
        return redirect('branding_devis_list')


def _logo_base64():
    chemin = settings.BASE_DIR / 'static' / 'img' / 'logo.png'
    try:
        return base64.b64encode(chemin.read_bytes()).decode()
    except OSError:
        return ''


def _document_branding(pk):
    demande = get_object_or_404(BrandingDevis.objects.select_related('client'), pk=pk)
    lignes = demande.lignes_numerotees()
    if not lignes:
        raise Http404('Demande sans prestation')
    return {
        'devis': demande, 'lignes': lignes, 'emetteur': EMETTEUR,
        'logo': _logo_base64(), 'devise': DEVISE, 'design': settings.DESIGN_CONFIG,
    }


class DemandeApercuView(StaffRequiredMixin, View):
    def get(self, request, pk):
        response = render(request, 'branding/apercu.html', _document_branding(pk))
        response['Cache-Control'] = 'private, no-store'
        return response


class DevisPdfView(StaffRequiredMixin, View):
    def get(self, request, pk):
        contexte = _document_branding(pk)
        devis = contexte['devis']
        html = render_to_string('branding/devis_pdf.html', contexte)
        pdf = HTML(string=html, base_url=request.build_absolute_uri('/')).write_pdf()
        reponse = FileResponse(
            BytesIO(pdf), content_type='application/pdf',
            as_attachment=request.GET.get('download') == '1',
            filename=f"{devis.reference.replace('/', '-')}.pdf",
        )
        reponse['Cache-Control'] = 'private, no-store'
        return reponse
