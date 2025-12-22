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
from ml.data.dataset_hf import load_tiff_multiband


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
        
        # Charger les métadonnées du modèle si disponibles
        metadata_path = self.model_path / "model_metadata.json"
        if metadata_path.exists():
            with open(metadata_path, 'r') as f:
                self.model_metadata = json.load(f)
            self.num_channels = self.model_metadata.get('num_channels', 10)
            self.use_indices = self.model_metadata.get('use_indices', False)
            self.indices_list = self.model_metadata.get('indices_list', None)
            self.max_timesteps = self.model_metadata.get('max_timesteps', 12)
        else:
            # Valeurs par défaut pour compatibilité avec anciens modèles
            self.model_metadata = None
            self.num_channels = 10
            self.use_indices = False
            self.indices_list = None
            self.max_timesteps = 12
        
        # Charger le modèle
        self.model = self._load_model()
        self.model.eval()
        self.model.to(self.device)
        
        print(f"✅ Modèle chargé depuis {model_path}")
        print(f"   Classes: {self.num_classes}")
        print(f"   Canaux: {self.num_channels} ({10} bandes + {self.num_channels - 10} indices)")
        print(f"   Device: {self.device}")
    
    def _load_model(self) -> torch.nn.Module:
        """Charge le modèle depuis le disque"""
        # Utiliser les métadonnées du modèle si disponibles
        num_channels = self.num_channels
        num_timesteps = self.max_timesteps
        
        if self.model_type == "transformer":
            model = TimeSeriesTransformer(
                num_classes=self.num_classes,
                num_bands=num_channels,  # Le modèle utilise num_bands mais accepte bandes+indices
                num_timesteps=num_timesteps,
                use_correlation=True,
            )
        elif self.model_type == "vit":
            model = TemporalViT(
                num_classes=self.num_classes,
                num_bands=num_channels,  # Le modèle utilise num_bands mais accepte bandes+indices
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
        indices_data: Optional[list] = None,
        max_timesteps: Optional[int] = None,
        target_size: Tuple[int, int] = (224, 224),
    ) -> torch.Tensor:
        """
        Prépare les données de bandes et indices pour la prédiction
        
        Args:
            bandes_data: Liste de dictionnaires avec:
                - 'nom_bande': str (B02, B03, etc.)
                - 'date_debut': date
                - 'fichier_path': str (chemin vers le fichier)
            indices_data: Liste de dictionnaires avec:
                - 'date_debut': date
                - 'fichier_path': str (chemin vers le fichier TIFF indices)
            max_timesteps: Nombre maximum de timesteps (None = utiliser self.max_timesteps)
            target_size: Taille cible des images (H, W)
        
        Returns:
            Tensor de shape (1, max_timesteps, num_channels, H, W)
        """
        if max_timesteps is None:
            max_timesteps = self.max_timesteps
        
        # Grouper par date
        bandes_by_date = {}
        for bande in bandes_data:
            date_key = str(bande['date_debut'])
            if date_key not in bandes_by_date:
                bandes_by_date[date_key] = {}
            
            file_path = bande.get('fichier_path')
            if file_path and os.path.exists(file_path):
                bandes_by_date[date_key][bande['nom_bande']] = file_path
        
        # Grouper les indices par date (facultatifs)
        indices_by_date = {}
        if self.use_indices and indices_data:
            for indice in indices_data:
                date_key = str(indice['date_debut'])
                file_path = indice.get('fichier_path')
                if file_path and os.path.exists(file_path):
                    indices_by_date[date_key] = file_path
        
        # Trier les dates
        dates = sorted(bandes_by_date.keys())[:max_timesteps]
        
        # Créer les arrays pour chaque timestep
        timesteps_list = []
        band_names = ['B02', 'B03', 'B04', 'B05', 'B06', 'B07', 'B08', 'B08A', 'B11', 'B12']
        
        for date_key in dates:
            channels_list = []
            
            # Charger les bandes brutes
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
                        channels_list.append(img_array)
                    except Exception as e:
                        print(f"⚠️ Erreur chargement bande {band_name} ({date_key}): {e}")
                        channels_list.append(np.zeros(target_size, dtype=np.float32))
                else:
                    # Remplir avec des zéros
                    channels_list.append(np.zeros(target_size, dtype=np.float32))
            
            # Charger les indices si le modèle les attend (même si non fournis, on remplit avec des zéros)
            if self.use_indices:
                indices_path = indices_by_date.get(date_key)
                indices_dict = None
                
                if indices_path and os.path.exists(indices_path):
                    try:
                        indices_dict = load_tiff_multiband(indices_path, target_size=target_size)
                    except Exception as e:
                        print(f"⚠️ Erreur chargement indices ({date_key}): {e}")
                        indices_dict = None
                
                # Si on a une liste d'indices spécifiée, utiliser cet ordre
                if self.indices_list:
                    for idx_name in self.indices_list:
                        if indices_dict and idx_name in indices_dict:
                            channels_list.append(indices_dict[idx_name])
                        else:
                            # Remplir avec des zéros si l'indice n'est pas disponible
                            channels_list.append(np.zeros(target_size, dtype=np.float32))
                elif indices_dict:
                    # Ordre alphabétique si pas de liste spécifiée
                    sorted_indices_names = sorted(indices_dict.keys())
                    for idx_name in sorted_indices_names:
                        channels_list.append(indices_dict[idx_name])
                else:
                    # Si aucun indice disponible et pas de liste spécifiée, 
                    # on doit quand même avoir le bon nombre de canaux
                    # On utilise le nombre attendu depuis les métadonnées
                    num_indices_expected = self.num_channels - 10  # 10 bandes brutes
                    if num_indices_expected > 0:
                        print(f"⚠️ Indices non disponibles pour {date_key}, remplissage avec des zéros ({num_indices_expected} indices)")
                        for _ in range(num_indices_expected):
                            channels_list.append(np.zeros(target_size, dtype=np.float32))
            
            # Vérifier que le nombre de canaux correspond à ce que le modèle attend
            num_channels_actual = len(channels_list)
            if num_channels_actual != self.num_channels:
                print(f"⚠️ Nombre de canaux incorrect pour {date_key}: {num_channels_actual} au lieu de {self.num_channels}")
                # Ajuster en ajoutant ou retirant des canaux
                if num_channels_actual < self.num_channels:
                    # Ajouter des canaux de zéros
                    for _ in range(self.num_channels - num_channels_actual):
                        channels_list.append(np.zeros(target_size, dtype=np.float32))
                else:
                    # Retirer les canaux en trop (ne devrait pas arriver)
                    channels_list = channels_list[:self.num_channels]
            
            # Stacker les canaux: (num_channels, H, W)
            timestep_array = np.stack(channels_list, axis=0)
            timesteps_list.append(timestep_array)
        
        # Si aucun timestep, créer un array vide
        if not timesteps_list:
            num_channels = self.num_channels
            timesteps_list.append(np.zeros((num_channels, *target_size), dtype=np.float32))
        
        # Stacker tous les timesteps: (T, num_channels, H, W)
        temporal_data = np.stack(timesteps_list, axis=0)
        
        # Vérifier que le nombre de canaux est correct
        if temporal_data.shape[1] != self.num_channels:
            print(f"⚠️ Ajustement du nombre de canaux: {temporal_data.shape[1]} -> {self.num_channels}")
            if temporal_data.shape[1] < self.num_channels:
                # Ajouter des canaux de zéros
                padding_channels = np.zeros(
                    (temporal_data.shape[0], self.num_channels - temporal_data.shape[1], *target_size),
                    dtype=np.float32
                )
                temporal_data = np.concatenate([temporal_data, padding_channels], axis=1)
            else:
                # Retirer les canaux en trop
                temporal_data = temporal_data[:, :self.num_channels, :, :]
        
        # Padding si nécessaire pour atteindre max_timesteps
        if temporal_data.shape[0] < max_timesteps:
            num_channels = temporal_data.shape[1]
            padding = np.zeros(
                (max_timesteps - temporal_data.shape[0], num_channels, *target_size),
                dtype=np.float32
            )
            temporal_data = np.concatenate([temporal_data, padding], axis=0)
        
        # Convertir en tensor et ajouter dimension batch
        temporal_data = torch.from_numpy(temporal_data).float()
        temporal_data = temporal_data.unsqueeze(0)  # (1, T, channels, H, W)
        
        return temporal_data
    
    def predict(
        self,
        bandes_data: list,
        indices_data: Optional[list] = None,
        return_proba: bool = True,
    ) -> Dict:
        """
        Prédit la culture à partir des bandes Sentinel et indices
        
        Args:
            bandes_data: Liste de dictionnaires avec les données des bandes
            indices_data: Liste de dictionnaires avec les données des indices (optionnel)
            return_proba: Si True, retourne aussi les probabilités
        
        Returns:
            Dictionnaire avec:
                - 'culture': str (libellé de la culture prédite)
                - 'code_culture': str (code de la culture, si disponible)
                - 'confiance': float (probabilité de la classe prédite)
                - 'probabilites': dict (toutes les probabilités si return_proba=True)
        """
        # Préparer les données
        temporal_data = self.prepare_bandes_data(bandes_data, indices_data)
        temporal_data = temporal_data.to(self.device)
        
        # Prédiction
        with torch.no_grad():
            logits = self.model(temporal_data)
            probs = torch.softmax(logits, dim=-1)
            
            # Récupérer la classe prédite
            predicted_idx = torch.argmax(probs, dim=-1).item()
            predicted_label = self.idx_to_label.get(predicted_idx, "UNKNOWN")
            confidence = probs[0, predicted_idx].item()
            
            # Logs de débogage
            print(f"🔍 Prédiction ML:")
            print(f"   Shape input: {temporal_data.shape}")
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
    
    def predict_from_analyse(self, analyse) -> Dict:
        """
        Prédit la culture à partir d'une AnalyseCulture Django
        
        Args:
            analyse: Instance d'AnalyseCulture avec des bandes et indices associés
        
        Returns:
            Dictionnaire avec la prédiction
        """
        # Récupérer les bandes
        bandes = analyse.bandes.all().order_by('date_debut', 'nom_bande')
        
        if bandes.count() == 0:
            raise ValueError(f"L'analyse {analyse.id} n'a pas de bandes Sentinel")
        
        # Préparer les données des bandes
        bandes_data = []
        for bande in bandes:
            if bande.fichier:
                try:
                    file_path = bande.fichier.path
                    if os.path.exists(file_path):
                        bandes_data.append({
                            'nom_bande': bande.nom_bande,
                            'date_debut': bande.date_debut,
                            'fichier_path': file_path,
                        })
                except Exception as e:
                    print(f"⚠️ Erreur accès fichier bande {bande.id}: {e}")
                    continue
        
        if not bandes_data:
            raise ValueError(f"Aucune bande accessible pour l'analyse {analyse.id}")
        
        # Récupérer les indices si activés (facultatifs)
        indices_data = None
        if self.use_indices:
            from api.models import IndiceSentinel
            indices = analyse.indices.all().order_by('date_debut')
            if indices.exists():
                indices_data = []
                for indice in indices:
                    if indice.fichier:
                        try:
                            file_path = indice.fichier.path
                            if os.path.exists(file_path):
                                indices_data.append({
                                    'date_debut': indice.date_debut,
                                    'fichier_path': file_path,
                                })
                        except Exception as e:
                            print(f"⚠️ Erreur accès fichier indice {indice.id}: {e}")
                            continue
                if not indices_data:
                    print(f"⚠️ Aucun indice accessible pour l'analyse {analyse.id}, utilisation des bandes brutes uniquement (indices remplis avec zéros)")
            else:
                print(f"⚠️ Aucun indice disponible pour l'analyse {analyse.id}, utilisation des bandes brutes uniquement (indices remplis avec zéros)")
        
        # Faire la prédiction avec les probabilités
        import sys
        result = self.predict(bandes_data, indices_data, return_proba=True)
        print(f"🔍 predict_from_analyse - Probabilités retournées: {result.get('probabilites', {})}", flush=True)
        print(f"🔍 predict_from_analyse - Nombre de probabilités: {len(result.get('probabilites', {}))}", flush=True)
        sys.stdout.flush()
        return result

