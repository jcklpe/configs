##- Custom ZSH Prompt

source  ${PLUGINS}/powerlevel10k/powerlevel10k.zsh-theme

ZSH_THEME="powerlevel10k/powerlevel10k"

POWERLEVEL9K_COMMAND_EXECUTION_TIME_THRESHOLD=1
# Over SSH the ssh icon and OS icon share one segment; locally the ssh segment is hidden.
POWERLEVEL9K_LEFT_PROMPT_ELEMENTS=(ssh os_icon_joined root_indicator dir_writable dir)
POWERLEVEL9K_RIGHT_PROMPT_ELEMENTS=(status vcs newline)
POWERLEVEL9K_PROMPT_ON_NEWLINE=true
POWERLEVEL9K_PROMPT_ADD_NEWLINE=true
POWERLEVEL9K_MULTILINE_FIRST_PROMPT_PREFIX="%F{green}┌─%f"
POWERLEVEL9K_MULTILINE_LAST_PROMPT_PREFIX='${_movement_prompt_listing}%F{green}└─➤ %f'
POWERLEVEL9K_DIR_BOLD=true
# FiraCode Nerd Font Mono draws icons one cell wide, so skip p10k's padding space after them.
POWERLEVEL9K_ICON_PADDING=none
POWERLEVEL9K_DIR_VISUAL_IDENTIFIER_EXPANSION='${P9K_VISUAL_IDENTIFIER} ${_movement_parent_icon-↑}'

source "${${(%):-%x}:A:h:h}/movement/prompt-mouse.zsh"
# Clicking a file name in a listing opens it in Yazi.
source "${${(%):-%x}:A:h:h}/yazi/peek/peek.zsh"

function _movement_clear_prompt_listing() {
    unset _movement_prompt_listing _movement_click_paths _movement_click_rows _movement_prompt_columns _movement_prompt_lines
    unset _movement_listing_template _movement_hover_target _movement_click_targets
    unset _movement_parent_icon
}

function _movement_prompt_list() {
    if [[ ! -o interactive || ! -t 0 || ! -t 1 ]]; then
        _movement_list "$@"
        return
    fi

    local _movement_prompt_width=$(( COLUMNS > 3 ? COLUMNS - 3 : 1 ))
    local _movement_prompt_color=always listing formatted REPLY
    local -i list_status num_queued
    local -a listing_rows queued_rows
    [[ -v NO_COLOR ]] && _movement_prompt_color=never
    listing=$(_movement_list "$@")
    list_status=$?
    [[ -n $listing ]] || return $list_status

    # Leave tall listings in scrollback so ZLE can fit the editable prompt on screen.
    listing_rows=("${(@f)listing}")
    queued_rows=("${(@f)${_movement_prompt_listing%$'\n'}}")
    [[ -n $_movement_prompt_listing ]] && num_queued=$#queued_rows
    if (( $#listing_rows + num_queued + 3 >= LINES )); then
        print -r -- "$(_movement_strip_links "$listing")"
        return $list_status
    fi

    _movement_map_links "$num_queued" "${listing_rows[@]}"
    # Quote literal prompt escapes and mark terminal styles as zero-width for ZLE.
    formatted=$(printf '%s\n' "$REPLY" | command sed -E \
        -e 's/%/%%/g' -e $'s/(\e\\[[0-9;]*m)/%{\\1%}/g' -e 's/^/%F{green}│%f  /')
    typeset -g _movement_listing_template="${_movement_listing_template-}$formatted"$'\n'
    _movement_show_hover ''
    return $list_status
}

autoload -Uz add-zsh-hook
add-zsh-hook preexec _movement_clear_prompt_listing


POWERLEVEL9K_STATUS_VERBOSE=true
POWERLEVEL9K_STATUS_CROSS=true
POWERLEVEL9K_STATUS_OK=false
POWERLEVEL9K_STATUS_OK_PIPE=false

DEFAULT_FOREGROUND=004 DEFAULT_BACKGROUND=235
DEFAULT_COLOR=$DEFAULT_FOREGROUND

POWERLEVEL9K_VCS_CLEAN_BACKGROUND="green"
POWERLEVEL9K_VCS_CLEAN_FOREGROUND="$DEFAULT_BACKGROUND"
POWERLEVEL9K_VCS_MODIFIED_BACKGROUND="yellow"
POWERLEVEL9K_VCS_MODIFIED_FOREGROUND="$DEFAULT_BACKGROUND"
POWERLEVEL9K_VCS_UNTRACKED_BACKGROUND="red"
POWERLEVEL9K_VCS_UNTRACKED_FOREGROUND="$DEFAULT_BACKGROUND"

POWERLEVEL9K_DIR_HOME_BACKGROUND="$DEFAULT_FOREGROUND"
POWERLEVEL9K_DIR_HOME_FOREGROUND="$DEFAULT_BACKGROUND"
POWERLEVEL9K_DIR_HOME_SUBFOLDER_BACKGROUND="$DEFAULT_FOREGROUND"
POWERLEVEL9K_DIR_HOME_SUBFOLDER_FOREGROUND="$DEFAULT_BACKGROUND"
POWERLEVEL9K_DIR_DEFAULT_BACKGROUND="$DEFAULT_FOREGROUND"
POWERLEVEL9K_DIR_DEFAULT_FOREGROUND="$DEFAULT_BACKGROUND"
POWERLEVEL9K_DIR_WRITABLE_FORBIDDEN_BACKGROUND="$DEFAULT_FOREGROUND"
POWERLEVEL9K_DIR_WRITABLE_FORBIDDEN_FOREGROUND="$DEFAULT_BACKGROUND"

POWERLEVEL9K_STATUS_ERROR_FOREGROUND="red"
POWERLEVEL9K_STATUS_ERROR_BACKGROUND="$(( $DEFAULT_BACKGROUND + 2 ))"

POWERLEVEL9K_HISTORY_FOREGROUND="$DEFAULT_FOREGROUND"

#Icon config
POWERLEVEL9K_SUB_ICON='\UF07C'
POWERLEVEL9K_FOLDER_ICON='\UF07B'
POWERLEVEL9K_LEFT_SEGMENT_SEPARATOR='\UE0BC'
POWERLEVEL9K_LEFT_SUBSEGMENT_SEPARATOR="%F{$(( $DEFAULT_BACKGROUND - 2 ))}|%f"
POWERLEVEL9K_RIGHT_SEGMENT_SEPARATOR='\UE0BA'
POWERLEVEL9K_RIGHT_SUBSEGMENT_SEPARATOR="%F{$(( $DEFAULT_BACKGROUND - 2 ))}|%f"

COMPLETION_WAITING_DOTS="true"
