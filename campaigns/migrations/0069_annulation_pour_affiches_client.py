import re

from django.db import migrations, models


def identifier_annulations_existantes(apps, schema_editor):
    commande = apps.get_model('campaigns', 'CommandeExploitation')
    evenement = apps.get_model('campaigns', 'EvenementExploitation')
    db = schema_editor.connection.alias
    suffixe = ' · Annulé : affiches fournies par le client'
    historique = evenement.objects.using(db).filter(description__endswith=suffixe)
    for entree in historique.iterator():
        reference = re.fullmatch(r'BC-(\d+)' + re.escape(suffixe), entree.description)
        if reference:
            commande.objects.using(db).filter(
                pk=int(reference[1]), campagne_id=entree.campagne_id, nature='impression',
                annulee_le__lte=entree.cree_le,
            ).filter(
                models.Q(campagne__impression_par_client=True)
                | models.Q(campagne__affiches_client_recues_le__isnull=False),
            ).update(annulee_pour_affiches_client=True)


class Migration(migrations.Migration):
    dependencies = [('campaigns', '0068_reserver_faces_et_annuler_brouillons')]

    operations = [
        migrations.AddField(
            model_name='commandeexploitation',
            name='annulee_pour_affiches_client',
            field=models.BooleanField(default=False, editable=False),
        ),
        migrations.RunPython(identifier_annulations_existantes, migrations.RunPython.noop),
    ]
