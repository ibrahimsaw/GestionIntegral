from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('campaigns', '0073_chargefixe_tarif_par_m2')]

    operations = [
        migrations.AddField(
            model_name='chargefixe', name='date_effet', field=models.DateField(blank=True, null=True, verbose_name='Date d’effet'),
        ),
    ]
