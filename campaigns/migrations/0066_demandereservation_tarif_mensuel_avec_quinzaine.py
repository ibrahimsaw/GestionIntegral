from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('campaigns', '0065_renommer_dossier_en_exploitation')]

    operations = [
        migrations.AddField(
            model_name='demandereservation', name='tarif_mensuel_avec_quinzaine',
            field=models.BooleanField(default=False),
        ),
    ]
