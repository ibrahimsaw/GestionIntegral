from django.urls import path

from . import exploitation_views as vues

urlpatterns = [
    path('', vues.suivi_campagne, name='campagne_suivi'),
    path('commandes/nouvelle/', vues.commande_creer, name='exploitation_commande_create'),
    path('commandes/<int:commande_pk>/', vues.commande_detail, name='exploitation_commande_detail'),
    path('commandes/<int:commande_pk>/modifier/', vues.commande_creer, name='exploitation_commande_edit'),
    path('commandes/<int:commande_pk>/annuler/', vues.commande_annuler, name='exploitation_commande_annuler'),
    path('commandes/<int:commande_pk>/supprimer/', vues.commande_supprimer, name='exploitation_commande_supprimer'),
    path('commandes/<int:commande_pk>/emettre/', vues.commande_emettre, name='exploitation_commande_emettre'),
    path('commandes/<int:commande_pk>/pdf/', vues.commande_pdf, name='exploitation_commande_pdf'),
    path('commandes/<int:commande_pk>/suivi/', vues.commande_suivi, name='exploitation_commande_suivi'),
    path('commandes/<int:commande_pk>/factures/nouvelle/', vues.facture_modifier, name='exploitation_facture_create'),
    path('commandes/<int:commande_pk>/factures/<int:facture_pk>/', vues.facture_modifier, name='exploitation_facture_edit'),
    path('commandes/<int:commande_pk>/factures/<int:facture_pk>/document/', vues.facture_document, name='exploitation_facture_document'),
    path('poses/<int:pose_pk>/photo/', vues.pose_photo, name='exploitation_pose_photo'),
    path('piges/drive/<int:fichier_pk>/apercu/', vues.pige_drive_apercu, name='campagne_pige_drive_apercu'),
]
