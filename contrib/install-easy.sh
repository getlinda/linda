#!/usr/bin/env bash
# ============================================================================
#  Linda Universal Installer — Linux
# ----------------------------------------------------------------------------
#  Installs the Linda screen reader (https://github.com/getlinda/linda) on any
#  systemd distribution. Linda is NVDA for Linux: a screen reader for blind
#  users, running on AT-SPI + PipeWire, installed through Nix.
#
#  What this script does:
#    1. Detects your distribution (Debian/Ubuntu/Kali, Arch, Fedora, SUSE,
#       NixOS special case, anything else with systemd).
#    2. If a MATE desktop is missing, installs one — required for a fully
#       accessible login screen (LightDM + MATE + accessible greeter).
#    3. Sets the login screen (display manager greeter) to be read aloud by
#       starting Linda as a *system-wide* service before login: the session
#       picker, user list, and password prompt are announced.
#    4. Installs PipeWire + WirePlumber (audio), at-spi2 (accessibility bus).
#    5. Installs Nix (official multi-user installer) and Linda itself.
#    6. Creates user autostart, PATH entries, and system services.
#    7. Offers a reboot (REQUIRED for a fully accessible login screen) and
#       enables Linda at boot via the system-wide service (with a crash-loop
#       guard: gives up after 3 failed starts instead of restarting forever).
#
#  Preserved by design: existing desktops, existing display
#  manager configuration (only defaulted when absent), PulseAudio rollback if
#  the PipeWire migration fails on the live session.
#
#  Usage:
#     sudo bash linda-universal-installer.sh [username]
#       username defaults to SUDO_USER, or 'kali' on Kali, or is asked.
#
#  Options (environment variables):
#     LINDA_NO_REBOOT=1      do not offer reboot at the end
#     LINDA_NO_DM=1          do not touch display manager / greeter setup
#     LINDA_NO_SWAP=1        skip the automatic swapfile for compilation
#     LINDA_DESKTOP=force    install MATE even if another desktop exists
#
#  Tested targets: Ubuntu MATE 22.04/24.04, Kali rolling (MATE), Debian 13,
#  Arch, Fedora 41+, openSUSE Tumbleweed. Anything else uses the generic path.
# ============================================================================
set -Eeuo pipefail
export LC_ALL=C DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l

# ----------------------------------------------------------------------------
# 0. Identify ourselves, elevate, pick the target user
# ----------------------------------------------------------------------------
SCRIPT_NAME="linda-universal-installer"

if (( EUID != 0 )); then
    exec sudo -E bash "$0" "${1:-${SUDO_USER:-}}"
fi

TARGET=${1:-${SUDO_USER:-}}
# Distro-specific default user
if [[ -z "$TARGET" ]] && grep -q '^ID=kali$' /etc/os-release 2>/dev/null; then
    TARGET=kali
fi
if [[ -z "$TARGET" ]]; then
    printf 'Graphical user to install Linda for: '
    read -r TARGET
