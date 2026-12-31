#!/usr/bin/env bash
# Delete everything this project created. Run by the account owner in CloudShell
# after the evidence has been captured. Asks once before it starts.
set -euo pipefail

project="${PROJECT:-greenhouse-triage}"
export AWS_PAGER=""
region="${AWS_REGION:-$(aws configure get region)}"
export AWS_DEFAULT_REGION="$region"
account=$(aws sts get-caller-identity --query Account --output text)
bucket="$project-$account-$region"

read -r -p "Delete every $project resource in account $account, region $region? Type yes: " answer
[[ "$answer" == yes ]] || { echo "Nothing was deleted."; exit 1; }

delete_stack() {
  if aws cloudformation describe-stacks --stack-name "$1" >/dev/null 2>&1; then
    echo "Deleting stack $1"
    aws cloudformation delete-stack --stack-name "$1"
    aws cloudformation wait stack-delete-complete --stack-name "$1"
  fi
}

delete_stack "$project-app"
delete_stack "$project-endpoint"
if aws sagemaker describe-pipeline --pipeline-name "$project" >/dev/null 2>&1; then
  echo "Deleting the SageMaker pipeline"
  aws sagemaker delete-pipeline --pipeline-name "$project" >/dev/null
fi
if aws lambda get-function --function-name "$project-steps" >/dev/null 2>&1; then
  echo "Deleting the step function"
  aws lambda delete-function --function-name "$project-steps"
fi
for arn in $(aws sagemaker list-model-packages --model-package-group-name "$project" \
    --query 'ModelPackageSummaryList[].ModelPackageArn' --output text 2>/dev/null); do
  echo "Deleting registry version ${arn##*/}"
  aws sagemaker delete-model-package --model-package-name "$arn"
done
if aws s3api head-bucket --bucket "$bucket" 2>/dev/null; then
  aws s3 rm "s3://$bucket" --recursive --only-show-errors
fi
delete_stack "$project-bootstrap"

echo "Left over endpoints (should be empty):"
aws sagemaker list-endpoints --name-contains "$project" --query 'Endpoints[].EndpointName' --output text
echo "Done. The GitHub OIDC provider is kept because other repositories may use it."
