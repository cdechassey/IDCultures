"""
Vision Transformer adapté pour les séries temporelles multi-bandes Sentinel-2
Utilise un modèle ViT pré-entraîné de Hugging Face comme backbone
"""
import torch
import torch.nn as nn
from transformers import ViTModel, ViTConfig
from typing import Optional, Dict


class TemporalViT(nn.Module):
    """
    Vision Transformer adapté pour la classification temporelle de cultures
    
    Architecture:
    1. ViT pré-entraîné (google/vit-base-patch16-224) pour chaque timestep
    2. LSTM/Transformer pour capturer les dépendances temporelles
    3. Classifier final pour les probabilités par culture
    """
    
    def __init__(
        self,
        num_classes: int,
        num_bands: int = 12,  # Nombre de bandes Sentinel-2
        num_timesteps: int = 20,  # Nombre de dates dans la série temporelle
        vit_model_name: str = "google/vit-base-patch16-224",
        hidden_dim: int = 768,
        use_pretrained: bool = True,
        freeze_backbone: bool = False,
    ):
        super().__init__()
        
        self.num_classes = num_classes
        self.num_bands = num_bands
        self.num_timesteps = num_timesteps
        self.hidden_dim = hidden_dim
        
        # Charger le ViT pré-entraîné depuis Hugging Face
        if use_pretrained:
            self.vit_backbone = ViTModel.from_pretrained(vit_model_name)
        else:
            config = ViTConfig.from_pretrained(vit_model_name)
            self.vit_backbone = ViTModel(config)
        
        # Geler le backbone si nécessaire (transfer learning)
        if freeze_backbone:
            for param in self.vit_backbone.parameters():
                param.requires_grad = False
        
        # Adapter l'entrée pour accepter 12 bandes au lieu de 3 (RGB)
        # Le ViT standard attend 3 canaux, on va dupliquer/adapter
        self.band_adapter = nn.Conv2d(
            num_bands, 3, kernel_size=1
        )  # Réduire 12 bandes à 3 canaux
        
        # LSTM pour capturer les dépendances temporelles
        self.temporal_encoder = nn.LSTM(
            input_size=hidden_dim,
            hidden_size=hidden_dim,
            num_layers=2,
            batch_first=True,
            dropout=0.1,
            bidirectional=True
        )
        
        # Classifier final
        self.classifier = nn.Sequential(
            nn.Linear(hidden_dim * 2, hidden_dim),  # *2 car bidirectional
            nn.ReLU(),
            nn.Dropout(0.3),
            nn.Linear(hidden_dim, hidden_dim // 2),
            nn.ReLU(),
            nn.Dropout(0.2),
            nn.Linear(hidden_dim // 2, num_classes)
        )
        
    def forward(self, x: torch.Tensor) -> torch.Tensor:
        """
        Forward pass
        
        Args:
            x: Tensor de shape (batch_size, num_timesteps, num_bands, height, width)
        
        Returns:
            Logits de shape (batch_size, num_classes)
        """
        batch_size, num_timesteps, num_bands, height, width = x.shape
        
        # Traiter chaque timestep avec le ViT
        temporal_features = []
        
        for t in range(num_timesteps):
            # Extraire les bandes pour ce timestep
            timestep_data = x[:, t, :, :, :]  # (batch, bands, H, W)
            
            # Adapter les bandes pour le ViT (12 -> 3 canaux)
            adapted = self.band_adapter(timestep_data)  # (batch, 3, H, W)
            
            # Le ViT attend des images de taille 224x224
            # On resize si nécessaire
            if height != 224 or width != 224:
                adapted = nn.functional.interpolate(
                    adapted, size=(224, 224), mode='bilinear', align_corners=False
                )
            
            # Passer dans le ViT
            with torch.set_grad_enabled(not self.freeze_backbone):
                vit_output = self.vit_backbone(pixel_values=adapted)
                # Utiliser le [CLS] token comme représentation globale
                cls_token = vit_output.last_hidden_state[:, 0]  # (batch, hidden_dim)
            
            temporal_features.append(cls_token)
        
        # Stacker les features temporelles
        temporal_features = torch.stack(temporal_features, dim=1)  # (batch, timesteps, hidden_dim)
        
        # Encoder temporel avec LSTM
        lstm_out, _ = self.temporal_encoder(temporal_features)
        # Prendre le dernier timestep
        final_features = lstm_out[:, -1, :]  # (batch, hidden_dim * 2)
        
        # Classification finale
        logits = self.classifier(final_features)
        
        return logits
    
    def predict_proba(self, x: torch.Tensor) -> torch.Tensor:
        """Retourne les probabilités au lieu des logits"""
        with torch.no_grad():
            logits = self.forward(x)
            return torch.softmax(logits, dim=-1)


def create_temporal_vit_from_hub(
    num_classes: int,
    model_name: str = "google/vit-base-patch16-224",
    hub_repo: Optional[str] = None,
) -> TemporalViT:
    """
    Crée un modèle TemporalViT en chargeant depuis le Hub Hugging Face
    
    Args:
        num_classes: Nombre de classes de cultures
        model_name: Nom du modèle ViT à utiliser
        hub_repo: Nom du repo sur le Hub (optionnel, pour charger un modèle fine-tuné)
    
    Returns:
        Modèle TemporalViT
    """
    if hub_repo:
        # Charger depuis votre repo sur le Hub
        from huggingface_hub import hf_hub_download
        # Ici vous pouvez charger des poids pré-entraînés depuis votre repo
        model = TemporalViT(num_classes=num_classes, use_pretrained=False)
        # model.load_state_dict(torch.load(hf_hub_download(...)))
        return model
    else:
        # Créer un nouveau modèle avec ViT pré-entraîné
        return TemporalViT(num_classes=num_classes, use_pretrained=True)





















