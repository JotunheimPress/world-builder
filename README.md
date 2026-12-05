# World Builder

Prompt-to-scene generation for table-top role-playing and worldbuilding,
part of the Jotunheim Press ai-stack.

Describe a room in plain language and World Builder turns it into a
placed, connected 3D scene for the Godot engine — plus an editable 2D
plan map — using local AI services (no cloud, no API keys).

## How it works

- **Generate**: your prompt goes to a local LLM (KoboldCPP) which
  extracts a structured intent (inventory, counts, rough placement);
  a deterministic layout solver turns that into a scene with real
  coordinates, wall slots, associations (tables + chairs), and clear
  zones for doors and hearths.
- **Verify**: every generation is checked against the prompt — a claim
  extraction pass plus deterministic geometry checkers catch missing,
  extra, oversized, or stacked objects, with one automatic repair round.
- **Plan**: an embedded drawio pane is the single edit surface for the
  2D plan: drag objects, group furniture, edit the map, then Accept to
  snapshot it.
- **Build**: export a complete Godot project for the scene, mounted
  under your user data root (`~/jotunheimPress/<app>/<project>/`).

## Requirements

- The Jotunheim Press ai-stack (KoboldCPP for text generation; optional
  ComfyUI for 2D battlemap generation).
- Python 3.12+, Podman for the containerized frontend.

## Status

`v0.3.0` — early-release software under the MIT license. Interfaces and
behavior will change; pin a tag if you need stability.

The `docs/` directory carries the design record for the component's
major features.

## License

MIT — see [LICENSE](LICENSE).
