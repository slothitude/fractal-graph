extends SceneTree
## Numbat gated edit runner — the ONLY way a socket decision touches the scene.
## Run headless:
##   godot --headless --path <project> --script res://batch_edit.gd
## with NUMBAT_EDIT pointing at a JSON file:
##   {"ops":[{"op":"add_node","parent":"World","name":"GateBox",
##            "type":"Node3D","position":[1.5,0.5,-2.0]}]}
##   {"ops":[{"op":"set_position","node":"World/Cube","position":[0,2,0]}]}
## Unknown ops are refused. Exits 0 on success, 1 on failure.
## add_node is idempotent (an existing same-name node is skipped) so the edit
## can be run twice — the 2x law — before verification.

const SCENE_PATH := "res://demo/demo.tscn"
const ALLOWED_TYPES := ["MeshInstance3D", "Node3D"]


func _initialize() -> void:
	quit(_run())


func _run() -> int:
	var edit_path := OS.get_environment("NUMBAT_EDIT")
	if edit_path.is_empty():
		return _fail("NUMBAT_EDIT is not set")

	var fa := FileAccess.open(edit_path, FileAccess.READ)
	if fa == null:
		return _fail("cannot open edit file %s (err %d)" % [edit_path, FileAccess.get_open_error()])

	var parsed = JSON.parse_string(fa.get_as_text())
	if typeof(parsed) != TYPE_DICTIONARY:
		return _fail("edit file is not a JSON object")

	var ops = parsed.get("ops", null)
	if ops == null and parsed.has("op"):
		ops = [parsed]
	if typeof(ops) != TYPE_ARRAY or ops.is_empty():
		return _fail("edit JSON needs a non-empty \"ops\" array")

	var packed := load(SCENE_PATH)
	if packed == null or not (packed is PackedScene):
		return _fail("cannot load %s" % SCENE_PATH)
	var inst: Node = (packed as PackedScene).instantiate()
	if inst == null:
		return _fail("cannot instantiate %s" % SCENE_PATH)

	for i in ops.size():
		var err_msg := _apply_op(inst, ops[i], i)
		if not err_msg.is_empty():
			inst.free()
			return _fail(err_msg)

	var out := PackedScene.new()
	var perr := out.pack(inst)
	inst.free()
	if perr != OK:
		return _fail("pack failed (err %d)" % perr)
	var serr := ResourceSaver.save(out, SCENE_PATH)
	if serr != OK:
		return _fail("save failed (err %d)" % serr)

	# Round-trip check: what we just wrote must load and instantiate.
	var recheck := load(SCENE_PATH)
	if recheck == null or not (recheck is PackedScene):
		return _fail("re-loaded scene is not a PackedScene")
	var inst2: Node = (recheck as PackedScene).instantiate()
	if inst2 == null:
		return _fail("re-loaded scene does not instantiate")
	inst2.free()

	print("EDIT APPLIED (%d op(s)) -> %s" % [ops.size(), SCENE_PATH])
	return 0


## Returns "" on success, an error message otherwise.
func _apply_op(root: Node, op, idx: int) -> String:
	if typeof(op) != TYPE_DICTIONARY:
		return "op %d: not a JSON object" % idx

	match str(op.get("op", "")):
		"add_node":
			var node_name := str(op.get("name", ""))
			if node_name.is_empty():
				return "op %d: add_node missing \"name\"" % idx
			var type_name := str(op.get("type", ""))
			if not ALLOWED_TYPES.has(type_name):
				return "op %d: add_node type \"%s\" not allowed (%s)" % [idx, type_name, ", ".join(ALLOWED_TYPES)]
			var parent_path := str(op.get("parent", "."))
			var parent: Node = root.get_node_or_null(NodePath(parent_path))
			if parent == null:
				return "op %d: parent \"%s\" not found" % [idx, parent_path]
			if parent.get_node_or_null(NodePath(node_name)) != null:
				print("  op %d: \"%s\" already under \"%s\" - skipping (idempotent)" % [idx, node_name, parent_path])
				return ""
			var pos_v = _vec3_from(op.get("position", [0.0, 0.0, 0.0]))
			if pos_v is String:
				return "op %d: %s" % [idx, pos_v]
			var node := Node3D.new() if type_name == "Node3D" else MeshInstance3D.new()
			node.name = node_name
			parent.add_child(node)
			node.owner = root
			node.set_position(pos_v)
			print("  op %d: added %s (%s) under %s at %s" % [idx, node_name, type_name, parent_path, pos_v])
			return ""

		"set_position":
			var node_path := str(op.get("node", ""))
			var target: Node = root.get_node_or_null(NodePath(node_path))
			if target == null:
				return "op %d: node \"%s\" not found" % [idx, node_path]
			if not (target is Node3D):
				return "op %d: \"%s\" is not a Node3D" % [idx, node_path]
			var pos_v = _vec3_from(op.get("position", null))
			if pos_v is String:
				return "op %d: %s" % [idx, pos_v]
			target.set_position(pos_v)
			print("  op %d: set %s -> %s" % [idx, node_path, pos_v])
			return ""

		_:
			return "op %d: unknown op \"%s\" (allowed: add_node, set_position)" % [idx, str(op.get("op", ""))]


## Vector3 from a JSON [x, y, z]; String error message otherwise.
func _vec3_from(v) -> Variant:
	if typeof(v) != TYPE_ARRAY or v.size() != 3:
		return "position must be [x, y, z]"
	for x in v:
		if typeof(x) != TYPE_FLOAT and typeof(x) != TYPE_INT:
			return "position must contain only numbers"
	return Vector3(float(v[0]), float(v[1]), float(v[2]))


func _fail(msg: String) -> int:
	push_error("EDIT FAIL: " + msg)
	printerr("EDIT FAIL: " + msg)
	return 1
