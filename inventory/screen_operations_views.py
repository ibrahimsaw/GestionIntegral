from decimal import Decimal
from io import BytesIO

from django.contrib import messages
from django.db import IntegrityError, transaction
from django.db.models import Prefetch
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views import View
from weasyprint import HTML

from campaigns.mixins import StaffTechnicienRequiredMixin

from .models import ScreenEquipment, ScreenOperation, Support
from .screen_operations_forms import EquipmentForm, OperationForm, ScreenOrderForm
from .screen_operations_models import EQUIPMENT_TYPES, PARENT_TYPES


E = ScreenEquipment
K = ScreenOperation.Kind
ALLOWED_KINDS = {
    E.Kind.GENERATOR: [K.FAILURE, K.SERVICE, K.FUEL, K.RUNTIME],
    E.Kind.METER: [K.FAILURE, K.SERVICE, K.ELECTRICITY],
}


def screens():
    return Support.objects.filter(type_support='ecran')


def equipment_actions(equipment):
    return ALLOWED_KINDS.get(equipment.kind, [K.FAILURE, K.SERVICE])


def screen_summary(screen, today):
    rows = []
    primary = {item.kind: item for item in screen.operations_equipment if item.primary}
    equipment = []
    for kind, child_types in EQUIPMENT_TYPES.items():
        preferred = primary.get(kind, E(kind=kind))
        parents = [preferred, *(item for item in screen.operations_equipment if item.kind == kind and not item.primary)]
        children = {parent.pk: [] for parent in parents}
        for child in screen.operations_equipment:
            if child.kind in child_types:
                parent = next((item for item in child.dependencies.all() if item.pk in children), preferred)
                children[parent.pk].append(child)
        for parent in parents:
            equipment.append(parent)
            equipment.extend(children[parent.pk])
    monthly_reading = False
    for item in equipment:
        operations = item.history if item.pk else []
        failures = [op for op in operations if op.kind == K.FAILURE and not op.restored]
        latest_failure = next((op for op in operations if op.kind == K.FAILURE), None)
        service = next((op for op in operations if op.kind == K.SERVICE and op.date <= today), None)
        runtime = next(
            (op.hours for op in operations if op.hours is not None and op.date <= today), None,
        )
        due = bool(service and (
            (service.next_service and service.next_service <= today)
            or (
                service.next_service_hours is not None and runtime is not None
                and runtime >= service.next_service_hours
            )
        ))
        if item.kind == E.Kind.METER:
            monthly_reading = any(
                op.kind == K.ELECTRICITY and op.date.year == today.year and op.date.month == today.month
                and op.date <= today for op in operations
            )
        rows.append({
            'item': item,
            'is_child': item.kind in PARENT_TYPES,
            'child_types': [
                kind for kind in EQUIPMENT_TYPES.get(item.kind, [])
                if kind != E.Kind.METER or kind not in primary
            ] if item.pk and item.presence == E.Presence.PRESENT else [],
            'failures': failures,
            'to_monitor': bool(latest_failure and latest_failure.maintenance_id and latest_failure.maintenance.etat_apres == 'a_maintenir'),
            'repairing': any(op.repair_started for op in failures),
            'due': due,
            'service': service,
            'actions': [kind for kind in equipment_actions(item) if item.presence == E.Presence.PRESENT],
        })
    return rows, not monthly_reading and any(
        row['item'].kind == E.Kind.METER and row['item'].presence == E.Presence.PRESENT for row in rows
    )


def with_history(queryset):
    return queryset.prefetch_related(Prefetch(
        'equipment',
        queryset=E.objects.order_by('kind', 'pk').prefetch_related(
            'dependencies',
            Prefetch('operations', queryset=ScreenOperation.objects.select_related('maintenance').defer('order_pdf'), to_attr='history'),
        ),
        to_attr='operations_equipment',
    ))


class ScreenOperationsDashboard(StaffTechnicienRequiredMixin, View):
    def get(self, request):
        today = timezone.localdate()
        selected = request.GET.get('etat', '')
        rows = []
        for screen in with_history(screens()).order_by('code'):
            equipment, reading_due = screen_summary(screen, today)
            counts = {
                'manquant': sum(row['item'].presence == E.Presence.MISSING for row in equipment),
                'a_verifier': sum(row['item'].presence == E.Presence.UNKNOWN for row in equipment),
                'panne': sum(len(row['failures']) for row in equipment),
                'entretien': sum(row['due'] for row in equipment),
                'releve': int(reading_due),
            }
            if not selected or counts.get(selected):
                rows.append({'screen': screen, 'counts': counts})
        return render(request, 'inventory/screen_operations_dashboard.html', {'rows': rows, 'selected': selected})


