with import <nixpkgs> {};

runCommand "shell" {
buildInputs = [ gettext glib unzip zip ];
} ""

