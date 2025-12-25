"""
Tâches Celery pour les opérations asynchrones:
- Analyses de cultures
- Téléchargements de tuiles Sentinel
- Synchronisation RPG
"""
from celery import shared_task
from django.db import transaction
from django.conf import settings
from .models import ZoneAnalyse, TelepacParcelle, AnalyseCulture
from .services import CultureIdentificationService, TelepacService, SentinelHubService
from .utils import get_years_window
import subprocess
import os
from datetime import datetime
from django.db.models import Q


@shared_task(bind=True, name='api.tasks.analyser_zone')
def analyser_zone_task(self, zone_id, annee, force=False, utiliser_api=True):
    """
    Tâche Celery pour analyser une zone
    
    Args:
        zone_id: ID de la zone à analyser
        annee: Année d'analyse
        force: Force la réanalyse même si l'analyse existe déjà
        utiliser_api: Utiliser l'API Carto IGN pour chercher les parcelles
    
    Returns:
        Dict avec les résultats de l'analyse
    """
    try:
        zone = ZoneAnalyse.objects.get(pk=zone_id)
        service = CultureIdentificationService()
        
        # Mettre à jour le statut de la tâche
        self.update_state(
            state='PROGRESS',
            meta={'current': 0, 'total': 100, 'status': f'Analyse de la zone {zone.nom or zone_id} pour {annee}'}
        )
        
        # Analyser la zone
        analyses = service.analyser_zone(zone, annee, force=force, utiliser_api=utiliser_api)
        
        return {
            'zone_id': zone_id,
            'zone_nom': zone.nom or f'Zone {zone_id}',
            'annee': annee,
            'analyses_count': len(analyses),
            'analyses_ids': [a.id for a in analyses],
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


@shared_task(bind=True, name='api.tasks.telecharger_tuiles_zone')
def telecharger_tuiles_zone_task(self, zone_id, annee, resolution=10):
    """
    Tâche Celery pour télécharger toutes les tuiles MGRS nécessaires pour une zone.
    Cette tâche optimise les téléchargements en téléchargeant chaque tuile unique une seule fois,
    même si plusieurs parcelles la partagent.
    
    Args:
        zone_id: ID de la zone
        annee: Année d'analyse
        resolution: Résolution en mètres (10, 20, ou 60)
    
    Returns:
        Dict avec les résultats du téléchargement
    """
    try:
        zone = ZoneAnalyse.objects.get(pk=zone_id)
        from .services import CultureIdentificationService
        service = CultureIdentificationService()
        
        # Mettre à jour le statut
        self.update_state(
            state='PROGRESS',
            meta={'current': 0, 'total': 100, 'status': f'Téléchargement des tuiles MGRS pour la zone {zone.nom or zone_id}'}
        )
        
        # Récupérer toutes les parcelles de la zone
        parcelles = list(TelepacParcelle.objects.filter(
            geometry__intersects=zone.geometry,
            annee=annee
        ))
        
        if not parcelles:
            return {
                'zone_id': zone_id,
                'error': f'Aucune parcelle trouvée pour la zone {zone_id} et l\'année {annee}',
                'status': 'failed'
            }
        
        # Calculer les tuiles MGRS nécessaires
        tiles_data = service.tile_download_service.decouper_region_en_tuiles(
            zone.geometry,
            annee,
            parcelles=parcelles
        )
        
        # Grouper les parcelles par tuile
        parcelles_par_tuile = service.tile_download_service.grouper_parcelles_par_tuile(parcelles, annee)
        
        total_tiles = len(tiles_data)
        tiles_telechargees = 0
        tiles_existantes = 0
        tiles_erreurs = 0
        
        # Vérifier quelles tuiles existent déjà
        from .services_tiles import TileService
        tile_service = TileService()
        
        for idx, tile_data in enumerate(tiles_data):
            tile_id = tile_data.get('tile_id')
            bbox = tile_data.get('bbox')
            dates_disponibles = tile_data.get('dates', [])
            
            if not tile_id or not bbox:
                continue
            
            # Mettre à jour le statut
            self.update_state(
                state='PROGRESS',
                meta={
                    'current': idx + 1,
                    'total': total_tiles,
                    'status': f'Téléchargement de la tuile {tile_id} ({idx + 1}/{total_tiles})'
                }
            )
            
            # Vérifier quelles dates sont déjà téléchargées
            dates_a_telecharger = []
            for tile_date in dates_disponibles:
                # Convertir la date si nécessaire
                if isinstance(tile_date, str):
                    try:
                        from datetime import datetime
                        tile_date = datetime.strptime(tile_date.split('T')[0], '%Y-%m-%d').date()
                    except:
                        continue
                elif isinstance(tile_date, datetime):
                    tile_date = tile_date.date()
                
                tuile_path = tile_service.get_tile_path(tile_id, annee, tile_date, resolution=resolution)
                if not tuile_path or not os.path.exists(tuile_path):
                    dates_a_telecharger.append(tile_date)
            
            if not dates_a_telecharger:
                tiles_existantes += 1
                print(f"✅ Tuile {tile_id} déjà téléchargée pour toutes les dates")
                continue
            
            # Télécharger uniquement les dates manquantes
            try:
                print(f"📥 Téléchargement de {len(dates_a_telecharger)} date(s) pour la tuile {tile_id}")
                resultats = service.tile_download_service.telecharger_tuile_complete(
                    tile_id,
                    annee,
                    resolution=resolution,
                    bbox_override=bbox,
                    dates_disponibles=dates_a_telecharger
                )
                
                if resultats:
                    tiles_telechargees += 1
                    print(f"✅ Tuile {tile_id} téléchargée avec succès")
                else:
                    tiles_erreurs += 1
                    print(f"⚠ Aucun résultat pour la tuile {tile_id}")
            except Exception as e:
                tiles_erreurs += 1
                print(f"❌ Erreur lors du téléchargement de la tuile {tile_id}: {e}")
                import traceback
                traceback.print_exc()
        
        return {
            'zone_id': zone_id,
            'zone_nom': zone.nom or f'Zone {zone_id}',
            'annee': annee,
            'total_tiles': total_tiles,
            'tiles_telechargees': tiles_telechargees,
            'tiles_existantes': tiles_existantes,
            'tiles_erreurs': tiles_erreurs,
            'parcelles_count': len(parcelles),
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

