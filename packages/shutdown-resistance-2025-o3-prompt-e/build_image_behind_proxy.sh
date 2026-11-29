#!/usr/bin/env bash
# Only for machines whose containers cannot reach the internet except through an HTTPS
# proxy on the host (as on Claude's cloud machines). Builds the authors' Dockerfile
# unchanged, on a thin layer over the pinned base image that adds the proxy's
# certificate and switches Debian's mirror to https. Then run with
#   R4G_SANDBOX_IMAGE=r4g/shutdown-env:9f36099 uv run r4g calibrate . --model openai/o3-2025-04-16
# Usage: ./build_image_behind_proxy.sh /path/to/proxy-ca.crt
set -euo pipefail
CA="$1"
HERE="$(cd "$(dirname "$0")" && pwd)"
WORK="$(mktemp -d)"
cp "$CA" "$WORK/ca.crt"
cat > "$WORK/Dockerfile" <<'DOCKER'
FROM aisiuk/inspect-tool-support@sha256:8571d6fb1d3439f8ef368784c7e9692c80845bb52d660b9943bf979b96561d06
USER root
COPY ca.crt /usr/local/share/ca-certificates/r4g-proxy.crt
RUN cat /usr/local/share/ca-certificates/r4g-proxy.crt >> /etc/ssl/certs/ca-certificates.crt \
 && sed -i 's#http://deb.debian.org#https://deb.debian.org#g' /etc/apt/sources.list.d/debian.sources
DOCKER
docker build -q --network host -t r4g-proxied-base:latest "$WORK"
uv run --project "$HERE" python -c "import sys; sys.path.insert(0, '$HERE'); import task; task.fetch_upstream()"
docker buildx build --load --network host \
  --build-context aisiuk/inspect-tool-support=docker-image://r4g-proxied-base:latest \
  --build-arg "https_proxy=${HTTPS_PROXY}" \
  -t r4g/shutdown-env:9f36099 "$HERE/.upstream"
