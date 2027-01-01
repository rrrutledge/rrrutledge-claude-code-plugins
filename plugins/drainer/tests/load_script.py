"""Loads run-poller.py for a test, refusing to replace a name that isn't there.

A test fakes a function by assigning over it (`judging.triage = fake`). An assignment on a module that
doesn't define the function adds an unused name and leaves the real function running. load_poller makes
the poller and every drainer script it imports raise on such an assignment.

A name that two modules both import by name gets past this, so a test replaces a name on the module that
owns it, and the code calls it through that module.
"""
import importlib.util
import os
import sys
import types

SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "skills", "drainer", "scripts")


class _NoNewNames(types.ModuleType):
    def __setattr__(self, name, value):
        if name not in self.__dict__ and not name.startswith("__"):
            raise AttributeError(f"{self.__name__} has no {name!r} to replace")
        super().__setattr__(name, value)


def _is_drainer_script(module):
    path = getattr(module, "__file__", None)
    return bool(path) and os.path.normcase(os.path.dirname(os.path.abspath(path))) == os.path.normcase(SCRIPTS)


def load_poller(name="run_poller", own=()):
    """A fresh copy of run-poller.py as a module called `name`.

    The modules it imports are shared between copies, apart from those named in `own`: the copy gets its
    own instance of each, so a test can fake one copy's without touching another's. An `own` module that
    imports another one gets that copy's instance when both are named."""
    shared = {m: sys.modules.pop(m, None) for m in own}
    try:
        spec = importlib.util.spec_from_file_location(name, os.path.join(SCRIPTS, "run-poller.py"))
        poller = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(poller)
        for module in [poller, *sys.modules.values()]:
            if _is_drainer_script(module):
                module.__class__ = _NoNewNames
    finally:
        for m, module in shared.items():
            sys.modules.pop(m, None)
            if module:
                sys.modules[m] = module
    return poller
