# Optimisation : Tuiles Complètes par Zone

## 📋 Vue d'ensemble

Cette optimisation permet de **réduire drastiquement** le nombre de requêtes Sentinel Hub, le stockage et le temps de traitement lors du téléchargement de données pour de très grandes zones avec un nombre énorme de parcelles.

### Problème résolu

**Avant** : Pour chaque parcelle, on téléchargeait toutes les bandes depuis Sentinel Hub, ce qui créait :
- Des milliers de requêtes API (une par parcelle × date × bande)
- Une duplication massive de données (même tuile téléchargée plusieurs fois)
- Un temps de traitement très long (découpage immédiat pour chaque parcelle)

**Après** : On télécharge les tuiles complètes une seule fois par zone/date/bande, puis on découpe les parcelles à la demande :
- **Réduction des requêtes** : Une seule requête par date/bande au lieu d'une par parcelle/date/bande
- **Réduction du stockage** : Pas de duplication (une seule tuile complète partagée par toutes les parcelles)
- **Temps de traitement** : Découpage uniquement lors de l'utilisation (lazy loading)

## 🏗️ Architecture

### Nouveau modèle : `TuileZone`

```python
class TuileZone(models.Model):
    """Tuile complète Sentinel Hub téléchargée pour une zone, une date et une bande"""
    zone = ForeignKey(ZoneAnalyse)
    annee = IntegerField()
    date_debut = DateField()
    date_fin = DateField()
    nom_bande = CharField()  # B02, B03, B04, etc.
    resolution = IntegerField()  # 10, 20, 60 mètres
    fichier = FileField()  # Fichier PNG de la tuile complète
    metadata = JSONField()  # Bbox, dimensions, etc.
```

### Modification du modèle `BandeSentinel`

Ajout d'un champ optionnel `tuile_zone` pour référencer la tuile complète depuis laquelle la bande a été découpée :

```python
class BandeSentinel(models.Model):
    # ... champs existants ...
    tuile_zone = ForeignKey(TuileZone, null=True, blank=True)
```

## 🚀 Utilisation

### 1. Télécharger les tuiles complètes pour une zone

```python
from api.services import CultureIdentificationService

service = CultureIdentificationService()

# Télécharger les tuiles complètes pour une zone et une année
resultats = service.telecharger_tuiles_completes_zone(
    zone=zone_analyse,
    annee=2024,
    resolution=10,  # 10, 20 ou 60 mètres
    force=False  # Si True, force le retéléchargement
)

# Retourne un dict avec le nombre de tuiles téléchargées par date
# Exemple: {'2024-06-15': 10, '2024-07-01': 10, ...}
```

### 2. Découper une parcelle depuis les tuiles complètes

```python
# Découper une parcelle spécifique depuis les tuiles complètes
bandes_crees = service.decouper_parcelle_depuis_tuiles(
    parcelle=parcelle_telepac,
    zone=zone_analyse,
    annee=2024,
    resolution=10,
    force=False  # Si True, force le redécoupage
)

# Retourne le nombre de bandes créées pour la parcelle
```

### 3. Utilisation automatique dans `analyser_zone`

La méthode `analyser_zone` utilise maintenant automatiquement les tuiles complètes :

```python
# Analyse une zone avec téléchargement optimisé des tuiles complètes
analyses = service.analyser_zone(
    zone=zone_analyse,
    annee=2024,
    force=False
)
```

Le processus est le suivant :
1. Télécharge les tuiles complètes pour toute la zone
2. Découpe automatiquement chaque parcelle depuis ces tuiles
3. Crée les `BandeSentinel` nécessaires pour chaque analyse

## 📊 Avantages

### Réduction des requêtes Sentinel Hub

**Exemple** : Zone avec 1000 parcelles, 20 dates, 10 bandes

- **Avant** : 1000 × 20 × 10 = **200 000 requêtes**
- **Après** : 20 × 10 = **200 requêtes**
- **Gain** : **99.9% de réduction** 🎉

