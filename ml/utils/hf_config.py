"""
Configuration pour Hugging Face
"""
import os
from typing import Optional


class HFConfig:
    """Configuration pour l'utilisation de Hugging Face"""
    
    # Token Hugging Face (à mettre dans les variables d'environnement)
    HF_TOKEN = os.getenv("HUGGINGFACE_TOKEN", None)
    
    # Nom du repo sur le Hub pour vos modèles
    HUB_REPO_MODEL = os.getenv("HF_HUB_REPO_MODEL", "your-username/idcultures-model")
    
    # Nom du repo pour vos datasets
    HUB_REPO_DATASET = os.getenv("HF_HUB_REPO_DATASET", "your-username/idcultures-dataset")
    
    # Modèles pré-entraînés à utiliser
    DEFAULT_VIT_MODEL = "google/vit-base-patch16-224"
    DEFAULT_TRANSFORMER_MODEL = "microsoft/time-series-transformer"
    
    @classmethod
    def get_token(cls) -> Optional[str]:
        """Récupère le token Hugging Face depuis l'environnement"""
        return cls.HF_TOKEN
    
    @classmethod
    def setup_token(cls, token: str):
        """Configure le token Hugging Face"""
        os.environ["HUGGINGFACE_TOKEN"] = token
        cls.HF_TOKEN = token





















