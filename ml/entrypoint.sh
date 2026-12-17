#!/bin/sh
# The artifacts directory is usually a persistent disk mounted over the image's copy.
# Seed it with the models shipped in the image: copy a missing one, and replace an older training run of the same model
# (the old copy is kept under models_backup/). Models trained on the server under other names are left alone.
set -e
ART="${CODINGICT_ARTIFACTS:-/app/artifacts}"
python /app/refresh_seed.py /app/seed/models "$ART"
exec uvicorn codingict.api:app --host 0.0.0.0 --port "${PORT:-8000}" --workers 1
