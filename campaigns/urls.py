from django.urls import include, path
from . import views
from .simulation_view import DemandeEcranDepuisSimulationView, SimulationCampagneEcranView


urlpatterns = [
    # Clients
    path('clients/', views.ClientListView.as_view(), name='client_list'),
    path('clients/creer/', views.ClientCreateView.as_view(), name='client_create'),
    path('clients/<int:pk>/', views.ClientDetailView.as_view(), name='client_detail'),
    path('clients/<int:pk>/modifier/', views.ClientUpdateView.as_view(), name='client_edit'),
    path('clients/<int:pk>/supprimer/', views.ClientDeleteView.as_view(), name='client_delete'),

    path('reservations/nouvelle/etape1/', views.AncienneCreationReservationView.as_view(), name='reservation_wizard_etape1'),
    path('clients/<int:client_pk>/reservations/nouvelle/etape1/', views.AncienneCreationReservationView.as_view(), name='reservation_wizard_etape1'),
    path('reservations/nouvelle/etape2/', views.AncienneCreationReservationView.as_view(), name='reservation_wizard_etape2'),
    path('reservations/nouvelle/etape3/', views.AncienneCreationReservationView.as_view(), name='reservation_wizard_etape3'),
    path('reservations/nouvelle/annuler/', views.AncienneAnnulationReservationView.as_view(), name='reservation_wizard_cancel'),
    path('clients/<int:client_pk>/reservations/create/',views.AncienneCreationReservationView.as_view(),name='reservation_create'),

    path('clients/<int:client_pk>/reservations/<int:resa_pk>/delete/',views.ReservationDeleteView.as_view(),name='reservation_delete'),
    path('clients/<int:client_pk>/reservations/<int:resa_pk>/',views.ReservationDetailView.as_view(),name='reservation_detail'),
    # À ajouter dans campaigns/urls.py, à côté des autres routes 'reservations'

    path('reservations/<int:pk>/', views.ReservationRedirectView.as_view(), name='reservation_detail_direct'),
    path('reservations/select-client/', views.AncienneCreationReservationView.as_view(), name='reservation_select_client'),
    path('reservations/', views.ReservationListView.as_view(), name='reservation_list'),

    # Avant
    path('api/check-dispos/', views.verifier_dispo_faces_api, name='api_check_dispo'),
    # Après
    path('api/check-dispos/<int:client_pk>/', views.verifier_dispo_faces_api, name='api_check_dispo'),
    # urls.py
    path('api/check-dispo/<int:client_pk>/', views.api_check_dispo, name='api_check_dispo'),
    path('api/dashboard/clients-actifs/', views.api_dashboard_clients_actifs, name='api_dashboard_clients_actifs'),
    path('api/dashboard/campagnes/<str:statut>/', views.api_dashboard_campagnes, name='api_dashboard_campagnes'),
    path('api/dashboard/client/<int:client_id>/campagnes/', views.api_dashboard_client_campagnes, name='api_dashboard_client_campagnes'),
    
    # Contrats
    path('contrats/creer/', views.ContratCreateView.as_view(), name='contrat_create'),
    path('contrats/creer/<int:client_pk>/', views.ContratCreateView.as_view(), name='contrat_create_for_client'),
    path('contrats/<int:pk>/', views.ContratDetailView.as_view(), name='contrat_detail'),
    path('contrats/<int:pk>/modifier/', views.ContratUpdateView.as_view(), name='contrat_edit'),
    path('contrats/<int:pk>/supprimer/', views.ContratDeleteView.as_view(), name='contrat_delete'),

    # Campagnes
    path('campaigns/', views.CampagneListView.as_view(), name='campagne_list'),
    path('campaigns/creer/', views.CampagneCreateUpdateView.as_view(), name='campagne_create'),
    path('campaigns/<int:pk>/', views.CampagneDetailView.as_view(), name='campagne_detail'),
    path('campaigns/<int:pk>/suivi/', include('campaigns.campagne_suivi_urls')),
    path('campaigns/<int:pk>/reconduire/', views.CampagneReconduireView.as_view(), name='campagne_reconduire'),
    path('campaigns/<int:pk>/reconduction/', views.CampagneReconductionView.as_view(), name='campagne_reconduction'),
    path('campaigns/<int:pk>/state/', views.CampagneStateChangeView.as_view(), name='campagne_state_change'),
    path('campaigns/<int:pk>/archive/', views.CampagneArchiveToggleView.as_view(), name='campagne_archive_toggle'),
    path('campaigns/<int:pk>/modifier/', views.CampagneCreateUpdateView.as_view(), name='campagne_edit'),
    path('campaigns/<int:pk>/lancer/', views.CampagneLancerView.as_view(), name='campagne_lancer'),
    path('campaigns/<int:pk>/supprimer/', views.CampagneDeleteView.as_view(), name='campagne_delete'),
    path('campaigns/<int:campagne_pk>/piges/ajouter/', views.PreuveDiffusionCreateView.as_view(), name='pige_create'),
    path('campaigns/selectionne/supprimer/', views.CampagneSelectedDeleteView.as_view(), name='campagne_selected_delete'),
    # Visuels
    path('visuels/<int:pk>/supprimer/', views.VisuelDeleteView.as_view(), name='supprimer_visuel'),
    path(
        'campaigns/<int:campagne_pk>/piges/<int:preuve_pk>/modifier/',
        views.PreuveDiffusionUpdateView.as_view(),
        name='pige_update',
    ),
    path(
        'campaigns/<int:campagne_pk>/piges/<int:preuve_pk>/supprimer/',
        views.PreuveDiffusionDeleteView.as_view(),
        name='pige_delete',
    ),

    # Lignes
    path('campaigns/<int:campagne_pk>/supports/manage/', views.SupportBulkActionView.as_view(), name='supports_add_bulk'),
    path('campaigns/<int:campagne_pk>/supports/manage/', views.SupportBulkActionView.as_view(), name='supports_edit_bulk'),

    # API
    path('api/disponibilite/', views.ApiCheckDisponibiliteView.as_view(), name='api_disponibilite'),
    path('api/contrats-client/<int:client_id>/', views.GetClientContratsView.as_view(), name='get_client_contrats'),
    path('campagnes/simulation-ecran/', SimulationCampagneEcranView.as_view(), name='simulation_ecran'),
    path(
        'campagnes/simulation-ecran/demande/',
        DemandeEcranDepuisSimulationView.as_view(),
        name='demande_ecran_simulation',
    ),
    

    # ── Dashboard staff ───────────────────────────────────────────────────────
    path('',views.DashboardView.as_view(),name='dashboard'),

    # ── Gestion des demandes ──────────────────────────────────────────────────


    # ── AJAX ──────────────────────────────────────────────────────────────────
    path('api/search-client/',views.AjaxSearchClientView.as_view(),name='ajax_search_client'),

    path('api/check-faces-dispo/',views.AjaxCheckFacesDispoView.as_view(),name='ajax_check_faces_dispo'),
    path('demandes/', views.DemandesListView.as_view(), name='demandes_liste'),
    path('demandes/supprimer/', views.DemandeSuppressionView.as_view(), name='demandes_supprimer'),
    path('demandes/<uuid:uuid_demande>/supprimer/', views.DemandeSuppressionView.as_view(), name='demande_supprimer'),
    path('demandes/nouvelle/', views.DemandeCreationView.as_view(), name='demande_creation'),
    path('demandes/nouvelle/etape2/', views.DemandeCreationEtape2View.as_view(), name='demande_creation_etape2'),
    path('demandes/nouvelle/visuels/<int:pk>/', views.DemandeVisuelApercuView.as_view(), name='demande_visuel_apercu'),
    path('demandes/nouvelle/etape3/', views.DemandeCreationEtape3View.as_view(), name='demande_creation_etape3'),
    path('demandes/<uuid:uuid>/', views.DemandeDetailView.as_view(), name='demande_detail'),
    path('demandes/<uuid:uuid>/visuels/<int:pk>/', views.DemandeVisuelDownloadView.as_view(), name='demande_visuel'),
    path('demandes/<uuid:uuid>/visuels/', views.DemandeVisuelsGestionView.as_view(), name='demande_visuels_gerer'),
    path(
        'demandes/<uuid:uuid>/autoriser-modification/',
        views.DemandeAutoriserModificationView.as_view(),
        name='demande_autoriser_modification',
    ),
    path(
        'demandes/<uuid:uuid>/modifier/',
        views.DemandeModifierView.as_view(),
        name='demande_modifier',
    ),
    path('demandes/<uuid:uuid>/prolonger-blocage/', views.DemandeProlongerBlocageView.as_view(), name='demande_prolonger_blocage'),
    path('demandes/<uuid:uuid>/valider/', views.DemandeValiderView.as_view(), name='demande_valider'),
    path('demandes/<uuid:uuid>/refuser/', views.DemandeRefuserView.as_view(), name='demande_refuser'),
    
    path('parc/format/<str:code>/', views.FormatDetailView.as_view(), name='format_detail'),
]
