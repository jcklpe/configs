#!/bin/bash
##- Install stuff through brew (idempotent - skips already installed packages)

source "${CONFIGS}/install-script/functions/detect-os.sh"

# Brew is not used on NixOS - packages are managed by nix
if [ "${OS_TYPE}" = "nixos" ]; then
    echo "NixOS detected - skipping brew installs"
    return 0 2>/dev/null || exit 0
fi

# Helper function to install package only if not already installed
brew_install_if_needed() {
    if brew list "$1" &>/dev/null; then
        echo_skip "✓ $1 already installed, skipping"
    else
        echo "Installing $1..."
        brew install "$1"
    fi
}

# Helper function to install cask only if not already installed
# Optional second arg: app path to check (e.g. "/Applications/Google Chrome.app")
# This handles apps installed outside of brew (e.g. direct download)
brew_cask_install_if_needed() {
    local cask="$1"
    local app_path="$2"
    if brew list --cask "$cask" &>/dev/null; then
        echo_skip "✓ $cask already installed (brew), skipping"
    elif [ -n "$app_path" ] && [ -d "$app_path" ]; then
        echo_skip "✓ $cask already installed (found at $app_path), skipping"
    else
        echo "Installing $cask..."
        brew install --cask "$cask"
    fi
}

##- CLI tools not in Fedora default repos (brew everywhere)
brew_install_if_needed eza
brew_install_if_needed jump
brew_install_if_needed fnm
brew_install_if_needed jq
brew_install_if_needed python
# uv: selected Agent Hands capabilities own independent Python environments.
brew_install_if_needed uv
# infisical: Agent Hands' setup-credentials reads service keys from Infisical through its official CLI.
brew_install_if_needed infisical/get-cli/infisical
# yazi: terminal file manager with previews. fd, ripgrep, fzf and zoxide power its search
# and jumps; resvg draws SVGs; chafa draws images as text when the terminal can't show them;
# glow renders Markdown previews.
brew_install_if_needed yazi
brew_install_if_needed glow
brew_install_if_needed fd
brew_install_if_needed ripgrep
brew_install_if_needed fzf
brew_install_if_needed zoxide
brew_install_if_needed resvg
brew_install_if_needed chafa
# trash: on Fedora, trash-cli is installed via dnf instead
if [ "${OS_TYPE}" != "fedora" ]; then
    brew_install_if_needed trash
fi

##- CLI tools available in Fedora default repos (use dnf on Fedora, brew elsewhere)
if [ "${OS_TYPE}" != "fedora" ]; then
    brew_install_if_needed gcc
    brew_install_if_needed mc
    # Yazi previews: video thumbnails, archives, PDFs and other image formats.
    brew_install_if_needed ffmpeg
    brew_install_if_needed sevenzip
    brew_install_if_needed poppler
    brew_install_if_needed imagemagick
    brew_install_if_needed micro
    # lifeos resume render pipeline (Markdown -> themed PDF): pandoc + weasyprint.
    brew_install_if_needed pandoc
    brew_install_if_needed weasyprint
fi

# zsh: not needed on mac (pre-installed), not needed on Fedora (dnf handles it)
if [ "${OS_TYPE}" != "mac" ] && [ "${OS_TYPE}" != "fedora" ]; then
    brew_install_if_needed zsh
fi

##- Mac-only packages (casks are macOS-only)
if [ "${OS_TYPE}" = "mac" ]; then
    brew_cask_install_if_needed wezterm "/Applications/WezTerm.app"
    brew_cask_install_if_needed tabby "/Applications/Tabby.app"
    brew_cask_install_if_needed visual-studio-code "/Applications/Visual Studio Code.app"
    brew_cask_install_if_needed google-chrome "/Applications/Google Chrome.app"
    brew_cask_install_if_needed vlc "/Applications/VLC.app"
    brew_cask_install_if_needed typora "/Applications/Typora.app"
fi
