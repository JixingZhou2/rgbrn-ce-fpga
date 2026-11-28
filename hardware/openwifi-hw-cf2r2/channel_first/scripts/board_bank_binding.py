"""Bind the supported B64/M4 RX source configuration to its compiled core.

This is a deliberately narrow source-policy checker, not an SV preprocessor.
Only the current literal adapter parameter header and MODE-only chan_est
instance are accepted. Unknown syntax is rejected rather than interpreted.
No Vivado, source edits, or model imports are performed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

from cf2_architecture import ARCHITECTURE, DEFAULT_ENGINE_PE,ENGINE_OWNERS, require_architecture
from receiver_architecture_binding import validate_receiver_core_defaults

PROFILE = [64, 4] * 7 + [64]
POLICY = "cf2_grouped_spatial2_literal_B64_M4_E64_64_OWNERS0123_456_MODE_only_instance_v4"
HDL_SUFFIXES = {".v", ".sv", ".vh", ".svh"}


class BindingError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise BindingError(message)


def sha(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def load(path):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            require(key not in result, "Duplicate JSON key: " + key)
            result[key] = value
        return result
    return json.loads(Path(path).read_text(encoding="utf-8-sig"),
                      object_pairs_hook=unique,
                      parse_constant=lambda value: require(False, "Non-finite JSON: " + value))


def tokens(text):
    """Lex comments and strings without confusing their contents with HDL."""
    result = []
    position = 0
    token = re.compile(r'\s+|//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|'
                       r'[A-Za-z_$][A-Za-z0-9_$]*|[0-9]+|.', re.S)
    while position < len(text):
        if text.startswith("/*", position) and "*/" not in text[position + 2:]:
            raise BindingError("Unterminated HDL block comment")
        match = token.match(text, position)
        require(match is not None, "Unsupported HDL text")
        value = match[0]
        if value == '"':
            raise BindingError("Unterminated HDL string")
        if value.startswith('"'):
            result.append("<STRING>")
        elif not (value.isspace() or value.startswith("//") or value.startswith("/*")):
            result.append(value)
        position = match.end()
    return result


def adapter_profile(text):
    values = tokens(text)
    require("\\" not in values, "Escaped identifiers are unsupported in adapter policy")
    require("defparam" not in values, "defparam is prohibited by the DCP bank policy")
    starts = [n for n, value in enumerate(values) if value == "module"]
    require(len(starts) == 1 and values[starts[0]:starts[0] + 4] ==
            ["module", "ce_core_cf_adapter", "#", "("],
            "Expected exactly one parameterized ce_core_cf_adapter module")
    start = starts[0] + 4
    try:
        end = values.index(")", start)
    except ValueError as exc:
        raise BindingError("Missing adapter parameter-header terminator") from exc
    header = values[start:end]
    prefix = ["parameter", "integer", "MODE", "=", "2", ",",
              "parameter", "integer", "BANKS", "[", "0", ":", "14", "]", "=", "'", "{"]
    require(header[:len(prefix)] == prefix and header[-1:] == ["}"],
            "Unsupported adapter parameter header: require literal MODE=2 and BANKS[0:14]='{...}")
    payload = header[len(prefix):-1]
    require(len(payload) == 29 and all(payload[n] == "," for n in range(1, 29, 2)) and
            all(re.fullmatch(r"(?:0|[1-9][0-9]*)", payload[n]) for n in range(0, 29, 2)),
            "BANKS must contain exactly 15 plain decimal literals; macros/expressions are unsupported")
    banks = [int(payload[n]) for n in range(0, 29, 2)]
    require(banks == PROFILE, "Adapter BANKS differs from the supported B64/M4 DCP: " + str(banks))
    require(values[end + 1:end + 2] == ["("], "Unsupported adapter port-header syntax")
    return banks


def instance_policy(text):
    values = tokens(text)
    require("\\" not in values, "Escaped identifiers are unsupported in chan_est policy")
    require("defparam" not in values, "defparam is prohibited by the DCP bank policy")
    require(values.count("module") == 1 and "chan_est" in values,
            "Expected a single chan_est module")
    positions = [n for n, value in enumerate(values) if value == "ce_core_cf_adapter"]
    require(len(positions) == 1, "chan_est must contain exactly one ce_core_cf_adapter instance")
    expected = ["ce_core_cf_adapter", "#", "(", ".", "MODE", "(", "CE_MODE", ")", ")",
                "u_core", "("]
    offset = positions[0]
    require(values[offset:offset + len(expected)] == expected,
            "Unsupported adapter instance: only #(.MODE(CE_MODE)) u_core is allowed; "
            "BANKS overrides and positional/unknown parameters are prohibited")
    require("BANKS" not in values and "SPATIAL_LANES" not in values,
            "chan_est must not declare or override BANKS or SPATIAL_LANES")
    return {"module": "ce_core_cf_adapter", "instance": "u_core",
            "named_parameters": {"MODE": "CE_MODE"}, "banks_override": False}


def capture(adapter: Path, chan_est: Path, dcp_config: Path, board_sources: Path):
    adapter, chan_est, dcp_config, board_sources = (
        Path(p).resolve(strict=True) for p in (adapter, chan_est, dcp_config, board_sources))
    require(adapter.name == "ce_core_cf_adapter.sv" and chan_est.name == "chan_est.v",
            "Expected the actual ce_core_cf_adapter.sv and chan_est.v source paths")
    config = require_architecture(load(dcp_config),"DCP build_config")
    require(config.get("interface") == "stream" and config.get("synthesis_top") == "cf_profile_top",
            "DCP build_config must describe stream cf_profile_top")
    banks = config.get("banks")
    require(isinstance(banks, list) and len(banks) == 15 and
            all(type(value) is int for value in banks) and banks == PROFILE,
            "DCP build_config banks must be the literal 15-item B64/M4 profile")
    inventory = load(board_sources)
    require(isinstance(inventory, dict) and isinstance(inventory.get("files"), list),
            "board_sources requires a files array")
    rows = inventory["files"]
    paths = [Path(row["source"]).resolve(strict=True) for row in rows]
    require(len(paths) == len(set(paths)), "Duplicate source in board_sources")
    for target in (adapter, chan_est):
        matching = [p for p in paths if p.name.lower() == target.name.lower()]
        require(matching == [target], "Actual source is not unique in board_sources: " + str(target))
    scanned = []
    source_bytes = {}
    for path, row in zip(paths, rows):
        data = path.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        require(digest == row.get("sha256"), "Board source SHA mismatch: " + str(path))
        if path.suffix.lower() not in HDL_SUFFIXES:
            continue
        code = tokens(data.decode("utf-8-sig"))
        require("defparam" not in code,
                "Current DCP source policy supports no defparam (including vendor forms); "
                "review this unsupported HDL before extending the policy: " + str(path))
        if path not in (adapter, chan_est):
            require("ce_core_cf_adapter" not in code,
                    "Additional adapter declaration/reference outside the two supported sources: " + str(path))
        scanned.append({"path": str(path), "sha256": digest})
        if path in (adapter, chan_est):
            source_bytes[path] = data
    cf = adapter.parents[3]/"channel_first"
    core_defaults = validate_receiver_core_defaults(cf,adapter)
    core_manifest = dcp_config.parent/"source_manifest.json"
    core_inventory = require_architecture(load(core_manifest),"DCP source manifest")
    require(isinstance(core_inventory.get("files"),list),"DCP source manifest requires files")
    for path,digest in core_defaults["sources"].items():
        if Path(path)==adapter:continue
        matches=[row for row in core_inventory["files"] if Path(row["source"]).resolve()==Path(path)]
        require(len(matches)==1 and matches[0].get("source_sha256")==digest,
                "Receiver core defaults differ from synthesized source: "+path)
        require(sha(Path(matches[0]["snapshot"]))==matches[0].get("snapshot_sha256"),
                "Synthesized default source snapshot changed: "+path)
    profile = adapter_profile(source_bytes[adapter].decode("utf-8-sig"))
    instance = instance_policy(source_bytes[chan_est].decode("utf-8-sig"))
    return {
        "schema_version": 3, "status": "PASS", "policy": POLICY,
        "architecture": ARCHITECTURE, "spatial_lanes": 2, "banks_per_lane": True, "engine_pe": list(DEFAULT_ENGINE_PE), "engine_owners": ENGINE_OWNERS,
        "core_defaults": core_defaults,
        "core_source_manifest": {"path":str(core_manifest),"sha256":sha(core_manifest)},
        "scope": "Restricted source configuration and DCP profile binding; not a general SV elaborator",
        "adapter": {"path": str(adapter), "sha256": hashlib.sha256(source_bytes[adapter]).hexdigest(),
                    "literal_banks": profile},
        "chan_est": {"path": str(chan_est), "sha256": hashlib.sha256(source_bytes[chan_est]).hexdigest(),
                     "instance": instance},
        "dcp_config": {"path": str(dcp_config), "sha256": sha(dcp_config),
                       "profile": banks, "interface": "stream", "synthesis_top": "cf_profile_top",
                       "architecture": ARCHITECTURE, "spatial_lanes": 2, "banks_per_lane": True, "engine_pe": list(DEFAULT_ENGINE_PE), "engine_owners": ENGINE_OWNERS},
        "board_sources": {"path": str(board_sources), "sha256": sha(board_sources),
                          "files_checked": len(rows)},
        "hdl_no_defparam": sorted(scanned, key=lambda row: row["path"].casefold()),
    }


def check(binding: Path, board_sources: Path):
    recorded = require_architecture(load(binding),"bank binding")
    require(recorded.get("schema_version") == 3 and recorded.get("status") == "PASS" and
            recorded.get("policy") == POLICY, "Unsupported or failed bank binding record")
    require(Path(recorded["board_sources"]["path"]).resolve() == Path(board_sources).resolve(),
            "Bank binding refers to a different board_sources manifest")
    current = capture(Path(recorded["adapter"]["path"]), Path(recorded["chan_est"]["path"]),
                      Path(recorded["dcp_config"]["path"]), board_sources)
    require(recorded == current, "Bank binding differs from a fresh source/configuration check")
    return current


def audit(directory: Path, result: dict, core_binding: dict):
    """Independent final audit: producer hashes, fresh policy, copied DCP config."""
    directory = Path(directory).resolve()
    require_architecture(result,"board result")
    require_architecture(core_binding,"linked core binding")
    for filename, key in (("bank_binding.json", "bank_binding_sha256"),
                          ("bank_binding_recheck.json", "bank_binding_recheck_sha256")):
        require(result.get(key) == sha(directory / filename),
                "Producer bank-binding SHA mismatch/missing: " + key)
    original = check(directory / "bank_binding.json", directory / "board_sources.json")
    require(load(directory / "bank_binding_recheck.json") == original,
            "Final bank-binding recheck differs from the initial record")
    require(sha(directory / "core_build_config.json") == original["dcp_config"]["sha256"],
            "Audited core_build_config differs from the bank-bound DCP configuration")
    require(core_binding.get("profile") == original["dcp_config"]["profile"],
            "Linked core profile differs from the source bank binding")
    return original


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("capture")
    create.add_argument("--adapter", type=Path, required=True)
    create.add_argument("--chan-est", type=Path, required=True)
    create.add_argument("--dcp-config", type=Path, required=True)
    create.add_argument("--board-sources", type=Path, required=True)
    create.add_argument("--output", type=Path, required=True)
    verify = commands.add_parser("check")
    verify.add_argument("--binding", type=Path, required=True)
    verify.add_argument("--board-sources", type=Path, required=True)
    verify.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        require(not args.output.exists(), "Refusing to overwrite bank-binding evidence: " + str(args.output))
        data = (capture(args.adapter, args.chan_est, args.dcp_config, args.board_sources)
                if args.command == "capture" else check(args.binding, args.board_sources))
        with args.output.open("x", encoding="utf-8") as stream:
            stream.write(json.dumps(data, indent=2) + "\n")
        print("CF-BOARD-BANK-BINDING-PASS " + json.dumps({
            "output": str(args.output.resolve()), "sha256": sha(args.output), "profile": PROFILE}))
        return 0
    except (BindingError, OSError, ValueError, KeyError, TypeError, UnicodeError) as exc:
        print("CF-BOARD-BANK-BINDING-FAIL: " + str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
