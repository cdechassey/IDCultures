from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views import (
    TelepacParcelleViewSet, 
    ZoneAnalyseViewSet, 
    AnalyseCultureViewSet, 
    TaskStatusViewSet,
    BandeSentinelViewSet,
    IndiceSentinelViewSet
)

router = DefaultRouter()
router.register(r'telepac', TelepacParcelleViewSet, basename='telepac')
router.register(r'zones', ZoneAnalyseViewSet, basename='zones')
router.register(r'analyses', AnalyseCultureViewSet, basename='analyses')
router.register(r'tasks', TaskStatusViewSet, basename='tasks')
router.register(r'bandes', BandeSentinelViewSet, basename='bandes')
router.register(r'indices', IndiceSentinelViewSet, basename='indices')

urlpatterns = [
    path('', include(router.urls)),
]

