class_name WBPlayer
extends CharacterBody3D
## WB-020 desktop-first player rig (spec D-1/D-2/D-5).
##
## Hierarchy: CharacterBody3D -> XROrigin3D -> Camera3D (eye height 1.6 m).
## XROrigin3D is the future VR anchor — WB-013 flips xr/openxr/enabled and
## drops an XRCamera3D under it; this script above it never changes.
## Desktop movement is WASD relative to body yaw + gravity. No jump, no
## sprint (spec out-of-scope). Mouse capture toggles with Esc (D-2).

const EYE_HEIGHT := 1.6
const MOVE_SPEED := 4.0  # m/s — brisk walk for beta-scale rooms
const MOUSE_SENSITIVITY := 0.0025
const GROUNDED_STICK := -0.1  # small downward bias keeps floor contact

@onready var _origin: XROrigin3D = $XROrigin3D
@onready var _camera: Camera3D = $XROrigin3D/Camera3D

var _gravity: float = (
	ProjectSettings.get_setting("physics/3d/default_gravity", 9.8) as float
)


func _ready() -> void:
	_camera.position.y = EYE_HEIGHT
	_camera.current = true  # take over from the emitted preview camera (D-3)
	Input.mouse_mode = Input.MOUSE_MODE_CAPTURED


func _unhandled_input(event: InputEvent) -> void:
	if event.is_action_pressed("toggle_mouse_capture"):
		if Input.mouse_mode == Input.MOUSE_MODE_CAPTURED:
			Input.mouse_mode = Input.MOUSE_MODE_VISIBLE
		else:
			Input.mouse_mode = Input.MOUSE_MODE_CAPTURED
	elif (
		event is InputEventMouseMotion
		and Input.mouse_mode == Input.MOUSE_MODE_CAPTURED
	):
		# Yaw the whole body; pitch only the camera (clamped, D-2).
		rotate_y(-event.relative.x * MOUSE_SENSITIVITY)
		_camera.rotation.x = clampf(
			_camera.rotation.x - event.relative.y * MOUSE_SENSITIVITY,
			-PI / 2.0,
			PI / 2.0,
		)


func _physics_process(delta: float) -> void:
	var input_dir := Input.get_vector(
		"move_left", "move_right", "move_forward", "move_back"
	)
	# Planar direction in body space — camera pitch never affects speed.
	var direction := (
		transform.basis * Vector3(input_dir.x, 0.0, input_dir.y)
	).normalized() * MOVE_SPEED
	velocity.x = direction.x
	velocity.z = direction.z
	velocity.y = (
		GROUNDED_STICK
		if is_on_floor()
		else velocity.y - _gravity * delta
	)
	move_and_slide()
