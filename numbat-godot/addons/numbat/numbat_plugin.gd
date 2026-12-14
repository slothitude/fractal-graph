@tool
extends EditorPlugin
## Numbat EditorPlugin — mounts the decision dock into the editor's right dock.
## Dumb by law: the plugin renders and relays; gating happens in the harness,
## scene edits happen only via headless batch_edit.gd + a twice-green suite.

const DockScript := preload("res://addons/numbat/numbat_dock.gd")

var _dock: Control


func _enter_tree() -> void:
	_dock = DockScript.new()
	_dock.name = "Numbat"
	add_control_to_dock(EditorPlugin.DOCK_SLOT_RIGHT_UL, _dock)


func _exit_tree() -> void:
	if _dock != null:
		remove_control_from_docks(_dock)
		_dock.queue_free()
		_dock = null
