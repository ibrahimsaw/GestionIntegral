import django.db.models.deletion
from django.db import migrations, models


def numeroter_affiches(apps, schema_editor):
    Visuel = apps.get_model('campaigns', 'CampagneVisuel')
    visuels = Visuel.objects.using(schema_editor.connection.alias)
    campagne_precedente = None
    numero = 0
    for visuel in visuels.order_by('campagne_id', 'pk').iterator():
        if visuel.campagne_id != campagne_precedente:
            campagne_precedente = visuel.campagne_id
            numero = 0
        numero += 1
        visuels.filter(pk=visuel.pk).update(numero_affiche=numero)


def rattacher_reservations(apps, schema_editor):
    db = schema_editor.connection.alias
    Demande = apps.get_model('campaigns', 'DemandeReservation')
    Campagne = apps.get_model('campaigns', 'Campagne')
    for demande in Demande.objects.using(db).filter(
        reservation__isnull=False, campagne__isnull=False,
    ).values('reservation_id', 'campagne_id', 'reservation__dossier_id').order_by('pk').iterator():
        Campagne.objects.using(db).filter(
            pk=demande['campagne_id'], dossier_id=demande['reservation__dossier_id'], reservation_origine__isnull=True,
        ).update(reservation_origine_id=demande['reservation_id'])


class Migration(migrations.Migration):
    dependencies = [('campaigns', '0060_suivi_des_campagnes')]
    operations = [
        migrations.AddField(
            model_name='campagne', name='reservation_origine',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='campagnes_issues', to='campaigns.reservation'),
        ),
        migrations.RunPython(rattacher_reservations, migrations.RunPython.noop),
        migrations.AddField(
            model_name='campagnevisuel', name='numero_affiche',
            field=models.PositiveIntegerField(editable=False, null=True),
        ),
        migrations.RunPython(numeroter_affiches, migrations.RunPython.noop),
        migrations.AlterField(
            model_name='campagnevisuel', name='numero_affiche',
            field=models.PositiveIntegerField(editable=False),
        ),
        migrations.AddConstraint(
            model_name='campagnevisuel',
            constraint=models.UniqueConstraint(fields=('campagne', 'numero_affiche'), name='campagne_numero_affiche_unique'),
        ),
        migrations.AddField(
            model_name='commandedossier', name='lieu_livraison',
            field=models.CharField(blank=True, max_length=300, verbose_name='Lieu(x) de livraison'),
        ),
        migrations.AddField(
            model_name='lignecommandedossier', name='visuel',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, to='campaigns.campagnevisuel'),
        ),
        migrations.AddField(
            model_name='lignecommandedossier', name='affiche_libelle',
            field=models.CharField(blank=True, max_length=300),
        ),
        migrations.AddField(
            model_name='lignecommandedossier', name='format_support',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, to='inventory.formatsupport'),
        ),
        migrations.AddField(
            model_name='lignecommandedossier', name='format_libelle',
            field=models.CharField(blank=True, max_length=100),
        ),
        migrations.AddField(
            model_name='lignecommandedossier', name='ville',
            field=models.CharField(blank=True, max_length=100),
        ),
        migrations.AddField(
            model_name='lignecommandedossier', name='type_impression',
            field=models.CharField(blank=True, choices=[('dos_bleu', 'Dos bleu'), ('vinyle', 'Vinyle'), ('bache', 'Bâche')], max_length=12),
        ),
        migrations.AddField(
            model_name='lignecommandedossier', name='surface_unitaire',
            field=models.DecimalField(blank=True, decimal_places=2, max_digits=9, null=True),
        ),
        migrations.AddField(
            model_name='posedossier', name='visuel',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, to='campaigns.campagnevisuel'),
        ),
        migrations.AddField(
            model_name='posedossier', name='ligne_commande',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='poses_tarifees', to='campaigns.lignecommandedossier'),
        ),
    ]