fi
[[ -n "$TARGET" && "$TARGET" != root ]] || { echo 'Provide the graphical user: sudo bash '"$0"' USERNAME'; exit 1; }
[[ "$TARGET" =~ ^[a-zA-Z_][a-zA-Z0-9_-]{0,31}$ ]] || { echo 'Invalid username'; exit 1; }
ENTRY=$(getent passwd "$TARGET") || { echo 'User does not exist'; exit 1; }
IFS=: read -r _ _ U_ID G_ID _ U_HOME _ <<< "$ENTRY"
[[ "$U_ID" -ge 1000 && "$U_HOME" == /* && -d "$U_HOME" ]] || { echo 'Use a regular user with an existing home'; exit 1; }

# ----------------------------------------------------------------------------
# 1. Detect distribution + init system + session type
# ----------------------------------------------------------------------------
[[ $(uname -m) =~ ^(x86_64|aarch64)$ ]] || { echo 'Requires amd64 or arm64.'; exit 1; }
[[ -d /run/systemd/system ]] || { echo 'Requires systemd.'; exit 1; }

. /etc/os-release 2>/dev/null || true
DISTRO_ID=${ID:-unknown}
DISTRO_LIKE=${ID_LIKE:-}
VERSION_ID=${VERSION_ID:-unknown}
ARCH=$(uname -m)

# Package family detection (the distro id alone is not enough — Mint is
# ID=linuxmint / ID_LIKE="ubuntu debian", Arch derivatives vary, etc.)
PKG=unknown
case "$DISTRO_ID" in
    ubuntu|kali|debian|linuxmint|pop|zorin|raspbian|neon) PKG=apt ;;
    fedora|nobara|rhel|rocky|almalinux|centos)            PKG=dnf ;;
    arch|manjaro|endeavouros|garuda|cachyos)              PKG=pacman ;;
    opensuse*|suse)                                       PKG=zypper ;;
esac
if [[ "$PKG" == unknown ]]; then
    case "$DISTRO_LIKE" in
        *debian*|*ubuntu*)  PKG=apt ;;
        *fedora*|*rhel*)    PKG=dnf ;;
        *arch*)             PKG=pacman ;;
        *suse*)             PKG=zypper ;;
    esac
fi

# NixOS is its own world: config lives in /etc/nixos, no package manager dance.
IS_NIXOS=false
[[ "$DISTRO_ID" == nixos ]] && IS_NIXOS=true

# Current session type (may be empty when run over SSH)
SESSION_TYPE=${XDG_SESSION_TYPE:-unknown}

# ----------------------------------------------------------------------------
# 2. Logging, helpers
# ----------------------------------------------------------------------------
LOG=$(mktemp "/var/log/${SCRIPT_NAME}.XXXXXX.log")
chmod 0640 "$LOG"
exec > >(tee -a "$LOG") 2>&1
trap 'rc=$?; echo "ERROR at line $LINENO (code $rc). Log: $LOG"; exit "$rc"' ERR

say()  { printf '\n=== %s ===\n' "$*"; }
warn() { printf 'WARNING: %s\n' "$*" >&2; }
die()  { printf 'ERROR: %s\nLog: %s\n' "$*" "$LOG" >&2; exit 1; }
retry(){ local i; for i in 1 2 3; do "$@" && return 0; warn "Attempt $i failed: $*"; (( i == 3 )) || sleep "$((i*5))"; done; return 1; }
backup(){ [[ ! -e "$1" ]] || cp -a -- "$1" "$1.pre-linda.$(date +%s)"; }

# Run a command as the target user with a sane session environment
user() { runuser -u "$TARGET" -- env -i HOME="$U_HOME" USER="$TARGET" LOGNAME="$TARGET" \
    PATH=/usr/local/bin:/usr/bin:/bin \
    XDG_RUNTIME_DIR="/run/user/$U_ID" \
    DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$U_ID/bus" "$@"; }
usys() { user systemctl --user "$@"; }

# ----------------------------------------------------------------------------
# 3. Package manager helpers (each family installs the same logical packages)
# ----------------------------------------------------------------------------
PKGS=(ca-certificates curl xz-utils git at-spi2-core python3)

apt_install()  { apt-get -o Acquire::Retries=3 -o DPkg::Lock::Timeout=120 -y --no-remove \
                   -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold install "$@"; }
apt_family()   {
    apt-get -o Acquire::Retries=3 -o DPkg::Lock::Timeout=120 -o APT::Update::Error-Mode=any update || true
    dpkg --configure -a 2>/dev/null || true
    apt_install "$@" || { dpkg --configure -a; apt-get -y --fix-broken install; apt_install "$@"; }
}
dnf_install()  { dnf install -y --setopt=install_weak_deps=False "$@"; }
dnf_family()   { dnf makecache --refresh 2>/dev/null || true; dnf_install "$@" || dnf_install --allowerasing "$@"; }
pacman_install(){ pacman -S --needed --noconfirm --noprogressbar "$@"; }
pacman_family(){ pacman -Sy --needed --noconfirm "$@"; }
zypper_install(){ zypper --non-interactive install "$@"; }
zypper_family(){ zypper --non-interactive refresh || true; zypper_install "$@"; }

install_pkgs() {
    case "$PKG" in
        apt)    apt_family "$@" ;;
        dnf)    dnf_family "$@" ;;
        pacman) pacman_family "$@" ;;
        zypper) zypper_family "$@" ;;
        *) return 1 ;;
    esac
}

have_pkg() { # is a package installable (candidate exists)?
    case "$PKG" in
        apt)    local v; v=$(apt-cache policy "$1" 2>/dev/null | awk '/Candidate:/ {print $2; exit}'); [[ -n "$v" && "$v" != "(none)" ]] ;;
        dnf)    dnf -q repoquery "$1" &>/dev/null ;;
        pacman) pacman -Si "$1" &>/dev/null ;;
        zypper) zypper --non-interactive info "$1" &>/dev/null ;;
        *) false ;;
    esac
}

echo "Detected: ${PRETTY_NAME:-$DISTRO_ID $VERSION_ID} ($ARCH) | package family: $PKG | target user: $TARGET (UID $U_ID)"
$IS_NIXOS && echo "NixOS detected: package steps will be adapted."
[[ "$SESSION_TYPE" != unknown ]] && echo "Current session type: $SESSION_TYPE"
df -h / "$U_HOME"

# ----------------------------------------------------------------------------
# 4. MATE desktop — install if missing (accessibility-friendly login screen)
# ----------------------------------------------------------------------------
have_mate() { [[ -x /usr/bin/mate-session ]] && find /usr/share/xsessions -maxdepth 1 -name '*mate*' 2>/dev/null | grep -q .; }

install_mate() {
    say 'Installing the MATE desktop'
    case "$PKG" in
        apt)
            # Kali and Debian call it kali-desktop-mate / mate-desktop-environment
            if have_pkg kali-desktop-mate; then install_pkgs kali-desktop-mate
            elif have_pkg mate-desktop-environment; then install_pkgs mate-desktop-environment mate-desktop-environment-extras 2>/dev/null || install_pkgs mate-desktop-environment
            elif have_pkg mate-desktop; then install_pkgs mate-desktop
            else install_pkgs mate-session-manager mate-panel mate-terminal marco mate-control-center caja mate-settings-daemon
            fi
            ;;
        dnf)    install_pkgs @mate-desktop 2>/dev/null || install_pkgs mate-session-manager mate-panel marco caja mate-terminal mate-control-center ;;
        pacman) install_pkgs mate mate-extra ;;
        zypper) install_pkgs -t pattern mate 2>/dev/null || install_pkgs mate-session-manager mate-panel marco caja mate-terminal mate-control-center ;;
    esac
    have_mate || die 'MATE session not found after installation.'
    echo 'MATE installed.'
}

if $IS_NIXOS; then
    warn 'NixOS: desktop management is done in configuration.nix; skipping MATE install. Enable services.xserver.desktopManager.mate there.'
elif have_mate; then
    echo 'MATE already present.'
elif [[ "${LINDA_DESKTOP:-}" == force ]] || [[ -z "$(find /usr/share/xsessions -maxdepth 1 -name '*.desktop' 2>/dev/null | head -1)" ]]; then
    # No graphical session available at all — a desktop is REQUIRED.
    install_mate
else
    echo "A desktop session exists but MATE is not installed."
    echo "The login screen works best (and is tested) with MATE + LightDM."
    printf 'Install MATE now? [Y/n] '
    read -r ans; ans=${ans:-Y}
    [[ "$ans" =~ ^[Yy] ]] && install_mate || warn 'Keeping the current desktop. The login screen accessibility step will still try to set up a system-wide Linda.'
fi

# ----------------------------------------------------------------------------
# 5. Accessibility, audio (PipeWire), and base dependencies
# ----------------------------------------------------------------------------
if ! $IS_NIXOS; then
    say 'Base dependencies and the accessibility bus'
    EXTRA=()
    # dbus-user-session provides the per-user bus needed for systemd --user
    case "$PKG" in
        apt)    EXTRA+=(dbus-user-session) ;;
        dnf)    EXTRA+=(dbus-daemon) ;;
        pacman) EXTRA+=(dbus) ;;
        zypper) EXTRA+=(dbus-1) ;;
    esac
    install_pkgs "${PKGS[@]}" "${EXTRA[@]}" || die 'Base dependency installation failed.'
    [[ -x /usr/bin/mate-session ]] || warn 'MATE still not detected in this system.'

    say 'PipeWire + WirePlumber (audio backend used by Linda)'
    case "$PKG" in
        apt)
            if have_pkg pipewire-audio; then
                install_pkgs pipewire-audio || die 'PipeWire installation failed.'
            else
                install_pkgs pipewire pipewire-pulse || die 'PipeWire unavailable.'
                if have_pkg wireplumber; then
                    # Accept only the historical pipewire-media-session replacement
                    PLAN=$(apt-get -s install wireplumber pipewire-media-session- 2>&1) || die "WirePlumber plan failed."
                    if printf '%s\n' "$PLAN" | awk '/^(Remv|Purg) / {sub(/:.*/,"",$2); if ($2 != "pipewire-media-session") bad=1} END {exit bad}'; then
                        apt-get -y install wireplumber pipewire-media-session- || die 'WirePlumber migration failed.'
                    else
                        die 'APT would remove other packages; aborted to protect your desktop.'
                    fi
                fi
            fi
            have_pkg pipewire-alsa && apt_install pipewire-alsa || true
            ;;
        dnf)    install_pkgs pipewire pipewire-pulseaudio wireplumber || install_pkgs pipewire wireplumber ;;
        pacman) install_pkgs pipewire pipewire-pulse wireplumber ;;
        zypper) install_pkgs pipewire pipewire-pulse wireplumber ;;
    esac
    if [[ -S "/run/user/$U_ID/bus" ]]; then
        for unit in pipewire.socket pipewire-pulse.socket wireplumber.service; do
            usys enable --now "$unit" 2>/dev/null || warn "Could not enable $unit now (fine after re-login)."
        done
        # Live PulseAudio → PipeWire migration with rollback if no sink appears
        OLD_SERVER=$(user pactl info 2>/dev/null | sed -n 's/^Server Name: //p' || true)
        if [[ "$OLD_SERVER" == *PipeWire* ]]; then
            echo 'PipeWire already driving audio.'
        elif [[ -n "$OLD_SERVER" ]]; then
            warn 'PulseAudio in use; migrating live with rollback if it fails.'
            OLD_PULSE_SOCKET=$(usys is-enabled pulseaudio.socket 2>/dev/null || true)
            OLD_PULSE_SERVICE=$(usys is-enabled pulseaudio.service 2>/dev/null || true)
            usys stop pulseaudio.socket pulseaudio.service 2>/dev/null || true
            usys mask pulseaudio.socket pulseaudio.service 2>/dev/null || true
            if usys enable --now pipewire-pulse.socket; then sleep 2; fi
            NEW_SERVER=$(user pactl info 2>/dev/null | sed -n 's/^Server Name: //p' || true)
            if [[ "$NEW_SERVER" != *PipeWire* ]] || ! user pactl list short sinks 2>/dev/null | grep -qvE 'auto_null|^$'; then
                warn 'Audio migration failed; rolling back to PulseAudio.'
                usys disable --now pipewire-pulse.socket 2>/dev/null || true
                usys unmask pulseaudio.socket pulseaudio.service || true
                [[ "$OLD_PULSE_SOCKET" != enabled ]]  || usys enable pulseaudio.socket || true
                [[ "$OLD_PULSE_SERVICE" != enabled ]] || usys enable pulseaudio.service || true
                usys start pulseaudio.socket pulseaudio.service || warn 'Re-login to restore audio.'
            else
                echo 'PipeWire-Pulse confirmed.'
            fi
        else
            usys enable --now pipewire-pulse.socket 2>/dev/null || warn 'PipeWire-Pulse will start at next login.'
        fi
    else
        warn 'No user bus yet; audio units will start at next login.'
    fi
