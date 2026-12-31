#!/bin/sh
# When piped to sh, read the entire bootstrap before downloading or installing.
set -eu

fail() {
    printf 'Magaya installer: %s\n' "$*" >&2
    exit 1
}

fetch_source() (
    cd "$work"
    cat > SHA256SUMS <<'SUMS'
2253c46b4d61308c3912547b85fc4108f52ce6d5466327592f8cf2dec633db87  install-local.bash
a872e250e5cab3dce42b021caf5c792e5bbfae3e6962a14314c13bd8abf8c063  magaya.py
7cbfb82ee3823fee131b4811c255c7d81118aa908b2edd0a0cf21c4add290ec8  desktop.py
c7117326e99a0492bd172e3682abadb8a711958a5a2b13092d9b6df1e79d1b07  attachments.py
ca01ce03e8f9ccab6b1fb634c8e76b37da53f1d8f84ea6f6e6a5cf844ef12437  mgview.c
1f9486e847f722e1d73bc23195044c65ad83768351ec366a8b6c53f53c40c3ec  mgdrop.c
563414087c25cb90ddfed56f142c162433f4de5caee9775b25139cfd021ccb5d  magaya-explorer.svg
7a43bc7747d0633fbd90ff900c9242417c027dbdca05af72da9a70e3518dbe2e  gd_tls_issuing_dv-r1v1.crt
7bcb0f2f2d1031a6af8d61baa835d2835a3b8bcc26d94a3b048b1655fb81298c  gd_tls_root-r1-cross-g2.crt
SUMS
    echo "Downloading Magaya Explorer for Omarchy…"
    while read -r _ file; do
        curl -q -fsSL --proto '=https' --retry 2 --max-time 60 \
            "https://raw.githubusercontent.com/nalyDzzz/magaya-omarchy/main/$file" -o "$file"
    done < SHA256SUMS
    sha256sum --check --strict --quiet SHA256SUMS ||
        fail "Download verification failed. Stop here and retry with a fresh installer."
)

# Confine the terminal redirection to a subshell so sh finishes at the pipe's EOF.
main() (
    # A checkout or extracted release already has the complete source.
    case $0 in
        install.sh|*/install.sh)
            exec bash "$(dirname -- "$0")/install-local.bash" "$@" ;;
    esac

    case ${1-} in
        -h|--help)
            echo 'Usage: curl -fsSL URL | sh -s -- [--attachments|--no-attachments] [PROFILE.rdp|LAUNCHER.pyz]'
            return ;;
    esac
    [ "$(uname -s)" = Linux ] || fail "Run this in an Omarchy terminal."
    [ "$(id -u)" != 0 ] || fail "Run as your desktop user without sudo."
    # The shell's original stdin is the curl pipe. Prompts and pacman need the terminal.
    [ -t 0 ] || [ -t 1 ] || [ -t 2 ] || fail "Use an interactive terminal or install from the release ZIP."
    exec </dev/tty
    mode=ask
    case ${1-} in
        --attachments) mode=yes; shift ;;
        --no-attachments) mode=no; shift ;;
        -*) fail "Unknown option $1. Use --help for usage." ;;
    esac
    [ "$#" -le 1 ] || fail "Specify only one Explorer profile or launcher."
    if [ "$#" -eq 1 ]; then
        profile=$1
    elif [ -f "$HOME/.local/share/magaya-explorer/launcher.pyz" ]; then
        echo "Updating Magaya Explorer with your current connection."
        profile=$HOME/.local/share/magaya-explorer/launcher.pyz
    elif [ -f "$HOME/Downloads/Explorer.rdp" ]; then
        profile=$HOME/Downloads/Explorer.rdp
    else
        printf 'Path to your trusted Explorer .rdp or private .pyz file (no quotes): '
        IFS= read -r profile
        case $profile in \~/*) profile=$HOME/${profile#*/} ;; esac
    fi
    [ -f "$profile" ] && [ -r "$profile" ] || fail "Cannot read the profile. Check the path and try again."
    if [ "$mode" = ask ]; then
        printf 'Install the system-wide FreeRDP add-in for viewing and adding attachments? [Y/n] '
        IFS= read -r answer
        case $answer in
            ''|[Yy]|[Yy][Ee][Ss]) mode=yes ;;
            [Nn]|[Nn][Oo]) mode=no ;;
            *) fail "Expected yes or no. No changes made." ;;
        esac
    fi

    work=$(mktemp -d /tmp/magaya-source.XXXXXXXX)
    trap 'rm -rf -- "$work"' EXIT
    trap 'exit 1' HUP INT TERM
    fetch_source
    set -- -- "$profile"
    if [ "$mode" = yes ]; then set -- --attachments "$@"; fi
    bash "$work/install-local.bash" "$@"
)

main "$@"
