"""
Service de prédiction ML pour identifier les cultures
"""
import os
import sys
import json
import torch
import numpy as np
from PIL import Image
from typing import Dict, Optional, Tuple
from pathlib import Path
import django
import tempfile

# Configuration Django (si nécessaire)
try:
    import django
    from django.conf import settings
    if not settings.configured:
        os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
        django.setup()
except:
    pass

from ml.models.huggingface.time_series_transformer import TimeSeriesTransformer
from ml.models.huggingface.vit_temporal import TemporalViT
from ml.utils.agronomic_indices import (
    calculate_all_indices, 
    normalize_indices_for_model,
    get_default_indices_list,
)
from ml.utils.scl_cloud_mask import (
    load_scl_band,
    create_cloud_mask,
    apply_cloud_mask,
)


class CulturePredictionService:
    """
    Service pour prédire les cultures à partir des bandes Sentinel-2
    """
    
    def __init__(
        self,
        model_path: str = "./models/checkpoints/final_model",
        model_type: str = "transformer",
        device: Optional[str] = None,
    ):
        """
        Initialise le service de prédiction
        
        Args:
            model_path: Chemin vers le modèle entraîné
            model_type: Type de modèle ('transformer' ou 'vit')
            device: Device PyTorch ('cuda' ou 'cpu'), auto-détecté si None
        """
        self.model_path = Path(model_path)
        self.model_type = model_type
        
        if device is None:
            device = "cuda" if torch.cuda.is_available() else "cpu"
        self.device = device
        
        # Charger le mapping label->index
        label_mapping_path = self.model_path / "label_to_idx.json"
        if not label_mapping_path.exists():
            raise FileNotFoundError(f"Mapping label->index introuvable: {label_mapping_path}")
        
        with open(label_mapping_path, 'r') as f:
            self.label_to_idx = json.load(f)
        
        self.idx_to_label = {int(v): k for k, v in self.label_to_idx.items()}
        self.num_classes = len(self.label_to_idx)
        
        # Charger le modèle
        self.model = self._load_model()
        self.model.eval()
        self.model.to(self.device)
        
        print(f"✅ Modèle chargé depuis {model_path}")
        print(f"   Classes: {self.num_classes}")
        print(f"   Device: {self.device}")
    
    def _load_model(self) -> torch.nn.Module:
        """Charge le modèle depuis le disque"""
        # Déterminer les paramètres du modèle depuis la config ou les valeurs par défaut
        # Calculer dynamiquement le nombre de channels
        num_base_bands = 10  # B02, B03, B04, B05, B06, B07, B08, B08A, B11, B12
        # Par défaut, on assume que les indices sont utilisés
        num_indices = len(get_default_indices_list())
        num_channels = num_base_bands + num_indices
        num_timesteps = 50  # Augmenté pour supporter plus de dates
        
        if self.model_type == "transformer":
            model = TimeSeriesTransformer(
                num_classes=self.num_classes,
                num_bands=num_channels,  # Utiliser le nombre dynamique
                num_timesteps=num_timesteps,
                use_correlation=True,
            )
        elif self.model_type == "vit":
            model = TemporalViT(
                num_classes=self.num_classes,
                num_bands=num_channels,  # Utiliser le nombre dynamique
                num_timesteps=num_timesteps,
                use_pretrained=True,
            )
        else:
            raise ValueError(f"Type de modèle inconnu: {self.model_type}")
        
        # Charger les poids
        model_file = self.model_path / "pytorch_model.bin"
        if not model_file.exists():
            # Essayer safetensors
            model_file = self.model_path / "model.safetensors"
            if model_file.exists():
                from safetensors.torch import load_file
                state_dict = load_file(str(model_file))
                # Le modèle est wrappé dans CultureClassificationModel, on doit extraire le modèle interne
                # On va charger directement dans le modèle
                model.load_state_dict(state_dict, strict=False)
            else:
                raise FileNotFoundError(f"Modèle introuvable dans {self.model_path}")
        else:
            state_dict = torch.load(model_file, map_location=self.device)
            # Si le state_dict contient 'model.' (wrapped), on l'enlève
            if any(k.startswith('model.') for k in state_dict.keys()):
                state_dict = {k.replace('model.', ''): v for k, v in state_dict.items() if k.startswith('model.')}
            model.load_state_dict(state_dict, strict=False)
        
        return model
    
    def prepare_bandes_data(
        self,
        bandes_data: list,
        max_timesteps: int = 50,
        target_size: Tuple[int, int] = (224, 224),
        use_agronomic_indices: bool = True,
        use_scl_mask: bool = True,
        strict_cloud_mask: bool = False,  # Mode prédiction : moins strict
    ) -> torch.Tensor:
        """
        Prépare les données de bandes pour la prédiction
        
        Args:
            bandes_data: Liste de dictionnaires avec:
                - 'nom_bande': str (B02, B03, etc.)
                - 'date_debut': date
                - 'fichier_path': str (chemin vers le fichier)
            max_timesteps: Nombre maximum de timesteps
            target_size: Taille cible des images (H, W)
        
        Returns:
            Tensor de shape (1, max_timesteps, num_bands, H, W)
        """
        # Grouper par date
        bandes_by_date = {}
        for bande in bandes_data:
            date_key = str(bande['date_debut'])
            if date_key not in bandes_by_date:
                bandes_by_date[date_key] = {}
            
            file_path = bande.get('fichier_path')
            if file_path and os.path.exists(file_path):
                bandes_by_date[date_key][bande['nom_bande']] = file_path
        
        # Trier les dates
        dates = sorted(bandes_by_date.keys())[:max_timesteps]
        
        # Créer les arrays pour chaque timestep
        timesteps_list = []
        band_names = ['B02', 'B03', 'B04', 'B05', 'B06', 'B07', 'B08', 'B08A', 'B11', 'B12']
        
        for date_key in dates:
            timestep_bandes_dict = {}
            
            # Charger la bande SCL pour le masque de nuages
            scl_path = bandes_by_date[date_key].get('SCL')
            cloud_mask = None
            if use_scl_mask and scl_path and os.path.exists(scl_path):
                scl_array = load_scl_band(scl_path, target_size=target_size)
                if scl_array is not None:
                    cloud_mask = create_cloud_mask(scl_array, strict=strict_cloud_mask)
            
            # Charger les bandes spectrales
            for band_name in band_names:
                band_path = bandes_by_date[date_key].get(band_name)
                if band_path and os.path.exists(band_path):
                    try:
                        # Charger l'image
                        img = Image.open(band_path).convert('L')  # Grayscale
                        # Redimensionner si nécessaire
                        if img.size != target_size:
                            img = img.resize(target_size, Image.Resampling.BILINEAR)
                        img_array = np.array(img, dtype=np.float32) / 255.0
                        
                        # Appliquer le masque de nuages si disponible
                        if cloud_mask is not None:
                            img_array = apply_cloud_mask(img_array, cloud_mask, fill_value=0.0)
                        
                        timestep_bandes_dict[band_name] = img_array
                    except Exception as e:
                        print(f"⚠️ Erreur chargement bande {band_name} ({date_key}): {e}")
                        timestep_bandes_dict[band_name] = np.zeros(target_size, dtype=np.float32)
                else:
                    # Remplir avec des zéros
                    timestep_bandes_dict[band_name] = np.zeros(target_size, dtype=np.float32)
            
            # Créer l'array des bandes
            timestep_bandes = [
                timestep_bandes_dict.get(band_name, np.zeros(target_size, dtype=np.float32))
                for band_name in band_names
            ]
            
            # Calculer les indices agronomiques si demandé
            if use_agronomic_indices:
                indices = calculate_all_indices(timestep_bandes_dict)  # Calcule tous les indices disponibles
                normalized_indices = normalize_indices_for_model(indices)
                # Ajouter les indices comme channels additionnels de manière dynamique
                # Trier par ordre alphabétique pour garantir la cohérence
                sorted_indices = sorted(normalized_indices.keys())
                timestep_indices = [
                    normalized_indices[idx_name]
                    for idx_name in sorted_indices
                ]
                timestep_bandes.extend(timestep_indices)
            
            # Stacker les bandes: (num_channels, H, W)
            timestep_array = np.stack(timestep_bandes, axis=0)
            timesteps_list.append(timestep_array)
        
        # Si aucun timestep, créer un array vide
        if not timesteps_list:
            # Calculer dynamiquement le nombre de channels
            num_base_bands = 10
            if use_agronomic_indices:
                num_indices = len(get_default_indices_list())
                num_channels = num_base_bands + num_indices
            else:
                num_channels = num_base_bands
            timesteps_list.append(np.zeros((num_channels, *target_size), dtype=np.float32))
        
        # Stacker tous les timesteps: (T, num_channels, H, W)
        temporal_bandes = np.stack(timesteps_list, axis=0)
        
        # Pas de padding : utiliser exactement le nombre de timesteps disponibles
        # En mode prédiction, on accepte moins de timesteps (données partielles)
        # Tronquer si plus long que max_timesteps
        if temporal_bandes.shape[0] > max_timesteps:
            temporal_bandes = temporal_bandes[:max_timesteps]
        
        # Convertir en tensor et ajouter dimension batch
        temporal_bandes = torch.from_numpy(temporal_bandes).float()
        temporal_bandes = temporal_bandes.unsqueeze(0)  # (1, T, bands, H, W)
        
        return temporal_bandes
    
    def predict(
        self,
        bandes_data: list,
        return_proba: bool = True,
    ) -> Dict:
        """
        Prédit la culture à partir des bandes Sentinel
        
        Args:
            bandes_data: Liste de dictionnaires avec les données des bandes
            return_proba: Si True, retourne aussi les probabilités
        
        Returns:
            Dictionnaire avec:
                - 'culture': str (libellé de la culture prédite)
                - 'code_culture': str (code de la culture, si disponible)
                - 'confiance': float (probabilité de la classe prédite)
                - 'probabilites': dict (toutes les probabilités si return_proba=True)
        """
        # Préparer les données (mode prédiction : accepter données partielles, masque moins strict)
        temporal_bandes = self.prepare_bandes_data(
            bandes_data, 
            use_agronomic_indices=True,
            use_scl_mask=True,
            strict_cloud_mask=False,  # Mode prédiction : moins strict
        )
        temporal_bandes = temporal_bandes.to(self.device)
        
        # Prédiction
        with torch.no_grad():
            logits = self.model(temporal_bandes)
            probs = torch.softmax(logits, dim=-1)
            
            # Récupérer la classe prédite
            predicted_idx = torch.argmax(probs, dim=-1).item()
            predicted_label = self.idx_to_label.get(predicted_idx, "UNKNOWN")
            confidence = probs[0, predicted_idx].item()
            
            # Logs de débogage
            print(f"🔍 Prédiction ML:")
            print(f"   Shape input: {temporal_bandes.shape}")
            print(f"   Logits shape: {logits.shape}")
            print(f"   Logits values: {logits[0].cpu().numpy()}")
            print(f"   Probabilities shape: {probs.shape}")
            print(f"   Predicted index: {predicted_idx}")
            print(f"   Predicted label: {predicted_label}")
            print(f"   Confidence: {confidence:.4f}")
        
        result = {
            'culture': predicted_label,
            'code_culture': predicted_label,  # On utilise le label comme code pour l'instant
            'confiance': confidence,
        }
        
        if return_proba:
            # Créer un dictionnaire avec toutes les probabilités
            probas_dict = {}
            for idx, prob in enumerate(probs[0]):
                label = self.idx_to_label.get(idx, f"CLASS_{idx}")
                probas_dict[label] = prob.item()
            
            result['probabilites'] = probas_dict
            
            # Afficher les top 5 probabilités
            top5 = sorted(probas_dict.items(), key=lambda x: x[1], reverse=True)[:5]
            print(f"   Top 5 probabilités: {top5}", flush=True)
            sys.stdout.flush()
        
        return result
    
    def _lire_bande_depuis_tiff(self, bande, temp_dir=None):
        """
        Lit une bande depuis le TIFF avec découpage par parcelle
        
        Args:
            bande: Instance BandeSentinel
            temp_dir: Répertoire temporaire pour sauvegarder la bande découpée (optionnel)
        
        Returns:
            Chemin du fichier PNG temporaire ou None en cas d'erreur
        """
        import glob
        import rasterio
        from rasterio.mask import mask
        from django.contrib.gis.geos import GEOSGeometry
        import json
        import tempfile
        
        # Chercher tous les TIFF disponibles et extraire le tile_id depuis le chemin
        from django.conf import settings
        annee = bande.analyse.annee
        resolution = bande.resolution
        date_reelle = bande.date_debut
        date_str = date_reelle.strftime('%Y-%m-%d')
        
        # Chercher tous les TIFF dans tiles_sentinel
        tiles_sentinel_dir = os.path.join(settings.MEDIA_ROOT, 'tiles_sentinel')
        if not os.path.exists(tiles_sentinel_dir):
            # Fallback: utiliser le fichier PNG si disponible (compatibilité)
            if bande.fichier:
                try:
                    return bande.fichier.path
                except:
                    pass
            return None
        
        # Parcourir récursivement tous les répertoires pour trouver les TIFF
        tiff_pattern = os.path.join(tiles_sentinel_dir, '**', f'toutes_bandes_{resolution}m_*.tif')
        all_tiffs = glob.glob(tiff_pattern, recursive=True)
        
        if not all_tiffs:
            # Fallback: utiliser le fichier PNG si disponible (compatibilité)
            if bande.fichier:
                try:
                    return bande.fichier.path
                except:
                    pass
            return None
        
        # Extraire le tile_id depuis le chemin de chaque TIFF et trouver celui qui correspond
        # Format du chemin: tiles_sentinel/{tile_id}/{annee}/{resolution}m/toutes_bandes_*.tif
        # On peut aussi vérifier les tags du TIFF si le tile_id y est stocké
        matching_tiff = None
        tile_id_expected = None
        
        # Récupérer le tile_id attendu depuis les métadonnées de la bande
        metadata = bande.metadata or {}
        tile_id_expected = metadata.get('tile_id')
        
        for tiff_path in all_tiffs:
            # Extraire le tile_id depuis le chemin du TIFF
            parts = tiff_path.split(os.sep)
            tile_id_from_path = None
            try:
                idx = parts.index('tiles_sentinel')
                if idx + 1 < len(parts):
                    tile_id_from_path = parts[idx + 1]
            except (ValueError, IndexError):
                continue
            
            # Vérifier aussi dans les tags du TIFF si disponible
            tile_id_from_tags = None
            try:
                with rasterio.open(tiff_path) as test_src:
                    tags = test_src.tags()
                    tile_id_from_tags = tags.get('TILE_ID') or tags.get('tile_id')
            except:
                pass
            
            # Utiliser le tile_id depuis les tags si disponible, sinon depuis le chemin
            tile_id_actual = tile_id_from_tags or tile_id_from_path
            
            if not tile_id_actual:
                continue
            
            # Si on a un tile_id attendu, vérifier qu'il correspond
            if tile_id_expected and tile_id_actual != tile_id_expected:
                continue
            
            # Vérifier que c'est la bonne année et résolution
            try:
                idx = parts.index('tiles_sentinel')
                if idx + 2 < len(parts) and parts[idx + 2] != str(annee):
                    continue
                if idx + 3 < len(parts) and parts[idx + 3] != f'{resolution}m':
                    continue
            except (ValueError, IndexError):
                continue
            
            # Vérifier que la date correspond
            if date_str in os.path.basename(tiff_path):
                matching_tiff = tiff_path
                break
        
        # Si pas de correspondance exacte pour la date, prendre le plus récent
        if not matching_tiff:
            # Filtrer par année et résolution
            filtered_tiffs = []
            for tiff_path in all_tiffs:
                parts = tiff_path.split(os.sep)
                try:
                    idx = parts.index('tiles_sentinel')
                    if idx + 2 < len(parts) and parts[idx + 2] == str(annee):
                        if idx + 3 < len(parts) and parts[idx + 3] == f'{resolution}m':
                            filtered_tiffs.append(tiff_path)
                except (ValueError, IndexError):
                    continue
            
            if filtered_tiffs:
                filtered_tiffs.sort(key=os.path.getmtime, reverse=True)
                matching_tiff = filtered_tiffs[0]
        
        if not matching_tiff:
            # Fallback: utiliser le fichier PNG si disponible (compatibilité)
            if bande.fichier:
                try:
                    return bande.fichier.path
                except:
                    pass
            return None
        
        try:
            with rasterio.open(matching_tiff) as src:
                # Trouver l'index de la bande
                band_idx = None
                for i in range(1, src.count + 1):
                    desc = src.descriptions[i - 1] if src.descriptions else None
                    if desc:
                        # Extraire le nom de la bande depuis la description
                        # Format: "B02 - Blue" ou "SCL - Scene classification"
                        band_name = desc.split(' - ')[0] if ' - ' in desc else desc.split()[0] if desc else f"BAND{i}"
                        if band_name == bande.nom_bande:
                            band_idx = i - 1
                            break
                
                # Si pas trouvé par description, essayer par position (fallback)
                # Les bandes sont généralement dans l'ordre: B02, B03, B04, B05, B06, B07, B08, B08A, B11, B12, CLP, SCL
                if band_idx is None:
                    band_order = ['B02', 'B03', 'B04', 'B05', 'B06', 'B07', 'B08', 'B08A', 'B11', 'B12', 'CLP', 'SCL']
                    try:
                        band_idx = band_order.index(bande.nom_bande)
                        if band_idx >= src.count:
                            band_idx = None
                    except ValueError:
                        pass
                
                if band_idx is None:
                    return None
                
                # Obtenir la géométrie de la parcelle
                parcelle = bande.analyse.parcelle
                if not parcelle or not parcelle.geometry:
                    # Si pas de parcelle, lire la bande complète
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
                
                # Sauvegarder temporairement en PNG pour le modèle ML
                if temp_dir is None:
                    temp_dir = tempfile.gettempdir()
                
                temp_file = os.path.join(
                    temp_dir,
                    f"bande_{bande.id}_{bande.nom_bande}_{date_str}.png"
                )
                
                # Convertir en image PIL et sauvegarder
                # Le modèle ML attend des images PNG en uint8 (0-255)
                # Si les données sont en float (0-1), les convertir en uint8
                if band_data.dtype in [np.float32, np.float64]:
                    # Normaliser de 0-1 vers 0-255
                    band_data_uint8 = np.clip(band_data * 255.0, 0, 255).astype(np.uint8)
                else:
                    # Si déjà en uint8 ou uint16, convertir en uint8
                    if band_data.dtype == np.uint16:
                        # Normaliser de 0-65535 vers 0-255
                        band_data_uint8 = np.clip(band_data / 256.0, 0, 255).astype(np.uint8)
                    else:
                        band_data_uint8 = band_data.astype(np.uint8)
                
                img = Image.fromarray(band_data_uint8, 'L')
                img.save(temp_file, format='PNG')
                
                return temp_file
                
        except Exception as e:
            print(f"⚠️ Erreur lors de la lecture du TIFF pour la bande {bande.id}: {e}")
            import traceback
            traceback.print_exc()
            return None
    
    def predict_from_analyse(self, analyse) -> Dict:
        """
        Prédit la culture à partir d'une AnalyseCulture Django
        
        Args:
            analyse: Instance d'AnalyseCulture avec des bandes associées
        
        Returns:
            Dictionnaire avec la prédiction
        """
        # Récupérer les bandes (inclure SCL)
        bandes = analyse.bandes.all().order_by('date_debut', 'nom_bande')
        
        if bandes.count() == 0:
            raise ValueError(f"L'analyse {analyse.id} n'a pas de bandes Sentinel")
        
        # Préparer les données
        bandes_data = []
        temp_files = []  # Pour nettoyer les fichiers temporaires après
        
        for bande in bandes:
            # Inclure toutes les bandes, y compris SCL
            file_path = None
            
            # Essayer d'abord de lire depuis le TIFF
            file_path = self._lire_bande_depuis_tiff(bande)
            
            # Fallback: utiliser le fichier PNG si disponible (compatibilité)
            if not file_path and bande.fichier:
                try:
                    file_path = bande.fichier.path
                    if not os.path.exists(file_path):
                        file_path = None
                except Exception as e:
                    print(f"⚠️ Erreur accès fichier bande {bande.id}: {e}")
                    continue
            
            if file_path and os.path.exists(file_path):
                bandes_data.append({
                    'nom_bande': bande.nom_bande,
                    'date_debut': bande.date_debut,
                    'fichier_path': file_path,
                })
                # Si c'est un fichier temporaire, le marquer pour nettoyage
                if tempfile.gettempdir() in file_path:
                    temp_files.append(file_path)
        
        if not bandes_data:
            raise ValueError(f"Aucune bande accessible pour l'analyse {analyse.id}")
        
        try:
            # Faire la prédiction avec les probabilités
            import sys
            result = self.predict(bandes_data, return_proba=True)
            print(f"🔍 predict_from_analyse - Probabilités retournées: {result.get('probabilites', {})}", flush=True)
            print(f"🔍 predict_from_analyse - Nombre de probabilités: {len(result.get('probabilites', {}))}", flush=True)
            sys.stdout.flush()
            return result
        finally:
            # Nettoyer les fichiers temporaires
            for temp_file in temp_files:
                try:
                    if os.path.exists(temp_file):
                        os.remove(temp_file)
                except Exception as e:
                    print(f"⚠️ Erreur lors du nettoyage du fichier temporaire {temp_file}: {e}")

