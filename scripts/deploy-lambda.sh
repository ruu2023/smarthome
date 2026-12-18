#!/usr/bin/env bash
# Deploy lambda/alexa-controller to the AWS Lambda function of the same name.
# Only the code is updated; environment variables (JEV_API_KEY, SMARTHOME_TOKEN, ...)
# are managed on the Lambda function itself and never stored in this repository.
set -Eeuo pipefail

FUNCTION_NAME="${FUNCTION_NAME:-alexa-controller}"
AWS_REGION="${AWS_REGION:-ap-northeast-1}"

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
src_dir="$repo_root/lambda/alexa-controller"
build_dir="$(mktemp -d)"
trap 'rm -rf "$build_dir"' EXIT

python3 -m py_compile "$src_dir/lambda_function.py"

zip_path="$build_dir/function.zip"
(cd "$src_dir" && zip -q -X "$zip_path" lambda_function.py)

printf 'Deploying %s to Lambda %s (%s)\n' "$src_dir" "$FUNCTION_NAME" "$AWS_REGION"

aws lambda update-function-code \
  --function-name "$FUNCTION_NAME" \
  --region "$AWS_REGION" \
  --zip-file "fileb://$zip_path" \
  --query '{Version:Version,LastModified:LastModified,CodeSha256:CodeSha256}' \
  --output table

aws lambda wait function-updated-v2 --function-name "$FUNCTION_NAME" --region "$AWS_REGION"
echo "Lambda deployment finished."
