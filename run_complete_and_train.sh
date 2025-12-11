#!/bin/bash
# Script pour lancer complete_analyses_and_train.py en arrière-plan
# Usage: ./run_complete_and_train.sh

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOG_FILE="${SCRIPT_DIR}/complete_and_train.log"
PID_FILE="${SCRIPT_DIR}/complete_and_train.pid"

# Vérifier si le script est déjà en cours
if [ -f "$PID_FILE" ]; then
    OLD_PID=$(cat "$PID_FILE")
    if ps -p "$OLD_PID" > /dev/null 2>&1; then
        echo "⚠️ Le script est déjà en cours d'exécution (PID: $OLD_PID)"
        echo "   Pour le relancer, arrêtez d'abord le processus ou supprimez $PID_FILE"
        exit 1
    else
        # PID file existe mais le processus n'existe plus
        rm -f "$PID_FILE"
    fi
fi

# Lancer le script dans le conteneur Docker en arrière-plan
cd "$SCRIPT_DIR"
nohup docker compose exec -T web python3 complete_analyses_and_train.py > "$LOG_FILE" 2>&1 &
PID=$!

# Sauvegarder le PID
echo $PID > "$PID_FILE"

echo "✅ Script lancé en arrière-plan dans le conteneur Docker (PID: $PID)"
echo "   Logs: $LOG_FILE"
echo "   Pour suivre les logs: tail -f $LOG_FILE"
echo "   Pour arrêter: kill $PID"

