from rest_framework import serializers
import json
from .models import TelepacParcelle, ZoneAnalyse, AnalyseCulture, BandeSentinel
from .utils_cultures import get_cultures_loader


def _geometry_to_dict(geometry):
    """Convertit une géométrie GEOS en dictionnaire Python sérialisable"""
    if not geometry:
        return None
    return json.loads(geometry.geojson)


class TelepacParcelleSerializer(serializers.ModelSerializer):
    geometry = serializers.SerializerMethodField()
    libelle_culture_complet = serializers.SerializerMethodField()
    culture_officielle = serializers.SerializerMethodField()

    class Meta:
        model = TelepacParcelle
        fields = '__all__'

    def get_geometry(self, obj):
        return _geometry_to_dict(obj.geometry)
    
    def get_libelle_culture_complet(self, obj):
        """Retourne le libellé avec code et nom développé: 'AVP - Avoine de printemps'"""
        code = obj.code_culture or ''
        libelle_existant = obj.libelle_culture or ''
        
        loader = get_cultures_loader()
        culture_info = loader.get_culture(code)
        
        if culture_info:
            libelle_officiel = culture_info.get('libelle', libelle_existant)
            # Format: "CODE - Nom développé"
            return f"{code} - {libelle_officiel}" if code else libelle_officiel
        
        # Fallback si pas trouvé dans les données officielles
        if libelle_existant:
            return f"{code} - {libelle_existant}" if code else libelle_existant
        return code if code else 'Non spécifié'
    
    def get_culture_officielle(self, obj):
        """Retourne les informations officielles complètes de la culture"""
        code = obj.code_culture or ''
        if not code:
            return None
        
        loader = get_cultures_loader()
        culture_info = loader.get_culture(code)
        
        if culture_info:
            return {
                'code': code,
                'libelle': culture_info.get('libelle'),
                'description': culture_info.get('description'),
                'categorie': culture_info.get('categorie'),
                'nom_chapitre': culture_info.get('nom_chapitre'),
                'categorie_ecoregime': culture_info.get('categorie_ecoregime'),
            }
        return None


class AnalyseCultureSerializer(serializers.ModelSerializer):
    """Serializer pour les analyses de culture (sans récursion)"""
    parcelle = TelepacParcelleSerializer(read_only=True)
    parcelle_id = serializers.IntegerField(write_only=True, required=False)
    bandes = serializers.SerializerMethodField()
    probable = serializers.SerializerMethodField()
    libelle_culture_complet = serializers.SerializerMethodField()
    culture_officielle = serializers.SerializerMethodField()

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
    
    def get_libelle_culture_complet(self, obj):
        """Retourne le libellé avec code et nom développé: 'AVP - Avoine de printemps'"""
        # Priorité: code_culture de l'analyse, sinon celui de la parcelle
        code = obj.code_culture or (obj.parcelle.code_culture if obj.parcelle else None) or ''
        libelle_existant = obj.libelle_culture or (obj.parcelle.libelle_culture if obj.parcelle else None) or ''
        
        loader = get_cultures_loader()
        culture_info = loader.get_culture(code)
        
        if culture_info:
            libelle_officiel = culture_info.get('libelle', libelle_existant)
            # Format: "CODE - Nom développé"
            return f"{code} - {libelle_officiel}" if code else libelle_officiel
        
        # Fallback si pas trouvé dans les données officielles
        if libelle_existant:
            return f"{code} - {libelle_existant}" if code else libelle_existant
        return code if code else 'Non spécifié'
    
    def get_culture_officielle(self, obj):
        """Retourne les informations officielles complètes de la culture"""
        code = obj.code_culture or (obj.parcelle.code_culture if obj.parcelle else None) or ''
        if not code:
            return None
        
        loader = get_cultures_loader()
        culture_info = loader.get_culture(code)
        
        if culture_info:
            return {
                'code': code,
                'libelle': culture_info.get('libelle'),
                'description': culture_info.get('description'),
                'categorie': culture_info.get('categorie'),
                'nom_chapitre': culture_info.get('nom_chapitre'),
                'categorie_ecoregime': culture_info.get('categorie_ecoregime'),
            }
        return None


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
            
            # Enrichir avec les libellés officiels
            code_culture = a.code_culture or (a.parcelle.code_culture if a.parcelle else None) or ''
            loader = get_cultures_loader()
            culture_info = loader.get_culture(code_culture) if code_culture else None
            
            libelle_complet = None
            if culture_info:
                libelle_officiel = culture_info.get('libelle', a.libelle_culture or '')
                libelle_complet = f"{code_culture} - {libelle_officiel}" if code_culture else libelle_officiel
            elif code_culture:
                libelle_existant = a.libelle_culture or (a.parcelle.libelle_culture if a.parcelle else None) or ''
                libelle_complet = f"{code_culture} - {libelle_existant}" if libelle_existant else code_culture
            
            # Libellé complet pour la parcelle
            parcelle_libelle_complet = None
            if a.parcelle:
                parcelle_code = a.parcelle.code_culture or ''
                parcelle_culture_info = loader.get_culture(parcelle_code) if parcelle_code else None
                if parcelle_culture_info:
                    parcelle_libelle_officiel = parcelle_culture_info.get('libelle', a.parcelle.libelle_culture or '')
                    parcelle_libelle_complet = f"{parcelle_code} - {parcelle_libelle_officiel}" if parcelle_code else parcelle_libelle_officiel
                elif parcelle_code:
                    parcelle_libelle_complet = f"{parcelle_code} - {a.parcelle.libelle_culture}" if a.parcelle.libelle_culture else parcelle_code
            
            result.append({
                'id': a.id,
                'parcelle': {
                    'id': a.parcelle.id if a.parcelle else None,
                    'code_parcelle': a.parcelle.code_parcelle if a.parcelle else None,
                    'libelle_culture': a.parcelle.libelle_culture if a.parcelle else None,
                    'libelle_culture_complet': parcelle_libelle_complet,
                } if a.parcelle else None,
                'annee': a.annee,
                'libelle_culture': a.libelle_culture,
                'libelle_culture_complet': libelle_complet,
                'code_culture': code_culture,
                'confiance': a.confiance,
                'probable': bool((a.donnees_sentinel or {}).get('probable', False)),
                'culture_officielle': {
                    'code': code_culture,
                    'libelle': culture_info.get('libelle') if culture_info else None,
                    'description': culture_info.get('description') if culture_info else None,
                    'categorie': culture_info.get('categorie') if culture_info else None,
                } if culture_info else None,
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
        
        # Vérifier si on peut utiliser le TIFF (si tile_id est dans les métadonnées)
        metadata = obj.metadata or {}
        tile_id = metadata.get('tile_id')
        
        # Si on a un tile_id, utiliser l'endpoint de tuiles (système de tuiles pour Leaflet)
        # Même si un fichier PNG existe, on préfère les tuiles pour de meilleures performances
        if tile_id and request:
            # URL de l'endpoint de tuiles (format Leaflet standard)
            # Le frontend utilisera L.tileLayer avec cette URL comme template
            return request.build_absolute_uri(f'/api/bandes/{obj.id}/tuiles/{{z}}/{{x}}/{{y}}.png')
        
        # Sinon, utiliser le fichier PNG classique (compatibilité avec anciennes données)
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
        
        # Si pas de fichier et pas de tile_id, retourner None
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