class ScreenOperationsDetail(StaffTechnicienRequiredMixin, View):
    def get(self, request, uuid, equipment_pk=None):
        screen = get_object_or_404(with_history(screens()), uuid=uuid)
        context = self.build_context(screen, request.GET, equipment_pk)
        if equipment_pk is not None:
            return render(request, 'inventory/screen_equipment_detail.html', context)
        if context.get('period_error'):
            return HttpResponse(context['period_error'], status=400)
        return render(request, 'inventory/screen_operations_detail.html', context)

    @staticmethod
    def build_context(screen, filters, equipment_pk=None):
        today = timezone.localdate()
        equipment, reading_due = screen_summary(screen, today)
        selected_equipment = None
        attached_equipment = []
        if equipment_pk is not None:
            for index, row in enumerate(equipment):
                if row['item'].pk == equipment_pk and not row['is_child']:
                    for following in equipment[index + 1:]:
                        if not following['is_child']:
                            break
                        attached_equipment.append(following['item'])
                    break
            equipment = [row for row in equipment if row['item'].pk == equipment_pk]
            if not equipment:
                raise Http404
            selected_equipment = equipment[0]['item']
            reading_due = reading_due and selected_equipment.kind == E.Kind.METER
        history = []
        for item in [selected_equipment] if selected_equipment else screen.operations_equipment:
            previous_index = None
            for operation in reversed(item.history):
                operation.equipment = item
                if operation.kind == K.ELECTRICITY:
                    operation.kwh = (
                        operation.meter_index - previous_index
                        if previous_index is not None and not operation.new_meter else None
                    )
                    previous_index = operation.meter_index
                history.append(operation)
        history.sort(key=lambda operation: (operation.date, operation.pk), reverse=True)
        if selected_equipment:
            parent_kind = PARENT_TYPES.get(selected_equipment.kind)
            parent = next((item for item in selected_equipment.dependencies.all() if item.kind == parent_kind), None)
            return {
                'screen': screen, 'row': equipment[0], 'item': selected_equipment,
                'history': history, 'reading_due': reading_due,
                'attached_equipment': attached_equipment, 'parent_equipment': parent,
            }
        start_raw, end_raw = filters.get('du', ''), filters.get('au', '')
        period_error = ''
        try:
            start, end = parse_date(start_raw), parse_date(end_raw)
            if (start_raw and start is None) or (end_raw and end is None) or (start and end and start > end):
                raise ValueError
        except ValueError:
            start = end = None
            period_error = 'Période invalide.'
        costs = dict.fromkeys((K.FAILURE, K.SERVICE, K.FUEL, K.ELECTRICITY), Decimal(0))
        for operation in history:
            if operation.cost is not None and (not start or operation.date >= start) and (not end or operation.date <= end):
                costs[operation.kind] += operation.cost
        return {
            'screen': screen, 'equipment': equipment, 'history': history, 'reading_due': reading_due,
            'costs': costs, 'total_cost': sum(costs.values()), 'start': start, 'end': end,
            'period_error': period_error,
        }


