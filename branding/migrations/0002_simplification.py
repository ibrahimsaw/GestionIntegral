from django.db import migrations, models


class Migration(migrations.Migration):
    """Lignes libres : plus de catalogue de tarifs, de catégories, d'unités ni de dimensions."""

    dependencies = [('branding', '0001_initial')]

    operations = [
        migrations.RemoveField(model_name='brandingligne', name='tarif'),
        migrations.RemoveField(model_name='brandingligne', name='pdv'),
        migrations.RemoveField(model_name='brandingligne', name='categorie'),
        migrations.RemoveField(model_name='brandingligne', name='detail'),
        migrations.RemoveField(model_name='brandingligne', name='unite'),
        migrations.RemoveField(model_name='brandingligne', name='longueur'),
        migrations.RemoveField(model_name='brandingligne', name='hauteur'),
        migrations.AlterField(model_name='brandingligne', name='designation',
                              field=models.TextField(verbose_name='Désignation')),
        migrations.DeleteModel(name='BrandingTarif'),
    ]
