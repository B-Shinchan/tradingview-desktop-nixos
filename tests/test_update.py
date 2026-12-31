#!/usr/bin/env python3
"""Offline unit tests for scripts/update.py and scripts/biweekly_gate.py."""

from __future__ import annotations

import datetime
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import biweekly_gate  # noqa: E402
import update  # noqa: E402

SAMPLE_RELEASE = """\
Origin: TradingView Desktop Archive
Label: Ubuntu/Debian
Architecture: amd64
Component: multiverse
Acquire-By-Hash: yes
Codename: jammy
Date: Tue, 29 Dec 2026 11:09:15 GMT
SHA256:
 79ca13c5530415fb4110e8bb3ac39765ae03f55ced5831d27ab84dfa9b4bd85d\t18880\tmultiverse/binary-amd64/Packages
 6c9989bba2d41e5de00b73937f83ef19a7efed7a219cff7db429fc40781a5b61\t3033\tmultiverse/binary-amd64/Packages.gz
"""

SAMPLE_PACKAGES = """\
Package: tradingview
Version: 3.10.0-1
Architecture: amd64
Filename: pool/multiverse/t/tradingview/jammy/tradingview-3.10.0-1_amd64.deb
Size: 130000000
SHA256: 1111111111111111111111111111111111111111111111111111111111111111

Package: tradingview
Version: 3.9.0-1
Architecture: amd64
Filename: pool/multiverse/t/tradingview/jammy/tradingview-3.9.0-1_amd64.deb
Size: 129000000
SHA256: 2222222222222222222222222222222222222222222222222222222222222222

Package: tradingview
Version: 4.0.0-1
Architecture: amd64
Filename: pool/multiverse/t/tradingview/jammy/tradingview-4.0.0-1_amd64.deb
Size: 139529352
SHA256: 2f4653b7bc79fd59994eff8fc344e1a8a0289d860ced207e1fc3d746a53f2c2f

Package: tradingview
Version: 4.0.0-2
Architecture: amd64
Filename: pool/multiverse/t/tradingview/jammy/tradingview-4.0.0-2_amd64.deb
Size: 139600000
SHA256: 3333333333333333333333333333333333333333333333333333333333333333

Package: tradingview
Version: 9.9.9-1
Architecture: arm64
Filename: pool/multiverse/t/tradingview/jammy/tradingview-9.9.9-1_arm64.deb
Size: 1000
SHA256: 4444444444444444444444444444444444444444444444444444444444444444
"""


