from django.db import migrations
from django.db.models import Q


def rattacher_dossiers(apps, schema_editor):
    Demande = apps.get_model('campaigns', 'DemandeReservation')
    Dossier = apps.get_model('campaigns', 'Dossier')
    Evenement = apps.get_model('campaigns', 'EvenementDossier')
    db = schema_editor.connection.alias
    dossiers = Dossier.objects.using(db)
    demandes = Demande.objects.using(db).filter(dossier__isnull=True).values(
        'pk', 'reference', 'nom_campagne', 'reservation_id', 'campagne_id', 'traite_par_id',
    )
    for demande in demandes.order_by('pk').iterator():
        correspondances = Q()
        if demande['reservation_id']:
            correspondances |= Q(reservation_id=demande['reservation_id'])
        if demande['campagne_id']:
            correspondances |= Q(campagne_id=demande['campagne_id'])
        dossier = dossiers.filter(correspondances, demande__isnull=True).order_by('pk').first() if correspondances else None
        if dossier:
            dossier.demande_id = demande['pk']
            dossier.save(using=db, update_fields=['demande'])
        else:
            dossier = dossiers.create(
                demande_id=demande['pk'],
                titre=(demande['nom_campagne'] or f"Demande {demande['reference']}")[:180],
                responsable_id=demande['traite_par_id'],
            )
            Evenement.objects.using(db).create(
                dossier_id=dossier.pk, description='Dossier ouvert depuis la demande existante',
            )


class Migration(migrations.Migration):
    dependencies = [('campaigns', '0058_dossiers')]
    operations = [migrations.RunPython(rattacher_dossiers, migrations.RunPython.noop)]
