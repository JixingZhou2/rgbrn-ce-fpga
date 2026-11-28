"""Capture and revalidate the generated board clock configuration without Vivado.

This binds configuration files, not a synthesized or routed checkpoint. Nominal
frequencies use PRIM_IN_FREQ; MMCM periods retain Vivado's rounded CLKIN1_PERIOD.
"""
from __future__ import annotations

import argparse
from decimal import Decimal, InvalidOperation
import hashlib
import json
from pathlib import Path
import re
import sys
import xml.etree.ElementTree as ET


class ProfileError(ValueError):
    """Missing, ambiguous, changed, or inconsistent clock configuration."""


MMCM_KEYS = (
    "DIVCLK_DIVIDE", "CLKFBOUT_MULT_F", "CLKOUT0_DIVIDE_F", "CLKOUT1_DIVIDE",
    "CLKIN1_PERIOD", "CLKOUT0_PHASE", "CLKOUT1_PHASE", "CLKFBOUT_PHASE",
)
INTEGER_KEYS = {"DIVCLK_DIVIDE", "CLKOUT1_DIVIDE"}


def require(condition, message):
    if not condition:
        raise ProfileError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def _object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "Duplicate JSON key: " + key)
        result[key] = value
    return result


def _constant(value):
    raise ProfileError("Non-finite JSON number: " + value)


def load_json(data):
    return json.loads(data.decode("utf-8-sig"), object_pairs_hook=_object,
                      parse_constant=_constant)


def number(value, label):
    require(isinstance(value, (str, int, float)) and not isinstance(value, bool),
            "Invalid numeric field: " + label)
    try:
        result = Decimal(str(value))
    except InvalidOperation as exc:
        raise ProfileError("Invalid numeric field: " + label) from exc
    require(result.is_finite(), "Non-finite numeric field: " + label)
    return result


def one(values, label):
    require(len(values) == 1, "Expected exactly one " + label)
    return values[0]


