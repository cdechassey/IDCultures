# Correction : Recherche des tuiles dans le bon dossier

## Problème identifié

Les tuiles sont stockées dans le dossier `10m/` mais le code cherchait dans `{resolution}m/` (qui peut être `20m/` pour les bandes 20m). Comme il n'y a pas de dossier `20m/`, les tuiles n'étaient pas trouvées.

## Solution

Modification du code pour **toujours chercher d'abord dans `10m/`** où sont stockées toutes les tuiles, même celles contenant des bandes 20m.

### Fichiers modifiés

1. **`api/tasks.py`** (lignes ~960-976 et ~1283-1299) :
   - Chercher d'abord dans `10m/toutes_bandes_*.tif`
   - Fallback vers `{resolution}m/` si pas trouvé dans `10m/`
   - Extraire les dates depuis les noms de fichiers pour créer une entrée par date

2. **`api/views.py`** (lignes ~997-1007, ~1155-1160, ~569-577) :
   - Chercher d'abord dans `10m/toutes_bandes_*.tif`
   - Fallback vers `{resolution}m/` si pas trouvé dans `10m/`

### Structure des dossiers

```
media/tiles_sentinel/
  └── 31UDQ/
      ├── 2022/
      │   └── 10m/          ← Toutes les tuiles sont ici (bandes 10m ET 20m)
      │       ├── toutes_bandes_10m_2022-01-03_2022-01-03.tif
      │       ├── toutes_bandes_20m_2022-01-03_2022-01-03.tif
      │       └── indices_10m_2022-01-03_2022-01-03.tif
      ├── 2023/
      │   └── 10m/
      └── 2024/
          └── 10m/
```

**Note :** Il n'y a **pas de dossier `20m/`** car toutes les tuiles sont stockées dans `10m/`, même celles contenant des bandes 20m.

## Résultat

Les analyses et bandes peuvent maintenant être créées correctement car les tuiles sont trouvées dans le bon dossier, quelle que soit la résolution des bandes (10m ou 20m).


