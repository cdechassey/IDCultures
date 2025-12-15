"""
Trainer utilisant Hugging Face pour l'entraînement
Compatible avec les modèles Transformers
"""
import torch
from torch.utils.data import DataLoader
from transformers import Trainer, TrainingArguments
from transformers import EarlyStoppingCallback
from typing import Dict, Optional
import os
from huggingface_hub import HfApi, login


class CultureTrainer:
    """
    Trainer pour l'entraînement de modèles de classification de cultures
    Utilise les outils Hugging Face (Trainer, TrainingArguments)
    """
    
    def __init__(
        self,
        model: torch.nn.Module,
        train_dataset,
        val_dataset,
        num_classes: int,
        output_dir: str = "./models/checkpoints",
        hub_repo: Optional[str] = None,
        hub_token: Optional[str] = None,
    ):
        """
        Args:
            model: Modèle PyTorch à entraîner
            train_dataset: Dataset d'entraînement
            val_dataset: Dataset de validation
            num_classes: Nombre de classes
            output_dir: Répertoire pour sauvegarder les checkpoints
            hub_repo: Nom du repo Hugging Face (ex: "username/idcultures-model")
            hub_token: Token Hugging Face (optionnel, peut être dans env)
        """
        self.model = model
        self.train_dataset = train_dataset
        self.val_dataset = val_dataset
        self.num_classes = num_classes
        self.output_dir = output_dir
        self.hub_repo = hub_repo
        
        # Se connecter au Hub si nécessaire
        if hub_repo and hub_token:
            login(token=hub_token)
        elif hub_repo:
            # Essayer de se connecter avec le token dans l'environnement
            try:
                login()
            except:
                print("⚠️ Token Hugging Face non trouvé. Upload au Hub désactivé.")
                self.hub_repo = None
        
        # Créer le répertoire de sortie
        os.makedirs(output_dir, exist_ok=True)
    
    def train(
        self,
        num_epochs: int = 10,
        batch_size: int = 16,
        learning_rate: float = 2e-5,
        weight_decay: float = 0.01,
        warmup_steps: int = 500,
        save_steps: int = 500,
        eval_steps: int = 500,
        logging_steps: int = 100,
        fp16: bool = True,
        push_to_hub: bool = False,
    ):
        """
        Lance l'entraînement avec les arguments Hugging Face
        
        Args:
            num_epochs: Nombre d'époques
            batch_size: Taille des batches
            learning_rate: Taux d'apprentissage
            weight_decay: Déclin du poids (L2 regularization)
            warmup_steps: Nombre de steps pour le warmup
            save_steps: Sauvegarder tous les N steps
            eval_steps: Évaluer tous les N steps
            logging_steps: Logger tous les N steps
            fp16: Utiliser la précision mixte (plus rapide)
            push_to_hub: Upload automatique au Hub après entraînement
        """
        
        # Arguments d'entraînement Hugging Face
        training_args = TrainingArguments(
            output_dir=self.output_dir,
            num_train_epochs=num_epochs,
            per_device_train_batch_size=batch_size,
            per_device_eval_batch_size=batch_size,
            learning_rate=learning_rate,
            weight_decay=weight_decay,
            warmup_steps=warmup_steps,
            logging_dir=f"{self.output_dir}/logs",
            logging_steps=logging_steps,
            eval_strategy="steps",
            eval_steps=eval_steps,
            save_steps=save_steps,
            save_total_limit=3,  # Garder seulement les 3 derniers checkpoints
            load_best_model_at_end=True,
            metric_for_best_model="eval_loss",
            greater_is_better=False,
            fp16=fp16,
            push_to_hub=push_to_hub and self.hub_repo is not None,
            hub_model_id=self.hub_repo if push_to_hub else None,
            report_to="none",  # Désactiver wandb/tensorboard par défaut
        )
        
        # Créer le trainer Hugging Face
        trainer = Trainer(
            model=self.model,
            args=training_args,
            train_dataset=self.train_dataset,
            eval_dataset=self.val_dataset,
            callbacks=[EarlyStoppingCallback(early_stopping_patience=3)],
        )
        
        # Lancer l'entraînement
        print(f"🚀 Démarrage de l'entraînement...")
        print(f"   - Modèle: {type(self.model).__name__}")
        print(f"   - Dataset train: {len(self.train_dataset)} échantillons")
        print(f"   - Dataset val: {len(self.val_dataset)} échantillons")
        print(f"   - Epochs: {num_epochs}")
        print(f"   - Batch size: {batch_size}")
        print(f"   - Learning rate: {learning_rate}")
        
        trainer.train()
        
        # Sauvegarder le modèle final
        final_model_path = os.path.join(self.output_dir, "final_model")
        trainer.save_model(final_model_path)
        print(f"✅ Modèle sauvegardé dans {final_model_path}")
        
        # Upload au Hub si demandé
        if push_to_hub and self.hub_repo:
            print(f"📤 Upload du modèle vers {self.hub_repo}...")
            trainer.push_to_hub()
            print(f"✅ Modèle uploadé avec succès!")
        
        return trainer


def upload_model_to_hub(
    model_path: str,
    repo_name: str,
    token: Optional[str] = None,
    private: bool = False,
):
    """
    Upload un modèle entraîné vers le Hub Hugging Face
    
    Args:
        model_path: Chemin vers le modèle sauvegardé
        repo_name: Nom du repo (ex: "username/idcultures-model")
        token: Token Hugging Face (optionnel)
        private: Si True, le repo sera privé
    """
    from huggingface_hub import HfApi, create_repo
    
    api = HfApi(token=token)
    
    # Créer le repo s'il n'existe pas
    try:
        create_repo(repo_name, token=token, private=private, exist_ok=True)
    except:
        pass
    
    # Upload les fichiers
    api.upload_folder(
        folder_path=model_path,
        repo_id=repo_name,
        token=token,
    )
    
    print(f"✅ Modèle uploadé vers https://huggingface.co/{repo_name}")





















