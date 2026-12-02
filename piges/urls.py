from django.urls import path

from .views import PigeFichierDeleteView, PigeFichierUpdateView, PigesLotUploadView, PigesUploadView

app_name = 'piges'

urlpatterns = [
    path('campagnes/<int:campagne_pk>/ajouter-en-lot/', PigesLotUploadView.as_view(), name='upload_lot'),
    path('campagnes/<int:campagne_pk>/poses/<int:pose_pk>/photos/', PigesUploadView.as_view(), name='upload_pose'),
    path(
        'campagnes/<int:campagne_pk>/ajouter/',
        PigesUploadView.as_view(),
        name='upload',
    ),
    path(
        'campagnes/<int:campagne_pk>/photos/<int:pige_pk>/modifier/',
        PigeFichierUpdateView.as_view(),
        name='photo_update',
    ),
    path(
        'campagnes/<int:campagne_pk>/photos/<int:pige_pk>/supprimer/',
        PigeFichierDeleteView.as_view(),
        name='photo_delete',
    ),
]
