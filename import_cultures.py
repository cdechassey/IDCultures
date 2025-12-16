#!/usr/bin/env python3
"""
Script pour importer les données officielles du fichier CULTURES.MD
et générer un fichier JSON complet avec toutes les légendes des cultures RPG.
"""
import json
import os
import sys


def import_cultures_md(input_file='CULTURES.MD', output_file='api/data/legendes_cultures_rpg.json'):
    """Importe les données du fichier CULTURES.MD et génère un JSON complet"""
    
    print(f'📖 Lecture du fichier {input_file}...')
    
    cultures_data = {}
    
    try:
        with open(input_file, 'r', encoding='utf-8') as f:
            lines = f.readlines()
            
            # Parser la première ligne (en-têtes)
            if len(lines) < 2:
                print('❌ Fichier vide ou format invalide')
                return False
            
            headers = lines[0].strip().split('\t')
            print(f'✅ En-têtes trouvés: {headers}')
            
            # Parser chaque ligne de données
            for line_num, line in enumerate(lines[1:], start=2):
                line = line.strip()
                if not line:
                    continue
                
                parts = line.split('\t')
                if len(parts) < 6:
                    print(f'⚠️  Ligne {line_num} ignorée (colonnes insuffisantes): {line[:50]}...')
                    continue
                
                code = parts[0].strip()
                nom = parts[1].strip()
                num_chapitre = parts[2].strip()
                nom_chapitre = parts[3].strip()
                categorie_surf = parts[4].strip()
                categorie_ecoregime = parts[5].strip()
                
                # Créer l'entrée pour cette culture
                cultures_data[code] = {
                    "code": code,
                    "libelle": nom,
                    "nom_culture": nom,
                    "num_chapitre": num_chapitre,
                    "nom_chapitre": nom_chapitre,
                    "categorie_surf_agricole": categorie_surf,
                    "categorie_ecoregime": categorie_ecoregime,
                    "description": f"{nom} - {nom_chapitre}"
                }
                
                # Ajouter des informations supplémentaires selon la catégorie
                if "CÉRÉALES" in nom_chapitre:
                    cultures_data[code]["categorie"] = "Céréale"
                elif "OLÉAGINEUX" in nom_chapitre:
                    cultures_data[code]["categorie"] = "Oléagineux"
                elif "LÉGUMINEUSES" in nom_chapitre:
                    cultures_data[code]["categorie"] = "Légumineuse"
                elif "PRAIRIES" in nom_chapitre or "PÂTURAGES" in nom_chapitre:
                    cultures_data[code]["categorie"] = "Prairie"
                elif "LÉGUMES" in nom_chapitre or "FRUITS" in nom_chapitre:
                    cultures_data[code]["categorie"] = "Légume/Fruit"
                elif "ARBORICULTURE" in nom_chapitre or "VITICULTURE" in nom_chapitre:
                    cultures_data[code]["categorie"] = "Arboriculture"
                elif "PLANTES À PARFUM" in nom_chapitre or "AROMATIQUES" in nom_chapitre:
                    cultures_data[code]["categorie"] = "Plante aromatique"
                elif "INDUSTRIELLES" in nom_chapitre:
                    cultures_data[code]["categorie"] = "Culture industrielle"
                else:
                    cultures_data[code]["categorie"] = "Autre"
        
        # Créer la structure JSON complète
        result = {
            "description": "Légendes officielles complètes des codes de culture du Registre Parcellaire Graphique (RPG) français",
            "source": "Fichier CULTURES.MD - Nomenclature officielle du RPG",
            "date_creation": "2025-12-15",
            "date_mise_a_jour": "2025-12-15",
            "note": "Ces codes sont utilisés dans le système Telepac pour identifier les cultures déclarées par les agriculteurs",
            "total_codes": len(cultures_data),
            "cultures": cultures_data
        }
        
        # Créer le répertoire de sortie si nécessaire
        output_dir = os.path.dirname(output_file)
        if output_dir and not os.path.exists(output_dir):
            os.makedirs(output_dir, exist_ok=True)
        
        # Sauvegarder le fichier JSON
        with open(output_file, 'w', encoding='utf-8') as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        
        print(f'\n✅ Import terminé avec succès !')
        print(f'📊 Total de codes de culture importés: {len(cultures_data)}')
        print(f'📁 Fichier créé: {output_file}')
        
        # Afficher quelques exemples
        print('\n📋 Exemples de cultures importées:')
        for i, (code, data) in enumerate(sorted(cultures_data.items())[:10]):
            print(f'  {code}: {data["libelle"]} ({data["nom_chapitre"]})')
        if len(cultures_data) > 10:
            print(f'  ... et {len(cultures_data) - 10} autres codes')
        
        return True
            
    except FileNotFoundError:
        print(f'❌ Fichier {input_file} non trouvé')
        return False
    except Exception as e:
        print(f'❌ Erreur lors de l\'import: {str(e)}')
        import traceback
        traceback.print_exc()
        return False


if __name__ == '__main__':
    input_file = sys.argv[1] if len(sys.argv) > 1 else 'CULTURES.MD'
    output_file = sys.argv[2] if len(sys.argv) > 2 else 'api/data/legendes_cultures_rpg.json'
    
    success = import_cultures_md(input_file, output_file)
    sys.exit(0 if success else 1)



