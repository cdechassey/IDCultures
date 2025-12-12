from rest_framework import serializers
import json
from .models import TelepacParcelle, ZoneAnalyse, AnalyseCulture, BandeSentinel, TuileZone


def _geometry_to_dict(geometry):
    """Convertit une géométrie GEOS en dictionnaire Python sérialisable (GeoJSON standard [lon, lat])"""
    if not geometry:
        return None
    
    # Récupérer le GeoJSON (qui devrait déjà être au format standard [lon, lat])
    geojson_dict = json.loads(geometry.geojson)
    
    # Fonction récursive pour corriger les coordonnées si nécessaire
    def fix_coordinates(coords):
        if not isinstance(coords, list):
            return coords
        
        # Si c'est un point [lon, lat] ou [lat, lon]
        if len(coords) == 2 and isinstance(coords[0], (int, float)) and isinstance(coords[1], (int, float)):
            first, second = coords[0], coords[1]
            
            # Détecter si les coordonnées sont inversées
            # Latitude valide: -90 à 90
            # Longitude valide: -180 à 180
            
            # Cas 1: La première valeur est dans la plage de latitude mais la deuxième dépasse 180
            # C'est clairement inversé: [lat, lon] avec lon > 180
            if abs(first) <= 90 and abs(second) > 180:
                return [second, first]  # Inverser: [lat, lon] -> [lon, lat]
            
            # Cas 2: La première valeur dépasse 90 mais la deuxième est dans la plage de latitude
            # C'est inversé: [lon, lat] mais lon > 90 (impossible pour une longitude valide)
            if abs(first) > 90 and abs(second) <= 90:
                return [second, first]  # Inverser: [lat, lon] -> [lon, lat]
            
            # Cas 3: Pour la France métropolitaine: lon ~ -5 à 10, lat ~ 41 à 51
            # Si la première valeur est dans la plage de latitude française (40-52) 
            # et la deuxième dans la plage de longitude française (-6 à 10), c'est inversé
            if 40 <= first <= 52 and -6 <= second <= 10:
                return [second, first]  # Inverser: [lat, lon] -> [lon, lat]
        
        # Récursif pour les tableaux imbriqués (Polygon, MultiPolygon, etc.)
        return [fix_coordinates(item) if isinstance(item, list) else item for item in coords]
    
    # Corriger les coordonnées si nécessaire
    if geojson_dict.get('coordinates'):
        geojson_dict['coordinates'] = fix_coordinates(geojson_dict['coordinates'])
    
    return geojson_dict


class TelepacParcelleSerializer(serializers.ModelSerializer):
    geometry = serializers.SerializerMethodField()

    class Meta:
        model = TelepacParcelle
        fields = '__all__'

    def get_geometry(self, obj):
        return _geometry_to_dict(obj.geometry)


class AnalyseCultureSerializer(serializers.ModelSerializer):
    """Serializer pour les analyses de culture (sans récursion)"""
    parcelle = TelepacParcelleSerializer(read_only=True)
    parcelle_id = serializers.IntegerField(write_only=True, required=False)
    bandes = serializers.SerializerMethodField()
    probable = serializers.SerializerMethodField()

    class Meta:
        model = AnalyseCulture
        fields = '__all__'
        read_only_fields = ['zone']

    def get_bandes(self, obj):
        """Retourne les bandes associées à cette analyse uniquement si elles sont préchargées ou demandées"""
        request = self.context.get('request')
        
        # Ne charger les bandes que si elles sont explicitement demandées via include_bandes=true
        # ou si elles sont déjà préchargées (pour éviter les requêtes N+1)
        include_bandes = request and request.query_params.get('include_bandes', 'false').lower() == 'true'
        
        # Vérifier si les bandes sont préchargées (via prefetch_related)
        # Si prefetch_related a été utilisé, obj.bandes.all() ne fera pas de nouvelle requête
        # Sinon, on ne charge pas les bandes par défaut
        if not include_bandes:
            # Retourner None pour indiquer que les bandes ne sont pas chargées (sera null en JSON)
            return None
        
        bandes = obj.bandes.all()
        result = []
        for b in bandes:
            fichier_url = None
            if b.fichier:
                if request:
                    url = b.fichier.url
                    if not url.startswith('/') and not url.startswith('http'):
                        url = '/' + url
                    fichier_url = request.build_absolute_uri(url)
                else:
                    url = b.fichier.url
                    if not url.startswith('/'):
                        url = '/' + url
                    fichier_url = url
            
            result.append({
                'id': b.id,
                'nom_bande': b.nom_bande,
                'date_debut': b.date_debut.isoformat() if b.date_debut else None,
                'date_fin': b.date_fin.isoformat() if b.date_fin else None,
                'fichier_url': fichier_url,
                'metadata': b.metadata,
                'resolution': b.resolution,
                'created_at': b.created_at.isoformat() if b.created_at else None
            })
        return result

    def get_probable(self, obj):
        try:
            return bool(obj.donnees_sentinel.get('probable', False))
        except Exception:
            return False


