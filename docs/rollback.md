# Rolling back to an earlier model

Every approved version keeps its own image digest, model archive and metrics in the registry, so an earlier version can be deployed again exactly as it was.

## When to roll back

- The deployment check fails. The workflow then restores the earlier version by itself.
- Tickets for one fault type suddenly rise or stop, or engineers report wrong faults.
- `CLASSIFIER_UNAVAILABLE` or `LOW_CONFIDENCE` appears much more often than before the release.

## How to do it

1. Run `python3 scripts/review_model.py` to see which versions are approved.
2. Open **Actions → Deploy approved model → Run workflow** and enter `previous`, or a specific version number.
3. If the bad version must not come back, reject it: `python3 scripts/review_model.py 3 reject "False alarms on hot days"`.

`previous` picks the newest approved version below the live one and skips versions that were never approved. SageMaker keeps the current version answering until the restored one is ready.

## How to check that it worked

The workflow fails unless all of these are true:

| Check | Expected |
|---|---|
| Endpoint status | `InService` |
| `modelPackageVersion` in a live response | the restored version |
| `modelVersion` in the same response | the build label stored in that version's archive |
| Unsigned request | 403 |
| Known pump failure sample | still classified as `pump_failure` |

Then run `python3 scripts/demo.py triage` and confirm that new tickets show the restored registry version. Each saved ticket records the version that produced it, so tickets made by the bad version can be found and reviewed.

## Two automatic safety nets

- If a new version cannot start, CloudFormation cancels the update and keeps the old one.
- If it starts but fails the checks above, `deploy/deploy_model.py` redeploys the version that was live before and checks that one too.

There is no database to roll back. The model is stateless, and the request format is shared by every version.
