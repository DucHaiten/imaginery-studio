__version__ = "0.3.1"

# Workers enter with ``python -m imaginery.*`` rather than the UI launcher.
from .runtime_paths import configure_runtime
configure_runtime()