class TestUpdateParsing(unittest.TestCase):
    def test_parse_inrelease_valid(self) -> None:
        info = update.parse_inrelease(SAMPLE_RELEASE)
        self.assertEqual(info.origin, "TradingView Desktop Archive")
        self.assertEqual(info.codename, "jammy")
        self.assertEqual(info.architecture, "amd64")
        self.assertEqual(info.component, "multiverse")
        self.assertEqual(info.release_date, "2026-12-29")
        self.assertEqual(
            info.packages_sha256,
            "79ca13c5530415fb4110e8bb3ac39765ae03f55ced5831d27ab84dfa9b4bd85d",
        )
        self.assertEqual(info.packages_size, 18880)

    def test_parse_inrelease_rejects_wrong_origin(self) -> None:
        bad = SAMPLE_RELEASE.replace("TradingView Desktop Archive", "Evil Archive")
        with self.assertRaises(update.IntegrityError):
            update.parse_inrelease(bad)

    def test_parse_inrelease_rejects_missing_packages(self) -> None:
        bad = SAMPLE_RELEASE.replace(
            "multiverse/binary-amd64/Packages", "multiverse/binary-amd64/Other"
        )
        with self.assertRaises(update.IntegrityError):
            update.parse_inrelease(bad)

    def test_parse_packages_and_select_latest(self) -> None:
        candidates = update.parse_packages(SAMPLE_PACKAGES)
        self.assertEqual(len(candidates), 4)
        latest = update.select_latest_candidate(candidates)
        self.assertEqual(latest.debian_version, "4.0.0-2")
        self.assertEqual(latest.upstream_version, "4.0.0")

    def test_parse_packages_rejects_traversal(self) -> None:
        bad = SAMPLE_PACKAGES.replace(
            "pool/multiverse/t/tradingview/jammy/tradingview-4.0.0-2_amd64.deb",
            "pool/multiverse/t/tradingview/jammy/../../evil_amd64.deb",
        )
        with self.assertRaises(update.IntegrityError):
            update.parse_packages(bad)

    def test_version_comparison_debian_semantics(self) -> None:
        self.assertEqual(update.compare_debian_versions("3.9.0-1", "3.10.0-1"), -1)
        self.assertEqual(update.compare_debian_versions("4.0.0-1", "4.0.0-2"), -1)
        self.assertEqual(update.compare_debian_versions("4.0.0-1", "4.0.0-1"), 0)
        self.assertEqual(update.compare_debian_versions("4.0.0~beta1-1", "4.0.0-1"), -1)
        self.assertEqual(update.compare_debian_versions("1:1.0.0-1", "9.0.0-1"), 1)

    def test_hash_conversion_round_trip(self) -> None:
        hex_digest = "2f4653b7bc79fd59994eff8fc344e1a8a0289d860ced207e1fc3d746a53f2c2f"
        expected_sri = "sha256-L0ZTt7x5/VmZTv+Pw0ThqKAonYYM7SB+H8PXRqU/LC8="
        self.assertEqual(update.hex_to_sri_sha256(hex_digest), expected_sri)
        self.assertEqual(update.sri_to_hex_sha256(expected_sri), hex_digest)

    def test_url_validation(self) -> None:
        good = (
            "https://tvd-packages.tradingview.com/ubuntu/stable/"
            "pool/multiverse/t/tradingview/jammy/tradingview-4.0.0-1_amd64.deb"
        )
        self.assertEqual(update._validate_url(good), good)
        for bad in (
            "http://tvd-packages.tradingview.com/ubuntu/stable/a.deb",
            "https://evil.example.com/ubuntu/stable/a.deb",
            "https://tvd-packages.tradingview.com/ubuntu/stable/../a.deb",
            "https://tvd-packages.tradingview.com/ubuntu/stable/a.deb?x=1",
            "https://user:pass@tvd-packages.tradingview.com/ubuntu/stable/a.deb",
        ):
            with self.assertRaises(update.IntegrityError):
                update._validate_url(bad)

    def test_metadata_formatting_and_atomic_write(self) -> None:
        release = update.VerifiedRelease(
            upstream_version="4.0.0",
            debian_version="4.0.0-1",
            release_date="2026-12-29",
            architecture="amd64",
            url="https://tvd-packages.tradingview.com/ubuntu/stable/pool/multiverse/t/tradingview/jammy/tradingview-4.0.0-1_amd64.deb",
            size=139529352,
            sha256_sri="sha256-L0ZTt7x5/VmZTv+Pw0ThqKAonYYM7SB+H8PXRqU/LC8=",
            sha256_hex="2f4653b7bc79fd59994eff8fc344e1a8a0289d860ced207e1fc3d746a53f2c2f",
            signing_key_fingerprint=update.EXPECTED_KEY_FINGERPRINT,
        )
        rendered = update.format_metadata_json(release)
        parsed = json.loads(rendered)
        self.assertEqual(parsed["debianVersion"], "4.0.0-1")
        with tempfile.TemporaryDirectory() as tmpdir:
            target = Path(tmpdir) / "version.json"
            update.atomic_write_text(target, rendered)
            self.assertEqual(target.read_text(encoding="utf-8"), rendered)

    def test_release_notes_rendering(self) -> None:
        release = update.VerifiedRelease(
            upstream_version="4.0.0",
            debian_version="4.0.0-1",
            release_date="2026-12-29",
            architecture="amd64",
            url="https://tvd-packages.tradingview.com/ubuntu/stable/pool/multiverse/t/tradingview/jammy/tradingview-4.0.0-1_amd64.deb",
            size=139529352,
            sha256_sri="sha256-L0ZTt7x5/VmZTv+Pw0ThqKAonYYM7SB+H8PXRqU/LC8=",
            sha256_hex="2f4653b7bc79fd59994eff8fc344e1a8a0289d860ced207e1fc3d746a53f2c2f",
            signing_key_fingerprint=update.EXPECTED_KEY_FINGERPRINT,
        )
        notes = update.render_release_notes(release, previous_version="3.5.1-1")
        self.assertIn("3.5.1-1", notes)
        self.assertIn("4.0.0-1", notes)
        self.assertIn(update.EXPECTED_KEY_FINGERPRINT, notes)

    def test_version_json_matches_expected_hash(self) -> None:
        data = update.load_current_metadata(ROOT / "version.json")
        self.assertEqual(
            update.hex_to_sri_sha256(data["sha256Hex"]),
            data["sha256"],
        )
        self.assertEqual(data["signingKeyFingerprint"], update.EXPECTED_KEY_FINGERPRINT)
        update._validate_url(data["url"])


