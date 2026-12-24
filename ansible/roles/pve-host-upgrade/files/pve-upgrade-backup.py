#!/usr/bin/env python3
"""Create a restricted, secret-screened PVE upgrade backup archive."""

import argparse
import io
import json
import os
import re
import subprocess
import sys
import tarfile
from pathlib import Path


SECRET_MARKER = re.compile(
    rb"(?im)^\s*(?:password|passwd|secret|token|private[\s_-]*key|api[\s_-]*key|(?:wpa[\s_-]?)?psk|passphrase)\s*(?::|=|\s)\s*\S+"
    rb"|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    rb"|://[^/\s:@]+:[^/\s@]+@"
)


class BackupError(Exception):
    """Raised when a safe and complete configuration snapshot cannot be made."""


def _regular_files(source_root, relative_directory, pattern="*"):
    directory = source_root / relative_directory
    if not directory.is_dir() or directory.is_symlink():
        return []
    return [
        path
        for path in sorted(directory.glob(pattern))
        if path.is_file() and not path.is_symlink()
    ]


def _selected_paths(source_root):
    relative_files = [
        "etc/pve/corosync.conf",
        "etc/pve/datacenter.cfg",
        "etc/pve/ha/groups.cfg",
        "etc/pve/ha/resources.cfg",
        "etc/pve/ha/rules.cfg",
        "etc/network/interfaces",
        "etc/default/grub",
        "etc/kernel/cmdline",
        "etc/kernel/proxmox-boot-uuids",
        "boot/grub/grub.cfg",
        "etc/hostname",
        "etc/hosts",
    ]
    selected = [
        source_root / relative
        for relative in relative_files
        if (source_root / relative).is_file() and not (source_root / relative).is_symlink()
    ]
    selected.extend(_regular_files(source_root, "etc/network/interfaces.d"))
    selected.extend(_regular_files(source_root, "etc/systemd/network"))
    return sorted(set(selected))


def _read_screened(path, source_root):
    try:
        content = path.read_bytes()
    except OSError as error:
        raise BackupError(f"Unable to read allowlisted configuration {path.relative_to(source_root)}") from error
    scan_content = content
    if path.relative_to(source_root).as_posix() == "etc/pve/corosync.conf":
        scan_content = re.sub(
            rb"(?im)^\s*token\s*:\s*[0-9]+\s*(?:#.*)?$",
            b"",
            scan_content,
        )
    if SECRET_MARKER.search(scan_content):
        raise BackupError(f"Sensitive-looking configuration was excluded: {path.relative_to(source_root)}")
    return content


def create_backup(source_root, destination_dir, node, timestamp, installed_packages_text):
    """Create a non-overwriting archive from explicitly allowlisted config files."""
    source_root = Path(source_root)
    destination_dir = Path(destination_dir)
    if not source_root.is_dir():
        raise BackupError("Source root is unavailable")
    if not re.fullmatch(r"[A-Za-z0-9_-]+", str(node)):
        raise BackupError("Node name is invalid")
    if not re.fullmatch(r"[0-9]+", str(timestamp)):
        raise BackupError("Timestamp must contain digits only")
    if not str(installed_packages_text or "").strip():
        raise BackupError("Installed package list is empty")

    selected = _selected_paths(source_root)
    relative_names = [path.relative_to(source_root).as_posix() for path in selected]
    if not any(name.startswith("etc/pve/") for name in relative_names):
        raise BackupError("No allowlisted /etc/pve configuration was found")
    if "etc/network/interfaces" not in relative_names:
        raise BackupError("/etc/network/interfaces is missing from the backup source")
    boot_paths = {
        "etc/default/grub",
        "etc/kernel/cmdline",
        "etc/kernel/proxmox-boot-uuids",
        "boot/grub/grub.cfg",
    }
    if not boot_paths.intersection(relative_names):
        raise BackupError("No allowlisted boot configuration was found")

    screened = [(path.relative_to(source_root).as_posix(), _read_screened(path, source_root))
                for path in selected]
    package_list = str(installed_packages_text).encode("utf-8")
    manifest = {
        "node": str(node),
        "timestamp": str(timestamp),
        "files": [name for name, _ in screened],
        "systemd_network_config_count": sum(
            name.startswith("etc/systemd/network/")
            for name, _ in screened
        ),
        "secret_bearing_locations_excluded": [
            "/etc/pve/priv", "/etc/pve/storage.cfg", "/etc/pve/user.cfg",
            "/etc/pve/nodes/* guest configuration",
            "secret-marked configuration content (backup refused; never archived)",
        ],
    }
    manifest_bytes = (json.dumps(manifest, sort_keys=True, indent=2) + "\n").encode("utf-8")

    try:
        destination_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        if destination_dir.is_symlink() or not destination_dir.is_dir():
            raise BackupError("Backup destination must be a real directory")
        archive_path = destination_dir / f"pve-upgrade-{node}-{timestamp}.tar.gz"
        descriptor = os.open(
            archive_path,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL,
            0o600,
        )
    except FileExistsError as error:
        raise BackupError("Backup archive already exists; choose a fresh timestamp") from error
    except OSError as error:
        raise BackupError("Unable to create the backup destination") from error

    try:
        with os.fdopen(descriptor, "wb") as archive_file:
            with tarfile.open(fileobj=archive_file, mode="w:gz") as archive:
                for name, content in screened:
                    info = tarfile.TarInfo(name)
                    info.size = len(content)
                    info.mode = 0o600
                    archive.addfile(info, io.BytesIO(content))
                for name, content in (
                    ("var/lib/dpkg/status-packages.txt", package_list),
                    ("pve-upgrade-backup-manifest.json", manifest_bytes),
                ):
                    info = tarfile.TarInfo(name)
                    info.size = len(content)
                    info.mode = 0o600
                    archive.addfile(info, io.BytesIO(content))
        with tarfile.open(archive_path, mode="r:gz") as archive:
            members = archive.getmembers()
            if not members or not any(member.size for member in members):
                raise BackupError("Created backup archive is empty")
    except Exception:
        try:
            archive_path.unlink()
        except OSError:
            pass
        raise
    return str(archive_path)


def _installed_packages():
    try:
        result = subprocess.run(
            ["/usr/bin/dpkg-query", "-W", "-f=${binary:Package}\\t${Version}\\n"],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
    except (OSError, subprocess.CalledProcessError) as error:
        raise BackupError("Unable to read the installed package list") from error
    return result.stdout


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--destination", required=True)
    parser.add_argument("--node", required=True)
    parser.add_argument("--timestamp", required=True)
    parser.add_argument("--source-root", default="/")
    arguments = parser.parse_args()
    try:
        archive_path = create_backup(
            source_root=arguments.source_root,
            destination_dir=arguments.destination,
            node=arguments.node,
            timestamp=arguments.timestamp,
            installed_packages_text=_installed_packages(),
        )
    except BackupError as error:
        print(f"Backup failed: {error}", file=sys.stderr)
        return 1
    print(json.dumps({"archive": archive_path, "bytes": os.path.getsize(archive_path)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