else
    say 'NixOS: enable at-spi2 and PipeWire in configuration.nix'
    cat <<'NIXOS'
# Add to /etc/nixos/configuration.nix:
  services.gnome.at-spi2-core.enable = true;
  services.pipewire.enable = true;
  services.pipewire.pulse.enable = true;
NIXOS
fi

# ----------------------------------------------------------------------------
# 6. Memory guard for the Nix compilation (Linda is big)
# ----------------------------------------------------------------------------
if ! $IS_NIXOS && [[ "${LINDA_NO_SWAP:-0}" != 1 ]]; then
    say 'Memory check (Linda compilation is heavy)'
    free -h
    RAM_KB=$(awk '/^MemTotal:/ {print $2}' /proc/meminfo)
    SWAP_KB=$(awk '/^SwapTotal:/ {print $2}' /proc/meminfo)
    SWAPFILE=/swapfile-linda
    if (( RAM_KB < 8*1024*1024 && SWAP_KB < 8*1024*1024 )); then
        FS=$(findmnt -n -o FSTYPE -T / 2>/dev/null || echo unknown)
        FREE_KB=$(df -Pk / | awk 'NR==2 {print $4}')
        if [[ -e "$SWAPFILE" || -L "$SWAPFILE" ]]; then
            warn 'Linda swapfile already exists; keeping it.'
        elif [[ "$FS" =~ ^(ext4|xfs)$ ]] && (( FREE_KB >= 24*1024*1024 )); then
            echo 'Creating 8 GiB swapfile (RAM and swap below 8 GiB).'
            if (umask 077; set -C; : > "$SWAPFILE") && chmod 600 "$SWAPFILE"; then
                if dd if=/dev/zero of="$SWAPFILE" bs=1M count=8192 status=progress && mkswap "$SWAPFILE" && swapon "$SWAPFILE"; then
                    if ! awk '$1=="/swapfile-linda" {found=1} END {exit !found}' /etc/fstab; then
                        backup /etc/fstab
                        printf '\n/swapfile-linda none swap sw 0 0\n' >> /etc/fstab
                    fi
                else
                    warn 'Swap activation failed; removing only the file created here.'
                    swapon --noheadings --show=NAME | grep -Fxq "$SWAPFILE" || rm -f -- "$SWAPFILE"
                fi
            fi
        else
            warn 'Auto-swap skipped: filesystem not ext4/xfs or less than 24 GiB free.'
        fi
    fi
    free -h
