from django.db import migrations
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone


def reouvrir_demandes(apps, schema_editor):
    demande = apps.get_model('campaigns', 'DemandeReservation')
    reservation = apps.get_model('campaigns', 'Reservation')
    campagne = apps.get_model('campaigns', 'Campagne')
    alias = schema_editor.connection.alias
    reservations_actives = reservation.objects.using(alias).filter(
        exploitation__demande_id=OuterRef('pk'),
    ).exclude(statut='annulee')
    campagnes = campagne.objects.using(alias).filter(exploitation__demande_id=OuterRef('pk'))
    demande.objects.using(alias).filter(
        statut='validee', exploitation__isnull=False, campagne__isnull=True,
    ).filter(
        Q(reservation__isnull=True) | Q(reservation__statut='annulee'),
        ~Exists(reservations_actives),
        ~Exists(campagnes),
    ).update(statut='en_cours', reservation=None, traite_le=None, updated_at=timezone.now())


class Migration(migrations.Migration):
    dependencies = [('campaigns', '0075_prestataire_identifiants')]

    operations = [migrations.RunPython(reouvrir_demandes, migrations.RunPython.noop)]
