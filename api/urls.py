from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views import (
    TelepacParcelleViewSet, 
    ZoneAnalyseViewSet, 
    AnalyseCultureViewSet, 
    BandeSentinelViewSet,
    TaskStatusViewSet,
    LegendesCulturesViewSet
)

router = DefaultRouter()
router.register(r'telepac', TelepacParcelleViewSet, basename='telepac')
router.register(r'zones', ZoneAnalyseViewSet, basename='zones')
router.register(r'analyses', AnalyseCultureViewSet, basename='analyses')
router.register(r'bandes', BandeSentinelViewSet, basename='bandes')
router.register(r'tasks', TaskStatusViewSet, basename='tasks')
router.register(r'legendes-cultures', LegendesCulturesViewSet, basename='legendes-cultures')

urlpatterns = [
    path('', include(router.urls)),
]

