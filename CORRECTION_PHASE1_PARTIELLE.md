# Correction : Phase 1 partielle et Phase 2

## Problème identifié

Les bandes sont téléchargées (1146 fichiers TIFF) et les indices calculés, mais les analyses et bandes ne sont pas créées en base de données.

### Cause

La Phase 1 échoue avec l'erreur `'Profile default-profile not found in configuration file.'` lors de l'appel à `decouper_region_en_tuiles` (ligne 727 ou 165), mais certaines tuiles ont déjà été téléchargées avant l'erreur.

Le code actuel (ligne 83-93) arrête immédiatement si `phase1_result.get('status') != 'completed'`, empêchant la Phase 2 de s'exécuter même si des tuiles ont été téléchargées.

## Solution implémentée

Modification de `api/tasks.py` pour permettre la Phase 2 même si la Phase 1 a partiellement échoué :

1. **Vérification des tuiles téléchargées** : Si la Phase 1 échoue mais que des tuiles ont été téléchargées, continuer avec la Phase 2
2. **Gestion d'erreur pour `decouper_region_en_tuiles`** : Si l'appel à `decouper_region_en_tuiles` échoue (ligne 165), utiliser les dates depuis les tuiles déjà téléchargées

### Changements

1. **Ligne ~83-93** : Vérifier si des tuiles ont été téléchargées avant d'arrêter
2. **Ligne ~150** : Utiliser `tuiles_telechargees` au lieu de `phase1_result.get('tuiles_telechargees', [])`
3. **Ligne ~165** : Gérer l'exception si `decouper_region_en_tuiles` échoue

## Résultat attendu

- Les analyses et bandes seront créées en base de données même si la Phase 1 a partiellement échoué
- Les tuiles déjà téléchargées seront utilisées pour créer les analyses et bandes
- Les erreurs Sentinel Hub ne bloqueront plus complètement le processus

## Prochaines étapes

1. Tester la correction en relançant une analyse
2. Vérifier que les analyses et bandes sont créées en base
3. Si l'erreur "Profile default-profile not found" persiste, investiguer la configuration Sentinel Hub


