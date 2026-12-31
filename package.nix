{
  lib,
  stdenv,
  fetchurl,
  dpkg,
  autoPatchelfHook,
  wrapGAppsHook3,
  makeWrapper,
  addDriverRunpath,
  desktop-file-utils,
  imagemagick,
  cacert,
  procps,
  xdg-utils,
  # ELF DT_NEEDED dependencies (verified via readelf -d on all 9 ELF binaries/libraries)
  alsa-lib,
  at-spi2-core,
  cairo,
  cups,
  dbus,
  expat,
  glib,
  gtk3,
  libgbm,
  libsecret,
  libx11,
  libxcb,
  libxcomposite,
  libxdamage,
  libxext,
  libxfixes,
  libxkbcommon,
  libxrandr,
  nspr,
  nss,
  pango,
  systemdLibs,
  # dlopen / runtime desktop integration dependencies
  fontconfig,
  freetype,
  gdk-pixbuf,
  libappindicator-gtk3,
  libdbusmenu-gtk3,
  libdrm,
  libglvnd,
  libnotify,
  libpulseaudio,
  libuuid,
  libxcursor,
  libxi,
  libxrender,
  libxscrnsaver,
  libxshmfence,
  libxtst,
  mesa,
  pipewire,
  vulkan-loader,
  wayland,
  # Optional user-configurable launcher defaults
  useWayland ? false,
  passwordStore ? "gnome-libsecret",
  commandLineArgs ? [ ],
}:

let
  versionInfo = lib.importJSON ./version.json;

  archToPlatform = {
    amd64 = "x86_64-linux";
  };

  targetPlatform =
    archToPlatform.${versionInfo.architecture}
      or (throw "Unsupported TradingView Desktop architecture: ${versionInfo.architecture}");

  defaultFlags = [
    "--ozone-platform=${if useWayland then "wayland" else "x11"}"
  ]
  ++ lib.optional (passwordStore != null) "--password-store=${passwordStore}"
  ++ commandLineArgs;