class ZoneAnalyseSerializer(serializers.ModelSerializer):
    geometry = serializers.SerializerMethodField()
    analyses_parcelles = serializers.SerializerMethodField()

    class Meta:
        model = ZoneAnalyse
        fields = '__all__'

    def get_geometry(self, obj):
        return _geometry_to_dict(obj.geometry)

    def get_analyses_parcelles(self, obj):
        # Éviter la récursion en utilisant un serializer simplifié
        # Utiliser le queryset préchargé pour éviter N+1
        analyses = obj.analyses_parcelles.all()
        request = self.context.get('request')
        
        # Préparer la base URL une seule fois
        base_url = None
        if request:
            base_url = request.build_absolute_uri('/')
        
        result = []
        for a in analyses:
            # Utiliser les bandes préchargées
            bandes = a.bandes.all()
            bandes_data = []
            for b in bandes:
                fichier_url = None
                if b.fichier:
                    url = b.fichier.url
                    if not url.startswith('/') and not url.startswith('http'):
                        url = '/' + url
                    if base_url:
                        fichier_url = base_url.rstrip('/') + url
                    else:
                        fichier_url = url
                
                bandes_data.append({
                    'id': b.id,
                    'nom_bande': b.nom_bande,
                    'date_debut': b.date_debut.isoformat() if b.date_debut else None,
                    'date_fin': b.date_fin.isoformat() if b.date_fin else None,
                    'fichier_url': fichier_url,
                    'metadata': b.metadata,
                    'resolution': b.resolution,
                    'created_at': b.created_at.isoformat() if b.created_at else None
                })
            
            # Accéder à parcelle une seule fois (déjà préchargé avec select_related)
            # Ne pas inclure la géométrie pour éviter les performances lentes
            parcelle = a.parcelle
            result.append({
                'id': a.id,
                'parcelle': {
                    'id': parcelle.id if parcelle else None,
                    'code_parcelle': parcelle.code_parcelle if parcelle else None,
                    'libelle_culture': parcelle.libelle_culture if parcelle else None,
                    'code_culture': parcelle.code_culture if parcelle else None,
                    # geometry omise pour performance - récupérée séparément si nécessaire
                } if parcelle else None,
                'annee': a.annee,
                'libelle_culture': a.libelle_culture,
                'code_culture': a.code_culture,
                'confiance': a.confiance,
                'probable': bool((a.donnees_sentinel or {}).get('probable', False)),
                'bandes': bandes_data,
                'created_at': a.created_at.isoformat() if a.created_at else None
            })
        
        return result


class BandeSentinelSerializer(serializers.ModelSerializer):
    analyse = AnalyseCultureSerializer(read_only=True)
    fichier_url = serializers.SerializerMethodField()

    class Meta:
        model = BandeSentinel
        fields = '__all__'

    def get_fichier_url(self, obj):
        request = self.context.get('request')
        
        # OPTIMISATION: Si la bande utilise un TIFF, utiliser l'endpoint d'extraction
        if obj.fichier_tiff and obj.bande_index is not None:
            if request:
                # Construire l'URL de l'endpoint d'extraction
                extract_url = request.build_absolute_uri(f'/api/bandes/{obj.id}/extract/')
                return extract_url
            # Fallback sans request
            return f'/api/bandes/{obj.id}/extract/'
        
        # Rétrocompatibilité: utiliser le fichier PNG individuel
        if obj.fichier:
            if request:
                # S'assurer que l'URL est absolue et correctement formatée
                url = obj.fichier.url
                # Ajouter le slash initial si nécessaire
                if not url.startswith('/') and not url.startswith('http'):
                    url = '/' + url
                return request.build_absolute_uri(url)
            # En fallback, construire une URL relative
            url = obj.fichier.url
            if not url.startswith('/'):
                url = '/' + url
            return url
        
        return None


class BandeSentinelMinimalSerializer(serializers.ModelSerializer):
    """Serializer minimal pour les tuiles XYZ - retourne seulement id et metadata.bbox"""
    class Meta:
        model = BandeSentinel
        fields = ['id', 'nom_bande', 'date_debut', 'date_fin', 'metadata']


class ZoneAnalyseSimpleSerializer(serializers.ModelSerializer):
    """Serializer simplifié pour les zones (sans analyses_parcelles)"""
    geometry = serializers.SerializerMethodField()
    
    class Meta:
        model = ZoneAnalyse
        fields = ['id', 'nom', 'geometry', 'created_at', 'updated_at']
    
    def get_geometry(self, obj):
        return _geometry_to_dict(obj.geometry)


class ZoneAnalyseCreateSerializer(serializers.ModelSerializer):
    geometry = serializers.JSONField()

    class Meta:
        model = ZoneAnalyse
        fields = ['nom', 'geometry']

    def create(self, validated_data):
        geometry_data = validated_data.pop('geometry')
        from django.contrib.gis.geos import GEOSGeometry
        import json
        
        # Convertir en chaîne JSON si c'est un dictionnaire
        if isinstance(geometry_data, dict):
            geometry_data = json.dumps(geometry_data)
        
        geometry = GEOSGeometry(geometry_data)
        validated_data['geometry'] = geometry
        return super().create(validated_data)


class TuileZoneSerializer(serializers.ModelSerializer):
    """Serializer pour les tuiles complètes de zone"""
    zone = ZoneAnalyseSimpleSerializer(read_only=True)
    
    class Meta:
        model = TuileZone
        fields = '__all__'


class TuileZoneMinimalSerializer(serializers.ModelSerializer):
    """Serializer minimal pour les tuiles XYZ - retourne seulement id, nom_bande, date et metadata.bbox"""
    class Meta:
        model = TuileZone
        fields = ['id', 'nom_bande', 'date_debut', 'date_fin', 'metadata', 'zone_id', 'annee', 'resolution']

