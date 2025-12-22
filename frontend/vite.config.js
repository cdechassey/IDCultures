import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// Détecter si on est dans Docker
const isDocker = process.env.DOCKER_ENV === 'true'

export default defineConfig({
  plugins: [
    react({
      // S'assurer que tous les logs sont visibles
      jsxRuntime: 'automatic',
    })
  ],
  // Configuration pour afficher tous les logs
  logLevel: 'info',
  clearScreen: false,
  base: '/',
  build: {
    outDir: 'dist',
    assetsDir: 'assets',
    sourcemap: false,
  },
  server: {
    host: '0.0.0.0', // Permet d'écouter depuis l'extérieur du conteneur
    port: 3000,
    strictPort: true,
    hmr: {
      // En Docker, le HMR doit utiliser localhost car le navigateur se connecte depuis l'hôte
      host: isDocker ? 'localhost' : 'localhost',
      port: 3000,
      clientPort: 3000, // Port utilisé par le client (navigateur)
    },
    watch: {
      usePolling: true, // Nécessaire pour Docker sur certains systèmes (Windows, WSL)
      interval: 1000,
    },
    proxy: {
      '/api': {
        // En Docker, utiliser le nom du service. En local, utiliser localhost
        target: isDocker ? 'http://web:8000' : 'http://localhost:8000',
        changeOrigin: true,
        secure: false,
      },
      '/media': {
        target: isDocker ? 'http://web:8000' : 'http://localhost:8000',
        changeOrigin: true,
        secure: false,
      }
    }
  }
})

