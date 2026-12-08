from django.core.files.base import ContentFile
from django.core.exceptions import ValidationError
from django.db import transaction

from .models import Campagne, CampagneVisuel, DemandeVisuel


def lire_visuels(fichiers):
    if not fichiers or len(fichiers) > 5 or any(not 0 < fichier.size <= 10 * 1024 * 1024 for fichier in fichiers):
        raise ValidationError('Ajoutez de un à cinq visuels de 10 Mo chacun.')
    signatures = {'pdf': b'%PDF-', 'png': b'\x89PNG\r\n\x1a\n', 'jpg': b'\xff\xd8\xff', 'jpeg': b'\xff\xd8\xff'}
    contenus = set()
    for fichier in fichiers:
        contenu = fichier.read()
        signature = signatures.get(fichier.name.rsplit('.', 1)[-1].lower())
        if not signature or not contenu.startswith(signature):
            raise ValidationError('Sélectionnez des visuels au format PDF, PNG ou JPEG.')
        if contenu not in contenus:
            contenus.add(contenu)
            yield fichier.name, contenu


def ajouter_visuels_campagne(campagne, visuels):
    fichiers_crees = []
    try:
        with transaction.atomic():
            Campagne.objects.select_for_update().get(pk=campagne.pk)
            for nom, contenu in visuels:
                visuel = CampagneVisuel(campagne=campagne)
                visuel.fichier.save(nom, ContentFile(contenu), save=False)
                fichiers_crees.append(visuel.fichier)
                visuel.save()
    except Exception:
        for fichier in fichiers_crees:
            fichier.delete(save=False)
        raise


def reprendre_visuels_demande(campagne, demande):
    """Reprend les fichiers de la demande pour une campagne sans affiche."""
    with transaction.atomic():
        Campagne.objects.select_for_update().get(pk=campagne.pk)
        if campagne.visuels.exclude(fichier='').exists():
            return
        sources = DemandeVisuel.sans_doublons(demande.visuels.all())
        ajouter_visuels_campagne(campagne, ((source.nom, bytes(source.contenu)) for source in sources.iterator()))