in
assert lib.assertMsg (
  passwordStore == null || (builtins.isString passwordStore && passwordStore != "")
) "passwordStore must be null or a non-empty string";
assert lib.assertMsg (builtins.isList commandLineArgs) "commandLineArgs must be a list of strings";
stdenv.mkDerivation (finalAttrs: {
  pname = "tradingview-desktop";
  version = versionInfo.debianVersion;

  src = fetchurl {
    name = "tradingview-${versionInfo.debianVersion}-${versionInfo.architecture}-linux.deb";
    url = versionInfo.url;
    hash = versionInfo.sha256;
  };

  nativeBuildInputs = [
    dpkg
    autoPatchelfHook
    wrapGAppsHook3
    makeWrapper
    addDriverRunpath
    desktop-file-utils
    imagemagick
  ];

  buildInputs = [
    stdenv.cc.cc.lib
    alsa-lib
    at-spi2-core
    cairo
    cups
    dbus
    expat
    glib
    gtk3
    libgbm
    libsecret
    libx11
    libxcb
    libxcomposite
    libxdamage
    libxext
    libxfixes
    libxkbcommon
    libxrandr
    nspr
    nss
    pango
    systemdLibs
  ];

  runtimeDependencies = [
    systemdLibs
    fontconfig
    freetype
    gdk-pixbuf
    libappindicator-gtk3
    libdbusmenu-gtk3
    libdrm
    libglvnd
    libnotify
    libpulseaudio
    libsecret
    libuuid
    libxcursor
    libxi
    libxrender
    libxscrnsaver
    libxshmfence
    libxtst
    mesa
    pipewire
    vulkan-loader
    wayland
  ];

  appendRunpaths = [
    "${addDriverRunpath.driverLink}/lib"
  ];

  # Invoke makeWrapper manually in postFixup using gappsWrapperArgs to avoid
  # double-wrapping the executable.
  dontWrapGApps = true;

  # Extract only the data archive; never run Debian maintainer scripts.
  unpackPhase = ''
    runHook preUnpack
    dpkg-deb -x "$src" .
    runHook postUnpack
  '';

  sourceRoot = ".";

  installPhase = ''
    runHook preInstall

    mkdir -p $out/lib/tradingview $out/bin $out/share/applications $out/share/pixmaps

    cp -r opt/TradingView/. $out/lib/tradingview/

    # Remove Ubuntu-specific AppArmor profile referencing /opt/TradingView/tradingview.
    rm -f $out/lib/tradingview/resources/apparmor-profile

    # Rely on Linux unprivileged user namespaces on NixOS; never set SUID on chrome-sandbox.
    chmod 0755 $out/lib/tradingview/chrome-sandbox

    # Install and patch the desktop entry to invoke the wrapped binary and match
    # Electron 45's real WM_CLASS/app_id ("tradingview", verified via xprop).
    # Launcher flags (including --ozone-platform) are managed by the wrapper below.
    install -Dm644 usr/share/applications/tradingview.desktop \
      $out/share/applications/tradingview.desktop
    substituteInPlace $out/share/applications/tradingview.desktop \
      --replace-fail "Exec=/opt/TradingView/tradingview --ozone-platform=x11 %U" "Exec=$out/bin/tradingview %U" \
      --replace-fail "StartupWMClass=TradingView" "StartupWMClass=tradingview"
    desktop-file-validate $out/share/applications/tradingview.desktop

    # Install upstream 512x512 icon and generate standard freedesktop hicolor sizes.
    install -Dm644 usr/share/icons/hicolor/512x512/apps/tradingview.png \
      $out/share/icons/hicolor/512x512/apps/tradingview.png
    install -Dm644 usr/share/icons/hicolor/512x512/apps/tradingview.png \
      $out/share/pixmaps/tradingview.png

    for size in 16 24 32 48 64 128 256; do
      mkdir -p $out/share/icons/hicolor/''${size}x''${size}/apps
      magick usr/share/icons/hicolor/512x512/apps/tradingview.png \
        -filter Lanczos -resize ''${size}x''${size} \
        $out/share/icons/hicolor/''${size}x''${size}/apps/tradingview.png
    done

    runHook postInstall
  '';

  preFixup = ''
    addAutoPatchelfSearchPath $out/lib/tradingview

    gappsWrapperArgs+=(
      --prefix PATH : ${
        lib.makeBinPath [
          xdg-utils
          procps
        ]
      }
      --set-default SSL_CERT_FILE "${cacert}/etc/ssl/certs/ca-bundle.crt"
      --set-default NIX_SSL_CERT_FILE "${cacert}/etc/ssl/certs/ca-bundle.crt"
      --set-default CHROME_DESKTOP "tradingview.desktop"
      ${lib.escapeShellArgs (
        lib.concatMap (flag: [
          "--add-flags"
          flag
        ]) defaultFlags
      )}
    )
  '';

  postFixup = ''
    makeWrapper $out/lib/tradingview/tradingview $out/bin/tradingview \
      "''${gappsWrapperArgs[@]}"
  '';

  passthru = {
    inherit versionInfo;
  };

  meta = {
    description = "Official TradingView Desktop client repackaged from upstream Linux .deb";
    longDescription = ''
      TradingView Desktop packaged natively for NixOS directly from TradingView's
      official GPG-signed Debian APT repository (tvd-packages.tradingview.com),
      using autoPatchelfHook, wrapGAppsHook3, and addDriverRunpath without FHS
      bubblewrap overhead or Debian maintainer scripts.
    '';
    homepage = "https://www.tradingview.com/desktop/";
    downloadPage = "https://www.tradingview.com/desktop/";
    changelog = "https://www.tradingview.com/support/solutions/43000673888/";
    license = lib.licenses.unfree;
    sourceProvenance = [ lib.sourceTypes.binaryNativeCode ];
    platforms = [ targetPlatform ];
    mainProgram = "tradingview";
  };
})