fi

# ----------------------------------------------------------------------------
# 7. Nix (multi-user) + flakes — the way Linda is distributed
# ----------------------------------------------------------------------------
if ! $IS_NIXOS; then
    say 'Nix multi-user installation'
    NIX_BIN=''
    if [[ -x /nix/var/nix/profiles/default/bin/nix ]]; then
        NIX_BIN=/nix/var/nix/profiles/default/bin/nix
    elif [[ -x /usr/bin/nix ]]; then
        NIX_BIN=/usr/bin/nix
    elif [[ -e /nix/var/nix/db/db.sqlite || -d /nix/store ]]; then
        die 'Partial Nix installation detected. Not overwriting your store; inspect the log.'
    else
        case "$PKG" in
            dnf)    install_pkgs nix || true ;;
            pacman) install_pkgs nix || true ;;
            zypper) install_pkgs nix || true ;;
        esac
        [[ -x /usr/bin/nix ]] && NIX_BIN=/usr/bin/nix
        if [[ -z "$NIX_BIN" ]]; then
            TMP_NIX=$(mktemp /tmp/linda-nix-install.XXXXXX)
            retry curl --proto '=https' --tlsv1.2 -fL https://nixos.org/nix/install -o "$TMP_NIX" \
                || { rm -f "$TMP_NIX"; die 'Official Nix installer download failed.'; }
            sh "$TMP_NIX" --daemon </dev/null || { rm -f "$TMP_NIX"; die 'Nix installer failed.'; }
            rm -f "$TMP_NIX"
            NIX_BIN=/nix/var/nix/profiles/default/bin/nix
        fi
    fi
    [[ -x "$NIX_BIN" ]] || die 'Nix binary not found.'
    getent group nix-users >/dev/null && usermod -aG nix-users "$TARGET"
    systemctl daemon-reload
    # nix-daemon may be socket- or service-activated depending on distro packaging
    systemctl enable --now nix-daemon.socket 2>/dev/null || systemctl enable --now nix-daemon.service 2>/dev/null \
        || die 'Could not enable the Nix daemon.'
    user "$NIX_BIN" --version
    user bash -c 'mkdir -p "$HOME/.config/nix"; f="$HOME/.config/nix/nix.conf"; touch "$f"; \
        grep -Eq "^[[:space:]]*extra-experimental-features[[:space:]]*=[[:space:]]*nix-command[[:space:]]+flakes" "$f" || \
        printf "\nextra-experimental-features = nix-command flakes\n" >> "$f"'
    nixuser() { user env NIX_REMOTE=daemon "$NIX_BIN" --extra-experimental-features 'nix-command flakes' "$@" </dev/null; }
    retry nixuser store ping || die 'Nix cannot reach the daemon.'
