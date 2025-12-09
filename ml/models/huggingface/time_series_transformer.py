"""
Transformer pour séries temporelles multi-bandes
Utilise l'architecture Transformer de Hugging Face
"""
import torch
import torch.nn as nn
from transformers import AutoModel, AutoConfig
from typing import Optional


class TimeSeriesTransformer(nn.Module):
    """
    Transformer adapté pour les séries temporelles de bandes Sentinel-2
    Capture les corrélations temporelles entre toutes les bandes
    
    Architecture:
    1. Extraction de features spatiales par timestep
    2. Calcul de corrélations temporelles entre bandes
    3. Embedding des bandes spectrales avec corrélations
    4. Positional encoding temporel
    5. Transformer encoder (attention multi-head)
    6. Classifier pour les probabilités par culture
    """
    
    def __init__(
        self,
        num_classes: int,
        num_bands: int = 10,
        num_timesteps: int = 20,
        d_model: int = 256,
        nhead: int = 8,
        num_layers: int = 4,
        dim_feedforward: int = 1024,
        dropout: float = 0.1,
        use_correlation: bool = True,
    ):
        super().__init__()
        
        self.num_classes = num_classes
        self.num_bands = num_bands
        self.num_timesteps = num_timesteps
        self.d_model = d_model
        self.use_correlation = use_correlation
        
        # Convolution pour extraire des features spatiales par timestep
        # Si l'entrée est spatiale (H, W), on extrait des features
        self.spatial_encoder = nn.Sequential(
            nn.Conv2d(num_bands, 32, kernel_size=3, padding=1),
            nn.ReLU(),
            nn.Conv2d(32, 64, kernel_size=3, padding=1),
            nn.ReLU(),
            nn.AdaptiveAvgPool2d((1, 1)),  # Global average pooling
            nn.Flatten(),
            nn.Linear(64, num_bands)  # Retour à num_bands pour compatibilité
        )
        
        # Embedding pour chaque bande (pour capturer les patterns spécifiques)
        self.band_embeddings = nn.Embedding(num_bands, d_model // 4)
        
        # Module pour calculer les corrélations temporelles entre bandes
        if use_correlation:
            # Module pour calculer les corrélations croisées temporelles
            self.correlation_module = nn.Sequential(
                nn.Linear(num_bands * num_bands, d_model // 2),  # Matrice de corrélation aplatie
                nn.ReLU(),
                nn.Linear(d_model // 2, d_model // 4),
            )
        else:
            self.correlation_module = None
        
        # Embedding des bandes spectrales
        # Input: valeurs des bandes + embedding de bande (d_model//4)
        # + éventuelles features de corrélation (d_model//4)
        input_dim = num_bands + (d_model // 4) + (d_model // 4 if use_correlation else 0)
        self.band_embedding = nn.Linear(input_dim, d_model)
        
        # Positional encoding pour les timesteps
        self.pos_encoding = nn.Parameter(
            torch.randn(num_timesteps, d_model)
        )
        
        # Transformer encoder
        encoder_layer = nn.TransformerEncoderLayer(
            d_model=d_model,
            nhead=nhead,
            dim_feedforward=dim_feedforward,
            dropout=dropout,
            batch_first=True
        )
        self.transformer = nn.TransformerEncoder(
            encoder_layer,
            num_layers=num_layers
        )
        
        # Classifier final
        self.classifier = nn.Sequential(
            nn.Linear(d_model, d_model // 2),
            nn.ReLU(),
            nn.Dropout(dropout),
            nn.Linear(d_model // 2, num_classes)
        )
        
    def compute_temporal_correlations(self, x: torch.Tensor) -> torch.Tensor:
        """
        Calcule les corrélations temporelles entre toutes les bandes
        
        Args:
            x: Tensor de shape (batch, timesteps, bands)
        
        Returns:
            Features de corrélation de shape (batch, d_model // 4)
        """
        batch_size, num_timesteps, num_bands = x.shape
        
        # Calculer la matrice de corrélation pour chaque paire de bandes
        # x: (batch, timesteps, bands)
        # Transposer pour avoir (batch, bands, timesteps)
        x_t = x.transpose(1, 2)  # (batch, bands, timesteps)
        
        # Normaliser pour calculer les corrélations
        x_mean = x_t.mean(dim=2, keepdim=True)  # (batch, bands, 1)
        x_std = x_t.std(dim=2, keepdim=True) + 1e-8  # (batch, bands, 1)
        x_norm = (x_t - x_mean) / x_std  # (batch, bands, timesteps)
        
        # Calculer la matrice de corrélation: corr[i,j] = corrélation entre bande i et bande j
        # x_norm: (batch, bands, timesteps)
        # Matrice de corrélation: (batch, bands, bands)
        correlation_matrix = torch.bmm(x_norm, x_norm.transpose(1, 2)) / num_timesteps
        
        # Aplatir la matrice de corrélation
        correlation_flat = correlation_matrix.flatten(start_dim=1)  # (batch, bands * bands)
        
        # Passer dans le module de corrélation
        correlation_features = self.correlation_module(correlation_flat)  # (batch, d_model // 4)
        
        return correlation_features
    
    def forward(self, x: torch.Tensor) -> torch.Tensor:
        """
        Forward pass
        
        Args:
            x: Tensor de shape (batch_size, num_timesteps, num_bands, height, width)
               ou (batch_size, num_timesteps, num_bands)
        
        Returns:
            Logits de shape (batch_size, num_classes)
        """
        batch_size = x.shape[0]
        
        if len(x.shape) == 5:
            # Cas spatial: (batch, timesteps, bands, H, W)
            # Extraire des features spatiales pour chaque timestep
            batch_size, num_timesteps, num_bands, height, width = x.shape
            
            # Reshape pour la convolution: (batch * timesteps, bands, H, W)
            x_reshaped = x.view(batch_size * num_timesteps, num_bands, height, width)
            
            # Extraire les features spatiales
            spatial_features = self.spatial_encoder(x_reshaped)  # (batch * timesteps, bands)
            
            # Reshape: (batch, timesteps, bands)
            x = spatial_features.view(batch_size, num_timesteps, num_bands)
        
        # x est maintenant (batch, timesteps, bands)
        batch_size, num_timesteps, num_bands = x.shape
        
        # Calculer les corrélations temporelles si activé
        correlation_features = None
        if self.use_correlation and self.correlation_module is not None:
            correlation_features = self.compute_temporal_correlations(x)  # (batch, d_model // 4)
        
        # Préparer l'input pour l'embedding
        # Pour chaque timestep, on a les valeurs des bandes
        # On peut ajouter les embeddings de bande et les corrélations
        
        # Embedding des bandes (indices 0 à num_bands-1)
        band_indices = torch.arange(num_bands, device=x.device).unsqueeze(0).unsqueeze(0)
        band_indices = band_indices.expand(batch_size, num_timesteps, -1)  # (batch, timesteps, bands)
        band_embeds = self.band_embeddings(band_indices)  # (batch, timesteps, bands, d_model // 4)
        # Moyenner sur les bandes pour avoir (batch, timesteps, d_model // 4)
        band_embeds = band_embeds.mean(dim=2)
        
        # Concaténer les valeurs des bandes avec les embeddings
        if correlation_features is not None:
            # Étendre les corrélations pour chaque timestep
            correlation_expanded = correlation_features.unsqueeze(1).expand(-1, num_timesteps, -1)
            # Concaténer: valeurs des bandes + embeddings de bande + corrélations
            x_enhanced = torch.cat([
                x,  # (batch, timesteps, bands)
                band_embeds,  # (batch, timesteps, d_model // 4)
                correlation_expanded,  # (batch, timesteps, d_model // 4)
            ], dim=-1)  # (batch, timesteps, bands + d_model // 4 + d_model // 4)
        else:
            x_enhanced = torch.cat([x, band_embeds], dim=-1)
        
        # Embedding final
        embedded = self.band_embedding(x_enhanced)  # (batch, timesteps, d_model)
        
        # Ajouter positional encoding
        embedded = embedded + self.pos_encoding.unsqueeze(0)
        
        # Transformer encoder
        encoded = self.transformer(embedded)  # (batch, timesteps, d_model)
        
        # Pooling: moyenner sur tous les timesteps
        pooled = encoded.mean(dim=1)  # (batch, d_model)
        
        # Classification
        logits = self.classifier(pooled)
        
        return logits
    
    def predict_proba(self, x: torch.Tensor) -> torch.Tensor:
        """Retourne les probabilités"""
        with torch.no_grad():
            logits = self.forward(x)
            return torch.softmax(logits, dim=-1)


class SentinelTransformer(nn.Module):
    """
    Utilise un modèle Transformer pré-entraîné de Hugging Face
    comme backbone pour les séries temporelles
    """
    
    def __init__(
        self,
        num_classes: int,
        num_bands: int = 12,
        num_timesteps: int = 20,
        model_name: str = "microsoft/time-series-transformer",
        use_pretrained: bool = True,
    ):
        super().__init__()
        
        self.num_classes = num_classes
        
        # Adapter l'entrée pour le modèle
        self.input_projection = nn.Linear(num_bands, 512)
        
        # Charger le modèle pré-entraîné (si disponible)
        # Sinon créer un transformer standard
        try:
            if use_pretrained:
                self.backbone = AutoModel.from_pretrained(model_name)
            else:
                config = AutoConfig.from_pretrained(model_name)
                self.backbone = AutoModel.from_config(config)
        except:
            # Fallback vers un transformer standard
            from transformers import BertConfig, BertModel
            config = BertConfig(
                vocab_size=1,
                hidden_size=512,
                num_hidden_layers=4,
                num_attention_heads=8
            )
            self.backbone = BertModel(config)
        
        # Classifier
        hidden_size = self.backbone.config.hidden_size
        self.classifier = nn.Linear(hidden_size, num_classes)
        
    def forward(self, x: torch.Tensor) -> torch.Tensor:
        """
        Args:
            x: (batch, timesteps, bands)
        """
        # Projeter l'entrée
        x_proj = self.input_projection(x)  # (batch, timesteps, 512)
        
        # Passer dans le backbone
        # Le transformer attend des tokens, on traite chaque timestep comme un token
        outputs = self.backbone(inputs_embeds=x_proj)
        
        # Utiliser le [CLS] token ou moyenner
        pooled = outputs.last_hidden_state.mean(dim=1)
        
        # Classification
        logits = self.classifier(pooled)
        
        return logits

