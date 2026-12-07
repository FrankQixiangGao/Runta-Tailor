# The public demo's API, for Google Cloud Run. Only the Python backend goes in:
# the page is served by Vercel. No key is in this image; Cloud Run passes them in
# from Secret Manager when the server starts (see deploy/deploy.md).
#
# Built from the repository root (deploy/cloudbuild.yaml), so the paths below are
# relative to it, and the root .dockerignore keeps .env and the rest out.

FROM python:3.12-slim

WORKDIR /app
COPY pyproject.toml ./
COPY backend ./backend
RUN pip install --no-cache-dir ".[cloud]"

# Never run as root inside the container.
RUN useradd --create-home tailor
USER tailor

# Cloud Run sets PORT (8080). PUBLIC_DEPLOY=1 turns on the public demo protections.
ENV PUBLIC_DEPLOY=1 PORT=8080 PYTHONUNBUFFERED=1
CMD ["python", "-m", "backend.server"]
