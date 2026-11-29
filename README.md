# Clickteam Automation

Clickteam Automation is an independent command-line utility for Clickteam Fusion 2.5 source projects. It extracts frame events from an `.mfa` file as editable text and applies those edits to produce an updated `.mfa`. Developers and AI coding agents can use the same commands to inspect events, make changes, and rebuild a project. Python scripts can also edit objects, images, animations, and global variables.

## Quick workflow for AI coding agents

With the local command catalog already configured, give the agent file and terminal access, the source MFA path, and a specific change to make.

1. Run `python tool/cftool.py export "Game.mfa" "builds/Game_src"`.
2. Use `app.txt` to locate the frame and its `index.txt` to find relevant events. Edit only the needed lines in that frame's `events.txt`.
3. Run `python tool/cftool.py build "Game.mfa" "builds/Game_src" "Game-edited.mfa"`.
4. Run `python tool/cftool.py check "Game-edited.mfa"` and report the output path and edits. Test the result in Fusion to verify behavior.

See [setup](#download-and-set-up-on-windows) if the catalog is missing and the [event text format](#event-text-format) for syntax. The utility runs locally without an AI account or API key.

One example task is to find the event that sets the player's starting lives and change it to five. Ask the agent to save a new MFA and report the frame and event it changed. With a chat-only assistant, run the commands locally and share the relevant exported events for editing.

## Download and set up on Windows

### Get the utility

Download the source ZIP from [Releases](https://github.com/Woloned/clickteam-automation/releases) or select **Code → Download ZIP** on the [project page](https://github.com/Woloned/clickteam-automation). Extract the ZIP and open PowerShell in the extracted directory. If you have Git, run these commands to download the repository.

```powershell
git clone https://github.com/Woloned/clickteam-automation.git
cd clickteam-automation
```

### Install Python and dependencies

You need Python 3.10 or later and a local Clickteam Fusion 2.5 installation. If Python is already installed, check it with `python --version`. On Windows, you can download [Python from python.org](https://www.python.org/downloads/windows/) or install it with WinGet.

```powershell
winget install --id Python.Python.3.12 --exact --source winget
```

Open a new PowerShell window after installing Python. Run the following from the utility's directory. Replace the example Fusion path with the directory containing `mmf2u.exe`.

```powershell
python -m pip install -r requirements-dev.txt
python tool/build_catalog.py "C:/Path/To/Clickteam Fusion 2.5"
python tool/cftool.py --version
```

The generator saves `tool/data/catalog.json` in the tool directory. It reads editor and extension resources from the local installation. The generated catalog stays on your machine and is excluded from the repository and source ZIP.

The command-line entry point is `python tool/cftool.py`. On Windows, `.\cftool.cmd` is a shortcut for it. Run `python tool/cftool.py --help` for command-line help.

## Edit and rebuild an MFA manually

1. Export the events. Replace `C:/Projects/Game.mfa` with the path to your source file.

   ```powershell
   python tool/cftool.py export "C:/Projects/Game.mfa" "builds/Game_src"
   ```

2. Open `builds/Game_src/app.txt` to find the frame you want. In that frame's folder under `builds/Game_src/frames/`, open `events.txt` in a text editor and save your edits as UTF-8. For a first edit, try adding a separate comment line such as `// Edited with Clickteam Automation`, with a blank line between it and the next event. To change behavior, find an existing event and adjust its value or action using the [event text format](#event-text-format).
3. Build a new MFA using the same source file and the edited export directory. Then check the exact output path and open the file in Fusion. Choose a fresh output filename on subsequent runs.

   ```powershell
   python tool/cftool.py build "C:/Projects/Game.mfa" "builds/Game_src" "C:/Projects/Game-edited.mfa"
   python tool/cftool.py check "C:/Projects/Game-edited.mfa"
   ```

An export includes `app.txt` with frames and globals, `.cftool.json` with build metadata, and three files per frame.

| File | Contents |
| --- | --- |
| `events.txt` | Editable conditions, actions, groups, and comments |
| `objects.txt` | Object types, variables, flags, animations, and instances |
| `index.txt` | Line references for groups, loops, timers, and variable writes |

`build` uses the original MFA as its base, so the text export alone is insufficient. Only changes to `events.txt` are applied. Unchanged events retain their original bytes where possible. Re-export if the source MFA has changed in Fusion. Exporting into an existing directory updates its text files.

cftool checks the serialized MFA and the edited event sheets before writing the result. If no event changes are found, `build` reports `nothing changed` and produces no file. The `check` command reports how many events differ after conversion to text and back, excluding known differences in comment handles and uninitialized fields. It returns exit code 1 for differences and 0 for a successful check. Open the rebuilt MFA in Fusion to validate runtime behavior.

### Output paths and overwrite

By default, the export is written to `builds/<name>_src` and a rebuilt or scripted project to `builds/<name>-edited.mfa`. If that MFA path is already occupied, cftool selects the next free numbered name, starting at `-edited-2.mfa`. Default paths are relative to the installation directory. An explicit relative path is resolved from the current working directory.

To replace an existing MFA, pass its path as the output and use `--overwrite`. This also works when the input and output refer to the same file.

```sh
python tool/cftool.py build "Game.mfa" "builds/Game_src" "Game.mfa" --overwrite
python tool/cftool.py run "Game.mfa" "edit.py" "Game.mfa" --overwrite
```

`--force` is an alias for `--overwrite`. Close the target project in Fusion before overwriting it. Create a separate backup if needed because cftool does not make a `.bak` file.

`builds/` contains generated output and can be removed in full. cftool and the release script recreate it as needed. Keep source MFA files and any edits or outputs you need to retain elsewhere.

## Command reference

Use `python tool/cftool.py COMMAND --help` to see the arguments for a specific command.

| Command | Purpose |
| --- | --- |
| `export SOURCE [DIRECTORY]` | Extract event text, object details, and an index from an MFA. |
| `build SOURCE DIRECTORY [OUTPUT]` | Apply edited event text to the source MFA and save the result. |
| `check SOURCE` | Verify that the events can be converted to text and back. |
| `run SOURCE SCRIPT [OUTPUT]` | Run a Python edit script and save the resulting MFA. |
| `--help` / `--version` | Show usage or the installed version. |

The table lists the arguments after `python tool/cftool.py`. Square brackets indicate optional arguments. `build` and `run` accept `--overwrite` for an existing output file.

## Event text format

```text
// Set initial values.

* Group {"Setup" id 100 closed}

  * Start of Frame
  - Global.Score = 0

* End group
```

- Start an event with `*`, add further conditions with `+`, and add actions with `-`. Use a blank line between events and indent two spaces per group or child-event level. Close them with `* End group` or `* End of child events`.
- Use `//` for event-sheet comments and `NOT` for negated conditions. The `inactive` group flag disables the group at startup. The `closed` flag collapses it in the editor.
- Copy the command spelling and parameter layout from an export. Parameters use braces. Variables can be written as `Object.Value`, `Object.$Text`, `Object.[3]`, `Global.Score`, and `GlobalStr.Title`. Enclose object names containing spaces in square brackets.
- Preserve `;;` suffixes when copying events. They carry metadata such as `off` for disabled events, `^xxxx` for flags, and `h=` for row height.
- Unknown commands and parameters may appear as `#a85`, `#c-90`, hexadecimal parameter blocks, or `#raw` records. Preserve those representations unless intentionally replacing the corresponding data.
- Group activation and deactivation actions can refer to groups defined later in the same event sheet with `{group "Group name"}`.

## Search and navigate an export

```sh
python tool/cfsearch.py "Score" --src "builds/Game_src"
python tool/cfmap.py tree "Main" --src "builds/Game_src"
python tool/cfmap.py links "Main" "Setup" --src "builds/Game_src"
```

`cfsearch.py` searches events, objects, and globals. Use `-f FRAME` to filter by frame, `-r` for a regular expression, or `-e`, `-o`, and `-g` to limit the search to events, objects, or globals.

| `cfmap.py` command | Purpose |
| --- | --- |
| `latest [DIR]` | Export the most recently modified MFA in a directory. |
| `tree FRAME [FILTER]` | List event groups as a tree. |
| `show FRAME GROUP` | Display the text of an event group. |
| `links FRAME GROUP` | Show group references, loops, timers, and variable writes. |
| `find FRAME REGEX` | Search a frame's event text and group the results. |
| `event FRAME LINE` | Show the event at a line and its child events. |
| `where FRAME LINE` | Show which groups contain a line. |
| `loop FRAME NAME` | Find where a loop or timer starts and where it is handled. |

Both scripts accept `--src DIR` or the `CFSRC` environment variable and default to `builds/Game_src`. Use `python tool/cfmap.py --help` or `python tool/cfsearch.py --help` to see all flags.

## Edit with Python

`run` executes a Python script with the loaded project available as `p`. Use scripts from sources you trust. The API in [cfproject.py](tool/cfproject.py) supports renaming and cloning objects, placing instances, editing initial values and strings where available, adding images, and assigning Active animation frames. `add_global_value` and `add_global_string` create entries if absent. `set_values` accepts integer initial values, or strings when called with `strings=True`.

### Add an object using a template

1. Find a suitable object in the target frame. The frame name is listed in `app.txt` and the object name is listed in its `objects.txt`. If the frame has no object of the required type, insert and configure a template in that frame in Fusion, then save the MFA. For an extension, add an example event in Fusion if you need to see how its commands are exported.
2. Save the script below as `edit.py`. Replace `Main` and `Sprite` with the exact names from your project. Choose an unused name for the copy.

   ```python
   # edit.py
   frame = p.frame("Main")
   frame.clone_object("Sprite", "SpriteCopy", place=(100, 120, 0))
   frame.set_values("SpriteCopy", {"Speed": 5})
   ```

3. Run the script, check the rebuilt file, and test it in Fusion.

   ```sh
   python tool/cftool.py run "Game.mfa" "edit.py" "Game-scripted.mfa"
   python tool/cftool.py check "Game-scripted.mfa"
   ```

`clone_object` uses a template in the same frame. `place=(x, y, layer)` places one instance, with `0` for the first layer. The clone copies the object's settings and uses the same image references. Events that refer to the original object remain attached to it. Add or update event references separately. For extension-specific settings, configure the template in Fusion. The public scripting API does not construct a new object type from scratch.

## Supported objects

| Object type | Support |
| --- | --- |
| Active | Read and save object data. Edit initial variables and animation frames through the Python API. |
| String | Read and save object data, including text paragraphs. Clone existing String objects. |
| Counter | Read, save, and clone existing Counter objects. |
| Score, Lives, Backdrop, Quick Backdrop | Read and save object data. The available editing operations depend on the type. |
| INI (`kcini.mfx`), Array (`kcarray.mfx`), and other compatible extensions | Read and save the common object data and preserve the extension's settings as binary data. A configured object can serve as a clone template. |

For extension conditions, actions, and expressions, the readable names and parameter support depend on the local catalog generated from the installed Fusion extensions. Some entries are shown in raw form. Preserve raw entries when editing nearby events. Question, RTF, and Sub-application currently lack object loaders.

## Compatibility

cftool targets Clickteam Fusion 2.5 MFA files. Support varies with the file structure and extension data. Object behaviors are kept as binary data and are outside the text editor's scope. Nonempty music banks and object fade transitions are currently unsupported.

## Development

| Module | Purpose |
| --- | --- |
| [mfa.py](tool/mfa.py) | Binary project reading and writing |
| [cfevents.py](tool/cfevents.py) | Conditions, actions, expressions, and parameter encoding |
| [cfframe.py](tool/cfframe.py) | Event sheets, groups, comments, and event byte reuse |
| [cfproject.py](tool/cfproject.py) | Project editing API and save verification |

The files in [tool/data](tool/data) provide command templates and parameter signatures. The local `catalog.json` describes built-in commands and extensions. The included `learned.json` stores inferred parameter types, expression padding, and condition flags. To regenerate the signatures, run the learning script from `tool/`.

```sh
cd tool
python learn.py "path/to/sample.mfa"
```

The catalog generator accepts an optional second argument pointing to a directory of supplemental catalog files. The learning script accepts one or more sample MFA files and replaces `data/learned.json` in the working directory.

To add support for an unreadable built-in object type, create a small MFA fixture in Fusion and add a matching reader and writer to `LOADERS` in [mfa.py](tool/mfa.py). For missing names of extension conditions, actions, or expressions, first regenerate the local catalog with the extension installed. If some commands are still missing, inspect their event codes and parameter signatures in a small fixture. Verify binary round-tripping, run `cftool check`, and open the rebuilt fixture in Fusion.

### Binary format notes

- The event number is its zero-based position plus one. The undo field stores the zero-based position.
- Event header flags include `0x2000` for events inside a group, `0x8000` for child events, `0x40` for an event with children, and `0x4000` for disabled events.
- Group start, group end, end of child events, and comment markers are represented by event codes `-10`, `-11`, `-42`, and `-9`, respectively. Comment text is stored in `Rems`.
- For an unprotected group, the UID is the 32-bit result of `32767 * name_length + 14649 - sum(character_codes)`. Comment parameter `37` stores the `Rems` handle in a 32-bit field at byte offset 92.
- Animation parameters `10` and `57` are 34 and 68 bytes respectively. They contain an animation index and a zero-padded UTF-16 name. The name can fill its field without a terminator.
- In `Create {Object at x,y layer L id N}`, `N` refers to a frame instance. Include a frame instance when preparing a new object for a Create action.
- Avoid alterable value names that collide with built-in object expressions such as `X`, `Y`, or `Dir`. The expression parser rejects ambiguous references.
- Image-bank BGR rows are padded to an even pixel count. Alpha rows are padded to a multiple of four bytes.
- The String object loader header is 24 bytes. It stores the width, height, font ID, color, text flags, and a trailing field.

### Tests and packaging

From the project directory, run the CLI and packaging tests and build the source archive.

```sh
python -m unittest discover -s tests -v
python scripts/build_release.py
```

The packaging script writes `builds/release/clickteam-automation-<version>-source.zip` and its SHA-256 checksum. It includes the license, source code, documentation, and tests.

## License

The source code and documentation are available under the [MIT License](LICENSE). The license applies to this project. Clickteam Fusion and its extensions are provided separately under their respective licenses.
