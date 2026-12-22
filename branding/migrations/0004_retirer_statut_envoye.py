from django.db import migrations, models


def remettre_en_brouillon(apps, schema_editor):
    devis = apps.get_model("branding", "BrandingDevis")
    devis.objects.using(schema_editor.connection.alias).filter(statut="envoye").update(statut="brouillon")


class Migration(migrations.Migration):
    dependencies = [("branding", "0003_retire_mentions_client")]
    operations = [
        migrations.RunPython(remettre_en_brouillon, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="brandingdevis",
            name="statut",
            field=models.CharField("Statut", max_length=10, default="brouillon", choices=[
                ("brouillon", "Brouillon"), ("accepte", "Accepté"),
                ("refuse", "Refusé"), ("realise", "Réalisé"),
            ]),
        ),
    ]
