"""
Tâches Celery pour les opérations asynchrones:
- Analyses de cultures
- Téléchargements de tuiles Sentinel
- Synchronisation RPG

Configuration du parallélisme pour le traitement massif:
- Phase 1 (téléchargement tuiles) : CELERY_WORKER_CONCURRENCY=10-20
  - Télécharge les tuiles Sentinel complètes en parallèle
  - Limité par les rate limits de Sentinel Hub
  
- Phase 2 (découpage parcelles) : CELERY_WORKER_CONCURRENCY=50-100
  - Découpe les parcelles depuis les tuiles téléchargées
  - Traitement I/O intensif mais sans limites API externes
  
Pour configurer dans docker-compose.yml ou settings.py:
  CELERY_WORKER_CONCURRENCY=20  # Phase 1
  # ou
  CELERY_WORKER_CONCURRENCY=100  # Phase 2
"""
from celery import shared_task
from django.db import transaction
from django.conf import settings
from .models import ZoneAnalyse, TelepacParcelle, AnalyseCulture
from .services import CultureIdentificationService, TelepacService, SentinelHubService, TileDownloadService
from .utils import get_years_window
from celery import chord, group
import subprocess
import os
from django.db.models import Q
from datetime import date, datetime


@shared_task(bind=True, name='api.tasks.analyser_zone')
def analyser_zone_task(self, zone_id, annee, force=False, utiliser_api=True, utiliser_tuiles=True):
    """
    Tâche Celery pour analyser une zone (idempotente)
    
    Args:
        zone_id: ID de la zone à analyser
        annee: Année d'analyse
        force: Force la réanalyse même si l'analyse existe déjà (défaut: False)
        utiliser_api: Utiliser l'API Carto IGN pour chercher les parcelles
        utiliser_tuiles: Si True, utilise le pipeline optimisé par tuiles (Phase 1 + Phase 2)
    
    Returns:
        Dict avec les résultats de l'analyse
    
    Comportement idempotent (si force=False):
    - Ne retélécharge pas les tuiles existantes
    - Ne recrée pas les parcelles existantes
    - Ne recrée pas les analyses existantes
    - Ne recrée pas les bandes existantes
    - Complète uniquement ce qui manque
    """
    try:
        zone = ZoneAnalyse.objects.get(pk=zone_id)
        
        # Mettre à jour le statut de la tâche
        self.update_state(
            state='PROGRESS',
            meta={'current': 0, 'total': 100, 'status': f'Analyse de la zone {zone.nom or zone_id} pour {annee}'}
        )
        
        # Si utiliser_tuiles est True, utiliser le pipeline optimisé en 2 phases
        if utiliser_tuiles:
            # Phase 1 : Télécharger les tuiles Sentinel
            self.update_state(
                state='PROGRESS',
                meta={'current': 10, 'total': 100, 'status': f'Phase 1: Téléchargement des tuiles Sentinel'}
            )
            
            # Utiliser directement la fonction logique non-Celery pour éviter les problèmes de .get()
            phase1_result = _telecharger_region_par_tuiles_logic(zone_id, annee, resolution=10)
            
            # #region agent log
            import json
            log_path = os.path.join(os.getcwd(), '.cursor', 'debug.log')
            with open(log_path, 'a') as f:
                f.write(json.dumps({'sessionId': 'debug-session', 'runId': 'run1', 'hypothesisId': 'D', 'location': 'tasks.py:66', 'message': 'Phase1 result received', 'data': {'status': phase1_result.get('status'), 'error': phase1_result.get('error'), 'tuiles_count': len(phase1_result.get('tuiles_telechargees', []))}, 'timestamp': int(__import__('time').time() * 1000)}) + '\n')
            # #endregion
            
            if phase1_result.get('status') != 'completed':
                # #region agent log
                log_path = os.path.join(os.getcwd(), '.cursor', 'debug.log')
                with open(log_path, 'a') as f:
                    f.write(json.dumps({'sessionId': 'debug-session', 'runId': 'run1', 'hypothesisId': 'D', 'location': 'tasks.py:69', 'message': 'Phase1 failed, stopping', 'data': {'zone_id': zone_id, 'error': phase1_result.get('error')}, 'timestamp': int(__import__('time').time() * 1000)}) + '\n')
                # #endregion
                return {
                    'zone_id': zone_id,
                    'error': f"Phase 1 échouée: {phase1_result.get('error', 'Unknown error')}",
                    'status': 'failed'
                }
            
            # Les parcelles ont déjà été enregistrées dans la Phase 1 (_telecharger_region_par_tuiles_logic)
            # Récupérer directement les parcelles existantes pour cette zone et année
            parcelles_qs = TelepacParcelle.objects.filter(geometry__intersects=zone.geometry, annee=annee)
            parcelles_ids = list(parcelles_qs.values_list('id', flat=True))
            
            # #region agent log
            log_path = os.path.join(os.getcwd(), '.cursor', 'debug.log')
            with open(log_path, 'a') as f:
                f.write(json.dumps({'sessionId': 'debug-session', 'runId': 'run1', 'hypothesisId': 'I', 'location': 'tasks.py:98', 'message': 'parcelles_ids check', 'data': {'zone_id': zone_id, 'annee': annee, 'parcelles_ids_count': len(parcelles_ids)}, 'timestamp': int(__import__('time').time() * 1000)}) + '\n')
            # #endregion
            
            if not parcelles_ids:
                # #region agent log
                log_path = os.path.join(os.getcwd(), '.cursor', 'debug.log')
                with open(log_path, 'a') as f:
                    f.write(json.dumps({'sessionId': 'debug-session', 'runId': 'run1', 'hypothesisId': 'I', 'location': 'tasks.py:101', 'message': 'No parcelles_ids, returning early', 'data': {'zone_id': zone_id, 'annee': annee}, 'timestamp': int(__import__('time').time() * 1000)}) + '\n')
                # #endregion
                return {
                    'zone_id': zone_id,
                    'zone_nom': zone.nom or f'Zone {zone_id}',
                    'annee': annee,
                    'analyses_count': 0,
                    'analyses_ids': [],
                    'status': 'completed',
                    'message': 'Aucune parcelle enregistrée dans la base de données'
                }
            
            # Phase 2 : Analyser les parcelles depuis les tuiles téléchargées
            self.update_state(
                state='PROGRESS',
                meta={'current': 50, 'total': 100, 'status': f'Phase 2: Analyse des {len(parcelles_ids)} parcelles depuis tuiles'}
            )
            
            # #region agent log
            log_path = os.path.join(os.getcwd(), '.cursor', 'debug.log')
            with open(log_path, 'a') as f:
                f.write(json.dumps({'sessionId': 'debug-session', 'runId': 'run1', 'hypothesisId': 'F', 'location': 'tasks.py:132', 'message': 'Phase2 starting', 'data': {'zone_id': zone_id, 'annee': annee, 'parcelles_count': len(parcelles_ids), 'tuiles_count': len(phase1_result.get('tuiles_telechargees', []))}, 'timestamp': int(__import__('time').time() * 1000)}) + '\n')
            # #endregion
            
            # Préparer les données des tuiles pour la phase 2
            # Maintenant chaque tuile peut avoir plusieurs dates
            tuiles_data = []
            for tuile_info in phase1_result.get('tuiles_telechargees', []):
                tuiles_data.append({
                    'tile_id': tuile_info['tile_id'],
                    'tuile_path': tuile_info['tuile_path'],
                    'date': _serialize_date(tuile_info.get('date')),  # Inclure la date sérialisée
                    'bbox': tuile_info.get('bbox')
                })
            
            # Grouper les parcelles par tuile pour optimiser
            tile_service = TileDownloadService()
            parcelles = TelepacParcelle.objects.filter(id__in=parcelles_ids)
            parcelles_par_tuile = tile_service.grouper_parcelles_par_tuile(parcelles, annee)
            
            # Récupérer les dates disponibles pour chaque tuile depuis decouper_region_en_tuiles
            tiles_with_dates = tile_service.decouper_region_en_tuiles(zone.geometry, annee, parcelles=parcelles)
            tiles_dates_map = {}
            for tile_info in tiles_with_dates:
                tile_id = tile_info.get('tile_id')
                dates_disponibles = tile_info.get('dates', [])
                if tile_id and dates_disponibles:
                    # Utiliser la date médiane des images disponibles
                    dates_sorted = sorted(dates_disponibles)
                    median_idx = len(dates_sorted) // 2
                    tiles_dates_map[tile_id] = dates_sorted[median_idx]
            
            # Ajouter les IDs de parcelles et les dates aux tuiles_data
            for tuile_data in tuiles_data:
                tile_id = tuile_data['tile_id']
                if tile_id in parcelles_par_tuile:
                    tuile_data['parcelles_ids'] = [p.id for p in parcelles_par_tuile[tile_id]]
                # Ajouter la date réelle si disponible
                if tile_id in tiles_dates_map:
                    tuile_data['date_reelle'] = _serialize_date(tiles_dates_map[tile_id])
            
            # #region agent log
            log_path = os.path.join(os.getcwd(), '.cursor', 'debug.log')
            with open(log_path, 'a') as f:
                f.write(json.dumps({'sessionId': 'debug-session', 'runId': 'run1', 'hypothesisId': 'F', 'location': 'tasks.py:152', 'message': 'Phase2 tuiles_data prepared', 'data': {'tuiles_data_count': len(tuiles_data), 'parcelles_par_tuile_count': len(parcelles_par_tuile)}, 'timestamp': int(__import__('time').time() * 1000)}) + '\n')
            # #endregion
            
            # Phase 2 : Traitement des parcelles depuis les tuiles (50-100 workers recommandés)
            # Traiter les parcelles par lots pour optimiser le parallélisme
            # Le batch_size peut être ajusté selon la charge système
            # Recommandation : CELERY_WORKER_CONCURRENCY=50-100 pour la phase 2
            batch_size = 100
            all_analyses_ids = []
            
            # Créer des groupes de tâches pour traiter les parcelles en parallèle
            # Chaque batch peut être traité en parallèle avec d'autres batches
            for i in range(0, len(parcelles_ids), batch_size):
                batch_ids = parcelles_ids[i:i+batch_size]
                batch_tuiles = [t for t in tuiles_data if any(pid in t.get('parcelles_ids', []) for pid in batch_ids)]
                
                # #region agent log
                log_path = os.path.join(os.getcwd(), '.cursor', 'debug.log')
                with open(log_path, 'a') as f:
                    f.write(json.dumps({'sessionId': 'debug-session', 'runId': 'run1', 'hypothesisId': 'F', 'location': 'tasks.py:172', 'message': 'Phase2 calling batch', 'data': {'batch_num': i // batch_size + 1, 'batch_size': len(batch_ids), 'batch_tuiles_count': len(batch_tuiles)}, 'timestamp': int(__import__('time').time() * 1000)}) + '\n')
                # #endregion
                
                # Utiliser directement la fonction logique non-Celery pour éviter les problèmes de .get()
                phase2_result = _analyser_parcelles_depuis_tuiles_logic(
                    batch_ids, zone_id, annee, resolution=10, tuiles_data=batch_tuiles, force=force
                )
                
                # #region agent log
                log_path = os.path.join(os.getcwd(), '.cursor', 'debug.log')
                with open(log_path, 'a') as f:
                    f.write(json.dumps({'sessionId': 'debug-session', 'runId': 'run1', 'hypothesisId': 'F', 'location': 'tasks.py:176', 'message': 'Phase2 batch result', 'data': {'status': phase2_result.get('status'), 'analyses_count': len(phase2_result.get('analyses_ids', [])), 'success': phase2_result.get('success', 0), 'failed': phase2_result.get('failed', 0)}, 'timestamp': int(__import__('time').time() * 1000)}) + '\n')
                # #endregion
                
                if phase2_result.get('status') == 'completed':
                    all_analyses_ids.extend(phase2_result.get('analyses_ids', []))
                
                # Mettre à jour le statut
                progress = 50 + int((i + len(batch_ids)) / len(parcelles_ids) * 50)
                self.update_state(
                    state='PROGRESS',
                    meta={
                        'current': progress,
                        'total': 100,
                        'status': f'Phase 2: {i + len(batch_ids)}/{len(parcelles_ids)} parcelles analysées'
                    }
                )
            
            return {
                'zone_id': zone_id,
                'zone_nom': zone.nom or f'Zone {zone_id}',
                'annee': annee,
                'analyses_count': len(all_analyses_ids),
                'analyses_ids': all_analyses_ids,
                'status': 'completed',
                'pipeline': 'tuiles_optimized'
            }
        else:
            # Pipeline classique (non optimisé)
            service = CultureIdentificationService()
            analyses = service.analyser_zone(zone, annee, force=force, utiliser_api=utiliser_api)
            
            return {
                'zone_id': zone_id,
                'zone_nom': zone.nom or f'Zone {zone_id}',
                'annee': annee,
                'analyses_count': len(analyses),
                'analyses_ids': [a.id for a in analyses],
                'status': 'completed',
                'pipeline': 'classic'
            }
    except ZoneAnalyse.DoesNotExist:
        return {
            'zone_id': zone_id,
            'error': f'Zone {zone_id} introuvable',
            'status': 'failed'
        }
    except Exception as e:
        return {
            'zone_id': zone_id,
            'error': str(e),
            'status': 'failed'
        }


def _serialize_date(value):
    """Convertit les dates/datetimes en ISO 8601 pour JSON."""
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


@shared_task(bind=True, name='api.tasks.analyser_parcelle')
def analyser_parcelle_task(self, parcelle_id, zone_id=None, annee=None, force=False, telecharger_tuiles_auto=True):
    """
    Tâche Celery pour analyser une parcelle
    
    Args:
        parcelle_id: ID de la parcelle à analyser
        zone_id: ID de la zone (optionnel)
        annee: Année d'analyse (optionnel)
        force: Force la réanalyse
        telecharger_tuiles_auto: Télécharger automatiquement les tuiles
    
    Returns:
        Dict avec les résultats de l'analyse
    """
    try:
        parcelle = TelepacParcelle.objects.get(pk=parcelle_id)
        zone = None
        if zone_id:
            try:
                zone = ZoneAnalyse.objects.get(pk=zone_id)
            except ZoneAnalyse.DoesNotExist:
                pass
        
        service = CultureIdentificationService()
        
        # Mettre à jour le statut
        self.update_state(
            state='PROGRESS',
            meta={'current': 0, 'total': 100, 'status': f'Analyse de la parcelle {parcelle.code_parcelle}'}
        )
        
        # Analyser la parcelle
        analyse = service.analyser_parcelle(
            parcelle, 
            zone=zone, 
            annee=annee, 
            force=force, 
            telecharger_tuiles_auto=telecharger_tuiles_auto
        )
        
        return {
            'parcelle_id': parcelle_id,
            'parcelle_code': parcelle.code_parcelle,
            'analyse_id': analyse.id if analyse else None,
            'status': 'completed'
        }
    except TelepacParcelle.DoesNotExist:
        return {
            'parcelle_id': parcelle_id,
            'error': f'Parcelle {parcelle_id} introuvable',
            'status': 'failed'
        }
    except Exception as e:
        return {
            'parcelle_id': parcelle_id,
            'error': str(e),
            'status': 'failed'
        }


@shared_task(bind=True, name='api.tasks.predire_ml_batch')
def predire_ml_batch_task(self, annee=None, force=False):
    """
    Tâche Celery pour prédire en masse toutes les analyses disposant de bandes.
    Args:
        annee: filtre sur l'année (optionnel)
        force: recalculer même si déjà prédite
    """
    try:
        qs = AnalyseCulture.objects.all().prefetch_related('bandes', 'parcelle')
        if annee:
            qs = qs.filter(annee=annee)
        analyses = [a for a in qs if a.bandes.count() >= 3]
        total = len(analyses)
        success = 0
        failed = 0
        service = CultureIdentificationService()
        for idx, analyse in enumerate(analyses):
            try:
                self.update_state(state='PROGRESS', meta={'current': idx + 1, 'total': total})
                service.predire_culture_ml(analyse, force=force)
                success += 1
            except Exception as e:
                failed += 1
                print(f"⚠️ Batch ML - échec analyse {analyse.id}: {e}", flush=True)
        return {
            'status': 'success',
            'total': total,
            'success': success,
            'failed': failed
        }
    except Exception as e:
        return {'status': 'failed', 'error': str(e)}


@shared_task(bind=True, name='api.tasks.train_model_task')
def train_model_task(self, params: dict):
    """
    Tâche Celery pour lancer l'entraînement du modèle ML (ml/train.py) avec des paramètres personnalisés.
    """
    try:
        base_dir = settings.BASE_DIR if hasattr(settings, 'BASE_DIR') else os.getcwd()
        cmd = [
            "python", "ml/train.py",
            "--model-type", params.get("model_type", "transformer"),
            "--output-dir", params.get("output_dir", "./models/checkpoints"),
            "--num-epochs", str(params.get("num_epochs", 10)),
            "--batch-size", str(params.get("batch_size", 8)),
            "--learning-rate", str(params.get("learning_rate", 2e-5)),
            "--max-timesteps", str(params.get("max_timesteps", 20)),
            "--min-bandes", str(params.get("min_bandes", 5)),
        ]
        hub_repo = params.get("hub_repo")
        if hub_repo:
            cmd += ["--hub-repo", hub_repo]
        if params.get("push_to_hub"):
            cmd += ["--push-to-hub"]

        # Exécuter le script d'entraînement
        proc = subprocess.run(
            cmd,
            cwd=base_dir,
            capture_output=True,
            text=True
        )

        return {
            "status": "success" if proc.returncode == 0 else "failed",
            "return_code": proc.returncode,
            "stdout": proc.stdout[-4000:],  # limiter la taille
            "stderr": proc.stderr[-4000:]
        }
    except Exception as e:
        return {"status": "failed", "error": str(e)}


@shared_task(bind=True, name='api.tasks.telecharger_bandes_analyse')
def telecharger_bandes_analyse_task(self, analyse_id, resolution=10):
    """
    Tâche Celery pour télécharger les bandes Sentinel pour une analyse
    
    Args:
        analyse_id: ID de l'analyse
        resolution: Résolution en mètres (10, 20, ou 60)
    
    Returns:
        Dict avec les résultats du téléchargement
    """
    try:
        analyse = AnalyseCulture.objects.get(pk=analyse_id)
        service = CultureIdentificationService()
        
        # Mettre à jour le statut
        self.update_state(
            state='PROGRESS',
            meta={'current': 0, 'total': 100, 'status': f'Téléchargement des bandes pour l\'analyse {analyse_id}'}
        )
        
        # Télécharger les bandes
        bandes = service.telecharger_bandes_analyse(analyse, resolution=resolution)
        
        return {
            'analyse_id': analyse_id,
            'bandes_count': len(bandes),
            'bandes_ids': [b.id for b in bandes],
            'status': 'completed'
        }
    except AnalyseCulture.DoesNotExist:
        return {
            'analyse_id': analyse_id,
            'error': f'Analyse {analyse_id} introuvable',
            'status': 'failed'
        }
    except Exception as e:
        return {
            'analyse_id': analyse_id,
            'error': str(e),
            'status': 'failed'
        }


@shared_task(bind=True, name='api.tasks.telecharger_bandes_parcelle_5_ans')
def telecharger_bandes_parcelle_5_ans_task(self, parcelle_id, resolution=10):
    """
    Tâche Celery pour télécharger toutes les bandes Sentinel pour une parcelle sur 5 ans
    
    Args:
        parcelle_id: ID de la parcelle
        resolution: Résolution en mètres (10, 20, ou 60)
    
    Returns:
        Dict avec les résultats du téléchargement
    """
    try:
        parcelle = TelepacParcelle.objects.get(pk=parcelle_id)
        service = CultureIdentificationService()
        
        # Mettre à jour le statut
        self.update_state(
            state='PROGRESS',
            meta={'current': 0, 'total': 100, 'status': f'Téléchargement des bandes 5 ans pour la parcelle {parcelle.code_parcelle}'}
        )
        
        # Télécharger les bandes sur 5 ans
        service.telecharger_bandes_parcelle_5_ans(parcelle, resolution=resolution)
        
        return {
            'parcelle_id': parcelle_id,
            'parcelle_code': parcelle.code_parcelle,
            'status': 'completed'
        }
    except TelepacParcelle.DoesNotExist:
        return {
            'parcelle_id': parcelle_id,
            'error': f'Parcelle {parcelle_id} introuvable',
            'status': 'failed'
        }
    except Exception as e:
        return {
            'parcelle_id': parcelle_id,
            'error': str(e),
            'status': 'failed'
        }


@shared_task(bind=True, name='api.tasks.telecharger_tuile_sentinel')
def telecharger_tuile_sentinel_task(self, geometry_wkt, start_date, end_date, save_path=None, 
                                     resolution=10, type_tuile='rgb'):
    """
    Tâche Celery pour télécharger une tuile Sentinel
    
    Args:
        geometry_wkt: Géométrie en WKT
        start_date: Date de début (YYYY-MM-DD)
        end_date: Date de fin (YYYY-MM-DD)
        save_path: Chemin de sauvegarde (optionnel)
        resolution: Résolution en mètres
        type_tuile: Type de tuile ('rgb', 'ndvi', etc.)
    
    Returns:
        Dict avec les résultats du téléchargement
    """
    try:
        from django.contrib.gis.geos import GEOSGeometry
        
        geometry = GEOSGeometry(geometry_wkt)
        service = SentinelHubService()
        
        # Mettre à jour le statut
        self.update_state(
            state='PROGRESS',
            meta={'current': 0, 'total': 100, 'status': f'Téléchargement de la tuile {type_tuile}'}
        )
        
        # Télécharger la tuile
        resultat = service.telecharger_tuile_sentinel(
            geometry,
            start_date,
            end_date,
            format_image='PNG',
            save_path=save_path,
            resolution=resolution,
            type_tuile=type_tuile
        )
        
        return {
            'resultat': resultat,
            'status': 'completed'
        }
    except Exception as e:
        return {
            'error': str(e),
            'status': 'failed'
        }


@shared_task(bind=True, name='api.tasks.synchroniser_parcelles_rpg')
def synchroniser_parcelles_rpg_task(self, zone_id, annees=None, forcer_mise_a_jour=False):
    """
    Tâche Celery pour synchroniser les parcelles RPG depuis l'API Carto IGN
    
    Args:
        zone_id: ID de la zone
        annees: Liste des années à synchroniser (défaut: années relatives à l'année de référence)
        forcer_mise_a_jour: Forcer la mise à jour des parcelles existantes
    
    Returns:
        Dict avec les résultats de la synchronisation
    """
    try:
        zone = ZoneAnalyse.objects.get(pk=zone_id)
        service = TelepacService()
        
        if annees is None:
            annees = get_years_window()
        
        # Mettre à jour le statut
        self.update_state(
            state='PROGRESS',
            meta={'current': 0, 'total': len(annees), 'status': f'Synchronisation des parcelles RPG pour la zone {zone.nom or zone_id}'}
        )
        
        # Synchroniser les parcelles
        resultat = service.enregistrer_parcelles_zone(zone, annees, forcer_mise_a_jour=forcer_mise_a_jour)
        
        return {
            'zone_id': zone_id,
            'zone_nom': zone.nom or f'Zone {zone_id}',
            'annees': annees,
            'parcelles_enregistrees': len(resultat['enregistrees']),
            'parcelles_mises_a_jour': len(resultat['mises_a_jour']),
            'total': resultat['total'],
            'status': 'completed'
        }
    except ZoneAnalyse.DoesNotExist:
        return {
            'zone_id': zone_id,
            'error': f'Zone {zone_id} introuvable',
            'status': 'failed'
        }
    except Exception as e:
        return {
            'zone_id': zone_id,
            'error': str(e),
            'status': 'failed'
        }


@shared_task(bind=True, name='api.tasks.chercher_parcelles_rpg')
def chercher_parcelles_rpg_task(self, zone_id, annee=None, utiliser_api=True):
    """
    Tâche Celery pour chercher les parcelles RPG
    
    Args:
        zone_id: ID de la zone
        annee: Année de recherche (optionnel)
        utiliser_api: Utiliser l'API Carto IGN
    
    Returns:
        Dict avec les parcelles trouvées
    """
    try:
        zone = ZoneAnalyse.objects.get(pk=zone_id)
        service = TelepacService()
        
        # Mettre à jour le statut
        self.update_state(
            state='PROGRESS',
            meta={'current': 0, 'total': 100, 'status': f'Recherche des parcelles RPG pour la zone {zone.nom or zone_id}'}
        )
        
        # Chercher les parcelles
        parcelles = service.chercher_parcelles(zone, annee, utiliser_api=utiliser_api)
        
        return {
            'zone_id': zone_id,
            'zone_nom': zone.nom or f'Zone {zone_id}',
            'annee': annee,
            'parcelles_count': len(parcelles),
            'parcelles': parcelles,
            'status': 'completed'
        }
    except ZoneAnalyse.DoesNotExist:
        return {
            'zone_id': zone_id,
            'error': f'Zone {zone_id} introuvable',
            'status': 'failed'
        }
    except Exception as e:
        return {
            'zone_id': zone_id,
            'error': str(e),
            'status': 'failed'
        }


@shared_task(bind=True, name='api.tasks.telecharger_tuile_sentinel_complete')
def telecharger_tuile_sentinel_complete_task(self, tile_id, annee, resolution=10, bbox_coords=None):
    """
    Tâche Celery pour télécharger une tuile Sentinel complète (toutes les bandes, toutes les dates)
    
    Args:
        tile_id: Identifiant MGRS de la tuile (ex: '31TCJ')
        annee: Année d'analyse
        resolution: Résolution en mètres (10, 20, ou 60)
        bbox_coords: Bbox de la tuile [minx, miny, maxx, maxy] (optionnel)
    
    Returns:
        Dict avec le chemin du fichier TIFF téléchargé
    """
    try:
        tile_service = TileDownloadService()
        
        # Mettre à jour le statut
        self.update_state(
            state='PROGRESS',
            meta={'current': 0, 'total': 100, 'status': f'Téléchargement tuile {tile_id} pour {annee}'}
        )
        
        # Télécharger la tuile complète
        tuile_path = tile_service.telecharger_tuile_complete(
            tile_id=tile_id,
            annee=annee,
            resolution=resolution,
            bbox_override=bbox_coords
        )
        
        if tuile_path:
            return {
                'tile_id': tile_id,
                'annee': annee,
                'resolution': resolution,
                'tuile_path': tuile_path,
                'status': 'completed'
            }
        else:
            return {
                'tile_id': tile_id,
                'annee': annee,
                'error': 'Échec du téléchargement de la tuile',
                'status': 'failed'
            }
    except Exception as e:
        return {
            'tile_id': tile_id,
            'annee': annee,
            'error': str(e),
            'status': 'failed'
        }


def _telecharger_region_par_tuiles_logic(zone_id, annee, resolution=10):
    """
    Logique pour télécharger une région entière par tuiles Sentinel (Phase 1)
    Fonction non-Celery pour être appelée depuis d'autres tâches
    
    Args:
        zone_id: ID de la zone à analyser
        annee: Année d'analyse
        resolution: Résolution en mètres (10, 20, ou 60)
    
    Returns:
        Dict avec les tuiles téléchargées et leurs chemins
    """
    import json
    import os
    # #region agent log
    log_path = os.path.join(os.getcwd(), '.cursor', 'debug.log')
    with open(log_path, 'a') as f:
        f.write(json.dumps({'sessionId': 'debug-session', 'runId': 'run1', 'hypothesisId': 'D', 'location': 'tasks.py:659', 'message': 'Phase1 entry', 'data': {'zone_id': zone_id, 'annee': annee, 'resolution': resolution}, 'timestamp': int(__import__('time').time() * 1000)}) + '\n')
    # #endregion
    try:
        zone = ZoneAnalyse.objects.get(pk=zone_id)
        tile_service = TileDownloadService()
        
        # Récupérer et enregistrer les parcelles RPG avant toute analyse (obligatoire)
        telepac_service = TelepacService()
        telepac_service.enregistrer_parcelles_zone(zone, [annee], forcer_mise_a_jour=False)
        parcelles_qs = TelepacParcelle.objects.filter(geometry__intersects=zone.geometry, annee=annee)
        
        # Découper la région en tuiles MGRS (bbox union zone+parcelles obligatoire)
        tiles = tile_service.decouper_region_en_tuiles(zone.geometry, annee, parcelles=parcelles_qs)
        
        # #region agent log
        log_path = os.path.join(os.getcwd(), '.cursor', 'debug.log')
        with open(log_path, 'a') as f:
            f.write(json.dumps({'sessionId': 'debug-session', 'runId': 'run1', 'hypothesisId': 'D', 'location': 'tasks.py:664', 'message': 'Tiles found', 'data': {'tiles_count': len(tiles) if tiles else 0, 'tile_ids': [t.get('tile_id') for t in tiles] if tiles else []}, 'timestamp': int(__import__('time').time() * 1000)}) + '\n')
        # #endregion
        
        if not tiles:
            # #region agent log
            log_path = os.path.join(os.getcwd(), '.cursor', 'debug.log')
            with open(log_path, 'a') as f:
                f.write(json.dumps({'sessionId': 'debug-session', 'runId': 'run1', 'hypothesisId': 'D', 'location': 'tasks.py:667', 'message': 'Phase1 failed: no tiles', 'data': {'zone_id': zone_id}, 'timestamp': int(__import__('time').time() * 1000)}) + '\n')
            # #endregion
            return {
                'zone_id': zone_id,
                'annee': annee,
                'error': 'Aucune tuile Sentinel trouvée pour cette région',
                'status': 'failed'
            }
        
        # Télécharger les tuiles directement (sans passer par Celery pour éviter .get())
        tuiles_telechargees = []
        for tile_data in tiles:
            tile_id = tile_data['tile_id']
            bbox = tile_data.get('bbox')
            
            # #region agent log
            log_path = os.path.join(os.getcwd(), '.cursor', 'debug.log')
            with open(log_path, 'a') as f:
                f.write(json.dumps({'sessionId': 'debug-session', 'runId': 'run1', 'hypothesisId': 'D', 'location': 'tasks.py:681', 'message': 'Before telecharger_tuile_complete', 'data': {'tile_id': tile_id, 'bbox': bbox, 'annee': annee}, 'timestamp': int(__import__('time').time() * 1000)}) + '\n')
            # #endregion
            
            # Appeler directement la méthode du service au lieu de passer par Celery
            # Récupérer les dates disponibles pour cette tuile
            dates_disponibles = tile_data.get('dates', [])
            
            tuiles_datees = tile_service.telecharger_tuile_complete(
                tile_id=tile_id,
                annee=annee,
                resolution=resolution,
                bbox_override=bbox,
                dates_disponibles=dates_disponibles
            )
            
            # #region agent log
            log_path = os.path.join(os.getcwd(), '.cursor', 'debug.log')
            with open(log_path, 'a') as f:
                f.write(json.dumps({'sessionId': 'debug-session', 'runId': 'run1', 'hypothesisId': 'D', 'location': 'tasks.py:688', 'message': 'After telecharger_tuile_complete', 'data': {'tile_id': tile_id, 'tuiles_count': len(tuiles_datees) if tuiles_datees else 0, 'dates': [str(t.get('date')) for t in tuiles_datees] if tuiles_datees else []}, 'timestamp': int(__import__('time').time() * 1000)}) + '\n')
            # #endregion
            
            if tuiles_datees:
                # Ajouter toutes les tuiles téléchargées (une par date)
                for tuile_datee in tuiles_datees:
                    tuiles_telechargees.append({
                        'tile_id': tile_id,
                        'tuile_path': tuile_datee['tuile_path'],
                        'date': _serialize_date(tuile_datee.get('date')),
                        'bbox': bbox
                    })
            else:
                print(f"⚠ Échec du téléchargement de la tuile {tile_id} (aucune date téléchargée)")
        
        # #region agent log
        log_path = os.path.join(os.getcwd(), '.cursor', 'debug.log')
        with open(log_path, 'a') as f:
            f.write(json.dumps({'sessionId': 'debug-session', 'runId': 'run1', 'hypothesisId': 'D', 'location': 'tasks.py:697', 'message': 'Phase1 result check', 'data': {'tuiles_telechargees_count': len(tuiles_telechargees), 'total_tiles': len(tiles)}, 'timestamp': int(__import__('time').time() * 1000)}) + '\n')
        # #endregion
        
        if not tuiles_telechargees:
            # #region agent log
            log_path = os.path.join(os.getcwd(), '.cursor', 'debug.log')
            with open(log_path, 'a') as f:
                f.write(json.dumps({'sessionId': 'debug-session', 'runId': 'run1', 'hypothesisId': 'D', 'location': 'tasks.py:698', 'message': 'Phase1 failed: no tiles downloaded', 'data': {'zone_id': zone_id}, 'timestamp': int(__import__('time').time() * 1000)}) + '\n')
            # #endregion
            return {
                'zone_id': zone_id,
                'annee': annee,
                'error': f'Aucune tuile téléchargée sur {len(tiles)} tuile(s) trouvée(s)',
                'status': 'failed'
            }
        
        # #region agent log
        log_path = os.path.join(os.getcwd(), '.cursor', 'debug.log')
        with open(log_path, 'a') as f:
            f.write(json.dumps({'sessionId': 'debug-session', 'runId': 'run1', 'hypothesisId': 'D', 'location': 'tasks.py:705', 'message': 'Phase1 success', 'data': {'tuiles_telechargees': tuiles_telechargees}, 'timestamp': int(__import__('time').time() * 1000)}) + '\n')
        # #endregion
        
        return {
            'zone_id': zone_id,
            'annee': annee,
            'tiles_count': len(tiles),
            'tuiles_telechargees': tuiles_telechargees,
            'status': 'completed'
        }
    except ZoneAnalyse.DoesNotExist:
        return {
            'zone_id': zone_id,
            'error': f'Zone {zone_id} introuvable',
            'status': 'failed'
        }
    except Exception as e:
        return {
            'zone_id': zone_id,
            'error': str(e),
            'status': 'failed'
        }


@shared_task(bind=True, name='api.tasks.telecharger_region_par_tuiles')
def telecharger_region_par_tuiles_task(self, zone_id, annee, resolution=10):
    """
    Tâche Celery pour télécharger une région entière par tuiles Sentinel (Phase 1)
    
    Args:
        zone_id: ID de la zone à analyser
        annee: Année d'analyse
        resolution: Résolution en mètres (10, 20, ou 60)
    
    Returns:
        Dict avec les tuiles téléchargées et leurs chemins
    """
    try:
        zone = ZoneAnalyse.objects.get(pk=zone_id)
        tile_service = TileDownloadService()
        
        # Mettre à jour le statut
        self.update_state(
            state='PROGRESS',
            meta={'current': 0, 'total': 100, 'status': f'Découpage région en tuiles pour {annee}'}
        )
        
        # Utiliser la fonction logique non-Celery
        return _telecharger_region_par_tuiles_logic(zone_id, annee, resolution)
    except ZoneAnalyse.DoesNotExist:
        return {
            'zone_id': zone_id,
            'error': f'Zone {zone_id} introuvable',
            'status': 'failed'
        }
    except Exception as e:
        return {
            'zone_id': zone_id,
            'error': str(e),
            'status': 'failed'
        }


def _analyser_parcelles_depuis_tuiles_logic(parcelles_ids, zone_id, annee, resolution=10, tuiles_data=None, force=False):
    """
    Logique pour analyser des parcelles depuis des tuiles déjà téléchargées (Phase 2)
    Fonction non-Celery pour être appelée depuis d'autres tâches (idempotente)
    
    Args:
        parcelles_ids: Liste d'IDs de parcelles à analyser
        zone_id: ID de la zone
        annee: Année d'analyse
        resolution: Résolution en mètres
        tuiles_data: Liste de dicts avec {'tile_id': ..., 'tuile_path': ..., 'bbox': ...} (optionnel)
        force: Si True, force la réanalyse même si l'analyse existe déjà (défaut: False)
    
    Returns:
        Dict avec les résultats des analyses
    
    Comportement idempotent (si force=False):
    - Saut les parcelles déjà analysées complètement
    - Saut les dates déjà traitées pour chaque parcelle
    - Ne recrée pas les bandes existantes
    """
    import json
    import os
    # #region agent log
    log_path = os.path.join(os.getcwd(), '.cursor', 'debug.log')
    with open(log_path, 'a') as f:
        f.write(json.dumps({'sessionId': 'debug-session', 'runId': 'run1', 'hypothesisId': 'F', 'location': 'tasks.py:825', 'message': 'Phase2 logic entry', 'data': {'parcelles_count': len(parcelles_ids), 'zone_id': zone_id, 'annee': annee, 'tuiles_data_count': len(tuiles_data) if tuiles_data else 0}, 'timestamp': int(__import__('time').time() * 1000)}) + '\n')
    # #endregion
    try:
        zone = ZoneAnalyse.objects.get(pk=zone_id) if zone_id else None
        parcelles = TelepacParcelle.objects.filter(id__in=parcelles_ids)
        tile_service = TileDownloadService()
        
        total = len(parcelles_ids)
        success = 0
        failed = 0
        analyses_ids = []
        
        # #region agent log
        log_path = os.path.join(os.getcwd(), '.cursor', 'debug.log')
        with open(log_path, 'a') as f:
            f.write(json.dumps({'sessionId': 'debug-session', 'runId': 'run1', 'hypothesisId': 'F', 'location': 'tasks.py:842', 'message': 'Phase2 parcelles loaded', 'data': {'parcelles_found': parcelles.count(), 'total': total}, 'timestamp': int(__import__('time').time() * 1000)}) + '\n')
        # #endregion
        
        # Si tuiles_data n'est pas fourni, le calculer
        if tuiles_data is None:
            parcelles_par_tuile = tile_service.grouper_parcelles_par_tuile(parcelles, annee)
            tuiles_data = []
            for tile_id, parcelles_tile in parcelles_par_tuile.items():
                # Trouver le chemin de la tuile téléchargée
                from django.conf import settings
                import glob
                tuile_pattern = os.path.join(
                    settings.MEDIA_ROOT, 'tiles_sentinel', tile_id, str(annee), f'{resolution}m', '*.tif'
                )
                tuile_files = glob.glob(tuile_pattern)
                if tuile_files:
                    tuiles_data.append({
                        'tile_id': tile_id,
                        'tuile_path': tuile_files[0],
                        'parcelles_ids': [p.id for p in parcelles_tile]
                    })
        
        # Créer un mapping parcelle -> liste de tuiles (une par date)
        parcelle_to_tuiles = {}
        for tuile_info in tuiles_data:
            tile_id = tuile_info.get('tile_id')
            date_tuile = tuile_info.get('date')
            tuile_path = tuile_info.get('tuile_path')
            
            if not tuile_path or not os.path.exists(tuile_path):
                continue
            
            for parcelle_id in tuile_info.get('parcelles_ids', []):
                if parcelle_id not in parcelle_to_tuiles:
                    parcelle_to_tuiles[parcelle_id] = []
                parcelle_to_tuiles[parcelle_id].append({
                    'tile_id': tile_id,
                    'date': date_tuile,
                    'tuile_path': tuile_path
                })
        
        # Traiter chaque parcelle avec toutes ses dates
        for idx, parcelle in enumerate(parcelles):
            try:
                # Créer ou récupérer l'analyse et la sauvegarder immédiatement
                analyse, created = AnalyseCulture.objects.get_or_create(
                    parcelle=parcelle,
                    annee=annee,
                    defaults={'zone': zone}
                )
                
                # Sauvegarder immédiatement pour que l'analyse soit visible en temps réel
                if created or analyse.zone != zone:
                    analyse.zone = zone
                    analyse.save()
                
                # Vérifier si l'analyse est déjà complète (a des bandes pour toutes les dates disponibles)
                # Si oui, sauter cette parcelle sauf si force=True
                tuiles_parcelle = parcelle_to_tuiles.get(parcelle.id, [])
                if tuiles_parcelle and not force:
                    # Vérifier si toutes les dates ont déjà des bandes
                    from .models import BandeSentinel
                    dates_avec_bandes = set(
                        BandeSentinel.objects.filter(
                            analyse=analyse,
                            resolution=resolution
                        ).values_list('date_debut', flat=True).distinct()
                    )
                    dates_attendues = set(t.get('date') for t in tuiles_parcelle if t.get('date'))
                    
                    # Si toutes les dates ont des bandes, considérer l'analyse comme complète
                    if dates_attendues and dates_attendues.issubset(dates_avec_bandes):
                        # Vérifier aussi qu'il y a au moins quelques bandes
                        bandes_count = analyse.bandes.count()
                        if bandes_count >= 3:  # Au moins 3 bandes pour une analyse valide
                            print(f"✅ Parcelle {parcelle.code_parcelle} déjà analysée ({bandes_count} bandes), sautée")
                            analyses_ids.append(analyse.id)
                            success += 1
                            continue
                
                # Trouver toutes les tuiles associées (une par date)
                if not tuiles_parcelle:
                    # #region agent log
                    log_path = os.path.join(os.getcwd(), '.cursor', 'debug.log')
                    with open(log_path, 'a') as f:
                        f.write(json.dumps({'sessionId': 'debug-session', 'runId': 'run1', 'hypothesisId': 'F', 'location': 'tasks.py:881', 'message': 'Phase2 tile not found', 'data': {'parcelle_id': parcelle.id, 'parcelle_code': parcelle.code_parcelle}, 'timestamp': int(__import__('time').time() * 1000)}) + '\n')
                    # #endregion
                    print(f"⚠ Aucune tuile trouvée pour parcelle {parcelle.code_parcelle}")
                    failed += 1
                    continue
                
                # Traiter chaque date disponible pour cette parcelle
                for tuile_info in tuiles_parcelle:
                    date_reelle = tuile_info['date']
                    tuile_path = tuile_info['tuile_path']
                    
                    # Vérifier si des bandes existent déjà pour cette date (sauf si force=True)
                    if not force:
                        from .models import BandeSentinel
                        bandes_existantes = BandeSentinel.objects.filter(
                            analyse=analyse,
                            date_debut=date_reelle,
                            date_fin=date_reelle,
                            resolution=resolution
                        )
                        
                        # Si des bandes existent déjà pour cette date, sauter
                        if bandes_existantes.exists():
                            print(f"✅ Parcelle {parcelle.code_parcelle} - date {date_reelle} déjà traitée ({bandes_existantes.count()} bandes), sautée")
                            continue
                    
                    # #region agent log
                    log_path = os.path.join(os.getcwd(), '.cursor', 'debug.log')
                    with open(log_path, 'a') as f:
                        f.write(json.dumps({'sessionId': 'debug-session', 'runId': 'run1', 'hypothesisId': 'F', 'location': 'tasks.py:887', 'message': 'Phase2 decouper_parcelle_depuis_tuile', 'data': {'parcelle_id': parcelle.id, 'parcelle_code': parcelle.code_parcelle, 'tuile_path': tuile_path, 'date': str(date_reelle)}, 'timestamp': int(__import__('time').time() * 1000)}) + '\n')
                    # #endregion
                    
                    # Découper la parcelle depuis la tuile pour cette date
                    bandes_resultats = tile_service.decouper_parcelle_depuis_tuile(
                        parcelle,
                        tuile_path,
                        annee,
                        resolution=resolution,
                        date_reelle=date_reelle
                    )
                    
                    # #region agent log
                    log_path = os.path.join(os.getcwd(), '.cursor', 'debug.log')
                    with open(log_path, 'a') as f:
                        f.write(json.dumps({'sessionId': 'debug-session', 'runId': 'run1', 'hypothesisId': 'F', 'location': 'tasks.py:894', 'message': 'Phase2 bandes_resultats', 'data': {'parcelle_id': parcelle.id, 'date': str(date_reelle), 'bandes_count': len(bandes_resultats) if bandes_resultats else 0}, 'timestamp': int(__import__('time').time() * 1000)}) + '\n')
                    # #endregion
                    
                    if not bandes_resultats:
                        print(f"⚠ Aucune bande découpée pour parcelle {parcelle.code_parcelle} à la date {date_reelle}")
                        continue
                    
                    # Créer les enregistrements BandeSentinel pour cette date
                    from .models import BandeSentinel
                    from django.core.files import File
                    
                    # Utiliser la date réelle pour date_debut et date_fin
                    date_debut = date_reelle
                    date_fin = date_reelle
                    
                    for resultat_bande in bandes_resultats:
                        bande, _ = BandeSentinel.objects.get_or_create(
                            analyse=analyse,
                            date_debut=date_debut,
                            date_fin=date_fin,
                            nom_bande=resultat_bande['bande'],
                            resolution=resolution
                        )
                        
                        # Mettre à jour les métadonnées avec le tile_id
                        metadata = bande.metadata or {}
                        metadata.update({
                            'bbox': resultat_bande.get('bbox'),
                            'size': resultat_bande.get('size'),
                            'resolution': resultat_bande.get('resolution'),
                            'resolution_native': resultat_bande.get('resolution_native'),
                            'nom_bande_complet': resultat_bande.get('nom'),
                            'cloud_ratio': resultat_bande.get('cloud_ratio'),
                            'cloud_ratio_clp': resultat_bande.get('cloud_ratio_clp'),
                            'cloud_ratio_scl': resultat_bande.get('cloud_ratio_scl'),
                            'source': 'tuile_sentinel',
                            'tile_id': tuile_info['tile_id']
                        })
                        
                        # Sauvegarder le fichier PNG uniquement s'il existe (compatibilité avec anciennes données)
                        file_path = resultat_bande.get('file_path')
                        if file_path and os.path.exists(file_path) and not bande.fichier:
                            nom_fichier = os.path.basename(file_path)
                            
                            # Vérifier si le fichier est déjà sous MEDIA_ROOT
                            relative_path = None
                            try:
                                if settings.MEDIA_ROOT and os.path.commonpath([settings.MEDIA_ROOT, file_path]) == settings.MEDIA_ROOT:
                                    relative_path = os.path.relpath(file_path, settings.MEDIA_ROOT)
                            except:
                                pass
                            
                            if relative_path:
                                bande.fichier.name = relative_path
                            else:
                                with open(file_path, 'rb') as f:
                                    bande.fichier.save(nom_fichier, File(f), save=False)
                        
                        bande.metadata = metadata
                        bande.save()
                    
                    # Sauvegarder l'analyse après chaque date traitée pour voir la progression
                    analyse.save()
                
                # Mettre à jour l'analyse avec les données de la parcelle
                if parcelle.libelle_culture:
                    analyse.libelle_culture = parcelle.libelle_culture
                    analyse.code_culture = parcelle.code_culture
                    analyse.confiance = 1.0
                
                # Sauvegarder l'analyse finale avec toutes les données
                analyse.save()
                
                analyses_ids.append(analyse.id)
                success += 1
                
                # Rafraîchir depuis la DB pour avoir les dernières données
                analyse.refresh_from_db()
                
            except Exception as e:
                failed += 1
                # #region agent log
                log_path = os.path.join(os.getcwd(), '.cursor', 'debug.log')
                with open(log_path, 'a') as f:
                    f.write(json.dumps({'sessionId': 'debug-session', 'runId': 'run1', 'hypothesisId': 'F', 'location': 'tasks.py:1023', 'message': 'Phase2 parcelle error', 'data': {'parcelle_id': parcelle.id if 'parcelle' in locals() else None, 'error': str(e)}, 'timestamp': int(__import__('time').time() * 1000)}) + '\n')
                # #endregion
                print(f"⚠ Erreur lors de l'analyse de la parcelle {parcelle.code_parcelle}: {e}", flush=True)
                import traceback
                traceback.print_exc()
        
        # #region agent log
        log_path = os.path.join(os.getcwd(), '.cursor', 'debug.log')
        with open(log_path, 'a') as f:
            f.write(json.dumps({'sessionId': 'debug-session', 'runId': 'run1', 'hypothesisId': 'F', 'location': 'tasks.py:1029', 'message': 'Phase2 logic return', 'data': {'total': total, 'success': success, 'failed': failed, 'analyses_count': len(analyses_ids)}, 'timestamp': int(__import__('time').time() * 1000)}) + '\n')
        # #endregion
        
        return {
            'zone_id': zone_id,
            'annee': annee,
            'total': total,
            'success': success,
            'failed': failed,
            'analyses_ids': analyses_ids,
            'status': 'completed'
        }
    except Exception as e:
        return {
            'zone_id': zone_id,
            'error': str(e),
            'status': 'failed'
        }


@shared_task(bind=True, name='api.tasks.analyser_parcelles_depuis_tuiles')
def analyser_parcelles_depuis_tuiles_task(self, parcelles_ids, zone_id, annee, resolution=10, tuiles_data=None):
    """
    Tâche Celery pour analyser des parcelles depuis des tuiles déjà téléchargées (Phase 2)
    
    Args:
        parcelles_ids: Liste d'IDs de parcelles à analyser
        zone_id: ID de la zone
        annee: Année d'analyse
        resolution: Résolution en mètres
        tuiles_data: Liste de dicts avec {'tile_id': ..., 'tuile_path': ..., 'bbox': ...} (optionnel)
    
    Returns:
        Dict avec les résultats des analyses
    """
    try:
        zone = ZoneAnalyse.objects.get(pk=zone_id) if zone_id else None
        parcelles = TelepacParcelle.objects.filter(id__in=parcelles_ids)
        tile_service = TileDownloadService()
        
        total = len(parcelles_ids)
        success = 0
        failed = 0
        analyses_ids = []
        
        # Si tuiles_data n'est pas fourni, le calculer
        if tuiles_data is None:
            parcelles_par_tuile = tile_service.grouper_parcelles_par_tuile(parcelles, annee)
            tuiles_data = []
            for tile_id, parcelles_tile in parcelles_par_tuile.items():
                # Trouver le chemin de la tuile téléchargée
                from django.conf import settings
                import glob
                tuile_pattern = os.path.join(
                    settings.MEDIA_ROOT, 'tiles_sentinel', tile_id, str(annee), f'{resolution}m', '*.tif'
                )
                tuile_files = glob.glob(tuile_pattern)
                if tuile_files:
                    tuiles_data.append({
                        'tile_id': tile_id,
                        'tuile_path': tuile_files[0],
                        'parcelles_ids': [p.id for p in parcelles_tile]
                    })
        
        # Créer un mapping parcelle -> tuile
        parcelle_to_tuile = {}
        for tuile_info in tuiles_data:
            for parcelle_id in tuile_info.get('parcelles_ids', []):
                if parcelle_id not in parcelle_to_tuile:
                    parcelle_to_tuile[parcelle_id] = tuile_info
        
        # Utiliser la fonction logique non-Celery
        return _analyser_parcelles_depuis_tuiles_logic(parcelles_ids, zone_id, annee, resolution, tuiles_data)
    except Exception as e:
        return {
            'zone_id': zone_id,
            'error': str(e),
            'status': 'failed'
        }

