from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views import (
    TelepacParcelleViewSet, 
    ZoneAnalyseViewSet, 
    AnalyseCultureViewSet, 
    BandeSentinelViewSet,
    TaskStatusViewSet,
    CodesCulturesView,
    bande_tile_view,
    bande_tilejson_view,
    bandes_minimal_list_view,
    bandes_stats_view
)

router = DefaultRouter()
router.register(r'telepac', TelepacParcelleViewSet, basename='telepac')
router.register(r'zones', ZoneAnalyseViewSet, basename='zones')
router.register(r'analyses', AnalyseCultureViewSet, basename='analyses')
router.register(r'bandes', BandeSentinelViewSet, basename='bandes')
router.register(r'tasks', TaskStatusViewSet, basename='tasks')

urlpatterns = [
    # Routes personnalisées AVANT le router pour éviter les conflits
    path('bandes/minimal/', bandes_minimal_list_view, name='bandes-minimal'),
    path('bandes/stats/', bandes_stats_view, name='bandes-stats'),
    path('bandes/<int:bande_id>/tile/<int:z>/<int:x>/<int:y>.png', bande_tile_view, name='bande-tile'),
    path('bandes/<int:bande_id>/tilejson/', bande_tilejson_view, name='bande-tilejson'),
    path('codes-cultures/', CodesCulturesView.as_view(), name='codes-cultures'),
    path('', include(router.urls)),
]

