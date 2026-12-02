from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('campaigns', '0062_lignecommandedossier_lieux'),
    ]

    operations = [
        migrations.AlterField(
            model_name='lignecommandedossier',
            name='tarif',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=models.PROTECT,
                to='campaigns.tarifprestataire',
            ),
        ),
    ]
