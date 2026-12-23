FROM python:3.12-slim
WORKDIR /app
# OCR for scanned PDFs and images (tesseract), and poppler to draw PDF pages for it.
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng tesseract-ocr-hin tesseract-ocr-osd poppler-utils \
 && rm -rf /var/lib/apt/lists/*
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
# CPU-only PyTorch keeps the image small; swap the index URL for a CUDA build on GPU hosts.
RUN pip install --no-cache-dir torch==2.15.0 --index-url https://download.pytorch.org/whl/cpu
COPY ml/pyproject.toml ./ml/
COPY ml/codingict ./ml/codingict
RUN pip install --no-cache-dir "./ml[aws]"
# The name finder of the patient-detail shield (deid.py). A failed install leaves the shield on its patterns only.
RUN (pip install --no-cache-dir "./ml[names]" && python -m spacy download en_core_web_sm) \
 || echo "name finder not installed; the shield uses its patterns only"
# OCRia-nano (LlamaIndex) through LiteParse for printed scans, tables and layout. The weights carry their own licence;
# a failed download leaves the engine reporting itself unavailable instead of failing the build.
RUN pip install --no-cache-dir liteparse==2.26.0 \
 && (lit models pull ocria-nano || echo "OCRia-nano weights not pulled; the engine will report itself unavailable")
# Trained models ship in the image and are copied onto the artifacts disk on first start.
COPY artifacts/models ./seed/models
# Public-domain ICD-10-CM order file (about 14 MB) for the /reference endpoints.
COPY data/reference/icd10cm ./data/reference/icd10cm
COPY data/policies ./data/policies
COPY data/demo ./data/demo
COPY ml/refresh_seed.py ./refresh_seed.py
COPY ml/entrypoint.sh ./entrypoint.sh
ENV CODINGICT_ARTIFACTS=/app/artifacts
WORKDIR /app/ml
EXPOSE 8000
CMD ["/app/entrypoint.sh"]
