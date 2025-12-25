# Diagnostic : Problème avec les tuiles Leaflet

## Problème

Les URLs de tuiles sont toujours encodées (`%7Bz%7D` = `{z}`) lors des requêtes HTTP, même si l'API retourne l'URL correctement formatée avec `{z}`, `{x}`, `{y}`.

## État actuel

1. **API** : L'URL est correctement formatée
   ```
   http://localhost:8000/api/bandes/16992/tuiles/{z}/{x}/{y}.png
   ```

2. **Requêtes HTTP** : L'URL est encodée
   ```
   GET /api/bandes/16992/tuiles/%7Bz%7D/%7Bx%7D/%7By%7D.png
   ```

## Causes possibles

1. **Leaflet n'interprète pas le template** : Leaflet devrait remplacer `{z}`, `{x}`, `{y}` avant de faire la requête, mais il semble que ce ne soit pas le cas.

2. **Encodage par le navigateur** : Le navigateur encode automatiquement les URLs lors des requêtes HTTP, mais Leaflet devrait remplacer les placeholders avant.

3. **Format du template** : Peut-être que Leaflet ne reconnaît pas le format du template.

## Solutions testées

1. ✅ Correction du serializer pour ne pas encoder les accolades
2. ✅ Ajout de décodage dans le frontend si l'URL est encodée
3. ✅ Ajout d'un fallback vers `depuis_tiff` si le template ne fonctionne pas

## Prochaines étapes

1. Vérifier dans la console du navigateur si Leaflet reçoit bien l'URL non encodée
2. Vérifier si Leaflet remplace correctement les placeholders
3. Si nécessaire, utiliser `imageOverlay` au lieu de `tileLayer` comme fallback


