"""Single source of truth for the version stamped into every analysis hash.

This value participates in provenance: a stored Design Verification Record is
reproducible only against the engine that produced it. Two modules disagreeing
about the version would silently invalidate that guarantee, so nothing else in
the codebase is permitted to define it.
"""

ENGINE_VERSION = "1.2.0"
SOLVER = "nominal-core"