class ScreenOperationsForm(StaffTechnicienRequiredMixin, View):
    def get(self, request, **kwargs):
        return self.edit(request, **kwargs)

    def post(self, request, **kwargs):
        return self.edit(request, **kwargs)

    def edit(self, request, uuid, kind=None, equipment_pk=None, operation_kind=None, operation_pk=None):
        screen = get_object_or_404(screens(), uuid=uuid)
        data = request.POST if request.method == 'POST' else None
        if operation_kind or operation_pk:
            if operation_pk:
                instance = get_object_or_404(ScreenOperation.objects.defer('order_pdf'), pk=operation_pk, equipment__screen=screen)
            else:
                item = get_object_or_404(E, pk=equipment_pk, screen=screen, presence=E.Presence.PRESENT)
                if operation_kind not in equipment_actions(item):
                    raise Http404
                instance = ScreenOperation(equipment=item, kind=operation_kind)
            if instance.kind in (K.FAILURE, K.SIGNAL, K.SERVICE):
                if instance.pk:
                    if not instance.maintenance_id:
                        raise Http404
                    return redirect('maintenance_update', pk=instance.maintenance_id)
                destination = reverse('maintenance_create', args=[screen.pk])
                return redirect(f'{destination}?equipment={instance.equipment_id}&type={instance.kind}')
            form = OperationForm(data, instance=instance)
            title = f'{instance.get_kind_display()} · {instance.equipment}'
            back_equipment = instance.equipment_id
        else:
            parent = None
            parent_pk = request.GET.get('parent')
            if parent_pk:
                if kind not in PARENT_TYPES or not parent_pk.isascii() or not parent_pk.isdecimal():
                    raise Http404
                parent = get_object_or_404(
                    E, pk=parent_pk, screen=screen, kind=PARENT_TYPES[kind], presence=E.Presence.PRESENT,
                )
            extra = parent is not None and E.objects.filter(screen=screen, kind=kind, primary=True).exists()
            instance = self.equipment_instance(screen, kind, equipment_pk, extra)
            form = EquipmentForm(data, instance=instance, initial={'parent': parent} if parent else None)
            title = str(instance)
            back_equipment = instance.pk or (parent.pk if parent else None)
        if request.method == 'POST':
            try:
                with transaction.atomic():
                    if form.is_valid():
                        saved = form.save()
                        messages.success(request, 'Enregistrement effectué.')
                        saved_equipment = saved.equipment_id if isinstance(saved, ScreenOperation) else saved.pk
                        return redirect('screen_equipment_detail', uuid=uuid, equipment_pk=saved_equipment)
            except IntegrityError:
                form.add_error(None, 'Un enregistrement existe déjà. Recharge la fiche avant de réessayer.')
        return render(request, 'inventory/screen_operations_form.html', {
            'screen': screen, 'title': title, 'form': form,
            'back_url': reverse('screen_equipment_detail', args=[uuid, back_equipment]) if back_equipment else None,
        })

    @staticmethod
    def equipment_instance(screen, kind, equipment_pk, extra):
        if equipment_pk:
            return get_object_or_404(E, screen=screen, pk=equipment_pk)
        if kind not in E.Kind.values:
            raise Http404
        if extra:
            if kind in (E.Kind.METER, E.Kind.GENERATOR):
                raise Http404
            return E(screen=screen, kind=kind, primary=False, presence=E.Presence.PRESENT)
        return E.objects.filter(screen=screen, kind=kind, primary=True).first() or E(
            screen=screen, kind=kind,
            presence=E.Presence.PRESENT if kind in PARENT_TYPES else E.Presence.UNKNOWN,
        )


class ScreenOrderCreate(StaffTechnicienRequiredMixin, View):
    def get(self, request, uuid, operation_pk):
        return self.process(request, uuid, operation_pk)

    def post(self, request, uuid, operation_pk):
        return self.process(request, uuid, operation_pk)

    def process(self, request, uuid, operation_pk):
        operation = get_object_or_404(
            ScreenOperation.objects.select_related('equipment__screen').defer('order_pdf'),
            pk=operation_pk, equipment__screen__uuid=uuid,
            equipment__screen__type_support='ecran', kind__in=[K.FAILURE, K.SERVICE], maintenance__isnull=False,
        )
        if operation.order_filename:
            return redirect('screen_order_download', uuid=uuid, operation_pk=operation_pk)
        form = ScreenOrderForm(request.POST if request.method == 'POST' else None, instance=operation)
        if request.method == 'POST' and form.is_valid():
            date = timezone.localdate()
            reference = operation.order_reference or f'BC-EXP-{operation.pk:06d}'
            html = render_to_string('inventory/screen_order_pdf.html', {
                'operation': operation, 'date': date, 'reference': reference,
            })
            pdf = HTML(string=html).write_pdf()
            ScreenOperation.objects.filter(pk=operation.pk, order_pdf__isnull=True).update(
                order_reference=reference, supplier=operation.supplier,
                ordered_amount=operation.ordered_amount, order_pdf=pdf,
                order_filename=f'bon-de-commande-{operation.pk}.pdf',
            )
            return redirect('maintenance_detail', pk=operation.maintenance_id)
        return render(request, 'inventory/screen_operations_form.html', {
            'screen': operation.equipment.screen, 'title': f'Bon de commande · {operation.equipment}',
            'form': form, 'submit_label': 'Générer le bon de commande',
            'back_url': reverse('maintenance_detail', args=[operation.maintenance_id]),
            'back_label': 'Retour à l’intervention',
            'order_operation': operation,
        })


class ScreenOrderDownload(StaffTechnicienRequiredMixin, View):
    def get(self, request, uuid, operation_pk):
        order = get_object_or_404(
            ScreenOperation, pk=operation_pk, equipment__screen__uuid=uuid,
            equipment__screen__type_support='ecran', order_pdf__isnull=False,
        )
        response = FileResponse(
            BytesIO(order.order_pdf), as_attachment=True,
            filename=order.order_filename, content_type='application/pdf',
        )
        response['Cache-Control'] = 'private, no-store'
        response['X-Content-Type-Options'] = 'nosniff'
        return response
