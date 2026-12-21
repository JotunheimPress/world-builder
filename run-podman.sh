#!/usr/bin/env bash
# ============================================================
# World Builder — Podman run script (no compose required)
# Registered in ai-stack via ./frontend.json (port 7880).
# ============================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
IMAGE="localhost/world-builder:latest"
CONTAINER="world-builder"
NETWORK="ai-net"
PORT="7880"   # host port; the container listens on 7860 internally

# ---- Parse flags -------------------------------------------
REBUILD=0
BONLY=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --rebuild|-r) REBUILD=1; shift ;;
    --build-only|-b) BONLY=1; shift ;;
    --port|-p)    PORT="$2"; shift 2 ;;
    --help|-h)
      echo "Usage: $0 [--rebuild] [--build-only] [--port PORT]"
      echo "  --rebuild     Force a fresh image build"
      echo "  --build-only  Build the image and exit (stack frontend add/update runs this)"
      echo "  --port PORT   Host port to expose (default: 7880)"
      exit 0 ;;
    *) echo "Unknown flag: $1"; exit 1 ;;
  esac
done

# ---- Build image if missing or rebuild requested -----------
# WB-047 #46.3: the sibling bifrost checkout is OPTIONAL — run-podman.sh
# passed the build context unconditionally, so the Containerfile's
# pinned-clone fallback never ran and a machine without ../bifrost
# couldn't build at all. Pass the context only when the checkout exists.
BIFROST_ARGS=()
if [[ -d "$SCRIPT_DIR/../bifrost" ]]; then
  BIFROST_ARGS=(--build-context "bifrost-src=$SCRIPT_DIR/../bifrost")
else
  echo "==> No sibling ../bifrost checkout; building bifrost from the pinned commit"
fi
if [[ "$REBUILD" -eq 1 ]] || ! podman image exists "$IMAGE"; then
  echo "==> Building image $IMAGE …"
  podman build --format docker "${BIFROST_ARGS[@]}" \
    -t "$IMAGE" -f "$SCRIPT_DIR/Containerfile" "$SCRIPT_DIR"
elif [[ "$BONLY" -eq 1 ]]; then
  echo "==> Rebuilding image $IMAGE (code may have changed) …"
  podman build --format docker "${BIFROST_ARGS[@]}" \
    -t "$IMAGE" -f "$SCRIPT_DIR/Containerfile" "$SCRIPT_DIR"
fi
if [[ "$BONLY" -eq 1 ]]; then
  echo "✓ image $IMAGE ready (--build-only: not starting)"
  exit 0
fi

# ---- Stop and remove any existing container ----------------
if podman container exists "$CONTAINER"; then
  echo "==> Removing existing container $CONTAINER …"
  podman rm -f "$CONTAINER"
fi

# ---- Ensure host data dir exists ---------------------------
mkdir -p "$SCRIPT_DIR/data"

# ---- User data root (jp-parent docs/design-user-data-root.md) ----
# Pantheon AI Ecosystem passes JOTUNHEIM_USER_ROOT (the host path) and creates it; run by hand
# it is ~/jotunheimPress. podman can't mount a missing folder, so make sure it exists. The app
# creates world-builder/ inside it on first save.
USER_ROOT="${JOTUNHEIM_USER_ROOT:-$HOME/jotunheimPress}"
mkdir -p "$USER_ROOT"

# ---- Scene-check harness (WB-021, development only) --------
# Mounted only where it is set up: SCENE_CHECK_DIR names an existing folder, or ~/scene_check
# exists. Elsewhere (a fresh install, or started from the stack's dashboard, whose $HOME is not
# yours) it is left out, and the builder watcher skips the sync (service.py).
SCENE_ARGS=()
SCENE_DIR="${SCENE_CHECK_DIR:-$HOME/scene_check}"
if [[ -d "$SCENE_DIR" ]]; then
  SCENE_ARGS=(-v "$SCENE_DIR:/root/scene_check:z" -e "SCENE_CHECK_DIR=/root/scene_check")
fi

# ---- Determine network & KoboldCPP URL ---------------------
if podman network exists "$NETWORK"; then
  NET_ARG="--network=$NETWORK"
  KOBOLD_URL="http://koboldcpp:5001"
  JP_AUTH_URL_VAL="${JP_AUTH_URL:-http://jp-auth:8080}"
  COMFYUI_URL_VAL="${COMFYUI_BASE_URL:-http://comfyui:8188}"
  echo "==> Joining network: $NETWORK (KoboldCPP reachable by container name)"
else
  # Fallback: host networking — localhost:5001 works directly
  NET_ARG="--network=host"
  KOBOLD_URL="http://localhost:5001"
  JP_AUTH_URL_VAL="${JP_AUTH_URL:-http://localhost:8080}"
  COMFYUI_URL_VAL="${COMFYUI_BASE_URL:-http://localhost:8188}"
  echo "==> Network '$NETWORK' not found; falling back to host networking"
fi

# ---- Map-draw profile passthrough (WB_MAP_*; engine/comfy/graphs.py) ----
# Every WB_MAP_* the host set reaches the container; unset ones take the
# engine defaults (a host without the default checkpoint can now actually
# point the launcher at what it has).
WB_MAP_ARGS=()
for K in WB_MAP_FAMILY WB_MAP_CHECKPOINT WB_MAP_NEGATIVE WB_MAP_WIDTH \
         WB_MAP_HEIGHT WB_MAP_STEPS WB_MAP_CFG WB_MAP_SAMPLER \
         WB_MAP_SCHEDULER WB_MAP_LORA WB_MAP_LORA_STRENGTH \
         WB_MAP_CONTROLNET WB_MAP_CONTROL_STRENGTH WB_MAP_CONTROL_SOURCE \
         WB_MAP_LABELS WB_MAP_TIMEOUT; do
  if [[ -n "${!K:-}" ]]; then
    WB_MAP_ARGS+=(-e "$K=${!K}")
  fi
done

# ---- Run ---------------------------------------------------
echo "==> Starting $CONTAINER on port $PORT …"
podman run -d \
  --name "$CONTAINER" \
  --restart unless-stopped \
  $NET_ARG \
  -p "${PORT}:7860" \
  -e "KOBOLD_URL=${KOBOLD_URL}" \
  -e "FORTUNA_URL=http://fortuna:8009" \
  -e "JP_AUTH_URL=${JP_AUTH_URL_VAL}" \
  -e "COMFYUI_BASE_URL=${COMFYUI_URL_VAL}" \
  -e "WB_API_AUTH=${WB_API_AUTH:-1}" \
  "${WB_MAP_ARGS[@]}" \
  -v "$SCRIPT_DIR/data:/app/data:z" \
  -v "$USER_ROOT:/root/jotunheimPress:z" \
  -e "JOTUNHEIM_USER_ROOT=/root/jotunheimPress" \
  "${SCENE_ARGS[@]}" \
  "$IMAGE"

echo ""
echo "✓  World Builder is running."
echo "   Open: http://localhost:${PORT}"
echo "   Logs: podman logs -f $CONTAINER"
echo "   Stop: podman stop $CONTAINER"