### Réduction du stockage

**Exemple** : Tuile complète de 10 MB, 1000 parcelles

- **Avant** : 10 MB × 1000 = **10 GB** (avec duplication)
- **Après** : 10 MB × 1 = **10 MB** (une seule tuile complète)
- **Gain** : **99.9% de réduction** 🎉

### Temps de traitement

- **Avant** : Découpage immédiat pour chaque parcelle lors du téléchargement
- **Après** : Découpage à la demande uniquement lors de l'utilisation
- **Gain** : Traitement beaucoup plus rapide, surtout pour les grandes zones

## 🔄 Compatibilité

### Rétrocompatibilité

Le système reste **100% compatible** avec l'ancien système :
- Les `BandeSentinel` existantes continuent de fonctionner
- Le découpage à la demande est optionnel (si `tuile_zone` est défini)
- Le dataset ML détecte automatiquement si utiliser les tuiles complètes ou les bandes découpées

### Migration progressive

Vous pouvez migrer progressivement :
1. Les nouvelles zones utilisent automatiquement les tuiles complètes
2. Les anciennes zones continuent de fonctionner avec les bandes découpées
3. Vous pouvez migrer les anciennes zones en retéléchargeant les tuiles complètes

## 📝 Migration de la base de données

Pour activer cette fonctionnalité, exécutez la migration :

```bash
python manage.py migrate api
```

Cela créera la table `tuiles_zone` et ajoutera le champ `tuile_zone` à `bandes_sentinel`.

## 🎯 Cas d'usage recommandés

### ✅ Utiliser les tuiles complètes quand :

- Vous travaillez sur de très grandes zones (régions entières)
- Vous avez un grand nombre de parcelles (> 100)
- Vous voulez minimiser les requêtes Sentinel Hub
- Vous voulez économiser de l'espace disque

### ⚠️ Utiliser le mode classique quand :

- Vous travaillez sur de petites zones (< 10 parcelles)
- Vous avez besoin d'un découpage immédiat
- Vous préférez la simplicité

## 🔍 Détails techniques

### Découpage à la demande dans le dataset ML

Le dataset ML (`SentinelDatasetFromDB`) détecte automatiquement si les bandes proviennent de tuiles complètes et effectue le découpage à la volée :

```python
# Si la bande provient d'une tuile complète
if band_info['type'] == 'tuile_complete':
    # Découper à la volée depuis la tuile complète
    img_decoupee = self._decouper_parcelle_from_tuile(
        img_array_tuile, bbox, parcelle_geometry
    )
```

### Structure des fichiers

```
media/
├── tuiles_zone/
│   └── zone_{zone_id}_{annee}/
│       ├── zone_{zone_id}_{annee}_{date}_B02_10m.png
│       ├── zone_{zone_id}_{annee}_{date}_B03_10m.png
│       └── ...
└── bandes_sentinel/
    └── {code_parcelle}_{annee}/
        ├── {code_parcelle}_{date}_B02_10m.png
        └── ...
```

## 🐛 Dépannage

### Les tuiles complètes ne sont pas utilisées

Vérifiez que :
1. Les tuiles complètes ont été téléchargées (`TuileZone.objects.filter(zone=zone, annee=annee).exists()`)
2. Les `BandeSentinel` référencent les tuiles (`bande.tuile_zone` n'est pas None)
3. Le dataset ML détecte correctement les tuiles complètes

### Erreur lors du découpage

Vérifiez que :
1. La géométrie de la parcelle est valide
2. Le bbox de la tuile est correct
3. Shapely est installé (`pip install shapely`)

## 📚 Références

- Modèle : `api/models.py` - `TuileZone`
- Service : `api/services.py` - `telecharger_tuiles_completes_zone()`, `decouper_parcelle_depuis_tuiles()`
- Dataset ML : `ml/data/dataset_hf.py` - `SentinelDatasetFromDB`

