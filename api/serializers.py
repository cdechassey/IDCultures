from rest_framework import serializers
import json
from .models import TelepacParcelle, ZoneAnalyse, AnalyseCulture, BandeSentinel


def _geometry_to_dict(geometry):
    """Convertit une géométrie GEOS en dictionnaire Python sérialisable"""
    if not geometry:
        return None
    return json.loads(geometry.geojson)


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
        """Retourne les bandes associées à cette analyse"""
        bandes = obj.bandes.all()
        request = self.context.get('request')
        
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
        analyses = obj.analyses_parcelles.all()
        request = self.context.get('request')
        
        result = []
        for a in analyses:
            # Récupérer les bandes pour cette analyse
            bandes = a.bandes.all()
            bandes_data = []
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
            
            result.append({
                'id': a.id,
                'parcelle': {
                    'id': a.parcelle.id if a.parcelle else None,
                    'code_parcelle': a.parcelle.code_parcelle if a.parcelle else None,
                    'libelle_culture': a.parcelle.libelle_culture if a.parcelle else None,
                } if a.parcelle else None,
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
        if obj.fichier:
            request = self.context.get('request')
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

