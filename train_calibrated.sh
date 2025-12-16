#!/bin/bash
# Commande d'entraînement calibrée pour 62 classes, 3503 échantillons
# Split: Train: 2521, Val: 281, Test: 701
# Channels: 23 (10 bandes + 13 indices)
# Device: MPS (Apple GPU)
#
# Usage:
#   ./train_calibrated.sh                    # Nouvel entraînement
#   ./train_calibrated.sh resume             # Reprendre depuis le dernier checkpoint
#   ./train_calibrated.sh resume <path>      # Reprendre depuis un checkpoint spécifique

cd /Users/cyrildechassey/IDCultures
source .venv311/bin/activate

export POSTGRES_HOST=localhost
export GDAL_LIBRARY_PATH=/opt/homebrew/lib/libgdal.dylib
export GDAL_DATA=/opt/homebrew/share/gdal

OUTPUT_DIR="./models/checkpoints/calibrated_62classes"

# Gérer la reprise depuis un checkpoint
RESUME_ARG=""
if [ "$1" == "resume" ]; then
    if [ -n "$2" ]; then
        # Chemin spécifique fourni
        RESUME_ARG="--resume-from-checkpoint $2"
        echo "🔄 Reprise depuis le checkpoint: $2"
    else
        # Auto-détection du dernier checkpoint
        RESUME_ARG="--resume-from-checkpoint auto"
        echo "🔄 Reprise depuis le dernier checkpoint dans $OUTPUT_DIR"
    fi
fi

python ml/train.py \
    --model-type transformer \
    --output-dir "$OUTPUT_DIR" \
    --num-epochs 20 \
    --batch-size 4 \
    --learning-rate 1e-5 \
    --max-timesteps 50 \
    --min-bandes 5 \
    --min-samples-per-class 3 \
    $RESUME_ARG