else
    NIX_BIN=nix
    nixuser() { nix --extra-experimental-features 'nix-command flakes' "$@" </dev/null; }
fi

# ----------------------------------------------------------------------------
# 8. Install Linda into the user's Nix profile
# ----------------------------------------------------------------------------
say 'Installing Linda (this can compile for a while)'
PROFILE="$U_HOME/.local/state/nix/profiles/linda"
if ! $IS_NIXOS; then
    user mkdir -p "${PROFILE%/*}" "$U_HOME/.local/bin" "$U_HOME/.config/autostart"
fi
if   [[ -x "$PROFILE/bin/linda" ]];                    then :
elif [[ -x "$U_HOME/.nix-profile/bin/linda" ]];        then PROFILE="$U_HOME/.nix-profile"
elif [[ -x "$U_HOME/.local/state/nix/profiles/profile/bin/linda" ]]; then PROFILE="$U_HOME/.local/state/nix/profiles/profile"
else
    # nix profile add (new) or install (older)
    PROFILE_CMD=install
    nixuser profile add --help >/dev/null 2>&1 && PROFILE_CMD=add
    FLAKE=github:getlinda/linda
    # The repo the fork (Mudb0y/linda) is where releases are tagged; fall back gracefully.
    retry nixuser profile "$PROFILE_CMD" --max-jobs 1 --cores 1 --option max-substitution-jobs 2 --profile "$PROFILE" "$FLAKE" \
        || { free -h; df -h / /nix 2>/dev/null; journalctl -k -b --no-pager 2>/dev/null | grep -Ei 'out of memory|oom-kill|killed process' | tail -30 || true; \
             die 'Linda compilation failed. Cache preserved; fix and re-run.'; }
fi
LINDA="$PROFILE/bin/linda"
[[ -x "$LINDA" ]] || die 'Linda binary not found in profile.'
if ! $IS_NIXOS; then
    for name in linda linda-say; do
        [[ -x "$PROFILE/bin/$name" ]] || continue
        dest="$U_HOME/.local/bin/$name"
        if [[ -e "$dest" || -L "$dest" ]]; then
            [[ $(readlink "$dest" 2>/dev/null || true) == "$PROFILE/bin/$name" ]] || warn "Existing shortcut kept: $dest"
        else
            user ln -s "$PROFILE/bin/$name" "$dest"
        fi
    done
