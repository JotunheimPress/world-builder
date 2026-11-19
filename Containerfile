# syntax=docker/dockerfile:1
FROM python:3.12-slim

# Metadata
LABEL org.opencontainers.image.title="World Builder"
LABEL org.opencontainers.image.description="World Builder — text-to-Godot-4 VR scene generation on KoboldCPP"

# Install OS deps (curl for health checks)
RUN apt-get update && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Install Python deps first (layer caches unless requirements change)
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# Copy application source. appcode/ carries the browser page (Pyodide + wapyt)
# and its dev wheel; engine/models/godot_builder are the server-side packages.
COPY service.py run.py ./
COPY appcode/ ./appcode/
COPY engine/ ./engine/
COPY models/ ./models/
COPY godot_builder/ ./godot_builder/

# Data directories are mounted as a volume; create them so the app
# doesn't fail if the mount is absent.
RUN mkdir -p /app/data

# KoboldCPP URL — override with -e KOBOLD_URL=http://... at runtime.
# Default assumes both containers share the same Podman network and
# the KoboldCPP container is named "koboldcpp".
ENV KOBOLD_URL=http://koboldcpp:5001

EXPOSE 7860

# HEALTHCHECK is a docker-format field with no OCI slot, so podman drops it unless the build
# passes --format docker (run-podman.sh does). Without that flag this block is silently inert.
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD curl -fs http://localhost:7860/api/health || exit 1

CMD ["python3", "-m", "uvicorn", "service:app", "--host", "0.0.0.0", "--port", "7860"]

