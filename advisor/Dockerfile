# Build from the repository root: docker build -f advisor/Dockerfile -t mediclaim-check .
FROM python:3.11-slim
WORKDIR /app
COPY advisor/requirements.txt advisor/requirements.txt
RUN pip install --no-cache-dir -r advisor/requirements.txt
# The shared policy engine is used read-only from CodingICT's package (no torch or model files needed).
COPY ml/codingict /app/ml/codingict
COPY advisor /app/advisor
WORKDIR /app/advisor
ENV PORT=8100
CMD ["sh", "-c", "uvicorn advisor.app:app --host 0.0.0.0 --port ${PORT}"]
