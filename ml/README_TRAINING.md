# Guide d'apprentissage pour IDCultures

## Vue d'ensemble

Ce guide explique comment entraîner un modèle de classification de cultures à partir des données Sentinel-2 en utilisant HuggingFace.

## Structure des données

### Source de vérité : RPG (Registre Parcellaire Graphique)

Les données labélisées proviennent du modèle `TelepacParcelle` qui contient :
- `code_parcelle` : Identifiant unique de la parcelle
- `annee` : Année de la déclaration
- `code_culture` : Code de la culture
- `libelle_culture` : Libellé de la culture (label utilisé pour l'apprentissage)

**Important** : La culture est définie par la combinaison **parcelle + année**. Une même parcelle peut avoir différentes cultures selon les années.

### Structure des données d'apprentissage

- `AnalyseCulture` : Analyse liée à une parcelle RPG et une année
  - Doit avoir une `parcelle` (ForeignKey vers TelepacParcelle)
  - Doit avoir des `bandes` (BandeSentinel) avec les données Sentinel-2
  
- `BandeSentinel` : Bande spectrale Sentinel-2 pour une analyse
  - `nom_bande` : B02, B03, B04, B05, B06, B07, B08, B08A, B11, B12
  - `date_debut`, `date_fin` : Période de la bande
  - `fichier` : Fichier image de la bande

## Utilisation du script d'apprentissage

### Prérequis

1. Installer les dépendances :
```bash
pip install -r requirements.txt
```

2. Configurer Django (si nécessaire) :
```bash
export DJANGO_SETTINGS_MODULE=config.settings
```

3. (Optionnel) Configurer le token HuggingFace pour uploader les modèles :
```bash
export HUGGINGFACE_TOKEN=votre_token
```

### Commande de base

```bash
python ml/train.py
```

### Options disponibles

```bash
python ml/train.py \
    --model-type transformer \          # Type de modèle: 'transformer' ou 'vit'
    --output-dir ./models/checkpoints \   # Répertoire de sortie
    --num-epochs 10 \                     # Nombre d'époques
    --batch-size 8 \                     # Taille des batches
    --learning-rate 2e-5 \               # Taux d'apprentissage
    --max-timesteps 20 \                 # Nombre max de timesteps temporels
    --min-bandes 5 \                     # Nombre min de bandes par analyse
    --hub-repo username/idcultures-model \  # Repo HuggingFace (optionnel)
    --push-to-hub                        # Upload au Hub après entraînement
```

### Exemple complet

```bash
python ml/train.py \
    --model-type transformer \
    --num-epochs 20 \
    --batch-size 16 \
    --learning-rate 2e-5 \
    --max-timesteps 20 \
    --min-bandes 5 \
    --output-dir ./models/checkpoints/my_model \
    --hub-repo mon-username/idcultures-model \
    --push-to-hub
```

## Fonctionnalités du modèle

### TimeSeriesTransformer

Le modèle `TimeSeriesTransformer` capture les corrélations temporelles entre toutes les bandes :

1. **Extraction de features spatiales** : Convolutions pour extraire des features de chaque timestep
2. **Calcul de corrélations temporelles** : Matrice de corrélation entre toutes les paires de bandes sur le temps
3. **Embedding des bandes** : Chaque bande a un embedding appris
4. **Transformer encoder** : Attention multi-head pour capturer les dépendances temporelles
5. **Classification** : Prédiction de la culture

### Filtrage des données

Le script filtre automatiquement :
- ✅ Analyses avec une parcelle RPG (source de vérité)
- ✅ Analyses avec au moins `--min-bandes` bandes
- ✅ Classes avec au moins 5 échantillons (par défaut)
- ✅ Split train/val/test stratifié par culture

## Structure des sorties

Après l'entraînement, vous trouverez dans `--output-dir` :

```
checkpoints/
├── final_model/
│   ├── pytorch_model.bin          # Poids du modèle
│   ├── config.json                # Configuration
│   └── label_to_idx.json          # Mapping label -> index
├── checkpoint-200/                # Checkpoints intermédiaires
├── checkpoint-400/
└── logs/                          # Logs TensorBoard
```

## Utilisation du modèle entraîné

```python
import torch
from ml.models.huggingface.time_series_transformer import TimeSeriesTransformer
import json

# Charger le mapping label->index
with open('models/checkpoints/final_model/label_to_idx.json', 'r') as f:
    label_to_idx = json.load(f)

idx_to_label = {v: k for k, v in label_to_idx.items()}

# Charger le modèle
model = TimeSeriesTransformer(
    num_classes=len(label_to_idx),
    num_bands=10,
    num_timesteps=20,
    use_correlation=True
)
model.load_state_dict(torch.load('models/checkpoints/final_model/pytorch_model.bin'))
model.eval()

# Faire une prédiction
with torch.no_grad():
    logits = model(temporal_bandes)  # (batch, timesteps, bands, H, W)
    probs = torch.softmax(logits, dim=-1)
    predicted_idx = torch.argmax(probs, dim=-1)
    predicted_label = idx_to_label[predicted_idx.item()]
```

## Dépannage

### Erreur : "Aucune analyse valide trouvée"

Vérifiez que :
1. Vous avez des `AnalyseCulture` avec une `parcelle` (RPG)
2. Les parcelles ont un `libelle_culture` non vide
3. Les analyses ont au moins `--min-bandes` bandes téléchargées

### Erreur : "Fichier bande introuvable"

Vérifiez que les fichiers des bandes Sentinel sont bien téléchargés :
```python
from api.models import AnalyseCulture

analyse = AnalyseCulture.objects.first()
print(f"Bandes: {analyse.bandes.count()}")
for bande in analyse.bandes.all()[:5]:
    print(f"  {bande.nom_bande}: {bande.fichier.path if bande.fichier else 'Pas de fichier'}")
```

### Performance

- **GPU recommandé** : L'entraînement est beaucoup plus rapide sur GPU
- **Batch size** : Ajustez selon votre mémoire GPU (8-32)
- **Max timesteps** : Réduire si vous avez peu de données temporelles

## Notes importantes

1. **Source de vérité** : Le modèle utilise toujours `parcelle.libelle_culture` (RPG), pas `analyse.libelle_culture`
2. **Combinaison parcelle + année** : Chaque échantillon est unique par parcelle + année
3. **Corrélations temporelles** : Le modèle calcule explicitement les corrélations entre toutes les bandes dans le temps

