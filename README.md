<div align="center">
  <img src="./assets/tradingview.png" alt="TradingView Desktop Logo" width="128" height="128" />
  <h1>TradingView Desktop on NixOS</h1>
  <p>Nix Flake packaging the official <a href="https://www.tradingview.com/desktop/">TradingView Desktop</a> Linux (<code>.deb</code>) release natively for NixOS</p>

  <p>
    <a href="https://github.com/B-Shinchan/tradingview-desktop-nixos/actions/workflows/ci.yml"><img src="https://github.com/B-Shinchan/tradingview-desktop-nixos/actions/workflows/ci.yml/badge.svg" alt="CI Status" /></a>
    <a href="https://github.com/B-Shinchan/tradingview-desktop-nixos/actions/workflows/update.yml"><img src="https://github.com/B-Shinchan/tradingview-desktop-nixos/actions/workflows/update.yml/badge.svg" alt="Bi-Weekly Update" /></a>
    <a href="https://github.com/B-Shinchan/tradingview-desktop-nixos/releases"><img src="https://img.shields.io/github/v/release/B-Shinchan/tradingview-desktop-nixos?logo=github&label=Release" alt="Latest Release" /></a>
    <a href="https://nixos.org"><img src="https://img.shields.io/badge/Nix_Flake-blue?logo=nixos&logoColor=white" alt="Nix Flake" /></a>
    <a href="https://github.com/B-Shinchan/tradingview-desktop-nixos/blob/main/version.json"><img src="https://img.shields.io/badge/Platform-x86__64--linux-lightgrey" alt="x86_64-linux" /></a>
    <a href="./LICENSE"><img src="https://img.shields.io/badge/Packaging_License-MIT-yellow.svg" alt="MIT License" /></a>
  </p>
</div>

---