@unittest.skipUnless(shutil.which("gpg"), "gpg not available")
class TestKeyringLifecycle(unittest.TestCase):
    def _gpg(self, home: Path, *args: str, input_bytes: bytes | None = None) -> bytes:
        proc = subprocess.run(
            ["gpg", "--homedir", str(home), "--batch", "--yes", "--no-options", *args],
            input=input_bytes,
            capture_output=True,
            check=True,
        )
        return proc.stdout

    def _gen_key(self, home: Path, uid: str, expire: str) -> str:
        self._gpg(
            home,
            "--passphrase",
            "",
            "--quick-generate-key",
            uid,
            "rsa2048",
            "sign,cert",
            expire,
        )
        out = self._gpg(home, "--list-keys", "--with-colons").decode("utf-8")
        for line in out.splitlines():
            if line.startswith("fpr:"):
                return line.split(":")[9].upper()
        raise AssertionError("No fingerprint returned by gpg")

    def test_inspect_real_pinned_keyring(self) -> None:
        kr = (ROOT / "assets/tradingview-desktop-archive-keyring.gpg").read_bytes()
        info = update.inspect_keyring_bytes(kr, expected_fpr=update.EXPECTED_KEY_FINGERPRINT)
        self.assertEqual(info.primary_fingerprint, update.EXPECTED_KEY_FINGERPRINT)
        self.assertEqual(info.pub_count, 1)
        self.assertEqual(info.sub_count, 0)
        self.assertFalse(info.is_revoked)
        self.assertTrue(info.has_good_self_sig)
        self.assertFalse(info.has_bad_sig)
        self.assertIsNotNone(info.keygrip)
        self.assertIsNotNone(info.primary_pubkey_packet)
        self.assertEqual(info.expires_date, "2027-04-05")

    def test_same_key_extension_is_accepted(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = Path(tmpdir)
            home.chmod(0o700)
            fpr = self._gen_key(home, "Test Key <test@example.com>", "30d")
            pinned_bytes = self._gpg(home, "--export", fpr)
            pinned = update.inspect_keyring_bytes(pinned_bytes, expected_fpr=fpr)

            self._gpg(home, "--passphrase", "", "--quick-set-expire", fpr, "365d")
            extended_bytes = self._gpg(home, "--export", fpr)
            extended = update.inspect_keyring_bytes(extended_bytes, expected_fpr=fpr)

            now_ts = int(datetime.datetime.now(datetime.timezone.utc).timestamp())
            action, _ = update.evaluate_keyring_refresh(
                pinned, extended, expected_fpr=fpr, now_ts=now_ts
            )
            self.assertEqual(action, "renew")

            # Identical key without extension is unchanged
            action_same, _ = update.evaluate_keyring_refresh(
                pinned, pinned, expected_fpr=fpr, now_ts=now_ts
            )
            self.assertEqual(action_same, "unchanged")

    def test_different_key_is_rejected_as_rotated(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home1 = Path(tmpdir) / "h1"
            home2 = Path(tmpdir) / "h2"
            home1.mkdir()
            home2.mkdir()
            home1.chmod(0o700)
            home2.chmod(0o700)

            fpr1 = self._gen_key(home1, "Key 1 <k1@example.com>", "90d")
            fpr2 = self._gen_key(home2, "Key 2 <k2@example.com>", "365d")
            pinned = update.inspect_keyring_bytes(
                self._gpg(home1, "--export", fpr1), expected_fpr=fpr1
            )
            other = update.inspect_keyring_bytes(
                self._gpg(home2, "--export", fpr2), expected_fpr=fpr1
            )
            now_ts = int(datetime.datetime.now(datetime.timezone.utc).timestamp())
            action, _ = update.evaluate_keyring_refresh(
                pinned, other, expected_fpr=fpr1, now_ts=now_ts
            )
            self.assertEqual(action, "rotated")

    def test_revoked_key_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = Path(tmpdir)
            home.chmod(0o700)
            fpr = self._gen_key(home, "Revoke Me <r@example.com>", "90d")
            pinned = update.inspect_keyring_bytes(
                self._gpg(home, "--export", fpr), expected_fpr=fpr
            )
            rev_file = home / "openpgp-revocs.d" / f"{fpr}.rev"
            rev_text = rev_file.read_text(encoding="utf-8").replace(
                ":-----BEGIN PGP", "-----BEGIN PGP", 1
            )
            self._gpg(home, "--import", input_bytes=rev_text.encode("utf-8"))
            revoked = update.inspect_keyring_bytes(
                self._gpg(home, "--export", fpr), expected_fpr=fpr
            )
            self.assertTrue(revoked.has_verified_revocation)
            now_ts = int(datetime.datetime.now(datetime.timezone.utc).timestamp())
            action, _ = update.evaluate_keyring_refresh(
                pinned, revoked, expected_fpr=fpr, now_ts=now_ts
            )
            self.assertEqual(action, "revoked")

    def test_extra_subkey_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = Path(tmpdir)
            home.chmod(0o700)
            fpr = self._gen_key(home, "Subkey Test <s@example.com>", "90d")
            pinned = update.inspect_keyring_bytes(
                self._gpg(home, "--export", fpr), expected_fpr=fpr
            )
            self._gpg(home, "--passphrase", "", "--quick-add-key", fpr, "rsa2048", "sign", "365d")
            with_sub = update.inspect_keyring_bytes(
                self._gpg(home, "--export", fpr), expected_fpr=fpr
            )
            now_ts = int(datetime.datetime.now(datetime.timezone.utc).timestamp())
            action, _ = update.evaluate_keyring_refresh(
                pinned, with_sub, expected_fpr=fpr, now_ts=now_ts
            )
            self.assertEqual(action, "rotated")

    def test_extract_primary_pubkey_packet_rejects_garbage(self) -> None:
        self.assertIsNone(update.extract_primary_pubkey_packet(b"not a gpg keyring"))
        self.assertIsNone(update.extract_primary_pubkey_packet(b""))

    def test_no_expiry_extension_is_rejected_for_manual_review(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = Path(tmpdir)
            home.chmod(0o700)
            fpr = self._gen_key(home, "No Expire <n@example.com>", "30d")
            pinned = update.inspect_keyring_bytes(
                self._gpg(home, "--export", fpr), expected_fpr=fpr
            )
            self._gpg(home, "--passphrase", "", "--quick-set-expire", fpr, "0")
            never = update.inspect_keyring_bytes(self._gpg(home, "--export", fpr), expected_fpr=fpr)
            now_ts = int(datetime.datetime.now(datetime.timezone.utc).timestamp())
            action, _ = update.evaluate_keyring_refresh(
                pinned, never, expected_fpr=fpr, now_ts=now_ts
            )
            self.assertEqual(action, "invalid")


class TestBiweeklyGate(unittest.TestCase):
    def _dt(self, year: int, month: int, day: int) -> datetime.datetime:
        return datetime.datetime(year, month, day, 4, 41, tzinfo=datetime.timezone.utc)

    def test_anchor_day_runs(self) -> None:
        run, _ = biweekly_gate.evaluate_schedule(
            event_name="schedule",
            force_run=False,
            anchor_date_str="2027-01-04",
            now_utc=self._dt(2027, 1, 4),
        )
        self.assertTrue(run)

    def test_off_week_skips(self) -> None:
        run, _ = biweekly_gate.evaluate_schedule(
            event_name="schedule",
            force_run=False,
            anchor_date_str="2027-01-04",
            now_utc=self._dt(2027, 1, 11),
        )
        self.assertFalse(run)

    def test_plus_14_days_runs(self) -> None:
        run, _ = biweekly_gate.evaluate_schedule(
            event_name="schedule",
            force_run=False,
            anchor_date_str="2027-01-04",
            now_utc=self._dt(2027, 1, 18),
        )
        self.assertTrue(run)

    def test_pre_anchor_skips(self) -> None:
        run, _ = biweekly_gate.evaluate_schedule(
            event_name="schedule",
            force_run=False,
            anchor_date_str="2027-01-04",
            now_utc=self._dt(2026, 12, 28),
        )
        self.assertFalse(run)

    def test_manual_dispatch_force_run_overrides(self) -> None:
        run, _ = biweekly_gate.evaluate_schedule(
            event_name="workflow_dispatch",
            force_run=True,
            anchor_date_str="2027-01-04",
            now_utc=self._dt(2027, 1, 11),
        )
        self.assertTrue(run)

    def test_manual_dispatch_respects_parity_when_not_forced(self) -> None:
        run, _ = biweekly_gate.evaluate_schedule(
            event_name="workflow_dispatch",
            force_run=False,
            anchor_date_str="2027-01-04",
            now_utc=self._dt(2027, 1, 11),
        )
        self.assertFalse(run)


if __name__ == "__main__":
    unittest.main()
