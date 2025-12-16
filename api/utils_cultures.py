"""
Utilitaires pour charger et utiliser les légendes officielles des cultures RPG
depuis le fichier JSON.
"""
import json
import os
from typing import Dict, Optional, List
from django.conf import settings


class CulturesRPGLoader:
    """Chargeur pour les légendes officielles des cultures RPG"""
    
    _instance = None
    _data = None
    
    def __new__(cls):
        if cls._instance is None:
            cls._instance = super(CulturesRPGLoader, cls).__new__(cls)
        return cls._instance
    
    def __init__(self):
        if self._data is None:
            self._load_data()
    
    def _load_data(self):
        """Charge les données depuis le fichier JSON"""
        try:
            # Chemin relatif depuis le répertoire du projet
            json_path = os.path.join(
                os.path.dirname(os.path.dirname(__file__)),
                'api',
                'data',
                'legendes_cultures_rpg.json'
            )
            
            with open(json_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
                self._data = data.get('cultures', {})
        except FileNotFoundError:
            print(f"⚠️ Fichier de légendes non trouvé: {json_path}")
            self._data = {}
        except Exception as e:
            print(f"❌ Erreur lors du chargement des légendes: {e}")
            self._data = {}
    
    def get_culture(self, code: str) -> Optional[Dict]:
        """
        Récupère les informations complètes d'une culture par son code
        
        Args:
            code: Code de culture (ex: "AVP", "BTH", "CZH")
            
        Returns:
            Dictionnaire avec les informations de la culture ou None si non trouvé
        """
        if not code:
            return None
        
        code_upper = code.strip().upper()
        return self._data.get(code_upper)
    
    def get_libelle(self, code: str) -> str:
        """
        Récupère le libellé officiel d'une culture par son code
        
        Args:
            code: Code de culture
            
        Returns:
            Libellé officiel ou le code si non trouvé
        """
        culture = self.get_culture(code)
        if culture:
            return culture.get('libelle', code)
        return code
    
    def get_description(self, code: str) -> str:
        """
        Récupère la description complète d'une culture
        
        Args:
            code: Code de culture
            
        Returns:
            Description ou libellé si non trouvé
        """
        culture = self.get_culture(code)
        if culture:
            return culture.get('description', culture.get('libelle', code))
        return code
    
    def get_categorie(self, code: str) -> str:
        """
        Récupère la catégorie d'une culture
        
        Args:
            code: Code de culture
            
        Returns:
            Catégorie (ex: "Céréale", "Oléagineux") ou "Autre"
        """
        culture = self.get_culture(code)
        if culture:
            return culture.get('categorie', 'Autre')
        return 'Autre'
    
    def get_chapitre(self, code: str) -> Optional[str]:
        """
        Récupère le nom du chapitre d'une culture
        
        Args:
            code: Code de culture
            
        Returns:
            Nom du chapitre ou None
        """
        culture = self.get_culture(code)
        if culture:
            return culture.get('nom_chapitre')
        return None
    
    def get_all_codes(self) -> List[str]:
        """
        Retourne la liste de tous les codes de culture disponibles
        
        Returns:
            Liste des codes de culture
        """
        return list(self._data.keys())
    
    def get_cultures_by_categorie(self, categorie: str) -> List[Dict]:
        """
        Récupère toutes les cultures d'une catégorie donnée
        
        Args:
            categorie: Catégorie recherchée (ex: "Céréale", "Oléagineux")
            
        Returns:
            Liste des dictionnaires de cultures
        """
        return [
            culture for culture in self._data.values()
            if culture.get('categorie', '').lower() == categorie.lower()
        ]
    
    def search_cultures(self, query: str) -> List[Dict]:
        """
        Recherche des cultures par nom ou code
        
        Args:
            query: Terme de recherche
            
        Returns:
            Liste des cultures correspondantes
        """
        query_lower = query.lower()
        results = []
        
        for code, culture in self._data.items():
            libelle = culture.get('libelle', '').lower()
            description = culture.get('description', '').lower()
            
            if (query_lower in code.lower() or 
                query_lower in libelle or 
                query_lower in description):
                results.append(culture)
        
        return results
    
    def enrich_parcelle_data(self, parcelle_data: Dict) -> Dict:
        """
        Enrichit les données d'une parcelle avec les informations officielles
        
        Args:
            parcelle_data: Dictionnaire contenant au minimum 'code_culture'
            
        Returns:
            Dictionnaire enrichi avec les informations officielles
        """
        code = parcelle_data.get('code_culture')
        if not code:
            return parcelle_data
        
        culture_info = self.get_culture(code)
        if culture_info:
            parcelle_data['culture_officielle'] = {
                'libelle': culture_info.get('libelle'),
                'description': culture_info.get('description'),
                'categorie': culture_info.get('categorie'),
                'nom_chapitre': culture_info.get('nom_chapitre'),
                'categorie_ecoregime': culture_info.get('categorie_ecoregime'),
            }
        
        return parcelle_data


# Instance globale pour éviter de recharger le fichier à chaque fois
_cultures_loader = None


def get_cultures_loader() -> CulturesRPGLoader:
    """Retourne l'instance globale du chargeur de cultures"""
    global _cultures_loader
    if _cultures_loader is None:
        _cultures_loader = CulturesRPGLoader()
    return _cultures_loader


# Fonctions utilitaires pour un accès rapide
def get_libelle_culture(code: str) -> str:
    """Récupère rapidement le libellé d'une culture"""
    return get_cultures_loader().get_libelle(code)


def get_description_culture(code: str) -> str:
    """Récupère rapidement la description d'une culture"""
    return get_cultures_loader().get_description(code)


def get_categorie_culture(code: str) -> str:
    """Récupère rapidement la catégorie d'une culture"""
    return get_cultures_loader().get_categorie(code)


def get_libelle_culture_complet(code: str, libelle_existant: str = None) -> str:
    """
    Retourne le libellé complet avec code et nom développé: 'AVP - Avoine de printemps'
    
    Args:
        code: Code de culture
        libelle_existant: Libellé existant (optionnel, utilisé en fallback)
        
    Returns:
        Format: "CODE - Nom développé" ou juste le libellé si pas de code
    """
    loader = get_cultures_loader()
    culture_info = loader.get_culture(code)
    
    if culture_info:
        libelle_officiel = culture_info.get('libelle', libelle_existant or '')
        return f"{code} - {libelle_officiel}" if code else libelle_officiel
    
    # Fallback si pas trouvé dans les données officielles
    if libelle_existant:
        return f"{code} - {libelle_existant}" if code else libelle_existant
    return code if code else 'Non spécifié'

