"""JLC2KiCad: import JLCPCB/LCSC parts into KiCad.

KiCad loads this package from its plugins directory; the command line
(``python -m JLC2KiCad``) and the installer import it from anywhere.
"""

import sys

__version__ = "2.0.0"

# KiCad has already imported pcbnew by the time it loads plugins. Checking for that,
# rather than importing it, keeps the CLI and installer from starting half of KiCad.
if "pcbnew" in sys.modules:
    from .plugin import JLC2KiCadPlugin

    JLC2KiCadPlugin().register()
