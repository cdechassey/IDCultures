"""
Extraction de features avec des modèles pré-entraînés Hugging Face
Utile pour créer des features avant classification avec Random Forest/XGBoost
"""
import torch
import torch.nn as nn
from transformers import ViTModel, AutoImageProcessor
from typing import List, Optional
import numpy as np


class SentinelFeatureExtractor:
    """
    Extrait des features à partir d'images Sentinel-2
    en utilisant des modèles pré-entraînés Hugging Face
    """
    
    def __init__(
        self,
        model_name: str = "google/vit-base-patch16-224",
        device: str = "cuda" if torch.cuda.is_available() else "cpu",
    ):
        self.device = device
        self.model_name = model_name
        
        # Charger le modèle ViT pré-entraîné
        self.model = ViTModel.from_pretrained(model_name)
        self.model.to(device)
        self.model.eval()
        
        # Charger le processeur d'images
        self.processor = AutoImageProcessor.from_pretrained(model_name)
        
    def extract_features(
        self,
        images: np.ndarray,
        batch_size: int = 32,
    ) -> np.ndarray:
        """
        Extrait des features à partir d'images Sentinel-2
        
        Args:
            images: Array numpy de shape (N, num_bands, H, W) ou (N, H, W, num_bands)
            batch_size: Taille des batches pour le traitement
        
        Returns:
            Features de shape (N, hidden_dim) où hidden_dim=768 pour ViT-base
        """
        # Normaliser le format
        if len(images.shape) == 4:
            if images.shape[-1] == 12:  # (N, H, W, bands)
                images = np.transpose(images, (0, 3, 1, 2))  # -> (N, bands, H, W)
        
        # Adapter les bandes (12 -> 3 canaux RGB)
        # Stratégie: utiliser B04 (Red), B03 (Green), B02 (Blue) pour RGB
        if images.shape[1] == 12:
            rgb_images = np.stack([
                images[:, 3, :, :],  # B04 (Red)
                images[:, 2, :, :],  # B03 (Green)
                images[:, 1, :, :],  # B02 (Blue)
            ], axis=1)  # (N, 3, H, W)
        else:
            rgb_images = images
        
        # Normaliser et redimensionner pour le ViT
        features_list = []
        
        with torch.no_grad():
            for i in range(0, len(rgb_images), batch_size):
                batch = rgb_images[i:i+batch_size]
                
                # Convertir en tensor et normaliser
                batch_tensor = torch.from_numpy(batch).float()
                
                # Redimensionner à 224x224 si nécessaire
                if batch_tensor.shape[-1] != 224:
                    batch_tensor = nn.functional.interpolate(
                        batch_tensor,
                        size=(224, 224),
                        mode='bilinear',
                        align_corners=False
                    )
                
                # Normaliser selon ImageNet
                mean = torch.tensor([0.485, 0.456, 0.406]).view(1, 3, 1, 1)
                std = torch.tensor([0.229, 0.224, 0.225]).view(1, 3, 1, 1)
                batch_tensor = (batch_tensor / 255.0 - mean) / std
                
                batch_tensor = batch_tensor.to(self.device)
                
                # Extraire les features
                outputs = self.model(pixel_values=batch_tensor)
                # Utiliser le [CLS] token
                cls_features = outputs.last_hidden_state[:, 0]  # (batch, 768)
                
                features_list.append(cls_features.cpu().numpy())
        
        return np.concatenate(features_list, axis=0)
    
    def extract_temporal_features(
        self,
        temporal_images: np.ndarray,
        aggregation: str = "mean",
    ) -> np.ndarray:
        """
        Extrait des features pour une série temporelle d'images
        
        Args:
            temporal_images: Array de shape (N, T, bands, H, W) ou (N, T, H, W, bands)
            aggregation: Comment agréger les features temporelles ("mean", "max", "last", "concat")
        
        Returns:
            Features de shape (N, feature_dim)
        """
        N, T = temporal_images.shape[:2]
        
        # Extraire les features pour chaque timestep
        all_features = []
        for t in range(T):
            timestep_images = temporal_images[:, t]
            features = self.extract_features(timestep_images)
            all_features.append(features)
        
        # Agréger selon la stratégie
        if aggregation == "mean":
            return np.mean(all_features, axis=0)
        elif aggregation == "max":
            return np.max(all_features, axis=0)
        elif aggregation == "last":
            return all_features[-1]
        elif aggregation == "concat":
            return np.concatenate(all_features, axis=1)
        else:
            raise ValueError(f"Unknown aggregation: {aggregation}")


def extract_features_for_training(
    parcelles_data: List[dict],
    model_name: str = "google/vit-base-patch16-224",
    batch_size: int = 32,
) -> tuple:
    """
    Extrait des features pour toutes les parcelles en utilisant un modèle pré-entraîné
    
    Args:
        parcelles_data: Liste de dictionnaires avec les données des parcelles
            Chaque dict doit contenir:
            - 'bandes': array numpy des bandes (T, bands, H, W)
            - 'label': code_culture ou libelle_culture
        model_name: Nom du modèle Hugging Face à utiliser
        batch_size: Taille des batches
    
    Returns:
        Tuple (features, labels) où:
        - features: array numpy (N, feature_dim)
        - labels: array numpy (N,) avec les labels
    """
    extractor = SentinelFeatureExtractor(model_name=model_name)
    
    features_list = []
    labels_list = []
    
    for parcelle in parcelles_data:
        bandes = parcelle['bandes']
        label = parcelle['label']
        
        # Extraire les features temporelles
        features = extractor.extract_temporal_features(
            bandes.unsqueeze(0),  # Ajouter dimension batch
            aggregation="mean"
        )
        
        features_list.append(features[0])  # Retirer dimension batch
        labels_list.append(label)
    
    return np.array(features_list), np.array(labels_list)





















