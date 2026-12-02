from django.db import migrations, models


def renseigner_impression_par_client(apps, schema_editor):
    Campagne = apps.get_model('campaigns', 'Campagne')
    Campagne.objects.using(schema_editor.connection.alias).filter(
        affiches_client_recues_le__isnull=False,
    ).update(impression_par_client=True)


class Migration(migrations.Migration):
    dependencies = [('campaigns', '0063_lignecommandedossier_tarif_nullable')]

    operations = [
        migrations.AddField(
            model_name='campagne', name='impression_par_client',
            field=models.BooleanField(default=False, verbose_name='Le client imprime ses affiches'),
        ),
        migrations.RunPython(renseigner_impression_par_client, migrations.RunPython.noop),
    ]
