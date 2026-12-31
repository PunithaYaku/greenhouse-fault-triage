# Greenhouse fault triage

Continuous assessment for Applied AI Deployment, CS5804, MSc in Data Science and AI, University of Moratuwa. Index number 268432X.

When a greenhouse controller raises an alarm, an on-call service engineer has to work out what failed and brief the technician who goes to site. This prototype does the first pass:

1. A **custom ML model** on Amazon SageMaker reads 14 sensor values and predicts the fault type. The fault type decides which team gets the ticket.
2. A **managed foundation model** on Amazon Bedrock (Gemma 3 12B) turns the prediction, the readings and the grower's note into a short handover note.

All data is synthetic. Every name, phone number, address and ID in the test files is made up.

![Architecture](docs/architecture/architecture.png)

| Document | What it covers |
|---|---|
| [Technical decision note](docs/technical-decision-note.pdf) | One page on the main decisions |
| [Evidence](docs/evidence/README.md) | Proof for each marking criterion |
| [Rollback](docs/rollback.md) | How to go back to an earlier model and check it |
| [Reused code and AI assistance](NOTICE.md) | What came from the workshop, what is new, and how AI was used |

## Try it without a cloud account

Needs Python 3.13.

```bash
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt

python pipeline/run_local.py --profile release        # passes the gate
python pipeline/run_local.py --profile degraded       # is rejected, exit code 3
python -m pytest -q
```

The degraded run trains on data that lost the irrigation channels. It uses the same scripts as the cloud pipeline, and the decision is read from the condition step in the generated pipeline definition, so the test covers the real gate.

## Release criteria

A model is registered only if it meets all three limits on ten greenhouses it never saw in training. The limits are in [`ml/release_gate.json`](ml/release_gate.json).

| Criterion | Limit | Why |
|---|---|---|
| `critical_recall` | at least 0.90 | Lowest recall across pump failure and irrigation blockage. Missing one can damage a soilless crop within hours. |
| `macro_f1` | at least 0.85 | Each fault goes to a different team, so a rare fault counts as much as a common one. |
| `false_alarm_rate` | at most 0.10 | Too many false tickets and engineers stop trusting them. |

## Run it in AWS

You need an AWS account, a GitHub repository with this code on `main`, and AWS CloudShell in the Region you want to use (tested in `ap-south-1`).

**1. One-time setup.** In CloudShell:

```bash
git clone https://github.com/OWNER/REPO.git && cd REPO
bash scripts/bootstrap.sh OWNER/REPO
```

This creates the storage, the model registry group and the IAM roles from [`infra/bootstrap.yaml`](infra/bootstrap.yaml). GitHub signs in through OIDC, so there are no AWS keys to store.

**2. Tell GitHub where to deploy.** Under **Settings → Secrets and variables → Actions**, add the secret `AWS_ACCOUNT_ID` and the variable `AWS_REGION`. The account ID is not a credential. Storing it as a secret keeps it out of public logs.

**3. Build a model.** Run **Actions → Model pipeline**. It builds the images, runs the SageMaker pipeline and registers a version as `PendingManualApproval`. Choose `degraded` to see the gate reject a model in the cloud.

**4. Review and approve it.** In CloudShell, as yourself:

```bash
python3 scripts/review_model.py                        # list versions
python3 scripts/review_model.py 1                      # show the metrics
python3 scripts/review_model.py 1 approve "Meets all limits on unseen sites"
```

**5. Deploy it.** Run **Actions → Deploy approved model** with `latest` or a version number. It refuses anything that is not approved. After deploying, it checks that an unsigned request gets 403 and that a signed request returns the expected version.

**6. Deploy the triage app.** Run **Actions → Deploy triage app**. Set `allow_drills` to `true` if you want to run the failure drills.

**7. Use it.**

```bash
python3 scripts/demo.py model      # unsigned and signed call to the model
python3 scripts/demo.py triage     # the full workflow
python3 scripts/demo.py all        # including every failure drill
```

**Actions → Demo and failure drills** runs the same commands and keeps the output on the run page.

Two choices make this work on a brand-new AWS account:

- The pipeline steps run in Lambda, not on SageMaker training instances. The dataset is small enough to train in seconds, and new accounts often start with a quota of zero instances. A larger dataset would only need `TrainModel` changed to a training job: `ml/train.py` already follows SageMaker's folder layout.
- The foundation model is called through Bedrock's OpenAI-compatible endpoint. On the account used here, the standard Bedrock endpoint had a quota of zero for every model.

## What happens when something goes wrong

A ticket always comes back with a team and a priority. Both come from plain rules in [`routing.py`](app/triage/routing.py), never from the foundation model.

| Problem | Result | Reason code |
|---|---|---|
| Model endpoint is down | Goes to the duty engineer as P1 | `CLASSIFIER_UNAVAILABLE` |
| Personal data cannot be checked | Foundation model is not called, template note | `GUARDRAIL_UNAVAILABLE` |
| Grower's note asks for something dangerous | Note is withheld, template note | `GROWER_NOTE_BLOCKED` |
| Bedrock is slow, throttled or down | Template note after one retry | `MODEL_UNAVAILABLE` |
| Reply is unsafe, malformed or has invented numbers | One retry, then template note | `MODEL_REPLY_REJECTED` |
| Classifier is unsure | Flagged for a person | `LOW_CONFIDENCE` |

Each of these sets the ticket to `NEEDS_REVIEW`. Rejected text is dropped. It does not reach the caller, the ticket table or the logs.

## Repository map

```text
data/                  synthetic dataset and its generator
ml/                    data split, training, evaluation, serving, release limits, Dockerfile
pipeline/              SageMaker pipeline definition, publisher, local run and local gate
infra/                 CloudFormation: one-time setup, endpoint, triage app
deploy/                deployment and verification of approved models and the app
app/triage/            the triage workflow that runs in Lambda
events/                synthetic requests used by the tests and the demo
scripts/               setup, model review, foundation model comparison, demo client, clean-up
tests/                 unit, contract and failure tests
.github/workflows/     ci, model-pipeline, deploy-model, deploy-app, demo
```

## Cost and clean-up

Nothing runs while idle: the pipeline steps are Lambda calls and the endpoint is serverless. The paid parts are a few seconds of compute per run, image storage and a few Bedrock calls. When you have captured your evidence, delete everything from CloudShell:

```bash
bash scripts/cleanup.sh
```
