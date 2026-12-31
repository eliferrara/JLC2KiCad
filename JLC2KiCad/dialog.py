"""The import dialog."""

from __future__ import annotations

import io
import logging
import sys
import threading
from pathlib import Path

import wx

from .api import PART_RE, ApiError, Client, Part
from .importer import Result, import_part
from .library import GLOBAL_NAME, Entry, Library, find_part

log = logging.getLogger(__name__)

_FIELDS = (
    "Manufacturer", "Package", "Description", "LCSC", "Class", "Category", "Stock",
    "Price", "Datasheet",
)  # fmt: skip


def current_project() -> Path | None:
    """The directory of the open board, or the current one if it holds a project."""
    pcbnew = sys.modules.get("pcbnew")  # only there inside the PCB editor
    board = pcbnew.GetBoard() if pcbnew else None
    if board and board.GetFileName():
        return Path(board.GetFileName()).parent
    cwd = Path.cwd()
    return cwd if any(cwd.glob("*.kicad_pro")) else None


class PartPanel(wx.Panel):
    """The part's picture beside its details."""

    def __init__(self, parent: wx.Window) -> None:
        super().__init__(parent)
        self._side = self.FromDIP(180)
        self._picture = wx.StaticBitmap(self, size=(self._side, self._side))
        self._title = wx.StaticText(self, style=wx.ST_ELLIPSIZE_END)
        font = self._title.GetFont().Bold()
        font.SetPointSize(font.GetPointSize() + 2)
        self._title.SetFont(font)

        grid = wx.FlexGridSizer(cols=2, vgap=self.FromDIP(4), hgap=self.FromDIP(12))
        grid.AddGrowableCol(1)
        self._values: dict[str, wx.StaticText] = {}
        for name in _FIELDS:
            label = wx.StaticText(self, label=f"{name}:")
            label.SetFont(label.GetFont().Bold())
            value = wx.StaticText(self, style=wx.ST_ELLIPSIZE_END)
            grid.Add(label)
            grid.Add(value, 1, wx.EXPAND)
            self._values[name] = value

        details = wx.BoxSizer(wx.VERTICAL)
        details.Add(self._title, 0, wx.EXPAND | wx.BOTTOM, self.FromDIP(8))
        details.Add(grid, 1, wx.EXPAND)
        row = wx.BoxSizer(wx.HORIZONTAL)
        row.Add(self._picture, 0, wx.RIGHT, self.FromDIP(16))
        row.Add(details, 1, wx.EXPAND)
        self.SetSizer(row)
        self.show(None)

    def show(self, part: Part | None, title: str = "No part loaded") -> None:
        fields = dict(part.properties()) if part else {}
        if part:
            fields.update(
                Package=part.package,
                Description=part.description,
                Datasheet=part.datasheet,
            )
            title = part.mpn or part.lcsc
        self._title.SetLabelText(title)
        for name, value in self._values.items():
            text = fields.get(name) or "-"
            value.SetLabelText(text)
            value.SetToolTip(text if part else "")  # the full text, if cut short
        loading = part and part.image_url
        self.show_picture(None, "Loading ..." if loading else "No image")
        self.Layout()

    def show_picture(self, data: bytes | None, message: str = "No image") -> None:
        """Show an encoded image, or *message* in its place."""
        side = self._side
        bitmap = wx.Bitmap(side, side)
        dc = wx.MemoryDC(bitmap)
        dc.SetBackground(wx.WHITE_BRUSH)  # what JLCPCB photographs parts on
        dc.Clear()
        image = _decode(data) if data else None
        if image:
            scale = side / max(image.Width, image.Height)
            size = [max(1, round(n * scale)) for n in (image.Width, image.Height)]
            scaled = image.Scale(*size, wx.IMAGE_QUALITY_HIGH)
            x, y = ((side - n) // 2 for n in size)
            dc.DrawBitmap(wx.Bitmap(scaled), x, y)
        else:
            dc.SetFont(self.GetFont())
            dc.SetTextForeground(wx.Colour(120, 120, 120))
            dc.DrawLabel(message, wx.Rect(0, 0, side, side), wx.ALIGN_CENTER)
        dc.SelectObject(wx.NullBitmap)
        self._picture.SetBitmap(bitmap)


def _decode(data: bytes) -> wx.Image | None:
    quiet = wx.LogNull()  # otherwise wx reports a bad image in a message box
    image = wx.Image(io.BytesIO(data))
    del quiet
    return image if image.IsOk() else None


class ImportDialog(wx.Dialog):
    def __init__(self, parent: wx.Window | None, project: Path | None = None) -> None:
        super().__init__(
            parent,
            title="JLC2KiCad",
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        self._client = Client()
        self._project = project or current_project()
        self._lcsc = ""  # the part last asked for, even if fetching it failed
        self._part: Part | None = None
        self._installed: list[tuple[str, str]] = []

        gap = self.FromDIP(12)
        self._input = wx.TextCtrl(self, style=wx.TE_PROCESS_ENTER)
        self._input.SetHint("e.g. C25804")
        self._input.Bind(wx.EVT_TEXT_ENTER, self._on_fetch)
        self._fetch = wx.Button(self, label="Fetch")
        self._fetch.Bind(wx.EVT_BUTTON, self._on_fetch)
        top = wx.BoxSizer(wx.HORIZONTAL)
        label = wx.StaticText(self, label="LCSC part number:")
        top.Add(label, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, gap)
        top.Add(self._input, 1, wx.RIGHT, gap)
        top.Add(self._fetch)

        self._panel = PartPanel(self)

        project_name = self._project.name if self._project else "save your work first"
        self._scope = wx.RadioBox(
            self,
            label="Import into",
            choices=[
                f"This project ({project_name})",
                "Global library, for all projects",
            ],
            majorDimension=1,
        )
        self._scope.Bind(wx.EVT_RADIOBOX, lambda _event: self._update_buttons())
        self._with_model = wx.CheckBox(self, label="Download 3D model (STEP)")
        self._with_model.SetValue(True)

        self._status = wx.StaticText(self, style=wx.ST_ELLIPSIZE_END)
        self._remove = wx.Button(self, label="Remove")
        self._remove.Bind(wx.EVT_BUTTON, self._on_remove)
        self._remove.Disable()
        self._import = wx.Button(self, label="Re-import")
        self._import.SetMinSize(self._import.GetBestSize())  # the longer label
        self._import.SetLabel("Import")
        self._import.Bind(wx.EVT_BUTTON, self._on_import)
        self._import.Disable()
        bottom = wx.BoxSizer(wx.HORIZONTAL)
        bottom.Add(self._status, 1, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, gap)
        bottom.Add(self._remove, 0, wx.RIGHT, gap)
        bottom.Add(wx.Button(self, wx.ID_CANCEL, "Close"), 0, wx.RIGHT, gap)
        bottom.Add(self._import)

        sizer = wx.BoxSizer(wx.VERTICAL)
        sizer.Add(top, 0, wx.EXPAND | wx.ALL, gap)
        sizer.Add(self._panel, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, gap)
        sizer.Add(self._scope, 0, wx.EXPAND | wx.ALL, gap)
        sizer.Add(self._with_model, 0, wx.LEFT | wx.RIGHT, gap)
        sizer.Add(bottom, 0, wx.EXPAND | wx.ALL, gap)
        self.SetSizer(sizer)
        self.SetSize(self.FromDIP(wx.Size(680, 480)))
        self.SetMinSize(self.FromDIP(wx.Size(520, 440)))
        self.CenterOnParent()
        self._input.SetFocus()

    # -- The selected library ------------------------------------------------

    def _library(self) -> Library:
        if self._scope.GetSelection() == 1:
            return Library.for_all_projects()
        if not self._project:
            raise FileNotFoundError("Save your work in a project first")
        return Library.for_project(self._project)

    def _update_buttons(self) -> None:
        """Match the buttons to the part and the selected library, unless busy."""
        if not self._fetch.IsEnabled():
            return
        try:
            present = bool(self._lcsc and self._library().find(self._lcsc))
        except (OSError, UnicodeDecodeError):
            present = False
        self._import.SetLabel("Re-import" if present else "Import")
        self._import.Enable(self._part is not None)
        self._remove.Enable(present)

    # -- Background work -----------------------------------------------------

    def _run(self, work, *args) -> None:
        self._fetch.Disable()
        self._import.Disable()
        self._remove.Disable()
        threading.Thread(target=self._guard, args=(work, *args), daemon=True).start()

    def _guard(self, work, *args) -> None:
        try:
            work(*args)
        except Exception as exc:
            if not isinstance(exc, (ApiError, OSError)):
                log.exception("JLC2KiCad failed")
            self._post(self._on_error, str(exc) or repr(exc))

    def _post(self, function, *args) -> None:
        """Call *function* on the UI thread, unless the dialog is closed by then."""
        wx.CallAfter(lambda: function(*args) if self else None)

    def _on_error(self, message: str) -> None:
        self._fetch.Enable()
        self._update_buttons()
        self._set_status(message, error=True)

    def _set_status(self, message: str, error: bool = False) -> None:
        self._status.SetForegroundColour(wx.RED if error else wx.NullColour)
        self._status.SetLabelText(message)
        self._status.SetToolTip(message)

    # -- Fetch ---------------------------------------------------------------

    def _on_fetch(self, _event: wx.Event) -> None:
        if not self._fetch.IsEnabled():  # Enter pressed during a fetch
            return
        lcsc = self._input.GetValue().strip().upper()
        if not PART_RE.fullmatch(lcsc):
            self._set_status("Part numbers look like C12345", error=True)
            return
        self._lcsc, self._part = lcsc, None
        self._panel.show(None, f"Fetching {lcsc} ...")
        self._set_status("")
        self._run(self._fetch_part, lcsc)

    def _fetch_part(self, lcsc: str) -> None:
        try:
            self._client.uuids(lcsc)  # so that Import is only offered if it can work
            part = self._client.part(lcsc)
        except Exception:
            self._post(self._panel.show, None, f"Could not fetch {lcsc}")
            raise
        self._post(self._on_fetched, part, find_part(lcsc, self._project))
        self._post(self._on_picture, part, self._client.image(part))

    def _on_fetched(self, part: Part, installed: list[tuple[str, str]]) -> None:
        self._part, self._installed = part, installed
        self._panel.show(part)
        self._fetch.Enable()
        self._update_buttons()
        if installed:
            self._set_status(f"Already available as {':'.join(installed[0])}")
        else:
            self._set_status(f"Ready to import {part.lcsc}")

    def _on_picture(self, part: Part, data: bytes | None) -> None:
        if part is self._part:
            self._panel.show_picture(data)

    # -- Import --------------------------------------------------------------

    def _on_import(self, _event: wx.Event) -> None:
        try:
            library = self._library()
            present = library.find(self._part.lcsc)
        except (OSError, UnicodeDecodeError) as exc:
            self._set_status(str(exc), error=True)
            return

        # Importing again into the same library is an update. A second copy in another
        # library is more often an accident.
        elsewhere = [":".join(i) for i in self._installed if i[0] != library.name]
        if elsewhere and not present:
            question = (
                f"{self._part.lcsc} is already available as\n\n"
                + "\n".join(elsewhere)
                + f"\n\nImport another copy into {library.name}?"
            )
            style = wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION
            if wx.MessageBox(question, "JLC2KiCad", style, self) != wx.YES:
                return

        models = ("STEP",) if self._with_model.GetValue() else ()
        self._run(self._import_part, self._part, library, models)

    def _import_part(self, part: Part, library: Library, models) -> None:
        def progress(message: str) -> None:
            self._post(self._set_status, message)

        result = import_part(
            self._client, part, library, models=models, progress=progress
        )
        installed = find_part(part.lcsc, self._project)
        self._post(self._on_imported, library, result, bool(models), installed)

    def _on_imported(
        self, library: Library, result: Result, wanted_model: bool, installed: list
    ) -> None:
        self._installed = installed
        self._fetch.Enable()
        self._update_buttons()
        self._set_status(f"Imported {library.name}:{result.symbol}")
        notes = [f"Symbol:\t{library.name}:{result.symbol}"]
        notes.append(f"Footprint:\t{result.footprint}")
        if wanted_model and not result.has_model:
            notes.append("\nEasyEDA has no 3D model for this part.")
        if result.tables_changed:
            notes.append(
                f"\nThe {library.name} library is new here. Reopen the project for "
                "KiCad to list it."
            )
        wx.MessageBox("\n".join(notes), "Import complete", wx.OK, self)

    # -- Remove --------------------------------------------------------------

    def _on_remove(self, _event: wx.Event) -> None:
        try:
            library = self._library()
            entry = library.find(self._lcsc)
            if entry and self._confirm_removal(library, entry):
                library.remove(self._lcsc)
                self._installed = find_part(self._lcsc, self._project)
                self._set_status(f"Removed {self._lcsc} from {library.name}")
        except (OSError, ValueError) as exc:
            self._set_status(str(exc), error=True)
        self._update_buttons()

    def _confirm_removal(self, library: Library, entry: Entry) -> bool:
        lines = [f"Remove {self._lcsc} from {library.name}?\n"]
        lines += [f"Symbol:\t{name}" for name in entry.symbols]
        lines += [f"Footprint:\t{name}, with its 3D model" for name in entry.footprints]
        if not entry.footprints:
            lines.append("\nIts footprint stays, as other parts use it.")
        used = library.used_in(entry, self._project) if self._project else []
        if used:
            model = " and loses its 3D model" if entry.footprints else ""
            lines.append(
                f"\nThis project uses it, in {', '.join(used)}. What is already placed "
                f"stays, but can no longer be updated from the library{model}."
            )
        if library.name == GLOBAL_NAME:
            lines.append("\nOther projects may use it too.")
        style = wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING
        return wx.MessageBox("\n".join(lines), "JLC2KiCad", style, self) == wx.YES


def show_import_dialog(project: Path | None = None) -> None:
    with ImportDialog(None, project) as dialog:
        dialog.ShowModal()
