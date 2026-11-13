# Drop-in directory for built scenes

Copy a built scene directory from the outbox into this folder, keeping
its `<scene-id>/` name:

    cp -r ../../data/scenes_outbox/wizard-s-study-20261113-024242/ .

Each `<scene-id>/` contains `scene_001.tscn` (the Godot scene) and
`scene.json` (the consumed builder input, kept for provenance).

The root scene (`main.tscn` → `main.gd`) automatically loads the
**newest** `<scene-id>` (scene ids embed a UTC timestamp, so the
lexicographically greatest directory wins). Press **F5** to run.

Files under `res://scenes/` are build artifacts and are not committed —
they are gitignored here.
