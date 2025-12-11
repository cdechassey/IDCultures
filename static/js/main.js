// Point d'entrée principal pour le HMR
// Ce fichier sera chargé par Vite en mode développement avec HMR

console.log('[HMR] Application chargée avec Hot Module Replacement');

// Import des modules si nécessaire
// Exemple: import './modules/map.js';

// HMR API de Vite
if (import.meta.hot) {
  console.log('[HMR] Mode développement avec HMR activé');
  
  // Accepter les mises à jour HMR pour ce module
  import.meta.hot.accept((newModule) => {
    console.log('[HMR] Module mis à jour');
  });
  
  // Écouter les erreurs HMR
  import.meta.hot.on('vite:error', (payload) => {
    console.error('[HMR] Erreur:', payload);
  });
}

// Exporter une fonction pour permettre le rechargement manuel si nécessaire
export function reloadModule() {
  if (import.meta.hot) {
    import.meta.hot.invalidate();
  } else {
    window.location.reload();
  }
}
