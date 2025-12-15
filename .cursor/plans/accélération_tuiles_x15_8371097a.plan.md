---
name: Accélération tuiles x15
overview: Plan pour multiplier par ~15 la vitesse de téléchargement des tuiles et la génération d’analyses sur le worker local, en réduisant le nombre de fichiers produits et en factorisant la logique.
todos:
  - id: profiling
    content: Instrumenter pipeline (temps, I/O, nb fichiers)
    status: completed
  - id: io-refactor
    content: Factoriser I/O tuiles et passer en streaming/cache RAM
    status: completed
    dependencies:
      - profiling
  - id: parallel-batching
    content: Mettre batchs download et generation avec pools séparés
    status: completed
    dependencies:
      - profiling
  - id: cpu-optim
    content: Optimiser formats/kernels GDAL/NumPy
    status: completed
    dependencies:
      - profiling
  - id: cleanup
    content: Réduire/rotations des fichiers temporaires
    status: completed
    dependencies:
      - profiling
  - id: validation
    content: Mesurer gains et tests de cohérence
    status: completed
    dependencies:
      - io-refactor
      - parallel-batching
      - cpu-optim
      - cleanup
---

# Plan d’accélération x15 des téléchargements de tuiles et analyses

## 1) Mesure et profilage ciblés

- Ajouter un timer/tracing par étape (download, décompression, reprojection, calcul d’analyse) sur le worker pour isoler les vrais goulots.
- Instrumenter le nombre de fichiers/intermédiaires écrits par job pour quantifier l’impact I/O.

## 2) Pipeline I/O-light et factorisé

- Regrouper la logique de préparation (fetch, validation, stockage) dans un module partagé (p.ex. `workers/tiles/io.py`) pour éliminer duplications et centraliser les optimisations.
- Passer les tuiles en flux mémoire (stream) ou stockage temporaire en RAM (tmpfs/in-memory) quand la taille le permet; sinon réutiliser un cache disque unique avec TTL plutôt que créer des fichiers par étape.
- Compresser/packager les tuiles par lot (tar/zstd) pour réduire le nombre de petits fichiers si persistance nécessaire.

## 3) Parallélisation contrôlée et batching

- Télécharger les tuiles par lots (chunking) avec un pool async/threads adapté aux limites réseau locales; viser une fenêtre de 8–16 connexions simultanées puis ajuster via mesure.
- Mutualiser les requêtes identiques (dedup des URLs) et réutiliser un cache HTTP local (ETag/If-None-Match) pour éviter re-download.
- Grouper la génération d’analyses par lot de tuiles (vectorisation ou map-reduce simple) pour amortir le coût CPU et limiter les écritures.

## 4) Optimisations CPU et format

- Préférer des formats de tuiles plus légers à lire (p.ex. COG/GeoTIFF avec overviews) et éviter des conversions multiples.
- Utiliser des kernels vectorisés (NumPy/GDAL rasterize/reproject in-memory) et éviter les boucles Python; activer GDAL multithread si disponible.
- Ajuster la résolution/échantillonnage en amont si la précision requise le permet.

## 5) Gestion des fichiers et nettoyage

- Remplacer les fichiers intermédiaires par buffers mémoire ou un répertoire temporaire unique par job nettoyé en fin de traitement.
- Mettre en place une politique de rotation/TTL pour les caches et sorties pour éviter l’explosion du nombre de fichiers.

## 6) Orchestration worker

- Introduire un orchestrateur léger (queue) qui aligne le parallélisme sur les ressources locales (CPU cores, bande passante) et évite la sur-concurrence I/O.
- Sur le worker, épingler les étapes CPU-bound sur un pool process séparé des tâches réseau.

## 7) Validation et cible x15

- Établir un scénario représentatif (jeu de tuiles + analyse) et mesurer le temps actuel.
- Après chaque optimisation (I/O, parallélisme, CPU), mesurer le gain; viser des gains cumulés (I/O ×3–5, parallélisme ×3–5) pour atteindre ≥×15.

## 8) Tests de non-régression

- Tests automatisés sur un lot réduit: vérification de l’intégrité des tuiles et de la cohérence des résultats d’analyse avant/après.
- Vérifier la mémoire maximale et l’usage disque pour valider la réduction de fichiers et l’absence de fuites.