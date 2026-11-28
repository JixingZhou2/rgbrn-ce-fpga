"""Exact grouped-core selection for fresh board projects; no simulation claim."""
from pathlib import Path
import argparse
import hashlib
import json
import sys

from cf2_shared_config import selected_rtl
from cf2_architecture import require_tree, require_core_paths
from receiver_architecture_binding import validate_receiver_core_defaults, identity


# the MEM sets of this tree that a board build injects (the receiver tree's own set, or -weights v3 / v6 / mixed)
PARAMETER_SETS = ("ip/openofdm_rx/verilog/bnn_params", "channel_first/model/params_v3",
                  "channel_first/model/params_v6", "channel_first/model/params_mixed_af")


def sha(path):
    with Path(path).open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def contract(cf, project, parameters=None):
    cf = require_tree(cf)
    project = Path(project).resolve()
    if project.suffix.lower() != ".xpr":
        raise ValueError("Board project must use an .xpr path")
    selected = require_core_paths(selected_rtl(cf), cf)
    units = [p for p in selected if p.suffix == ".sv"]
    if len(units) != 13:
        raise ValueError("Expected exactly 13 grouped-core compilation units")
    units.sort(key=lambda p: (p.name != "cf_pkg.sv", p.as_posix()))
    header = cf / "rtl/arithmetic/ce_core_rtl_defs.vh"
    geometry = validate_receiver_core_defaults(cf, cf.parent / "ip/openofdm_rx/verilog/ce_core_cf_adapter.sv")
    # The original workspace imported this layout helper from <workspace>/scripts.
    # In the portable release the two definitions live next to this file.
    sys.path.insert(0, str(cf / "scripts"))
    from cf2_parameter_layout import PARAMETER_LAYOUT, read_mem as _read_mem
    # the MEM images that the board build injects; default: the receiver tree's own set (PS-based flow)
    default_parameters = cf.parent / "ip/openofdm_rx/verilog/bnn_params"
    parameters = Path(parameters).resolve() if parameters else default_parameters
    if {p.name for p in parameters.glob("*.mem")} != {name for name, _, _ in PARAMETER_LAYOUT}:
        raise ValueError("Expected exactly the six model parameter MEM files")
    words = []
    for name, depth, width in PARAMETER_LAYOUT:
        values = _read_mem(parameters / name, depth, width)
        digest = hashlib.sha256("".join(f"{v:0{(width + 3) // 4}x}\n" for v in values).encode("ascii")).hexdigest()
        words.append({"name": name, "path": str(parameters / name), "words": depth, "width": width,
                      "sha256": sha(parameters / name), "words_sha256": digest})
    return {
        "status": "SOURCE_SELECTION_ONLY_REQUIRES_NEW_VALIDATION",
        **identity(), "project": str(project), "root": str(cf),
        "core_files": [{"path": str(p), "sha256": sha(p)} for p in selected],
        "compilation_units": [str(p) for p in units], "header": str(header),
        "receiver_default_binding": geometry,
        "parameters": words, "parameter_word_count": sum(row["words"] for row in words),
        "inactive_alternative": str(cf / "rtl/cf_block.sv"),
    }


def fingerprint(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def binding_path(project):
    return Path(project).resolve().parent / "cf_config/cf2_source_binding.json"


def check_binding(cf, project, parameters=None):
    path = binding_path(project)
    recorded = json.loads(path.read_text(encoding="utf-8-sig"))
    # the binding records the MEM set that the build injected: the directory named here, else one of this tree's sets
    used = Path(recorded["parameters"][0]["path"]).parent.resolve()
    if parameters:
        if used != Path(parameters).resolve():
            raise ValueError(f"The binding records the MEM images of {used}, not those of {parameters}")
    elif used not in {(Path(cf).resolve().parent / name).resolve() for name in PARAMETER_SETS}:
        raise ValueError(f"The binding records MEM images outside the parameter sets of this tree: {used}")
    current = contract(cf, project, used)
    if recorded != current:
        raise ValueError("Board source/architecture/project binding changed; copied historical XPRs are not CF2 validation")
    from cf2_parameter_layout import read_mem as _read_mem
    for row in current["parameters"]:
        path = Path(project).resolve().parent / "cf_config/params" / row["name"]
        values = _read_mem(path, row["words"], row["width"])
        digest = hashlib.sha256("".join(f"{v:0{(row['width'] + 3) // 4}x}\n" for v in values).encode("ascii")).hexdigest()
        if digest != row["words_sha256"]:
            raise ValueError("Private board parameter words differ from the selected model: " + str(path))
    return current


def tcl_atom(value):
    text = str(value).replace("\\", "/")
    if any(c in text for c in '{}\n\r'):
        raise ValueError("Unsupported Tcl path character")
    return "{" + text + "}"


def tcl_selection(data):
    return "\n".join((
        "set CF_CORE_SOURCES [list " + " ".join(tcl_atom(p) for p in data["compilation_units"]) + "]",
        "set CF_CORE_HEADER " + tcl_atom(data["header"]),
        "set CF_SOURCE_FINGERPRINT " + tcl_atom(fingerprint(data)),
    ))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--format", choices=("json", "tcl"), default="json")
    parser.add_argument("--write-binding", action="store_true")
    parser.add_argument("--check-binding", action="store_true")
    parser.add_argument("--expected-fingerprint")
    parser.add_argument("--parameters", type=Path,
                        help="directory of the six MEM images the build injects (default: ip/openofdm_rx/verilog/bnn_params; "
                             "--check-binding without it accepts the recorded directory if it is a parameter set of this tree)")
    args = parser.parse_args()
    if args.write_binding and args.check_binding:
        parser.error("Choose write or check binding")
    try:
        data = (check_binding(args.root, args.project, args.parameters) if args.check_binding
                else contract(args.root, args.project, args.parameters))
        if args.expected_fingerprint and fingerprint(data) != args.expected_fingerprint:
            raise ValueError("Canonical sources changed while preparing the board project")
        if args.write_binding:
            path = binding_path(args.project)
            with path.open("x", encoding="utf-8") as handle:
                json.dump(data, handle, indent=2)
                handle.write("\n")
        print(tcl_selection(data) if args.format == "tcl" else json.dumps(data, indent=2))
    except (ValueError, OSError, KeyError, IndexError, TypeError) as exc:
        parser.exit(1, "CF2 board source selection failed: " + str(exc) + "\n")


if __name__ == "__main__":
    main()
