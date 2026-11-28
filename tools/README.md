# tools/

Shared entry points and verification tools. Use Python 3.11 or newer for the PS board scripts and full checks. They start Vivado, MATLAB, a training run or the board only when asked to: through the
`repro.py` targets that need them (Vivado and board steps need `--run`) or `fetch_assets.py --regenerate ID --run --yes`;
`check_repo.py --full` runs the CPU smoke training.

| File | Purpose |
|---|---|
| `repo_root.py` | Finds the repository root from any script location and resolves the external tools (Python, Vivado, MATLAB, JTAG cable serial) from environment variables, with clear error messages. |
| `scrub_paths.py` | Removes workstation-specific strings (absolute paths, user and host names, JTAG cable serial, personal e-mail addresses) from text before it enters the repository; also the `--check` gate used by the repository checks. |
| `test_scrub_paths.py` | Unit tests for both tools (`python -B tools/test_scrub_paths.py`, 34 tests, synthetic private values only, no external dependencies). |
| `repro.py` | The single command line of the repository: `python -B tools/repro.py list` shows every target (setup, verify, assets, data, train, eval, cpp, rtl-sim, rtl-per, cpp-per, dse-sim, dse-synth, synth, build-board, board-ps, board, power, mixed, figures, tables, numbers, check, ...). `run.ps1` and the `Makefile` are thin wrappers around it. Steps that need Vivado, a board or a long run are printed and executed only with `--run`; the `data` and `train` targets are the exception and start MATLAB or the training at once. `--dry` selects the plan / prepare-only mode of the tools that have one; it never installs packages, starts a training or MATLAB, downloads assets or rewrites tracked files (`setup`, `manifest`, `assets --mode download` / `extract`, `tables --write`, `eval` and `cpp` only print their command). |
| `check_repo.py` | The repository checks C1-C28 (manifest, privacy, size limit, syntax of every `.py` / `.ps1` / `.tcl`, board-free self tests, paper numbers, Markdown links, stale statements, licence audit, asset catalogue). `--full` adds the long board-free runs; `--full --no-train` leaves out the CPU smoke training (C11), and `repro.py check --full --dry` passes it. Nothing in it starts Vivado, MATLAB or the board. |
| `fetch_assets.py` | List, verify, download, extract and regenerate the release assets of `release/assets.json` (standard library only). |
| `resolve_tools.ps1` | Tool lookup (Vivado, Python), argument quoting and result-marker checks, dot-sourced by the PowerShell scripts; the bash counterpart is `4_fpga/resolve_tools.sh`. |

The repository-level `verify_manifest.py` (hashes of every shipped file, `--strict` rejects unlisted, oversized and
forbidden files) and the documents `README.md`, `NOTICE.md`, `docs/PAPER_MAP.md` complete the tool set.

## Environment variables

Nothing in the repository hard-codes a machine path. Scripts read these variables in the order listed;
`python -B tools/repo_root.py` prints what resolves on your machine.

| Setting | Variables | Meaning |
|---|---|---|
| Python | `RGBRN_PYTHON`, `CF_PYTHON`, `HWAXI_PYTHON` | interpreter for child processes; default is the running interpreter (`repro.py` hands it to child scripts in `RGBRN_PYTHON` and `CF_PYTHON` when those are unset), while the PowerShell and bash scripts take `python` / `python3` on `PATH`, skipping the Microsoft Store alias. A variable that names no file stops `repro.py` with exit 2 (`list` still works; `env` and `--print` only warn) |
| Vivado 2025.2 | `VIVADO`, `CF_VIVADO`, `HWAXI_VIVADO` | the install directory that contains `bin/vivado.bat` (its `bin` folder or the `vivado.bat` inside that folder is accepted as well); a variable that names no installation is reported and passed over; otherwise `vivado` on `PATH`. A command-line value (`--vivado`, `-Vivado`, `-v` of the bash scripts) comes first; one that does not resolve is an error, and no other installation is used. A wrapper `vivado.bat` outside such a `bin` folder works only where the file itself is started (the `4_fpga` and synthesis scripts, the board harness, `repro.py synth` / `route` / `build-board`); steps that need the install directory report it or end with an error |
| MATLAB | `MATLAB`, `MATLAB_ROOT`, `RGBRN_MATLAB` | install directory (contains `bin/matlab.exe`) or the executable; otherwise `matlab` on `PATH`. A command-line value (`--matlab`, `-Matlab`: install directory or `matlab.exe`) comes first; one that does not resolve is an error. Only the dataset-generation stage needs it |
| JTAG cable | `RGBRN_JTAG_SERIAL` | serial (substring of the Vivado `hw_target` name) of the cable to use; empty selects the first cable. The board harness (`5_board/harness`) reads it as the default of `--cable` / `-cable` |
| Repository root | `RGBRN_ROOT` | override of the automatic root search |
| Research data | `RGBRN_WS` | only needed when an imported script still carries the `<WS>` placeholder (see below) |
| Private scrub rules | `RGBRN_PRIVATE_RULES` | maintainers only: untracked JSON file with the private rules of `scrub_paths.py` (see below) |

PowerShell: `$env:VIVADO = 'C:\Xilinx\Vivado\2025.2'`. bash: `export VIVADO=/opt/Xilinx/Vivado/2025.2`.

Use from Python:

