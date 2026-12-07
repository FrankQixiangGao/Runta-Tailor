#!/usr/bin/env bash
# Deploys the public demo. Run it from anywhere:
#
#   deploy/deploy.sh api          build the API image, deploy it to Cloud Run, and
#                                 point the clean-up job at it
#   deploy/deploy.sh page         deploy the page to Vercel (production)
#   deploy/deploy.sh              both, API first
#
# It only redeploys what already exists. The one-time setup (project, secrets,
# Firestore, service account, Vercel project, clean-up job) is in deploy/deploy.md.
# Settings that are not here stay as they are on Cloud Run, for example the kill
# switch LAUNCH_ENABLED: a redeploy never switches launches back on by itself.

set -euo pipefail

PROJECT=runta-tailor-demo
REGION=us-central1
SERVICE=tailor-api
SERVICE_ACCOUNT=tailor-api@$PROJECT.iam.gserviceaccount.com
# The only web address whose page may call the API.
ALLOWED_ORIGIN=https://runta-tailor.vercel.app
# Each image is tagged with the time it was built, so every deploy is a new image.
IMAGE=$REGION-docker.pkg.dev/$PROJECT/cloud-run-source-deploy/$SERVICE:$(date -u +%Y%m%d-%H%M%S)

REPO_ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$REPO_ROOT"

deploy_api() {
  echo "Building $IMAGE"
  gcloud builds submit --project="$PROJECT" --region="$REGION" \
    --config=deploy/cloudbuild.yaml --substitutions=_IMAGE="$IMAGE" .

  echo "Deploying $SERVICE"
  # --update-* (not --set-*): settings not named here, such as LAUNCH_ENABLED, are kept.
  # --no-cpu-throttling: a launch runs in the background after its request has been
  # answered, so the server needs CPU between requests too (see deploy.md).
  gcloud run deploy "$SERVICE" --project="$PROJECT" --region="$REGION" --image="$IMAGE" \
    --service-account="$SERVICE_ACCOUNT" --allow-unauthenticated \
    --min-instances=0 --max-instances=1 --timeout=300 --no-cpu-throttling \
    --update-secrets=RUNTA_API_KEY=runta-api-key:latest,ANTHROPIC_API_KEY=anthropic-api-key:latest,LAUNCH_ACCESS_CODE=launch-access-code:latest,CLEANUP_TOKEN=cleanup-token:latest \
    --update-env-vars=ALLOWED_ORIGIN="$ALLOWED_ORIGIN"

  update_cleanup_job
}

update_cleanup_job() {
  # The clean-up job calls POST /v1/cleanup every 5 minutes with the clean-up token.
  # Updated on every API deploy, so the job always matches the API's route and header.
  local api_url
  api_url=$(gcloud run services describe "$SERVICE" --project="$PROJECT" --region="$REGION" --format='value(status.url)')
  echo "Pointing the clean-up job at $api_url/v1/cleanup"
  # Two steps: clear every header first (so none from an older version is left), then set ours.
  gcloud scheduler jobs update http tailor-cleanup --project="$PROJECT" --location="$REGION" \
    --uri="$api_url/v1/cleanup" --http-method=POST --message-body='{}' --clear-headers >/dev/null
  gcloud scheduler jobs update http tailor-cleanup --project="$PROJECT" --location="$REGION" \
    --update-headers="Content-Type=application/json,Authorization=Bearer $(gcloud secrets versions access latest --secret=cleanup-token --project="$PROJECT")" >/dev/null
}

deploy_page() {
  # The Vercel project's Root Directory is frontend/, so this runs from the repository
  # root; .vercelignore keeps everything but the page source out of the upload.
  echo "Deploying the page to Vercel"
  vercel deploy --prod --yes
}

case "${1:-all}" in
  api) deploy_api ;;
  page) deploy_page ;;
  all) deploy_api && deploy_page ;;
  *) echo "Usage: deploy/deploy.sh [api|page]" >&2; exit 1 ;;
esac
