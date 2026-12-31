# <img src="JLC2KiCad/icons/icon.svg" width="28" alt=""> JLC2KiCad

Import any JLCPCB/LCSC part into KiCad by its part number: symbol, footprint, 3D model and part details.

![The import dialog](images/dialog.png)

- Shows the part's picture, stock, price and class before you import it.
- Imports into the open project by default, so the project stays self-contained. A global library for all projects is one click away.
- Tells you if a library you already have contains the part, instead of quietly adding a second copy.
- Updates or removes parts you imported before, together with footprints and 3D models nothing else uses.
- Writes symbols with the same names and fields as the [JLCPCB library](https://github.com/CDFER/JLCPCB-Kicad-Library) in KiCad's Plugin and Content Manager (PCM), so both work with the same BOM tools.

## Install

Needs KiCad 8 or later, started at least once. There is nothing else to install.

```bash
git clone https://github.com/Ballistyxx/JLC2KiCad.git
cd JLC2KiCad
./install.sh        # Linux and macOS
```

On Windows, run `python install.py` (KiCad's own Python will do: `"C:\Program Files\KiCad\9.0\bin\python.exe" install.py`). Then restart KiCad.

The installer covers every KiCad 8+ it finds, including the Flatpak. It links to this directory, so `git pull` updates the plugin; keep the directory where it is. In KiCad 10 and later it also adds the schematic editor's button. That one needs KiCad's API server, so the installer offers to turn it on; to do it yourself, tick **Enable KiCad API** under **Preferences > Preferences > Plugins**. KiCad 8 and 9 only support plugins in the PCB editor.

Where links are not possible (Flatpak, most Windows setups) it makes a copy; run it again after an update.

| | |
|---|---|
| `./install.sh 9.0` | only this KiCad version |
| `./install.sh --copy` | copy instead of linking |
| `./install.sh --plugins-dir DIR` | a KiCad it does not find |
| `./install.sh --enable-api` | turn on the API server without asking |
| `./install.sh --uninstall` | remove the plugin; imported parts stay |

## Use

Click **JLC2KiCad** (![icon](JLC2KiCad/icons/icon_24.png)) in the toolbar of the PCB editor or (KiCad 10 and later) the schematic editor. Enter a part number such as `C25804`, click **Fetch**, then **Import**. The first time a project gets its library, reopen the project so that KiCad lists it.

If the library selected under **Import into** already has the part, the button reads **Re-import** and updates it, and **Remove** takes it out again. Remove keeps a footprint and 3D model that other parts in the library use, and works for parts JLCPCB no longer lists. It only touches the two libraries below.

### Where parts go

| | Library name | Files |
|---|---|---|
| This project (default) | `JLC2KiCad` | `lib/JLC2KiCad/` in the project |
| All projects | `JLC2KiCad_Global` | `libraries/JLC2KiCad_Global/` in KiCad's user directory |

Each holds a `.kicad_sym` file, a `.pretty` directory and a `.3dshapes` directory. The names differ because KiCad lets a project library hide a global one of the same name.

### Part format

| Field | Example |
|---|---|
| Symbol name | `0603,10kΩ` for resistors, capacitors and inductors; otherwise the part number, `STM32F103C8T6`. A second part with the same name gets `,(2)`. |
| Value | `10kΩ`, or the part number |
| `LCSC` | `C25804` |
| `Stock`, `Price` | `50988881`, `0.001USD` (for one, on the day of the import) |
| `Process`, `Minimum Qty`, `Attrition Qty` | `SMT`, `20`, `10` |
| `Class` | `Basic Component`, `Preferred Component` or `Extended Component` |
| `Category`, `Manufacturer`, `Part` | `Resistors,Chip Resistor - Surface Mount`, `UNI-ROYAL(Uniroyal Elec)`, `0603WAF1002T5E` |
| Specifications | `Resistance`, `Tolerance`, ... as JLCPCB names them |

### Command line

```bash
python -m JLC2KiCad C25804 C8734                  # into the project in this directory
python -m JLC2KiCad C25804 --global               # into the global library
python -m JLC2KiCad C25804 -dir parts -models WRL # just write the files to parts/
```

`pip install .` adds it as the `JLC2KiCad` command. See `--help` for the other options.

## Upgrading from 1.x

Run `./install.sh` again; it replaces the old plugin links. Existing projects keep working: their `jlcpcb_parts` and `JLCPCB_Footprints` libraries are left alone, and new imports go to `JLC2KiCad`. The `JLC2KiCadLib` command is now `JLC2KiCad`, with the same options; without `-dir` it now imports into the project.

## Development

| | |
|---|---|
| `api.py` | JLCPCB and EasyEDA requests, disk cache, the `Part` fields |
| `symbol.py`, `footprint.py`, `model3d.py` | EasyEDA drawings to KiCad formats |
| `library.py`, `sexpr.py` | library files and tables, edited in place |
| `plugin.py` | the PCB editor's button, a plugin inside KiCad |
| `plugin.json`, `schematic.py`, `ipc.py` | the schematic editor's button, a separate program that asks KiCad for the project over its IPC API |
| `importer.py` | the import steps, shared by `dialog.py` and `cli.py` |

Only the standard library may be used (plus `wx` and `pcbnew` in the plugin), as KiCad's bundled Python has no easy way to add packages. KiCad 8 on macOS has Python 3.9. Run the tests with `python -m unittest discover tests`.

KiCad's documentation says version 10 has plugins in the PCB editor only, but the schematic editor of 10.0.9 shows and runs them. It does not tell them the project's path, so `ipc.py` takes KiCad's working directory if the open schematic is in it, and otherwise (always on Windows) asks.

Being a separate program, the schematic editor's dialog is not tied to the editor's window. A tiling window manager may tile it; make windows of class `JLC2KiCad` float. In Hyprland's Lua configuration: `hl.window_rule({ match = { class = "^JLC2KiCad$" }, float = true, center = true })`.

EasyEDA's API is not documented and rejects the default user agents of Python's HTTP libraries.

## Credits

A fork of [JLC2KiCad_lib](https://github.com/TousstNicolas/JLC2KiCad_lib) by TousstNicolas, whose conversion of EasyEDA drawings this builds on. [MIT License](LICENSE).

EasyEDA | KiCad
---- | ----
![JLC Symbol](images/JLC_Symbol_1.png) | ![KiCad Symbol](images/KiCad_Symbol_1.png)
![JLC Footprint](images/JLC_Footprint_1.png) | ![KiCad Footprint](images/KiCad_Footprint_1.png)
![JLC 3D Model](images/JLC_3Dmodel.png) | ![KiCad 3D Model](images/KiCad_3Dmodel.png)
