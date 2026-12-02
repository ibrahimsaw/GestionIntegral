from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [('campaigns', '0066_demandereservation_tarif_mensuel_avec_quinzaine')]

    operations = [
        migrations.RenameField(
            model_name='demandereservation',
            old_name='tarif_mensuel_avec_quinzaine',
            new_name='tarif_mensuel_demande',
        ),
    ]
