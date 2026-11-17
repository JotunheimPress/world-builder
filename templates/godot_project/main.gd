extends Node3D
## WB-010 template root scene (spec §2 "root scene wiring").
##
## Scans res://scenes/<scene-id>/scene_001.tscn and loads the most recently
## built one. Ordering is by file mtime (WB-021 amendment): scene ids only
## sort correctly within a single name slug — across slugs "wizard-…"
## outranks "fantasy-…" regardless of age — so the lexicographic shortcut
## was wrong. The builder/harness preserve mtimes, so the newest build
## always wins.
##
## WB-021 R-3: set WB_SCENE=<scene-id> in the environment to load that
## specific scene instead of the newest (handy for the ~/scene_check
## walkthrough harness). Unknown ids fall back to newest with a warning.
##
## WB-021 R-7 (runtime scene picker): Tab / Shift+Tab cycle through every
## synced scene without leaving the running game — the old world is freed,
## the new one instantiated, and the WB-020 rig teleports to the new
## scene's PlayerSpawn. The player rig lives HERE (main.tscn), not in the
## generated scenes, so running a bare scene_001.tscn with F6 correctly
## shows the static preview camera with no walking.

const SCENES_DIR := "res://scenes"
const SCENE_FILENAME := "scene_001.tscn"
const PLAYER_SCENE := "res://player.tscn"  # WB-020 desktop rig (D-3)
const SCENE_ID_ENV := "WB_SCENE"  # WB-021 scene-selection override

var _scene_paths: PackedStringArray = PackedStringArray()
var _index := -1
var _current_scene: Node3D = null
var _player: CharacterBody3D = null
var _label: Label = null


func _ready() -> void:
	_scene_paths = _list_scenes_by_recency()
	_make_overlay()
	var requested := OS.get_environment(SCENE_ID_ENV)
	if not requested.is_empty():
		var found := _index_of(requested)
		if found >= 0:
			_index = found
		else:
			push_warning(
				"WB_SCENE=%s matched no scene under %s — loading newest."
				% [requested, SCENES_DIR]
			)
	_load_current()


func _load_current() -> void:
	if _scene_paths.is_empty():
		push_error(
			"No built scene found under %s/*/%s — copy a <scene-id> "
			+ "directory from data/scenes_outbox into scenes/ first."
			% [SCENES_DIR, SCENE_FILENAME]
		)
		return
	if _index < 0:
		_index = 0  # _list_scenes_by_recency() is newest-first
	var path := _scene_paths[_index]
	var packed: PackedScene = load(path)
	if packed == null:
		push_error("Failed to load scene: %s" % path)
		return
	if _current_scene != null:
		_current_scene.queue_free()
	_current_scene = packed.instantiate() as Node3D
	add_child(_current_scene)
	print(
		"Loaded scene [%d/%d]: %s" % [_index + 1, _scene_paths.size(), path]
	)
	_wire_player(_current_scene)
	_update_overlay(path)


## WB-021 R-7: Tab = next scene, Shift+Tab = previous (wraps around).
func _unhandled_key_input(event: InputEvent) -> void:
	if _scene_paths.size() < 2:
		return
	var key := event as InputEventKey
	if key != null and key.pressed and not key.echo and key.keycode == KEY_TAB:
		var step := -1 if key.shift_pressed else 1
		_index = wrapi(_index + step, 0, _scene_paths.size())
		_load_current()
		get_viewport().set_input_as_handled()


func _make_overlay() -> void:
	var layer := CanvasLayer.new()
	layer.name = "ScenePickerOverlay"
	_label = Label.new()
	_label.name = "SceneLabel"
	_label.position = Vector2(12.0, 8.0)
	_label.add_theme_font_size_override("font_size", 14)
	layer.add_child(_label)
	add_child(layer)


func _update_overlay(scene_path: String) -> void:
	if _label == null:
		return
	var hint := "\n[Tab] next scene   [Shift+Tab] previous" \
		if _scene_paths.size() > 1 else ""
	_label.text = "%s%s" % [scene_path.get_base_dir().get_file(), hint]


## WB-020 D-3: deactivate the emitted preview Camera3D, then drop the
## desktop rig at the scene's PlayerSpawn marker (position + facing yaw
## are baked into the marker's transform by the builder, R-8). The rig
## is created once and re-teleported on every scene switch (R-7).
func _wire_player(scene: Node3D) -> void:
	var preview_cam := scene.get_node_or_null("Camera3D") as Camera3D
	if preview_cam != null:
		preview_cam.current = false
	var spawn := scene.get_node_or_null("PlayerSpawn") as Marker3D
	if _player == null:
		var packed: PackedScene = load(PLAYER_SCENE)
		if packed == null:
			push_error("Failed to load player rig: %s" % PLAYER_SCENE)
			return
		_player = packed.instantiate() as CharacterBody3D
		if _player == null:
			push_error("Player rig root is not a CharacterBody3D: %s" % PLAYER_SCENE)
			return
		add_child(_player)
	if spawn != null:
		_player.global_transform = spawn.global_transform
	else:
		push_warning("No PlayerSpawn marker in scene — rig stays put.")
	print("Player rig spawned at: ", _player.global_position)


## Newest first, ordered by the scene_001.tscn file's mtime (see header).
## Note: sort_custom lives on Array, not PackedStringArray, so we collect
## into a plain Array and convert at the end.
func _list_scenes_by_recency() -> PackedStringArray:
	var paths: Array[String] = []
	var dir := DirAccess.open(SCENES_DIR)
	if dir == null:
		return PackedStringArray()
	dir.list_dir_begin()
	var entry := dir.get_next()
	while entry != "":
		if dir.current_is_dir() and not entry.begins_with("."):
			var candidate := "%s/%s/%s" % [SCENES_DIR, entry, SCENE_FILENAME]
			if ResourceLoader.exists(candidate):
				paths.append(candidate)
		entry = dir.get_next()
	dir.list_dir_end()
	paths.sort_custom(
		func(a: String, b: String) -> bool:
			return FileAccess.get_modified_time(a) > FileAccess.get_modified_time(b)
	)
	var packed := PackedStringArray()
	packed.append_array(paths)
	return packed


## WB-021 R-3: exact scene-id lookup for the WB_SCENE env override.
func _index_of(scene_id: String) -> int:
	for i in _scene_paths.size():
		if _scene_paths[i].get_base_dir().get_file() == scene_id:
			return i
	return -1

