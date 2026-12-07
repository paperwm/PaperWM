{ pkgs, stdenv, glib, ... }:

let
  uuid = "paperwm@paperwm.github.com";
in
stdenv.mkDerivation {
  pname = "gnome-shell-extension-paperwm";
  version = "unstable";
  src = ./.;

  buildFlags = [ "release" ];

  nativeBuildInputs = with pkgs; [ gettext glib unzip zip ];

  installPhase = ''
    runHook preInstall
    extensionDir="$out/share/gnome-shell/extensions/${uuid}"
    mkdir -p "$extensionDir"
    unzip -q ${uuid}.zip -d "$extensionDir"
    runHook postInstall
  '';

  passthru = {
    extensionPortalSlug = "paperwm";
    extensionUuid = uuid;
  };
}
