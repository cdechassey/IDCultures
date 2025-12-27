from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from django.contrib.gis.geos import GEOSGeometry
from django.db.models import Count, Q
from django.conf import settings
from .models import TelepacParcelle, ZoneAnalyse, AnalyseCulture, BandeSentinel, IndiceSentinel
import json
try:
    from shapely.geometry import shape
    SHAPELY_AVAILABLE = True
except ImportError:
    SHAPELY_AVAILABLE = False
from .serializers import (
    TelepacParcelleSerializer,
    ZoneAnalyseSerializer,
    ZoneAnalyseCreateSerializer,
    AnalyseCultureSerializer
)
from .services import SentinelHubService, CultureIdentificationService, TelepacService
from .tasks import (
    analyser_zone_task,
    analyser_parcelle_task,
    telecharger_bandes_analyse_task,
    telecharger_bandes_parcelle_5_ans_task,
    synchroniser_parcelles_rpg_task,
    chercher_parcelles_rpg_task,
    predire_ml_batch_task,
    train_model_task
)
from celery.result import AsyncResult
from .utils import get_reference_year, get_years_window


class TelepacParcelleViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = TelepacParcelle.objects.all()
    serializer_class = TelepacParcelleSerializer
    pagination_class = None  # Désactiver la pagination par défaut, mais on peut l'activer si nécessaire

    def get_queryset(self):
        queryset = super().get_queryset()
        annee = self.request.query_params.get('annee')
        code_culture = self.request.query_params.get('code_culture')
        zone_id = self.request.query_params.get('zone_id')
        
        # OPTIMISATION: Limiter les résultats si pas de filtre spécifique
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
        else:
            # OPTIMISATION: Si pas de zone_id, limiter à 1000 résultats max
            queryset = queryset[:1000]
        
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

    def get_queryset(self):
        """Optimise les requêtes en préchargeant les analyses et leurs bandes"""
        queryset = ZoneAnalyse.objects.all()
        # Précharger les analyses avec leurs parcelles et bandes pour éviter les requêtes N+1
        queryset = queryset.prefetch_related(
            'analyses_parcelles__parcelle',
            'analyses_parcelles__bandes'
        )
        return queryset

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
        """Supprime une zone et toutes les données associées (analyses, bandes, RPG)."""
        zone = self.get_object()

        analyses_qs = AnalyseCulture.objects.filter(zone=zone)
        parcelle_ids = list(
            analyses_qs.exclude(parcelle_id__isnull=True).values_list('parcelle_id', flat=True)
        )
        analyses_supprimees = analyses_qs.count()

        # Supprimer les analyses (bandes supprimées en cascade)
        analyses_qs.delete()

        # Supprimer les parcelles RPG utilisées par cette zone
        parcelles_supprimees = 0
        if parcelle_ids:
            parcelles_qs = TelepacParcelle.objects.filter(id__in=parcelle_ids)
            parcelles_supprimees = parcelles_qs.count()
            parcelles_qs.delete()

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
                for annee in annees:
                    task = analyser_zone_task.delay(zone.id, annee, force=force, utiliser_api=utiliser_api)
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
            analyse = service.predire_culture_ml(analyse, force=force)
            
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

    @action(detail=False, methods=['get'])
    def dates_disponibles(self, request):
        """
        Retourne toutes les dates disponibles avec des bandes et/ou indices.
        Utile pour le frontend pour savoir quelles dates charger.
        
        Paramètres:
        - zone_id: ID de la zone (optionnel)
        - analyse_id: ID de l'analyse (optionnel)
        - resolution: Résolution en mètres (optionnel)
        - annee: Année (optionnel)
        
        Retourne:
        {
            'dates': [
                {
                    'date': 'YYYY-MM-DD',
                    'nb_bandes': int,
                    'nb_indices': int,
                    'bandes_par_analyse': {analyse_id: count, ...},
                    'indices_par_analyse': {analyse_id: count, ...}
                },
                ...
            ],
            'total_dates': int
        }
        """
        zone_id = request.query_params.get('zone_id')
        analyse_id = request.query_params.get('analyse_id')
        resolution = request.query_params.get('resolution')
        annee = request.query_params.get('annee')
        
        try:
            from datetime import datetime
            from django.db.models import Count
            
            # Filtrer les analyses
            analyses_query = AnalyseCulture.objects.all()
            
            if analyse_id:
                analyses_query = analyses_query.filter(id=analyse_id)
            elif zone_id:
                analyses_query = analyses_query.filter(zone_id=zone_id)
            
            if annee:
                try:
                    annee_int = int(annee)
                    analyses_query = analyses_query.filter(annee=annee_int)
                except ValueError:
                    pass
            
            analyses_ids = list(analyses_query.values_list('id', flat=True))
            
            if not analyses_ids:
                return Response({
                    'dates': [],
                    'total_dates': 0
                })
            
            # Récupérer toutes les dates uniques avec des bandes
            bandes_dates = BandeSentinel.objects.filter(
                analyse_id__in=analyses_ids
            ).values('date_debut').annotate(
                count=Count('id')
            ).order_by('date_debut')
            
            if resolution:
                try:
                    resolution_int = int(resolution)
                    bandes_dates = bandes_dates.filter(resolution=resolution_int)
                except ValueError:
                    pass
            
            # Récupérer toutes les dates uniques avec des indices
            indices_dates = IndiceSentinel.objects.filter(
                analyse_id__in=analyses_ids
            ).values('date_debut').annotate(
                count=Count('id')
            ).order_by('date_debut')
            
            if resolution:
                try:
                    resolution_int = int(resolution)
                    indices_dates = indices_dates.filter(resolution=resolution_int)
                except ValueError:
                    pass
            
            # Combiner les dates
            dates_dict = {}
            
            for item in bandes_dates:
                date_str = item['date_debut'].isoformat() if item['date_debut'] else None
                if date_str:
                    if date_str not in dates_dict:
                        dates_dict[date_str] = {
                            'date': date_str,
                            'nb_bandes': 0,
                            'nb_indices': 0,
                            'bandes_par_analyse': {},
                            'indices_par_analyse': {}
                        }
                    dates_dict[date_str]['nb_bandes'] = item['count']
            
            for item in indices_dates:
                date_str = item['date_debut'].isoformat() if item['date_debut'] else None
                if date_str:
                    if date_str not in dates_dict:
                        dates_dict[date_str] = {
                            'date': date_str,
                            'nb_bandes': 0,
                            'nb_indices': 0,
                            'bandes_par_analyse': {},
                            'indices_par_analyse': {}
                        }
                    dates_dict[date_str]['nb_indices'] = item['count']
            
            # Compter par analyse pour chaque date
            for date_str in dates_dict.keys():
                date_obj = datetime.strptime(date_str, '%Y-%m-%d').date()
                
                # Compter les bandes par analyse pour cette date
                bandes_par_analyse = BandeSentinel.objects.filter(
                    analyse_id__in=analyses_ids,
                    date_debut=date_obj
                ).values('analyse_id').annotate(count=Count('id'))
                
                if resolution:
                    try:
                        resolution_int = int(resolution)
                        bandes_par_analyse = bandes_par_analyse.filter(resolution=resolution_int)
                    except ValueError:
                        pass
                
                dates_dict[date_str]['bandes_par_analyse'] = {
                    str(item['analyse_id']): item['count']
                    for item in bandes_par_analyse
                }
                
                # Compter les indices par analyse pour cette date
                indices_par_analyse = IndiceSentinel.objects.filter(
                    analyse_id__in=analyses_ids,
                    date_debut=date_obj
                ).values('analyse_id').annotate(count=Count('id'))
                
                if resolution:
                    try:
                        resolution_int = int(resolution)
                        indices_par_analyse = indices_par_analyse.filter(resolution=resolution_int)
                    except ValueError:
                        pass
                
                dates_dict[date_str]['indices_par_analyse'] = {
                    str(item['analyse_id']): item['count']
                    for item in indices_par_analyse
                }
            
            dates_list = sorted(dates_dict.values(), key=lambda x: x['date'])
            
            return Response({
                'dates': dates_list,
                'total_dates': len(dates_list)
            })
            
        except Exception as e:
            import traceback
            traceback.print_exc()
            return Response(
                {'error': f'Erreur lors de la récupération des dates: {str(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=False, methods=['get'])
    def bandes_et_indices_par_date(self, request):
        """
        Retourne toutes les bandes et indices disponibles pour une date donnée.
        Optimisé pour réduire le nombre d'appels API depuis le frontend.
        
        Paramètres:
        - date_debut: Date au format YYYY-MM-DD (requis)
        - zone_id: ID de la zone (optionnel, filtre les analyses par zone)
        - analyse_id: ID de l'analyse (optionnel, filtre pour une analyse spécifique)
        - resolution: Résolution en mètres (optionnel, filtre par résolution)
        
        Retourne:
        {
            'date': 'YYYY-MM-DD',
            'bandes': [
                {
                    'id': int,
                    'nom_bande': str,
                    'analyse_id': int,
                    'parcelle_id': int,
                    'resolution': int,
                    'bbox': [minx, miny, maxx, maxy],
                    'image_url': str,
                    'metadata_url': str,
                    'histogram_url': str
                },
                ...
            ],
            'indices': [
                {
                    'id': int,
                    'analyse_id': int,
                    'parcelle_id': int,
                    'resolution': int,
                    'bbox': [minx, miny, maxx, maxy],
                    'indices_disponibles': [str, ...],
                    'image_url_template': str
                },
                ...
            ],
            'total_bandes': int,
            'total_indices': int
        }
        """
        from datetime import datetime
        
        date_debut_str = request.query_params.get('date_debut')
        zone_id = request.query_params.get('zone_id')
        analyse_id = request.query_params.get('analyse_id')
        resolution = request.query_params.get('resolution')
        
        if not date_debut_str:
            return Response(
                {'error': 'Le paramètre date_debut est requis (format: YYYY-MM-DD)'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        try:
            date_debut = datetime.strptime(date_debut_str, '%Y-%m-%d').date()
        except ValueError:
            return Response(
                {'error': 'Format de date invalide. Utilisez YYYY-MM-DD'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        try:
            # Filtrer les analyses selon les paramètres
            analyses_query = AnalyseCulture.objects.all()
            
            if analyse_id:
                analyses_query = analyses_query.filter(id=analyse_id)
            elif zone_id:
                analyses_query = analyses_query.filter(zone_id=zone_id)
            
            analyses_ids = list(analyses_query.values_list('id', flat=True))
            
            if not analyses_ids:
                return Response({
                    'date': date_debut_str,
                    'bandes': [],
                    'indices': [],
                    'total_bandes': 0,
                    'total_indices': 0
                })
            
            # Récupérer toutes les bandes pour cette date et ces analyses
            bandes_query = BandeSentinel.objects.filter(
                analyse_id__in=analyses_ids,
                date_debut=date_debut
            )
            
            if resolution:
                try:
                    resolution_int = int(resolution)
                    bandes_query = bandes_query.filter(resolution=resolution_int)
                except ValueError:
                    pass
            
            # Récupérer toutes les indices pour cette date et ces analyses
            indices_query = IndiceSentinel.objects.filter(
                analyse_id__in=analyses_ids,
                date_debut=date_debut
            )
            
            if resolution:
                try:
                    resolution_int = int(resolution)
                    indices_query = indices_query.filter(resolution=resolution_int)
                except ValueError:
                    pass
            
            # Construire la réponse pour les bandes
            bandes_data = []
            for bande in bandes_query.select_related('analyse', 'analyse__parcelle'):
                metadata = bande.metadata or {}
                bbox = metadata.get('bbox', [])
                
                bandes_data.append({
                    'id': bande.id,
                    'nom_bande': bande.nom_bande,
                    'analyse_id': bande.analyse_id,
                    'parcelle_id': bande.analyse.parcelle_id if bande.analyse and bande.analyse.parcelle else None,
                    'parcelle_code': bande.analyse.parcelle.code_parcelle if bande.analyse and bande.analyse.parcelle else None,
                    'resolution': bande.resolution,
                    'bbox': bbox,
                    'image_url': request.build_absolute_uri(f'/api/bandes/{bande.id}/image/') if bande.fichier else None,
                    'metadata_url': request.build_absolute_uri(f'/api/bandes/{bande.id}/metadata/'),
                    'histogram_url': request.build_absolute_uri(f'/api/bandes/{bande.id}/histogram/')
                })
            
            # Construire la réponse pour les indices
            indices_data = []
            for indice in indices_query.select_related('analyse', 'analyse__parcelle'):
                metadata = indice.metadata or {}
                indices_disponibles = metadata.get('indices', [])
                bbox = metadata.get('bbox', [])
                
                indices_data.append({
                    'id': indice.id,
                    'analyse_id': indice.analyse_id,
                    'parcelle_id': indice.analyse.parcelle_id if indice.analyse and indice.analyse.parcelle else None,
                    'parcelle_code': indice.analyse.parcelle.code_parcelle if indice.analyse and indice.analyse.parcelle else None,
                    'resolution': indice.resolution,
                    'date_debut': indice.date_debut.isoformat() if indice.date_debut else date_debut_str,
                    'date_fin': indice.date_fin.isoformat() if indice.date_fin else None,
                    'bbox': bbox,
                    'indices_disponibles': indices_disponibles,
                    'image_url_template': request.build_absolute_uri(f'/api/indices/{indice.id}/image/?indice={{indice}}') if indice.fichier else None
                })
            
            return Response({
                'date': date_debut_str,
                'bandes': bandes_data,
                'indices': indices_data,
                'total_bandes': len(bandes_data),
                'total_indices': len(indices_data)
            })
            
        except Exception as e:
            import traceback
            traceback.print_exc()
            return Response(
                {'error': f'Erreur lors de la récupération des données: {str(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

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
                
                return Response({
                    'analyse': AnalyseCultureSerializer(analyse, context={'request': request}).data,
                    'total_bandes': len(bandes),
                    'async': False
                }, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {'error': str(e)},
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


def _creer_masque_parcelle(parcelle_geometry, bbox_coords, width, height):
    """
    Crée un masque binaire pour les pixels à l'intérieur de la parcelle
    
    Args:
        parcelle_geometry: Géométrie de la parcelle (GEOSGeometry)
        bbox_coords: Coordonnées du bbox [minx, miny, maxx, maxy]
        width: Largeur de l'image en pixels
        height: Hauteur de l'image en pixels
    
    Returns:
        Array numpy booléen (height, width) où True = pixel dans la parcelle
    """
    if not SHAPELY_AVAILABLE or not parcelle_geometry:
        return None
    
    try:
        from PIL import Image, ImageDraw
        import numpy as np
        
        minx, miny, maxx, maxy = bbox_coords
        
        # Convertir la géométrie GEOS en format GeoJSON pour shapely
        if isinstance(parcelle_geometry, GEOSGeometry):
            geojson_geom = json.loads(parcelle_geometry.geojson)
        else:
            geojson_geom = parcelle_geometry
        
        # Créer une géométrie shapely
        geom_shapely = shape(geojson_geom)
        
        # Créer une image PIL pour le masque
        mask_img = Image.new('L', (width, height), 0)  # 0 = masqué (noir)
        draw = ImageDraw.Draw(mask_img)
        
        # Convertir les coordonnées géographiques en coordonnées pixel
        if geom_shapely.geom_type == 'Polygon':
            # Récupérer les coordonnées du polygone extérieur
            exterior_coords = geom_shapely.exterior.coords
            pixel_coords = []
            
            for lon, lat in exterior_coords:
                # Conversion de coordonnées géographiques vers pixels
                x = int(((lon - minx) / (maxx - minx)) * width)
                y = int(((maxy - lat) / (maxy - miny)) * height)
                pixel_coords.append((x, y))
            
            # Dessiner le polygone rempli en blanc (visible)
            draw.polygon(pixel_coords, fill=255)  # 255 = visible (blanc)
            
            # Gérer les trous (interior rings)
            for interior in geom_shapely.interiors:
                hole_coords = []
                for lon, lat in interior.coords:
                    x = int(((lon - minx) / (maxx - minx)) * width)
                    y = int(((maxy - lat) / (maxy - miny)) * height)
                    hole_coords.append((x, y))
                # Dessiner les trous en noir (masqué)
                draw.polygon(hole_coords, fill=0)
        
        # Convertir le masque PIL en array numpy booléen
        mask_array = np.array(mask_img, dtype=np.uint8)
        return mask_array == 255  # True pour les pixels dans la parcelle
        
    except Exception as e:
        print(f"⚠️ Erreur lors de la création du masque de parcelle: {e}")
        return None


def _appliquer_colormap_vert_rouge(normalized_array):
    """
    Applique un dégradé vert-jaune-rouge à un array normalisé (0-255)
    Vert pour les valeurs faibles, jaune pour les valeurs moyennes, rouge pour les valeurs élevées
    
    Args:
        normalized_array: Array numpy uint8 (0-255)
    
    Returns:
        Array RGB (height, width, 3) avec dégradé vert-jaune-rouge
    """
    import numpy as np
    
    # Normaliser vers 0-1
    normalized_01 = normalized_array.astype(np.float32) / 255.0
    
    # Créer un dégradé vert → jaune → rouge
    # Valeurs 0.0 → Vert (0, 255, 0)
    # Valeurs 0.5 → Jaune (255, 255, 0)
    # Valeurs 1.0 → Rouge (255, 0, 0)
    
    # Pour les valeurs de 0 à 0.5 : transition vert → jaune
    # Pour les valeurs de 0.5 à 1.0 : transition jaune → rouge
    mask_low = normalized_01 <= 0.5
    mask_high = normalized_01 > 0.5
    
    # Initialiser les canaux
    red = np.zeros_like(normalized_01, dtype=np.float32)
    green = np.zeros_like(normalized_01, dtype=np.float32)
    blue = np.zeros_like(normalized_01, dtype=np.float32)
    
    # Partie basse (0 à 0.5) : Vert → Jaune
    # Red: 0 → 255 (linéaire de 0 à 0.5)
    # Green: 255 (constant)
    # Blue: 0 (constant)
    red[mask_low] = (normalized_01[mask_low] / 0.5) * 255.0
    green[mask_low] = 255.0
    blue[mask_low] = 0.0
    
    # Partie haute (0.5 à 1.0) : Jaune → Rouge
    # Red: 255 (constant)
    # Green: 255 → 0 (linéaire de 0.5 à 1.0)
    # Blue: 0 (constant)
    red[mask_high] = 255.0
    green[mask_high] = (1.0 - (normalized_01[mask_high] - 0.5) / 0.5) * 255.0
    blue[mask_high] = 0.0
    
    # Convertir en uint8 et clamper
    red = np.clip(red, 0, 255).astype(np.uint8)
    green = np.clip(green, 0, 255).astype(np.uint8)
    blue = np.clip(blue, 0, 255).astype(np.uint8)
    
    # Stacker les canaux RGB
    rgb_array = np.stack([red, green, blue], axis=-1)
    
    return rgb_array


class BandeSentinelViewSet(viewsets.ReadOnlyModelViewSet):
    """ViewSet pour servir les bandes Sentinel comme images"""
    from .models import BandeSentinel
    queryset = BandeSentinel.objects.all()
    
    @action(detail=True, methods=['get'])
    def image(self, request, pk=None):
        """Retourne l'image de la bande en PNG normalisée avec dégradé vert-rouge, lue depuis TIFF ou PNG"""
        from django.http import HttpResponse
        from PIL import Image
        import io
        import os
        import numpy as np
        import rasterio
        
        bande = self.get_object()
        
        if not bande.fichier:
            return Response(
                {'error': 'Aucun fichier associé à cette bande'},
                status=status.HTTP_404_NOT_FOUND
            )
        
        try:
            # Obtenir le chemin du fichier PNG
            png_path = bande.fichier.path if hasattr(bande.fichier, 'path') else None
            if not png_path:
                png_path = os.path.join(settings.MEDIA_ROOT, str(bande.fichier))
            
            # Chercher d'abord un fichier TIFF multi-bandes correspondant
            # Structure attendue: toutes_bandes_{res}m_{date_debut}_{date_fin}.tif
            tiff_path = None
            if bande.date_debut and bande.date_fin:
                # Construire le nom du TIFF multi-bandes
                date_debut_str = bande.date_debut.strftime('%Y-%m-%d')
                date_fin_str = bande.date_fin.strftime('%Y-%m-%d')
                tiff_filename = f"toutes_bandes_{bande.resolution}m_{date_debut_str}_{date_fin_str}.tif"
                
                # Chercher dans le même répertoire que le PNG
                png_dir = os.path.dirname(png_path)
                tiff_path_candidate = os.path.join(png_dir, tiff_filename)
                
                # Si le PNG est dans un sous-dossier (ex: B02/), remonter d'un niveau
                if not os.path.exists(tiff_path_candidate):
                    parent_dir = os.path.dirname(png_dir)
                    tiff_path_candidate = os.path.join(parent_dir, tiff_filename)
                
                if os.path.exists(tiff_path_candidate):
                    tiff_path = tiff_path_candidate
            
            # Utiliser le TIFF si disponible, sinon le PNG
            use_tiff = tiff_path is not None and os.path.exists(tiff_path)
            file_path = tiff_path if use_tiff else png_path
            
            if not os.path.exists(file_path):
                return Response(
                    {'error': f'Fichier introuvable: {file_path}'},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Vérifier si le fichier est un TIFF en essayant de l'ouvrir avec rasterio
            is_tiff_file = file_path.lower().endswith(('.tif', '.tiff'))
            if is_tiff_file:
                try:
                    # Tester si c'est un TIFF valide avec rasterio
                    with rasterio.open(file_path) as test_src:
                        use_tiff = True
                except Exception:
                    # Si rasterio ne peut pas l'ouvrir, ce n'est pas un TIFF valide
                    use_tiff = False
                    # Essayer le PNG en fallback
                    if os.path.exists(png_path):
                        file_path = png_path
            
            if use_tiff:
                # Lire depuis TIFF multi-bandes (comme pour les indices)
                with rasterio.open(file_path) as src:
                    # Trouver l'index de la bande par son nom
                    band_idx = None
                    
                    # Méthode 1: Chercher par description
                    if src.descriptions:
                        for i in range(1, src.count + 1):
                            desc = src.descriptions[i - 1]
                            if desc:
                                # Le format est "B02 - Blue" ou juste "B02"
                                band_name_from_desc = desc.split(' - ')[0].strip()
                                if band_name_from_desc == bande.nom_bande:
                                    band_idx = i - 1
                                    break
                    
                    # Méthode 2: Si pas trouvé, chercher dans l'ordre des bandes
                    if band_idx is None:
                        # Les bandes sont généralement dans l'ordre standard
                        band_order = ['B01', 'B02', 'B03', 'B04', 'B05', 'B06', 'B07', 'B08', 'B08A', 'B09', 'B10', 'B11', 'B12', 'CLP', 'SCL']
                        try:
                            band_idx = band_order.index(bande.nom_bande)
                            if band_idx >= src.count:
                                band_idx = None
                        except ValueError:
                            band_idx = None
                    
                    if band_idx is None or band_idx >= src.count:
                        # Fallback sur PNG si la bande n'est pas trouvée dans le TIFF
                        if os.path.exists(png_path):
                            file_path = png_path
                            use_tiff = False
                        else:
                            return Response(
                                {'error': f'Impossible de trouver la bande {bande.nom_bande} dans le TIFF. Nombre de bandes: {src.count}'},
                                status=status.HTTP_404_NOT_FOUND
                            )
                    
                    if use_tiff:
                        # Lire la bande depuis le TIFF
                        band_data = src.read(band_idx + 1)
                        
                        # Si c'est un array 3D, prendre la première couche
                        if len(band_data.shape) == 3:
                            band_data = band_data[0]
                        
                        # Convertir en float32 pour la normalisation
                        # Les données TIFF sont en réflectance (0-1) ou valeurs brutes
                        img_array = band_data.astype(np.float32)
                        height, width = img_array.shape
            
            if not use_tiff:
                # Lire depuis PNG (méthode existante)
                img = Image.open(file_path)
                
                # Convertir en niveaux de gris si nécessaire
                if img.mode != 'L':
                    img = img.convert('L')
                
                # Convertir en array numpy
                img_array = np.array(img, dtype=np.float32)
                height, width = img_array.shape
            
            # Récupérer la géométrie de la parcelle pour créer un masque
            parcelle = bande.analyse.parcelle if hasattr(bande, 'analyse') and bande.analyse else None
            parcelle_mask = None
            
            # Récupérer les métadonnées (bbox)
            metadata = bande.metadata or {}
            bbox = metadata.get('bbox', [])
            
            if parcelle and parcelle.geometry and bbox and len(bbox) == 4:
                # Créer le masque de la parcelle
                parcelle_mask = _creer_masque_parcelle(parcelle.geometry, bbox, width, height)
            
            # Si on a un masque de parcelle, mettre les pixels hors parcelle à 0 AVANT la normalisation
            if parcelle_mask is not None:
                # Mettre à 0 tous les pixels hors parcelle
                img_array = np.where(parcelle_mask, img_array, 0)
            
            # Normaliser les valeurs (étirement min-max vers 0-255)
            # Filtrer les valeurs valides ET à l'intérieur de la parcelle
            # Exclure les valeurs à 255 (saturation ou pixels masqués)
            valid_mask = ~np.isnan(img_array) & np.isfinite(img_array) & (img_array > 0) & (img_array < 255)
            
            # Si on a un masque de parcelle, l'utiliser pour filtrer
            if parcelle_mask is not None:
                valid_mask = valid_mask & parcelle_mask
                # Calculer min/max uniquement sur les pixels de la parcelle (sans les valeurs à 255)
                valid_data = img_array[valid_mask]
            else:
                # Sinon, utiliser tous les pixels valides (sans les valeurs à 255)
                valid_data = img_array[valid_mask]
            
            # Récupérer les paramètres de filtre min/max depuis la requête
            filter_min = request.query_params.get('min', None)
            filter_max = request.query_params.get('max', None)
            
            if filter_min is not None:
                try:
                    filter_min = float(filter_min)
                except (ValueError, TypeError):
                    filter_min = None
            
            if filter_max is not None:
                try:
                    filter_max = float(filter_max)
                except (ValueError, TypeError):
                    filter_max = None
            
            # Appliquer le filtre min/max si fourni
            if filter_min is not None or filter_max is not None:
                filter_mask = np.ones_like(img_array, dtype=bool)
                if filter_min is not None:
                    filter_mask = filter_mask & (img_array >= filter_min)
                if filter_max is not None:
                    filter_mask = filter_mask & (img_array <= filter_max)
                # Masquer les pixels hors de la plage
                img_array = np.where(filter_mask, img_array, np.nan)
                # Mettre à jour le valid_mask
                valid_mask = valid_mask & filter_mask
                # Recalculer valid_data avec le nouveau mask
                valid_data = img_array[valid_mask]
            
            if len(valid_data) == 0:
                # Si aucune donnée valide, retourner une image noire
                normalized = np.zeros_like(img_array, dtype=np.uint8)
            else:
                # Utiliser les valeurs filtrées pour min/max si fournies, sinon calculer
                if filter_min is not None and filter_max is not None:
                    min_val = filter_min
                    max_val = filter_max
                else:
                    min_val = np.min(valid_data)
                    max_val = np.max(valid_data)
                
                if max_val > min_val:
                    # Normaliser vers 0-255 avec étirement min-max
                    # Gérer les NaN et Inf pour éviter les warnings
                    normalized_float = np.where(
                        np.isfinite(img_array) & ~np.isnan(img_array) & valid_mask,
                        ((img_array - min_val) / (max_val - min_val) * 255),
                        0.0
                    )
                    normalized = np.clip(normalized_float, 0, 255).astype(np.uint8)
                else:
                    normalized = np.zeros_like(img_array, dtype=np.uint8)
                
                # Remplacer les valeurs invalides et les pixels hors parcelle par 0
                if parcelle_mask is not None:
                    # S'assurer que tous les pixels hors parcelle sont à 0
                    normalized = np.where(parcelle_mask & (img_array > 0), normalized, 0)
                else:
                    # Si pas de masque, utiliser le valid_mask original
                    normalized = np.where(~np.isnan(img_array) & np.isfinite(img_array) & (img_array > 0), normalized, 0)
            
            # Appliquer le dégradé vert-rouge
            rgb_array = _appliquer_colormap_vert_rouge(normalized)
            
            # Créer un canal alpha : transparent pour les pixels à 0 (hors parcelle ou invalides)
            alpha = np.where(normalized > 0, 255, 0).astype(np.uint8)
            
            # Combiner RGB + Alpha pour créer RGBA
            rgba_array = np.dstack([rgb_array, alpha])
            
            # Convertir en image PIL
            img = Image.fromarray(rgba_array, mode='RGBA')
            
            # Convertir en PNG en mémoire
            img_io = io.BytesIO()
            img.save(img_io, format='PNG')
            img_io.seek(0)
            
            # Retourner l'image avec les métadonnées
            response = HttpResponse(img_io.getvalue(), content_type='image/png')
            response['Content-Disposition'] = f'inline; filename="bande_{bande.id}.png"'
            
            # Ajouter les métadonnées dans les headers
            if bbox and len(bbox) == 4:
                response['X-Bbox'] = ','.join(map(str, bbox))
            
            return response
            
        except Exception as e:
            import traceback
            traceback.print_exc()
            return Response(
                {'error': f'Erreur lors du chargement de l\'image: {str(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=True, methods=['get'])
    def metadata(self, request, pk=None):
        """Retourne les métadonnées de la bande (bbox, dimensions, etc.)"""
        bande = self.get_object()
        
        metadata = bande.metadata or {}
        bbox = metadata.get('bbox', [])
        
        return Response({
            'id': bande.id,
            'nom_bande': bande.nom_bande,
            'date_debut': bande.date_debut.isoformat() if bande.date_debut else None,
            'date_fin': bande.date_fin.isoformat() if bande.date_fin else None,
            'resolution': bande.resolution,
            'bbox': bbox,
            'metadata': metadata,
            'image_url': request.build_absolute_uri(f'/api/bandes/{bande.id}/image/') if bande.fichier else None
        })
    
    @action(detail=True, methods=['get'])
    def histogram(self, request, pk=None):
        """Retourne l'histogramme des valeurs de la bande (uniquement pour les pixels de la parcelle)"""
        import numpy as np
        from PIL import Image
        import os
        
        bande = self.get_object()
        
        if not bande.fichier:
            return Response(
                {'error': 'Aucun fichier associé à cette bande'},
                status=status.HTTP_404_NOT_FOUND
            )
        
        try:
            import rasterio
            
            # Obtenir le chemin du fichier enregistré dans la base de données
            file_path = bande.fichier.path if hasattr(bande.fichier, 'path') else None
            if not file_path:
                file_path = os.path.join(settings.MEDIA_ROOT, str(bande.fichier))
            
            # Déterminer si c'est un TIFF ou PNG
            is_tiff = file_path.lower().endswith(('.tif', '.tiff'))
            
            # Si le fichier n'existe pas avec le suffixe Django, essayer sans le suffixe
            if not os.path.exists(file_path) and is_tiff:
                # Django FileField peut ajouter un suffixe aléatoire (ex: _lU93xli)
                # Essayer de trouver le fichier sans suffixe
                base_name = os.path.basename(file_path)
                # Chercher le pattern: toutes_bandes_XXm_YYYY-MM-DD_YYYY-MM-DD_XXXXX.tif
                # et essayer sans le suffixe final
                if '_' in base_name:
                    parts = base_name.rsplit('_', 1)
                    if len(parts) == 2 and parts[1].endswith('.tif'):
                        # Probablement un suffixe Django, essayer sans
                        dir_path = os.path.dirname(file_path)
                        candidate_path = os.path.join(dir_path, parts[0] + '.tif')
                        if os.path.exists(candidate_path):
                            file_path = candidate_path
            
            if not os.path.exists(file_path):
                return Response(
                    {'error': f'Fichier introuvable: {file_path}'},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Vérifier si c'est vraiment un TIFF en essayant de l'ouvrir avec rasterio
            is_tiff_valid = False
            if is_tiff:
                try:
                    # Tester si c'est un TIFF valide
                    with rasterio.open(file_path) as test_src:
                        is_tiff_valid = True
                except Exception:
                    is_tiff_valid = False
            
            if is_tiff_valid:
                # Lire depuis TIFF multi-bandes avec rasterio
                with rasterio.open(file_path) as src:
                    # Trouver l'index de la bande
                    band_idx = None
                    if src.descriptions:
                        for i in range(1, src.count + 1):
                            desc = src.descriptions[i - 1]
                            if desc:
                                band_name_from_desc = desc.split(' - ')[0].strip()
                                if band_name_from_desc == bande.nom_bande:
                                    band_idx = i - 1
                                    break
                    
                    if band_idx is None:
                        band_order = ['B01', 'B02', 'B03', 'B04', 'B05', 'B06', 'B07', 'B08', 'B08A', 'B09', 'B10', 'B11', 'B12', 'CLP', 'SCL']
                        try:
                            band_idx = band_order.index(bande.nom_bande)
                            if band_idx >= src.count:
                                band_idx = None
                        except ValueError:
                            band_idx = None
                    
                    if band_idx is None or band_idx >= src.count:
                        return Response(
                            {'error': f'Impossible de trouver la bande {bande.nom_bande} dans le TIFF. Nombre de bandes: {src.count}'},
                            status=status.HTTP_404_NOT_FOUND
                        )
                    
                    # Lire la bande
                    band_data = src.read(band_idx + 1)
                    if len(band_data.shape) == 3:
                        band_data = band_data[0]
                    
                    # Les données TIFF sont en réflectance brute (0-1)
                    img_array = band_data.astype(np.float32)
                    height, width = img_array.shape
            else:
                # Lire depuis PNG (rétrocompatibilité) - seulement si ce n'est pas un TIFF
                if not is_tiff:
                    img = Image.open(file_path)
                    if img.mode != 'L':
                        img = img.convert('L')
                    img_array = np.array(img, dtype=np.float32)
                    height, width = img_array.shape
                else:
                    # Si c'est un TIFF mais qu'on ne peut pas l'ouvrir, erreur
                    return Response(
                        {'error': f'Impossible d\'ouvrir le fichier TIFF: {file_path}. Le fichier peut être corrompu.'},
                        status=status.HTTP_500_INTERNAL_SERVER_ERROR
                    )
            
            # Récupérer la géométrie de la parcelle pour créer un masque
            parcelle = bande.analyse.parcelle if hasattr(bande, 'analyse') and bande.analyse else None
            parcelle_mask = None
            
            metadata = bande.metadata or {}
            bbox = metadata.get('bbox', [])
            
            if parcelle and parcelle.geometry and bbox and len(bbox) == 4:
                parcelle_mask = _creer_masque_parcelle(parcelle.geometry, bbox, width, height)
            
            # Filtrer les valeurs valides ET à l'intérieur de la parcelle
            # Exclure les valeurs à 255 (saturation ou pixels masqués)
            valid_mask = ~np.isnan(img_array) & np.isfinite(img_array) & (img_array > 0) & (img_array < 255)
            
            if parcelle_mask is not None:
                valid_mask = valid_mask & parcelle_mask
            
            valid_data = img_array[valid_mask]
            
            if len(valid_data) == 0:
                return Response({
                    'min': 0,
                    'max': 0,
                    'mean': 0,
                    'std': 0,
                    'histogram': [],
                    'bins': []
                })
            
            # Calculer les statistiques
            min_val = float(np.min(valid_data))
            max_val = float(np.max(valid_data))
            mean_val = float(np.mean(valid_data))
            std_val = float(np.std(valid_data))
            
            # Créer l'histogramme (50 bins)
            num_bins = 50
            hist, bins = np.histogram(valid_data, bins=num_bins, range=(min_val, max_val))
            
            return Response({
                'min': min_val,
                'max': max_val,
                'mean': mean_val,
                'std': std_val,
                'count': len(valid_data),
                'histogram': hist.tolist(),
                'bins': bins.tolist()
            })
            
        except Exception as e:
            import traceback
            traceback.print_exc()
            return Response(
                {'error': f'Erreur lors du calcul de l\'histogramme: {str(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )


class IndiceSentinelViewSet(viewsets.ReadOnlyModelViewSet):
    """ViewSet pour servir les indices Sentinel comme images"""
    from .models import IndiceSentinel
    queryset = IndiceSentinel.objects.all()
    
    @action(detail=True, methods=['get'])
    def image(self, request, pk=None):
        """Retourne l'image d'un indice spécifique en PNG avec les métadonnées pour Mapbox"""
        from django.http import HttpResponse
        from PIL import Image
        import io
        import os
        import rasterio
        import numpy as np
        
        indice_sentinel = self.get_object()
        nom_indice = request.query_params.get('indice', 'NDVI')  # Par défaut NDVI
        
        if not indice_sentinel.fichier:
            return Response(
                {'error': 'Aucun fichier associé à cet indice'},
                status=status.HTTP_404_NOT_FOUND
            )
        
        try:
            # Obtenir le chemin du fichier TIFF
            file_path = indice_sentinel.fichier.path if hasattr(indice_sentinel.fichier, 'path') else None
            if not file_path:
                file_path = os.path.join(settings.MEDIA_ROOT, str(indice_sentinel.fichier))
            
            if not os.path.exists(file_path):
                return Response(
                    {'error': f'Fichier introuvable: {file_path}'},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Récupérer la liste des indices disponibles
            metadata = indice_sentinel.metadata or {}
            indices_disponibles = metadata.get('indices', [])
            
            if nom_indice not in indices_disponibles:
                return Response(
                    {'error': f'Indice {nom_indice} non disponible. Indices disponibles: {", ".join(indices_disponibles)}'},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Ouvrir le TIFF et extraire la bande correspondant à l'indice
            with rasterio.open(file_path) as src:
                # Trouver l'index de la bande correspondant à l'indice
                band_idx = None
                
                # Méthode 1: Chercher par description
                if src.descriptions:
                    for i in range(1, src.count + 1):
                        desc = src.descriptions[i - 1]
                        if desc and desc.strip() == nom_indice:
                            band_idx = i - 1
                            break
                
                # Méthode 2: Si pas trouvé, utiliser l'ordre trié des indices
                if band_idx is None and nom_indice in indices_disponibles:
                    # Les indices sont sauvegardés dans l'ordre trié (voir _sauvegarder_indices_tiff)
                    sorted_indices = sorted(indices_disponibles)
                    try:
                        band_idx = sorted_indices.index(nom_indice)
                    except ValueError:
                        band_idx = None
                
                if band_idx is None or band_idx >= src.count:
                    return Response(
                        {'error': f'Impossible de trouver la bande pour l\'indice {nom_indice}. Indices disponibles: {indices_disponibles}, Nombre de bandes: {src.count}'},
                        status=status.HTTP_404_NOT_FOUND
                    )
                
                # Lire la bande
                band_data = src.read(band_idx + 1)
                
                # Si c'est un array 3D, prendre la première couche
                if len(band_data.shape) == 3:
                    band_data = band_data[0]
                
                height, width = band_data.shape
                
                # Récupérer la géométrie de la parcelle pour créer un masque
                parcelle = indice_sentinel.analyse.parcelle if hasattr(indice_sentinel, 'analyse') and indice_sentinel.analyse else None
                parcelle_mask = None
                
                # Récupérer les métadonnées (bbox)
                bbox = metadata.get('bbox', [])
                
                if parcelle and parcelle.geometry and bbox and len(bbox) == 4:
                    # Créer le masque de la parcelle
                    parcelle_mask = _creer_masque_parcelle(parcelle.geometry, bbox, width, height)
                
                # Si on a un masque de parcelle, mettre les pixels hors parcelle à NaN AVANT la normalisation
                if parcelle_mask is not None:
                    # Mettre à NaN tous les pixels hors parcelle (sera traité comme invalide)
                    band_data = np.where(parcelle_mask, band_data, np.nan)
                
                # Normaliser les valeurs pour l'affichage
                # Les indices sont généralement entre -1 et 1 ou 0 et 1
                # Normaliser vers 0-255 pour l'affichage
                # Filtrer les valeurs valides ET à l'intérieur de la parcelle
                # Pour les indices, on ne filtre pas par 255 car ce sont des valeurs flottantes
                valid_mask = ~np.isnan(band_data) & np.isfinite(band_data)
                
                # Si on a un masque de parcelle, l'utiliser pour filtrer
                if parcelle_mask is not None:
                    valid_mask = valid_mask & parcelle_mask
                    # Calculer min/max uniquement sur les pixels de la parcelle
                    valid_data = band_data[valid_mask]
                else:
                    # Sinon, utiliser tous les pixels valides
                    valid_data = band_data[valid_mask]
                
                # Récupérer les paramètres de filtre min/max depuis la requête
                filter_min = request.query_params.get('min', None)
                filter_max = request.query_params.get('max', None)
                
                if filter_min is not None:
                    try:
                        filter_min = float(filter_min)
                    except (ValueError, TypeError):
                        filter_min = None
                
                if filter_max is not None:
                    try:
                        filter_max = float(filter_max)
                    except (ValueError, TypeError):
                        filter_max = None
                
                # Appliquer le filtre min/max si fourni
                if filter_min is not None or filter_max is not None:
                    filter_mask = np.ones_like(band_data, dtype=bool)
                    if filter_min is not None:
                        filter_mask = filter_mask & (band_data >= filter_min)
                    if filter_max is not None:
                        filter_mask = filter_mask & (band_data <= filter_max)
                    # Masquer les pixels hors de la plage
                    band_data = np.where(filter_mask, band_data, np.nan)
                    # Mettre à jour le valid_mask
                    valid_mask = valid_mask & filter_mask
                    # Recalculer valid_data avec le nouveau mask
                    valid_data = band_data[valid_mask]
                
                if len(valid_data) == 0:
                    return Response(
                        {'error': f'Aucune donnée valide pour l\'indice {nom_indice}'},
                        status=status.HTTP_404_NOT_FOUND
                    )
                
                # Utiliser les valeurs filtrées pour min/max si fournies, sinon calculer
                if filter_min is not None and filter_max is not None:
                    min_val = filter_min
                    max_val = filter_max
                else:
                    min_val = np.min(valid_data)
                    max_val = np.max(valid_data)
                
                # Normaliser vers 0-255
                if max_val > min_val:
                    # Gérer les NaN et Inf pour éviter les warnings
                    normalized_float = np.where(
                        np.isfinite(band_data) & ~np.isnan(band_data) & valid_mask,
                        ((band_data - min_val) / (max_val - min_val) * 255),
                        0.0
                    )
                    normalized = np.clip(normalized_float, 0, 255).astype(np.uint8)
                else:
                    normalized = np.zeros_like(band_data, dtype=np.uint8)
                
                # Remplacer NaN, Inf et les pixels hors parcelle par 0
                if parcelle_mask is not None:
                    # S'assurer que tous les pixels hors parcelle sont à 0
                    normalized = np.where(parcelle_mask & valid_mask, normalized, 0)
                else:
                    normalized = np.where(~np.isnan(band_data) & np.isfinite(band_data), normalized, 0)
                
                # Appliquer le dégradé vert-rouge
                rgb_array = _appliquer_colormap_vert_rouge(normalized)
                
                # Créer un canal alpha : transparent pour les pixels à 0 (hors parcelle ou invalides)
                alpha = np.where(normalized > 0, 255, 0).astype(np.uint8)
                
                # Combiner RGB + Alpha pour créer RGBA
                rgba_array = np.dstack([rgb_array, alpha])
                
                # Convertir en image PIL
                img = Image.fromarray(rgba_array, mode='RGBA')
            
            # Convertir en PNG en mémoire
            img_io = io.BytesIO()
            img.save(img_io, format='PNG')
            img_io.seek(0)
            
            # Retourner l'image avec les métadonnées
            response = HttpResponse(img_io.getvalue(), content_type='image/png')
            response['Content-Disposition'] = f'inline; filename="indice_{indice_sentinel.id}_{nom_indice}.png"'
            
            # Ajouter les métadonnées dans les headers
            if bbox and len(bbox) == 4:
                response['X-Bbox'] = ','.join(map(str, bbox))
            
            return response
            
        except Exception as e:
            import traceback
            traceback.print_exc()
            return Response(
                {'error': f'Erreur lors du chargement de l\'image: {str(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=True, methods=['get'])
    def metadata(self, request, pk=None):
        """Retourne les métadonnées de l'indice (bbox, liste des indices disponibles, etc.)"""
        indice_sentinel = self.get_object()
        
        metadata = indice_sentinel.metadata or {}
        bbox = metadata.get('bbox', [])
        indices_disponibles = metadata.get('indices', [])
        
        return Response({
            'id': indice_sentinel.id,
            'date_debut': indice_sentinel.date_debut.isoformat() if indice_sentinel.date_debut else None,
            'date_fin': indice_sentinel.date_fin.isoformat() if indice_sentinel.date_fin else None,
            'resolution': indice_sentinel.resolution,
            'bbox': bbox,
            'indices_disponibles': indices_disponibles,
            'nombre_indices': len(indices_disponibles),
            'metadata': metadata,
        })
    
    @action(detail=True, methods=['get'])
    def histogram(self, request, pk=None):
        """Retourne l'histogramme des valeurs d'un indice spécifique (uniquement pour les pixels de la parcelle)"""
        import numpy as np
        import rasterio
        import os
        
        indice_sentinel = self.get_object()
        nom_indice = request.query_params.get('indice', 'NDVI')
        
        if not indice_sentinel.fichier:
            return Response(
                {'error': 'Aucun fichier associé à cet indice'},
                status=status.HTTP_404_NOT_FOUND
            )
        
        try:
            file_path = indice_sentinel.fichier.path if hasattr(indice_sentinel.fichier, 'path') else None
            if not file_path:
                file_path = os.path.join(settings.MEDIA_ROOT, str(indice_sentinel.fichier))
            
            if not os.path.exists(file_path):
                return Response(
                    {'error': f'Fichier introuvable: {file_path}'},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            metadata = indice_sentinel.metadata or {}
            indices_disponibles = metadata.get('indices', [])
            
            if nom_indice not in indices_disponibles:
                return Response(
                    {'error': f'Indice {nom_indice} non disponible'},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Ouvrir le TIFF et extraire la bande correspondant à l'indice
            with rasterio.open(file_path) as src:
                # Trouver l'index de la bande
                band_idx = None
                if src.descriptions:
                    for i in range(1, src.count + 1):
                        desc = src.descriptions[i - 1]
                        if desc and desc.strip() == nom_indice:
                            band_idx = i - 1
                            break
                
                if band_idx is None and nom_indice in indices_disponibles:
                    sorted_indices = sorted(indices_disponibles)
                    try:
                        band_idx = sorted_indices.index(nom_indice)
                    except ValueError:
                        band_idx = None
                
                if band_idx is None or band_idx >= src.count:
                    return Response(
                        {'error': f'Impossible de trouver la bande pour l\'indice {nom_indice}'},
                        status=status.HTTP_404_NOT_FOUND
                    )
                
                band_data = src.read(band_idx + 1)
                if len(band_data.shape) == 3:
                    band_data = band_data[0]
                
                height, width = band_data.shape
                
                # Récupérer la géométrie de la parcelle
                parcelle = indice_sentinel.analyse.parcelle if hasattr(indice_sentinel, 'analyse') and indice_sentinel.analyse else None
                parcelle_mask = None
                
                bbox = metadata.get('bbox', [])
                if parcelle and parcelle.geometry and bbox and len(bbox) == 4:
                    parcelle_mask = _creer_masque_parcelle(parcelle.geometry, bbox, width, height)
                
                # Filtrer les valeurs valides ET à l'intérieur de la parcelle
                valid_mask = ~np.isnan(band_data) & np.isfinite(band_data)
                
                if parcelle_mask is not None:
                    valid_mask = valid_mask & parcelle_mask
                
                valid_data = band_data[valid_mask]
                
                if len(valid_data) == 0:
                    return Response({
                        'min': 0,
                        'max': 0,
                        'mean': 0,
                        'std': 0,
                        'histogram': [],
                        'bins': []
                    })
                
                # Calculer les statistiques
                min_val = float(np.min(valid_data))
                max_val = float(np.max(valid_data))
                mean_val = float(np.mean(valid_data))
                std_val = float(np.std(valid_data))
                
                # Créer l'histogramme (50 bins)
                num_bins = 50
                hist, bins = np.histogram(valid_data, bins=num_bins, range=(min_val, max_val))
                
                return Response({
                    'min': min_val,
                    'max': max_val,
                    'mean': mean_val,
                    'std': std_val,
                    'count': len(valid_data),
                    'histogram': hist.tolist(),
                    'bins': bins.tolist()
                })
            
        except Exception as e:
            import traceback
            traceback.print_exc()
            return Response(
                {'error': f'Erreur lors du calcul de l\'histogramme: {str(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False, methods=['get'])
    def disponibles(self, request):
        """Retourne tous les indices disponibles pour une analyse et une date"""
        analyse_id = request.query_params.get('analyse_id')
        date_debut = request.query_params.get('date_debut')
        
        if not analyse_id:
            return Response(
                {'error': 'Le paramètre analyse_id est requis'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        try:
            queryset = IndiceSentinel.objects.filter(analyse_id=analyse_id)
            
            if date_debut:
                queryset = queryset.filter(date_debut=date_debut)
            
            indices_data = []
            for indice in queryset:
                metadata = indice.metadata or {}
                indices_disponibles = metadata.get('indices', [])
                
                indices_data.append({
                    'id': indice.id,
                    'date_debut': indice.date_debut.isoformat() if indice.date_debut else None,
                    'date_fin': indice.date_fin.isoformat() if indice.date_fin else None,
                    'resolution': indice.resolution,
                    'bbox': metadata.get('bbox', []),
                    'indices_disponibles': indices_disponibles,
                    'image_url_template': request.build_absolute_uri(f'/api/indices/{indice.id}/image/?indice={{indice}}') if indice.fichier else None
                })
            
            return Response({
                'indices': indices_data,
                'total': len(indices_data)
            })
        except Exception as e:
            return Response(
                {'error': f'Erreur lors de la récupération des indices: {str(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )