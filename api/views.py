from rest_framework import viewsets, status
from rest_framework.decorators import action, api_view
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.pagination import PageNumberPagination
from django.contrib.gis.geos import GEOSGeometry
from django.views.generic import TemplateView
from django.db.models import Count, Q
from django.http import HttpResponse, Http404, FileResponse
from django.views.decorators.cache import cache_control
from django.views.decorators.http import require_http_methods
from .models import TelepacParcelle, ZoneAnalyse, AnalyseCulture, BandeSentinel, TuileZone
from .serializers import (
    TelepacParcelleSerializer,
    ZoneAnalyseSerializer,
    ZoneAnalyseSimpleSerializer,
    ZoneAnalyseCreateSerializer,
    AnalyseCultureSerializer,
    BandeSentinelSerializer,
    TuileZoneSerializer,
    TuileZoneMinimalSerializer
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
from config import celery_app
from .utils import get_reference_year, get_years_window
from .codes_cultures import get_codes_cultures_mapping


class StandardResultsSetPagination(PageNumberPagination):
    page_size = 20
    page_size_query_param = 'page_size'
    max_page_size = 100


class TelepacParcelleViewSet(viewsets.ReadOnlyModelViewSet):
    pagination_class = StandardResultsSetPagination
    queryset = TelepacParcelle.objects.all()
    serializer_class = TelepacParcelleSerializer

    def get_queryset(self):
        queryset = super().get_queryset()
        annee = self.request.query_params.get('annee')
        code_culture = self.request.query_params.get('code_culture')
        code_parcelle = self.request.query_params.get('code_parcelle')
        zone_id = self.request.query_params.get('zone_id')
        
        if annee:
            try:
                annee_int = int(annee)
                queryset = queryset.filter(annee=annee_int)
            except ValueError:
                pass  # Ignorer si l'année n'est pas un entier valide
        
        if code_parcelle:
            queryset = queryset.filter(code_parcelle=code_parcelle)
        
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
    pagination_class = StandardResultsSetPagination

    def get_queryset(self):
        """Optimiser les requêtes - pas de prefetch pour la liste"""
        return ZoneAnalyse.objects.all()

    def get_serializer_class(self):
        if self.action == 'create':
            return ZoneAnalyseCreateSerializer
        elif self.action == 'list':
            # Utiliser le serializer simplifié pour la liste (sans analyses_parcelles)
            return ZoneAnalyseSimpleSerializer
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
    
    @action(detail=True, methods=['get'])
    def analyses_incompletes(self, request, pk=None):
        """Détecte les analyses incomplètes pour cette zone"""
        zone = self.get_object()
        annee = request.query_params.get('annee')
        
        try:
            annee_int = int(annee) if annee else None
        except ValueError:
            return Response(
                {'error': 'Le paramètre annee doit être un entier'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        # Récupérer toutes les analyses de la zone
        analyses = AnalyseCulture.objects.filter(zone=zone)
        if annee_int:
            analyses = analyses.filter(annee=annee_int)
        
        analyses_incompletes = []
        for analyse in analyses:
            # Une analyse est incomplète si :
            # - Elle n'a pas de bandes téléchargées
            # - Elle n'a pas de libelle_culture (pas d'identification)
            # - Elle a une progression indiquant qu'elle est interrompue
            is_incomplete = False
            raisons = []
            
            if analyse.bandes.count() == 0:
                is_incomplete = True
                raisons.append('pas_de_bandes')
            
            if not analyse.libelle_culture:
                is_incomplete = True
                raisons.append('pas_d_identification')
            
            # Vérifier la progression dans la zone
            if zone.analyse_progress:
                progress = zone.analyse_progress.get(str(analyse.annee), {})
                if progress.get('status') == 'interrompu':
                    is_incomplete = True
                    raisons.append('interrompu')
            
            if is_incomplete:
                analyses_incompletes.append({
                    'analyse_id': analyse.id,
                    'parcelle_id': analyse.parcelle.id if analyse.parcelle else None,
                    'parcelle_code': analyse.parcelle.code_parcelle if analyse.parcelle else None,
                    'annee': analyse.annee,
                    'raisons': raisons,
                    'bandes_count': analyse.bandes.count(),
                    'has_libelle': bool(analyse.libelle_culture)
                })
        
        return Response({
            'zone_id': zone.id,
            'zone_nom': zone.nom or f'Zone {zone.id}',
            'annee': annee_int,
            'analyses_incompletes': analyses_incompletes,
            'total_incompletes': len(analyses_incompletes),
            'total_analyses': analyses.count()
        }, status=status.HTTP_200_OK)
    
    @action(detail=True, methods=['post'])
    def reprendre_analyse(self, request, pk=None):
        """Reprend une analyse interrompue là où elle s'est arrêtée"""
        zone = self.get_object()
        annees = request.data.get('annees')
        if not annees:
            annees = [request.data.get('annee')] if request.data.get('annee') else None
        
        if not annees:
            return Response(
                {'error': 'Le paramètre annees ou annee est requis'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        utiliser_api = request.data.get('utiliser_api', True)
        force = request.data.get('force', False)
        async_mode = request.data.get('async', True)
        
        try:
            if async_mode:
                # Lancer les tâches Celery en mode reprise
                task_ids = []
                for annee in annees:
                    task = analyser_zone_task.delay(
                        zone.id, 
                        annee, 
                        force=force, 
                        utiliser_api=utiliser_api,
                        resume=True  # Mode reprise
                    )
                    task_ids.append({
                        'annee': annee,
                        'task_id': task.id,
                        'status': 'pending',
                        'resume': True
                    })
                
                return Response({
                    'zone': ZoneAnalyseSerializer(zone, context={'request': request}).data,
                    'tasks': task_ids,
                    'message': f'Reprise de l\'analyse lancée en arrière-plan pour {len(annees)} année(s)',
                    'async': True,
                    'resume': True
                }, status=status.HTTP_202_ACCEPTED)
            else:
                # Mode synchrone (pour compatibilité)
                service = CultureIdentificationService()
                all_analyses = []
                
                for annee in annees:
                    # Récupérer la progression
                    progress = zone.analyse_progress.get(str(annee), {}) if zone.analyse_progress else {}
                    parcelles_traitees = set(progress.get('parcelles_traitees', []))
                    
                    analyses = service.analyser_zone(
                        zone, 
                        annee, 
                        force=force, 
                        utiliser_api=utiliser_api,
                        resume=True,
                        parcelles_traitees=parcelles_traitees
                    )
                    all_analyses.extend([AnalyseCultureSerializer(a, context={'request': request}).data for a in analyses])
                
                zone.refresh_from_db()
                
                return Response({
                    'zone': ZoneAnalyseSerializer(zone, context={'request': request}).data,
                    'analyses': all_analyses,
                    'total_analyses': len(all_analyses),
                    'async': False,
                    'resume': True
                }, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {'error': str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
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
            
            # Pagination manuelle pour cet endpoint
            paginator = StandardResultsSetPagination()
            page = int(request.query_params.get('page', 1))
            page_size = int(request.query_params.get('page_size', paginator.page_size))
            
            total = len(resultats)
            start = (page - 1) * page_size
            end = start + page_size
            paginated_results = resultats[start:end]
            
            # Construire la réponse paginée
            next_url = None
            previous_url = None
            if end < total:
                next_url = f"{request.build_absolute_uri()}?page={page + 1}&page_size={page_size}"
            if start > 0:
                previous_url = f"{request.build_absolute_uri()}?page={page - 1}&page_size={page_size}"
            
            return Response({
                'count': total,
                'next': next_url,
                'previous': previous_url,
                'zone': ZoneAnalyseSerializer(zone, context={'request': request}).data,
                'parcelles': paginated_results,
                'total': total,
                'async': False
            }, status=status.HTTP_200_OK)
    


class AnalyseCultureViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = AnalyseCulture.objects.all()
    serializer_class = AnalyseCultureSerializer
    pagination_class = StandardResultsSetPagination

    def get_queryset(self):
        queryset = super().get_queryset()
        # Précharger la parcelle et la zone pour éviter les requêtes N+1
        # Ne pas précharger les bandes par défaut - elles seront chargées à la demande
        queryset = queryset.select_related('parcelle', 'zone')
        
        # Précharger les bandes uniquement si explicitement demandé
        include_bandes = self.request.query_params.get('include_bandes', 'false').lower() == 'true'
        if include_bandes:
            queryset = queryset.prefetch_related('bandes')
        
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
    pagination_class = StandardResultsSetPagination

    def get_serializer_class(self):
        """Utiliser un serializer minimal si le paramètre 'minimal' est présent"""
        if self.request.query_params.get('minimal') == 'true':
            from .serializers import BandeSentinelMinimalSerializer
            return BandeSentinelMinimalSerializer
        return BandeSentinelSerializer

    def get_queryset(self):
        """Optimiser avec select_related et filtres"""
        # Si minimal, ne pas charger les relations inutiles
        if self.request.query_params.get('minimal') == 'true':
            queryset = BandeSentinel.objects.only('id', 'nom_bande', 'date_debut', 'date_fin', 'metadata')
        else:
            queryset = BandeSentinel.objects.select_related('analyse__parcelle').all()
        
        analyse_id = self.request.query_params.get('analyse')
        zone_id = self.request.query_params.get('zone_id')
        nom_bande = self.request.query_params.get('nom_bande')
        date_debut = self.request.query_params.get('date_debut')
        date_fin = self.request.query_params.get('date_fin')
        
        if analyse_id:
            queryset = queryset.filter(analyse_id=analyse_id)
        if zone_id:
            queryset = queryset.filter(analyse__zone_id=zone_id)
        if nom_bande:
            queryset = queryset.filter(nom_bande=nom_bande)
        if date_debut:
            queryset = queryset.filter(date_debut__gte=date_debut)
        if date_fin:
            queryset = queryset.filter(date_fin__lte=date_fin)
        
        return queryset
    
    def list(self, request, *args, **kwargs):
        """Désactiver la pagination si minimal=true pour éviter les appels multiples"""
        if request.query_params.get('minimal') == 'true':
            self.pagination_class = None
        return super().list(request, *args, **kwargs)
    
    @action(detail=True, methods=['get'])
    def extract(self, request, pk=None):
        """
        Extrait une bande depuis un TIFF multi-bandes et retourne un PNG
        Format: /api/bandes/{id}/extract/?normalize=true&gain=3.0
        """
        from django.http import HttpResponse, Http404
        from django.conf import settings
        import os
        import rasterio
        import numpy as np
        from PIL import Image
        import io
        
        bande = self.get_object()
        
        # Vérifier si la bande utilise un TIFF
        if not bande.fichier_tiff or bande.bande_index is None:
            # Fallback sur le fichier PNG individuel si disponible
            if bande.fichier:
                from django.http import FileResponse
                return FileResponse(open(bande.fichier.path, 'rb'), content_type='image/png')
            raise Http404("Bande non disponible (ni TIFF ni PNG)")
        
        try:
            # Lire le TIFF
            tiff_path = bande.fichier_tiff.path
            if not os.path.exists(tiff_path):
                raise Http404("Fichier TIFF introuvable")
            
            # Paramètres de normalisation
            normalize = request.query_params.get('normalize', 'true').lower() == 'true'
            gain = float(request.query_params.get('gain', '3.0'))
            
            # Extraire la bande spécifique depuis le TIFF
            with rasterio.open(tiff_path) as src:
                # Vérifier que l'index est valide
                if bande.bande_index < 1 or bande.bande_index > src.count:
                    raise Http404(f"Index de bande invalide: {bande.bande_index} (TIFF a {src.count} bandes)")
                
                # Lire la bande (rasterio utilise des indices 1-based)
                band_data = src.read(bande.bande_index)
                
                # Convertir en 2D si nécessaire
                if len(band_data.shape) == 3:
                    band_data = band_data[0, :, :]
            
            # Normaliser les données
            if normalize:
                # Remplacer NaN par 0
                band_data_clean = np.where(np.isnan(band_data), 0, band_data)
                
                # Normaliser selon le type de bande
                if bande.nom_bande in ['CLP']:
                    # CLP est déjà en 0-1, convertir directement
                    normalized = np.clip(band_data_clean * 255, 0, 255).astype(np.uint8)
                elif bande.nom_bande in ['SCL']:
                    # SCL est en classes 0-11, étirer pour visualisation
                    normalized = np.clip(band_data_clean * 20, 0, 255).astype(np.uint8)
                else:
                    # Bandes de réflectance: appliquer gain et normaliser
                    normalized = np.clip(band_data_clean * gain * 255, 0, 255).astype(np.uint8)
            else:
                # Pas de normalisation, convertir directement
                normalized = np.clip(band_data, 0, 255).astype(np.uint8)
            
            # Créer l'image PNG
            img = Image.fromarray(normalized, 'L')  # Mode L = grayscale
            
            # Sauvegarder dans un buffer
            buffer = io.BytesIO()
            img.save(buffer, format='PNG')
            buffer.seek(0)
            
            # Retourner la réponse
            response = HttpResponse(buffer.read(), content_type='image/png')
            response['Content-Disposition'] = f'inline; filename="bande_{bande.nom_bande}_{bande.id}.png"'
            response['Cache-Control'] = 'public, max-age=3600'
            return response
            
        except Exception as e:
            print(f"Erreur lors de l'extraction de la bande depuis le TIFF: {e}")
            import traceback
            traceback.print_exc()
            raise Http404(f"Erreur lors de l'extraction: {str(e)}")


@api_view(['GET'])
@require_http_methods(['GET', 'HEAD'])
@cache_control(max_age=3600, public=True)
def bande_tile_view(request, bande_id, z, x, y):
    """
    Service de tuiles XYZ pour les bandes Sentinel - redirige vers TuileZone si disponible
    Format: /api/bandes/{id}/tile/{z}/{x}/{y}.png
    
    Si la bande provient d'une TuileZone (bande.tuile_zone), utilise la tuile complète.
    Sinon, retourne une erreur 404 (les tuiles doivent être créées via TuileZone).
    """
    try:
        bande = BandeSentinel.objects.select_related('analyse', 'tuile_zone').get(pk=bande_id)
    except BandeSentinel.DoesNotExist:
        raise Http404("Bande non trouvée")
    
    # Si la bande provient d'une TuileZone, utiliser la tuile complète
    if bande.tuile_zone and bande.tuile_zone.fichier:
        return tuile_zone_tile_view(request, bande.tuile_zone.id, z, x, y)
    
    # Sinon, erreur - les tuiles doivent être créées via TuileZone
    raise Http404("Cette bande n'a pas de tuile complète associée. Utilisez TuileZone pour créer les tuiles.")
    
    try:
        from PIL import Image
        import math
        import io
        import numpy as np
        
        # Récupérer les paramètres de normalisation
        normalize = request.query_params.get('normalize', 'false').lower() == 'true'
        min_val = request.query_params.get('min')
        max_val = request.query_params.get('max')
        
        # Récupérer le bbox de la bande depuis les métadonnées
        metadata = bande.metadata or {}
        bbox = metadata.get('bbox')
        if not bbox or len(bbox) != 4:
            raise Http404("Bbox non disponible pour cette bande")
        
        minx, miny, maxx, maxy = bbox
        
        # Calculer le bbox de la tuile demandée (WGS84) avec mercantile pour éviter toute erreur de projection
        import mercantile
        tile_bounds = mercantile.bounds(x, y, z)  # (west, south, east, north)
        tile_min_lon, tile_min_lat, tile_max_lon, tile_max_lat = tile_bounds
        
        # Charger l'image source
        img_path = bande.fichier.path
        img = Image.open(img_path)
        img_width, img_height = img.size
        
        # Calculer les coordonnées pixel correspondant au bbox de la tuile
        def lon_to_pixel(lon, img_w, bbox_minx, bbox_maxx):
            return int((lon - bbox_minx) / (bbox_maxx - bbox_minx) * img_w)
        
        def lat_to_pixel(lat, img_h, bbox_miny, bbox_maxy):
            # Inverser car l'origine Y est en haut pour les images
            return int((bbox_maxy - lat) / (bbox_maxy - bbox_miny) * img_h)
        
        # Calculer la zone à découper dans l'image source
        x1 = max(0, lon_to_pixel(tile_min_lon, img_width, minx, maxx))
        x2 = min(img_width, lon_to_pixel(tile_max_lon, img_width, minx, maxx))
        y1 = max(0, lat_to_pixel(tile_max_lat, img_height, miny, maxy))
        y2 = min(img_height, lat_to_pixel(tile_min_lat, img_height, miny, maxy))
        
        # Vérifier que la zone est valide
        if x2 <= x1 or y2 <= y1:
            # Tuile en dehors de l'image, retourner une tuile transparente
            tile_img = Image.new('RGBA', (256, 256), (0, 0, 0, 0))
        else:
            # Découper la zone de l'image source
            cropped = img.crop((x1, y1, x2, y2))
            
            # Redimensionner à 256x256 (taille standard des tuiles)
            tile_img = cropped.resize((256, 256), Image.Resampling.LANCZOS)
            
            # Appliquer la normalisation si demandée
            if normalize and min_val is not None and max_val is not None:
                try:
                    min_n = float(min_val)
                    max_n = float(max_val)
                    if max_n > min_n:
                        # Convertir en numpy array pour la normalisation
                        img_array = np.array(tile_img, dtype=np.float32)
                        
                        # Normaliser chaque canal (R, G, B)
                        for c in range(3):  # R, G, B seulement (pas alpha)
                            channel = img_array[:, :, c]
                            # Normaliser entre 0 et 1 puis appliquer dégradé vert-rouge
                            normalized = np.clip((channel - min_n) / (max_n - min_n), 0, 1)
                            
                            # Appliquer dégradé vert (0) -> jaune -> rouge (1)
                            # Vert à jaune (0-0.5): R augmente, G=255, B=0
                            # Jaune à rouge (0.5-1): R=255, G diminue, B=0
                            mask_low = normalized < 0.5
                            mask_high = normalized >= 0.5
                            
                            if c == 0:  # R
                                img_array[:, :, 0] = np.where(mask_low, normalized * 2 * 255, 255)
                            elif c == 1:  # G
                                img_array[:, :, 1] = np.where(mask_low, 255, (1 - (normalized - 0.5) * 2) * 255)
                            elif c == 2:  # B
                                img_array[:, :, 2] = 0
                        
                        # Convertir back en Image
                        tile_img = Image.fromarray(np.clip(img_array, 0, 255).astype(np.uint8))
                except (ValueError, TypeError) as e:
                    # En cas d'erreur, retourner l'image sans normalisation
                    pass
        
        # Convertir en PNG et retourner
        output = io.BytesIO()
        tile_img.save(output, format='PNG')
        output.seek(0)
        
        response = HttpResponse(output.read(), content_type='image/png')
        response['Cache-Control'] = 'public, max-age=3600'
        return response
        
    except Exception as e:
        import traceback
        traceback.print_exc()
        raise Http404(f"Erreur lors de la génération de la tuile: {str(e)}")


@api_view(['GET'])
def bande_tilejson_view(request, bande_id):
    """
    Retourne le TileJSON pour une bande (compatible Mapbox)
    """
    try:
        bande = BandeSentinel.objects.select_related('analyse').get(pk=bande_id)
    except BandeSentinel.DoesNotExist:
        return Response({'error': 'Bande non trouvée'}, status=status.HTTP_404_NOT_FOUND)
    
    metadata = bande.metadata or {}
    bbox = metadata.get('bbox', [-180, -90, 180, 90])
    
    # Construire l'URL de base pour les tuiles
    base_url = request.build_absolute_uri(f'/api/bandes/{bande_id}/tile/{{z}}/{{x}}/{{y}}.png')
    
    tilejson = {
        'tilejson': '3.0.0',
        'name': f'Bande {bande.nom_bande} - {bande.date_debut}',
        'description': f'Bande Sentinel {bande.nom_bande}',
        'version': '1.0.0',
        'attribution': 'Sentinel Hub',
        'scheme': 'xyz',
        'tiles': [base_url],
        'minzoom': 0,
        'maxzoom': 18,
        'bounds': bbox,  # [minx, miny, maxx, maxy]
        'center': [(bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2, 10]
    }
    
    return Response(tilejson)


@api_view(['GET'])
def bandes_minimal_list_view(request):
    """
    Endpoint optimisé pour retourner seulement les IDs et bbox des bandes filtrées
    Sans pagination pour éviter les appels multiples
    """
    zone_id = request.query_params.get('zone_id')
    nom_bande = request.query_params.get('nom_bande')
    date_debut = request.query_params.get('date_debut')
    date_fin = request.query_params.get('date_fin')
    date_exacte = request.query_params.get('date')  # Date exacte au format YYYY-MM-DD
    
    if not zone_id or not nom_bande:
        return Response(
            {'error': 'zone_id et nom_bande sont requis'}, 
            status=status.HTTP_400_BAD_REQUEST
        )
    
    queryset = BandeSentinel.objects.only('id', 'nom_bande', 'date_debut', 'date_fin', 'metadata')
    queryset = queryset.filter(analyse__zone_id=zone_id, nom_bande=nom_bande)
    
    # Si date_exacte est fournie, filtrer par date exacte (jour)
    if date_exacte:
        from datetime import datetime
        try:
            date_obj = datetime.strptime(date_exacte, '%Y-%m-%d').date()
            # date_debut est déjà un DateField, inutile de passer par __date
            queryset = queryset.filter(date_debut=date_obj)
        except ValueError:
            return Response(
                {'error': 'Format de date invalide. Utilisez YYYY-MM-DD'}, 
                status=status.HTTP_400_BAD_REQUEST
            )
    else:
        # Sinon, utiliser les filtres de plage
        if date_debut:
            queryset = queryset.filter(date_debut__gte=date_debut)
        if date_fin:
            queryset = queryset.filter(date_fin__lte=date_fin)
    
    # Retourner seulement les données nécessaires
    result = []
    for bande in queryset:
        metadata = bande.metadata or {}
        bbox = metadata.get('bbox')
        if bbox and isinstance(bbox, list) and len(bbox) == 4:
            result.append({
                'id': bande.id,
                'nom_bande': bande.nom_bande,
                'date_debut': bande.date_debut.isoformat() if bande.date_debut else None,
                'date_fin': bande.date_fin.isoformat() if bande.date_fin else None,
                'metadata': {
                    'bbox': bbox
                }
            })
    
    return Response({
        'results': result,
        'count': len(result)
    })


@api_view(['GET'])
def bandes_stats_view(request):
    """
    Endpoint pour récupérer les statistiques (min/max/moyenne) des bandes filtrées
    Utile pour l'histogramme et la normalisation
    """
    zone_id = request.query_params.get('zone_id')
    nom_bande = request.query_params.get('nom_bande')
    date_exacte = request.query_params.get('date')
    
    if not zone_id or not nom_bande:
        return Response(
            {'error': 'zone_id et nom_bande sont requis'}, 
            status=status.HTTP_400_BAD_REQUEST
        )
    
    queryset = BandeSentinel.objects.only('id', 'nom_bande', 'date_debut', 'date_fin', 'metadata', 'fichier')
    queryset = queryset.filter(analyse__zone_id=zone_id, nom_bande=nom_bande)
    
    # Filtrer par date si fournie
    if date_exacte:
        from datetime import datetime
        try:
            date_obj = datetime.strptime(date_exacte, '%Y-%m-%d').date()
            # date_debut est un DateField, filtrer directement sans __date
            queryset = queryset.filter(date_debut=date_obj)
        except ValueError:
            return Response(
                {'error': 'Format de date invalide. Utilisez YYYY-MM-DD'}, 
                status=status.HTTP_400_BAD_REQUEST
            )
    
    # Calculer les statistiques pour toutes les bandes
    all_pixels = []
    result_stats = []
    
    for bande in queryset:
        if not bande.fichier:
            continue
            
        try:
            from PIL import Image
            import numpy as np
            
            img_path = bande.fichier.path
            img = Image.open(img_path)
            img_array = np.array(img)
            
            # Si l'image a un canal alpha, ignorer les pixels transparents
            bande_pixels = None
            if len(img_array.shape) == 3:
                if img_array.shape[2] == 4:
                    alpha = img_array[:, :, 3]
                    valid_mask = alpha > 0
                    if np.any(valid_mask):
                        # Prendre seulement les pixels valides (non transparents)
                        rgb_data = img_array[:, :, :3][valid_mask]
                        # Convertir en niveaux de gris pour les statistiques
                        bande_pixels = np.mean(rgb_data, axis=1).astype(np.uint8)
                        all_pixels.extend(bande_pixels.tolist())
                else:
                    # Pas d'alpha, prendre tous les pixels
                    bande_pixels = np.mean(img_array, axis=2).astype(np.uint8)
                    all_pixels.extend(bande_pixels.flatten().tolist())
            elif len(img_array.shape) == 2:
                # Image en niveaux de gris
                bande_pixels = img_array.astype(np.uint8)
                all_pixels.extend(bande_pixels.flatten().tolist())
            
            # Calculer les stats pour cette bande
            if bande_pixels is not None and bande_pixels.size > 0:
                result_stats.append({
                    'bande_id': bande.id,
                    'date_debut': bande.date_debut.isoformat() if bande.date_debut else None,
                    'min': int(np.min(bande_pixels)),
                    'max': int(np.max(bande_pixels)),
                    'mean': float(np.mean(bande_pixels)),
                    'pixel_count': int(bande_pixels.size)
                })
        except Exception as e:
            # Ignorer les erreurs pour cette bande
            continue
    
    # Calculer les stats globales
    if all_pixels:
        sorted_pixels = sorted(all_pixels)
        # Utiliser les percentiles 2% et 98% pour la normalisation (comme dans l'ancien code)
        percentile_2 = sorted_pixels[int(len(sorted_pixels) * 0.02)] if len(sorted_pixels) > 0 else 0
        percentile_98 = sorted_pixels[int(len(sorted_pixels) * 0.98)] if len(sorted_pixels) > 0 else 255
        
        return Response({
            'global': {
                'min': min(all_pixels),
                'max': max(all_pixels),
                'mean': sum(all_pixels) / len(all_pixels),
                'percentile_2': percentile_2,
                'percentile_98': percentile_98,
                'total_pixels': len(all_pixels)
            },
            'by_bande': result_stats,
            'count': len(result_stats)
        })
    else:
            return Response({
                'global': None,
                'by_bande': [],
                'count': 0
            })


@api_view(['GET'])
@cache_control(max_age=0, no_cache=True, no_store=True, must_revalidate=True)
def tuile_zone_tile_view(request, tuile_id, z, x, y):
    """
    Proxy HTTP vers titiler pour servir des tuiles depuis un TIFF géoréférencé.
    Format: /api/tuiles-zone/{id}/tile/{z}/{x}/{y}.png?normalize=true&min=0&max=255&mask_parcelles=false
    """
    from django.conf import settings
    import os
    import requests
    import urllib.parse
    
    try:
        tuile = TuileZone.objects.select_related('zone').get(pk=tuile_id)
    except TuileZone.DoesNotExist:
        raise Http404("Tuile non trouvée")
    
    if not tuile.fichier:
        raise Http404("Fichier de tuile non disponible")
    
    # Construire le chemin du fichier relatif depuis MEDIA_ROOT
    file_path = tuile.fichier.path
    media_root = settings.MEDIA_ROOT
    
    if not file_path.startswith(str(media_root)):
        raise Http404("Fichier de tuile en dehors de MEDIA_ROOT")
    
    # Chemin relatif depuis MEDIA_ROOT
    relative_path = file_path[len(str(media_root)):].lstrip('/')
    
    # Construire l'URL du fichier pour titiler
    # Utiliser un proxy HTTP avec support Range pour que titiler (autre conteneur) puisse lire le fichier
    django_media_base = os.getenv('DJANGO_MEDIA_PROXY_URL', 'http://django:8000/api/media-range')
    file_url = f"{django_media_base}/{relative_path}"
    
    # URL de base de titiler
    titiler_base_url = os.getenv('TITILER_URL', 'http://titiler:8080')
    
    # Récupérer les paramètres
    normalize = request.query_params.get('normalize', 'false').lower() == 'true'
    min_val = request.query_params.get('min')
    max_val = request.query_params.get('max')
    mask_parcelles = request.query_params.get('mask_parcelles', 'false').lower() == 'true'
    
    import json
    import os
    debug_log_path = '/app/.cursor/debug.log'
    # Construire les paramètres pour titiler
    params = {'url': file_url}
    
    # Si le fichier est un TIFF multi-bandes, spécifier la bande à utiliser
    # Les métadonnées contiennent bande_index (0-based)
    metadata = tuile.metadata or {}
    bande_index = metadata.get('bande_index')
    
    # Utiliser les métadonnées pour déterminer l'index de bande (pas besoin d'ouvrir le fichier)
    # Les fichiers TuileZone sont généralement multi-bandes
    # bande_index dans metadata est 0-based, titiler attend 1-based
    if bande_index is not None:
        bidx = bande_index + 1  # titiler attend 1-based
        params['bidx'] = [bidx]
    
    # Titiler supporte rescale pour la normalisation
    if normalize and min_val and max_val:
        metadata = tuile.metadata or {}
        if 'min_raw' in metadata and 'max_raw' in metadata:
            min_val_normalized = metadata['min_raw']
            max_val_normalized = metadata['max_raw']
        elif 'percentile_2_raw' in metadata and 'percentile_98_raw' in metadata:
            min_val_normalized = metadata['percentile_2_raw']
            max_val_normalized = metadata['percentile_98_raw']
        else:
            min_val_normalized = float(min_val) / 255.0
            max_val_normalized = float(max_val) / 255.0
        
        params['rescale'] = f"{min_val_normalized},{max_val_normalized}"
    
    # Construire l'URL complète vers titiler
    # urllib.parse.urlencode avec doseq=True pour gérer les listes (bidx)
    query_string = urllib.parse.urlencode(params, doseq=True)
    titiler_url = f"{titiler_base_url}/cog/tiles/{z}/{x}/{y}?{query_string}"
    
    # Vérifier l'existence du fichier avant l'appel titiler
    try:
        file_exists = os.path.exists(file_path)
        file_size = os.path.getsize(file_path) if file_exists else None
        with open(debug_log_path, 'a') as f:
            f.write(json.dumps({
                'sessionId': 'debug-session',
                'runId': 'run7',
                'hypothesisId': 'F',
                'location': 'api/views.py:1478',
                'message': 'Vérification fichier avant titiler',
                'data': {
                    'file_path': file_path,
                    'file_exists': file_exists,
                    'file_size': file_size
                },
                'timestamp': int(__import__('time').time() * 1000)
            }) + '\n')
    except Exception as e:
        import sys
        sys.stderr.write(f"DEBUG LOG ERROR: {e}\n")
    
    # #region agent log
    try:
        with open(debug_log_path, 'a') as f:
            f.write(json.dumps({
                'sessionId': 'debug-session',
                'runId': 'run1',
                'hypothesisId': 'A,D',
                'location': 'api/views.py:1323',
                'message': 'URL titiler construite',
                'data': {'titiler_url': titiler_url, 'params': params},
                'timestamp': int(__import__('time').time() * 1000)
            }) + '\n')
    except Exception as e:
        import sys
        sys.stderr.write(f"DEBUG LOG ERROR: {e}\n")
    # #endregion
    
    try:
        # Faire une requête HTTP vers titiler
        response = requests.get(titiler_url, timeout=30, stream=True)
        
        # Gérer les erreurs 500 de titiler (fichier corrompu ou format non supporté)
        if response.status_code == 500:
            # #region agent log
            try:
                import json
                debug_log_path = '/app/.cursor/debug.log'
                with open(debug_log_path, 'a') as f:
                    f.write(json.dumps({
                        'sessionId': 'debug-session',
                        'runId': 'run5',
                        'hypothesisId': 'N',
                        'location': 'api/views.py:1484',
                        'message': 'Erreur 500 de titiler détectée, retour tuile transparente',
                        'data': {
                            'z': z, 'x': x, 'y': y,
                            'tuile_id': tuile_id,
                            'file_url': file_url,
                            'titiler_url': titiler_url,
                            'status_code': response.status_code,
                            'response_text': response.text[:500] if hasattr(response, 'text') else None
                        },
                        'timestamp': int(__import__('time').time() * 1000)
                    }) + '\n')
            except: pass
            # #endregion
            # Retourner une tuile transparente au lieu d'une erreur
            from PIL import Image
            import io
            tile_img = Image.new('RGBA', (256, 256), (0, 0, 0, 0))
            output = io.BytesIO()
            tile_img.save(output, format='PNG')
            output.seek(0)
            transparent_response = HttpResponse(output.read(), content_type='image/png')
            transparent_response['Cache-Control'] = 'public, max-age=3600'
            return transparent_response
        
        # Gérer autres codes d'erreur HTTP
        if response.status_code >= 400:
            try:
                with open(debug_log_path, 'a') as f:
                    f.write(json.dumps({
                        'sessionId': 'debug-session',
                        'runId': 'run7',
                        'hypothesisId': 'N',
                        'location': 'api/views.py:1510',
                        'message': 'Réponse titiler non 200',
                        'data': {
                            'z': z, 'x': x, 'y': y,
                            'tuile_id': tuile_id,
                            'status_code': response.status_code,
                            'response_text': response.text[:500] if hasattr(response, 'text') else None,
                            'file_exists': 'file_exists' in locals() and file_exists
                        },
                        'timestamp': int(__import__('time').time() * 1000)
                    }) + '\n')
            except: pass
        
        response.raise_for_status()
        
        # #region agent log
        try:
            import json
            debug_log_path = '/app/.cursor/debug.log'
            content_size = len(response.content) if hasattr(response, 'content') else 0
            # Vérifier si l'image est noire en analysant quelques pixels
            is_black = False
            try:
                from PIL import Image
                import io
                img = Image.open(io.BytesIO(response.content))
                # Échantillonner quelques pixels pour vérifier s'ils sont noirs
                pixels_sample = []
                width, height = img.size
                for i in range(0, min(100, width * height), max(1, (width * height) // 100)):
                    x_sample = i % width
                    y_sample = i // width
                    if y_sample < height:
                        pixel = img.getpixel((x_sample, y_sample))
                        if isinstance(pixel, tuple):
                            pixels_sample.append(sum(pixel[:3]) / len(pixel[:3]))
                        else:
                            pixels_sample.append(pixel)
                avg_brightness = sum(pixels_sample) / len(pixels_sample) if pixels_sample else 0
                is_black = avg_brightness < 10  # Seuil pour considérer l'image comme noire
            except:
                pass
            
            with open(debug_log_path, 'a') as f:
                f.write(json.dumps({
                    'sessionId': 'debug-session',
                    'runId': 'run4',
                    'hypothesisId': 'K,L,M',
                    'location': 'api/views.py:1330',
                    'message': 'Réponse titiler reçue',
                    'data': {
                        'z': z, 'x': x, 'y': y,
                        'status_code': response.status_code, 
                        'content_type': response.headers.get('Content-Type'), 
                        'content_size': content_size,
                        'is_black': is_black,
                        'avg_brightness': avg_brightness if 'avg_brightness' in locals() else None,
                        'rescale_used': params.get('rescale')
                    },
                    'timestamp': int(__import__('time').time() * 1000)
                }) + '\n')
        except Exception as e:
            import sys
            sys.stderr.write(f"DEBUG LOG ERROR: {e}\n")
        # #endregion
        
        # Appliquer le masque des parcelles si demandé
        if mask_parcelles:
            # #region agent log
            try:
                import json
                debug_log_path = '/app/.cursor/debug.log'
                with open(debug_log_path, 'a') as f:
                    f.write(json.dumps({
                        'sessionId': 'debug-session',
                        'runId': 'run6',
                        'hypothesisId': 'Q',
                        'location': 'api/views.py:1548',
                        'message': 'Masquage des parcelles activé',
                        'data': {
                            'z': z, 'x': x, 'y': y,
                            'tuile_id': tuile_id,
                            'annee': tuile.annee,
                            'zone_id': tuile.zone.id
                        },
                        'timestamp': int(__import__('time').time() * 1000)
                    }) + '\n')
            except: pass
            # #endregion
            
            from PIL import Image
            import io
            import json
            import mercantile
            
            try:
                # Charger l'image retournée par titiler
                tile_img = Image.open(io.BytesIO(response.content))
                
                # Appliquer le dégradé vert-rouge si normalisation activée
                if normalize and min_val and max_val:
                    import numpy as np
                    
                    # Titiler retourne une image normalisée (grâce à rescale), mais elle peut être en niveaux de gris (L)
                    # Convertir en RGB si nécessaire
                    if tile_img.mode == 'L':
                        # Image en niveaux de gris, convertir en RGB
                        tile_img = tile_img.convert('RGB')
                    elif tile_img.mode not in ['RGB', 'RGBA']:
                        tile_img = tile_img.convert('RGB')
                    
                    # Convertir en numpy array
                    img_array = np.array(tile_img, dtype=np.float32)
                    
                    # Si l'image est en RGB, prendre la moyenne des canaux pour obtenir une valeur normalisée
                    # (titiler retourne déjà une image normalisée entre 0-255 grâce à rescale)
                    if len(img_array.shape) == 3 and img_array.shape[2] == 3:
                        # Image RGB : calculer la moyenne des canaux pour obtenir une valeur normalisée
                        normalized_values = np.mean(img_array, axis=2) / 255.0
                    elif len(img_array.shape) == 2:
                        # Image en niveaux de gris déjà convertie
                        normalized_values = img_array / 255.0
                    else:
                        normalized_values = img_array[:, :, 0] / 255.0
                    
                    # Appliquer le dégradé vert-rouge sur les valeurs normalisées
                    # Créer une nouvelle image RGB avec le dégradé
                    height, width = normalized_values.shape
                    rgb_array = np.zeros((height, width, 3), dtype=np.uint8)
                    
                    # Appliquer dégradé vert (0) -> jaune -> rouge (1)
                    # Vert à jaune (0-0.5): R augmente, G=255, B=0
                    # Jaune à rouge (0.5-1): R=255, G diminue, B=0
                    mask_low = normalized_values < 0.5
                    
                    # Canal R (rouge)
                    rgb_array[:, :, 0] = np.where(mask_low, (normalized_values * 2 * 255).astype(np.uint8), 255)
                    # Canal G (vert)
                    rgb_array[:, :, 1] = np.where(mask_low, 255, ((1 - (normalized_values - 0.5) * 2) * 255).astype(np.uint8))
                    # Canal B (bleu) - toujours 0
                    rgb_array[:, :, 2] = 0
                    
                    # Convertir back en Image
                    tile_img = Image.fromarray(rgb_array, mode='RGB')
                
                # #region agent log
                try:
                    import json
                    debug_log_path = '/app/.cursor/debug.log'
                    with open(debug_log_path, 'a') as f:
                        f.write(json.dumps({
                            'sessionId': 'debug-session',
                            'runId': 'run6',
                            'hypothesisId': 'Q',
                            'location': 'api/views.py:1565',
                            'message': 'Image chargée depuis titiler',
                            'data': {
                                'z': z, 'x': x, 'y': y,
                                'image_mode': tile_img.mode,
                                'image_size': tile_img.size,
                                'gradient_applied': normalize and min_val and max_val
                            },
                            'timestamp': int(__import__('time').time() * 1000)
                        }) + '\n')
                except: pass
                # #endregion
                
                # Calculer le bbox de la tuile XYZ en WGS84
                tile_bounds = mercantile.bounds(x, y, z)
                tile_min_lon, tile_min_lat = tile_bounds.west, tile_bounds.south
                tile_max_lon, tile_max_lat = tile_bounds.east, tile_bounds.north
                
                # Récupérer les parcelles qui intersectent avec la zone de la tuile
                # Note: On récupère toutes les parcelles de la zone, puis on les filtre par coordonnées pixels
                # pour ne garder que celles qui sont dans la tuile XYZ
                from .models import TelepacParcelle
                parcelles = TelepacParcelle.objects.filter(
                    annee=tuile.annee,
                    geometry__intersects=tuile.zone.geometry
                )
                
                # #region agent log
                try:
                    import json
                    debug_log_path = '/app/.cursor/debug.log'
                    with open(debug_log_path, 'a') as f:
                        f.write(json.dumps({
                            'sessionId': 'debug-session',
                            'runId': 'run6',
                            'hypothesisId': 'Q',
                            'location': 'api/views.py:1580',
                            'message': 'Parcelles récupérées',
                            'data': {
                                'z': z, 'x': x, 'y': y,
                                'parcelles_count': parcelles.count(),
                                'tile_bounds': {
                                    'min_lon': tile_min_lon,
                                    'min_lat': tile_min_lat,
                                    'max_lon': tile_max_lon,
                                    'max_lat': tile_max_lat
                                }
                            },
                            'timestamp': int(__import__('time').time() * 1000)
                        }) + '\n')
                except: pass
                # #endregion
                
                if parcelles.exists():
                    from PIL import ImageDraw
                    mask = Image.new('L', (256, 256), 0)
                    draw = ImageDraw.Draw(mask)
                    lon_range = tile_max_lon - tile_min_lon
                    lat_range = tile_max_lat - tile_min_lat
                    
                    polygons_drawn = 0
                    
                    if lon_range > 0 and lat_range > 0:
                        for parcelle in parcelles:
                            try:
                                geojson = json.loads(parcelle.geometry.geojson)
                                coords = None
                                if geojson.get('type') == 'Polygon':
                                    coords = geojson['coordinates'][0]
                                elif geojson.get('type') == 'MultiPolygon' and geojson['coordinates']:
                                    # Pour MultiPolygon, prendre le premier polygone
                                    coords = geojson['coordinates'][0][0]
                                
                                if coords:
                                    pixel_coords = []
                                    sample_coords = []
                                    for coord_pair in coords:
                                        if len(coord_pair) >= 2:
                                            lon, lat = coord_pair[0], coord_pair[1]
                                            px = int(round((lon - tile_min_lon) / lon_range * 256))
                                            py = int(round((tile_max_lat - lat) / lat_range * 256))
                                            px = max(0, min(255, px))
                                            py = max(0, min(255, py))
                                            pixel_coords.append((px, py))
                                            if len(sample_coords) < 3:
                                                sample_coords.append({
                                                    'lon': lon, 'lat': lat,
                                                    'px': px, 'py': py,
                                                    'in_bounds': tile_min_lon <= lon <= tile_max_lon and tile_min_lat <= lat <= tile_max_lat
                                                })
                                    
                                    if len(pixel_coords) >= 3:
                                        draw.polygon(pixel_coords, fill=255)
                                        polygons_drawn += 1
                                        
                                        # #region agent log
                                        if polygons_drawn <= 2:  # Log seulement les 2 premières parcelles
                                            try:
                                                import json
                                                debug_log_path = '/app/.cursor/debug.log'
                                                with open(debug_log_path, 'a') as f:
                                                    f.write(json.dumps({
                                                        'sessionId': 'debug-session',
                                                        'runId': 'run7',
                                                        'hypothesisId': 'B',
                                                        'location': 'api/views.py:1742',
                                                        'message': 'Parcelle convertie en pixels',
                                                        'data': {
                                                            'z': z, 'x': x, 'y': y,
                                                            'parcelle_id': parcelle.id,
                                                            'parcelle_code': parcelle.code_parcelle,
                                                            'sample_coords': sample_coords,
                                                            'pixel_coords_count': len(pixel_coords),
                                                            'lon_range': lon_range,
                                                            'lat_range': lat_range,
                                                            'tile_bounds': {
                                                                'min_lon': tile_min_lon,
                                                                'min_lat': tile_min_lat,
                                                                'max_lon': tile_max_lon,
                                                                'max_lat': tile_max_lat
                                                            }
                                                        },
                                                        'timestamp': int(__import__('time').time() * 1000)
                                                    }) + '\n')
                                            except: pass
                                        # #endregion
                            except Exception as e:
                                # #region agent log
                                try:
                                    import json
                                    debug_log_path = '/app/.cursor/debug.log'
                                    with open(debug_log_path, 'a') as f:
                                        f.write(json.dumps({
                                            'sessionId': 'debug-session',
                                            'runId': 'run6',
                                            'hypothesisId': 'Q',
                                            'location': 'api/views.py:1620',
                                            'message': 'Erreur lors du dessin d\'une parcelle',
                                            'data': {
                                                'z': z, 'x': x, 'y': y,
                                                'error': str(e)
                                            },
                                            'timestamp': int(__import__('time').time() * 1000)
                                        }) + '\n')
                                except: pass
                                # #endregion
                                continue
                        
                        # #region agent log
                        try:
                            import json
                            import numpy as np
                            debug_log_path = '/app/.cursor/debug.log'
                            mask_array = np.array(mask)
                            white_pixels = np.sum(mask_array == 255)
                            with open(debug_log_path, 'a') as f:
                                f.write(json.dumps({
                                    'sessionId': 'debug-session',
                                    'runId': 'run6',
                                    'hypothesisId': 'Q',
                                    'location': 'api/views.py:1635',
                                    'message': 'Masque créé',
                                    'data': {
                                        'z': z, 'x': x, 'y': y,
                                        'polygons_drawn': polygons_drawn,
                                        'white_pixels_count': int(white_pixels),
                                        'mask_has_content': white_pixels > 0
                                    },
                                    'timestamp': int(__import__('time').time() * 1000)
                                }) + '\n')
                        except: pass
                        # #endregion
                        
                        # Vérifier que le masque contient des pixels visibles avant de l'appliquer
                        import numpy as np
                        mask_array_check = np.array(mask)
                        white_pixels_count = np.sum(mask_array_check == 255)
                        
                        # #region agent log
                        try:
                            import json
                            debug_log_path = '/app/.cursor/debug.log'
                            with open(debug_log_path, 'a') as f:
                                f.write(json.dumps({
                                    'sessionId': 'debug-session',
                                    'runId': 'run7',
                                    'hypothesisId': 'C',
                                    'location': 'api/views.py:1795',
                                    'message': 'Vérification du masque avant application',
                                    'data': {
                                        'z': z, 'x': x, 'y': y,
                                        'white_pixels_count': int(white_pixels_count),
                                        'mask_total_pixels': mask_array_check.size,
                                        'mask_shape': list(mask_array_check.shape),
                                        'will_apply_mask': white_pixels_count > 0
                                    },
                                    'timestamp': int(__import__('time').time() * 1000)
                                }) + '\n')
                        except: pass
                        # #endregion
                        
                        if white_pixels_count == 0:
                            # Pas de parcelles dans cette tuile, retourner une tuile transparente
                            tile_img = Image.new('RGBA', (256, 256), (0, 0, 0, 0))
                        else:
                            # Appliquer le masque à l'image et normaliser uniquement à l'intérieur des parcelles
                            if tile_img.mode != 'RGBA':
                                tile_img = tile_img.convert('RGBA')
                            
                            mask_arr = np.array(mask, dtype=np.float32) / 255.0
                            
                            # Si normalisation activée, appliquer le dégradé uniquement à l'intérieur des parcelles
                            if normalize and min_val and max_val:
                                # Extraire les canaux RGB
                                rgb_channels = tile_img.split()[:3]
                                rgb_arrays = [np.array(channel, dtype=np.float32) for channel in rgb_channels]
                                rgb_array = np.stack(rgb_arrays, axis=2)  # (H, W, 3)
                                
                                # Calculer les valeurs normalisées (moyenne des canaux)
                                if rgb_array.shape[2] == 3:
                                    normalized_values = np.mean(rgb_array, axis=2) / 255.0
                                else:
                                    normalized_values = rgb_array[:, :, 0] / 255.0
                                
                                # Créer une nouvelle image RGB avec le dégradé
                                height, width = normalized_values.shape
                                gradient_rgb = np.zeros((height, width, 3), dtype=np.uint8)
                                
                                # Appliquer dégradé vert (0) -> jaune -> rouge (1) uniquement où mask_arr > 0
                                mask_low = normalized_values < 0.5
                                
                                # Canal R (rouge)
                                gradient_rgb[:, :, 0] = np.where(mask_low, (normalized_values * 2 * 255).astype(np.uint8), 255)
                                # Canal G (vert)
                                gradient_rgb[:, :, 1] = np.where(mask_low, 255, ((1 - (normalized_values - 0.5) * 2) * 255).astype(np.uint8))
                                # Canal B (bleu) - toujours 0
                                gradient_rgb[:, :, 2] = 0
                                
                                # Appliquer le masque : garder le dégradé uniquement à l'intérieur des parcelles
                                # À l'extérieur des parcelles, garder l'image originale ou rendre transparent
                                mask_3d = np.expand_dims(mask_arr, axis=2)  # (H, W) -> (H, W, 1)
                                rgb_final = np.where(mask_3d > 0, gradient_rgb, rgb_array.astype(np.uint8))
                                
                                # Convertir en Image
                                tile_img_rgb = Image.fromarray(rgb_final, mode='RGB')
                                tile_img = tile_img_rgb.convert('RGBA')
                                
                                # Appliquer le masque sur l'alpha
                                alpha_before = np.array(tile_img.split()[3], dtype=np.float32)
                                alpha_visible_before = np.sum(alpha_before > 0)
                                
                                alpha = (alpha_before * mask_arr).astype(np.uint8)
                                alpha_visible_after = np.sum(alpha > 0)
                                
                                # #region agent log
                                try:
                                    import json
                                    debug_log_path = '/app/.cursor/debug.log'
                                    with open(debug_log_path, 'a') as f:
                                        f.write(json.dumps({
                                            'sessionId': 'debug-session',
                                            'runId': 'run7',
                                            'hypothesisId': 'D',
                                            'location': 'api/views.py:1844',
                                            'message': 'Application du masque avec normalisation',
                                            'data': {
                                                'z': z, 'x': x, 'y': y,
                                                'alpha_visible_before': int(alpha_visible_before),
                                                'alpha_visible_after': int(alpha_visible_after),
                                                'mask_white_pixels': int(np.sum(mask_arr > 0)),
                                                'tile_img_mode': tile_img.mode
                                            },
                                            'timestamp': int(__import__('time').time() * 1000)
                                        }) + '\n')
                                except: pass
                                # #endregion
                                
                                rgb = tile_img.split()[:3]
                                tile_img = Image.merge('RGBA', rgb + (Image.fromarray(alpha, mode='L'),))
                            else:
                                # Pas de normalisation, appliquer juste le masque
                                alpha_before = np.array(tile_img.split()[3], dtype=np.float32)
                                alpha_visible_before = np.sum(alpha_before > 0)
                                
                                alpha = (alpha_before * mask_arr).astype(np.uint8)
                                alpha_visible_after = np.sum(alpha > 0)
                                
                                # #region agent log
                                try:
                                    import json
                                    debug_log_path = '/app/.cursor/debug.log'
                                    with open(debug_log_path, 'a') as f:
                                        f.write(json.dumps({
                                            'sessionId': 'debug-session',
                                            'runId': 'run7',
                                            'hypothesisId': 'D',
                                            'location': 'api/views.py:1850',
                                            'message': 'Application du masque sans normalisation',
                                            'data': {
                                                'z': z, 'x': x, 'y': y,
                                                'alpha_visible_before': int(alpha_visible_before),
                                                'alpha_visible_after': int(alpha_visible_after),
                                                'mask_white_pixels': int(np.sum(mask_arr > 0)),
                                                'tile_img_mode': tile_img.mode
                                            },
                                            'timestamp': int(__import__('time').time() * 1000)
                                        }) + '\n')
                                except: pass
                                # #endregion
                                
                                rgb = tile_img.split()[:3]
                                tile_img = Image.merge('RGBA', rgb + (Image.fromarray(alpha, mode='L'),))
                        
                        # #region agent log
                        try:
                            import json
                            import numpy as np
                            debug_log_path = '/app/.cursor/debug.log'
                            final_alpha = np.array(tile_img.split()[3])
                            visible_pixels = np.sum(final_alpha > 0)
                            with open(debug_log_path, 'a') as f:
                                f.write(json.dumps({
                                    'sessionId': 'debug-session',
                                    'runId': 'run7',
                                    'hypothesisId': 'E',
                                    'location': 'api/views.py:1996',
                                    'message': 'Image finale avant retour',
                                    'data': {
                                        'z': z, 'x': x, 'y': y,
                                        'visible_pixels_count': int(visible_pixels),
                                        'final_image_mode': tile_img.mode
                                    },
                                    'timestamp': int(__import__('time').time() * 1000)
                                }) + '\n')
                        except: pass
                        # #endregion
                
                # Convertir l'image masquée en PNG
                # #region agent log
                try:
                    import json
                    import numpy as np
                    debug_log_path = '/app/.cursor/debug.log'
                    final_alpha_check = np.array(tile_img.split()[3])
                    final_visible = np.sum(final_alpha_check > 0)
                    with open(debug_log_path, 'a') as f:
                        f.write(json.dumps({
                            'sessionId': 'debug-session',
                            'runId': 'run7',
                            'hypothesisId': 'E',
                            'location': 'api/views.py:2016',
                            'message': 'Image finale avant encodage PNG',
                            'data': {
                                'z': z, 'x': x, 'y': y,
                                'final_visible_pixels': int(final_visible),
                                'tile_img_mode': tile_img.mode,
                                'tile_img_size': list(tile_img.size)
                            },
                            'timestamp': int(__import__('time').time() * 1000)
                        }) + '\n')
                except: pass
                # #endregion
                
                output = io.BytesIO()
                tile_img.save(output, format='PNG')
                output.seek(0)
                http_response = HttpResponse(output.read(), content_type='image/png')
            except Exception as e:
                # En cas d'erreur lors du masquage, retourner l'image originale
                import traceback
                traceback.print_exc()
                # #region agent log
                try:
                    import json
                    debug_log_path = '/app/.cursor/debug.log'
                    with open(debug_log_path, 'a') as f:
                        f.write(json.dumps({
                            'sessionId': 'debug-session',
                            'runId': 'run6',
                            'hypothesisId': 'Q',
                            'location': 'api/views.py:1675',
                            'message': 'Erreur lors du masquage, retour image originale',
                            'data': {
                                'z': z, 'x': x, 'y': y,
                                'error': str(e),
                                'traceback': traceback.format_exc()
                            },
                            'timestamp': int(__import__('time').time() * 1000)
                        }) + '\n')
                except: pass
                # #endregion
                http_response = HttpResponse(
                    response.content,
                    content_type=response.headers.get('Content-Type', 'image/png')
                )
        else:
            # Appliquer le dégradé vert-rouge si normalisation activée (sans masquage)
            # Note: Sans masquage, on applique le dégradé sur toute l'image
            if normalize and min_val and max_val:
                try:
                    from PIL import Image
                    import io
                    import numpy as np
                    
                    # Charger l'image retournée par titiler
                    tile_img = Image.open(io.BytesIO(response.content))
                    
                    # Titiler retourne une image normalisée (grâce à rescale), mais elle peut être en niveaux de gris (L)
                    # Convertir en RGB si nécessaire
                    if tile_img.mode == 'L':
                        # Image en niveaux de gris, convertir en RGB
                        tile_img = tile_img.convert('RGB')
                    elif tile_img.mode not in ['RGB', 'RGBA']:
                        tile_img = tile_img.convert('RGB')
                    
                    # Convertir en numpy array
                    img_array = np.array(tile_img, dtype=np.float32)
                    
                    # Si l'image est en RGB, prendre la moyenne des canaux pour obtenir une valeur normalisée
                    # (titiler retourne déjà une image normalisée entre 0-255 grâce à rescale)
                    if len(img_array.shape) == 3 and img_array.shape[2] == 3:
                        # Image RGB : calculer la moyenne des canaux pour obtenir une valeur normalisée
                        normalized_values = np.mean(img_array, axis=2) / 255.0
                    elif len(img_array.shape) == 2:
                        # Image en niveaux de gris déjà convertie
                        normalized_values = img_array / 255.0
                    else:
                        normalized_values = img_array[:, :, 0] / 255.0
                    
                    # Appliquer le dégradé vert-rouge sur les valeurs normalisées
                    # Créer une nouvelle image RGB avec le dégradé
                    height, width = normalized_values.shape
                    rgb_array = np.zeros((height, width, 3), dtype=np.uint8)
                    
                    # Appliquer dégradé vert (0) -> jaune -> rouge (1)
                    # Vert à jaune (0-0.5): R augmente, G=255, B=0
                    # Jaune à rouge (0.5-1): R=255, G diminue, B=0
                    mask_low = normalized_values < 0.5
                    
                    # Canal R (rouge)
                    rgb_array[:, :, 0] = np.where(mask_low, (normalized_values * 2 * 255).astype(np.uint8), 255)
                    # Canal G (vert)
                    rgb_array[:, :, 1] = np.where(mask_low, 255, ((1 - (normalized_values - 0.5) * 2) * 255).astype(np.uint8))
                    # Canal B (bleu) - toujours 0
                    rgb_array[:, :, 2] = 0
                    
                    # Convertir back en Image
                    tile_img = Image.fromarray(rgb_array, mode='RGB')
                    
                    # Convertir en PNG
                    output = io.BytesIO()
                    tile_img.save(output, format='PNG')
                    output.seek(0)
                    http_response = HttpResponse(output.read(), content_type='image/png')
                except Exception as e:
                    # En cas d'erreur, retourner l'image originale
                    import traceback
                    traceback.print_exc()
                    http_response = HttpResponse(
                        response.content,
                        content_type=response.headers.get('Content-Type', 'image/png')
                    )
            else:
                # Pas de normalisation, retourner l'image originale
                http_response = HttpResponse(
                    response.content,
                    content_type=response.headers.get('Content-Type', 'image/png')
                )
        
        http_response['Cache-Control'] = 'public, max-age=3600'
        return http_response
    except requests.RequestException as e:
        import traceback
        traceback.print_exc()
        raise Http404(f"Erreur lors de la récupération de la tuile depuis titiler: {str(e)}")


@api_view(['GET'])
@cache_control(max_age=3600, public=True)
def tuile_zone_tile_view_old(request, tuile_id, z, x, y):
    """
    Ancienne implémentation (désactivée) - Utilise rasterio directement.
    Conservée pour référence.
    """
    import io
    import numpy as np
    from PIL import Image
    import rasterio
    from rasterio.windows import from_bounds
    from rasterio.warp import transform_bounds
    import mercantile
    
    try:
        tuile = TuileZone.objects.select_related('zone').get(pk=tuile_id)
    except TuileZone.DoesNotExist:
        raise Http404("Tuile non trouvée")
    
    if not tuile.fichier:
        raise Http404("Fichier de tuile non disponible")
    
    try:
        # Récupérer les paramètres
        normalize = request.query_params.get('normalize', 'false').lower() == 'true'
        min_val = request.query_params.get('min')
        max_val = request.query_params.get('max')
        mask_parcelles = request.query_params.get('mask_parcelles', 'false').lower() == 'true'
        
        # Calculer le bbox de la tuile XYZ en WGS84
        tile_bounds = mercantile.bounds(x, y, z)
        tile_min_lon, tile_min_lat = tile_bounds.west, tile_bounds.south
        tile_max_lon, tile_max_lat = tile_bounds.east, tile_bounds.north
        
        # Ouvrir le TIFF avec rasterio
        img_path = tuile.fichier.path
        file_ext = img_path.lower().split('.')[-1]
        
        if file_ext not in ['tif', 'tiff']:
            # Pour les PNG, retourner une tuile transparente
            tile_img = Image.new('RGBA', (256, 256), (0, 0, 0, 0))
        else:
            with rasterio.open(img_path) as src:
                src_crs = src.crs or 'EPSG:4326'
                
                # Vérifier que la tuile XYZ intersecte avec le raster
                src_bounds = src.bounds
                if (tile_max_lon < src_bounds.left or tile_min_lon > src_bounds.right or 
                    tile_max_lat < src_bounds.bottom or tile_min_lat > src_bounds.top):
                    # Pas d'intersection
                    tile_img = Image.new('RGBA', (256, 256), (0, 0, 0, 0))
                else:
                    try:
                        from rasterio.warp import reproject, Resampling, calculate_default_transform
                        from rasterio.transform import from_bounds
                        
                        # Créer un transform pour la tuile de sortie (256x256) en WGS84
                        dst_transform = from_bounds(
                            tile_min_lon, tile_min_lat, tile_max_lon, tile_max_lat,
                            256, 256
                        )
                        
                        # Lire les données du raster source
                        # On lit toute la zone qui pourrait contenir la tuile
                        src_data = src.read(1)
                        
                        # Créer un array de destination
                        dst_data = np.zeros((256, 256), dtype=src_data.dtype)
                        
                        # Reprojeter directement vers la tuile XYZ
                        reproject(
                            source=src_data,
                            destination=dst_data,
                            src_transform=src.transform,
                            src_crs=src_crs,
                            dst_transform=dst_transform,
                            dst_crs='EPSG:4326',
                            resampling=Resampling.bilinear
                        )
                        
                        # Normaliser les données si nécessaire
                        if dst_data.dtype != np.uint8:
                            img_min, img_max = np.nanmin(dst_data), np.nanmax(dst_data)
                            if img_max > img_min:
                                dst_data = ((dst_data - img_min) / (img_max - img_min) * 255).astype(np.uint8)
                            else:
                                dst_data = np.zeros_like(dst_data, dtype=np.uint8)
                        
                        tile_img = Image.fromarray(dst_data, mode='L')
                    except Exception as e:
                        # En cas d'erreur, retourner une tuile transparente
                        import traceback
                        traceback.print_exc()
                        tile_img = Image.new('RGBA', (256, 256), (0, 0, 0, 0))
        
        # Convertir en RGB pour la normalisation
        if tile_img.mode == 'L':
            tile_img = tile_img.convert('RGB')
        
        # Créer le masque des parcelles si demandé
        mask_image = None
        if mask_parcelles:
            from PIL import ImageDraw
            import json
            
            parcelles = TelepacParcelle.objects.filter(
                annee=tuile.annee,
                geometry__intersects=tuile.zone.geometry
            )
            
            if parcelles.exists():
                mask = Image.new('L', (256, 256), 0)
                draw = ImageDraw.Draw(mask)
                lon_range = tile_max_lon - tile_min_lon
                lat_range = tile_max_lat - tile_min_lat
                
                if lon_range > 0 and lat_range > 0:
                    for parcelle in parcelles:
                        try:
                            geojson = json.loads(parcelle.geometry.geojson)
                            coords = None
                            if geojson.get('type') == 'Polygon':
                                coords = geojson['coordinates'][0]
                            elif geojson.get('type') == 'MultiPolygon' and geojson['coordinates']:
                                coords = geojson['coordinates'][0][0]
                            
                            if coords:
                                pixel_coords = []
                                for coord_pair in coords:
                                    if len(coord_pair) >= 2:
                                        lon, lat = coord_pair[0], coord_pair[1]
                                        px = int(round((lon - tile_min_lon) / lon_range * 256))
                                        py = int(round((tile_max_lat - lat) / lat_range * 256))
                                        px = max(0, min(255, px))
                                        py = max(0, min(255, py))
                                        pixel_coords.append((px, py))
                                
                                if len(pixel_coords) >= 3:
                                    draw.polygon(pixel_coords, fill=255)
                        except Exception:
                            continue
                    
                    if np.sum(np.array(mask) == 255) > 0:
                        mask_image = mask
        
        # Appliquer la normalisation
        if normalize and min_val and max_val:
            try:
                min_n, max_n = float(min_val), float(max_val)
                if max_n > min_n:
                    img_array = np.array(tile_img, dtype=np.float32)
                    for c in range(3):
                        channel = img_array[:, :, c]
                        normalized = np.clip((channel - min_n) / (max_n - min_n), 0, 1)
                        mask_low = normalized < 0.5
                        if c == 0:  # R
                            img_array[:, :, 0] = np.where(mask_low, normalized * 2 * 255, 255)
                        elif c == 1:  # G
                            img_array[:, :, 1] = np.where(mask_low, 255, (1 - (normalized - 0.5) * 2) * 255)
                        elif c == 2:  # B
                            img_array[:, :, 2] = 0
                    tile_img = Image.fromarray(np.clip(img_array, 0, 255).astype(np.uint8))
            except (ValueError, TypeError):
                pass
        
        # Appliquer le masque
        if mask_image:
            if tile_img.mode != 'RGBA':
                tile_img = tile_img.convert('RGBA')
            alpha = np.array(tile_img.split()[3], dtype=np.float32)
            mask_arr = np.array(mask_image, dtype=np.float32) / 255.0
            alpha = (alpha * mask_arr).astype(np.uint8)
            rgb = tile_img.split()[:3]
            tile_img = Image.merge('RGBA', rgb + (Image.fromarray(alpha, mode='L'),))
        
        # Retourner l'image PNG
        output = io.BytesIO()
        tile_img.save(output, format='PNG')
        output.seek(0)
        
        response = HttpResponse(output.read(), content_type='image/png')
        response['Cache-Control'] = 'public, max-age=3600'
        return response
        
    except Exception as e:
        import traceback
        traceback.print_exc()
        raise Http404(f"Erreur lors de la génération de la tuile: {str(e)}")


@api_view(['GET'])
def tuiles_zone_stats_view(request):
    """
    Endpoint pour récupérer les statistiques (min/max/moyenne) des tuiles de zone filtrées
    Utile pour l'histogramme et la normalisation
    """
    zone_id = request.query_params.get('zone_id')
    nom_bande = request.query_params.get('nom_bande')
    date_exacte = request.query_params.get('date')
    
    if not zone_id or not nom_bande:
        return Response(
            {'error': 'zone_id et nom_bande sont requis'}, 
            status=status.HTTP_400_BAD_REQUEST
        )
    
    queryset = TuileZone.objects.only('id', 'nom_bande', 'date_debut', 'date_fin', 'metadata', 'fichier')
    queryset = queryset.filter(zone_id=zone_id, nom_bande=nom_bande)
    
    # Filtrer par date si fournie
    if date_exacte:
        from datetime import datetime
        try:
            date_obj = datetime.strptime(date_exacte, '%Y-%m-%d').date()
            queryset = queryset.filter(date_debut=date_obj)
        except ValueError:
            return Response(
                {'error': 'Format de date invalide. Utilisez YYYY-MM-DD'}, 
                status=status.HTTP_400_BAD_REQUEST
            )
    
    # Calculer les statistiques pour toutes les tuiles
    all_pixels = []
    result_stats = []
    
    for tuile in queryset:
        if not tuile.fichier:
            continue
            
        try:
            import os
            from django.conf import settings
            from PIL import Image
            import numpy as np
            import rasterio
            
            img_path = tuile.fichier.path
            file_ext = img_path.lower().split('.')[-1]
            
            if file_ext in ['tif', 'tiff']:
                # Utiliser titiler pour obtenir les statistiques au lieu d'ouvrir le fichier directement
                # Le fichier peut ne pas exister dans le conteneur Django
                import requests
                import urllib.parse
                
                # Construire l'URL du fichier pour titiler
                relative_path = img_path[len(str(settings.MEDIA_ROOT)):].lstrip('/')
                file_url = f"file:///app/media/{relative_path}"
                titiler_base_url = os.getenv('TITILER_URL', 'http://titiler:8080')
                
                # Utiliser l'endpoint statistics de titiler
                metadata = tuile.metadata or {}
                bande_index = metadata.get('bande_index')
                params = {'url': file_url}
                if bande_index is not None:
                    params['bidx'] = [bande_index + 1]  # Convertir en 1-based
                
                query_string = urllib.parse.urlencode(params, doseq=True)
                stats_url = f"{titiler_base_url}/cog/statistics?{query_string}"
                
                try:
                    # #region agent log
                    debug_log_path = '/app/.cursor/debug.log'
                    try:
                        import json
                        with open(debug_log_path, 'a') as f:
                            f.write(json.dumps({
                                'sessionId': 'debug-session',
                                'runId': 'run2',
                                'hypothesisId': 'F',
                                'location': 'api/views.py:1723',
                                'message': 'Appel titiler statistics',
                                'data': {'stats_url': stats_url, 'tuile_id': tuile.id, 'bande_index': bande_index},
                                'timestamp': int(__import__('time').time() * 1000)
                            }) + '\n')
                    except: pass
                    # #endregion
                    
                    stats_response = requests.get(stats_url, timeout=10)
                    
                    # #region agent log
                    try:
                        with open(debug_log_path, 'a') as f:
                            f.write(json.dumps({
                                'sessionId': 'debug-session',
                                'runId': 'run2',
                                'hypothesisId': 'F',
                                'location': 'api/views.py:1725',
                                'message': 'Réponse titiler statistics',
                                'data': {'status_code': stats_response.status_code, 'response_text': stats_response.text[:200] if stats_response.status_code != 200 else 'OK'},
                                'timestamp': int(__import__('time').time() * 1000)
                            }) + '\n')
                    except: pass
                    # #endregion
                    
                    if stats_response.status_code == 200:
                        stats_data = stats_response.json()
                        
                        # #region agent log
                        try:
                            with open(debug_log_path, 'a') as f:
                                f.write(json.dumps({
                                    'sessionId': 'debug-session',
                                    'runId': 'run2',
                                    'hypothesisId': 'F',
                                    'location': 'api/views.py:1727',
                                    'message': 'Stats data parsée',
                                    'data': {'stats_data': stats_data, 'has_b1': 'b1' in stats_data if stats_data else False},
                                    'timestamp': int(__import__('time').time() * 1000)
                                }) + '\n')
                        except: pass
                        # #endregion
                        
                        # Titiler retourne les stats par bande avec la clé correspondant au bidx (b1, b2, b3, etc.)
                        # Si bidx=3, les stats sont dans 'b3', pas 'b1'
                        band_key = f'b{bande_index + 1}' if bande_index is not None else 'b1'
                        if stats_data and band_key in stats_data:
                            band_stats = stats_data[band_key]
                            
                            # Utiliser directement les valeurs de titiler (déjà en float 0-1)
                            # Les convertir en 0-255 pour la normalisation côté frontend
                            min_val_raw = band_stats.get('min', 0.0)
                            max_val_raw = band_stats.get('max', 1.0)
                            mean_val_raw = band_stats.get('mean', 0.5)
                            percentile_2_raw = band_stats.get('percentile_2', min_val_raw)
                            percentile_98_raw = band_stats.get('percentile_98', max_val_raw)
                            
                            # Convertir en 0-255 pour la compatibilité avec le reste du code
                            # Mais garder aussi les valeurs brutes pour le rescale de titiler
                            min_val = int(min_val_raw * 255)
                            max_val = int(max_val_raw * 255)
                            mean_val = int(mean_val_raw * 255)
                            percentile_2 = int(percentile_2_raw * 255)
                            percentile_98 = int(percentile_98_raw * 255)
                            
                            # Stocker les valeurs brutes dans les métadonnées pour utilisation dans tuile_zone_tile_view
                            if not metadata:
                                metadata = {}
                            # Stocker aussi min/max pour utiliser la plage complète au lieu des percentiles
                            metadata['min_raw'] = min_val_raw
                            metadata['max_raw'] = max_val_raw
                            metadata['percentile_2_raw'] = percentile_2_raw
                            metadata['percentile_98_raw'] = percentile_98_raw
                            tuile.metadata = metadata
                            tuile.save(update_fields=['metadata'])
                            
                            # Utiliser les percentiles pour les stats globales
                            # Créer un échantillon représentatif basé sur les stats réelles
                            pixel_count = int(band_stats.get('count', 10000))
                            
                            # Ajouter les valeurs min, max, percentile_2, percentile_98, et mean pour les stats globales
                            sample_pixels = [min_val, max_val, percentile_2, percentile_98, mean_val]
                            # Ajouter quelques valeurs intermédiaires pour une meilleure distribution
                            for i in range(1, 10):
                                val = min_val + (max_val - min_val) * i / 10
                                sample_pixels.append(int(val))
                            
                            # Utiliser les percentiles directement pour les stats globales
                            # Ajouter les valeurs clés pour le calcul des percentiles globaux
                            all_pixels.extend(sample_pixels * max(1, pixel_count // len(sample_pixels)))
                            
                            result_stats.append({
                                'tuile_id': tuile.id,
                                'date_debut': tuile.date_debut.isoformat() if tuile.date_debut else None,
                                'min': min_val,
                                'max': max_val,
                                'mean': mean_val,
                                'pixel_count': pixel_count,
                                'percentile_2': percentile_2,
                                'percentile_98': percentile_98
                            })
                            continue
                except Exception as e:
                    # #region agent log
                    try:
                        import json
                        import traceback
                        debug_log_path = '/app/.cursor/debug.log'
                        with open(debug_log_path, 'a') as f:
                            f.write(json.dumps({
                                'sessionId': 'debug-session',
                                'runId': 'run2',
                                'hypothesisId': 'F',
                                'location': 'api/views.py:1744',
                                'message': 'Exception dans stats titiler',
                                'data': {'error': str(e), 'traceback': traceback.format_exc()[:500]},
                                'timestamp': int(__import__('time').time() * 1000)
                            }) + '\n')
                    except: pass
                    # #endregion
                    # Si titiler échoue, continuer sans cette tuile
                    continue
                
                # Fallback: essayer d'ouvrir le fichier directement si disponible
                if not os.path.exists(img_path):
                    continue
                
                with rasterio.open(img_path) as src:
                    # Utiliser la bonne bande si spécifiée dans les métadonnées
                    if bande_index is not None and src.count > 1:
                        # Lire la bande spécifique (rasterio utilise 1-based indexing)
                        img_data = src.read(bande_index + 1)
                    else:
                        img_data = src.read(1)
                    # Normaliser si nécessaire
                    if img_data.dtype != np.uint8:
                        img_min = np.nanmin(img_data)
                        img_max = np.nanmax(img_data)
                        if img_max > img_min:
                            img_data = ((img_data - img_min) / (img_max - img_min) * 255).astype(np.uint8)
                        else:
                            img_data = np.zeros_like(img_data, dtype=np.uint8)
                    tuile_pixels = img_data.flatten()
            else:
                # PNG ou autre format
                img = Image.open(img_path)
                img_array = np.array(img)
                
                # Si l'image a un canal alpha, ignorer les pixels transparents
                if len(img_array.shape) == 3:
                    if img_array.shape[2] == 4:
                        alpha = img_array[:, :, 3]
                        valid_mask = alpha > 0
                        if np.any(valid_mask):
                            rgb_data = img_array[:, :, :3][valid_mask]
                            tuile_pixels = np.mean(rgb_data, axis=1).astype(np.uint8)
                        else:
                            continue
                    else:
                        tuile_pixels = np.mean(img_array, axis=2).astype(np.uint8).flatten()
                elif len(img_array.shape) == 2:
                    tuile_pixels = img_array.astype(np.uint8).flatten()
                else:
                    continue
            
            if tuile_pixels.size > 0:
                all_pixels.extend(tuile_pixels.tolist())
                result_stats.append({
                    'tuile_id': tuile.id,
                    'date_debut': tuile.date_debut.isoformat() if tuile.date_debut else None,
                    'min': int(np.min(tuile_pixels)),
                    'max': int(np.max(tuile_pixels)),
                    'mean': float(np.mean(tuile_pixels)),
                    'pixel_count': int(tuile_pixels.size)
                })
        except Exception as e:
            # Ignorer les erreurs pour cette tuile
            continue
    
    # Calculer les stats globales
    if all_pixels:
        sorted_pixels = sorted(all_pixels)
        percentile_2 = sorted_pixels[int(len(sorted_pixels) * 0.02)] if len(sorted_pixels) > 0 else 0
        percentile_98 = sorted_pixels[int(len(sorted_pixels) * 0.98)] if len(sorted_pixels) > 0 else 255
        
        # Si on a des percentiles directement depuis titiler, les utiliser
        # Sinon calculer depuis les pixels
        if result_stats and 'percentile_2' in result_stats[0] and 'percentile_98' in result_stats[0]:
            # Utiliser les percentiles de la première tuile (ou moyenner si plusieurs)
            percentile_2 = result_stats[0]['percentile_2']
            percentile_98 = result_stats[0]['percentile_98']
        
        return Response({
            'global': {
                'min': min(all_pixels),
                'max': max(all_pixels),
                'mean': sum(all_pixels) / len(all_pixels),
                'percentile_2': percentile_2,
                'percentile_98': percentile_98,
                'total_pixels': len(all_pixels)
            },
            'by_tuile': result_stats,
            'count': len(result_stats)
        })
    else:
        return Response({
            'global': None,
            'by_tuile': [],
            'count': 0
        })


@api_view(['GET'])
def tuiles_zone_minimal_list_view(request):
    """
    Endpoint optimisé pour retourner seulement les IDs et bbox des tuiles de zone filtrées
    Sans pagination pour éviter les appels multiples
    """
    zone_id = request.query_params.get('zone_id')
    nom_bande = request.query_params.get('nom_bande')
    date_debut = request.query_params.get('date_debut')
    date_fin = request.query_params.get('date_fin')
    date_exacte = request.query_params.get('date')  # Date exacte au format YYYY-MM-DD
    annee = request.query_params.get('annee')
    
    if not zone_id or not nom_bande:
        return Response(
            {'error': 'zone_id et nom_bande sont requis'}, 
            status=status.HTTP_400_BAD_REQUEST
        )
    
    queryset = TuileZone.objects.only('id', 'nom_bande', 'date_debut', 'date_fin', 'metadata', 'zone_id', 'annee', 'resolution')
    queryset = queryset.filter(zone_id=zone_id, nom_bande=nom_bande)
    
    if annee:
        try:
            annee_int = int(annee)
            queryset = queryset.filter(annee=annee_int)
        except ValueError:
            return Response(
                {'error': 'Format d\'année invalide'}, 
                status=status.HTTP_400_BAD_REQUEST
            )
    
    # Si date_exacte est fournie, filtrer par date exacte (jour)
    if date_exacte:
        from datetime import datetime
        try:
            date_obj = datetime.strptime(date_exacte, '%Y-%m-%d').date()
            queryset = queryset.filter(date_debut=date_obj)
        except ValueError:
            return Response(
                {'error': 'Format de date invalide. Utilisez YYYY-MM-DD'}, 
                status=status.HTTP_400_BAD_REQUEST
            )
    else:
        # Sinon, utiliser les filtres de plage
        if date_debut:
            queryset = queryset.filter(date_debut__gte=date_debut)
        if date_fin:
            queryset = queryset.filter(date_fin__lte=date_fin)
    
    # Retourner seulement les données nécessaires
    result = []
    for tuile in queryset:
        metadata = tuile.metadata or {}
        bbox = metadata.get('bbox')
        if bbox and isinstance(bbox, list) and len(bbox) == 4:
            result.append({
                'id': tuile.id,
                'nom_bande': tuile.nom_bande,
                'date_debut': tuile.date_debut.isoformat() if tuile.date_debut else None,
                'date_fin': tuile.date_fin.isoformat() if tuile.date_fin else None,
                'annee': tuile.annee,
                'resolution': tuile.resolution,
                'metadata': {
                    'bbox': bbox
                }
            })
    
    return Response({
        'results': result,
        'count': len(result)
    })


class TuileZoneViewSet(viewsets.ReadOnlyModelViewSet):
    """ViewSet pour les tuiles complètes de zone"""
    queryset = TuileZone.objects.all()
    serializer_class = TuileZoneSerializer
    pagination_class = StandardResultsSetPagination

    def get_serializer_class(self):
        """Utiliser un serializer minimal si le paramètre 'minimal' est présent"""
        if self.request.query_params.get('minimal') == 'true':
            return TuileZoneMinimalSerializer
        return TuileZoneSerializer

    def get_queryset(self):
        """Optimiser avec select_related et filtres"""
        queryset = TuileZone.objects.select_related('zone').all()
        
        zone_id = self.request.query_params.get('zone_id')
        nom_bande = self.request.query_params.get('nom_bande')
        annee = self.request.query_params.get('annee')
        date_debut = self.request.query_params.get('date_debut')
        date_fin = self.request.query_params.get('date_fin')
        
        if zone_id:
            queryset = queryset.filter(zone_id=zone_id)
        if nom_bande:
            queryset = queryset.filter(nom_bande=nom_bande)
        if annee:
            queryset = queryset.filter(annee=annee)
        if date_debut:
            queryset = queryset.filter(date_debut__gte=date_debut)
        if date_fin:
            queryset = queryset.filter(date_fin__lte=date_fin)
        
        return queryset
    
    def list(self, request, *args, **kwargs):
        """Désactiver la pagination si minimal=true pour éviter les appels multiples"""
        if request.query_params.get('minimal') == 'true':
            self.pagination_class = None
        return super().list(request, *args, **kwargs)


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
    
    @action(detail=False, methods=['post'])
    def purge(self, request):
        """Vide la file d'attente Celery"""
        try:
            # Méthode 1: Utiliser control.purge()
            purged = celery_app.control.purge()
            
            # Le résultat peut être un dict avec les queues ou un nombre
            total_purged = 0
            if isinstance(purged, list):
                # Si c'est une liste de dicts (une par queue)
                for queue_result in purged:
                    if isinstance(queue_result, dict):
                        total_purged += queue_result.get('purged', 0)
                    elif isinstance(queue_result, (int, float)):
                        total_purged += queue_result
            elif isinstance(purged, dict):
                # Si c'est un dict direct
                total_purged = purged.get('purged', 0)
            elif isinstance(purged, (int, float)):
                total_purged = purged
            
            return Response({
                'message': f'File d\'attente vidée avec succès',
                'tasks_purged': total_purged,
                'details': purged
            }, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {'error': f'Erreur lors du vidage de la file d\'attente: {str(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False, methods=['post'])
    def revoke_all(self, request):
        """Arrête toutes les tâches Celery en cours d'exécution et purge la file d'attente"""
        try:
            # Inspecter les workers pour obtenir les tâches actives
            inspect = celery_app.control.inspect()
            active_tasks = inspect.active()
            
            # Récupérer tous les IDs de tâches actives
            task_ids = []
            if active_tasks:
                for worker_name, tasks in active_tasks.items():
                    for task in tasks:
                        task_id = task.get('id')
                        if task_id:
                            task_ids.append(task_id)
            
            # Révoquer toutes les tâches avec terminate=True pour forcer l'arrêt
            revoked_count = 0
            for task_id in task_ids:
                try:
                    # Révoquer avec terminate=True et signal=SIGKILL pour forcer l'arrêt
                    celery_app.control.revoke(task_id, terminate=True, signal='SIGKILL')
                    revoked_count += 1
                except Exception as e:
                    # Continuer même si une tâche échoue
                    print(f"Erreur lors de la révocation de la tâche {task_id}: {str(e)}")
            
            # Purger la file d'attente pour empêcher le redelivery
            total_purged = 0
            try:
                # Méthode 1: Utiliser control.purge()
                purged = celery_app.control.purge()
                if isinstance(purged, list):
                    for queue_result in purged:
                        if isinstance(queue_result, dict):
                            total_purged += queue_result.get('purged', 0)
                        elif isinstance(queue_result, (int, float)):
                            total_purged += queue_result
                elif isinstance(purged, dict):
                    total_purged = purged.get('purged', 0)
                elif isinstance(purged, (int, float)):
                    total_purged = purged
            except Exception as e:
                print(f"Erreur lors du purge via control.purge(): {str(e)}")
            
            # Méthode 2: Vider directement Redis si disponible
            try:
                import redis
                from django.conf import settings
                broker_url = getattr(settings, 'CELERY_BROKER_URL', 'redis://localhost:6379/0')
                if broker_url.startswith('redis://'):
                    # Parser l'URL Redis
                    from urllib.parse import urlparse
                    parsed = urlparse(broker_url)
                    redis_host = parsed.hostname or 'localhost'
                    redis_port = parsed.port or 6379
                    redis_db = int(parsed.path.lstrip('/')) if parsed.path else 0
                    
                    redis_client = redis.Redis(host=redis_host, port=redis_port, db=redis_db, decode_responses=False)
                    # Supprimer la queue celery directement
                    redis_purged = redis_client.delete('celery')
                    if redis_purged:
                        total_purged += redis_purged
                        print(f"Queue Redis 'celery' supprimée directement")
            except Exception as e:
                print(f"Erreur lors du purge direct Redis: {str(e)}")
            
            return Response({
                'message': f'Toutes les tâches actives ont été arrêtées et la file d\'attente a été vidée',
                'tasks_revoked': revoked_count,
                'tasks_purged': total_purged,
                'total_active': len(task_ids),
                'task_ids': task_ids[:10]  # Limiter l'affichage des IDs
            }, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {'error': f'Erreur lors de l\'arrêt des tâches: {str(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        

class CodesCulturesView(APIView):
    """Retourne le mapping code -> libellé officiel (codes cultures PAC)."""

    def get(self, request, *args, **kwargs):
        force = request.query_params.get("force") == "1"
        try:
            mapping = get_codes_cultures_mapping(force_refresh=force)
            return Response({"mapping": mapping, "source": "data.gouv.fr", "cached": not force}, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class HomeView(TemplateView):
    """Page d'accueil avec configuration dynamique des années."""

    template_name = 'index.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['annee_reference'] = get_reference_year()
        context['annees_defaut'] = get_years_window()
        return context


@api_view(['GET'])
def media_range_view(request, path):
    """
    Sert les fichiers media avec support de l'entête HTTP Range (206 Partial Content)
    pour permettre à titiler de télécharger en streaming.
    """
    import os
    import mimetypes
    from django.conf import settings
    
    file_path = os.path.join(settings.MEDIA_ROOT, path)
    if not os.path.exists(file_path):
        raise Http404("Fichier non trouvé")
    
    file_size = os.path.getsize(file_path)
    content_type, _ = mimetypes.guess_type(file_path)
    content_type = content_type or 'application/octet-stream'
    
    range_header = request.META.get('HTTP_RANGE')
    if range_header:
        # Exemple de header: "bytes=0-1023"
        try:
            ranges = range_header.strip().split('=')[1]
            start_str, end_str = ranges.split('-')
            start = int(start_str) if start_str else 0
            end = int(end_str) if end_str else file_size - 1
            end = min(end, file_size - 1)
            start = min(start, end)
        except Exception:
            start, end = 0, file_size - 1
        
        length = end - start + 1
        with open(file_path, 'rb') as f:
            f.seek(start)
            data = f.read(length)
        
        resp = HttpResponse(data, status=206, content_type=content_type)
        resp['Content-Range'] = f'bytes {start}-{end}/{file_size}'
        resp['Content-Length'] = str(length)
        resp['Accept-Ranges'] = 'bytes'
        return resp
    
    # Sans header Range, réponse complète
    response = FileResponse(open(file_path, 'rb'), content_type=content_type)
    response['Content-Length'] = str(file_size)
    response['Accept-Ranges'] = 'bytes'
    return response