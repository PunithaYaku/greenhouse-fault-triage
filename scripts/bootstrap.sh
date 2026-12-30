#!/usr/bin/env bash
# One-time setup, run by the account owner in AWS CloudShell.
#
#   bash scripts/bootstrap.sh OWNER/REPO
#
# Creates the storage, model registry group and IAM roles from infra/bootstrap.yaml
# and prints the two GitHub repository variables to set.
set -euo pipefail
cd "$(dirname "$0")/.."

repository="${1:?Usage: bash scripts/bootstrap.sh OWNER/REPO}"
project="${PROJECT:-greenhouse-triage}"
export AWS_PAGER=""
region="${AWS_REGION:-$(aws configure get region)}"
export AWS_REGION="$region" AWS_DEFAULT_REGION="$region"
account=$(aws sts get-caller-identity --query Account --output text)

# GitHub adds numeric owner and repository IDs to the subject for repositories
# created after 15 July 2026. Set GITHUB_SUBJECT yourself for an older one.
if [[ -z "${GITHUB_SUBJECT:-}" ]]; then
  GITHUB_SUBJECT=$(curl -fsS "https://api.github.com/repos/$repository" | python3 -c '
import json, sys
repo = json.load(sys.stdin)
print("repo:{}@{}/{}@{}:ref:refs/heads/main".format(
    repo["owner"]["login"], repo["owner"]["id"], repo["name"], repo["id"]))')
fi

provider="arn:aws:iam::$account:oidc-provider/token.actions.githubusercontent.com"
create_provider=true
if aws iam get-open-id-connect-provider --open-id-connect-provider-arn "$provider" >/dev/null 2>&1; then
  # Keep managing it if this stack made it, leave it alone if someone else did.
  owned=$(aws cloudformation describe-stack-resource --stack-name "$project-bootstrap" \
    --logical-resource-id GitHubProvider --query StackResourceDetail.PhysicalResourceId \
    --output text 2>/dev/null || true)
  [[ "$owned" == "$provider" ]] || create_provider=false
fi

echo "Account $account, region $region"
echo "Trusting $GITHUB_SUBJECT"
aws cloudformation deploy --stack-name "$project-bootstrap" --template-file infra/bootstrap.yaml \
  --capabilities CAPABILITY_NAMED_IAM --no-fail-on-empty-changeset --parameter-overrides \
  "Project=$project" "GitHubSubject=$GITHUB_SUBJECT" "CreateGitHubProvider=$create_provider"

echo
echo "Set these in GitHub under Settings > Secrets and variables > Actions > Variables:"
echo "  AWS_ACCOUNT_ID = $account"
echo "  AWS_REGION     = $region"
