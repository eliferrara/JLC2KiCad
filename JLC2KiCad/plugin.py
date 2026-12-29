"""KiCad action plugin entry point."""

from pathlib import Path

import pcbnew


class JLC2KiCadPlugin(pcbnew.ActionPlugin):
    def defaults(self):
        self.name = "JLC2KiCad"
        self.category = "Import"
        self.description = (
            "Import a JLCPCB/LCSC part: symbol, footprint and 3D model"
        )
        self.show_toolbar_button = True
        self.icon_file_name = str(Path(__file__).parent / "icons" / "icon_48.png")

    def Run(self):
        from .dialog import show_import_dialog

        show_import_dialog()
