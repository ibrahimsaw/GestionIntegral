from django.urls import path

from . import dossier_views as vues

urlpatterns = [
    path('', vues.liste, name='dossier_list'),
    path('lie/<str:source>/<int:pk>/', vues.dossier_lie, name='dossier_lie'),
    path('prestataires/', vues.prestataires, name='dossier_prestataires'),
    path('prestataires/nouveau/', vues.prestataire_modifier, name='dossier_prestataire_create'),
    path('prestataires/<int:pk>/', vues.prestataires, name='dossier_prestataire_detail'),
    path('prestataires/<int:pk>/modifier/', vues.prestataire_modifier, name='dossier_prestataire_edit'),
    path('prestataires/<int:pk>/tarifs/nouveau/', vues.tarif_modifier, name='dossier_tarif_create'),
    path('prestataires/<int:pk>/tarifs/<int:tarif_pk>/', vues.tarif_modifier, name='dossier_tarif_edit'),
    path('<int:pk>/', vues.detail, name='dossier_detail'),
    path('<int:pk>/bon-client/', vues.bc_client, name='dossier_bc_client'),
]
