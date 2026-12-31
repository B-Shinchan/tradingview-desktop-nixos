#!/usr/bin/env python3
"""Verify TradingView's GPG-signed APT repository and update version.json."""

from __future__ import annotations

import argparse
import base64
import dataclasses
import difflib
import email.utils
import hashlib
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

EXIT_NO_UPDATE = 0
EXIT_USAGE_ERROR = 1
EXIT_NETWORK_ERROR = 2
EXIT_INTEGRITY_ERROR = 3
EXIT_UPDATED = 10

REPO_HOST = "tvd-packages.tradingview.com"
REPO_BASE_URL = f"https://{REPO_HOST}/ubuntu/stable"
INRELEASE_URL = f"{REPO_BASE_URL}/dists/jammy/InRelease"
PACKAGES_REL_PATH = "multiverse/binary-amd64/Packages"
PACKAGES_BY_HASH_PREFIX = f"{REPO_BASE_URL}/dists/jammy/multiverse/binary-amd64/by-hash/SHA256"

EXPECTED_ORIGIN = "TradingView Desktop Archive"
EXPECTED_CODENAME = "jammy"
EXPECTED_ARCH = "amd64"
EXPECTED_COMPONENT = "multiverse"
EXPECTED_PACKAGE = "tradingview"
EXPECTED_KEY_FINGERPRINT = "BB7B63DFD37F1D386191797AC5DE37BA63861F9F"

MAX_INRELEASE_BYTES = 1 * 1024 * 1024
MAX_PACKAGES_BYTES = 5 * 1024 * 1024
MAX_DEB_BYTES = 512 * 1024 * 1024
HTTP_TIMEOUT_SECONDS = 60

HEX_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
FILENAME_RE = re.compile(
    r"^pool/multiverse/t/tradingview/jammy/tradingview-[0-9A-Za-z.+~:-]+_amd64\.deb$"
)
DEBIAN_VERSION_RE = re.compile(r"^(?:(\d+):)?([0-9][0-9A-Za-z.+~-]*)$")
VERSION_CHUNK_RE = re.compile(r"(\d+|\D+)")


class UpdaterError(Exception):
    exit_code = EXIT_USAGE_ERROR


class NetworkError(UpdaterError):
    exit_code = EXIT_NETWORK_ERROR


class IntegrityError(UpdaterError):
    exit_code = EXIT_INTEGRITY_ERROR


@dataclasses.dataclass(frozen=True)
class InReleaseInfo:
    origin: str
    codename: str
    architecture: str
    component: str
    release_date: str
    packages_sha256: str
    packages_size: int


@dataclasses.dataclass(frozen=True)
class PackageCandidate:
    debian_version: str
    upstream_version: str
    architecture: str
    filename: str
    url: str
    size: int
    sha256_hex: str


@dataclasses.dataclass(frozen=True)
class VerifiedRelease:
    upstream_version: str
    debian_version: str
    release_date: str
    architecture: str
    url: str
    size: int
    sha256_sri: str
    sha256_hex: str
    signing_key_fingerprint: str


def _validate_url(url: str) -> str:
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https":
        raise IntegrityError(f"Refusing non-HTTPS URL: {url}")
    if parsed.hostname != REPO_HOST:
        raise IntegrityError(f"Refusing unexpected host {parsed.hostname!r} in URL: {url}")
    if parsed.username or parsed.password:
        raise IntegrityError(f"Refusing URL with credentials: {url}")
    if parsed.query or parsed.fragment:
        raise IntegrityError(f"Refusing URL with query or fragment: {url}")
    if ".." in parsed.path.split("/"):
        raise IntegrityError(f"Refusing URL with path traversal: {url}")
    return url


class _StrictHTTPSRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _validate_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _build_opener() -> urllib.request.OpenerDirector:
    ctx = ssl.create_default_context()
    return urllib.request.build_opener(
        urllib.request.HTTPSHandler(context=ctx),
        _StrictHTTPSRedirectHandler(),
    )


