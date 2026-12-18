# Moving CodingICT between hosts

Everything needed to rebuild the product is in this repository. What is deliberately *not* in it is listed below.

## What is in git

| Thing | Where |
|---|---|
| API, models code, flows engine | `ml/` |
| Web app | `web/` |
| Trained demo model (synthetic data only) | `artifacts/models/` |
| ICD-10-CM 2027 order file and tabular XML (public domain) | `data/reference/icd10cm/` |
| Synthetic demo files | `data/demo/` (`scripts/make_demo_data.py` regenerates them) |
| Container builds | `ml/Dockerfile`, `web/Dockerfile` |
| Hosting recipes | `render.yaml`, `infra/azure-aca/` (Terraform), `infra/k8s/` (Kustomize for AKS, EKS or any cluster) |
| Backup and restore of state | `scripts/state_backup.sh`, `scripts/state_restore.sh`; the database part for the application's own login is `ml/codingict/backup.py` |

## What is not in git, and why

| Thing | Why | How to bring it |
|---|---|---|
| Secrets (sign-in client secrets, OpenRouter key, `BACKEND_TOKEN`, `AUTH_SECRET`) | public repo | Terraform variables or `kubectl create secret` (see `infra/`) |
| Admin and approved emails | personal data | `ADMIN_EMAILS`, `APPROVED_EMAILS` settings |
| Runtime state: encounters, audit log, approvals, user-built flows, feedback, training jobs | contains emails and clinical text | `scripts/state_backup.sh` then `state_restore.sh` |
| SNOMED CT, CPT, RxNorm | licensed | put your licensed files under `data/reference/<name>/` on the new host (gitignored) |
| NCCI quarterly files | third-party terms | `scripts/fetch_ncci.py` on the new host |

## Azure Container Apps

```bash
cd infra/azure-aca
cp terraform.tfvars.example terraform.tfvars      # fill in; this file is gitignored
az login
./deploy.sh                                       # builds both images in Azure Container Registry, then applies
```
It prints the site URL. Add `<site>/api/auth/callback/google` and `<site>/api/auth/callback/microsoft-entra-id` as redirect URIs in your Google and Entra app registrations, then redeploy once if the URL changed.

The API is internal-only (no public address) and runs exactly one replica. Models and flows live on an Azure Files share; encounters live in PostgreSQL. SQLite is not used on Azure Files because SMB file locking is unreliable for it.

## Kubernetes (AKS, EKS, anything)

```bash
# push the images (any registry)
docker build -f ml/Dockerfile  -t REGISTRY/codingict-api:TAG .
docker build -f web/Dockerfile -t REGISTRY/codingict-web:TAG .
docker push ...

cd infra/k8s/overlays/aks        # or eks
kustomize edit set image codingict-api=REGISTRY/codingict-api:TAG codingict-web=REGISTRY/codingict-web:TAG
kubectl apply -f ../../base/namespace.yaml
# create the secret once (command in infra/k8s/base/secret.example.yaml) and set your host in base/ingress.yaml, then:
kubectl apply -k .
```
Cluster creation itself (AKS or EKS) is not scripted here.

## Moving the data

1. On the old host, at a quiet moment or with the API stopped:
   `ARTIFACTS=<artifacts dir> DATABASE_URL=<old db> ./scripts/state_backup.sh`
   With the application's own database login this needs Python with psycopg and no PostgreSQL client tools
   (`pg_dump` cannot read tables under row-level security with that login; the script exports them tenant by tenant
   and checks that no tenant was left out). With a superuser login it uses `pg_dump`.
2. Deploy the new host as above, stop the API.
3. `ARTIFACTS=<new artifacts dir> DATABASE_URL=<new db> CONFIRM=yes ./scripts/state_restore.sh backups/<folder>`
   Use the login the application will use on the new host: what it restores, it owns.
4. Start the API, sign in, check the review queue.

The limits of the database export, and what to do when it refuses, are in
[`OPERATIONS_RUNBOOK.md`](OPERATIONS_RUNBOOK.md) section 5.

## Not yet verified

The Terraform and Kubernetes files have been checked for syntax only. They have not been applied to a real subscription or cluster, and the container images have not been built from them. Expect to fix small things on the first run.
