#!/usr/bin/env python3
"""Download one pull-request lane tool pinned in ci/toolchain-bom.yml.

Usage: fetch-pr-tool.py BOM TOOL DESTINATION

Downloads pr_lane.tools.<TOOL>.url, refuses a sha256 mismatch, unpacks the
archive into DESTINATION/<TOOL> and links its `binary` as DESTINATION/bin/<name>.
Runs from the trusted main checkout on iac-validate (migration design G2);
archives with absolute or parent paths, links, or special files are refused.
"""

import hashlib
from pathlib import Path
import sys
import shutil
import tarfile
import tempfile
import urllib.request

import yaml

LINK_NAMES = {"claude_code": "claude"}


def refuse(message):
    raise SystemExit(f"fetch-pr-tool: {message}")


def pin(bom_path, tool):
    bom = yaml.safe_load(Path(bom_path).read_text())
    entry = (((bom or {}).get("pr_lane") or {}).get("tools") or {}).get(tool)
    if not isinstance(entry, dict):
        refuse(f"{tool} is not pinned under pr_lane.tools")
    for key in ("version", "url", "sha256", "binary"):
        if not isinstance(entry.get(key), str) or not entry[key]:
            refuse(f"{tool} lacks {key}")
    if not entry["url"].startswith("https://"):
        refuse(f"{tool} url must be https")
    if len(entry["sha256"]) != 64 or any(c not in "0123456789abcdef" for c in entry["sha256"]):
        refuse(f"{tool} sha256 is not 64 lowercase hex digits")
    binary = Path(entry["binary"])
    if binary.is_absolute() or ".." in binary.parts:
        refuse(f"{tool} binary must be a relative path inside the archive")
    return entry


def safe_members(archive):
    for member in archive.getmembers():
        path = Path(member.name)
        if path.is_absolute() or ".." in path.parts:
            refuse(f"unsafe archive path {member.name!r}")
        if not (member.isfile() or member.isdir()):
            refuse(f"archive link or special file {member.name!r}")
    return archive.getmembers()


def main(argv):
    if len(argv) != 4:
        refuse("usage: fetch-pr-tool.py BOM TOOL DESTINATION")
    _, bom_path, tool, destination = argv
    entry = pin(bom_path, tool)
    destination = Path(destination)
    target = destination / tool
    link = destination / "bin" / LINK_NAMES.get(tool, tool)
    if target.exists() or link.is_symlink() or link.exists():
        refuse(f"{target} or {link} already exists")
    (destination / "bin").mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=destination, suffix=".download") as download:
        digest = hashlib.sha256()
        with urllib.request.urlopen(entry["url"], timeout=120) as response:
            while chunk := response.read(1 << 20):
                digest.update(chunk)
                download.write(chunk)
        download.flush()
        if digest.hexdigest() != entry["sha256"]:
            refuse(f"{tool} sha256 mismatch: got {digest.hexdigest()}")
        with tarfile.open(download.name) as archive:
            members = safe_members(archive)
            target.mkdir()
            options = {"filter": "data"} if hasattr(tarfile, "data_filter") else {}
            try:
                archive.extractall(target, members=members, **options)
            except BaseException:
                # Leave nothing half-unpacked for a retry to trip over.
                shutil.rmtree(target, ignore_errors=True)
                raise
    executable = target / entry["binary"]
    if not executable.is_file():
        refuse(f"{tool} archive has no {entry['binary']}")
    executable.chmod(0o755)
    link.symlink_to(executable.resolve())
    print(f"{tool} {entry['version']} -> {link}")


if __name__ == "__main__":
    main(sys.argv)
