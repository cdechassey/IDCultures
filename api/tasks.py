"""
Tâches Celery pour les opérations asynchrones:
- Analyses de cultures
- Téléchargements de tuiles Sentinel
- Synchronisation RPG
"""
from celery import shared_task
from django.db import transaction
from django.conf import settings
from .models import ZoneAnalyse, TelepacParcelle, AnalyseCulture, TuileZone
from .services import CultureIdentificationService, TelepacService, SentinelHubService
from .utils import get_years_window
import subprocess
import os
from django.db.models import Q


@shared_task(bind=True, name='api.tasks.analyser_zone', time_limit=120*60, soft_time_limit=110*60)
def analyser_zone_task(self, zone_id, annee, force=False, utiliser_api=True, resume=False):
    """
    Tâche Celery pour analyser une zone
    
    Args:
        zone_id: ID de la zone à analyser
        annee: Année d'analyse
        force: Force la réanalyse même si l'analyse existe déjà
        utiliser_api: Utiliser l'API Carto IGN pour chercher les parcelles
        resume: Si True, reprend l'analyse là où elle s'est arrêtée
    
    Returns:
        Dict avec les résultats de l'analyse
    """
    try:
        zone = ZoneAnalyse.objects.get(pk=zone_id)
        service = CultureIdentificationService()
        
        # Initialiser ou récupérer la progression
        if resume:
            progress = zone.analyse_progress.get(str(annee), {})
            etape_actuelle = progress.get('etape', 'debut')
            parcelles_traitees = set(progress.get('parcelles_traitees', []))
        else:
            # Nouvelle analyse : réinitialiser la progression
            if not zone.analyse_progress:
                zone.analyse_progress = {}
            zone.analyse_progress[str(annee)] = {
                'etape': 'debut',
                'parcelles_traitees': [],
                'parcelles_total': 0,
                'status': 'en_cours'
            }
            zone.save()
            etape_actuelle = 'debut'
            parcelles_traitees = set()
        
        # Mettre à jour le statut de la tâche
        self.update_state(
            state='PROGRESS',
            meta={
                'current': 0, 
                'total': 100, 
                'status': f'Analyse de la zone {zone.nom or zone_id} pour {annee}',
                'etape': etape_actuelle,
                'resume': resume
            }
        )
        
        # Fonction callback pour mettre à jour la progression
        def update_progress(etape, current, total, meta=None):
            """Met à jour la progression dans la zone et le statut Celery"""
            if not zone.analyse_progress:
                zone.analyse_progress = {}
            if str(annee) not in zone.analyse_progress:
                zone.analyse_progress[str(annee)] = {}
            
            progress = zone.analyse_progress[str(annee)]
            progress.update({
                'etape': etape,
                'current': current,
                'total': total,
                'status': 'en_cours'
            })
            if meta:
                progress['meta'] = meta
            zone.save()
            
            # Mettre à jour le statut Celery
            self.update_state(
                state='PROGRESS',
                meta={
                    'current': current,
                    'total': total,
                    'status': f'{etape} - {current}/{total}',
                    'etape': etape
                }
            )
        
        # Analyser la zone avec reprise
        analyses = service.analyser_zone(
            zone, 
            annee, 
            force=force, 
            utiliser_api=utiliser_api,
            resume=resume,
            parcelles_traitees=parcelles_traitees,
            task_callback=update_progress
        )
        
        # Marquer l'analyse comme terminée
        if str(annee) in zone.analyse_progress:
            zone.analyse_progress[str(annee)]['status'] = 'termine'
            zone.analyse_progress[str(annee)]['etape'] = 'termine'
            zone.save()
        
        return {
            'zone_id': zone_id,
            'zone_nom': zone.nom or f'Zone {zone_id}',
            'annee': annee,
            'analyses_count': len(analyses),
            'analyses_ids': [a.id for a in analyses],
            'status': 'completed',
            'resumed': resume
        }
    except ZoneAnalyse.DoesNotExist:
        return {
            'zone_id': zone_id,
            'error': f'Zone {zone_id} introuvable',
            'status': 'failed'
        }
    except Exception as e:
        # Marquer l'analyse comme interrompue en cas d'erreur
        try:
            zone = ZoneAnalyse.objects.get(pk=zone_id)
            if str(annee) in zone.analyse_progress:
                zone.analyse_progress[str(annee)]['status'] = 'interrompu'
                zone.analyse_progress[str(annee)]['error'] = str(e)
                zone.save()
        except:
            pass
        return {
            'zone_id': zone_id,
            'error': str(e),
            'status': 'failed'
        }
    
    def _update_progress(self, zone, annee, etape, current, total, meta=None):
        """Met à jour la progression dans la zone"""
        if not zone.analyse_progress:
            zone.analyse_progress = {}
        if str(annee) not in zone.analyse_progress:
            zone.analyse_progress[str(annee)] = {}
        
        zone.analyse_progress[str(annee)].update({
            'etape': etape,
            'current': current,
            'total': total,
            'status': 'en_cours'
        })
        if meta:
            zone.analyse_progress[str(annee)]['meta'] = meta
        zone.save()
        
        # Mettre à jour le statut Celery
        self.update_state(
            state='PROGRESS',
            meta={
                'current': current,
                'total': total,
                'status': f'{etape} - {current}/{total}',
                'etape': etape
            }
        )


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


