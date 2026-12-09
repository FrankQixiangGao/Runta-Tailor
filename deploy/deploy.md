# Deploying the public demo (Cloud Run + Vercel)

Everything for deploying lives in this folder:

| File | What it is |
|---|---|
| `deploy.sh` | Redeploys: `deploy/deploy.sh api`, `deploy/deploy.sh page`, or both |
| `Dockerfile` | The API image (Python backend only) |
| `cloudbuild.yaml` | Builds that image with Cloud Build |
| `deploy.md` | This page: the one-time setup and the everyday controls |

Three files stay where their tools look for them: `.dockerignore` and
`.vercelignore` at the repository root (they keep `.env` out of the image and out
of the Vercel upload), and `frontend/vercel.json` (Vercel's Root Directory is `frontend`).

The public demo is **live**: "Create runtime" makes a real runtime in Frank's Runta
account. So it runs with the protections in `backend/api/public_demo.py`:

| Protection | How |
|---|---|
| Access code for "Create runtime" (chat and plan stay open) | `LAUNCH_ACCESS_CODE`, a Secret Manager secret |
| At most 15 launches per UTC day, 50 in total | counted in Firestore (`backend/runta/ledger.py`) |
| Every demo runtime deleted 30 minutes after creation | Runta itself: the runtime is set to auto shut down after 25 minutes and auto delete 5 minutes later. Second line: Cloud Scheduler calls `POST /v1/cleanup` every 5 minutes |
| Kill switch | `LAUNCH_ENABLED=0` |
| Chat: 10 messages per visitor per minute; 300 a day for all visitors together | in memory (resets on restart) |
| Tries at the access code: 5 per visitor per minute; 50 a day for all visitors together | in memory (resets on restart) |
| Only the Vercel page may call the API from a browser | `ALLOWED_ORIGIN` + CORS |
| Keys never in the image, the repo or the browser | Secret Manager; `.dockerignore` excludes `.env` |

The real limit on Claude spending is the monthly spend limit you set in the
Anthropic Console. The chat limit above only slows abuse down.

```
browser ──► Vercel (the page, static)
   └──────► Cloud Run "tailor-api" (FastAPI, PUBLIC_DEPLOY=1) ──► Runta, Anthropic
                 ▲                 └──► Firestore (launches, launch count, runtimes to delete)
   Cloud Scheduler, every 5 min: POST /v1/cleanup
```

A launch runs in the background on Cloud Run (one to six minutes) and the page polls
`GET /v1/launches/{id}`. Two settings make that work:

- `--no-cpu-throttling`: Cloud Run gives the server CPU even between requests, so the
  background launch keeps running. Without it, the launch would freeze whenever the
  page is not polling.
- The launches are saved in Firestore, so the page can still read a launch after the
  server was replaced. The launch itself does not survive that: a redeploy, the kill
  switch or rotating the access code (each makes a new revision) stops a running launch.
  The stopping server gives it 8 seconds, then saves it as interrupted; a server that
  died without warning is reported as interrupted after 8 minutes. Either way, a runtime
  it created is in the ledger, so the clean-up job deletes it. Avoid redeploying while
  someone is creating a runtime.

**What `--no-cpu-throttling` costs.** Billing becomes per instance: from the first
request until about 15 minutes after the last one, the instance is billed whether it
is busy or not. With a few demo visits a day that is cents to a dollar or two a month.
The worst case is someone sending a request every few minutes around the clock: the
one instance (`--max-instances=1`) then stays up all month, about $40 to $50. A
billing budget alert on the project is the way to notice that early.

The page calls Cloud Run directly (CORS for the Vercel address only), not through a
Vercel rewrite.

## Where it runs now (2026-12-07)

| What | Where |
|---|---|
| Page | https://runta-tailor.vercel.app (Vercel project `runta-tailor`) |
| API | https://tailor-api-171782391605.us-central1.run.app (Cloud Run `tailor-api`) |
| GCP project | `runta-tailor-demo`, region `us-central1` |
| Clean-up | Cloud Scheduler job `tailor-cleanup`, every 5 minutes |

## One-time setup

Every command below creates something or can cost money: run them one at a time.
`PROJECT` must be globally unique; add a suffix if `runta-tailor-demo` is taken.

```bash
PROJECT=runta-tailor-demo
REGION=us-central1
gcloud projects create $PROJECT
gcloud billing projects link $PROJECT --billing-account=<BILLING_ACCOUNT_ID>
gcloud config set project $PROJECT
gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com \
  secretmanager.googleapis.com firestore.googleapis.com cloudscheduler.googleapis.com
gcloud firestore databases create --location=$REGION
```

Secrets. The keys go from `.env` straight into Secret Manager; nothing is printed.

python-dotenv reads `.env` the same way the server does (it removes `export` and the quotes):

```bash
put() { .venv/bin/python -c "import sys; from dotenv import dotenv_values; sys.stdout.write(dotenv_values('.env')[sys.argv[1]])" "$1" | gcloud secrets create "$2" --data-file=-; }
put RUNTA_API_KEY runta-api-key
put ANTHROPIC_API_KEY anthropic-api-key
python3 -c "import secrets; print(secrets.token_urlsafe(9), end='')" | gcloud secrets create launch-access-code --data-file=-
python3 -c "import secrets; print(secrets.token_urlsafe(32), end='')" | gcloud secrets create cleanup-token --data-file=-
```

To see the access code (to give it to someone):
`gcloud secrets versions access latest --secret=launch-access-code`

A service account for the API, allowed to read the secrets and use Firestore, nothing else:

```bash
gcloud iam service-accounts create tailor-api
SA=tailor-api@$PROJECT.iam.gserviceaccount.com
for s in runta-api-key anthropic-api-key launch-access-code cleanup-token; do
  gcloud secrets add-iam-policy-binding $s --member=serviceAccount:$SA --role=roles/secretmanager.secretAccessor
done
gcloud projects add-iam-policy-binding $PROJECT --member=serviceAccount:$SA --role=roles/datastore.user
```

## Deploy the API (Cloud Run)

Set `PROJECT`, `ALLOWED_ORIGIN` (the Vercel address) and the other names at the top
of `deploy.sh`, then:

```bash
deploy/deploy.sh api
API=$(gcloud run services describe tailor-api --region=$REGION --format='value(status.url)')
```

It builds the image with Cloud Build (`cloudbuild.yaml`), then deploys it with the
four secrets, `--no-cpu-throttling` and `--max-instances=1`. One instance matters
because the rate limits live in the server's memory. (Launches do not need it: they
are kept in Firestore, and the Idempotency-Key check is done there.)

