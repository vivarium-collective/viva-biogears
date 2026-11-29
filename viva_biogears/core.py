"""build_core(core=None) — the workspace core.

Cross-repo convention: compose the cores of imported repos (inheriting
their registered processes/types), then register THIS repo's own types,
processes, and composites — so a downstream importer gets everything by
calling this build_core.
"""
from process_bigraph import allocate_core

# viva_superpowers (the framework) is only needed to BUILD a composed core.
# Import it lazily inside build_core() so `import viva_biogears` — and the
# composite specs that `from ..core import build_core` at module load — work
# with just the lean simulator dependencies installed. The framework comes in
# through the `workspace` extra; without it, build_core() raises a clear error.
_WORKSPACE_EXTRA_HINT = (
    "viva_biogears.core.build_core() needs the viva-superpowers framework, "
    "which is not installed. Install the workspace extra: "
    "`pip install 'viva-biogears[workspace]'`."
)


def build_core(core=None):
    try:
        from viva_superpowers.core_compose import (
            compose_import_cores,  # noqa: F401
            register_package_processes,
        )
    except ImportError as exc:  # framework (workspace extra) not installed
        raise ImportError(_WORKSPACE_EXTRA_HINT) from exc

    core = core if core is not None else allocate_core()
    # 1) Compose imported repos' cores. Standard pbg-* imports
    #    auto-discover via allocate_core once installed; list any import
    #    whose processes a composite instantiates DIRECTLY so they still
    #    register by name, e.g.:
    #    compose_import_cores(core, ["viva_munk", "some_dep.core"])
    # 2) Register THIS repo's own process/step classes as first-class,
    #    browsable Registry entries (a composite that instantiates a
    #    process directly does NOT auto-register it by name). No-op until
    #    viva_biogears/processes/ exists.
    register_package_processes(core, "viva_biogears.processes")
    #    core.register_types({...})  # this repo's own types
    return core
