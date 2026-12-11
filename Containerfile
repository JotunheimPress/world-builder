# syntax=docker/dockerfile:1
# World Builder — pytincture + wapyt, same dependency pattern as ai_ecosystem's stack-ui:
# pytincture needs Python 3.13+ (PyPI), and wapyt is NOT on PyPI — the first stages fetch
# it from GitHub at a pinned commit and build the two wheels a pytincture app needs:
#   * wapyt 0.3.1    — installed into the server's Python, where pytincture's widgetset
#                      discovery reads it;
#   * wapyt 99.99.99 — the development wheel the BROWSER installs from appcode/ (checked
#                      into this repo) with its asset manifest regenerated for that version.
FROM docker.io/library/python:3.13-slim

# Metadata
LABEL org.opencontainers.image.title="World Builder"
LABEL org.opencontainers.image.description="World Builder — text-to-Godot-4 VR scene generation on KoboldCPP"

# ── wapyt source, from GitHub ────────────────────────────────────────────────
FROM docker.io/library/python:3.13-slim AS wapyt-git
ARG WAPYT_REPO=https://github.com/WAwesome-AI/wa_pytincture_widgetset.git
# wapyt 0.3.1 (tag v0.3.1) — the commit ai_ecosystem's stack-ui pins. Bump deliberately.
ARG WAPYT_REF=c6b8d5e8842d0a9b6f3b681c5745766431d742e2
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/*
RUN git clone --filter=blob:none "$WAPYT_REPO" /src \
    && git -C /src checkout --quiet "$WAPYT_REF" \
    && rm -rf /src/.git

FROM scratch AS wapyt-src
COPY --from=wapyt-git /src /

# ── the two wapyt wheels ─────────────────────────────────────────────────────
FROM docker.io/library/python:3.13-slim AS wapyt-wheels
COPY --from=wapyt-src / /wapyt
RUN set -eu; \
    pip wheel --no-cache-dir --no-deps /wapyt -w /wheels/server; \
    cp -r /wapyt /dev-src; \
    sed -i 's/^version = ".*"$/version = "99.99.99"/' /dev-src/pyproject.toml; \
    grep -q "pytincture-assets.json" /dev-src/MANIFEST.in \
        || sed -i '1i include wapyt/pytincture-assets.json' /dev-src/MANIFEST.in; \
    python /wapyt/scripts/generate_assets_manifest.py /dev-src; \
    pip wheel --no-cache-dir --no-deps /dev-src -w /wheels/browser; \
    ls /wheels/server/wapyt-*.whl /wheels/browser/wapyt-99.99.99-py3-none-any.whl

# ── muninn wheel (WB-008 D-1 Amendment 1) ────────────────────────────────────
# requirements.txt pins `muninn @ git+https://...` for dev checkouts, but the
# build container has no git: the wheel is built here from the pinned tag and
# installed into the app stage BEFORE requirements.txt resolves (pip sees
# muninn 0.1.0a2 already installed and skips the git URL).
FROM docker.io/library/python:3.13-slim AS muninn-git
ARG MUNINN_REPO=https://github.com/JotunheimPress/muninn.git
# muninn v0.1.0a2 — the commit world-builder's requirements.txt pins. Bump deliberately.
ARG MUNINN_REF=00a015009ee71c8dddeca51a27c8fdac0119a09c
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/*
RUN git clone --filter=blob:none "$MUNINN_REPO" /muninn \
    && git -C /muninn checkout --quiet "$MUNINN_REF" \
    && rm -rf /muninn/.git

FROM docker.io/library/python:3.13-slim AS muninn-wheels
COPY --from=muninn-git /muninn /muninn
RUN pip wheel --no-cache-dir --no-deps /muninn -w /wheels/server \
    && ls /wheels/server/muninn-*.whl

# ── bifrost, the shared auth package (WB-042 R-7; ../bifrost) ────────────────
# PRIVATE as muninn is: run-podman.sh passes the local checkout; the pinned
# clone is the fallback.
#   podman build --build-context bifrost-src=../bifrost .
FROM docker.io/library/python:3.13-slim AS bifrost-git
ARG BIFROST_REPO=https://github.com/JotunheimPress/bifrost.git
# The commit npc_maker's Containerfile pins (2026-12); bump with it, deliberately.
ARG BIFROST_REF=8d01517d8e3939fca370fb093f7a4fabfe35f460
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/*
RUN git clone --filter=blob:none "$BIFROST_REPO" /src \
    && git -C /src checkout --quiet "$BIFROST_REF" \
    && rm -rf /src/.git

FROM scratch AS bifrost-src
COPY --from=bifrost-git /src /


# ── the app ──────────────────────────────────────────────────────────────────
FROM docker.io/library/python:3.13-slim

LABEL org.opencontainers.image.title="World Builder"
LABEL org.opencontainers.image.description="World Builder — text-to-Godot-4 VR scene generation on KoboldCPP"

# curl for health checks
RUN apt-get update && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Install Python deps first (layer caches unless requirements change).
# requirements.txt's `muninn @ git+...` pin is for dev checkouts — pip
# ALWAYS re-fetches direct-URL requirements and this stage has no git, so
# the line is stripped here: the container gets the SAME pinned version
# (v0.1.0a2) from the wheel built in the muninn stage above.
COPY requirements.txt ./
RUN sed -i '/^muninn @ git+/d' requirements.txt
COPY --from=wapyt-wheels /wheels/server /wheels/server
COPY --from=muninn-wheels /wheels/server /wheels/server-muninn
RUN pip install --no-cache-dir --no-deps /wheels/server-muninn/muninn-*.whl \
        /wheels/server/wapyt-*.whl \
    && pip install --no-cache-dir -r requirements.txt
# Bifrost (WB-042 R-7): verifying jp-auth tokens for /api/v1. The [fastapi]
# extra is httpx + fastapi pins bifrost itself needs.
COPY --from=bifrost-src / /tmp/bifrost
RUN pip install --no-cache-dir "/tmp/bifrost[fastapi]" && rm -rf /tmp/bifrost

# Copy application source. appcode/ carries the browser page (Pyodide + wapyt)
# and its dev wheel; engine/models/godot_builder are the server-side packages.
COPY service.py run.py userdata.py VERSION ./
COPY appcode/ ./appcode/
COPY engine/ ./engine/
COPY models/ ./models/
COPY godot_builder/ ./godot_builder/
COPY templates/ ./templates/

# WB-035 D-1: the drawio plan pane's webapp — vendored from the lib/drawio
# submodule (jgraph/drawio, pinned v32.8.0; init it before building:
# git submodule update --init lib/drawio). Served same-origin at
# /static/drawio — there is deliberately NO cloud embed (A-4).
COPY lib/drawio/src/main/webapp/ ./appcode/static/drawio/

# Data directories are mounted as a volume; create them so the app
# doesn't fail if the mount is absent.
RUN mkdir -p /app/data

# KoboldCPP URL — override with -e KOBOLD_URL=http://... at runtime.
# Default assumes both containers share the same Podman network and
# the KoboldCPP container is named "koboldcpp".
ENV KOBOLD_URL=http://koboldcpp:5001

# WB-031: run the WB-010 inbox watcher inside the container (in-process
# daemon thread in service.py) so Build produces a .tscn without a
# separately-started `python -m godot_builder watch`.
ENV WB_BUILDER_WATCH=1

EXPOSE 7860

# HEALTHCHECK is a docker-format field with no OCI slot, so podman drops it unless the build
# passes --format docker (run-podman.sh does). Without that flag this block is silently inert.
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD curl -fs http://localhost:7860/api/health || exit 1

CMD ["python3", "-m", "uvicorn", "service:app", "--host", "0.0.0.0", "--port", "7860"]

