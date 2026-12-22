#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
# Copyright (c) 2026, OPPO Pad Mini (OPD2515) Native macOS Port contributors. All rights reserved.
"""Host-only tests for versioned firmware pins; all inputs are synthetic bytes."""
from __future__ import annotations

import contextlib
import hashlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import collect_logs
import firmware_pins
import ota_local_build


def pin_row(name: str, data: bytes) -> str:
    return f"{hashlib.sha256(data).hexdigest()} {len(data)} {name}\n"


class FirmwarePinsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.configs = self.root / "board/opd2515/configs"
        self.configs.mkdir(parents=True)
        self.gpu_dir = self.root / "inputs/gpu-firmware"
        self.gpu_dir.mkdir(parents=True)
        self.wifi_dir = self.root / "inputs/wifi-bdf"
        self.wifi_dir.mkdir(parents=True)
        self.zap = self.gpu_dir / "gen80900_zap.mbn"
        self.old = b"fixture-zap-a"
        self.new = b"fixture-zap-b-longer"
        self.gpu_pins = self.configs / "gpu-firmware.pins"
        self.gpu_pins.write_text(
            pin_row(self.zap.name, self.old) + pin_row(self.zap.name, self.new),
            encoding="utf-8", newline="\n",
        )
        bdf = self.wifi_dir / "bdwlan.elf"
        bdf.write_bytes(b"fixture-bdf")
        (self.configs / "wifi-bdf.pins").write_text(pin_row(bdf.name, bdf.read_bytes()),
                                                    encoding="utf-8", newline="\n")

    def test_ota_builder_accepts_either_approved_fingerprint(self) -> None:
        for data in (self.old, self.new):
            with self.subTest(data=data):
                self.zap.write_bytes(data)
                ready, missing = ota_local_build.verify_workspace_firmware(self.root, self.configs)
                self.assertTrue(ready, missing)
        self.zap.write_bytes(b"unknown-blob!")
        ready, missing = ota_local_build.verify_workspace_firmware(self.root, self.configs)
        self.assertFalse(ready)
        self.assertTrue(any(self.zap.name in item for item in missing))

    def test_cli_checks_each_exact_digest_size_pair(self) -> None:
        for data in (self.old, self.new):
            with self.subTest(data=data), contextlib.redirect_stdout(io.StringIO()):
                self.zap.write_bytes(data)
                self.assertEqual(firmware_pins.main([str(self.gpu_pins), str(self.gpu_dir)]), 0)
        self.zap.write_bytes(self.old)
        variants = firmware_pins.read_pins(self.gpu_pins)[self.zap.name]
        self.assertFalse(firmware_pins.matches_pin(variants, hashlib.sha256(self.old).hexdigest(), len(self.new)))
        self.zap.write_bytes(b"unexpected")
        with contextlib.redirect_stderr(io.StringIO()) as stderr:
            self.assertEqual(firmware_pins.main([str(self.gpu_pins), str(self.gpu_dir)]), 1)
        self.assertIn(hashlib.sha256(b"unexpected").hexdigest(), stderr.getvalue())
        self.assertIn(hashlib.sha256(self.old).hexdigest(), stderr.getvalue())
        self.assertIn(hashlib.sha256(self.new).hexdigest(), stderr.getvalue())

    def test_rejects_invalid_build_manifest(self) -> None:
        for row in ("not-a-hash 8 example.mbn", "a" * 64 + " example.mbn",
                    "a" * 64 + " 8 ../example.mbn"):
            with self.subTest(row=row):
                self.gpu_pins.write_text(row, encoding="utf-8")
                with self.assertRaises(ValueError):
                    firmware_pins.read_pins(self.gpu_pins)
                ready, _ = ota_local_build.verify_workspace_firmware(self.root, self.configs)
                self.assertFalse(ready)

    def test_repository_keeps_both_zap_fingerprints_from_issue_40(self) -> None:
        pins = firmware_pins.read_pins(ROOT / "board/opd2515/configs/gpu-firmware.pins")
        self.assertEqual(set(pins), {"gen80900_gmu.bin", "gen80900_sqe.fw", "gen80900_zap.mbn"})
        self.assertIn(("2d2219509c766ce6d0a060fa3103005032351d61eba7de9adfd949233f112f0b", 12088),
                      pins[self.zap.name])
        self.assertIn(("faf5692a085d6e41a93d86273b14fbc7146af45b1d8a0299e3115edb8c05ed95", 12088),
                      pins[self.zap.name])

    def test_diagnostics_use_real_pin_column_order_and_input_directories(self) -> None:
        self.zap.write_bytes(self.old)
        stage = self.root / "stage"
        stage.mkdir()
        with (patch.object(collect_logs.shutil, "which", return_value=None),
              patch.object(collect_logs, "run_cmd", return_value=(0, "", ""))):
            info = collect_logs.collect_build_env(stage, repo_dir=self.root)
            self.assertNotIn("pins_missing", info)
            self.assertNotIn("pins_mismatch", info)
            self.assertIn("OK       gen80900_zap.mbn", (stage / "build-env.txt").read_text(encoding="utf-8"))
            self.zap.write_bytes(b"different")
            info = collect_logs.collect_build_env(stage, repo_dir=self.root)
            self.assertEqual(info.get("pins_mismatch"), self.zap.name)
            self.assertNotIn("pins_missing", info)
            self.assertIn(hashlib.sha256(b"different").hexdigest(), (stage / "build-env.txt").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
