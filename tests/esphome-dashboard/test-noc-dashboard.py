#!/usr/bin/env python3
"""Offline contract, secret-hygiene, direct-polling, and LVGL handle tests for the ESP32 NOC dashboard."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
import subprocess
import unittest
import yaml


ROOT = Path(__file__).resolve().parents[2]
ESPHOME_DIR = ROOT / "hardware/esphome"
MAIN_YAML = ESPHOME_DIR / "homelab-noc-lcd4.yaml"
SECRETS_EXAMPLE = ESPHOME_DIR / "secrets.yaml.example"
BOARD_V4 = ESPHOME_DIR / "boards/waveshare-lcd4-v4.yaml"
BOARD_V3 = ESPHOME_DIR / "boards/waveshare-lcd4-v3.yaml"
GITIGNORE = ROOT / ".gitignore"

LVGL_WIDGET_KEYS = {"arc", "bar", "label", "obj"}


@dataclass(frozen=True)
class SecretRef:
    name: str


@dataclass(frozen=True)
class IncludeRef:
    path: str


class ESPHomeYamlLoader(yaml.SafeLoader):
    """YAML loader recognizing ESPHome !secret and !include tags without resolving secrets."""


def _construct_secret(loader: yaml.SafeLoader, node: yaml.ScalarNode) -> SecretRef:
    return SecretRef(loader.construct_scalar(node))


def _construct_include(loader: yaml.SafeLoader, node: yaml.ScalarNode) -> IncludeRef:
    return IncludeRef(loader.construct_scalar(node))


ESPHomeYamlLoader.add_constructor("!secret", _construct_secret)
ESPHomeYamlLoader.add_constructor("!include", _construct_include)


def load_esphome_yaml(path: Path) -> dict:
    data = yaml.load(path.read_text(encoding="utf-8"), Loader=ESPHomeYamlLoader)
    assert isinstance(data, dict), f"Expected mapping in {path}"
    return data


def collect_secret_refs(node: object) -> set[str]:
    found: set[str] = set()
    if isinstance(node, SecretRef):
        found.add(node.name)
    elif isinstance(node, dict):
        for value in node.values():
            found.update(collect_secret_refs(value))
    elif isinstance(node, list):
        for item in node:
            found.update(collect_secret_refs(item))
    return found


def collect_lambdas(node: object) -> list[str]:
    snippets: list[str] = []
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "lambda" and isinstance(value, str):
                snippets.append(value)
            else:
                snippets.extend(collect_lambdas(value))
    elif isinstance(node, list):
        for item in node:
            snippets.extend(collect_lambdas(item))
    return snippets


def collect_http_gets(node: object) -> list[dict]:
    found: list[dict] = []
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "http_request.get" and isinstance(value, dict):
                found.append(value)
            else:
                found.extend(collect_http_gets(value))
    elif isinstance(node, list):
        for item in node:
            found.extend(collect_http_gets(item))
    return found


def collect_lvgl_widgets(widgets: list[dict], out: dict[str, str], duplicates: list[str]) -> None:
    for entry in widgets:
        if not isinstance(entry, dict) or len(entry) != 1:
            continue
        widget_type, config = next(iter(entry.items()))
        if widget_type in LVGL_WIDGET_KEYS and isinstance(config, dict):
            widget_id = config.get("id")
            if isinstance(widget_id, str):
                if widget_id in out:
                    duplicates.append(widget_id)
                out[widget_id] = widget_type
            nested = config.get("widgets")
            if isinstance(nested, list):
                collect_lvgl_widgets(nested, out, duplicates)


class NocDashboardContractTest(unittest.TestCase):
    def setUp(self) -> None:
        self.main_cfg = load_esphome_yaml(MAIN_YAML)
        self.secrets_example = load_esphome_yaml(SECRETS_EXAMPLE)
        self.board_v4 = load_esphome_yaml(BOARD_V4)
        self.board_v3 = load_esphome_yaml(BOARD_V3)

    def test_gitignore_and_zero_backend_layout(self) -> None:
        lines = {
            line.strip()
            for line in GITIGNORE.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.strip().startswith("#")
        }
        self.assertIn("hardware/esphome/secrets.yaml", lines)
        self.assertIn("hardware/esphome/.esphome/", lines)
        self.assertIn("hardware/esphome/*.bin", lines)
        self.assertFalse((ESPHOME_DIR / "n8n").exists(), "Zero-backend direct mode must not ship n8n workflows")

        render_script = ESPHOME_DIR / "render-secrets.sh"
        self.assertTrue(render_script.is_file())
        proc = subprocess.run(["bash", "-n", str(render_script)], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_secret_references_and_no_plaintext_credentials(self) -> None:
        # Every sensitive field in homelab-noc-lcd4.yaml must be an explicit SecretRef.
        self.assertEqual(self.main_cfg["api"]["encryption"]["key"], SecretRef("api_encryption_key"))
        self.assertEqual(self.main_cfg["ota"][0]["password"], SecretRef("ota_password"))
        self.assertEqual(self.main_cfg["wifi"]["ssid"], SecretRef("wifi_ssid"))
        self.assertEqual(self.main_cfg["wifi"]["password"], SecretRef("wifi_password"))
        self.assertEqual(self.main_cfg["wifi"]["ap"]["password"], SecretRef("ap_fallback_password"))

        http_gets = collect_http_gets(self.main_cfg)
        self.assertEqual(len(http_gets), 5)
        self.assertEqual(http_gets[0]["request_headers"]["Authorization"], SecretRef("pve_cluster_token"))
        self.assertEqual(http_gets[1]["request_headers"]["Authorization"], SecretRef("pve_cluster_token"))
        self.assertEqual(http_gets[2]["request_headers"]["Authorization"], SecretRef("pve2_token"))
        self.assertEqual(http_gets[3]["request_headers"]["Authorization"], SecretRef("pve2_token"))
        self.assertEqual(http_gets[4]["url"], SecretRef("oci_probe_url"))

        referenced = collect_secret_refs(self.main_cfg)
        referenced.update(collect_secret_refs(self.board_v4))
        referenced.update(collect_secret_refs(self.board_v3))
        defined = set(self.secrets_example.keys())
        self.assertEqual(
            referenced,
            defined,
            f"Mismatch between referenced secrets ({sorted(referenced)}) and secrets.yaml.example ({sorted(defined)})",
        )

        for key, value in self.secrets_example.items():
            self.assertIsInstance(value, str, f"Secret example {key} must be a string")
            if key == "oci_probe_url":
                self.assertEqual(value, "http://159.13.46.201:80")
            elif key in ("pve_cluster_token", "pve2_token"):
                self.assertIn("<REPLACE_", value)
                self.assertTrue(value.startswith("PVEAPIToken="))
            else:
                self.assertTrue(
                    value.startswith("<REPLACE_") and value.endswith(">"),
                    f"Secret example {key} must remain an obvious placeholder",
                )

        # Scan all tracked files under esphome/ for accidental real UUID PVE tokens.
        pve_token_pattern = re.compile(
            r"PVEAPIToken\s*=\s*[^<\s]+![^<\s]+=[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-"
        )
        for file_path in ESPHOME_DIR.rglob("*"):
            if not file_path.is_file():
                continue
            rel = file_path.relative_to(ESPHOME_DIR)
            if rel.parts[0] == ".esphome" or rel.name == "secrets.yaml" or rel.suffix == ".bin":
                continue
            content = file_path.read_text(encoding="utf-8")
            self.assertIsNone(
                pve_token_pattern.search(content),
                f"Found real-looking PVE API token in {file_path}",
            )

    def test_board_packages_isolate_v4_and_v3_with_one_line_switch(self) -> None:
        pkg = self.main_cfg["packages"]["board"]
        self.assertEqual(pkg, IncludeRef("boards/waveshare-lcd4-v4.yaml"))

        for label, board in (("v4", self.board_v4), ("v3", self.board_v3)):
            self.assertEqual(board["esp32"]["flash_size"], "16MB", label)
            self.assertEqual(board["esp32"]["framework"]["type"], "esp-idf", label)
            self.assertEqual(board["psram"], {"mode": "octal", "speed": "80MHz"}, label)

            display = board["display"][0]
            self.assertEqual(display["platform"], "mipi_rgb", label)
            self.assertEqual(display["model"], "WAVESHARE-4-480x480", label)
            self.assertEqual(display["id"], "lcd_display", label)
            self.assertEqual(display["spi_id"], "lcd_spi", label)
            self.assertFalse(display["auto_clear_enabled"], label)
            self.assertFalse(display["pclk_inverted"], label)
            self.assertEqual(display["update_interval"], "never", label)

            touch = board["touchscreen"][0]
            self.assertEqual(touch["platform"], "gt911", label)
            self.assertEqual(touch["id"], "touch_panel", label)
            self.assertEqual(board["light"][0]["id"], "display_backlight", label)

        self.assertEqual(self.board_v4["waveshare_io_ch32v003"][0]["address"], 0x24)
        self.assertEqual(
            self.board_v4["touchscreen"][0]["interrupt_pin"],
            {"waveshare_io_ch32v003": "io_expander", "number": 2},
        )
        self.assertNotIn("pca9554", self.board_v4)
        v4_switches = {item["id"]: item for item in self.board_v4["switch"]}
        self.assertIn("board_power_latch", v4_switches)
        self.assertEqual(v4_switches["board_power_latch"]["restore_mode"], "ALWAYS_ON")
        self.assertEqual(v4_switches["board_power_latch"]["pin"]["number"], 5)
        v4_sensor = self.board_v4["sensor"][0]
        self.assertEqual(v4_sensor["platform"], "waveshare_io_ch32v003")
        self.assertEqual(v4_sensor["id"], "battery_voltage")
        self.assertEqual(v4_sensor["reference_voltage"], "9.9V")
        v4_output = self.board_v4["output"][0]
        self.assertEqual(v4_output["platform"], "waveshare_io_ch32v003")
        self.assertEqual(v4_output["waveshare_io_ch32v003_id"], "io_expander")
        self.assertTrue(v4_output["inverted"])
        self.assertTrue(v4_output["zero_means_zero"])

        self.assertEqual(self.board_v3["pca9554"][0]["address"], 0x20)
        self.assertNotIn("waveshare_io_ch32v003", self.board_v3)
        self.assertEqual(self.board_v3["sensor"][0]["id"], "battery_voltage")

    def test_direct_http_polling_configuration_and_buffers(self) -> None:
        http_cfg = self.main_cfg["http_request"]
        self.assertEqual(http_cfg["timeout"], "3s")
        self.assertFalse(http_cfg["verify_ssl"])
        self.assertFalse(http_cfg["follow_redirects"])
        self.assertEqual(self.main_cfg["interval"][0]["interval"], "15s")

        http_gets = collect_http_gets(self.main_cfg)
        self.assertEqual(http_gets[0]["url"], "https://192.168.1.50:8006/api2/json/nodes/pve0/status")
        self.assertEqual(http_gets[1]["url"], "https://192.168.1.51:8006/api2/json/nodes/pve1/status")
        self.assertEqual(http_gets[2]["url"], "https://192.168.1.52:8006/api2/json/nodes/pve2/status")
        self.assertEqual(http_gets[3]["url"], "https://192.168.1.52:8006/api2/json/nodes/pve2/qemu")
        self.assertEqual(http_gets[4]["url"], SecretRef("oci_probe_url"))

        # PVE responses exceed ESPHome's 1KB default buffer; explicit sizes prevent silent truncation.
        for idx in (0, 1, 2):
            self.assertGreaterEqual(int(http_gets[idx]["max_response_buffer_size"]), 4096)
            self.assertTrue(http_gets[idx]["capture_response"])
        self.assertGreaterEqual(int(http_gets[3]["max_response_buffer_size"]), 16384)
        self.assertTrue(http_gets[3]["capture_response"])
        self.assertFalse(http_gets[4]["capture_response"])

    def test_lvgl_handles_geometry_and_cpp_lambda_contract(self) -> None:
        pages = self.main_cfg["lvgl"]["pages"]
        self.assertEqual(len(pages), 1)
        top_widgets = pages[0]["widgets"]

        for item in top_widgets:
            obj_cfg = item["obj"]
            x = int(obj_cfg["x"])
            y = int(obj_cfg["y"])
            w = int(obj_cfg["width"])
            h = int(obj_cfg["height"])
            self.assertGreaterEqual(x, 0)
            self.assertGreaterEqual(y, 0)
            self.assertLessEqual(x + w, 480, f"Card {obj_cfg['id']} exceeds 480px width")
            self.assertLessEqual(y + h, 480, f"Card {obj_cfg['id']} exceeds 480px height")

        lvgl_ids: dict[str, str] = {}
        duplicates: list[str] = []
        collect_lvgl_widgets(top_widgets, lvgl_ids, duplicates)
        self.assertEqual(duplicates, [], f"Duplicate LVGL widget IDs: {duplicates}")

        global_ids = {item["id"] for item in self.main_cfg["globals"]}
        script_ids = {item["id"] for item in self.main_cfg["script"]}
        switch_ids = {item["id"] for item in self.main_cfg.get("switch", [])}
        board_ids = {
            item["id"]
            for section in ("sensor", "light", "switch")
            for item in self.board_v4.get(section, [])
            if isinstance(item, dict) and "id" in item
        }
        known_ids = set(lvgl_ids.keys()) | global_ids | script_ids | switch_ids | board_ids
        self.assertIn("battery_pill", lvgl_ids)
        self.assertIn("battery_label", lvgl_ids)
        self.assertEqual(self.main_cfg["lvgl"]["on_idle"]["timeout"], "120s")

        lambdas = "\n".join(collect_lambdas(self.main_cfg))
        referenced_ids = set(re.findall(r"\bid\(\s*([A-Za-z_][A-Za-z0-9_]*)\s*\)", lambdas))
        self.assertTrue(referenced_ids)

        missing_ids = referenced_ids - known_ids
        self.assertEqual(
            missing_ids,
            set(),
            f"C++ lambda references undeclared IDs: {sorted(missing_ids)}",
        )

        for widget_id in referenced_ids & set(lvgl_ids.keys()):
            widget_type = lvgl_ids[widget_id]
            if widget_id.endswith("_arc"):
                self.assertEqual(widget_type, "arc")
            elif widget_id.endswith("_bar"):
                self.assertEqual(widget_type, "bar")
            elif widget_id.endswith("_label") or widget_id == "status_text":
                self.assertEqual(widget_type, "label")
            else:
                self.assertEqual(widget_type, "obj")

        for token in (
            '"oci-hub-"',
            "vmid == 500",
            "millis()",
            ">= 85",
            '"ALL OK"',
            '"ALERT"',
            '"STALE"',
            '"TIMEOUT"',
            '"LOST"',
            '"PUBLIC UP"',
            "0x38BDF8",
            "0x6366F1",
            "0x34D399",
            "0x6EE7B7",
            "0xEF4444",
            "0xF59E0B",
        ):
            self.assertIn(token, lambdas)


if __name__ == "__main__":
    unittest.main()
