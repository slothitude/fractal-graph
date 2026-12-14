extends MeshInstance3D
## The spinning cube — the world the gate will edit.
## This script only animates. Gated edits NEVER arrive live from the socket:
## they land in demo.tscn via headless batch_edit.gd, and only after the
## suite is green twice does the human reload the scene.

@export var spin_speed_deg := 45.0


func _process(delta: float) -> void:
	rotate_y(deg_to_rad(spin_speed_deg) * delta)
