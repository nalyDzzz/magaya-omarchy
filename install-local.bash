#!/usr/bin/env bash
set -euo pipefail

usage() {
    cat <<'EOF'
Usage: bash install.sh [--attachments] [--cloud | PROFILE.rdp | LAUNCHER.pyz]

New installations discover Explorer at sign-in. Updates keep your current mode.
  --cloud        Switch an existing installation to automatic discovery.
  --attachments  Build and install the system-wide FreeRDP attachment add-in.
  -h, --help     Show this help.
EOF
}

fail() {
    printf 'Magaya installer: %s\n' "$*" >&2
    exit 1
}

attachments=false
while (( $# )); do
    case $1 in
        --attachments) attachments=true ;;
        --cloud) break ;;
        -h|--help) usage; exit 0 ;;
        --) shift; break ;;
        -*) fail "Unknown option $1. Run bash install.sh --help." ;;
        *) break ;;
    esac
    shift
done
(( $# <= 1 )) || fail "Specify one Explorer profile or launcher."
(( EUID != 0 )) || fail "Run as your desktop user without sudo. The installer calls sudo when needed."
[[ $OSTYPE == linux* ]] || fail "Use this installer on Omarchy Linux."
profile=${1-}
if (( $# == 0 )) && [[ -f $HOME/.local/share/magaya-explorer/launcher.pyz ]]; then
    profile=$HOME/.local/share/magaya-explorer/launcher.pyz
fi
build_args=(--build-cloud)
if [[ -n $profile && $profile != --cloud ]]; then
    [[ -f $profile && -r $profile ]] || fail "Cannot read $profile."
    case ${profile,,} in
        *.rdp|*.pyz) ;;
        *) fail "Expected an Explorer .rdp or .pyz file." ;;
    esac
    profile=$(realpath -- "$profile")
    build_args=(--build "$profile")
fi
source_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
[[ -f $source_dir/magaya.py ]] || fail "Extract or clone the entire repository before running install.sh."

command -v pacman >/dev/null || fail "This installer requires pacman on Omarchy."
command -v sudo >/dev/null || fail "Install sudo first."
packages=(python python-requests-ntlm freerdp xorg-xwayland python-gobject gtk4 libadwaita libsecret
          gnome-keyring papers wl-clipboard gcc libx11)
if $attachments; then
    packages+=(pkgconf)
    echo "Attachment support will install /usr/lib/freerdp3/libmgview-client.so for all users."
fi
sudo pacman -S --needed "${packages[@]}"

# Keep the private build separate from the checkout and any earlier launcher.
umask 077
build=$(mktemp -d /tmp/magaya-install.XXXXXXXX)
trap 'rm -rf -- "$build"' EXIT
cd "$build"
python3 -I "$source_dir/magaya.py" "${build_args[@]}"
python3 -I Magaya-Omarchy.pyz --check
command -v xfreerdp3 >/dev/null || fail "The freerdp package must provide xfreerdp3."

if $attachments; then
    flags=$(pkg-config --cflags --libs freerdp3 winpr3)
    read -r -a freerdp_flags <<< "$flags"
    cc -shared -pthread -fPIC -O2 -Wall -Wextra "$source_dir/mgview.c" \
        "${freerdp_flags[@]}" -o libmgview-client.so
    sudo install -Dm755 libmgview-client.so /usr/lib/freerdp3/libmgview-client.so
fi

python3 -I Magaya-Omarchy.pyz --install
echo "Open Magaya Explorer from the application menu. Use Magaya Settings to review sharing before connecting."
