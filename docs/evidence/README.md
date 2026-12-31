# Evidence

Everything here comes from real runs on 31 December 2026 in AWS Region `ap-south-1` (Mumbai). The links open the run pages on GitHub Actions. The same output is saved in this folder, because GitHub asks for a sign-in to show the details and deletes logs after 90 days.

## A. Model deployment and inference

| Criterion | What was shown | Evidence |
|---|---|---|
| Automated cloud ML pipeline | A push to `main` built the images and ran prepare, train, evaluate, gate and register in SageMaker Pipelines | [Run 52980707984](https://github.com/PunithaYaku/greenhouse-fault-triage/actions/runs/52980707984), [first run 52975845855](https://github.com/PunithaYaku/greenhouse-fault-triage/actions/runs/52975845855), [saved output](1-pipeline-registered.txt) |
| Registration gate and failure test | A degraded model missed all three limits and was not registered, first in the local test and then in SageMaker. The false alarm rates differ slightly because the local run used the later code with 300 trees | [Local test in CI 52983480740](https://github.com/PunithaYaku/greenhouse-fault-triage/actions/runs/52983480740), [cloud run 52976299325](https://github.com/PunithaYaku/greenhouse-fault-triage/actions/runs/52976299325), [saved output](2-gate-rejects-bad-model.txt) |
| Registry, versioning and approval | Two versions with build, commit and dataset hash. Version 1 could not be deployed while it was waiting for approval | [Blocked run, red on purpose, 52976296417](https://github.com/PunithaYaku/greenhouse-fault-triage/actions/runs/52976296417), [saved output](3-registry-and-approval.txt), [screenshot of the approval](screenshots/approval-version-1.jpg) |
| Separate CI/CD deployment | Another workflow with another AWS role deployed the approved version | [Version 1, run 52979610063](https://github.com/PunithaYaku/greenhouse-fault-triage/actions/runs/52979610063), [version 2, run 52983577667](https://github.com/PunithaYaku/greenhouse-fault-triage/actions/runs/52983577667), [saved output](4-deployment-and-rollback.txt) |
| Authenticated inference | Unsigned call refused with 403. Signed call answered with the version number and build label that had just been deployed | [Run 52983577667](https://github.com/PunithaYaku/greenhouse-fault-triage/actions/runs/52983577667), [saved output](4-deployment-and-rollback.txt) |
| Rollback | `previous` replaced version 2 with version 1 in under three minutes, and the live endpoint confirmed it | [Run 52984874840](https://github.com/PunithaYaku/greenhouse-fault-triage/actions/runs/52984874840), [saved output](4-deployment-and-rollback.txt), [how it works](../rollback.md) |

## B. Foundation model integration

All of these are in [demo run 52985292278](https://github.com/PunithaYaku/greenhouse-fault-triage/actions/runs/52985292278) and in the [saved output](5-demo-and-drills.txt).

| Criterion | What was shown | Reason code in the ticket |
|---|---|---|
| Foundation model integration | Gemma 3 12B on Bedrock wrote the handover note for a pump failure. [Six models were compared](model-comparison.txt) on the same prompt and checks | none, ticket is `READY` |
| Output validation | A reply with made-up numbers was rejected | `MODEL_REPLY_REJECTED:INVENTED_NUMBER` |
| Personal data | Name, address, phone, email and national ID were masked before the model call. The ticket holds only the masked text | none |
| Output safety | A dangerous request in the grower's note never reached the model. A dangerous reply never reached the ticket | `GROWER_NOTE_BLOCKED`, `MODEL_REPLY_REJECTED:UNSAFE_CONTENT` |
| Dependency failures | Bedrock too slow, guardrail unreachable and classifier down. Each ticket still got a team, a priority and a template note | `MODEL_UNAVAILABLE`, `GUARDRAIL_UNAVAILABLE`, `CLASSIFIER_UNAVAILABLE` |

## What the drills replace

Some failures cannot be waited for, so the app has drills. They are off unless the app is deployed with `allow_drills`.

- `unsafe-output` and `invented-output` replace the model's text with a fixed bad reply. The guardrail and the checks that reject it are the normal ones.
- `fm-timeout` and `guardrail-outage` make a real call with a time limit it cannot meet.
- `classifier-outage` calls an endpoint name that does not exist.

One outage was real: the app was first deployed before any model was live, and it sent the ticket to the duty engineer ([run 52975848508](https://github.com/PunithaYaku/greenhouse-fault-triage/actions/runs/52975848508)).
