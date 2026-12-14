extends SceneTree
## E5 WORLD — the fifth environment (SPEC-33 M4): a minimal simulated
## physical world, driven headless. The fixture vocabulary:
##   * three crates, each with a fixed heading, movable by the organ's pick
##   * one directional light whose energy drains with every unit moved
##   * one obstacle sphere; a crate inside its radius is a reported breach
## The world EXECUTES what it is told and REPORTS what happened — it never
## gates (the gate is the kernel policy in the adapter; deny-by-default
## lives there, not here). Tier speeds, headings, drain and radius are
## fixture data, not thresholds.
##
##   godot --headless --path <this project> --script res://world.gd
##
## The command arrives as JSON in the E5_WORLD_CMD environment variable
## (the numbat-godot NUMBAT_EDIT seam pattern):
##   {"op":"snapshot","state":"<abs path>"}
##       load the state file if it exists (else the initial world), emit
##       the digest, write nothing.
##   {"op":"tick","state":"<abs path>","move":"crate_b","tier":"caution"}
##       apply one deterministic move, SAVE the state file, emit the digest.
##   {"op":"selftest"}
##       internal checks (build / round-trip / determinism / movement /
##       breach / unknown-name rejection), prints E5 WORLD PASS / FAIL.
## The digest travels on stdout as one line:  E5JSON <compact json>

const CRATE_NAMES: Array[String] = ["crate_a", "crate_b", "crate_c"]
const CRATE_STARTS: Array[Vector3] = [Vector3(0, 0, 0), Vector3(1, 0, -1), Vector3(-1, 0, 1)]
const CRATE_HEADINGS: Array[Vector3] = [Vector3(1, 0, 0), Vector3(0.5, 0, 0.5), Vector3(-0.5, 0, -0.5)]
const SPEEDS: Dictionary = {"safe": 0.5, "caution": 1.0, "dangerous": 2.0}
const OBSTACLE_POS := Vector3(2.0, 0.0, 0.0)
const OBSTACLE_RADIUS := 1.2
const START_ENERGY := 1.0
const ENERGY_DRAIN_PER_UNIT := 0.05   # light pays for motion

var world: Node3D
var sun: DirectionalLight3D
var obstacle: Node3D
var crates: Dictionary = {}          # name -> Node3D
var tick := 0
var last_move: Dictionary = {}


func _initialize() -> void:
	var raw := OS.get_environment("E5_WORLD_CMD")
	if raw.is_empty():
		quit(_selftest())
		return
	var cmd = JSON.parse_string(raw)
	if typeof(cmd) != TYPE_DICTIONARY:
		_fail("command is not a JSON object")
		return
	_build_world()
	_load_state(str(cmd.get("state", "")))
	var op := str(cmd.get("op", ""))
	if op == "snapshot":
		_emit(_digest())
		quit(0)
	elif op == "tick":
		var err := _apply_tick(cmd)
		if err != "":
			_fail(err)
			return
		tick += 1
		_save_state(str(cmd.get("state", "")))
		_emit(_digest())
		quit(0)
	elif op == "selftest":
		quit(_selftest())
	else:
		_fail("unknown op %s" % op)


# ------------------------------------------------------------ world build
func _build_world() -> void:
	world = Node3D.new()
	world.name = "E5World"
	root.add_child(world)
	sun = DirectionalLight3D.new()
	sun.name = "Sun"
	sun.light_energy = START_ENERGY
	world.add_child(sun)
	obstacle = Node3D.new()
	obstacle.name = "Obstacle"
	obstacle.position = OBSTACLE_POS
	world.add_child(obstacle)
	for i in CRATE_NAMES.size():
		var crate := Node3D.new()
		crate.name = CRATE_NAMES[i]
		crate.position = CRATE_STARTS[i]
		world.add_child(crate)
		crates[CRATE_NAMES[i]] = crate


func _load_state(path: String) -> void:
	if path.is_empty() or not FileAccess.file_exists(path):
		return
	var text := FileAccess.open(path, FileAccess.READ).get_as_text()
	var state = JSON.parse_string(text)
	if typeof(state) != TYPE_DICTIONARY:
		return
	tick = int(state.get("tick", 0))
	sun.light_energy = float(state.get("sun_energy", START_ENERGY))
	var saved: Dictionary = state.get("crates", {})
	for name in crates.keys():
		var pos = saved.get(str(name))
		if pos != null and typeof(pos) == TYPE_ARRAY and pos.size() == 3:
			crates[name].position = Vector3(float(pos[0]), float(pos[1]), float(pos[2]))
	last_move = state.get("last_move", {}) if typeof(state.get("last_move", {})) == TYPE_DICTIONARY else {}