def fetch_bytes(url: str, *, max_bytes: int, expected_size: int | None = None) -> bytes:
    _validate_url(url)
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "tradingview-desktop-nixos-updater/1.0"},
    )
    opener = _build_opener()
    try:
        with opener.open(req, timeout=HTTP_TIMEOUT_SECONDS) as resp:
            if resp.status != 200:
                raise NetworkError(f"Unexpected HTTP {resp.status} fetching {url}")
            chunks: list[bytes] = []
            total = 0
            while True:
                buf = resp.read(65536)
                if not buf:
                    break
                total += len(buf)
                if total > max_bytes:
                    raise IntegrityError(f"Response from {url} exceeded max size ({max_bytes} B)")
                chunks.append(buf)
    except urllib.error.HTTPError as exc:
        raise NetworkError(f"HTTP error {exc.code} fetching {url}: {exc.reason}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise NetworkError(f"Network error fetching {url}: {exc}") from exc

    data = b"".join(chunks)
    if expected_size is not None and len(data) != expected_size:
        raise IntegrityError(
            f"Size mismatch for {url}: expected {expected_size} bytes, got {len(data)}"
        )
    return data


def download_verified_deb(
    url: str,
    dest_path: Path,
    *,
    expected_size: int,
    expected_sha256_hex: str,
) -> tuple[int, str, str]:
    _validate_url(url)
    if expected_size <= 0 or expected_size > MAX_DEB_BYTES:
        raise IntegrityError(f"Invalid expected .deb size: {expected_size}")
    if not HEX_SHA256_RE.match(expected_sha256_hex):
        raise IntegrityError(f"Invalid expected SHA-256 hex digest: {expected_sha256_hex!r}")

    req = urllib.request.Request(
        url,
        headers={"User-Agent": "tradingview-desktop-nixos-updater/1.0"},
    )
    opener = _build_opener()
    hasher = hashlib.sha256()
    total = 0
    try:
        with opener.open(req, timeout=HTTP_TIMEOUT_SECONDS) as resp, dest_path.open("wb") as out:
            if resp.status != 200:
                raise NetworkError(f"Unexpected HTTP {resp.status} downloading {url}")
            while True:
                buf = resp.read(1024 * 1024)
                if not buf:
                    break
                total += len(buf)
                if total > MAX_DEB_BYTES or total > expected_size:
                    raise IntegrityError(
                        f"Downloaded .deb exceeded expected size ({expected_size} bytes)"
                    )
                hasher.update(buf)
                out.write(buf)
    except urllib.error.HTTPError as exc:
        raise NetworkError(f"HTTP error {exc.code} downloading {url}: {exc.reason}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise NetworkError(f"Network error downloading {url}: {exc}") from exc

    if total != expected_size:
        raise IntegrityError(
            f"Size mismatch for {url}: expected {expected_size} bytes, got {total}"
        )
    digest_bytes = hasher.digest()
    sha256_hex = digest_bytes.hex()
    if sha256_hex != expected_sha256_hex:
        raise IntegrityError(
            f"SHA-256 mismatch for {url}: expected {expected_sha256_hex}, got {sha256_hex}"
        )
    return total, sha256_hex, hex_to_sri_sha256(sha256_hex)


def hex_to_sri_sha256(sha256_hex: str) -> str:
    if not HEX_SHA256_RE.match(sha256_hex):
        raise IntegrityError(f"Invalid SHA-256 hex digest: {sha256_hex!r}")
    b64 = base64.b64encode(bytes.fromhex(sha256_hex)).decode("ascii")
    return f"sha256-{b64}"


def sri_to_hex_sha256(sha256_sri: str) -> str:
    if not sha256_sri.startswith("sha256-"):
        raise IntegrityError(f"Invalid SRI SHA-256 prefix: {sha256_sri!r}")
    raw = base64.b64decode(sha256_sri.removeprefix("sha256-"), validate=True)
    if len(raw) != 32:
        raise IntegrityError(f"Invalid SRI SHA-256 byte length: {len(raw)}")
    return raw.hex()


def verify_inrelease_signature(inrelease_bytes: bytes, keyring_path: Path) -> str:
    if not keyring_path.is_file():
        raise IntegrityError(f"Pinned GPG keyring not found: {keyring_path}")
    if shutil.which("gpgv") is None:
        raise IntegrityError("Required tool 'gpgv' is not available on PATH")

    with tempfile.TemporaryDirectory(prefix="tv-gpgv-") as tmpdir:
        tmp = Path(tmpdir)
        inrelease_path = tmp / "InRelease"
        verified_out = tmp / "Release.verified"
        inrelease_path.write_bytes(inrelease_bytes)

        proc = subprocess.run(
            [
                "gpgv",
                "--status-fd",
                "1",
                "--keyring",
                str(keyring_path.resolve()),
                "--output",
                str(verified_out),
                str(inrelease_path),
            ],
            capture_output=True,
            text=True,
            check=False,
        )

        status_lines = proc.stdout.splitlines()
        if any("EXPKEYSIG" in line or "EXPSIG" in line for line in status_lines):
            raise IntegrityError(
                "TradingView APT signing key or signature has expired! "
                "Verify and update assets/tradingview-desktop-archive-keyring.gpg "
                "before resuming automated updates."
            )
        if proc.returncode != 0:
            raise IntegrityError(
                f"GPG verification of InRelease failed (exit {proc.returncode}): "
                f"{proc.stderr.strip()}"
            )

        valid_sigs = [
            line.split()[2].upper()
            for line in status_lines
            if line.startswith("[GNUPG:] VALIDSIG ") and len(line.split()) >= 3
        ]
        if not valid_sigs:
            raise IntegrityError("gpgv succeeded without reporting a VALIDSIG status line")
        if EXPECTED_KEY_FINGERPRINT not in valid_sigs:
            raise IntegrityError(
                f"InRelease signed by unexpected key fingerprint(s) {valid_sigs}; "
                f"expected {EXPECTED_KEY_FINGERPRINT}"
            )

        return verified_out.read_text(encoding="utf-8")


def parse_inrelease(release_text: str) -> InReleaseInfo:
    fields: dict[str, str] = {}
    sha256_lines: list[str] = []
    current_key: str | None = None

    for line in release_text.splitlines():
        if not line.strip():
            continue
        if line[0].isspace():
            if current_key == "SHA256":
                sha256_lines.append(line.strip())
            continue
        if ":" not in line:
            raise IntegrityError(f"Malformed line in InRelease: {line!r}")
        key, value = line.split(":", 1)
        current_key = key.strip()
        fields[current_key] = value.strip()

    origin = fields.get("Origin", "")
    codename = fields.get("Codename", "")
    architecture = fields.get("Architecture", "")
    component = fields.get("Component", "")
    date_raw = fields.get("Date", "")

    if origin != EXPECTED_ORIGIN:
        raise IntegrityError(f"Unexpected InRelease Origin: {origin!r}")
    if codename != EXPECTED_CODENAME:
        raise IntegrityError(f"Unexpected InRelease Codename: {codename!r}")
    if EXPECTED_ARCH not in architecture.split():
        raise IntegrityError(
            f"Expected architecture {EXPECTED_ARCH!r} missing from InRelease: {architecture!r}"
        )
    if EXPECTED_COMPONENT not in component.split():
        raise IntegrityError(
            f"Expected component {EXPECTED_COMPONENT!r} missing from InRelease: {component!r}"
        )

    try:
        parsed_dt = email.utils.parsedate_to_datetime(date_raw)
        release_date = parsed_dt.date().isoformat()
    except Exception as exc:
        raise IntegrityError(f"Invalid InRelease Date {date_raw!r}: {exc}") from exc

    packages_sha256: str | None = None
    packages_size: int | None = None
    for entry in sha256_lines:
        parts = entry.split()
        if len(parts) != 3:
            continue
        digest, size_str, rel_path = parts
        if rel_path == PACKAGES_REL_PATH:
            digest = digest.lower()
            if not HEX_SHA256_RE.match(digest):
                raise IntegrityError(f"Invalid SHA256 digest in InRelease: {digest!r}")
            try:
                size_val = int(size_str)
            except ValueError as exc:
                raise IntegrityError(f"Invalid Packages size in InRelease: {size_str!r}") from exc
            if size_val <= 0 or size_val > MAX_PACKAGES_BYTES:
                raise IntegrityError(f"Packages size out of bounds in InRelease: {size_val}")
            packages_sha256 = digest
            packages_size = size_val
            break

    if packages_sha256 is None or packages_size is None:
        raise IntegrityError(f"SHA256 entry for {PACKAGES_REL_PATH} not found in InRelease")

    return InReleaseInfo(
        origin=origin,
        codename=codename,
        architecture=EXPECTED_ARCH,
        component=EXPECTED_COMPONENT,
        release_date=release_date,
        packages_sha256=packages_sha256,
        packages_size=packages_size,
    )


def split_debian_version(debian_version: str) -> tuple[str, str]:
    """Return (upstream_version, debian_revision)."""
    if not DEBIAN_VERSION_RE.match(debian_version):
        raise IntegrityError(f"Invalid Debian version string: {debian_version!r}")
    no_epoch = debian_version.split(":", 1)[-1]
    if "-" in no_epoch:
        upstream, revision = no_epoch.rsplit("-", 1)
    else:
        upstream, revision = no_epoch, "0"
    return upstream, revision


def _debian_char_rank(ch: str) -> int:
    if ch == "~":
        return -1
    if ch.isdigit():
        return 0
    if ch.isalpha():
        return ord(ch)
    return ord(ch) + 256


def _compare_debian_non_digits(a: str, b: str) -> int:
    for i in range(max(len(a), len(b))):
        ca = _debian_char_rank(a[i]) if i < len(a) else 0
        cb = _debian_char_rank(b[i]) if i < len(b) else 0
        if ca != cb:
            return -1 if ca < cb else 1
    return 0


def _compare_debian_part(a: str, b: str) -> int:
    ta = VERSION_CHUNK_RE.findall(a)
    tb = VERSION_CHUNK_RE.findall(b)
    for i in range(max(len(ta), len(tb))):
        sa = ta[i] if i < len(ta) else ""
        sb = tb[i] if i < len(tb) else ""
        if sa.isdigit() or sb.isdigit():
            ia = int(sa) if sa.isdigit() else 0
            ib = int(sb) if sb.isdigit() else 0
            if ia != ib:
                return -1 if ia < ib else 1
        else:
            cmp = _compare_debian_non_digits(sa, sb)
            if cmp != 0:
                return cmp
    return 0


def _pure_compare_debian_versions(v1: str, v2: str) -> int:
    m1 = DEBIAN_VERSION_RE.match(v1)
    m2 = DEBIAN_VERSION_RE.match(v2)
    if not m1 or not m2:
        raise IntegrityError(f"Invalid Debian version comparison: {v1!r} vs {v2!r}")

    e1 = int(m1.group(1) or "0")
    e2 = int(m2.group(1) or "0")
    if e1 != e2:
        return -1 if e1 < e2 else 1

    u1, r1 = split_debian_version(v1)
    u2, r2 = split_debian_version(v2)
    cmp_u = _compare_debian_part(u1, u2)
    if cmp_u != 0:
        return cmp_u
    return _compare_debian_part(r1, r2)


def compare_debian_versions(v1: str, v2: str) -> int:
    """Compare Debian versions, returning -1, 0, or 1."""
    pure = _pure_compare_debian_versions(v1, v2)
    if shutil.which("dpkg") is not None:
        if (
            subprocess.run(["dpkg", "--compare-versions", v1, "eq", v2], check=False).returncode
            == 0
        ):
            dpkg_cmp = 0
        elif (
            subprocess.run(["dpkg", "--compare-versions", v1, "lt", v2], check=False).returncode
            == 0
        ):
            dpkg_cmp = -1
        else:
            dpkg_cmp = 1
        if dpkg_cmp != pure:
            raise IntegrityError(
                f"Version comparator mismatch for {v1!r} vs {v2!r}: dpkg={dpkg_cmp}, pure={pure}"
            )
    return pure


def parse_packages(packages_text: str) -> list[PackageCandidate]:
    candidates: list[PackageCandidate] = []
    stanzas = re.split(r"\r?\n\r?\n+", packages_text.strip())
    for stanza in stanzas:
        if not stanza.strip():
            continue
        fields: dict[str, str] = {}
        current_key: str | None = None
        for line in stanza.splitlines():
            if line[0].isspace():
                if current_key is not None:
                    fields[current_key] += "\n" + line.strip()
                continue
            if ":" not in line:
                raise IntegrityError(f"Malformed line in Packages stanza: {line!r}")
            key, val = line.split(":", 1)
            current_key = key.strip()
            fields[current_key] = val.strip()

        if fields.get("Package") != EXPECTED_PACKAGE:
            continue
        if fields.get("Architecture") != EXPECTED_ARCH:
            continue

        debian_version = fields.get("Version", "")
        upstream_version, _ = split_debian_version(debian_version)
        filename = fields.get("Filename", "")
        if not FILENAME_RE.match(filename) or ".." in filename.split("/"):
            raise IntegrityError(f"Unexpected .deb Filename in Packages: {filename!r}")
        sha256_hex = fields.get("SHA256", "").lower()
        if not HEX_SHA256_RE.match(sha256_hex):
            raise IntegrityError(f"Invalid SHA256 for {debian_version}: {sha256_hex!r}")
        try:
            size_val = int(fields.get("Size", ""))
        except ValueError as exc:
            raise IntegrityError(f"Invalid Size for {debian_version}") from exc
        if size_val <= 0 or size_val > MAX_DEB_BYTES:
            raise IntegrityError(f"Size out of bounds for {debian_version}: {size_val}")

        url = _validate_url(f"{REPO_BASE_URL}/{filename}")
        candidates.append(
            PackageCandidate(
                debian_version=debian_version,
                upstream_version=upstream_version,
                architecture=EXPECTED_ARCH,
                filename=filename,
                url=url,
                size=size_val,
                sha256_hex=sha256_hex,
            )
        )

    if not candidates:
        raise IntegrityError(f"No {EXPECTED_PACKAGE} ({EXPECTED_ARCH}) packages found in APT index")
    return candidates


def select_latest_candidate(candidates: list[PackageCandidate]) -> PackageCandidate:
    if not candidates:
        raise IntegrityError("No package candidates to select from")
    best = candidates[0]
    for cand in candidates[1:]:
        cmp = compare_debian_versions(cand.debian_version, best.debian_version)
        if cmp > 0:
            best = cand
    return best


def verify_deb_archive(deb_path: Path, expected_debian_version: str) -> None:
    if shutil.which("dpkg-deb") is None:
        raise IntegrityError("Required tool 'dpkg-deb' is not available on PATH")

    meta_proc = subprocess.run(
        [
            "dpkg-deb",
            "-f",
            str(deb_path),
            "Package",
            "Version",
            "Architecture",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if meta_proc.returncode != 0:
        raise IntegrityError(f"dpkg-deb -f failed: {meta_proc.stderr.strip()}")

    meta: dict[str, str] = {}
    for line in meta_proc.stdout.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip()

    if meta.get("Package") != EXPECTED_PACKAGE:
        raise IntegrityError(f"Unexpected .deb Package: {meta.get('Package')!r}")
    if meta.get("Architecture") != EXPECTED_ARCH:
        raise IntegrityError(f"Unexpected .deb Architecture: {meta.get('Architecture')!r}")
    if meta.get("Version") != expected_debian_version:
        raise IntegrityError(
            f"Unexpected .deb Version: got {meta.get('Version')!r}, "
            f"expected {expected_debian_version!r}"
        )

    list_proc = subprocess.run(
        ["dpkg-deb", "--contents", str(deb_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    if list_proc.returncode != 0:
        raise IntegrityError(f"dpkg-deb --contents failed: {list_proc.stderr.strip()}")

    paths: set[str] = set()
    for line in list_proc.stdout.splitlines():
        parts = line.split()
        if not parts:
            continue
        entry = parts[-1]
        if "->" in line:
            entry = line.split("->", 1)[0].split()[-1]
        norm = entry.lstrip("./")
        if ".." in norm.split("/"):
            raise IntegrityError(f"Unsafe path traversal entry in .deb: {entry!r}")
        paths.add(norm)

    for required in (
        "opt/TradingView/tradingview",
        "usr/share/applications/tradingview.desktop",
        "usr/share/icons/hicolor/512x512/apps/tradingview.png",
    ):
        if required not in paths:
            raise IntegrityError(f"Required payload path missing from .deb: {required}")


def load_current_metadata(metadata_path: Path) -> dict:
    try:
        data = json.loads(metadata_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise UpdaterError(f"Failed to read metadata file {metadata_path}: {exc}") from exc
    for key in ("version", "debianVersion", "releaseDate", "architecture", "url", "size", "sha256"):
        if key not in data:
            raise UpdaterError(f"Missing required key {key!r} in {metadata_path}")
    return data


def format_metadata_json(release: VerifiedRelease) -> str:
    payload = {
        "version": release.upstream_version,
        "debianVersion": release.debian_version,
        "releaseDate": release.release_date,
        "architecture": release.architecture,
        "url": release.url,
        "size": release.size,
        "sha256": release.sha256_sri,
        "sha256Hex": release.sha256_hex,
        "signingKeyFingerprint": release.signing_key_fingerprint,
    }
    return json.dumps(payload, indent=2) + "\n"


def atomic_write_text(target: Path, content: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, target)
    except Exception:
        Path(tmp_name).unlink(missing_ok=True)
        raise


def render_release_notes(release: VerifiedRelease, *, previous_version: str | None = None) -> str:
    lines = [
        f"## TradingView Desktop {release.debian_version}",
        "",
    ]
    if previous_version:
        lines.extend(
            [
                f"Automated bi-weekly update from `{previous_version}` to `{release.debian_version}`.",
                "",
            ]
        )
    lines.extend(
        [
            "### Package Metadata",
            "",
            f"- **Version:** `{release.upstream_version}` (Debian `{release.debian_version}`)",
            f"- **Release Date:** `{release.release_date}`",
            f"- **Architecture:** `{release.architecture}` (`x86_64-linux`)",
            f"- **Archive Size:** `{release.size}` bytes",
            f"- **Upstream URL:** {release.url}",
            f"- **SHA-256 (SRI):** `{release.sha256_sri}`",
            f"- **SHA-256 (Hex):** `{release.sha256_hex}`",
            f"- **APT Signing Key:** `{release.signing_key_fingerprint}`",
            "",
            "### Verification",
            "",
            "- `InRelease` clearsign signature verified via `gpgv` against pinned repository keyring.",
            "- `Packages` index fetched via `Acquire-By-Hash` and verified against signed `InRelease` SHA-256.",
            "- `.deb` byte length, SHA-256 digest, control metadata, and archive layout verified before bumping.",
            "",
            "### Upstream Changelog",
            "",
            "- [TradingView Desktop Release Notes](https://www.tradingview.com/support/solutions/43000673888/)",
            "",
        ]
    )
    return "\n".join(lines)


def write_github_outputs(
    github_output: str | None,
    *,
    updated: bool,
    old_version: str,
    new_version: str,
    release_date: str = "",
    sha256_sri: str = "",
    sha256_hex: str = "",
) -> None:
    if not github_output:
        return
    with open(github_output, "a", encoding="utf-8") as f:
        f.write(f"updated={'true' if updated else 'false'}\n")
        f.write(f"old_version={old_version}\n")
        f.write(f"new_version={new_version}\n")
        if release_date:
            f.write(f"release_date={release_date}\n")
        if sha256_sri:
            f.write(f"sha256_sri={sha256_sri}\n")
        if sha256_hex:
            f.write(f"sha256_hex={sha256_hex}\n")
        if updated:
            f.write(f"release_tag=v{new_version}\n")
            f.write(f"release_title=TradingView Desktop {new_version}\n")


def run_update(
    *,
    metadata_path: Path,
    keyring_path: Path,
    check_only: bool = False,
    dry_run: bool = False,
    github_output: str | None = None,
    release_notes_file: Path | None = None,
) -> int:
    current = load_current_metadata(metadata_path)
    current_debian_version = current["debianVersion"]

    inrelease_bytes = fetch_bytes(INRELEASE_URL, max_bytes=MAX_INRELEASE_BYTES)
    verified_release_text = verify_inrelease_signature(inrelease_bytes, keyring_path)
    inrelease = parse_inrelease(verified_release_text)

    packages_url = f"{PACKAGES_BY_HASH_PREFIX}/{inrelease.packages_sha256}"
    packages_bytes = fetch_bytes(
        packages_url,
        max_bytes=MAX_PACKAGES_BYTES,
        expected_size=inrelease.packages_size,
    )
    actual_packages_sha256 = hashlib.sha256(packages_bytes).hexdigest()
    if actual_packages_sha256 != inrelease.packages_sha256:
        raise IntegrityError(
            f"Packages SHA-256 mismatch: expected {inrelease.packages_sha256}, "
            f"got {actual_packages_sha256}"
        )

    candidates = parse_packages(packages_bytes.decode("utf-8"))
    latest = select_latest_candidate(candidates)

    cmp = compare_debian_versions(latest.debian_version, current_debian_version)
    if cmp < 0:
        raise IntegrityError(
            f"Refusing upstream downgrade from {current_debian_version} to {latest.debian_version}"
        )

    if cmp == 0:
        print(
            f"TradingView Desktop is already up to date ({current_debian_version}, "
            f"InRelease date {inrelease.release_date})."
        )
        write_github_outputs(
            github_output,
            updated=False,
            old_version=current_debian_version,
            new_version=current_debian_version,
            release_date=inrelease.release_date,
        )
        return EXIT_NO_UPDATE

    print(
        f"Update available: {current_debian_version} -> {latest.debian_version} "
        f"(InRelease date {inrelease.release_date})"
    )
    if check_only:
        write_github_outputs(
            github_output,
            updated=True,
            old_version=current_debian_version,
            new_version=latest.debian_version,
            release_date=inrelease.release_date,
            sha256_sri=hex_to_sri_sha256(latest.sha256_hex),
            sha256_hex=latest.sha256_hex,
        )
        return EXIT_UPDATED

    with tempfile.TemporaryDirectory(prefix="tv-deb-") as tmpdir:
        deb_path = Path(tmpdir) / Path(latest.filename).name
        byte_len, computed_hex, computed_sri = download_verified_deb(
            latest.url,
            deb_path,
            expected_size=latest.size,
            expected_sha256_hex=latest.sha256_hex,
        )
        verify_deb_archive(deb_path, latest.debian_version)
        print(
            f"Verified {deb_path.name} ({byte_len} bytes): "
            f"SHA-256={computed_sri} (matches GPG-signed InRelease/Packages)"
        )

    release = VerifiedRelease(
        upstream_version=latest.upstream_version,
        debian_version=latest.debian_version,
        release_date=inrelease.release_date,
        architecture=latest.architecture,
        url=latest.url,
        size=latest.size,
        sha256_sri=computed_sri,
        sha256_hex=computed_hex,
        signing_key_fingerprint=EXPECTED_KEY_FINGERPRINT,
    )

    old_json = metadata_path.read_text(encoding="utf-8")
    new_json = format_metadata_json(release)
    diff = "".join(
        difflib.unified_diff(
            old_json.splitlines(keepends=True),
            new_json.splitlines(keepends=True),
            fromfile=f"a/{metadata_path.name}",
            tofile=f"b/{metadata_path.name}",
        )
    )
    if diff:
        print(diff, end="")

    if not dry_run:
        atomic_write_text(metadata_path, new_json)
        print(f"Updated {metadata_path} ({current_debian_version} -> {latest.debian_version})")
    else:
        print(
            f"Dry run: left {metadata_path} untouched "
            f"({current_debian_version} -> {latest.debian_version})"
        )

    if release_notes_file is not None:
        atomic_write_text(
            release_notes_file,
            render_release_notes(release, previous_version=current_debian_version),
        )

    write_github_outputs(
        github_output,
        updated=True,
        old_version=current_debian_version,
        new_version=latest.debian_version,
        release_date=release.release_date,
        sha256_sri=release.sha256_sri,
        sha256_hex=release.sha256_hex,
    )
    return EXIT_UPDATED


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verify TradingView Desktop's GPG-signed APT repo and update version.json."
    )
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--check-only",
        action="store_true",
        help="Verify InRelease/Packages metadata only without downloading the .deb or writing files.",
    )
    mode_group.add_argument(
        "--dry-run",
        action="store_true",
        help="Download and verify the .deb and print the diff without writing version.json.",
    )
    parser.add_argument(
        "--metadata-file",
        type=Path,
        default=Path("version.json"),
        help="Path to metadata JSON file (default: version.json).",
    )
    parser.add_argument(
        "--keyring",
        type=Path,
        default=Path("assets/tradingview-desktop-archive-keyring.gpg"),
        help="Path to pinned TradingView APT GPG keyring.",
    )
    parser.add_argument(
        "--github-output",
        default=None,
        help="Optional file path to append GitHub Actions key=value outputs.",
    )
    parser.add_argument(
        "--release-notes-file",
        type=Path,
        default=None,
        help="Optional file path to write Markdown release notes on update.",
    )
    parser.add_argument(
        "--render-current-release-notes",
        action="store_true",
        help="Render release notes for the current version.json to stdout and exit 0.",
    )
    args = parser.parse_args(argv)

    try:
        if args.render_current_release_notes:
            cur = load_current_metadata(args.metadata_file)
            cur_url = _validate_url(cur["url"])
            cur_hex = cur.get("sha256Hex") or sri_to_hex_sha256(cur["sha256"])
            cur_release = VerifiedRelease(
                upstream_version=cur["version"],
                debian_version=cur["debianVersion"],
                release_date=cur["releaseDate"],
                architecture=cur["architecture"],
                url=cur_url,
                size=int(cur["size"]),
                sha256_sri=cur["sha256"],
                sha256_hex=cur_hex,
                signing_key_fingerprint=cur.get("signingKeyFingerprint", EXPECTED_KEY_FINGERPRINT),
            )
            print(render_release_notes(cur_release), end="")
            return EXIT_NO_UPDATE

        return run_update(
            metadata_path=args.metadata_file,
            keyring_path=args.keyring,
            check_only=args.check_only,
            dry_run=args.dry_run,
            github_output=args.github_output,
            release_notes_file=args.release_notes_file,
        )
    except UpdaterError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return exc.exit_code
    except Exception as exc:  # pragma: no cover - defensive fallback
        print(f"UNEXPECTED ERROR: {exc}", file=sys.stderr)
        return EXIT_USAGE_ERROR


if __name__ == "__main__":
    sys.exit(main())