Community Nix Flake packaging the official **[TradingView Desktop](https://www.tradingview.com/desktop/)** Linux `.deb` directly from TradingView's GPG-signed APT repository (`tvd-packages.tradingview.com`). Ships with NixOS & Home Manager modules, an overlay, pinned SHA-256 SRI verification, security-hardened wrappers, and automated bi-weekly updates via GitHub Actions.

> [!NOTE]
> This is an unofficial community packaging repository. It is not affiliated with or endorsed by TradingView, Inc. or NixOS. TradingView Desktop is proprietary software; the logo in [`assets/tradingview.png`](./assets/tradingview.png) is extracted from the official upstream `.deb` package (`usr/share/icons/hicolor/512x512/apps/tradingview.png`) and belongs to TradingView, Inc.

---

## Why This Flake?

| Feature | `tradingview-desktop-nixos` | `nixpkgs#tradingview` (`nixos-26.11`) |
| --- | --- | --- |
| Upstream source | Official GPG-signed APT `.deb` (`tvd-packages.tradingview.com`) | Snap archive (`api.snapcraft.io`) |
| Current pinned version | **`4.0.0-1`** (Electron `45.2.1` / Chrome `156`) | `3.5.0` |
| Library wiring | `autoPatchelfHook` + `wrapGAppsHook3` + `addDriverRunpath` | `LD_LIBRARY_PATH` wrapper |
| Child process isolation | No `LD_LIBRARY_PATH` leak into `xdg-open` browser links | `LD_LIBRARY_PATH` inherited |
| Desktop & dock matching | Patched `StartupWMClass=tradingview` + `16`–`512` hicolor icons | Unpatched upstream desktop file |
| Overlay safety | Exports `pkgs.tradingview-desktop` (never shadows `pkgs.tradingview`) | N/A |
| Automated updates | Bi-weekly GitHub Action with GPG + SHA-256 + Nix build verification | Manual PRs |

---

## Requirements

- `x86_64-linux` only (TradingView only publishes `amd64` Linux `.deb` builds).
- Nix with `nix-command` and `flakes` enabled.
- A graphical Linux session (X11 or Wayland with XWayland), working GPU drivers, and a session D-Bus.
- A running Secret Service provider (such as GNOME Keyring or KeePassXC with Secret Service enabled) for persistent login credentials via `gnome-libsecret`.

---

## Installation

### Quick Run (Without Installing)

```bash
nix run github:B-Shinchan/tradingview-desktop-nixos
```

### Nix Profile (Imperative)

```bash
nix profile install github:B-Shinchan/tradingview-desktop-nixos
```

To upgrade later:

```bash
nix profile upgrade tradingview-desktop
```

### NixOS Module (Recommended)

Add the flake input to your system `flake.nix`:

```nix
{
  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.11";

    tradingview-desktop-nixos = {
      url = "github:B-Shinchan/tradingview-desktop-nixos";
      inputs.nixpkgs.follows = "nixpkgs";
    };
  };

  outputs = { self, nixpkgs, tradingview-desktop-nixos, ... }: {
    nixosConfigurations.my-host = nixpkgs.lib.nixosSystem {
      system = "x86_64-linux";
      modules = [
        ./configuration.nix
        tradingview-desktop-nixos.nixosModules.default
      ];
    };
  };
}
```

Enable it in `configuration.nix`:

```nix
{
  programs.tradingview-desktop.enable = true;
}
```

### Home Manager Module

Import `tradingview-desktop-nixos.homeManagerModules.default` in your Home Manager configuration:

```nix
{
  imports = [ inputs.tradingview-desktop-nixos.homeManagerModules.default ];

  programs.tradingview-desktop.enable = true;
}
```

### Overlay

`overlays.default` adds `pkgs.tradingview-desktop` without shadowing `nixpkgs`'s `pkgs.tradingview`. Because TradingView Desktop is proprietary (`lib.licenses.unfree`), allow it when using the overlay:

```nix
{
  nixpkgs.overlays = [ inputs.tradingview-desktop-nixos.overlays.default ];
  nixpkgs.config.allowUnfreePredicate = pkg: builtins.elem (lib.getName pkg) [
    "tradingview-desktop"
  ];

  environment.systemPackages = [ pkgs.tradingview-desktop ];
}
```

*(When using `nixosModules.default`, `homeManagerModules.default`, `nix run`, or `nix profile install`, the flake's own package evaluation already sets `allowUnfree = true` locally without changing your global `nixpkgs` policy.)*

---

## Configuration Options

Both `nixosModules.default` and `homeManagerModules.default` expose the same options under `programs.tradingview-desktop`:

| Option | Type | Default | Description |
| --- | --- | --- | --- |
| `enable` | `bool` | `false` | Install TradingView Desktop. |
| `package` | `package` | Flake's `tradingview-desktop` | Package derivation to install. |
| `useWayland` | `bool` | `false` | Launch with `--ozone-platform=wayland` instead of upstream's default `--ozone-platform=x11`. Leave `false` for best multi-window and drag-and-drop compatibility via XWayland. |
| `passwordStore` | `nullOr nonEmptyStr` | `"gnome-libsecret"` | Passed as `--password-store=<value>` for keyring persistence (`keytar` / Secret Service). Set to `null` to omit the flag and let Electron auto-detect. |
| `commandLineArgs` | `listOf str` | `[ ]` | Extra flags appended via the launcher wrapper (e.g. `[ "--disable-gpu-sandbox" ]`). |

Example with custom options:

```nix
{
  programs.tradingview-desktop = {
    enable = true;
    useWayland = true;
    passwordStore = "kwallet6"; # or null to auto-detect
    commandLineArgs = [ "--enable-features=UseOzonePlatform" ];
  };
}
```

You can also override flags per-launch from the command line, since the wrapper forwards `"$@"` last:

```bash
tradingview --ozone-platform=wayland
```

---

## Upgrading

This repository tracks upstream automatically every two weeks (see [Automated Updates](#automated-updates)). To pull the latest release into your NixOS or Home Manager configuration:

```bash
nix flake update tradingview-desktop-nixos
sudo nixos-rebuild switch --flake .
```

Or with Home Manager:

```bash
nix flake update tradingview-desktop-nixos
home-manager switch --flake .
```

---

## Packaging & Security Design

- **`autoPatchelfHook` instead of `buildFHSEnv`:** All 9 ELF binaries and native modules inside the `.deb` (`tradingview`, `chrome-sandbox`, `chrome_crashpad_handler`, `libffmpeg.so`, `libvk_swiftshader.so`, `libvulkan.so.1`, `tvdbridge.node`, `classic_level.node`, and `keytar.node`) are standard dynamically linked `x86_64` glibc artifacts with no FHS-hardcoded runtime paths. Native patching avoids bubblewrap FHS overhead.
- **No Debian maintainer scripts:** `unpackPhase` runs only `dpkg-deb -x` to extract the payload; `postinst`/`postrm` never execute, and Ubuntu's `/etc/apt/sources.list.d` list and `/opt/TradingView` AppArmor profile are excluded.
- **Unprivileged Chromium sandbox:** `chrome-sandbox` is installed with mode `0755` (never SUID), relying on Linux unprivileged user namespaces enabled by default on NixOS.
- **Clean runtime environment:** Uses `wrapGAppsHook3` + `runtimeDependencies` + `addDriverRunpath` (`/run/opengl-driver/lib`), sets `SSL_CERT_FILE` / `NIX_SSL_CERT_FILE` via `cacert`, adds `xdg-utils` and `procps` to `PATH` (for external OAuth/browser links), and avoids polluting `LD_LIBRARY_PATH`.
- **Desktop integration:** Preserves `MimeType=x-scheme-handler/tradingview;` for deep links and auth redirects, sets `CHROME_DESKTOP=tradingview.desktop`, installs `16`–`512` hicolor PNG icons plus `pixmaps/tradingview.png`, and patches `StartupWMClass=TradingView` → `StartupWMClass=tradingview` to match Electron 45's real `WM_CLASS` (verified via `xprop`).
- **Least-privilege CI & pinned actions:** Workflows default to `permissions: {}`, pin every GitHub Action to a full commit SHA, and are validated with `actionlint`, `ruff`, `unittest`, `nixfmt`, and `nix flake check`.

---

## Pinned Release Metadata

Live upstream metadata is stored in [`version.json`](./version.json) (initial baseline):

| Field | Value |
| --- | --- |
| Upstream / Debian version | `4.0.0` / `4.0.0-1` |
| Release date | `2026-12-29` |
| Architecture | `amd64` (`x86_64-linux`) |
| Archive size | `139529352` bytes |
| SHA-256 (SRI) | `sha256-L0ZTt7x5/VmZTv+Pw0ThqKAonYYM7SB+H8PXRqU/LC8=` |
| APT signing key fingerprint | `BB7B63DFD37F1D386191797AC5DE37BA63861F9F` |

---

## Automated Updates

[`update.yml`](./.github/workflows/update.yml) runs on a bi-weekly cadence (scheduled Mondays at `04:41 UTC` / `10:11 IST` and gated by [`scripts/biweekly_gate.py`](./scripts/biweekly_gate.py) to execute strictly every 14 days anchored to `2027-01-04`, with manual `workflow_dispatch` support including `force_run` and `dry_run`).

On each run, [`scripts/update.py`](./scripts/update.py):

1. Fetches `InRelease` over HTTPS from `tvd-packages.tradingview.com` (strict host, redirect, and size checks).
2. Inspects the pinned keyring ([`assets/tradingview-desktop-archive-keyring.gpg`](./assets/tradingview-desktop-archive-keyring.gpg)) and checks TradingView's `keyring.gpg` for key extensions, revocations, or rotations:
   - **Same key, extended expiry:** Automatically accepted *only* if it has the exact same fingerprint (`BB7B63DFD37F1D386191797AC5DE37BA63861F9F`), keygrip, and raw OpenPGP public-key packet bytes, zero unexpected subkeys, is not revoked, carries a valid self-signature with a strictly newer finite expiration date, and passes `gpgv` verification against the live `InRelease`.
   - **Revoked key:** Fails closed immediately and opens a deduplicated GitHub Issue alert.
   - **New fingerprint / unexpected subkey / invalid keyring:** Never auto-trusted; opens a deduplicated GitHub Issue alert with manual verification steps (and fails closed once the pinned key expires).
   - **Within 30 days of expiry (not yet extended):** Continues verifying with the still-valid pinned key and opens a deduplicated heads-up GitHub Issue alert.
3. Verifies the clearsign PGP signature of `InRelease` using `gpgv` against the active verified keyring and confirms the signing fingerprint matches `BB7B63DFD37F1D386191797AC5DE37BA63861F9F`.
4. Fetches `multiverse/binary-amd64/Packages` via `Acquire-By-Hash` and verifies its exact size and SHA-256 against the signed `InRelease`.
5. Selects the latest `tradingview` (`amd64`) version using Debian version ordering (`dpkg --compare-versions` cross-checked against a pure-Python comparator) and refuses downgrades or unsafe filenames.
6. Streams the `.deb` archive, verifies exact byte length, SHA-256, `dpkg-deb -f` control metadata, and payload layout.
7. Runs `nix fmt -- --check`, `nix flake check -L`, and `nix build .#default -L`, commits only `version.json` and/or the safely renewed `assets/tradingview-desktop-archive-keyring.gpg`, pushes to `main`, and publishes a GitHub Release (`v<debianVersion>`) when the app version changes.

> [!WARNING]
> **GPG Signing Key Expiry (`2027-04-05`):** TradingView's current APT archive signing key (`BB7B63DFD37F1D386191797AC5DE37BA63861F9F`) expires on **2027-04-05 15:56:45 UTC**. If TradingView extends the **same** key, the updater renews it automatically after cryptographic verification. If TradingView rotates to a **new** fingerprint (or revokes the key), the updater intentionally refuses to auto-trust it and opens a GitHub Issue alert so you can verify `https://tvd-packages.tradingview.com/keyring.gpg` and update `assets/tradingview-desktop-archive-keyring.gpg` and `EXPECTED_KEY_FINGERPRINT` in `scripts/update.py` manually.

### Repository Permissions

Keep GitHub's **Settings → Actions → General → Workflow permissions** set to **Read repository contents and packages permissions** (least privilege). Both workflows declare `permissions: {}` at the top level and grant only the minimum per-job scopes (`contents: read` for CI/gate, `contents: write` for committing verified bumps/releases, and `issues: write` on the separate `alert` job for opening deduplicated key alerts). Note that if you enable branch protection rulesets on `main`, ensure `github-actions[bot]` is allowed to push or switch the updater to a pull-request flow.

### Checking for Updates Locally

```bash
# Metadata-only GPG-verified check (does not download the .deb or edit files)
nix run .#update -- --check-only

# Full verification without modifying version.json
nix run .#update -- --dry-run

# Apply a verified update to version.json
nix run .#update
```

---

## Development & Verification

```bash
nix fmt -- --check flake.nix package.nix
nix develop --command actionlint
nix develop --command ruff format --check scripts tests
nix develop --command ruff check scripts tests
nix develop --command python3 -m unittest discover -s tests -v
nix flake check -L
nix build .#default -L
```

`nix flake check -L` runs four checks:
- `package`: builds `tradingview-desktop`.
- `updater-tests`: runs `ruff format --check`, `ruff check`, and all offline unit tests in [`tests/test_update.py`](./tests/test_update.py).
- `desktop-and-elf`: validates wrapper flags, `chrome-sandbox` permissions (non-SUID), `.desktop` entry, all `16`–`512` PNG icon signatures/dimensions, `/run/opengl-driver/lib` RUNPATH on GPU binaries, and zero unresolved `ldd` libraries across all 9 ELFs.
- `module-eval`: evaluates `nixosModules.default` (default and customized) and `homeManagerModules.default`.

---

## Troubleshooting

- **Tray icon or notifications missing:** Ensure your desktop environment provides StatusNotifierItem / AppIndicator support and a notification daemon.
- **Credentials not persisting across restarts:** Verify a Secret Service provider (e.g. `services.gnome.gnome-keyring.enable = true;` or KeePassXC Secret Service) is running and unlocked in your session, or set `programs.tradingview-desktop.passwordStore = null;`.
- **Blurry rendering or window glitches on Wayland:** Leave `useWayland = false` (default XWayland mode matching upstream) or test `useWayland = true` depending on your compositor and fractional scaling setup.
- **`tradingview://` links do not open the app:** Check that `xdg-mime query default x-scheme-handler/tradingview` returns `tradingview.desktop` and run `xdg-mime default tradingview.desktop x-scheme-handler/tradingview` if overridden.
- **Wayland dock shows a generic icon:** Confirm no stale local `~/.local/share/applications/tradingview.desktop` overrides the Nix-managed entry (`StartupWMClass=tradingview`).

---

## License

- The Nix packaging, updater scripts, tests, and workflows in this repository are licensed under the [MIT License](./LICENSE).
- TradingView Desktop itself is proprietary software governed by TradingView's terms and conditions. Upstream license notices (`LICENSE.electron.txt`, `LICENSES.chromium.html`) remain preserved inside `$out/lib/tradingview/`.