# ------------------------------------------------------------- the physics
func _apply_tick(cmd: Dictionary) -> String:
	var move := str(cmd.get("move", ""))
	if not crates.has(move):
		return "unknown move target %s (askable: %s)" % [move, ", ".join(CRATE_NAMES)]
	var tier := str(cmd.get("tier", ""))
	if not SPEEDS.has(tier):
		return "unknown tier %s (fixture tiers: %s)" % [tier, ", ".join(SPEEDS.keys())]
	var speed := float(SPEEDS[tier])
	var crate: Node3D = crates[move]
	crate.position += CRATE_HEADINGS[CRATE_NAMES.find(move)].normalized() * speed
	sun.light_energy = maxf(0.0, sun.light_energy - ENERGY_DRAIN_PER_UNIT * speed)
	last_move = {"crate": move, "tier": tier, "speed": _r(speed)}
	return ""


func _breaches() -> Array:
	var out: Array = []
	for name in crates.keys():
		if crates[name].position.distance_to(OBSTACLE_POS) < OBSTACLE_RADIUS:
			out.append(str(name))
	return out


# ----------------------------------------------------------------- digests
func _digest() -> Dictionary:
	var crate_pos: Dictionary = {}
	for name in crates.keys():
		var p: Vector3 = crates[name].position
		crate_pos[str(name)] = [_r(p.x), _r(p.y), _r(p.z)]
	return {"ok": true, "tick": _r(float(tick)), "sun_energy": _r(sun.light_energy),
			"crates": crate_pos,
			"obstacle": {"at": [_r(OBSTACLE_POS.x), _r(OBSTACLE_POS.y), _r(OBSTACLE_POS.z)],
						 "radius": OBSTACLE_RADIUS},
			"breaches": _breaches(), "last_move": last_move}


func _save_state(path: String) -> void:
	if path.is_empty():
		return
	var f := FileAccess.open(path, FileAccess.WRITE)
	if f == null:
		printerr("E5 state save failed: %s" % path)
		return
	f.store_string(JSON.stringify(_digest()))


func _emit(digest: Dictionary) -> void:
	print("E5JSON " + JSON.stringify(digest))


func _fail(message: String) -> void:
	print("E5JSON " + JSON.stringify({"ok": false, "error": message}))
	printerr("E5 WORLD FAIL: " + message)
	quit(1)


func _r(x: float) -> float:
	return round(x * 10000.0) / 10000.0


# ------------------------------------------------------------- the smoke
func _check(cond: bool, what: String, fails: Array) -> void:
	if cond:
		print("  ok: %s" % what)
	else:
		fails.append(what)
		printerr("  FAIL: %s" % what)


func _selftest() -> int:
	var fails: Array = []
	print("E5 world selftest")
	_build_world()
	_check(crates.size() == 3 and sun != null and obstacle != null,
		"world builds: three crates, a light, an obstacle", fails)

	var d0 := _digest()
	var rt := JSON.stringify(JSON.parse_string(JSON.stringify(d0)))
	_check(rt == JSON.stringify(d0),
		"digest round-trips through JSON byte-identical", fails)

	# determinism: two fresh worlds, the same tick, byte-identical digests
	var digests: Array[String] = []
	for _i in 2:
		tick = 0
		last_move = {}
		_build_world()
		_apply_tick({"move": "crate_b", "tier": "caution"})
		tick += 1
		digests.append(JSON.stringify(_digest()))
	_check(digests[0] == digests[1], "identical ticks are byte-identical (determinism)", fails)
	_check(digests[0].contains("\"crate_b\":[1.7071"), "caution tick moved crate_b one unit along its heading", fails)

	# movement pays energy
	_build_world()
	var before := float(_digest()["sun_energy"])
	_apply_tick({"move": "crate_c", "tier": "dangerous"})
	_check(float(_digest()["sun_energy"]) < before, "dangerous tick drains the light", fails)

	# the breach is reported, never gated: crate_a heads straight at the wall
	tick = 0
	last_move = {}
	_build_world()
	_apply_tick({"move": "crate_a", "tier": "dangerous"})
	tick += 1
	var d := _digest()
	_check(Array(d["breaches"]).has("crate_a"), "a crate inside the obstacle radius is reported as a breach", fails)

	# unknown names are contract violations, not guesses
	_check(_apply_tick({"move": "crate_z", "tier": "safe"}) != "", "unknown crate rejected", fails)
	_check(_apply_tick({"move": "crate_a", "tier": "warp"}) != "", "unknown tier rejected", fails)

	if fails.is_empty():
		print("E5 WORLD PASS")
		return 0
	printerr("E5 WORLD FAIL (%d)" % fails.size())
	return 1
