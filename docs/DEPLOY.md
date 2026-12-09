# Deploy to Cloud Run

Use a billing-enabled Google Cloud project and Cloud Shell from the repository root. The deployer needs Cloud Run Source Developer and Service Usage Consumer access, permission to use the build and runtime service accounts, and an administrator's help for API enablement and IAM grants where needed. These commands create a public demo service. [Cloud Run source deployment](https://docs.cloud.google.com/run/docs/deploying-source-code)

## Create the identities and secrets

Use a Gemini key for this project from Google AI Studio. Enter it at the hidden prompt. The OTP digest key is generated directly into Secret Manager. [Gemini API keys](https://aistudio.google.com/api-keys) · [Cloud Run secrets](https://docs.cloud.google.com/run/docs/configuring/services/secrets)

```bash
read -rp 'Google Cloud project ID: ' detective_project
detective_region=asia-south1
gcloud config set project "$detective_project"
gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com secretmanager.googleapis.com

gcloud iam service-accounts create detective-build --display-name="Detective Cloud Build"
gcloud iam service-accounts create detective-runtime --display-name="Detective Cloud Run"
detective_builder="detective-build@${detective_project}.iam.gserviceaccount.com"
detective_runtime="detective-runtime@${detective_project}.iam.gserviceaccount.com"
gcloud projects add-iam-policy-binding "$detective_project" \
  --member="serviceAccount:$detective_builder" --role=roles/run.builder

read -rsp 'Gemini API key: ' detective_gemini_key
printf '\n'
printf '%s' "$detective_gemini_key" | gcloud secrets create detective-gemini-key --replication-policy=automatic --data-file=-
unset detective_gemini_key
openssl rand -hex 32 | tr -d '\n' | gcloud secrets create detective-otp-key --replication-policy=automatic --data-file=-

for detective_secret in detective-gemini-key detective-otp-key; do
  gcloud secrets add-iam-policy-binding "$detective_secret" \
    --member="serviceAccount:$detective_runtime" --role=roles/secretmanager.secretAccessor
done
```

For subsequent deployments, reuse the service accounts and secrets. Add new secret versions when rotating credentials. The deployment below pins version 1, so update the version references when rotating.

## Deploy and check the service

```bash
gcloud run deploy lost-found-detective \
  --source=. --region="$detective_region" --port=8080 \
  --build-service-account="projects/$detective_project/serviceAccounts/$detective_builder" \
  --service-account="$detective_runtime" --allow-unauthenticated \
  --max-instances=1 --concurrency=4 --memory=1Gi --timeout=120s --no-cpu-throttling \
  --set-secrets=GEMINI_API_KEY=detective-gemini-key:1,HANDOVER_OTP_SECRET=detective-otp-key:1

detective_url="$(gcloud run services describe lost-found-detective \
  --region="$detective_region" --format='value(status.url)')"
curl -fsS "$detective_url/health"
printf '\n'
printf 'Service URL: %s\n' "$detective_url"
```

### Fallback: default compute service account

If creating the custom service accounts is not permitted, grant the default compute service account access to both secrets and deploy without `--service-account` and `--build-service-account`:

```bash
detective_number="$(gcloud projects describe "$detective_project" --format='value(projectNumber)')"
detective_runtime="${detective_number}-compute@developer.gserviceaccount.com"
for detective_secret in detective-gemini-key detective-otp-key; do
  gcloud secrets add-iam-policy-binding "$detective_secret"     --member="serviceAccount:$detective_runtime" --role=roles/secretmanager.secretAccessor
done
gcloud run deploy lost-found-detective --source=. --region="$detective_region" --port=8080   --allow-unauthenticated --min-instances=1 --max-instances=1 --concurrency=4 --memory=1Gi   --timeout=120s --no-cpu-throttling   --set-secrets=GEMINI_API_KEY=detective-gemini-key:latest,HANDOVER_OTP_SECRET=detective-otp-key:latest
```

Cloud Run supplies `PORT` and the non-root container starts Uvicorn on that port. The single-instance limit keeps this demo on one SQLite database, so every request sees the same accounts, reports and pickups. `--min-instances=1` keeps that instance warm so data and browser sessions survive idle periods; it is billed continuously, so drop it to 0 after judging. Instance-based CPU allocation allows the background matcher to work after an HTTP response. Cloud Run stores the writable filesystem in instance memory and clears it when the instance stops. Each fresh instance automatically regenerates the synthetic sample gallery. Reports, photos, sessions, deliveries, and queues are tied to the instance. [Container contract](https://docs.cloud.google.com/run/docs/container-contract) · [Deployment flags](https://docs.cloud.google.com/sdk/gcloud/reference/run/deploy)

## Enable Maps

Enable the Maps JavaScript API in the Google Cloud console. Create a browser key restricted to that API and to the deployed HTTPS origin, then add it to Secret Manager. Use the same hidden-prompt pattern as the Gemini key above. [Maps API security](https://developers.google.com/maps/api-security-best-practices)

```bash
read -rsp 'Restricted Maps browser key: ' detective_maps_key
printf '\n'
printf '%s' "$detective_maps_key" | gcloud secrets create detective-maps-key --replication-policy=automatic --data-file=-
unset detective_maps_key
gcloud secrets add-iam-policy-binding detective-maps-key \
  --member="serviceAccount:$detective_runtime" --role=roles/secretmanager.secretAccessor
gcloud run services update lost-found-detective --region="$detective_region" \
  --update-secrets=MAPS_BROWSER_KEY=detective-maps-key:1
```

The browser must receive this restricted key. The Gemini key and OTP digest key stay on the server.

## Persist production data

Implement Firestore adapters behind `ItemRepository` and the matching, verification, notification, and handover stores. Keep private blobs in Cloud Storage and publish only separately encoded redactions. Preserve uniqueness and transactions for claim attempts, pickup reservations, and code redemption. Move matching to a durable queue and dispatch notification events from a persistent outbox before increasing the instance count.
