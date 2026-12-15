from django.conf import settings
from django.db import migrations, models
from django.db.models import F
import django.db.models.deletion


def copy_resolution_to_repair_actor(apps, schema_editor):
    Maintenance = apps.get_model('inventory', 'Maintenance')
    Maintenance.objects.using(schema_editor.connection.alias).filter(
        resolue_le__isnull=False,
        reparee_le__isnull=True,
    ).update(
        reparee_le=F('resolue_le'),
        reparee_par_id=F('resolue_par_id'),
    )


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0001_initial'),
        ('inventory', '0048_maintenance_single_report_lifecycle'),
    ]

    operations = [
        migrations.AddField(
            model_name='maintenance',
            name='reparee_le',
            field=models.DateTimeField(blank=True, null=True, verbose_name='Réparation effectuée le'),
        ),
        migrations.AddField(
            model_name='maintenance',
            name='reparee_par',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='reparations_effectuees',
                to=settings.AUTH_USER_MODEL,
                verbose_name='Réparation effectuée par',
            ),
        ),
        migrations.RunPython(copy_resolution_to_repair_actor, migrations.RunPython.noop),
    ]