def capture_profile(project, ce_mhz=200):
    """Return a profile after independently checking XPR, BD, XCI, and RTL."""
    require(ce_mhz in (200, 225, 250) and not isinstance(ce_mhz, bool),
            "ce_mhz must be 200, 225, or 250")
    project = Path(project).resolve(strict=True)
    require(project.suffix.lower() == ".xpr", "Project must be an XPR file")
    snapshots = {}

    def read(path):
        path = Path(path).resolve(strict=True)
        data = path.read_bytes()
        if path in snapshots:
            require(snapshots[path] == data, "File changed while reading: " + str(path))
        snapshots[path] = data
        return path, data

    _, xpr_bytes = read(project)
    xpr = ET.fromstring(xpr_bytes)
    require(xpr.tag == "Project", "Unsupported XPR root")
    macros = {"$PPRDIR": project.parent,
              "$PSRCDIR": project.parent / (project.stem + ".srcs"),
              "$PGENDIR": project.parent / (project.stem + ".gen")}

    def xpr_path(raw):
        require(isinstance(raw, str), "Missing XPR file path")
        for macro, directory in macros.items():
            raw = raw.replace(macro, directory.as_posix())
        require("$" not in raw, "Unknown XPR path variable: " + raw)
        candidate = Path(raw.replace("\\", "/"))
        return candidate if candidate.is_absolute() else project.parent / candidate

    source_set = one(xpr.findall("./FileSets/FileSet[@Name='sources_1']"), "sources_1 fileset")
    bd_paths = [xpr_path(item.attrib["Path"]) for item in source_set.findall("File")
                if item.attrib.get("Path", "").lower().endswith(".bd")]
    bd_path, bd_bytes = read(one(bd_paths, "top-level source BD"))
    design = load_json(bd_bytes)["design"]
    components = design["components"]
    name, component = one([(name, item) for name, item in components.items()
                           if item.get("vlnv") == "xilinx.com:ip:clk_wiz:6.0"],
                          "Clock Wizard 6.0 component")
    params = component["parameters"]
    requested = {"input_mhz": 300, "rx_mhz": 100, "ce_mhz": int(ce_mhz)}
    request_keys = {"PRIM_IN_FREQ": 300, "CLKOUT1_REQUESTED_OUT_FREQ": 100,
                    "CLKOUT2_REQUESTED_OUT_FREQ": ce_mhz}
    for key, expected in request_keys.items():
        require(number(params[key]["value"], "BD " + key) == expected,
                "BD requested frequency differs: " + key)
    require(params["CLKOUT2_USED"]["value"].lower() == "true" and
            number(params["NUM_OUT_CLKS"]["value"], "BD NUM_OUT_CLKS") == 2,
            "BD must enable exactly two clock outputs")

    # Bind output roles to the actual receiver connections, not clock names.
    for port, sink in (("clk_out1", "openofdm_rx_0/s00_axi_aclk"),
                       ("clk_out2", "openofdm_rx_0/ce_clk")):
        net = one([item for item in design["nets"].values()
                   if name + "/" + port in item.get("ports", [])], port + " BD net")
        require(sink in net["ports"], "Clock output does not drive expected receiver pin: " + sink)
        require(sum(sink in item.get("ports", []) for item in design["nets"].values()) == 1,
                "Receiver clock pin has ambiguous BD connectivity: " + sink)

    xci_path, xci_bytes = read(bd_path.parent / component["xci_path"].replace("\\", "/"))
    xci = load_json(xci_bytes)
    require(xci.get("schema") == "xilinx.com:schema:json_instance:1.0", "Unsupported XCI schema")
    inst = xci["ip_inst"]
    require(inst["component_reference"] == component["vlnv"] and
            inst["xci_name"] == component["xci_name"] and inst["cell_name"] == name,
            "BD/XCI Clock Wizard identity differs")
    cp = inst["parameters"]["component_parameters"]

    def value(key):
        entries = cp[key]
        require(isinstance(entries, list), "Invalid XCI parameter: " + key)
        return one(entries, "XCI parameter value for " + key)["value"]

    for key, expected in request_keys.items():
        require(number(value(key), "XCI " + key) == expected,
                "XCI requested frequency differs: " + key)
    require(value("PRIMITIVE") == "MMCM", "Clock Wizard primitive must be MMCM")
    require(value("CLKOUT1_USED").lower() == value("CLKOUT2_USED").lower() == "true" and
            number(value("NUM_OUT_CLKS"), "XCI NUM_OUT_CLKS") == 2,
            "XCI must enable exactly two clock outputs")
    for key in ("USE_DYN_RECONFIG", "USE_DYN_PHASE_SHIFT", "USE_INCLK_SWITCHOVER", "USE_SPREAD_SPECTRUM"):
        require(value(key).lower() == "false", "Unsupported dynamic clock feature: " + key)
    require(value("CLK_OUT1_PORT") == "clk_out1" and value("CLK_OUT2_PORT") == "clk_out2",
            "Unexpected Clock Wizard output names")

    gen_dir = (xci_path.parent / inst["gen_directory"].replace("\\", "/")).resolve(strict=True)
    rtl_path, rtl_bytes = read(gen_dir / (inst["xci_name"] + "_clk_wiz.v"))
    rtl = re.sub(r"/\*.*?\*/|//[^\n]*", "", rtl_bytes.decode("utf-8-sig"), flags=re.S)
    # Generated Wizard RTL uses literal parameters. Reject expressions and
    # ambiguous instances instead of evaluating Verilog or guessing defaults.
    block = one(re.findall(r"\bMMCME4_ADV\s*#\s*\((.*?)\)\s+\w+\s*\((.*?)\)\s*;", rtl, re.S),
                "MMCME4_ADV instance")
    actual = {}
    for key in MMCM_KEYS:
        literal = one(re.findall(r"\." + key + r"\s*\(\s*([^()]*)\s*\)", block[0]), key + " parameter")
        require(re.fullmatch(r"[+-]?\d+(?:\.\d+)?", literal.strip()) is not None,
                "MMCM parameter must be a numeric literal: " + key)
        actual[key] = number(literal.strip(), "RTL " + key)
        require(actual[key] == number(value("MMCM_" + key), "XCI MMCM_" + key),
                "XCI/RTL MMCM parameter differs: " + key)
        if key in INTEGER_KEYS:
            require(actual[key] == actual[key].to_integral_value(), "Non-integral MMCM divider: " + key)
    for key in ("DIVCLK_DIVIDE", "CLKFBOUT_MULT_F", "CLKOUT0_DIVIDE_F", "CLKOUT1_DIVIDE", "CLKIN1_PERIOD"):
        require(actual[key] > 0, "Non-positive MMCM parameter: " + key)
    for key in ("CLKOUT0_PHASE", "CLKOUT1_PHASE", "CLKFBOUT_PHASE"):
        require(actual[key] == 0, "Nonzero clock phase is outside this board profile: " + key)
    require(abs(actual["CLKIN1_PERIOD"] - Decimal(1000) / 300) <= Decimal("0.0005"),
            "MMCM input period does not match the 300 MHz source")

    def connection(text, key):
        return one(re.findall(r"\." + key + r"\s*\(\s*([^()]*)\s*\)", text), key + " connection").strip()

    for pin, expected in (("CLKINSEL", "1'b1"), ("DEN", "1'b0"), ("DWE", "1'b0"), ("PSEN", "1'b0")):
        require(connection(block[1], pin) == expected, "MMCM is not statically configured: " + pin)
    for mmcm_port, output in (("CLKOUT0", "clk_out1"), ("CLKOUT1", "clk_out2")):
        wire = connection(block[1], mmcm_port)
        buffers = re.findall(r"\bBUFG\s+\w+\s*\((.*?)\)\s*;", rtl, re.S)
        matches = [buf for buf in buffers if connection(buf, "O") == output]
        require(connection(one(matches, output + " BUFG"), "I") == wire,
                "MMCM output is not connected to expected clock port: " + output)

    ratio = actual["CLKFBOUT_MULT_F"] / actual["DIVCLK_DIVIDE"]
    rx = Decimal(300) * ratio / actual["CLKOUT0_DIVIDE_F"]
    ce = Decimal(300) * ratio / actual["CLKOUT1_DIVIDE"]
    require(abs(rx - 100) <= Decimal("0.000001"), "Actual MMCM RX frequency is not 100 MHz")
    require(abs(ce - ce_mhz) <= Decimal("0.000001"), "Actual MMCM CE frequency differs from requested profile")
    calculated = {"rx_mhz": float(rx), "ce_mhz": float(ce),
                  "rx_period_ns_from_mmcm": float(actual["CLKIN1_PERIOD"] * actual["CLKOUT0_DIVIDE_F"] / ratio),
                  "ce_period_ns_from_mmcm": float(actual["CLKIN1_PERIOD"] * actual["CLKOUT1_DIVIDE"] / ratio)}
    for path, data in snapshots.items():
        require(path.read_bytes() == data, "File changed during capture: " + str(path))
    return {"schema_version": 1, "status": "VALIDATED_CONFIGURATION", "project": str(project),
            "requested": requested,
            "expected": {"input_period_ns": 1000 / 300, "rx_period_ns": 10, "ce_period_ns": 1000 / ce_mhz},
            "mmcm": {"primitive": "MMCME4_ADV", **{key: int(actual[key]) if key in INTEGER_KEYS else float(actual[key]) for key in MMCM_KEYS}},
            "calculated": calculated,
            "files": {label: {"path": str(path), "sha256": sha(snapshots[path])}
                      for label, path in (("bd", bd_path), ("xci", xci_path), ("generated_clock_rtl", rtl_path))}}