@shared_task(bind=True, name='api.tasks.telecharger_tuile_image_zone')
def telecharger_tuile_image_zone_task(self, zone_id, annee, image_date_str, date_debut_str, date_fin_str, 
                                      bbox_union_buffered, resolution=10, force=False):
    """
    Tâche Celery pour télécharger toutes les bandes d'une image pour une zone.
    OPTIMISATION: Permet de paralléliser le téléchargement des tuiles à grande échelle avec Celery.
    
    Args:
        zone_id: ID de la zone
        annee: Année d'analyse
        image_date_str: Date de l'image (YYYY-MM-DD)
        date_debut_str: Date de début de la période (YYYY-MM-DD)
        date_fin_str: Date de fin de la période (YYYY-MM-DD)
        bbox_union_buffered: Bbox de la zone (tuple: minx, miny, maxx, maxy)
        resolution: Résolution en mètres
        force: Si True, force le retéléchargement même si la tuile existe déjà
    
    Returns:
        Dict avec le nombre de tuiles téléchargées
    """
    try:
        from django.contrib.gis.geos import Polygon
        from datetime import datetime, date
        from django.core.files import File
        import os
        from django.conf import settings
        
        zone = ZoneAnalyse.objects.get(pk=zone_id)
        service = CultureIdentificationService()
        
        # Convertir les dates
        image_date = datetime.strptime(image_date_str, '%Y-%m-%d').date()
        date_debut_image = datetime.strptime(date_debut_str, '%Y-%m-%d').date()
        date_fin_image = datetime.strptime(date_fin_str, '%Y-%m-%d').date()
        
        # Créer le bbox polygon
        minx, miny, maxx, maxy = bbox_union_buffered
        bbox_polygon = Polygon.from_bbox(bbox_union_buffered)
        
        # Créer le répertoire de sauvegarde
        tuiles_dir = os.path.join(settings.MEDIA_ROOT, 'tuiles_zone', f"zone_{zone.id}_{annee}")
        os.makedirs(tuiles_dir, exist_ok=True)
        
        # Mettre à jour le statut
        self.update_state(
            state='PROGRESS',
            meta={'current': 0, 'total': 100, 'status': f'Téléchargement des tuiles pour {image_date_str}'}
        )
        
        # Vérifier si les tuiles existent déjà
        if not force:
            tuiles_existantes = TuileZone.objects.filter(
                zone=zone,
                annee=annee,
                date_debut=date_debut_image,
                date_fin=date_fin_image,
                resolution=resolution
            )
            if tuiles_existantes.exists():
                count = tuiles_existantes.count()
                print(f"✅ Tuiles déjà téléchargées pour {image_date_str} ({count} bande(s))")
                return {
                    'image_date': image_date_str,
                    'tuiles_count': count,
                    'status': 'completed',
                    'skipped': True
                }
        
        # Télécharger toutes les bandes pour cette image
        resultats_bandes = service.sentinel_service.telecharger_toutes_bandes_sentinel(
            bbox_polygon,
            date_debut_str,
            date_fin_str,
            resolution=resolution,
            save_dir=tuiles_dir,
            parcelle_geometry=None
        )
        
        if not resultats_bandes:
            return {
                'image_date': image_date_str,
                'tuiles_count': 0,
                'status': 'completed',
                'error': 'Aucune bande téléchargée'
            }
        
        # Sauvegarder les tuiles (utiliser la logique optimisée de bulk operations)
        noms_bandes = [r.get('bande') for r in resultats_bandes if r.get('bande')]
        tuiles_existantes_dict = {}
        if noms_bandes:
            tuiles_existantes_qs = TuileZone.objects.filter(
                zone=zone,
                annee=annee,
                date_debut=date_debut_image,
                date_fin=date_fin_image,
                nom_bande__in=noms_bandes,
                resolution=resolution
            ).select_related('zone')
            
            for tuile in tuiles_existantes_qs:
                tuiles_existantes_dict[tuile.nom_bande] = tuile
        
        tuiles_a_creer = []
        tuiles_a_mettre_a_jour = []
        tuiles_crees = 0
        
        for resultat_bande in resultats_bandes:
            nom_bande = resultat_bande.get('bande')
            if not nom_bande:
                continue
            
            tuile_existante = tuiles_existantes_dict.get(nom_bande)
            
            if tuile_existante and tuile_existante.fichier and not force:
                continue
            
            file_path = resultat_bande.get('tiff_file_path') or resultat_bande.get('file_path')
            if not file_path or not os.path.exists(file_path):
                continue
            
            date_str = image_date.strftime('%Y%m%d')
            nom_fichier_unique = f"zone_{zone.id}_{annee}_{date_str}_{nom_bande}_{resolution}m.tif"
            chemin_final = os.path.join(tuiles_dir, nom_fichier_unique)
            
            if file_path != chemin_final:
                import shutil
                try:
                    shutil.copy2(file_path, chemin_final)
                except Exception:
                    continue
            
            metadata = {
                'bbox': resultat_bande.get('bbox'),
                'dimensions': resultat_bande.get('size'),
                'resolution': resolution,
                'image_date': str(image_date),
                'bande_index': resultat_bande.get('bande_index'),
                'bandes_in_tiff': resultat_bande.get('bandes'),
            }
            
            if tuile_existante:
                tuile_existante.metadata = metadata
                tuiles_a_mettre_a_jour.append({
                    'tuile': tuile_existante,
                    'chemin_final': chemin_final,
                    'nom_fichier_unique': nom_fichier_unique,
                    'metadata': metadata
                })
            else:
                nouvelle_tuile = TuileZone(
                    zone=zone,
                    annee=annee,
                    date_debut=date_debut_image,
                    date_fin=date_fin_image,
                    nom_bande=nom_bande,
                    resolution=resolution,
                    metadata=metadata
                )
                tuiles_a_creer.append({
                    'tuile': nouvelle_tuile,
                    'chemin_final': chemin_final,
                    'nom_fichier_unique': nom_fichier_unique,
                    'metadata': metadata
                })
        
        # Bulk create
        if tuiles_a_creer:
            from django.db import transaction
            with transaction.atomic():
                tuiles_objets = [item['tuile'] for item in tuiles_a_creer]
                TuileZone.objects.bulk_create(tuiles_objets, ignore_conflicts=True)
                
                for item in tuiles_a_creer:
                    try:
                        tuile = TuileZone.objects.get(
                            zone=zone,
                            annee=annee,
                            date_debut=date_debut_image,
                            date_fin=date_fin_image,
                            nom_bande=item['tuile'].nom_bande,
                            resolution=resolution
                        )
                        with open(item['chemin_final'], 'rb') as f:
                            tuile.fichier.save(item['nom_fichier_unique'], File(f), save=False)
                        tuile.metadata = item['metadata']
                        tuile.save()
                        tuiles_crees += 1
                    except Exception:
                        pass
        
        # Bulk update
        if tuiles_a_mettre_a_jour:
            from django.db import transaction
            with transaction.atomic():
                for item in tuiles_a_mettre_a_jour:
                    try:
                        tuile = item['tuile']
                        with open(item['chemin_final'], 'rb') as f:
                            tuile.fichier.save(item['nom_fichier_unique'], File(f), save=False)
                        tuile.metadata = item['metadata']
                        tuile.save()
                        tuiles_crees += 1
                    except Exception:
                        pass
        
        return {
            'image_date': image_date_str,
            'tuiles_count': tuiles_crees,
            'status': 'completed'
        }
    except Exception as e:
        import traceback
        traceback.print_exc()
        return {
            'image_date': image_date_str if 'image_date_str' in locals() else 'unknown',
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

