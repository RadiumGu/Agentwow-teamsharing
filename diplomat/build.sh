#!/bin/bash
# 打代码包并传到自己的桶：bash build.sh <BucketName>。AgentCore 是 ARM64，所以依赖按 aarch64 下，和本机架构无关。本机 pip 太老就 PY=python3.12 bash build.sh …
set -euo pipefail
B=${1:?usage: build.sh <BucketName>}; D=$(cd "$(dirname "$0")" && pwd); W=$(mktemp -d); trap 'rm -rf "$W"' EXIT
"${PY:-python3}" -m pip install -q --disable-pip-version-check --target "$W/p" --only-binary=:all: --python-version 3.13 --implementation cp \
  --platform manylinux2014_aarch64 --platform manylinux_2_17_aarch64 --platform manylinux_2_28_aarch64 -r "$D/requirements.txt"
cp "$D/core.py" "$D/server.py" "$D/../scripts/schema.py" "$D/../raid/wire.py" "$W/p/"
find "$W/p" -name __pycache__ -type d -prune -exec rm -rf {} +
K="code/diplomat-$(cd "$W/p" && find . -type f -print0 | sort -z | xargs -0 sha256sum | sha256sum | cut -c1-12).zip"
(cd "$W/p" && python3 -m zipfile -c "$W/d.zip" ./*)
aws s3 cp --only-show-errors "$W/d.zip" "s3://$B/$K"
echo "CodeKey=$K"
