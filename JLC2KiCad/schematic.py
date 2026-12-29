"""Entry point of the schematic editor's button (see plugin.json).

KiCad 10 and later run this file as a program of its own, so unlike the PCB editor's
plugin it has to bring its own wx.App and ask KiCad which project is open.
"""

import logging
import os
import sys
import traceback
from pathlib import Path

HERE = Path(__file__).parent


def ask_project(schematic: str) -> Path | None:
    import wx

    path = wx.FileSelector(
        f"JLC2KiCad: which project does {schematic} belong to?",
        wildcard="KiCad projects (*.kicad_pro)|*.kicad_pro",
        flags=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST,
    )
    return Path(path).parent if path else None


def main() -> None:
    # Python put this directory on the path; the package is found from its parent.
    sys.path[0] = str(HERE.resolve().parent)
    import wx

    from JLC2KiCad import ipc, paths
    from JLC2KiCad.dialog import show_import_dialog

    # GTK names the windows after the program, and window managers' rules go by that.
    sys.argv[0] = "JLC2KiCad"
    app = wx.App()
    app.SetAppName("JLC2KiCad")
    # The PCB editor's dialog blocks its editor. This one cannot, so a second click must
    # not open a second dialog.
    token = os.environ.get("KICAD_API_TOKEN", "")
    checker = wx.SingleInstanceChecker(f"JLC2KiCad-{token}")
    if checker.IsAnotherRunning():
        return
    try:
        # <data>/<version>/plugins/JLC2KiCad, as KiCad sees it, before following links
        version = HERE.absolute().parent.parent.name
        if paths.VERSION_RE.fullmatch(version):
            paths.running_version = version
        project, schematic = ipc.open_project()
        if schematic and not project:
            project = ask_project(schematic)
        show_import_dialog(project)
    except Exception:
        # Nobody sees the output of a program KiCad started.
        wx.MessageBox(traceback.format_exc(), "JLC2KiCad", wx.OK | wx.ICON_ERROR)


if __name__ == "__main__":
    logging.basicConfig()
    main()
