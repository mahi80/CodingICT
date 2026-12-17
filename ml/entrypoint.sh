#!/bin/sh
# The artifacts directory is usually a persistent disk mounted over the image's copy.
# Seed it with the models shipped in the image the first time, without touching later state.
set -e
ART="${CODINGICT_ARTIFACTS:-/app/artifacts}"
mkdir -p "$ART/models"
for m in /app/seed/models/*; do
  [ -d "$m" ] || continue
  name=$(basename "$m")
  [ -e "$ART/models/$name" ] || cp -r "$m" "$ART/models/$name"
done
exec uvicorn codingict.api:app --host 0.0.0.0 --port "${PORT:-8000}" --workers 1
