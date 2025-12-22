from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from django.contrib.gis.geos import GEOSGeometry
from django.db.models import Count, Q
from django.conf import settings
from .models import TelepacParcelle, ZoneAnalyse, AnalyseCulture, BandeSentinel, IndiceSentinel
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


class BandeSentinelViewSet(viewsets.ReadOnlyModelViewSet):
    """ViewSet pour servir les bandes Sentinel comme images"""
    from .models import BandeSentinel
    queryset = BandeSentinel.objects.all()
    
    @action(detail=True, methods=['get'])
    def image(self, request, pk=None):
        """Retourne l'image de la bande en PNG avec les métadonnées pour Mapbox"""
        from django.http import HttpResponse
        from PIL import Image
        import io
        import os
        
        bande = self.get_object()
        
        if not bande.fichier:
            return Response(
                {'error': 'Aucun fichier associé à cette bande'},
                status=status.HTTP_404_NOT_FOUND
            )
        
        try:
            # Obtenir le chemin du fichier
            file_path = bande.fichier.path if hasattr(bande.fichier, 'path') else None
            if not file_path:
                file_path = os.path.join(settings.MEDIA_ROOT, str(bande.fichier))
            
            if not os.path.exists(file_path):
                return Response(
                    {'error': f'Fichier introuvable: {file_path}'},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Ouvrir l'image TIFF
            img = Image.open(file_path)
            
            # Convertir en RGB si nécessaire (pour les bandes en niveaux de gris)
            if img.mode == 'L':
                img = img.convert('RGB')
            elif img.mode not in ('RGB', 'RGBA'):
                img = img.convert('RGB')
            
            # Convertir en PNG en mémoire
            img_io = io.BytesIO()
            img.save(img_io, format='PNG')
            img_io.seek(0)
            
            # Récupérer les métadonnées (bbox)
            metadata = bande.metadata or {}
            bbox = metadata.get('bbox', [])
            
            # Retourner l'image avec les métadonnées
            response = HttpResponse(img_io.getvalue(), content_type='image/png')
            response['Content-Disposition'] = f'inline; filename="bande_{bande.id}.png"'
            
            # Ajouter les métadonnées dans les headers
            if bbox and len(bbox) == 4:
                response['X-Bbox'] = ','.join(map(str, bbox))
            
            return response
            
        except Exception as e:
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
                
                # Normaliser les valeurs pour l'affichage
                # Les indices sont généralement entre -1 et 1 ou 0 et 1
                # Normaliser vers 0-255 pour l'affichage
                valid_data = band_data[~np.isnan(band_data) & np.isfinite(band_data)]
                
                if len(valid_data) == 0:
                    return Response(
                        {'error': f'Aucune donnée valide pour l\'indice {nom_indice}'},
                        status=status.HTTP_404_NOT_FOUND
                    )
                
                min_val = np.min(valid_data)
                max_val = np.max(valid_data)
                
                # Normaliser vers 0-255
                if max_val > min_val:
                    normalized = ((band_data - min_val) / (max_val - min_val) * 255).astype(np.uint8)
                else:
                    normalized = np.zeros_like(band_data, dtype=np.uint8)
                
                # Remplacer NaN et Inf par 0
                normalized = np.where(np.isnan(band_data) | ~np.isfinite(band_data), 0, normalized)
                
                # Convertir en image PIL
                img = Image.fromarray(normalized, mode='L')
                
                # Convertir en RGB pour compatibilité
                img = img.convert('RGB')
            
            # Convertir en PNG en mémoire
            img_io = io.BytesIO()
            img.save(img_io, format='PNG')
            img_io.seek(0)
            
            # Récupérer les métadonnées (bbox)
            bbox = metadata.get('bbox', [])
            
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