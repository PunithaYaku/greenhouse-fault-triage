#!/usr/bin/env bash
# Build both images, push them to ECR and write their pinned references to a file.
# The build flags matter: SageMaker and Lambda reject multi-part OCI manifests, so the
# images are pushed as single-platform Docker manifests. Learned from the workshop repository.
set -euo pipefail
cd "$(dirname "$0")/.."

version="${1:?Usage: publish_images.sh VERSION OUTPUT_FILE}"
output="${2:?Usage: publish_images.sh VERSION OUTPUT_FILE}"
project="${PROJECT:-greenhouse-triage}"
account=$(aws sts get-caller-identity --query Account --output text)
registry="$account.dkr.ecr.${AWS_REGION:?Set AWS_REGION}.amazonaws.com"

# Public image registries sometimes answer 429, so a build gets a few attempts.
retry() {
  local pause
  for pause in 10 30 60; do
    "$@" && return 0
    echo "Failed, trying again in $pause seconds" >&2
    sleep "$pause"
  done
  "$@"
}

aws ecr get-login-password | docker login --username AWS --password-stdin "$registry"
: > "$output"
for target in steps serving; do
  tag="$target-$version"
  retry docker buildx build --platform linux/amd64 --provenance=false --sbom=false \
    --target "$target" --tag "$registry/$project:$tag" \
    --output type=registry,oci-mediatypes=false ml
  digest=$(aws ecr describe-images --repository-name "$project" --image-ids "imageTag=$tag" \
    --query 'imageDetails[0].imageDigest' --output text)
  [[ "$digest" =~ ^sha256:[0-9a-f]{64}$ ]] || { echo "No digest for $tag" >&2; exit 1; }
  echo "${target^^}_IMAGE=$registry/$project@$digest" >> "$output"
  echo "Pushed $tag as $digest"
done
