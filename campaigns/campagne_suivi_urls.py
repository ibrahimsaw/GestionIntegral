from django.urls import path

from . import dossier_views as vues

urlpatterns = [
    path('', vues.suivi_campagne, name='campagne_suivi'),
    path('commandes/nouvelle/', vues.commande_creer, name='dossier_commande_create'),
    path('commandes/<int:commande_pk>/', vues.commande_detail, name='dossier_commande_detail'),
    path('commandes/<int:commande_pk>/modifier/', vues.commande_creer, name='dossier_commande_edit'),
    path('commandes/<int:commande_pk>/emettre/', vues.commande_emettre, name='dossier_commande_emettre'),
    path('commandes/<int:commande_pk>/pdf/', vues.commande_pdf, name='dossier_commande_pdf'),
    path('commandes/<int:commande_pk>/suivi/', vues.commande_suivi, name='dossier_commande_suivi'),
    path('commandes/<int:commande_pk>/factures/nouvelle/', vues.facture_modifier, name='dossier_facture_create'),
    path('commandes/<int:commande_pk>/factures/<int:facture_pk>/', vues.facture_modifier, name='dossier_facture_edit'),
    path('commandes/<int:commande_pk>/factures/<int:facture_pk>/document/', vues.facture_document, name='dossier_facture_document'),
    path('poses/importer/', vues.poses_importer, name='dossier_poses_importer'),
    path('poses/nouvelle/', vues.pose_modifier, name='dossier_pose_create'),
    path('poses/<int:pose_pk>/', vues.pose_modifier, name='dossier_pose_edit'),
    path('poses/<int:pose_pk>/photo/', vues.pose_photo, name='dossier_pose_photo'),
    path('poses/<int:pose_pk>/pige/', vues.pige_pose, name='campagne_pose_pige'),
    path('piges/drive/<int:fichier_pk>/apercu/', vues.pige_drive_apercu, name='campagne_pige_drive_apercu'),
]
