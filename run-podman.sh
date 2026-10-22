#!/usr/bin/env bash
# ============================================================
# Rhapsode — Podman run script (no compose required)
# ============================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
IMAGE="localhost/ai-story-maker:latest"
CONTAINER="ai-story-maker"
NETWORK="ai-net"
PORT="7860"

# ---- Parse flags -------------------------------------------
REBUILD=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --rebuild|-r) REBUILD=1; shift ;;
    --port|-p)    PORT="$2"; shift 2 ;;
    --help|-h)
      echo "Usage: $0 [--rebuild] [--port PORT]"
      echo "  --rebuild   Force a fresh image build"
      echo "  --port PORT Host port to expose (default: 7860)"
      exit 0 ;;
    *) echo "Unknown flag: $1"; exit 1 ;;
  esac
done

# ---- Build image if missing or rebuild requested -----------
if [[ "$REBUILD" -eq 1 ]] || ! podman image exists "$IMAGE"; then
  echo "==> Building image $IMAGE …"
  podman build --format docker -t "$IMAGE" -f "$SCRIPT_DIR/Containerfile" "$SCRIPT_DIR"
fi

# ---- Stop and remove any existing container ----------------
if podman container exists "$CONTAINER"; then
  echo "==> Removing existing container $CONTAINER …"
  podman rm -f "$CONTAINER"
fi

# ---- Ensure host data dirs exist ---------------------------
mkdir -p "$SCRIPT_DIR/data/sessions" "$SCRIPT_DIR/data/scenarios" "$SCRIPT_DIR/data/characters" \
         "$SCRIPT_DIR/data/rhapsode"

# ---- Determine network & KoboldCPP URL ---------------------
if podman network exists "$NETWORK"; then
  NET_ARG="--network=$NETWORK"
  KOBOLD_URL="http://koboldcpp:5001"
  echo "==> Joining network: $NETWORK (KoboldCPP reachable by container name)"
else
  # Fallback: host networking — localhost:5001 works directly
  NET_ARG="--network=host"
  KOBOLD_URL="http://localhost:5001"
  echo "==> Network '$NETWORK' not found; falling back to host networking"
fi

# ---- Run ---------------------------------------------------
echo "==> Starting $CONTAINER on port $PORT …"
podman run -d \
  --name "$CONTAINER" \
  --restart unless-stopped \
  $NET_ARG \
  -p "${PORT}:7860" \
  -e "KOBOLD_URL=${KOBOLD_URL}" \
  -v "$SCRIPT_DIR/data/sessions:/app/data/sessions:z" \
  -v "$SCRIPT_DIR/data/scenarios:/app/data/scenarios:z" \
  -v "$SCRIPT_DIR/data/characters:/app/data/characters:z" \
  -v "$SCRIPT_DIR/data/rhapsode:/app/data/rhapsode:z" \
  "$IMAGE"

echo ""
echo "✓  Rhapsode is running."
echo "   Open: http://localhost:${PORT}"
echo "   Logs: podman logs -f $CONTAINER"
echo "   Stop: podman stop $CONTAINER"
