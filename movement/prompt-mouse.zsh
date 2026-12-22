##- Directory hover and clicks in the active Zsh prompt

typeset -g _movement_hint_marker=$'\x1f'
# Terminal replies such as the cursor position take a network round trip over SSH.
typeset -g _movement_reply_timeout=0.10
typeset -gi _movement_reply_attempts=16
if [[ -n $SSH_CONNECTION ]]; then
    _movement_reply_timeout=0.50
    _movement_reply_attempts=64
fi

function _movement_strip_links() {
    emulate -L zsh
    setopt extendedglob
    local osc8=$'\e]8;;''[^[:cntrl:]]#'$'\e\\'
    print -r -- "${1//${~osc8}/}"
}

function _movement_link_path() {
    local url=$1 rest prefix byte hex
    [[ $url == file:///* ]] || return 1
    rest=${url#file://}
    REPLY=
    while [[ $rest == *%[[:xdigit:]][[:xdigit:]]* ]]; do
        prefix=${rest%%\%[[:xdigit:]][[:xdigit:]]*}
        rest=${rest#"$prefix"%}
        hex=${rest[1,2]}
        [[ $hex != 00 ]] || return 1
        printf -v byte '%b' "\\x$hex"
        REPLY+=$prefix$byte
        rest=${rest[3,-1]}
    done
    REPLY+=$rest
    # Directories are always clickable; files only when an add-on defines _movement_file_click.
    [[ -d $REPLY ]] || { [[ -f $REPLY ]] && (( ${+functions[_movement_file_click]} )) }
}

function _movement_map_links() {
    emulate -L zsh
    setopt extendedglob
    local -i row=$1 column end
    shift
    local text before name url target plain_before plain_name marked batch
    local open=$'\e]8;;' st=$'\e\\' close=$'\e]8;;\e\\'
    local sgr=$'\e\[''[0-9;]#m'
    typeset -gA _movement_click_paths _movement_click_targets
    typeset -gi _movement_prompt_columns=$COLUMNS _movement_prompt_lines=$LINES
    for text; do
        (( ++row ))
        column=4
        marked=
        while [[ $text == *"$open"*"$st"*"$close"* ]]; do
            before=${text%%"$open"*}
            text=${text#*"$open"}
            url=${text%%"$st"*}
            text=${text#*"$st"}
            name=${text%%"$close"*}
            text=${text#*"$close"}
            plain_before=${before//${~sgr}/}
            plain_name=${name//${~sgr}/}
            (( column += ${(m)#plain_before}, end = column + ${(m)#plain_name} ))
            marked+=$before
            if _movement_link_path "$url" && (( end <= COLUMNS + 1 )); then
                target=$row,$column
                _movement_click_paths[$target]=$REPLY
                marked+="$_movement_hint_marker$target$_movement_hint_marker$name$_movement_hint_marker/$target$_movement_hint_marker"
                for (( ; column < end; ++column )); do
                    _movement_click_targets[$row,$column]=$target
                done
            else
                marked+=$name
            fi
            column=$end
        done
        batch+=$marked$text$'\n'
    done
    typeset -gi _movement_click_rows=$row
    REPLY=${batch%$'\n'}
}

function _movement_show_hover() {
    emulate -L zsh
    setopt extendedglob
    local target=$1 listing=$_movement_listing_template marker=$_movement_hint_marker
    local tags=$marker'[/0-9,]#'$marker
    unset _movement_parent_icon
    if [[ $target == parent ]]; then
        typeset -g _movement_parent_icon='%S↑%s'
    elif [[ -n $target ]]; then
        listing=${listing//"$marker$target$marker"/%S}
        listing=${listing//"$marker/$target$marker"/%s}
    fi
    typeset -g _movement_hover_target=$target _movement_prompt_listing=${listing//${~tags}/}
}

function _movement_enable_mouse() {
    [[ -o interactive && -w /dev/tty ]] || return 0
    typeset -g _movement_mouse_active=1
    unset _movement_parent_column _movement_parent_offset
    typeset -gi _movement_mouse_columns=$COLUMNS _movement_mouse_lines=$LINES
    print -rn -- $'\e[?1003h\e[?1006h' >/dev/tty
}

function _movement_disable_mouse() {
    [[ -n $_movement_mouse_active ]] || return 0
    unset _movement_mouse_active _movement_mouse_press _movement_mouse_input_row
    print -rn -- $'\e[?1006l\e[?1003l' >/dev/tty
}

function _movement_clear_hover_for_input() {
    [[ -n $_movement_hover_target && -n $BUFFER ]] || return 0
    _movement_show_hover ''
    zle reset-prompt
}

function _movement_read_mouse_reply() {
    local terminators=$1 char
    REPLY=
    while (( ${#REPLY} < 20 )) && IFS= read -rsk 1 -t $_movement_reply_timeout char; do
        REPLY+=$char
        [[ $terminators == *"$char"* ]] && return 0
    done
    return 1
}

function _movement_read_input_row() {
    local -i attempt
    # Motion reports can already be queued ahead of the cursor-position reply.
    print -rn -- $'\e[6n' >/dev/tty
    for (( attempt=0; attempt < _movement_reply_attempts; ++attempt )); do
        _movement_read_mouse_reply RMm || return 1
        if [[ $REPLY =~ $'^\e\\[([0-9]{1,5});[0-9]{1,5}R$' ]]; then
            typeset -gi _movement_mouse_input_row=$(( 10#$match[1] ))
            return 0
        fi
    done
    return 1
}

function _movement_find_parent() {
    emulate -L zsh
    setopt extendedglob
    local rendered=$(print -rnP -- "$PROMPT")
    local csi=$'\e\[''[0-9;?]#[[:alpha:]]' line before
    local -a rows
    local -i index
    rows=("${(@f)rendered}")
    for (( index=1; index <= $#rows; ++index )); do
        line=${rows[index]//${~csi}/}
        [[ $line == *'┌─'*' ↑ '* ]] || continue
        before=${line%%' ↑ '*}
        typeset -gi _movement_parent_column=$(( ${(m)#before} + 2 ))
        typeset -gi _movement_parent_offset=$(( $#rows - index ))
        return
    done
    typeset -gi _movement_parent_column=0
}

function _movement_mouse_event() {
    emulate -L zsh
    local REPLY match mbegin mend MATCH MBEGIN MEND
    local -i x y row button
    _movement_read_mouse_reply Mm || return 0
    [[ -n $_movement_mouse_active ]] || return 0
    if (( COLUMNS != _movement_mouse_columns || LINES != _movement_mouse_lines )); then
        _movement_mouse_columns=$COLUMNS
        _movement_mouse_lines=$LINES
        unset _movement_parent_column _movement_parent_offset _movement_mouse_input_row _movement_mouse_press
    fi
    if [[ -n $BUFFER ]]; then
        unset _movement_mouse_press _movement_mouse_input_row
        if [[ -n $_movement_hover_target ]]; then
            _movement_show_hover ''
            zle reset-prompt
        fi
        return 0
    fi
    [[ $REPLY =~ '^(0|35);([0-9]{1,5});([0-9]{1,5})([Mm])$' ]] || return 0
    button=$(( 10#$match[1] ))
    x=$(( 10#$match[2] ))
    y=$(( 10#$match[3] ))
    if (( button == 0 )) && [[ $match[4] == M ]]; then
        typeset -g _movement_mouse_press="$x,$y"
        return 0
    fi
    if (( button == 0 )); then
        [[ $_movement_mouse_press == "$x,$y" ]] || return 0
        unset _movement_mouse_press _movement_mouse_input_row
    fi

    # With an empty edit buffer the cursor is on the input row just below the listing.
    (( _movement_mouse_input_row )) || _movement_read_input_row || return 0
    row=$(( y - _movement_mouse_input_row + _movement_click_rows + 1 ))
    local target
    (( ${+_movement_parent_column} )) || _movement_find_parent
    if (( x == _movement_parent_column && y == _movement_mouse_input_row - _movement_parent_offset )); then
        target=parent
    elif (( COLUMNS == _movement_prompt_columns && LINES == _movement_prompt_lines )); then
        target=${_movement_click_targets[$row,$x]}
    fi
    if (( button == 35 )); then
        if [[ $target != $_movement_hover_target ]]; then
            _movement_show_hover "$target"
            zle reset-prompt
        fi
        return 0
    fi

    [[ -n $target ]] || return 0
    if [[ $target == parent ]]; then
        BUFFER=up
        zle .accept-line
        return 0
    fi
    local click_path=${_movement_click_paths[$target]}
    if [[ -n $click_path && -d $click_path ]]; then
        BUFFER="go -- ${(q)click_path}"
    elif [[ -n $click_path && -f $click_path ]] && (( ${+functions[_movement_file_click]} )); then
        # The add-on sets REPLY to the command line to run for this file.
        _movement_file_click "$click_path" || return 0
        BUFFER=$REPLY
    else
        return 0
    fi
    zle .accept-line
}

autoload -Uz add-zle-hook-widget
add-zle-hook-widget line-init _movement_enable_mouse
add-zle-hook-widget line-finish _movement_disable_mouse
add-zle-hook-widget line-pre-redraw _movement_clear_hover_for_input
zle -N _movement_mouse_event
for _movement_keymap in emacs viins vicmd; do
    bindkey -M "$_movement_keymap" $'\e[<' _movement_mouse_event
done
unset _movement_keymap
