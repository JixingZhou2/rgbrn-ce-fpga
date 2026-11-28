"""Small helpers shared by the system-level asset preparation scripts.

``declared_input_files`` binds every file that a completed manifest declares (artifacts, data file,
waveform I/Q files, generator sources, evidence) to its SHA-256 and never enumerates a raw directory
tree. It was written for the research workspace; here the generator-source keys of a manifest are
relative to the repository root.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import _paths

ROOT = _paths.ROOT


def sha(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def declared_input_files(manifest_path):
    """Bind declared files, never recursively enumerate a raw experiment tree."""
    manifest_path = Path(manifest_path).resolve()
    manifest = load(manifest_path)
    if manifest.get("status") != "completed":
        raise ValueError("Input manifest is not completed: " + str(manifest_path))
    files = {str(manifest_path): sha(manifest_path)}

    def bind(raw, expected=None, *, relative_to=None):
        path = Path(raw)
        base = manifest_path.parent if relative_to is None else relative_to
        path = (path if path.is_absolute() else base / path).resolve()
        digest = sha(path)
        if expected is not None and digest != expected:
            raise ValueError("Input artifact hash differs: " + str(path))
        files[str(path)] = digest

    for field in ("artifacts", "artifacts_sha256"):
        for raw, digest in manifest.get(field, {}).items():
            if not isinstance(digest, str):
                raise ValueError("Manifest artifacts must map paths to SHA256 strings")
            bind(raw, digest)
    if "data_file" in manifest:
        if not manifest.get("data_sha256"):
            raise ValueError("Channel bank requires data_sha256")
        bind(manifest["data_file"], manifest["data_sha256"])
    for packet in manifest.get("packets", []):
        if "iq_file" in packet:
            bind(packet["iq_file"], packet.get("iq_sha256"))
    # Generator source keys are repository-relative; generated artifacts and
    # evidence keys are relative to the manifest that declares them.
    for key in ("source_sha256", "source_hashes"):
        for raw, digest in manifest.get(key, {}).items():
            bind(raw, digest, relative_to=ROOT)
    for raw, digest in manifest.get("evidence_sha256", {}).items():
        bind(raw, digest)
    reference = manifest.get("reference", {})
    if isinstance(reference, dict) and reference.get("path"):
        bind(reference["path"], reference.get("sha256"))
    return files