def validate_profile(profile, project, ce_mhz=200):
    """Re-read all bound files and recompute every profile field; return binding."""
    profile = Path(profile).resolve(strict=True)
    original = profile.read_bytes()
    recorded = load_json(original)
    current = capture_profile(project, ce_mhz)
    # Strict serialized equality also rejects bool-as-number and added fields.
    require(json.dumps(recorded, sort_keys=True, allow_nan=False) ==
            json.dumps(current, sort_keys=True, allow_nan=False),
            "Clock profile differs from current project, files, or calculated configuration")
    require(profile.read_bytes() == original, "Profile changed during validation")
    return {"status": "PASS", "profile_sha256": sha(original),
            "project": current["project"], "ce_mhz": int(ce_mhz)}


def write_fresh(path, data):
    path = Path(path)
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(data, stream, indent=2, allow_nan=False)
        stream.write("\n")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("capture", "validate"):
        sub = commands.add_parser(command)
        sub.add_argument("--project", required=True, type=Path)
        sub.add_argument("--ce-mhz", choices=(200, 225, 250), default=200, type=int)
        sub.add_argument("--output", required=command == "capture", type=Path)
        if command == "validate":
            sub.add_argument("--profile", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        if args.output:
            require(not args.output.exists(), "Refusing to overwrite output: " + str(args.output))
        result = (capture_profile(args.project, args.ce_mhz) if args.command == "capture" else
                  validate_profile(args.profile, args.project, args.ce_mhz))
        if args.output:
            write_fresh(args.output, result)
        print(json.dumps(result, indent=2, allow_nan=False))
    except (ProfileError, OSError, KeyError, TypeError, AttributeError, ET.ParseError, json.JSONDecodeError) as exc:
        print("Clock profile validation failed: " + str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
