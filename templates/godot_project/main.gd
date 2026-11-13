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
	add_child(packed.instantiate())
	print("Loaded scene: ", scene_path)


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
