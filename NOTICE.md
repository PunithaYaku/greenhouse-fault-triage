# Reused code, own work and AI assistance

## Reused from the workshop

The starting point was the code shared in the Applied AI Deployment workshop, both MIT licensed:

| Repository | Version read | Copyright |
|---|---|---|
| [rav94/sagemaker-ai-signal-to-action-workshop](https://github.com/rav94/sagemaker-ai-signal-to-action-workshop) | `5454c52` | 2026 Ravindu Fernando |
| [rav94/ai-signal-insight-action-workshop](https://github.com/rav94/ai-signal-insight-action-workshop) | `74b0a0e` | 2026 Emojot Inc. |

| File here | What was adapted |
|---|---|
| `ml/Dockerfile` | One base image with separate stages for the pipeline steps and for serving |
| `ml/serve.py` | The standard-library HTTP server and its request limits |
| `ml/evaluate.py` | Evaluating the packaged archive instead of the in-memory model |
| `pipeline/definition.py` | Emitting native SageMaker Pipelines JSON from Python, and the shape of the condition and register steps |
| `infra/bootstrap.yaml` | IAM permissions for the pipeline and the endpoint, and GitHub sign-in through OIDC |
| `deploy/deploy_model.py` | Checking the approval status first, and checking the version in a live response afterwards |
| `scripts/publish_images.sh` | Build flags that give SageMaker a manifest it accepts |
| `scripts/smoke_containers.sh` | Running the real containers locally before any cloud run |
| `app/triage/guardrail.py` | Calling a Bedrock guardrail from the application |

## New in this repository

- The greenhouse fault use case, the synthetic data generator and its fault patterns
- The data preparation step with whole sites held out, and the three release criteria with their reasons
- Running the pipeline steps in Lambda instead of on SageMaker instances (`ml/steps.py`)
- The failure test that reads the gate from the real pipeline definition, and the degraded training profile
- Separate build and release roles, with approval explicitly denied to both
- The serverless endpoint, `latest`, `previous` and automatic restore in the deployment script
- The triage workflow: masking before the model call, fact and safety checks, templates, reason codes and drills
- The guardrail policy, the Bedrock client with its time limit and retry, the model comparison, and all tests

## AI assistance

Claude (Anthropic) was used to write most of the code, tests, templates and documentation in this repository, and to help run the deployment. It also edited the demo video, which shows recorded live runs with the author's own voice.
