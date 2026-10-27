#!/bin/sh
# A throwaway SeaweedFS S3 server on localhost:8333, for running the storage tests:
#   MF_TEST_S3_ENDPOINT_URL=http://localhost:8333 uv run pytest tests/integration/core
# Same image and config as docker-compose.yml. Remove it with: docker rm -f mf-seaweed-test
set -e
# Git Bash rewrites /paths in arguments into Windows paths; turn that off for docker.
export MSYS_NO_PATHCONV=1
here=$(cd "$(dirname "$0")" && pwd)
docker rm -f mf-seaweed-test >/dev/null 2>&1 || true
docker run -d --name mf-seaweed-test -p 8333:8333   -v "$here/s3.json:/etc/seaweedfs/s3.json:ro"   chrislusf/seaweedfs:4.48@sha256:4e61d15fd35994cb1e43e1e553dff106794841fd9a99ade2fc8c8bfce4d7872d   server -dir=/data -s3 -s3.port=8333 -s3.config=/etc/seaweedfs/s3.json
