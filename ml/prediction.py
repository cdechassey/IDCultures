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
        # On utilise les valeurs par défaut du modèle
        num_bands = 10  # B02, B03, B04, B05, B06, B07, B08, B08A, B11, B12
        num_timesteps = 12  # Valeur par défaut
        
        if self.model_type == "transformer":
            model = TimeSeriesTransformer(
                num_classes=self.num_classes,
                num_bands=num_bands,
                num_timesteps=num_timesteps,
                use_correlation=True,
            )
        elif self.model_type == "vit":
            model = TemporalViT(
                num_classes=self.num_classes,
                num_bands=num_bands,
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
        max_timesteps: int = 12,
        target_size: Tuple[int, int] = (224, 224),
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
            timestep_bandes = []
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
                        timestep_bandes.append(img_array)
                    except Exception as e:
                        print(f"⚠️ Erreur chargement bande {band_name} ({date_key}): {e}")
                        timestep_bandes.append(np.zeros(target_size, dtype=np.float32))
                else:
                    # Remplir avec des zéros
                    timestep_bandes.append(np.zeros(target_size, dtype=np.float32))
            
            # Stacker les bandes: (num_bands, H, W)
            timestep_array = np.stack(timestep_bandes, axis=0)
            timesteps_list.append(timestep_array)
        
        # Si aucun timestep, créer un array vide
        if not timesteps_list:
            timesteps_list.append(np.zeros((len(band_names), *target_size), dtype=np.float32))
        
        # Stacker tous les timesteps: (T, num_bands, H, W)
        temporal_bandes = np.stack(timesteps_list, axis=0)
        
        # Padding si nécessaire pour atteindre max_timesteps
        if temporal_bandes.shape[0] < max_timesteps:
            padding = np.zeros(
                (max_timesteps - temporal_bandes.shape[0], len(band_names), *target_size),
                dtype=np.float32
            )
            temporal_bandes = np.concatenate([temporal_bandes, padding], axis=0)
        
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
        # Préparer les données
        temporal_bandes = self.prepare_bandes_data(bandes_data)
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
    
    def predict_from_analyse(self, analyse) -> Dict:
        """
        Prédit la culture à partir d'une AnalyseCulture Django
        
        Args:
            analyse: Instance d'AnalyseCulture avec des bandes associées
        
        Returns:
            Dictionnaire avec la prédiction
        """
        # Récupérer les bandes
        bandes = analyse.bandes.all().order_by('date_debut', 'nom_bande')
        
        if bandes.count() == 0:
            raise ValueError(f"L'analyse {analyse.id} n'a pas de bandes Sentinel")
        
        # Préparer les données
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
        
        # Faire la prédiction avec les probabilités
        import sys
        result = self.predict(bandes_data, return_proba=True)
        print(f"🔍 predict_from_analyse - Probabilités retournées: {result.get('probabilites', {})}", flush=True)
        print(f"🔍 predict_from_analyse - Nombre de probabilités: {len(result.get('probabilites', {}))}", flush=True)
        sys.stdout.flush()
        return result

