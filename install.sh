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
757552607bb71b42d9a3f34e5b3d083b5d5af685e9a7859732aa7706d910080f  discovery.py
f7ea841c0c3bd4077e023f7500940e0b0586928879ea5cad4caee0a873c73fe3  install-local.bash
73a6551b9b8a56f0f9c4b9229b89f88b5d5a6feadab8135fbe28e5dea2f25daa  magaya.py
54dcd580ea3f763e038b4836f1ebf7eb552705c8ca9fdbc73f6f253546ada2cd  desktop.py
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
            echo 'Usage: curl -fsSL URL | sh -s -- [--attachments|--no-attachments] [--cloud|PROFILE.rdp|LAUNCHER.pyz]'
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
        --cloud) ;;
        -*) fail "Unknown option $1. Use --help for usage." ;;
    esac
    [ "$#" -le 1 ] || fail "Specify only one Explorer profile or launcher."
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
    set -- -- "$@"
    if [ "$mode" = yes ]; then set -- --attachments "$@"; fi
    bash "$work/install-local.bash" "$@"
)

main "$@"
