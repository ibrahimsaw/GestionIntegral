from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("inventory", "0050_fournisseur"),
        ("integrations", "0003_fournisseur_prestataire"),
    ]
    operations = [
        migrations.RemoveField("tierssynchronise", "prestataire"),
        migrations.RenameField("tierssynchronise", "confrere", "fournisseur"),
    ]
