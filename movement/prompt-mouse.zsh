##- Directory clicks in the active Zsh prompt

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
    [[ -d $REPLY ]]
}

function _movement_map_links() {
    emulate -L zsh
    setopt extendedglob
    local -i row=$1 column end
    shift
    local text before name url REPLY
    local open=$'\e]8;;' st=$'\e\\' close=$'\e]8;;\e\\'
    local sgr=$'\e\[''[0-9;]#m'
    typeset -gA _movement_click_paths
    typeset -gi _movement_prompt_columns=$COLUMNS _movement_prompt_lines=$LINES
    for text; do
        (( ++row ))
        column=4
        while [[ $text == *"$open"*"$st"*"$close"* ]]; do
            before=${text%%"$open"*}
            text=${text#*"$open"}
            url=${text%%"$st"*}
            text=${text#*"$st"}
            name=${text%%"$close"*}
            text=${text#*"$close"}
            before=${before//${~sgr}/}
            name=${name//${~sgr}/}
            (( column += ${(m)#before}, end = column + ${(m)#name} ))
            if _movement_link_path "$url" && (( end <= COLUMNS + 1 )); then
                for (( ; column < end; ++column )); do
                    _movement_click_paths[$row,$column]=$REPLY
                done
            fi
            column=$end
        done
    done
    typeset -gi _movement_click_rows=$row
}

function _movement_enable_mouse() {
    (( ${#_movement_click_paths} )) || return 0
    typeset -g _movement_mouse_active=1
    print -rn -- $'\e[?1000h\e[?1006h' >/dev/tty
}

function _movement_disable_mouse() {
    [[ -n $_movement_mouse_active ]] || return 0
    unset _movement_mouse_active _movement_mouse_press
    print -rn -- $'\e[?1006l\e[?1000l' >/dev/tty
}

function _movement_read_mouse_reply() {
    local terminators=$1 char
    REPLY=
    while (( ${#REPLY} < 20 )) && IFS= read -rsk 1 -t 0.10 char; do
        REPLY+=$char
        [[ $terminators == *"$char"* ]] && return 0
    done
    return 1
}

function _movement_click() {
    emulate -L zsh
    local REPLY match mbegin mend MATCH MBEGIN MEND
    local -i x y row
    _movement_read_mouse_reply Mm || return 0
    [[ -n $_movement_mouse_active && -z $BUFFER ]] || return 0
    (( COLUMNS == _movement_prompt_columns && LINES == _movement_prompt_lines )) || return 0
    [[ $REPLY =~ '^0;([0-9]{1,5});([0-9]{1,5})([Mm])$' ]] || return 0
    x=$(( 10#$match[1] ))
    y=$(( 10#$match[2] ))
    if [[ $match[3] == M ]]; then
        typeset -g _movement_mouse_press="$x,$y"
        return 0
    fi
    [[ $_movement_mouse_press == "$x,$y" ]] || return 0
    unset _movement_mouse_press

    # With an empty edit buffer the cursor is on the input row just below the listing.
    print -rn -- $'\e[6n' >/dev/tty
    _movement_read_mouse_reply R || return 0
    [[ $REPLY =~ $'^\e\\[([0-9]{1,5});[0-9]{1,5}R$' ]] || return 0
    row=$(( y - 10#$match[1] + _movement_click_rows + 1 ))
    local path=${_movement_click_paths[$row,$x]}
    [[ -n $path && -d $path ]] || return 0
    BUFFER="go -- ${(q)path}"
    zle .accept-line
}

autoload -Uz add-zle-hook-widget
add-zle-hook-widget line-init _movement_enable_mouse
add-zle-hook-widget line-finish _movement_disable_mouse
zle -N _movement_click
for _movement_keymap in emacs viins vicmd; do
    bindkey -M "$_movement_keymap" $'\e[<' _movement_click
done
unset _movement_keymap