## Deploy the page (Vercel)

`frontend/vercel.json` builds the page into `frontend/dist`. The project's Root
Directory is `frontend`, and the CLI runs from the repository root, where
`.vercelignore` keeps everything else (above all `.env`) out of the upload.

```bash
vercel link --project runta-tailor
vercel project update runta-tailor --root-directory frontend
printf '%s' "$API" | vercel env add VITE_API_BASE_URL production
deploy/deploy.sh page
```

## The clean-up job

Create it once; `deploy/deploy.sh api` then keeps its address and header up to date.

```bash
gcloud scheduler jobs create http tailor-cleanup --location=$REGION \
  --schedule="*/5 * * * *" --uri="$API/v1/cleanup" --http-method=POST \
  --headers="Content-Type=application/json,Authorization=Bearer $(gcloud secrets versions access latest --secret=cleanup-token)" \
  --message-body='{}'
```

## Everyday controls

| To | Run |
|---|---|
| Stop all launches now | `gcloud run services update tailor-api --region=$REGION --update-env-vars=LAUNCH_ENABLED=0` |
| Allow them again | the same with `LAUNCH_ENABLED=1` |
| Change the access code | `printf '%s' '<new code>' \| gcloud secrets versions add launch-access-code --data-file=-`, then `gcloud run services update tailor-api --region=$REGION` so the server reads it again |
| Redeploy after a code change | `deploy/deploy.sh` (keeps `LAUNCH_ENABLED` as it is) |
| Run the clean-up now | `gcloud scheduler jobs run tailor-cleanup --location=$REGION` |
| Take the API offline | `gcloud run services delete tailor-api --region=$REGION` |

The caps (15 a day, 50 in total) and the 30 minutes are in `backend/server.py`
(`PUBLIC_CAPS`, `PUBLIC_DELETE_AFTER`); the two rate limits are in `public_deploy_config` there. To allow 50 more launches after the total
is used up, delete the document `tailor_counters/launches` in the Firestore console.

## Not verified yet

- No real launch has gone through the public demo yet, so the Firestore ledger has
  only been read (status, clean-up); the tests use the in-memory ledger with the same rules.
- Which entry of `X-Forwarded-For` is the visitor on Cloud Run: the code takes the
  last one; check it once deployed.
