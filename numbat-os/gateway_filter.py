"""Compat shim — numbat-gateway is the canonical home (standalone project,
owner directive 2026-12-15, C:\\Users\\aaron\\numbat-gateway\\). This
re-exports the canonical module so in-tree consumers keep importing from
here. TEMPORARY: dies when the endpoint build lands in numbat-gateway
and its imports move with it."""
import importlib.util as _ilu

_CANON = r"C:\Users\aaron\numbat-gateway\gateway_filter.py"
_spec = _ilu.spec_from_file_location("gateway_filter", _CANON)
_mod = _ilu.module_from_spec(_spec)
_spec.loader.exec_module(_mod)
globals().update({k: v for k, v in vars(_mod).items()
                  if not k.startswith("__")})
