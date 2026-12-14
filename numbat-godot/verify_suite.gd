extends SceneTree
## Numbat verification organ — the headless suite.
## THE LAW: this suite must be green TWICE before the editor applies anything.
##   godot --headless --path <project> --script res://verify_suite.gd
## Prints SUITE PASS (exit 0) / SUITE FAIL (exit 1).

const SCENE_PATH := "res://demo/demo.tscn"


func _initialize() -> void:
	quit(_run())


func _run() -> int:
	var packed := load(SCENE_PATH)
	if packed == null or not (packed is PackedScene):
		print("SUITE FAIL: cannot load %s" % SCENE_PATH)
		return 1

	var inst: Node = (packed as PackedScene).instantiate()
	if inst == null:
		print("SUITE FAIL: scene does not instantiate")
		return 1

	var world: Node = inst.get_node_or_null(NodePath("World"))
	if world == null:
		inst.free()
		print("SUITE FAIL: World node missing")
		return 1

	print("scene ok: root=%s world=%s nodes=%d" % [String(inst.name), String(world.name), _count(inst)])
	inst.free()
	print("SUITE PASS")
	return 0


func _count(n: Node) -> int:
	var c := 1
	for ch in n.get_children():
		c += _count(ch)
	return c