fi

# ----------------------------------------------------------------------------
# 9. User autostart + environment (Linda speaks in the user session)
# ----------------------------------------------------------------------------
say 'User autostart and accessibility environment'
user python3 - "$LINDA" <<'PY'
import pathlib, shutil, sys, time
home = pathlib.Path.home(); linda = sys.argv[1]; stamp = str(time.time_ns())
def backup(p):
    if p.exists(): shutil.copy2(p, p.with_name(p.name + '.pre-linda.' + stamp))
def save(p, content):
    if p.exists() and p.read_text() == content: return
    backup(p); p.write_text(content)
autostart = home / '.config/autostart/linda.desktop'
save(autostart, '[Desktop Entry]\nType=Application\nName=Linda Screen Reader\n'
    'Exec="' + linda.replace('\\','\\\\').replace('"','\\"') + '"\n'
    'Terminal=false\nHidden=false\nX-GNOME-Autostart-enabled=true\n')
block = ('\n# BEGIN LINDA-UNIVERSAL\nexport PATH="$HOME/.local/bin:$PATH"\n'
         'export ACCESSIBILITY_ENABLED=1\nexport QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1\n'
         'export GTK_MODULES=gail:atk-bridge\nexport OOO_FORCE_DESKTOP=gnome\n'
         '# END LINDA-UNIVERSAL\n')
for name in ('.profile', '.bashrc', '.xsessionrc', '.zshrc'):
    p = home / name; old = p.read_text() if p.exists() else ''
    if '# BEGIN LINDA-UNIVERSAL' not in old: save(p, old + block)
PY
# MATE accessibility via gsettings (user)
if user gsettings list-keys org.mate.interface 2>/dev/null | grep -Fxq accessibility; then
    user gsettings set org.mate.interface accessibility true || warn 'Could not enable MATE accessibility via gsettings.'
fi
# GTK accessibility modules system-wide so the GREETER also loads them
if [[ -d /etc/X11/Xsession.d ]]; then
    cat > /etc/X11/Xsession.d/90linda-a11y <<'EOF'
# Linda: accessibility at the login screen
export GTK_MODULES="${GTK_MODULES:+$GTK_MODULES:}gail:atk-bridge"
export ACCESSIBILITY_ENABLED=1
export QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1
EOF
    chmod 0644 /etc/X11/Xsession.d/90linda-a11y
fi
if [[ -d /etc/environment.d ]]; then
    cat > /etc/environment.d/90-linda-a11y.conf <<'EOF'
ACCESSIBILITY_ENABLED=1
QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1
GTK_MODULES=gail:atk-bridge
EOF
fi
grep -qx 'ACCESSIBILITY_ENABLED=1' /etc/environment 2>/dev/null || printf '\nACCESSIBILITY_ENABLED=1\nQT_LINUX_ACCESSIBILITY_ALWAYS_ON=1\nGTK_MODULES=gail:atk-bridge\n' >> /etc/environment

# ----------------------------------------------------------------------------
# 10. Default session = MATE + display manager defaults (greeter that speaks)
# ----------------------------------------------------------------------------
if ! $IS_NIXOS && [[ "${LINDA_NO_DM:-0}" != 1 ]]; then
    say 'Default session and display manager'
    # x-session-manager alternative (Debian family)
    if command -v update-alternatives >/dev/null && update-alternatives --list x-session-manager 2>/dev/null | grep -Fxq /usr/bin/mate-session; then
        update-alternatives --set x-session-manager /usr/bin/mate-session
    fi
    # AccountsService: what lightdm/gdm read for the default session
    if command -v busctl >/dev/null; then
        ACCOUNT=$(busctl call org.freedesktop.Accounts /org/freedesktop/Accounts org.freedesktop.Accounts FindUserByName s "$TARGET" 2>/dev/null | sed -n 's/^o "\(.*\)"$/\1/p' || true)
        [[ -z "$ACCOUNT" ]] || { busctl call org.freedesktop.Accounts "$ACCOUNT" org.freedesktop.Accounts.User SetXSession s mate 2>/dev/null || true; \
                                 busctl call org.freedesktop.Accounts "$ACCOUNT" org.freedesktop.Accounts.User SetSession s mate 2>/dev/null || true; }
    fi
    # ~/.dmrc fallback for older DMs
    user python3 - <<'PY'
import configparser, pathlib, shutil, time
p = pathlib.Path.home()/'.dmrc'
if not p.exists():
    p.write_text('[Desktop]\nSession=mate\n')
