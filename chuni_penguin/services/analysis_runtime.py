"""Load the offline Rating Bot modules without changing process-wide import paths."""

import builtins
import sys
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import ModuleType

_ROOT = Path(__file__).resolve().parents[2] / "vendor" / "rating_bot"
_modules: dict[str, ModuleType] = {}


def _vendor_import(name, globals=None, locals=None, fromlist=(), level=0):
    # The original scripts import siblings by bare name. Only their own
    # namespaces see those aliases, even if another plugin uses the same names.
    if level == 0 and name in _modules:
        return _modules[name]
    return builtins.__import__(name, globals, locals, fromlist, level)


def _load(name: str) -> ModuleType:
    path = _ROOT / "engine" / f"{name}.py"
    qualified = f"{__name__}.{name}"
    spec = spec_from_file_location(qualified, path)
    if spec is None or spec.loader is None:
        raise ImportError(str(path))
    module = module_from_spec(spec)
    module.__builtins__ = {**vars(builtins), "__import__": _vendor_import}
    # dataclasses resolves postponed annotations via the defining module.
    # This module's normal import lock serializes initialization.
    sys.modules[qualified] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        del sys.modules[qualified]
        raise
    _modules[name] = module
    return module


core = _load("analyze_chunirec_numeric")
reference = _load("compare_chunirec_rating_reference")
_load("plot_b10_quantiles")
_load("population_band_numeric")
focus = _load("numeric_plot_focus")
signals = _load("numeric_signals")
preview = _load("plot_single_numeric_preview")
_formula = reference.extract_formula(
    (_ROOT / "assets/wiki_rating_source.html").read_bytes()
)
intervals = preview.score_intervals(_formula)
