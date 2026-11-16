extends Node3D
## WB-010 template root scene (spec §2 "root scene wiring").
##
## At startup this scans res://scenes/<scene-id>/scene_001.tscn and
## instantiates the newest one. Scene ids are "<name-slug>-<UTC
## yyyymmdd-hhmmss>" (spec §3), so the lexicographically greatest
## directory name is always the most recently built scene — no
## per-build rewiring of this template is ever needed.

const SCENES_DIR := "res://scenes"
const SCENE_FILENAME := "scene_001.tscn"
const PLAYER_SCENE := "res://player.tscn"  # WB-020 desktop rig (D-3)


func _ready() -> void:
	var scene_path := _find_newest_scene()
	if scene_path.is_empty():
		push_error(
			"No built scene found under %s/*/%s — copy a <scene-id> "
			+ "directory from data/scenes_outbox into scenes/ first."
			% [SCENES_DIR, SCENE_FILENAME]
		)
		return
	var packed: PackedScene = load(scene_path)
	if packed == null:
		push_error("Failed to load scene: %s" % scene_path)
		return
	var scene := packed.instantiate() as Node3D
	add_child(scene)
	print("Loaded scene: ", scene_path)
	_wire_player(scene)


## WB-020 D-3: deactivate the emitted preview Camera3D, then drop the
## desktop rig at the scene's PlayerSpawn marker (position + facing yaw
## are baked into the marker's transform by the builder, R-8). Falls
## back to the origin when the marker is missing.
func _wire_player(scene: Node3D) -> void:
	var preview_cam := scene.get_node_or_null("Camera3D") as Camera3D
	if preview_cam != null:
		preview_cam.current = false
	var packed: PackedScene = load(PLAYER_SCENE)
	if packed == null:
		push_error("Failed to load player rig: %s" % PLAYER_SCENE)
		return
	var player := packed.instantiate() as CharacterBody3D
	if player == null:
		push_error("Player rig root is not a CharacterBody3D: %s" % PLAYER_SCENE)
		return
	var spawn := scene.get_node_or_null("PlayerSpawn") as Marker3D
	if spawn != null:
		player.global_transform = spawn.global_transform
	add_child(player)
	if spawn == null:
		push_warning("No PlayerSpawn marker in scene — rig at origin.")
	print("Player rig spawned at: ", player.global_position)


func _find_newest_scene() -> String:
	var dir := DirAccess.open(SCENES_DIR)
	if dir == null:
		return ""
	var best_dir := ""
	dir.list_dir_begin()
	var entry := dir.get_next()
	while entry != "":
		if dir.current_is_dir() and not entry.begins_with("."):
			var candidate := "%s/%s/%s" % [SCENES_DIR, entry, SCENE_FILENAME]
			if ResourceLoader.exists(candidate) and entry > best_dir:
				best_dir = entry
		entry = dir.get_next()
	dir.list_dir_end()
	if best_dir.is_empty():
		return ""
	return "%s/%s/%s" % [SCENES_DIR, best_dir, SCENE_FILENAME]
