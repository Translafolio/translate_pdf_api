"""Run a module as a script, inside the test process."""

import runpy
import warnings


def run_as_script(module: str) -> None:
    """Execute a module as ``python -m`` does. Patch what it imports first."""
    with warnings.catch_warnings():
        # The tests have imported it already.
        warnings.filterwarnings("ignore", "'.*' found in sys.modules", RuntimeWarning)
        runpy.run_module(module, run_name="__main__")
