# Drawio webapp pin (WB-035 D-1)

The plan pane's editor is the **drawio webapp**, vendored from
`jgraph/drawio` — there is deliberately **no cloud embed service**
(spec A-4 forbids the diagrams.net embed host by name; the grep test
enforces its absence under `appcode/`).

- **Pin:** `v32.8.0` (commit `87d742c0a2dd2b730fac6a19d1896434367b6dbd`,
  released 2026-12-02), as the `lib/drawio` submodule of this repo.
- **At container build:** the Containerfile copies
  `lib/drawio/src/main/webapp/` → `/app/appcode/static/drawio/`, so the
  editor serves same-origin at **`/static/drawio/`**.
- **In a dev checkout:** `service.py` mounts the submodule path directly
  when it exists — init it first:
  `git submodule update --init lib/drawio`
- **Upgrade procedure:** `git -C lib/drawio fetch --tags && git -C
  lib/drawio checkout vX.Y.Z`, update this note, rebuild, then re-run the
  WB-035 live checks (layer panel order, Room Boundary lock, edit
  round-trip).

Layers are ours (WB-035 R-1.5): Background / Room Boundary (locked) /
Structural / Floor Decorations / Furniture / Wall Decorations / Ceiling
Decorations / 3D Game Objects / Grid.
