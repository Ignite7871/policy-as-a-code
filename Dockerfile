# One container: FastAPI backend + built React frontend. Runs anywhere Docker runs
# (Google Cloud Run, Hugging Face Spaces, Render, Fly.io, a VM).
FROM node:22-slim AS web
WORKDIR /app/frontend
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 UV_COMPILE_BYTECODE=1 DATA_DIR=/data PORT=8000
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
WORKDIR /app/backend
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY backend/ ./
# real public sample datasets offered for download on the scan page
COPY samples/datasets /app/samples/datasets
# the example policies (fictional, written for this project), offered on the Policies page
COPY samples/policies /app/samples/policies
# fetch the OCR models at build time so the first image upload doesn't wait for a download
RUN uv run --no-sync python -c "from PIL import Image; from app.policy import parse; parse._ocr(Image.new('RGB', (64, 64), 'white'))"
COPY --from=web /app/frontend/dist /app/frontend/dist
RUN mkdir -p /data
EXPOSE 8000
CMD ["sh", "-c", "uv run --no-sync uvicorn app.main:app --host 0.0.0.0 --port ${PORT}"]
