#!/bin/bash
set -euo pipefail

# Usage: ./install-packages.sh <type>
# Supported types: node, pip

TYPE="${1:?Usage: install-packages.sh <type>}"

echo "Installing packages for type: $TYPE"

case "$TYPE" in
node)
  npm ci --omit=dev --ignore-scripts
  ;;
pip)
  PYTHON_VERSION=$(jq -er '.runtimes | select(length == 1) | .[0] | ltrimstr("python")' config.json) || {
    echo "ERROR: a pip layer needs exactly one runtime in config.json" >&2
    exit 1
  }
  # Build in the Lambda image so wheels match the runtime's Python and glibc.
  docker run --rm --platform linux/amd64 --entrypoint pip -v "$PWD:/layer" -w /layer \
    "public.ecr.aws/lambda/python:$PYTHON_VERSION" \
    install --require-hashes --only-binary=:all: -r requirements.txt --target python
  ;;
*)
  echo "ERROR: Unknown package type: $TYPE" >&2
  echo "Supported types: node, pip" >&2
  exit 1
  ;;
esac

echo "Package installation completed for type: $TYPE"
