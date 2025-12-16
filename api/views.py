from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from django.contrib.gis.geos import GEOSGeometry
from django.views.generic import TemplateView
from django.db.models import Count, Q
from .models import TelepacParcelle, ZoneAnalyse, AnalyseCulture, BandeSentinel
from .serializers import (
    TelepacParcelleSerializer,
    ZoneAnalyseSerializer,
    ZoneAnalyseCreateSerializer,
    AnalyseCultureSerializer,
    BandeSentinelSerializer
)
from .services import SentinelHubService, CultureIdentificationService, TelepacService, TileDownloadService
from .tasks import (
    analyser_zone_task,
    analyser_parcelle_task,
    analyser_parcelles_depuis_tuiles_task,
    telecharger_bandes_analyse_task,
    telecharger_bandes_parcelle_5_ans_task,
    synchroniser_parcelles_rpg_task,
    chercher_parcelles_rpg_task,
    predire_ml_batch_task,
    train_model_task
)
from celery.result import AsyncResult
from .utils import (
    get_reference_year, 
    get_years_window, 
    nettoyer_dossiers_vides,
    collecter_dossiers_bandes_parcelle,
    collecter_dossiers_bandes_analyses
)


class TelepacParcelleViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = TelepacParcelle.objects.all()
    serializer_class = TelepacParcelleSerializer

    def get_queryset(self):
        queryset = super().get_queryset()
        annee = self.request.query_params.get('annee')
        code_culture = self.request.query_params.get('code_culture')
        zone_id = self.request.query_params.get('zone_id')
        
        if annee:
            queryset = queryset.filter(annee=annee)
        if code_culture:
            queryset = queryset.filter(code_culture=code_culture)
        if zone_id:
            try:
                zone = ZoneAnalyse.objects.get(pk=zone_id)
                queryset = queryset.filter(geometry__intersects=zone.geometry)
            except ZoneAnalyse.DoesNotExist:
                queryset = queryset.none()
        
        return queryset
    
    @action(detail=False, methods=['get'])
    def verifier_zone(self, request):
        """Vérifie la disponibilité des données Telepac pour une zone"""
        zone_id = request.query_params.get('zone_id')
        annee = request.query_params.get('annee')
        
        if not zone_id:
            return Response(
                {'error': 'Le paramètre zone_id est requis'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        try:
            annee_int = int(annee) if annee else None
        except ValueError:
            return Response(
                {'error': 'Le paramètre annee doit être un entier'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        service = TelepacService()
        resultat = service.verifier_disponibilite_zone(zone_id, annee_int)
        
        return Response(resultat, status=status.HTTP_200_OK)
    
    @action(detail=True, methods=['post'])
    def predire_culture(self, request, pk=None):
        """Prédit la culture d'une parcelle en utilisant le modèle ML"""
        from api.services import CultureIdentificationService
        
        parcelle = self.get_object()
        annee = request.data.get('annee', parcelle.annee)
        force = request.data.get('force', False)
        
        # Trouver ou créer l'analyse pour cette parcelle et année
        analyse, created = AnalyseCulture.objects.get_or_create(
            parcelle=parcelle,
            annee=annee,
            defaults={}
        )
        
        # Vérifier qu'il y a des bandes
        if analyse.bandes.count() < 3:
            return Response(
                {'error': f"L'analyse doit avoir au moins 3 bandes Sentinel pour la prédiction ML. Actuellement: {analyse.bandes.count()}"},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        try:
            service = CultureIdentificationService()
            analyse = service.predire_culture_ml(analyse, force=force)
            
            serializer = AnalyseCultureSerializer(analyse, context={'request': request})
            
            return Response({
                'analyse': serializer.data,
                'parcelle': TelepacParcelleSerializer(parcelle, context={'request': request}).data,
                'message': f'Prédiction ML effectuée: {analyse.libelle_culture} (confiance: {analyse.confiance:.2f})'
            }, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response(
                {'error': f'Erreur lors de la prédiction ML: {str(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )


class ZoneAnalyseViewSet(viewsets.ModelViewSet):
    queryset = ZoneAnalyse.objects.all()
    serializer_class = ZoneAnalyseSerializer
    pagination_class = None  # Désactiver la pagination pour cette vue

    def get_serializer_class(self):
        if self.action == 'create':
            return ZoneAnalyseCreateSerializer
        return ZoneAnalyseSerializer

    def create(self, request, *args, **kwargs):
        """Créer une zone et retourner la réponse avec le serializer de lecture"""
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        
        # Retourner avec le serializer de lecture pour avoir la géométrie correctement sérialisée
        read_serializer = ZoneAnalyseSerializer(instance, context={'request': request})
        headers = self.get_success_headers(read_serializer.data)
        return Response(read_serializer.data, status=status.HTTP_201_CREATED, headers=headers)

    def destroy(self, request, *args, **kwargs):
        """Supprime une zone et toutes les données associées (analyses, bandes, fichiers, dossiers)."""
        import os
        from django.conf import settings
        
        zone = self.get_object()

        # Collecter les informations avant suppression pour le nettoyage des fichiers
        analyses_qs = AnalyseCulture.objects.filter(zone=zone).select_related('parcelle').prefetch_related('bandes')
        parcelle_ids = list(
            analyses_qs.exclude(parcelle_id__isnull=True).values_list('parcelle_id', flat=True)
        )
        analyses_supprimees = analyses_qs.count()
        
        # Collecter les dossiers de bandes à nettoyer
        dossiers_bandes_a_verifier = collecter_dossiers_bandes_analyses(analyses_qs)
        
        # Collecter les dossiers de bandes basés sur les codes de parcelles
        parcelles = TelepacParcelle.objects.filter(id__in=parcelle_ids) if parcelle_ids else []
        for parcelle in parcelles:
            dossiers_bandes_a_verifier.update(
                collecter_dossiers_bandes_parcelle(parcelle.code_parcelle)
            )

        # Supprimer les analyses (les fichiers de bandes seront supprimés via le signal post_delete)
        analyses_qs.delete()

        # Supprimer les parcelles RPG utilisées par cette zone
        parcelles_supprimees = 0
        if parcelle_ids:
            parcelles_qs = TelepacParcelle.objects.filter(id__in=parcelle_ids)
            parcelles_supprimees = parcelles_qs.count()
            parcelles_qs.delete()

        # Nettoyer les dossiers vides de bandes
        bandes_base_dir = os.path.join(settings.MEDIA_ROOT, 'bandes_sentinel')
        if os.path.exists(bandes_base_dir):
            nettoyer_dossiers_vides(bandes_base_dir, list(dossiers_bandes_a_verifier))

        # Supprimer la zone
        zone.delete()

        return Response(
            {
                'message': 'Zone supprimée avec succès',
                'analyses_supprimees': analyses_supprimees,
                'parcelles_supprimees': parcelles_supprimees,
            },
            status=status.HTTP_200_OK,
        )

    @action(detail=True, methods=['post'])
    def reprendre_analyse(self, request, pk=None):
        """Reprend l'analyse là où elle s'est arrêtée (uniquement les parcelles non analysées)"""
        zone = self.get_object()
        annee = request.data.get('annee')
        if not annee:
            return Response(
                {'error': 'Le paramètre annee est requis'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        try:
            annee_int = int(annee)
        except ValueError:
            return Response(
                {'error': 'Le paramètre annee doit être un entier'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        # Trouver toutes les parcelles de la zone pour cette année
        telepac_service = TelepacService()
        parcelles_data = telepac_service.chercher_parcelles(zone, annee_int, utiliser_api=True)
        
        if not parcelles_data:
            return Response({
                'zone_id': zone.id,
                'annee': annee_int,
                'message': 'Aucune parcelle trouvée dans la zone',
                'parcelles_manquantes': 0,
                'status': 'no_parcelles'
            }, status=status.HTTP_200_OK)
        
        # Enregistrer les parcelles si nécessaire
        resultat_enregistrement = telepac_service.enregistrer_parcelles_zone(
            zone, 
            annees=[annee_int], 
            forcer_mise_a_jour=False
        )
        
        # Récupérer toutes les parcelles enregistrées
        parcelles_enregistrees = resultat_enregistrement.get('enregistrees', [])
        parcelles_mises_a_jour = resultat_enregistrement.get('mises_a_jour', [])
        toutes_parcelles = parcelles_enregistrees + parcelles_mises_a_jour
        
        # Trouver les parcelles qui n'ont pas d'analyse pour cette année
        parcelles_ids = [p.id for p in toutes_parcelles]
        analyses_existantes = AnalyseCulture.objects.filter(
            parcelle_id__in=parcelles_ids,
            annee=annee_int
        ).values_list('parcelle_id', flat=True)
        
        parcelles_manquantes_ids = [pid for pid in parcelles_ids if pid not in analyses_existantes]
        
        if not parcelles_manquantes_ids:
            return Response({
                'zone_id': zone.id,
                'annee': annee_int,
                'message': 'Toutes les parcelles ont déjà une analyse',
                'parcelles_manquantes': 0,
                'status': 'all_completed'
            }, status=status.HTTP_200_OK)
        
        # Télécharger / enregistrer les parcelles RPG avant de vérifier les tuiles
        telepac_service = TelepacService()
        telepac_service.enregistrer_parcelles_zone(zone, [annee_int], forcer_mise_a_jour=False)
        parcelles_qs = TelepacParcelle.objects.filter(id__in=parcelles_ids)
        
        # Vérifier si les tuiles sont téléchargées (Phase 1)
        tile_service = TileDownloadService()
        tiles = tile_service.decouper_region_en_tuiles(zone.geometry, annee_int, parcelles=parcelles_qs)
        
        if not tiles:
            return Response({
                'zone_id': zone.id,
                'annee': annee_int,
                'error': 'Aucune tuile Sentinel trouvée. Veuillez d\'abord lancer une analyse complète.',
                'parcelles_manquantes': len(parcelles_manquantes_ids),
                'status': 'no_tiles'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        # Construire les données des tuiles depuis les fichiers existants
        from django.conf import settings
        import glob
        import os
        tuiles_data = []
        for tile_data in tiles:
            tile_id = tile_data['tile_id']
            tuile_pattern = os.path.join(
                settings.MEDIA_ROOT, 'tiles_sentinel', tile_id, str(annee_int), '10m', '*.tif'
            )
            tuile_files = glob.glob(tuile_pattern)
            if tuile_files:
                # Grouper les parcelles par tuile
                parcelles_par_tuile = tile_service.grouper_parcelles_par_tuile(
                    TelepacParcelle.objects.filter(id__in=parcelles_manquantes_ids),
                    annee_int
                )
                if tile_id in parcelles_par_tuile:
                    for tuile_file in tuile_files:
                        # Extraire la date du nom de fichier si possible
                        date_match = None
                        import re
                        date_pattern = r'(\d{4}-\d{2}-\d{2})'
                        match = re.search(date_pattern, os.path.basename(tuile_file))
                        if match:
                            from datetime import datetime
                            try:
                                date_match = datetime.strptime(match.group(1), '%Y-%m-%d').date()
                            except:
                                pass
                        
                        tuiles_data.append({
                            'tile_id': tile_id,
                            'tuile_path': tuile_file,
                            'date': date_match,
                            'parcelles_ids': [p.id for p in parcelles_par_tuile[tile_id]]
                        })
        
        if not tuiles_data:
            return Response({
                'zone_id': zone.id,
                'annee': annee_int,
                'error': 'Aucune tuile téléchargée trouvée. Veuillez d\'abord lancer une analyse complète.',
                'parcelles_manquantes': len(parcelles_manquantes_ids),
                'status': 'no_tiles_files'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        # Lancer uniquement la Phase 2 pour les parcelles manquantes
        task = analyser_parcelles_depuis_tuiles_task.delay(
            parcelles_manquantes_ids,
            zone.id,
            annee_int,
            resolution=10,
            tuiles_data=tuiles_data
        )
        
        return Response({
            'zone_id': zone.id,
            'annee': annee_int,
            'task_id': task.id,
            'parcelles_manquantes': len(parcelles_manquantes_ids),
            'parcelles_total': len(parcelles_ids),
            'message': f'Reprise de l\'analyse pour {len(parcelles_manquantes_ids)} parcelle(s) manquante(s)',
            'async': True
        }, status=status.HTTP_202_ACCEPTED)
    
    @action(detail=True, methods=['post'])
    def analyser(self, request, pk=None):
        """Lance l'analyse de culture pour toutes les parcelles trouvées dans la zone (via Celery)"""
        zone = self.get_object()
        annees = request.data.get('annees')
        if not annees:
            annees = get_years_window()
        utiliser_api = request.data.get('utiliser_api', True)
        force = request.data.get('force', False)
        async_mode = request.data.get('async', True)  # Par défaut, utiliser Celery
        
        try:
            if async_mode:
                # Lancer les tâches Celery pour chaque année
                task_ids = []
                utiliser_tuiles = request.data.get('utiliser_tuiles', True)  # Par défaut, utiliser le pipeline optimisé
                for annee in annees:
                    task = analyser_zone_task.delay(
                        zone.id, 
                        annee, 
                        force=force, 
                        utiliser_api=utiliser_api,
                        utiliser_tuiles=utiliser_tuiles
                    )
                    task_ids.append({
                        'annee': annee,
                        'task_id': task.id,
                        'status': 'pending'
                    })
                
                return Response({
                    'zone': ZoneAnalyseSerializer(zone, context={'request': request}).data,
                    'tasks': task_ids,
                    'message': f'Analyse lancée en arrière-plan pour {len(annees)} année(s)',
                    'async': True
                }, status=status.HTTP_202_ACCEPTED)
            else:
                # Mode synchrone (pour compatibilité)
                service = CultureIdentificationService()
                all_analyses = []
                
                # Analyser pour chaque année
                for annee in annees:
                    analyses = service.analyser_zone(zone, annee, force=force, utiliser_api=utiliser_api)
                    all_analyses.extend([AnalyseCultureSerializer(a, context={'request': request}).data for a in analyses])
                
                # Récupérer toutes les parcelles trouvées
                parcelles_toutes_annees = []
                for annee in annees:
                    parcelles = service.telepac_service.chercher_parcelles(zone, annee, utiliser_api=utiliser_api)
                    parcelles_toutes_annees.extend(parcelles)
                
                # Rafraîchir la zone depuis la base de données pour avoir les analyses à jour
                zone.refresh_from_db()
                
                return Response({
                    'zone': ZoneAnalyseSerializer(zone, context={'request': request}).data,
                    'analyses': all_analyses,
                    'parcelles': parcelles_toutes_annees,
                    'total_analyses': len(all_analyses),
                    'total_parcelles': len(parcelles_toutes_annees),
                    'async': False
                }, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {'error': str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=True, methods=['get'])
    def verifier_telepac(self, request, pk=None):
        """Vérifie la disponibilité des données Telepac pour cette zone"""
        zone = self.get_object()
        annee = request.query_params.get('annee')
        
        try:
            annee_int = int(annee) if annee else None
        except ValueError:
            return Response(
                {'error': 'Le paramètre annee doit être un entier'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        service = TelepacService()
        resultat = service.verifier_disponibilite_zone(zone.id, annee_int)
        
        return Response(resultat, status=status.HTTP_200_OK)
    
    @action(detail=True, methods=['post'])
    def synchroniser_parcelles(self, request, pk=None):
        """Synchronise et enregistre toutes les parcelles de la zone depuis l'API Carto IGN (via Celery)"""
        zone = self.get_object()
        annees = request.data.get('annees') or get_years_window()
        forcer = request.data.get('forcer', False)
        async_mode = request.data.get('async', True)  # Par défaut, utiliser Celery
        
        try:
            if async_mode:
                # Lancer la tâche Celery
                task = synchroniser_parcelles_rpg_task.delay(zone.id, annees, forcer_mise_a_jour=forcer)
                
                return Response({
                    'zone': ZoneAnalyseSerializer(zone, context={'request': request}).data,
                    'task_id': task.id,
                    'message': 'Synchronisation des parcelles RPG lancée en arrière-plan',
                    'async': True
                }, status=status.HTTP_202_ACCEPTED)
            else:
                # Mode synchrone (pour compatibilité)
                service = TelepacService()
                resultat = service.enregistrer_parcelles_zone(zone, annees, forcer_mise_a_jour=forcer)
                
                return Response({
                    'zone': ZoneAnalyseSerializer(zone, context={'request': request}).data,
                    'parcelles_enregistrees': resultat['enregistrees'],
                    'parcelles_mises_a_jour': resultat['mises_a_jour'],
                    'total': resultat['total'],
                    'async': False
                }, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {'error': str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=True, methods=['get'])
    def parcelles(self, request, pk=None):
        """Récupère toutes les parcelles de la zone avec leurs géométries (via Celery si async=True)"""
        zone = self.get_object()
        annee = request.query_params.get('annee')
        async_mode = request.query_params.get('async', 'false').lower() == 'true'
        
        try:
            annee_int = int(annee) if annee else None
        except ValueError:
            return Response(
                {'error': 'Le paramètre annee doit être un entier'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        if async_mode:
            # Lancer la tâche Celery
            task = chercher_parcelles_rpg_task.delay(zone.id, annee_int, utiliser_api=True)
            
            return Response({
                'zone': ZoneAnalyseSerializer(zone, context={'request': request}).data,
                'task_id': task.id,
                'message': 'Recherche des parcelles RPG lancée en arrière-plan',
                'async': True
            }, status=status.HTTP_202_ACCEPTED)
        else:
            # Mode synchrone (par défaut pour cette action)
            service = TelepacService()
            parcelles = service.chercher_parcelles(zone, annee_int, utiliser_api=True)
            
            # Formater les résultats avec les géométries
            resultats = []
            for parcelle in parcelles:
                resultat = {
                    'code_parcelle': parcelle.get('code_parcelle'),
                    'annee': parcelle.get('annee'),
                    'code_culture': parcelle.get('code_culture'),
                    'libelle_culture': parcelle.get('libelle_culture'),
                    'surface_parcelle': parcelle.get('surface_parcelle'),
                    'surface_intersection': parcelle.get('surface_intersection'),
                    'pourcentage_couverture': parcelle.get('pourcentage_couverture'),
                    'source': parcelle.get('source'),
                    'geometry': parcelle.get('geometry')
                }
                resultats.append(resultat)
            
            return Response({
                'zone': ZoneAnalyseSerializer(zone, context={'request': request}).data,
                'parcelles': resultats,
                'total': len(resultats),
                'async': False
            }, status=status.HTTP_200_OK)
    
    @action(detail=True, methods=['get'])
    def tuiles_completes(self, request, pk=None):
        """Récupère les tuiles complètes téléchargées pour une zone"""
        import os
        import glob
        import rasterio
        from django.conf import settings
        
        zone = self.get_object()
        annee = request.query_params.get('annee')
        resolution = int(request.query_params.get('resolution', 10))
        
        if not annee:
            return Response(
                {'error': 'Le paramètre annee est requis'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        tile_service = TileDownloadService()
        telepac_service = TelepacService()
        # S'assurer que les parcelles RPG sont enregistrées (obligatoire pour le bbox)
        telepac_service.enregistrer_parcelles_zone(zone, [int(annee)], forcer_mise_a_jour=False)
        parcelles_qs = TelepacParcelle.objects.filter(geometry__intersects=zone.geometry, annee=int(annee))
        
        # Obtenir le bbox de la zone pour diagnostic
        zone_bbox = list(zone.geometry.extent) if zone.geometry else None  # [minx, miny, maxx, maxy]
        
        # Découper la région en tuiles MGRS (bbox union zone+parcelles obligatoire)
        tiles = tile_service.decouper_region_en_tuiles(zone.geometry, int(annee), parcelles=parcelles_qs)
        
        print(f"🔍 DIAGNOSTIC tuiles_completes - Zone {zone.id}, Année {annee}")
        print(f"   Zone bbox: {zone_bbox}")
        print(f"   Tuiles nécessaires (découpage): {len(tiles)}")
        print(f"   Tile IDs nécessaires: {[t.get('tile_id') for t in tiles]}")
        
        tuiles_info = []
        tuiles_manquantes = []
        
        for tile_data in tiles:
            tile_id = tile_data.get('tile_id')
            bbox_attendu = tile_data.get('bbox')
            
            if not tile_id:
                continue
            
            # Chercher le fichier TIFF de la tuile complète
            save_dir = os.path.join(settings.MEDIA_ROOT, 'tiles_sentinel', tile_id, str(annee), f'{resolution}m')
            tiff_pattern = os.path.join(save_dir, f"toutes_bandes_{resolution}m_*.tif")
            existing_tiffs = glob.glob(tiff_pattern)
            
            if existing_tiffs:
                # Prendre le fichier le plus récent
                existing_tiffs.sort(key=os.path.getmtime, reverse=True)
                tuile_path = existing_tiffs[0]
                
                # Lire les métadonnées de la tuile pour obtenir le bbox exact
                try:
                    with rasterio.open(tuile_path) as src:
                        bounds = src.bounds  # (minx, miny, maxx, maxy)
                        # Construire l'URL relative pour servir l'image
                        relative_path = os.path.relpath(tuile_path, settings.MEDIA_ROOT)
                        tuile_url = request.build_absolute_uri(f'/media/{relative_path}')
                        
                        bbox_tuile = list(bounds)
                        bbox_zone = zone_bbox
                        # Calculer la couverture
                        if bbox_zone and bbox_tuile:
                            coverage_x = min(bbox_tuile[2], bbox_zone[2]) - max(bbox_tuile[0], bbox_zone[0])
                            coverage_y = min(bbox_tuile[3], bbox_zone[3]) - max(bbox_tuile[1], bbox_zone[1])
                            zone_width = bbox_zone[2] - bbox_zone[0]
                            zone_height = bbox_zone[3] - bbox_zone[1]
                            coverage_pct_x = (coverage_x / zone_width * 100) if zone_width > 0 else 0
                            coverage_pct_y = (coverage_y / zone_height * 100) if zone_height > 0 else 0
                            print(f"   ✅ Tuile {tile_id}: trouvée")
                            print(f"      bbox tuile={bbox_tuile}, bbox zone={bbox_zone}")
                            print(f"      Couverture: {coverage_pct_x:.1f}% (x) x {coverage_pct_y:.1f}% (y)")
                        else:
                            print(f"   ✅ Tuile {tile_id}: trouvée, bbox={bbox_tuile}, bbox_attendu={bbox_attendu}")
                        
                        tuiles_info.append({
                            'tile_id': tile_id,
                            'bbox': list(bounds),  # [minx, miny, maxx, maxy]
                            'tuile_url': tuile_url,
                            'resolution': resolution,
                            'annee': int(annee)
                        })
                except Exception as e:
                    print(f"   ⚠ Erreur lors de la lecture de la tuile {tile_id}: {e}")
                    tuiles_manquantes.append(tile_id)
                    continue
            else:
                print(f"   ❌ Tuile {tile_id}: NON TROUVÉE (cherchée dans {save_dir})")
                tuiles_manquantes.append(tile_id)
        
        print(f"   Tuiles trouvées: {len(tuiles_info)}/{len(tiles)}")
        if tuiles_manquantes:
            print(f"   Tuiles manquantes: {tuiles_manquantes}")
        
        return Response({
            'zone_id': zone.id,
            'annee': int(annee),
            'zone_bbox': zone_bbox,
            'tuiles': tuiles_info,
            'total': len(tuiles_info),
            'total_necessaires': len(tiles),
            'tuiles_manquantes': tuiles_manquantes
        }, status=status.HTTP_200_OK)
    
    @action(detail=True, methods=['get'])
    def tuile_complete_bande(self, request, pk=None):
        """Extrait et sert une bande spécifique d'une tuile complète"""
        import os
        import glob
        import rasterio
        import numpy as np
        from PIL import Image
        from django.conf import settings
        from django.http import HttpResponse
        
        zone = self.get_object()
        annee = request.query_params.get('annee')
        tile_id = request.query_params.get('tile_id')
        bande = request.query_params.get('bande', 'B04')  # Par défaut B04
        resolution = int(request.query_params.get('resolution', 10))
        
        if not annee or not tile_id:
            return Response(
                {'error': 'Les paramètres annee et tile_id sont requis'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        # Chercher le fichier TIFF de la tuile complète
        save_dir = os.path.join(settings.MEDIA_ROOT, 'tiles_sentinel', tile_id, str(annee), f'{resolution}m')
        tiff_pattern = os.path.join(save_dir, f"toutes_bandes_{resolution}m_*.tif")
        existing_tiffs = glob.glob(tiff_pattern)
        
        if not existing_tiffs:
            return Response(
                {'error': f'Tuile {tile_id} non trouvée pour l\'année {annee}'},
                status=status.HTTP_404_NOT_FOUND
            )
        
        # Prendre le fichier le plus récent
        existing_tiffs.sort(key=os.path.getmtime, reverse=True)
        tuile_path = existing_tiffs[0]
        
        try:
            with rasterio.open(tuile_path) as src:
                # Trouver l'index de la bande
                band_idx = None
                for i in range(1, src.count + 1):
                    desc = src.descriptions[i - 1] if src.descriptions else None
                    if desc:
                        band_name = desc.split(' - ')[0] if ' - ' in desc else f"BAND{i}"
                        if band_name == bande:
                            band_idx = i - 1
                            break
                
                if band_idx is None:
                    return Response(
                        {'error': f'Bande {bande} non trouvée dans la tuile'},
                        status=status.HTTP_404_NOT_FOUND
                    )
                
                # Lire la bande (rasterio.read retourne un array 3D [band, height, width])
                band_data = src.read(band_idx + 1)  # rasterio utilise 1-indexed
                
                # Extraire la première (et seule) bande si nécessaire
                if len(band_data.shape) == 3:
                    band_data = band_data[0]
                
                # Normaliser les données avec normalisation adaptative
                from .services import _normaliser_bande_adaptative
                if band_data.dtype == np.float32 or band_data.dtype == np.float64:
                    normalized = _normaliser_bande_adaptative(band_data, gain_default=3.0, target_max=240)
                else:
                    normalized = band_data.astype(np.uint8)
                
                # Convertir en image PIL
                img = Image.fromarray(normalized, 'L')
                
                # Sauvegarder temporairement ou servir directement
                response = HttpResponse(content_type='image/png')
                img.save(response, format='PNG')
                return response
                
        except Exception as e:
            return Response(
                {'error': f'Erreur lors de l\'extraction de la bande: {str(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    


class AnalyseCultureViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = AnalyseCulture.objects.all()
    serializer_class = AnalyseCultureSerializer

    def get_queryset(self):
        queryset = super().get_queryset()
        zone_id = self.request.query_params.get('zone')
        parcelle_id = self.request.query_params.get('parcelle')
        annee = self.request.query_params.get('annee')
        
        if zone_id:
            queryset = queryset.filter(zone_id=zone_id)
        if parcelle_id:
            queryset = queryset.filter(parcelle_id=parcelle_id)
        if annee:
            queryset = queryset.filter(annee=annee)
        
        return queryset

    @action(detail=True, methods=['get'])
    def bandes(self, request, pk=None):
        """Récupère toutes les bandes Sentinel Hub pour cette analyse"""
        analyse = self.get_object()
        bandes = analyse.bandes.all()
        
        serializer = BandeSentinelSerializer(bandes, many=True, context={'request': request})
        
        return Response({
            'analyse': AnalyseCultureSerializer(analyse, context={'request': request}).data,
            'bandes': serializer.data,
            'total': len(serializer.data)
        }, status=status.HTTP_200_OK)
    
    @action(detail=True, methods=['post'])
    def predire_ml(self, request, pk=None):
        """Prédit la culture d'une analyse en utilisant le modèle ML"""
        from api.services import CultureIdentificationService
        
        analyse = self.get_object()
        force = request.data.get('force', False)
        
        # Vérifier qu'il y a des bandes
        if analyse.bandes.count() < 3:
            return Response(
                {'error': f"L'analyse doit avoir au moins 3 bandes Sentinel pour la prédiction ML. Actuellement: {analyse.bandes.count()}"},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        try:
            service = CultureIdentificationService()
            # Toujours forcer la prédiction ML lors d'un appel explicite à predire_ml
            # pour s'assurer qu'on obtient toujours le résultat du modèle, pas celui du RPG
            analyse = service.predire_culture_ml(analyse, force=True)
            
            # Vérifier que les probabilités sont bien dans donnees_sentinel
            import sys
            probabilites = analyse.donnees_sentinel.get('probabilites', {}) if analyse.donnees_sentinel else {}
            print(f"📊 API View - Probabilités dans analyse: {probabilites}", flush=True)
            print(f"📊 API View - Taille: {len(probabilites) if probabilites else 0}", flush=True)
            
            serializer = AnalyseCultureSerializer(analyse, context={'request': request})
            
            # Vérifier que les probabilités sont dans les données sérialisées
            serialized_data = serializer.data
            probabilites_serialisees = serialized_data.get('donnees_sentinel', {}).get('probabilites', {}) if serialized_data.get('donnees_sentinel') else {}
            print(f"📊 API View - Probabilités dans serializer.data: {probabilites_serialisees}", flush=True)
            print(f"📊 API View - Taille sérialisée: {len(probabilites_serialisees) if probabilites_serialisees else 0}", flush=True)
            sys.stdout.flush()
            
            conf = analyse.confiance or 0.0
            return Response({
                'analyse': serialized_data,
                'message': f'Prédiction ML effectuée: {analyse.libelle_culture} (confiance: {conf:.2f})'
            }, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response(
                {'error': f'Erreur lors de la prédiction ML: {str(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=False, methods=['post'])
    def predire_ml_batch(self, request):
        """Lance une prédiction ML en masse sur toutes les analyses (optionnellement filtrées par année)."""
        annee = request.data.get('annee')
        force = request.data.get('force', False)
        async_mode = request.data.get('async', True)
        try:
            if async_mode:
                task = predire_ml_batch_task.delay(annee, force)
                return Response({
                    'task_id': task.id,
                    'message': 'Batch de prédictions ML lancé en arrière-plan',
                    'async': True
                }, status=status.HTTP_202_ACCEPTED)
            else:
                service = CultureIdentificationService()
                qs = AnalyseCulture.objects.all().prefetch_related('bandes', 'parcelle')
                if annee:
                    qs = qs.filter(annee=annee)
                success = 0
                failed = 0
                for analyse in qs:
                    try:
                        if analyse.bandes.count() >= 3:
                            service.predire_culture_ml(analyse, force=force)
                            success += 1
                    except Exception:
                        failed += 1
                return Response({
                    'status': 'completed',
                    'success': success,
                    'failed': failed,
                    'async': False
                }, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['get'])
    def prediction_stats(self, request):
        """Retourne les statistiques de prédiction (global, par culture, par année)."""
        qs = AnalyseCulture.objects.all()
        total = qs.count()
        predicted = qs.filter(donnees_sentinel__prediction_ml=True).count()
        failed = qs.filter(donnees_sentinel__has_key='prediction_ml_error').count()
        denom = (predicted + failed) if (predicted + failed) > 0 else 1
        failure_rate = failed / denom

        stats_culture = list(
            qs.values('libelle_culture')
            .annotate(
                total=Count('id'),
                predicted=Count('id', filter=Q(donnees_sentinel__prediction_ml=True)),
                failed=Count('id', filter=Q(donnees_sentinel__has_key='prediction_ml_error')),
            )
            .order_by('-predicted')
        )

        stats_annee = list(
            qs.values('annee')
            .annotate(
                total=Count('id'),
                predicted=Count('id', filter=Q(donnees_sentinel__prediction_ml=True)),
                failed=Count('id', filter=Q(donnees_sentinel__has_key='prediction_ml_error')),
            )
            .order_by('annee')
        )

        return Response({
            'global': {
                'total': total,
                'predicted': predicted,
                'failed': failed,
                'failure_rate': failure_rate,
            },
            'par_culture': stats_culture,
            'par_annee': stats_annee,
        }, status=status.HTTP_200_OK)

    @action(detail=False, methods=['post'])
    def train_ml(self, request):
        """
        Lance un entraînement ML (ml/train.py) via Celery.
        Params attendus dans le body :
        - model_type: transformer|vit
        - num_epochs, batch_size, learning_rate, max_timesteps, min_bandes, output_dir, hub_repo, push_to_hub
        - async: bool (défaut True)
        """
        params = {
            "model_type": request.data.get("model_type", "transformer"),
            "num_epochs": int(request.data.get("num_epochs", 10)),
            "batch_size": int(request.data.get("batch_size", 8)),
            "learning_rate": float(request.data.get("learning_rate", 2e-5)),
            "max_timesteps": int(request.data.get("max_timesteps", 20)),
            "min_bandes": int(request.data.get("min_bandes", 5)),
            "output_dir": request.data.get("output_dir", "./models/checkpoints"),
            "hub_repo": request.data.get("hub_repo"),
            "push_to_hub": bool(request.data.get("push_to_hub", False)),
        }
        async_mode = request.data.get("async", True)
        try:
            if async_mode:
                task = train_model_task.delay(params)
                return Response({
                    "task_id": task.id,
                    "message": "Entraînement ML lancé en arrière-plan",
                    "async": True
                }, status=status.HTTP_202_ACCEPTED)
            else:
                result = train_model_task.apply(args=[params]).get()
                return Response({
                    "result": result,
                    "async": False
                }, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @action(detail=True, methods=['post'])
    def telecharger_bandes(self, request, pk=None):
        """Télécharge les bandes Sentinel Hub pour cette analyse (via Celery)"""
        analyse = self.get_object()
        resolution = request.data.get('resolution', 10)
        async_mode = request.data.get('async', True)
        
        try:
            if async_mode:
                # Lancer la tâche Celery
                task = telecharger_bandes_analyse_task.delay(analyse.id, resolution=resolution)
                
                return Response({
                    'analyse': AnalyseCultureSerializer(analyse, context={'request': request}).data,
                    'task_id': task.id,
                    'message': 'Téléchargement des bandes lancé en arrière-plan',
                    'async': True
                }, status=status.HTTP_202_ACCEPTED)
            else:
                # Mode synchrone (pour compatibilité)
                service = CultureIdentificationService()
                bandes = service.telecharger_bandes_analyse(analyse, resolution=resolution)
                
                serializer = BandeSentinelSerializer(bandes, many=True, context={'request': request})
                
                return Response({
                    'analyse': AnalyseCultureSerializer(analyse, context={'request': request}).data,
                    'bandes': serializer.data,
                    'total': len(serializer.data),
                    'async': False
                }, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {'error': str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )


class BandeSentinelViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = BandeSentinel.objects.all()
    serializer_class = BandeSentinelSerializer

    def get_queryset(self):
        queryset = super().get_queryset()
        analyse_id = self.request.query_params.get('analyse')
        nom_bande = self.request.query_params.get('nom_bande')
        
        if analyse_id:
            queryset = queryset.filter(analyse_id=analyse_id)
        if nom_bande:
            queryset = queryset.filter(nom_bande=nom_bande)
        
        return queryset
    
    @action(detail=True, methods=['get'])
    def depuis_tiff(self, request, pk=None):
        """
        Sert une bande depuis un TIFF avec découpage à la volée pour la parcelle
        Utilise le TIFF de la tuile complète au lieu du PNG pré-découpé
        """
        import os
        import glob
        import rasterio
        from rasterio.mask import mask
        import numpy as np
        from PIL import Image
        from django.conf import settings
        from django.http import HttpResponse
        from django.contrib.gis.geos import GEOSGeometry
        import json
        
        bande = self.get_object()
        
        # Vérifier si on a les métadonnées nécessaires (tile_id, date)
        metadata = bande.metadata or {}
        tile_id = metadata.get('tile_id')
        date_reelle = bande.date_debut  # Utiliser date_debut comme date de référence
        
        if not tile_id:
            return Response(
                {'error': 'Métadonnées tile_id manquantes. Utilisez le fichier PNG existant.'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        # Chercher le fichier TIFF de la tuile complète
        annee = bande.analyse.annee
        resolution = bande.resolution
        save_dir = os.path.join(settings.MEDIA_ROOT, 'tiles_sentinel', tile_id, str(annee), f'{resolution}m')
        tiff_pattern = os.path.join(save_dir, f"toutes_bandes_{resolution}m_*.tif")
        existing_tiffs = glob.glob(tiff_pattern)
        
        if not existing_tiffs:
            return Response(
                {'error': f'Tuile TIFF {tile_id} non trouvée pour l\'année {annee}'},
                status=status.HTTP_404_NOT_FOUND
            )
        
        # Trouver le TIFF correspondant à la date (ou le plus proche)
        date_str = date_reelle.strftime('%Y-%m-%d')
        matching_tiff = None
        for tiff_path in existing_tiffs:
            if date_str in os.path.basename(tiff_path):
                matching_tiff = tiff_path
                break
        
        if not matching_tiff:
            # Prendre le plus récent si aucune correspondance exacte
            existing_tiffs.sort(key=os.path.getmtime, reverse=True)
            matching_tiff = existing_tiffs[0]
        
        try:
            with rasterio.open(matching_tiff) as src:
                # Trouver l'index de la bande
                band_idx = None
                for i in range(1, src.count + 1):
                    desc = src.descriptions[i - 1] if src.descriptions else None
                    if desc:
                        band_name = desc.split(' - ')[0] if ' - ' in desc else f"BAND{i}"
                        if band_name == bande.nom_bande:
                            band_idx = i - 1
                            break
                
                if band_idx is None:
                    return Response(
                        {'error': f'Bande {bande.nom_bande} non trouvée dans la tuile'},
                        status=status.HTTP_404_NOT_FOUND
                    )
                
                # Obtenir la géométrie de la parcelle
                parcelle = bande.analyse.parcelle
                if not parcelle or not parcelle.geometry:
                    # Si pas de parcelle, servir la bande complète
                    band_data = src.read(band_idx + 1)
                    if len(band_data.shape) == 3:
                        band_data = band_data[0]
                else:
                    # Découper selon la géométrie de la parcelle
                    parcelle_geom = parcelle.geometry
                    if isinstance(parcelle_geom, GEOSGeometry):
                        target_srid = src.crs.to_epsg() if src.crs and hasattr(src.crs, 'to_epsg') else 4326
                        try:
                            target_srid = int(target_srid)
                        except:
                            target_srid = 4326
                        
                        if parcelle_geom.srid != target_srid:
                            parcelle_geom = parcelle_geom.transform(target_srid, clone=True)
                        
                        geojson_geom = json.loads(parcelle_geom.geojson)
                    else:
                        geojson_geom = parcelle_geom
                    
                    # Découper avec rasterio.mask
                    out_image, out_transform = mask(src, [geojson_geom], crop=True, all_touched=False)
                    band_data = out_image[band_idx, :, :]
                
                # Normaliser avec normalisation adaptative
                from .services import _normaliser_bande_adaptative
                if band_data.dtype == np.float32 or band_data.dtype == np.float64:
                    normalized = _normaliser_bande_adaptative(band_data, gain_default=3.0, target_max=240)
                else:
                    normalized = band_data.astype(np.uint8)
                
                # Convertir en image PIL
                img = Image.fromarray(normalized, 'L')
                
                # Servir directement
                response = HttpResponse(content_type='image/png')
                img.save(response, format='PNG')
                return response
                
        except Exception as e:
            import traceback
            traceback.print_exc()
            return Response(
                {'error': f'Erreur lors de la lecture du TIFF: {str(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=True, methods=['get'], url_path='tuiles/(?P<z>[0-9]+)/(?P<x>[0-9]+)/(?P<y>[0-9]+)')
    def tuiles_parcelle(self, request, pk=None, z=None, x=None, y=None):
        """
        Génère des tuiles depuis le TIFF découpé par parcelle pour l'affichage Leaflet
        Format: /api/bandes/{id}/tuiles/{z}/{x}/{y}.png
        """
        import os
        import glob
        import rasterio
        from rasterio.mask import mask
        from rasterio.warp import transform_bounds
        from rasterio.windows import from_bounds
        import numpy as np
        from PIL import Image
        from django.conf import settings
        from django.http import HttpResponse
        from django.contrib.gis.geos import GEOSGeometry
        import json
        import math
        
        bande = self.get_object()
        
        # Vérifier si on a les métadonnées nécessaires (tile_id, date)
        metadata = bande.metadata or {}
        tile_id = metadata.get('tile_id')
        date_reelle = bande.date_debut
        
        if not tile_id:
            return Response(
                {'error': 'Métadonnées tile_id manquantes.'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        # Convertir z, x, y en entiers
        try:
            z = int(z)
            x = int(x)
            y = int(y)
        except (ValueError, TypeError):
            return Response(
                {'error': 'Paramètres z, x, y invalides'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        # Chercher le fichier TIFF de la tuile complète
        annee = bande.analyse.annee
        resolution = bande.resolution
        save_dir = os.path.join(settings.MEDIA_ROOT, 'tiles_sentinel', tile_id, str(annee), f'{resolution}m')
        tiff_pattern = os.path.join(save_dir, f"toutes_bandes_{resolution}m_*.tif")
        existing_tiffs = glob.glob(tiff_pattern)
        
        if not existing_tiffs:
            return Response(
                {'error': f'Tuile TIFF {tile_id} non trouvée pour l\'année {annee}'},
                status=status.HTTP_404_NOT_FOUND
            )
        
        # Trouver le TIFF correspondant à la date (ou le plus proche)
        date_str = date_reelle.strftime('%Y-%m-%d')
        matching_tiff = None
        for tiff_path in existing_tiffs:
            if date_str in os.path.basename(tiff_path):
                matching_tiff = tiff_path
                break
        
        if not matching_tiff:
            existing_tiffs.sort(key=os.path.getmtime, reverse=True)
            matching_tiff = existing_tiffs[0]
        
        try:
            with rasterio.open(matching_tiff) as src:
                # Trouver l'index de la bande
                band_idx = None
                for i in range(1, src.count + 1):
                    desc = src.descriptions[i - 1] if src.descriptions else None
                    if desc:
                        band_name = desc.split(' - ')[0] if ' - ' in desc else f"BAND{i}"
                        if band_name == bande.nom_bande:
                            band_idx = i - 1
                            break
                
                if band_idx is None:
                    return Response(
                        {'error': f'Bande {bande.nom_bande} non trouvée dans la tuile'},
                        status=status.HTTP_404_NOT_FOUND
                    )
                
                # Obtenir la géométrie de la parcelle
                parcelle = bande.analyse.parcelle
                if not parcelle or not parcelle.geometry:
                    return Response(
                        {'error': 'Parcelle non trouvée'},
                        status=status.HTTP_404_NOT_FOUND
                    )
                
                # Découper selon la géométrie de la parcelle
                parcelle_geom = parcelle.geometry
                if isinstance(parcelle_geom, GEOSGeometry):
                    target_srid = src.crs.to_epsg() if src.crs and hasattr(src.crs, 'to_epsg') else 4326
                    try:
                        target_srid = int(target_srid)
                    except:
                        target_srid = 4326
                    
                    if parcelle_geom.srid != target_srid:
                        parcelle_geom = parcelle_geom.transform(target_srid, clone=True)
                    
                    geojson_geom = json.loads(parcelle_geom.geojson)
                else:
                    geojson_geom = parcelle_geom
                
                # Découper avec rasterio.mask
                out_image, out_transform = mask(src, [geojson_geom], crop=True, all_touched=False)
                band_data = out_image[band_idx, :, :]
                
                # Calculer les bounds de la tuile Leaflet en WGS84
                # Convertir les coordonnées de tuile (z, x, y) en bbox WGS84
                n = 2.0 ** z
                lon_min = x / n * 360.0 - 180.0
                lon_max = (x + 1) / n * 360.0 - 180.0
                lat_rad_min = math.atan(math.sinh(math.pi * (1 - 2 * (y + 1) / n)))
                lat_rad_max = math.atan(math.sinh(math.pi * (1 - 2 * y / n)))
                lat_min = math.degrees(lat_rad_min)
                lat_max = math.degrees(lat_rad_max)
                
                # Transformer le bbox de la tuile vers le CRS du raster
                tile_bbox_wgs84 = [lon_min, lat_min, lon_max, lat_max]
                
                # Obtenir les bounds du raster découpé depuis le transform
                # Le transform affine est: [a, b, c, d, e, f] où:
                # x = a * col + b * row + c
                # y = d * col + e * row + f
                height, width = out_image.shape[1], out_image.shape[2]
                corners = [
                    rasterio.transform.xy(out_transform, 0, 0),  # top-left
                    rasterio.transform.xy(out_transform, 0, width),  # top-right
                    rasterio.transform.xy(out_transform, height, width),  # bottom-right
                    rasterio.transform.xy(out_transform, height, 0),  # bottom-left
                ]
                lons = [c[0] for c in corners]
                lats = [c[1] for c in corners]
                raster_bounds = [min(lons), min(lats), max(lons), max(lats)]
                
                # Vérifier si la tuile intersecte avec le raster (en WGS84)
                if (raster_bounds[2] < tile_bbox_wgs84[0] or raster_bounds[0] > tile_bbox_wgs84[2] or
                    raster_bounds[3] < tile_bbox_wgs84[1] or raster_bounds[1] > tile_bbox_wgs84[3]):
                    # Tuile en dehors du raster, retourner une tuile transparente
                    empty_tile = Image.new('RGBA', (256, 256), (0, 0, 0, 0))
                    response = HttpResponse(content_type='image/png')
                    empty_tile.save(response, format='PNG')
                    return response
                
                # Transformer le bbox de la tuile vers le CRS du raster si nécessaire
                if src.crs and src.crs.to_epsg() != 4326:
                    tile_bbox_transformed = transform_bounds(
                        'EPSG:4326', src.crs, *tile_bbox_wgs84
                    )
                else:
                    tile_bbox_transformed = tile_bbox_wgs84
                
                # Calculer la fenêtre de lecture dans le raster découpé
                window = from_bounds(
                    tile_bbox_transformed[0], tile_bbox_transformed[1],
                    tile_bbox_transformed[2], tile_bbox_transformed[3],
                    out_transform
                )
                
                # Lire la région correspondant à la tuile
                window = window.round_lengths().round_offsets()
                if window.width <= 0 or window.height <= 0:
                    empty_tile = Image.new('RGBA', (256, 256), (0, 0, 0, 0))
                    response = HttpResponse(content_type='image/png')
                    empty_tile.save(response, format='PNG')
                    return response
                
                # Extraire la région depuis le raster découpé
                row_start = max(0, int(window.row_off))
                row_end = min(band_data.shape[0], int(window.row_off + window.height))
                col_start = max(0, int(window.col_off))
                col_end = min(band_data.shape[1], int(window.col_off + window.width))
                
                if row_start >= row_end or col_start >= col_end:
                    empty_tile = Image.new('RGBA', (256, 256), (0, 0, 0, 0))
                    response = HttpResponse(content_type='image/png')
                    empty_tile.save(response, format='PNG')
                    return response
                
                tile_data = band_data[row_start:row_end, col_start:col_end]
                
                # Normaliser avec normalisation adaptative
                from .services import _normaliser_bande_adaptative
                if tile_data.dtype == np.float32 or tile_data.dtype == np.float64:
                    normalized = _normaliser_bande_adaptative(tile_data, gain_default=3.0, target_max=240)
                else:
                    normalized = tile_data.astype(np.uint8)
                
                # Redimensionner à 256x256 pour la tuile Leaflet
                img = Image.fromarray(normalized, 'L')
                img_resized = img.resize((256, 256), Image.Resampling.LANCZOS)
                
                # Convertir en RGBA pour permettre la transparence
                img_rgba = img_resized.convert('RGBA')
                
                # Servir directement
                response = HttpResponse(content_type='image/png')
                img_rgba.save(response, format='PNG')
                return response
                
        except Exception as e:
            import traceback
            traceback.print_exc()
            return Response(
                {'error': f'Erreur lors de la génération de la tuile: {str(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )


class TaskStatusViewSet(viewsets.ViewSet):
    """ViewSet pour vérifier le statut des tâches Celery"""
    
    @action(detail=False, methods=['get'])
    def status(self, request):
        """Récupère le statut d'une tâche Celery"""
        task_id = request.query_params.get('task_id')
        
        if not task_id:
            return Response(
                {'error': 'Le paramètre task_id est requis'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        try:
            task_result = AsyncResult(task_id)
            
            response_data = {
                'task_id': task_id,
                'status': task_result.status,
                'ready': task_result.ready(),
                'successful': task_result.successful() if task_result.ready() else None,
                'failed': task_result.failed() if task_result.ready() else None,
            }
            
            # Ajouter les métadonnées de progression si disponibles
            if task_result.info:
                if isinstance(task_result.info, dict):
                    response_data['info'] = task_result.info
                else:
                    response_data['info'] = {'message': str(task_result.info)}
            
            # Ajouter le résultat si la tâche est terminée
            if task_result.ready():
                if task_result.successful():
                    response_data['result'] = task_result.result
                else:
                    response_data['error'] = str(task_result.info) if task_result.info else 'Tâche échouée'
            
            return Response(response_data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {'error': f'Erreur lors de la récupération du statut: {str(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        

class HomeView(TemplateView):
    """Page d'accueil avec configuration dynamique des années."""

    template_name = 'index.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['annee_reference'] = get_reference_year()
        context['annees_defaut'] = get_years_window()
        return context


class LegendesCulturesViewSet(viewsets.ViewSet):
    """ViewSet pour servir les légendes officielles des cultures RPG"""
    
    @action(detail=False, methods=['get'])
    def liste(self, request):
        """Retourne toutes les légendes de culture"""
        import json
        import os
        from django.conf import settings
        
        json_path = os.path.join(
            settings.BASE_DIR,
            'api',
            'data',
            'legendes_cultures_rpg.json'
        )
        
        try:
            with open(json_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
                return Response(data, status=status.HTTP_200_OK)
        except FileNotFoundError:
            return Response(
                {'error': 'Fichier de légendes non trouvé'},
                status=status.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            return Response(
                {'error': f'Erreur lors du chargement: {str(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False, methods=['get'])
    def culture(self, request):
        """Retourne les informations d'une culture spécifique par son code"""
        code = request.query_params.get('code', '').strip().upper()
        if not code:
            return Response(
                {'error': 'Le paramètre code est requis'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        from .utils_cultures import get_cultures_loader
        loader = get_cultures_loader()
        culture_info = loader.get_culture(code)
        
        if culture_info:
            return Response(culture_info, status=status.HTTP_200_OK)
        else:
            return Response(
                {'error': f'Code de culture "{code}" non trouvé'},
                status=status.HTTP_404_NOT_FOUND
            )