```python
import sys, pathlib
sys.path.insert(0, str(next(p for p in pathlib.Path(__file__).resolve().parents
                            if (p / "tools" / "repo_root.py").is_file()) / "tools"))
import repo_root as rr

rr.repo_root()            # Path of the repository
rr.repo_path("5_board")   # Path below the root
rr.python_exe()           # str
rr.vivado_bat()           # Path to bin/vivado.bat
rr.matlab_exe()           # Path to matlab.exe
rr.jtag_serial()          # "" when unset
rr.expand("<PYTHON> run.py -cable <JTAG_SERIAL>")   # resolve scrub placeholders
```

A missing tool raises `repo_root.ToolNotFound` whose message names the variables and shows the
PowerShell and bash command that sets them.

## scrub_paths.py

Every text, script or data file that is copied into the repository from the research workspace goes through
this tool. It is a library (`Scrubber`, `scrub_bytes`, `run_copy`, ...) and a command line:

```powershell
python -B tools\scrub_paths.py --report PATH...        # list every substitution, write nothing
python -B tools\scrub_paths.py --write  PATH...        # rewrite in place (refuses the research workspaces)
python -B tools\scrub_paths.py --check  PATH...        # exit 1 if a private pattern remains
python -B tools\scrub_paths.py --copy SRC... --to DEST # copy through the scrubber (staging)
python -B tools\scrub_paths.py --dump-rules            # show the active rules
```

### Private rules

The tool has two sets of rules. The **generic** rules are built in: any absolute path with a drive letter and any
e-mail address that is not whitelisted. The **private** rules (path prefixes of one workstation, user and host
names, the cable serial, protected directories) are never stored in the repository. They are read from an untracked
JSON file: `$env:RGBRN_PRIVATE_RULES`, or else `tools/private_rules.local.json` (git-ignored, left out of the
manifest and of the checks). The format is in the docstring of `scrub_paths.py`. Without such a file the tool says
so, handles the generic rules only, and check C2 of `check_repo.py` reports `WARN` instead of `PASS`. Maintainers
keep the file outside the repository folder and run the checks with it before publishing;
`--require-private-rules` makes a staging step fail without it.

Options: `--files-from LIST`, `--require-private-rules`, `--map WS_SUBPATH=REPLACEMENT` (rewrite a workspace sub-path to a repository-relative path, for example a
results directory that is shipped as `6_experiments/<topic>`), `--exclude GLOB`, `--allow-email ADDR`,
`--no-keep-generic`, `--extra-private FILE`, `--max-bytes N`, `--json OUT`, `--quiet`; for `--copy` also
`--dry-run`, `--overwrite`, `--allow-suffix .EXT`.

### Substitutions

(Rows other than the drive-letter path and the e-mail address need the private rules.)

| Found | Written |
|---|---|
| research workspace root and everything below it | `<WS>/sub/path` (or the `--map` target) |
| the Python interpreter of the experiment environment | `<PYTHON>`; its directory becomes `<PYTHON_ENV>` |
| the Vivado install directory | `<VIVADO_ROOT>/...` |
| other directories of the AMD tool installation | `<AMD_TOOLS>/...` |
| the MATLAB install directory | `<MATLAB_ROOT>/...` |
| the user's home directory; the user name | `<USER>/...`; `<USER>` |
| the JTAG cable serial | `<JTAG_SERIAL>` |
| the workstation host name | `<HOST>` |
| any other absolute path with a drive letter | `<ABS>/<last path segment>` |
| an e-mail address that is not whitelisted | `<EMAIL>` |

Path separators in the kept tail are normalised to `/`; JSON-escaped (`\\`) and Python-escaped paths are
recognised. Generic installer examples in documentation (`C:\Xilinx`, `C:\Program Files`, `C:\Python312`,
`C:\Windows`) and the upstream copyright e-mail addresses of the openwifi/OpenOFDM licence headers are kept on
purpose. The tool is idempotent, preserves the encoding (UTF-8, BOM, UTF-16, Latin-1) and the line endings of
each file, and leaves a JSON file untouched (with an error) if the rewritten text would not parse.

`--check` scans every file; text files for paths and addresses, binary files (checkpoints, archives) for the
private literals. It prints the rule and line number but never the private text itself.
`--copy` additionally refuses `.bit .dcp .xsa .wdb .exe .dll .sdf .elf .log .rpt`, `hw_server*` files and
files over 10 MB, never overwrites a file that already exists in the destination (files of the sanitised base
win) unless `--overwrite` is given, and refuses to write inside a protected research workspace.

### Placeholders in scripts

A placeholder left in code is an open item for the owner of that subtree: replace the literal by a lookup, e.g.

| Placeholder | Resolve with |
|---|---|
| `<PYTHON>` | `$env:RGBRN_PYTHON` / `CF_PYTHON` / `sys.executable` (`repo_root.python_exe()`) |
| `<VIVADO_ROOT>` | `$env:VIVADO` / `CF_VIVADO` (`repo_root.vivado_root()`) |
| `<MATLAB_ROOT>` | `$env:MATLAB` (`repo_root.matlab_root()`) |
| `<JTAG_SERIAL>` | `$env:RGBRN_JTAG_SERIAL` (`repo_root.jtag_serial()`) |
| `<WS>` | not shipped: use the repository-relative path of the copied data, or `$env:RGBRN_WS` |
| `<ABS>`, `<EMAIL>` | never expandable (the value was removed on purpose) |

`scrub_paths.py` prints the list of code files that received placeholders at the end of a `--report`/`--write`
run.

### Tests

```powershell
python -B tools\test_scrub_paths.py
```

The tests inject synthetic private values and read no private rules file, so neither the tool nor its tests contain
a real private string; `python -B tools\scrub_paths.py --check tools` passes.
