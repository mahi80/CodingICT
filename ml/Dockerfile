FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
# CPU-only PyTorch keeps the image small; swap the index URL for a CUDA build on GPU hosts.
RUN pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu
COPY ml/pyproject.toml ./ml/
COPY ml/codingict ./ml/codingict
RUN pip install --no-cache-dir ./ml
# Trained models ship in the image and are copied onto the artifacts disk on first start.
COPY artifacts/models ./seed/models
COPY ml/entrypoint.sh ./entrypoint.sh
ENV CODINGICT_ARTIFACTS=/app/artifacts
WORKDIR /app/ml
EXPOSE 8000
CMD ["/app/entrypoint.sh"]