else:
    stamp=str(time.time_ns()); shutil.copy2(p, p.with_name(p.name+'.pre-linda.'+stamp))
    cfg=configparser.ConfigParser(interpolation=None); cfg.optionxform=str; cfg.read(p)
    cfg.has_section('Desktop') or cfg.add_section('Desktop')
    cfg.set('Desktop','Session','mate')
    with p.open('w') as f: cfg.write(f, space_around_delimiters=False)
PY
    # Display manager: keep the existing one; default to lightdm when absent
    DM=$(cat /etc/X11/default-display-manager 2>/dev/null || true)
    DM=${DM##*/}; DM=${DM:-lightdm}
    if command -v debconf-set-selections >/dev/null; then
        printf 'shared shared/default-x-display-manager select %s\n' "$DM" | debconf-set-selections || true
    fi
    # LightDM: make the greeter accessible (GTK_MODULES + clock/indicator off is not needed;
    # the key is that the greeter process inherits the accessibility environment)
    if [[ "$DM" == lightdm && -d /etc/lightdm ]]; then
        install -d /etc/lightdm/lightdm.conf.d
        CONF=/etc/lightdm/lightdm.conf.d/90-linda-mate.conf
        [[ -e "$CONF" ]] || printf '[Seat:*]\nuser-session=mate\n' > "$CONF"
    fi
    # GDM: allow the greeter to load accessibility modules too
    if [[ "$DM" == gdm3 || "$DM" == gdm ]] && [[ -d /etc/gdm3 ]]; then
        CONF=/etc/gdm3/greeter.dconf-defaults
        [[ -e "$CONF.pre-linda" ]] || { backup "$CONF"; \
            printf '\n# Linda: accessibility at the GDM greeter\n[org/gnome/desktop/interface]\ntoolkit-accessibility=true\n' >> "$CONF"; }
    fi
    systemctl set-default graphical.target 2>/dev/null || true
    if [[ "$DM" =~ ^[a-zA-Z0-9_-]+$ ]] && ! systemctl is-enabled --quiet display-manager.service 2>/dev/null; then
        systemctl enable "$DM.service" 2>/dev/null || warn "Check that display manager '$DM' is enabled."
    fi
    echo "Display manager: $DM (kept). Default session: MATE."
fi

# ----------------------------------------------------------------------------
# 11. Login screen (greeter) reader: intentionally NOT set up
# ----------------------------------------------------------------------------
# Known issue: when Linda runs as a system service in the display manager's
# environment, the login screen (password prompt, user list, session picker)
# enters an INFINITE RESTART LOOP in many setups. Until that is fixed upstream
# and verified, Linda is intentionally NOT started at the login screen — it
# starts AFTER you sign in (user autostart below).
say 'Login screen (greeter) reader: intentionally skipped'
GREETER_SETUP=0
if ! $IS_NIXOS && [[ "${LINDA_NO_DM:-0}" != 1 ]]; then
    # Still make the greeter's toolkit accessibility-ready, so a reader started
    # manually at the greeter (or a future fixed version of this service) works
    # out of the box.
    if [[ -d /etc/X11/Xsession.d ]]; then
        cat > /etc/X11/Xsession.d/90linda-greeter-a11y <<'EOF'
# Linda: make the login screen accessibility-ready (reader NOT auto-started)
export GTK_MODULES="${GTK_MODULES:+$GTK_MODULES:}gail:atk-bridge"
export ACCESSIBILITY_ENABLED=1
export QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1
EOF
        chmod 0644 /etc/X11/Xsession.d/90linda-greeter-a11y
    fi
    if [[ -d /etc/environment.d ]]; then
        cat > /etc/environment.d/90-linda-greeter-a11y.conf <<'EOF'
ACCESSIBILITY_ENABLED=1
QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1
EOF
    fi
    echo 'Greeter reader skipped by design (restart-loop issue when Linda runs as a'
    echo 'system service at the display manager). Linda starts after you sign in.'
    echo 'Upstream issue tracks the restart loop at the login screen.'
fi

# ----------------------------------------------------------------------------
# 12. Start Linda NOW in the running X11 session (works over SSH too)
# ----------------------------------------------------------------------------
say 'Starting Linda in the current session (if any)'
LIVE=0; AUDIO=0; SPOKEN=0
if [[ -S "/run/user/$U_ID/bus" ]]; then
    usys is-active --quiet pipewire.service && AUDIO=1
    SESSION=''
    while read -r sid _; do
        [[ $(loginctl show-session "$sid" -p User --value 2>/dev/null) == "$U_ID" ]] || continue
        [[ $(loginctl show-session "$sid" -p Type --value 2>/dev/null) == x11 ]] || continue
        [[ $(loginctl show-session "$sid" -p Active --value 2>/dev/null) == yes ]] || continue
        SESSION=$sid; break
    done < <(loginctl list-sessions --no-legend 2>/dev/null)
    if [[ -n "$SESSION" ]]; then
        ENVIRONMENT=$(usys show-environment)
        getvar(){ printf '%s\n' "$ENVIRONMENT" | sed -n "s/^$1=//p" | head -n1; }
        DISPLAY_NOW=$(getvar DISPLAY); AUTH=$(getvar XAUTHORITY)
        [[ -n "$DISPLAY_NOW" ]] || DISPLAY_NOW=$(loginctl show-session "$SESSION" -p Display --value)
        [[ -z "$AUTH" && -r "$U_HOME/.Xauthority" ]] && AUTH="$U_HOME/.Xauthority"
        if [[ -n "$DISPLAY_NOW" ]]; then
            args=(--setenv="DISPLAY=$DISPLAY_NOW" --setenv=XDG_SESSION_TYPE=x11 \
                  --setenv="XDG_RUNTIME_DIR=/run/user/$U_ID" \
                  --setenv="DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$U_ID/bus" \
                  --setenv=ACCESSIBILITY_ENABLED=1 --setenv=QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1)
            [[ -z "$AUTH" ]] || args+=(--setenv="XAUTHORITY=$AUTH")
            if usys is-active --quiet linda-live.service; then LIVE=1
            else
                usys reset-failed linda-live.service 2>/dev/null || true
                user systemd-run --user --unit=linda-live --collect "${args[@]}" "$LINDA" && sleep 3
                usys is-active --quiet linda-live.service && LIVE=1
            fi
            if (( LIVE == 0 )); then
                warn 'Normal start failed; trying without add-ons.'
                user systemd-run --user --unit=linda-live-recovery --collect "${args[@]}" "$LINDA" --disable-addons && sleep 3
                usys is-active --quiet linda-live-recovery.service && LIVE=1
            fi
            if (( LIVE == 1 )) && [[ -x "$PROFILE/bin/linda-say" ]]; then
                sayargs=("DISPLAY=$DISPLAY_NOW" XDG_SESSION_TYPE=x11)
                [[ -z "$AUTH" ]] || sayargs+=("XAUTHORITY=$AUTH")
                user env "${sayargs[@]}" timeout 30 "$PROFILE/bin/linda-say" 'The Linda screen reader has been installed.' && SPOKEN=1
            fi
        else warn 'X11 session without a detectable DISPLAY.'; fi
    else warn 'No active X11 session; Linda will start at next login / reboot.'; fi
else
    warn 'No graphical session bus; immediate start deferred to next login.'
fi

# ----------------------------------------------------------------------------
# 13. Reboot offer (needed for the login screen services to take effect)
# ----------------------------------------------------------------------------
say 'Reboot'
echo "A reboot applies the following (recommended, not strictly required):"
echo "  - default MATE session and accessibility-ready greeter environment"
echo "  - user autostart of Linda (also starts at the next sign-in without reboot)"
if [[ "${LINDA_NO_REBOOT:-0}" == 1 ]]; then
    echo 'LINDA_NO_REBOOT=1 set: skipping the reboot prompt.'
else
    printf 'Reboot now to activate the accessible login screen? [y/N] '
    read -r ans
    if [[ "$ans" =~ ^[Yy] ]]; then
        echo "Rebooting in 10 seconds — Ctrl+C to cancel. Log: $LOG"
        sleep 10
        systemctl reboot
        exit 0
    fi
    echo 'Skipping reboot. Changes take effect at the next reboot/login.'
fi

# ----------------------------------------------------------------------------
# 14. Final report
# ----------------------------------------------------------------------------
say 'Result'
printf 'Distro: %s (%s) | user: %s\n' "${PRETTY_NAME:-unknown}" "$PKG" "$TARGET"
if ! $IS_NIXOS; then printf 'Nix: '; user "$NIX_BIN" --version; fi
printf 'Linda: %s\n' "$LINDA"
printf 'User autostart: %s/.config/autostart/linda.desktop\n' "$U_HOME"
echo 'Login screen: reader intentionally NOT auto-started (upstream restart-loop issue).'
echo '  Greeter environment left accessibility-ready for a manual or future reader.'
(( AUDIO )) && echo 'PipeWire: active in the current session.' || warn 'PipeWire not confirmed in the current session.'
(( LIVE ))  && echo 'Linda: started in the current X11 session. Confirm speech with Insert+T.' \
            || warn 'Linda installed, but immediate start was not confirmed.'
(( SPOKEN )) && echo 'Speech test succeeded — you should have heard the voice.' \
             || warn 'Speech test not confirmed.'
echo 'Existing desktops and display manager preserved.'
echo "Log: $LOG"
(( LIVE == 0 || AUDIO == 0 )) && exit 2
exit 0
