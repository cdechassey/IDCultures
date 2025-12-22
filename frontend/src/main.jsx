import React from 'react'
import ReactDOM from 'react-dom/client'
import App from './App'
import './index.css'

// Test pour vérifier que les logs fonctionnent
console.log('🚀 Application démarrée - Les logs fonctionnent!')
console.log('📝 Vérifiez que vous voyez ce message dans la console du navigateur')

ReactDOM.createRoot(document.getElementById('root')).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
)

