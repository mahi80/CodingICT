# CodingICT on AWS (ECS Fargate)

The AWS deployment that replaces Render. The requirements, sizing and cutover plan are in the doc
"CodingICT AWS infrastructure requirements"; this folder is that design as code. Nothing here has been applied:
it is written, formatted and validated in CI (`terraform` job), and runs only with credentials for an AWS account.

```
internet -> WAF -> load balancer (only public part) -> web (Next.js, 1-2 tasks) -> api (FastAPI, 1 task, private name)
                                                                                    |-> RDS PostgreSQL (isolated subnets)
                                                                                    |-> EFS workspace (/app/artifacts)
                                                                                    |-> Bedrock (VPC endpoint, task role)
```

| File | What it makes |
| --- | --- |
| `network.tf` | VPC over 2 Availability Zones: public, private and isolated subnets, NAT, VPC endpoints, flow logs |
| `security.tf` | the account key (KMS) and the security groups: internet -> ALB -> web -> API -> database / files |
| `data.tf` | RDS PostgreSQL (TLS forced, 35-day backups, Multi-AZ in production), EFS workspace, AWS Backup plan |
| `secrets.tf` | Secrets Manager entries: `BACKEND_TOKEN`, `AUTH_SECRET`, `DATABASE_URL` generated; the rest passed in |
| `ecs.tf` | ECR repositories (scan on push), cluster, roles, task definitions, the two services |
| `edge.tf` | load balancer, HTTPS listener, access logs, WAF (AWS managed rules + rate limits) |
| `monitoring.tf` | alarms to email (SNS), monthly budget notice, CloudTrail with locked log bucket, GuardDuty, Security Hub |
| `github.tf` | GitHub OIDC and the deploy role used by `.github/workflows/deploy-aws.yml` |

## Choices made in code

- **The API is one task**, as on Render (one instance): it holds training jobs and the paused-review state, and its
  background loops must not run twice. A deploy stops the old task before starting the new one (a minute or two of
  "API unavailable" in the web pages). Running more than one needs that state moved out first.
- **The workspace folder is on EFS**, mounted at `/app/artifacts` exactly where the Render disk is, so the app runs
  unchanged. S3 is used for logs and the audit trail.
- **AI in production is Bedrock** in the same region (`CODINGICT_LLM_PROVIDER=bedrock`), with the patient-detail shield
  forced on. `llm_provider = "openrouter"` is refused when `environment = "production"`.
- **Secrets** reach the task from Secrets Manager; the task definition holds only their ARNs.
- **Production** turns on Multi-AZ, deletion protection, two NAT gateways, 1-year logs, and refuses to plan without a
  certificate (HTTPS only).

## First run (owner, once per account)

1. Create the AWS account(s), accept the **AWS Business Associate Addendum** in AWS Artifact for each account that will
   hold patient data, and in the Bedrock console request access to the model to use in the region.
2. Create the state bucket and lock (versioned, encrypted, private), then a `backend.hcl` that is not committed:
   ```
   bucket       = "<state bucket>"
   key          = "codingict/staging.tfstate"
   region       = "ap-south-1"
   encrypt      = true
   use_lockfile = true
   ```
3. Copy `terraform.tfvars.example` to `staging.tfvars` (not committed) and fill it in. Secret values go in that file or
   in `TF_VAR_api_secret_values` / `TF_VAR_web_secret_values`.
4. Images must exist before the services can start, so the first apply is in two steps:
   ```
   terraform init -backend-config=backend.hcl
   terraform apply -var-file=staging.tfvars -target='aws_ecr_repository.repo'
   # build and push both images tagged with the commit (as deploy-aws.yml does), then:
   terraform apply -var-file=staging.tfvars -var image_tag=<commit sha>
   ```
5. Confirm the email from SNS, activate the `environment` cost allocation tag in Billing (the budget filters on it), and
   create the GitHub environment `staging` with the variables `AWS_REGION`, `AWS_DEPLOY_ROLE_ARN`, `ECS_CLUSTER`,
   `ECR_API`, `ECR_WEB` from `terraform output`. Give the `production` environment required reviewers.
6. Later deploys: Actions -> deploy-aws -> Run workflow -> staging.

## Copying the data from Render (cutover)

1. Freeze writes on Render (a maintenance window), then on the Render API shell:
   `python -m codingict.backup dump --out /tmp/cut` and archive `/app/artifacts` (`scripts/state_backup.sh` encrypts both).
2. Restore into AWS from a one-off task of the API task definition (same network, same secrets):
   `python -m codingict.backup check --in <folder>` then `restore --in <folder>`, and unpack the workspace archive onto EFS.
3. Check: the same encounter counts, the access-log and assurance hash chains verify with the same heads, Showcase
   green. Then point the domain at `load_balancer_dns`, update the Google and Microsoft OAuth callbacks to the new
   address, and keep Render read-only for a week before deleting it.

## Not covered yet

- A second database login without owner rights for the app (today one login runs migrations and the app, as on Render).
- Automatic rotation of `BACKEND_TOKEN`, `AUTH_SECRET` and the database password (rotate by `terraform apply -replace`).
- Cross-region backup copies (Hyderabad, ap-south-2) and a US region: same folder, another account and `region`.
- Prices: run the AWS Pricing Calculator on these sizes before the first apply.
