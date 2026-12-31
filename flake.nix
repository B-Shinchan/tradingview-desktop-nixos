{
  description = "Nix Flake packaging the official TradingView Desktop Linux (.deb) application natively for NixOS";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.11";
  };

  outputs =
    { self, nixpkgs }:
    let
      system = "x86_64-linux";
      pkgs = import nixpkgs {
        inherit system;
        config.allowUnfree = true;
      };
      tradingview-desktop = pkgs.callPackage ./package.nix { };

      mkModuleOptions = lib: pkgsModule: {
        enable = lib.mkEnableOption "TradingView Desktop";

        package = lib.mkOption {
          type = lib.types.package;
          default = self.packages.${pkgsModule.stdenv.hostPlatform.system}.tradingview-desktop;
          defaultText = lib.literalExpression "inputs.tradingview-desktop-nixos.packages.\${pkgs.stdenv.hostPlatform.system}.tradingview-desktop";
          description = "The TradingView Desktop package to install.";
        };

        useWayland = lib.mkOption {
          type = lib.types.bool;
          default = false;
          description = ''
            Launch TradingView Desktop with `--ozone-platform=wayland` instead of
            upstream's default `--ozone-platform=x11`. Leave false for maximum
            multi-window and drag-and-drop compatibility on Wayland via XWayland.
          '';
        };

        passwordStore = lib.mkOption {
          type = lib.types.nullOr lib.types.nonEmptyStr;
          default = "gnome-libsecret";
          description = ''
            Chromium `--password-store` backend passed to Electron for persistent
            keyring integration (via `keytar` / Secret Service). Set to `null`
            to omit the flag and let Electron auto-detect.
          '';
        };

        commandLineArgs = lib.mkOption {
          type = lib.types.listOf lib.types.str;
          default = [ ];
          example = [ "--disable-gpu-sandbox" ];
          description = "Additional command-line flags passed to TradingView Desktop.";
        };
      };

      selectPackage =
        cfg:
        if cfg.useWayland || cfg.passwordStore != "gnome-libsecret" || cfg.commandLineArgs != [ ] then
          cfg.package.override {
            inherit (cfg) useWayland passwordStore commandLineArgs;
          }
        else
          cfg.package;
    in
    {
      packages.${system} = {
        default = tradingview-desktop;
        inherit tradingview-desktop;
        tradingview = tradingview-desktop;
      };

      apps.${system} = {
        default = {
          type = "app";
          program = "${tradingview-desktop}/bin/tradingview";
          meta.description = "Official TradingView Desktop application";
        };
        tradingview-desktop = {
          type = "app";
          program = "${tradingview-desktop}/bin/tradingview";
          meta.description = "Official TradingView Desktop application";
        };
        update = {
          type = "app";
          program = pkgs.lib.getExe (
            pkgs.writeShellApplication {
              name = "tradingview-desktop-update";
              runtimeInputs = [
                pkgs.dpkg
                pkgs.gnupg
                pkgs.python3
              ];
              text = ''
                exec python3 ${./scripts/update.py} "$@"
              '';
            }
          );
          meta.description = "Verify GPG-signed upstream metadata and update version.json";
        };
      };

      formatter.${system} = pkgs.nixfmt;

      devShells.${system}.default = pkgs.mkShell {
        packages = [
          pkgs.nixfmt
          pkgs.desktop-file-utils
          pkgs.dpkg
          pkgs.gnupg
          pkgs.gh
          pkgs.jq
          pkgs.curl
          pkgs.actionlint
          pkgs.shellcheck
          pkgs.ruff
          pkgs.python3
        ];
      };

      checks.${system} = {
        package = tradingview-desktop;

        updater-tests =
          pkgs.runCommand "tradingview-updater-tests"
            {
              nativeBuildInputs = [
                pkgs.dpkg
                pkgs.gnupg
                pkgs.python3
                pkgs.ruff
              ];
            }
            ''
              set -euo pipefail
              export PYTHONDONTWRITEBYTECODE=1
              cp -r ${self} source
              chmod -R u+w source
              cd source
              ruff format --check scripts tests
              ruff check scripts tests
              python3 -m unittest discover -s tests -v
              touch "$out"
            '';

        desktop-and-elf =
          pkgs.runCommand "tradingview-desktop-audit"
            {
              nativeBuildInputs = [
                pkgs.binutils
                pkgs.desktop-file-utils
                pkgs.glibc.bin
                pkgs.python3
              ];
            }
            ''
              set -euo pipefail

              test -x "${tradingview-desktop}/bin/tradingview"
              test ! -e "${tradingview-desktop}/bin/.tradingview-wrapped"
              test -x "${tradingview-desktop}/lib/tradingview/tradingview"
              test -x "${tradingview-desktop}/lib/tradingview/chrome-sandbox"
              test ! -u "${tradingview-desktop}/lib/tradingview/chrome-sandbox"
              test ! -e "${tradingview-desktop}/lib/tradingview/resources/apparmor-profile"

              grep -q -- "--ozone-platform=x11" "${tradingview-desktop}/bin/tradingview"
              grep -q -- "--password-store=gnome-libsecret" "${tradingview-desktop}/bin/tradingview"
              grep -q -- "CHROME_DESKTOP" "${tradingview-desktop}/bin/tradingview"
              grep -q "xdg-utils" "${tradingview-desktop}/bin/tradingview"
              grep -q "procps" "${tradingview-desktop}/bin/tradingview"
              grep -q "ca-bundle.crt" "${tradingview-desktop}/bin/tradingview"

              desktop-file-validate "${tradingview-desktop}/share/applications/tradingview.desktop"
              grep -q "^Exec=${tradingview-desktop}/bin/tradingview %U$" "${tradingview-desktop}/share/applications/tradingview.desktop"
              grep -q "^Icon=tradingview$" "${tradingview-desktop}/share/applications/tradingview.desktop"
              grep -q "^StartupWMClass=tradingview$" "${tradingview-desktop}/share/applications/tradingview.desktop"
              grep -q "^MimeType=x-scheme-handler/tradingview;$" "${tradingview-desktop}/share/applications/tradingview.desktop"
              grep -q "^Categories=Finance;$" "${tradingview-desktop}/share/applications/tradingview.desktop"

              python3 - "${tradingview-desktop}" << 'PY'
              import struct
              import sys
              from pathlib import Path

              root = Path(sys.argv[1])
              expected_sizes = [16, 24, 32, 48, 64, 128, 256, 512]
              for size in expected_sizes:
                  icon = root / "share/icons/hicolor" / f"{size}x{size}" / "apps/tradingview.png"
                  assert icon.is_file() and icon.stat().st_size > 0, f"Missing icon: {icon}"
                  header = icon.read_bytes()[:24]
                  assert header[:8] == b"\x89PNG\r\n\x1a\n", f"Invalid PNG signature: {icon}"
                  w, h = struct.unpack(">II", header[16:24])
                  assert (w, h) == (size, size), f"Expected {(size, size)}, got {(w, h)} for {icon}"

              pixmap = root / "share/pixmaps/tradingview.png"
              assert pixmap.is_file() and pixmap.stat().st_size > 0, f"Missing pixmap: {pixmap}"

              for path in (root / "share").rglob("*"):
                  assert not path.is_symlink() or path.exists(), f"Broken symlink: {path}"
              PY

              for gpu_elf in \
                "${tradingview-desktop}/lib/tradingview/tradingview" \
                "${tradingview-desktop}/lib/tradingview/libvulkan.so.1" \
                "${tradingview-desktop}/lib/tradingview/libvk_swiftshader.so"; do
                readelf -d "$gpu_elf" | grep -q "/run/opengl-driver/lib"
              done

              for elf in \
                "${tradingview-desktop}/lib/tradingview/tradingview" \
                "${tradingview-desktop}/lib/tradingview/chrome-sandbox" \
                "${tradingview-desktop}/lib/tradingview/chrome_crashpad_handler" \
                "${tradingview-desktop}/lib/tradingview/libffmpeg.so" \
                "${tradingview-desktop}/lib/tradingview/libvk_swiftshader.so" \
                "${tradingview-desktop}/lib/tradingview/libvulkan.so.1" \
                "${tradingview-desktop}/lib/tradingview/resources/app.asar.unpacked/native/tvdbridge.node" \
                "${tradingview-desktop}/lib/tradingview/resources/app.asar.unpacked/build/Release/classic_level.node" \
                "${tradingview-desktop}/lib/tradingview/resources/app.asar.unpacked/keytar.node"; do
                if ldd "$elf" | tee /dev/stderr | grep -q "not found"; then
                  echo "Unresolved shared library in $elf" >&2
                  exit 1
                fi
              done

              touch "$out"
            '';

        module-eval =
          let
            nixosEvalDefault = nixpkgs.lib.nixosSystem {
              inherit system;
              modules = [
                self.nixosModules.default
                {
                  system.stateVersion = "26.11";
                  programs.tradingview-desktop.enable = true;
                }
              ];
            };
            nixosEvalCustom = nixpkgs.lib.nixosSystem {
              inherit system;
              modules = [
                self.nixosModules.default
                {
                  system.stateVersion = "26.11";
                  programs.tradingview-desktop = {
                    enable = true;
                    useWayland = true;
                    passwordStore = null;
                    commandLineArgs = [ "--disable-gpu-sandbox" ];
                  };
                }
              ];
            };
            hmEval = nixpkgs.lib.evalModules {
              modules = [
                self.homeManagerModules.default
                (
                  { lib, ... }:
                  {
                    options.home.packages = lib.mkOption {
                      type = lib.types.listOf lib.types.package;
                      default = [ ];
                    };
                    config = {
                      _module.args = { inherit pkgs; };
                      programs.tradingview-desktop.enable = true;
                    };
                  }
                )
              ];
            };
            nixosDefaultPkg = builtins.elemAt nixosEvalDefault.config.environment.systemPackages 0;
            nixosCustomPkg = builtins.elemAt nixosEvalCustom.config.environment.systemPackages 0;
            hmPkg = builtins.elemAt hmEval.config.home.packages 0;
          in
          assert nixosDefaultPkg.drvPath == tradingview-desktop.drvPath;
          assert nixosCustomPkg.drvPath != tradingview-desktop.drvPath;
          assert hmPkg.drvPath == tradingview-desktop.drvPath;
          pkgs.runCommand "tradingview-module-eval" { } ''
            touch "$out"
          '';
      };

      overlays.default = final: prev: {
        tradingview-desktop = final.callPackage ./package.nix { };
      };

      nixosModules.default =
        {
          config,
          lib,
          pkgs,
          ...
        }:
        let
          cfg = config.programs.tradingview-desktop;
        in
        {
          options.programs.tradingview-desktop = mkModuleOptions lib pkgs;
          config = lib.mkIf cfg.enable {
            environment.systemPackages = [ (selectPackage cfg) ];
          };
        };

      homeManagerModules.default =
        {
          config,
          lib,
          pkgs,
          ...
        }:
        let
          cfg = config.programs.tradingview-desktop;
        in
        {
          options.programs.tradingview-desktop = mkModuleOptions lib pkgs;
          config = lib.mkIf cfg.enable {
            home.packages = [ (selectPackage cfg) ];
          };
        };
    };
}
