#!/usr/bin/env bash
# Install pinned kind and kubectl into .bin, then create a cluster for one project.
#   tools/cluster.sh 01-zero-downtime-rollout
# A project can bring its own kind.yaml. Otherwise it gets one node.
set -euo pipefail

KIND_VERSION=v0.33.0
KIND_SHA256=aee6151561422756b764a4ae28e7f44cda5af5a9eead3cc9985112b1de8d8e0d
KUBECTL_VERSION=v1.37.3
KUBECTL_SHA256=9a1b55af2795b25dd288dbef62387db9b5530087ab918d28c6ad067f2e3cb07c
NODE_IMAGE=kindest/node:v1.37.0@sha256:a1ed56cfb0e7b93589bdf97c8cd566405a265939e3620fc4f5de89adff580ae5

root=$(cd "$(dirname "$0")/.." && pwd)
bin=$root/.bin
mkdir -p "$bin"

fetch() { # name url sha256
  if ! echo "$3  $bin/$1" | sha256sum --check --status 2>/dev/null; then
    curl -fsSL --retry 3 -o "$bin/$1" "$2"
    echo "$3  $bin/$1" | sha256sum --check
    chmod +x "$bin/$1"
  fi
}

fetch kind "https://github.com/kubernetes-sigs/kind/releases/download/$KIND_VERSION/kind-linux-amd64" "$KIND_SHA256"
fetch kubectl "https://dl.k8s.io/release/$KUBECTL_VERSION/bin/linux/amd64/kubectl" "$KUBECTL_SHA256"

config=$root/${1:?usage: tools/cluster.sh PROJECT_FOLDER}/kind.yaml
[ -f "$config" ] || config=$root/tools/kind.yaml
"$bin/kind" delete cluster
"$bin/kind" create cluster --image "$NODE_IMAGE" --config "$config" --wait 120s
[ -z "${GITHUB_PATH:-}" ] || echo "$bin" >> "$GITHUB_PATH"
"$bin/kubectl" version
