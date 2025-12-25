# Diagnostic : Création des objets BandeSentinel

## Question
Les objets `BandeSentinel` ne semblent pas s'enregistrer dans la DB pendant le téléchargement. Est-ce fait au moment de la génération de l'analyse, ou au fur et à mesure de leur téléchargement ?

## Réponse

Il existe **deux pipelines différents** selon le contexte :

### 1. Pipeline optimisé (tuiles) - Utilisé actuellement

**Quand les BandeSentinel sont créés :** Au moment de la **génération de l'analyse**, APRÈS le découpage depuis les tuiles.

**Où dans le code :**
- `api/tasks.py` : `_analyser_parcelles_depuis_tuiles_logic()` (ligne ~1067)
- Les bandes sont créées **uniquement si** `bandes_resultats` n'est pas vide (ligne 1054)
- Si `decouper_parcelle_depuis_tuile()` retourne une liste vide, **aucune bande n'est créée**

```python
# api/tasks.py ligne ~1040-1114
bandes_resultats = tile_service.decouper_parcelle_depuis_tuile(...)

if not bandes_resultats:
    print(f"⚠ Aucune bande découpée pour parcelle {parcelle.code_parcelle}...")
    continue  # ⚠️ Aucune bande créée si bandes_resultats est vide

# Créer les enregistrements BandeSentinel pour cette date
for resultat_bande in bandes_resultats:
    bande, _ = BandeSentinel.objects.get_or_create(...)
    # ... sauvegarde ...
```

**Problème identifié :**
- Si le découpage échoue (erreur "Input shapes do not overlap raster"), `bandes_resultats` est vide
- **Aucune bande n'est créée en DB** même si la tuile existe et chevauche la parcelle
- Les bandes ne sont créées qu'après un découpage réussi

### 2. Pipeline classique (téléchargement direct)

**Quand les BandeSentinel sont créés :** **Pendant le téléchargement**, au fur et à mesure.

**Où dans le code :**
- `api/services.py` : `telecharger_bandes_analyse()` (ligne ~3981)
- Appelle `_creer_bande_sentinel()` pour chaque bande téléchargée
- Les bandes sont créées **immédiatement** après le téléchargement

```python
# api/services.py ligne ~3968-3987
for resultat_bande in resultats_bandes:
    if resultat_bande['bande'] == 'ALL':
        continue
    
    bande = self._creer_bande_sentinel(
        analyse, parcelle, resultat_bande, ...
    )
    if bande:
        bandes_telechargees.append(bande)  # ✅ Créé pendant le téléchargement
```

## Diagnostic du chevauchement

**Résultat du diagnostic :**
- ✅ **573 tuiles** téléchargées
- ✅ **Toutes les tuiles chevauchent les parcelles** (0 tuile sans chevauchement)
- ✅ **12 parcelles** en base de données
- ✅ **Toutes les parcelles sont chevauchées** par au moins une tuile

**Conclusion :** Le problème "Input shapes do not overlap raster" n'est **PAS** dû à un manque de chevauchement géographique. Le problème est probablement :
- Un problème de transformation CRS lors du découpage
- Un problème avec les bounds du raster qui ne sont pas corrects
- Un problème avec la géométrie de la parcelle transformée

## Recommandations

1. **Vérifier les logs de diagnostic** ajoutés dans `decouper_parcelle_depuis_tuile()` pour comprendre pourquoi l'intersection échoue malgré le chevauchement géographique.

2. **Créer les BandeSentinel même si le découpage échoue** (avec métadonnées de base) pour avoir une trace en DB :
   ```python
   # Créer une bande avec métadonnées même si découpage échoue
   if not bandes_resultats:
       # Créer une bande "virtuelle" pointant vers la tuile
       bande = BandeSentinel.objects.get_or_create(...)
       bande.metadata = {'tile_id': ..., 'decoupage_failed': True}
       bande.save()
   ```

3. **Améliorer la gestion d'erreur** pour distinguer :
   - Tuile qui ne chevauche pas la parcelle (géographique)
   - Erreur de transformation CRS
   - Erreur de découpage raster


