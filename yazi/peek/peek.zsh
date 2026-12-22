##- peek: click a file in an lk or go listing to open it in Yazi
# Yazi opens with the file selected and its preview showing. q quits into the folder
# Yazi was showing (like y); Q quits back to where you were. Either way the folder is
# listed again, so you can click the next file.
# Loaded by zsh/prompt.zsh; movement/prompt-mouse.zsh calls _movement_file_click.

# peek FILE: open Yazi on FILE, then list the folder you end up in.
function peek() {
    local file=${1:A} start=$PWD
    y -- "$file"
    # y already lists the new folder when Yazi quit somewhere else.
    [[ $PWD == "$start" ]] || return 0
    if [[ ${file:h} == "$PWD" ]]; then
        lk
    else
        lk "${file:h}"
    fi
}

# Set REPLY to the command line the prompt runs for a clicked file.
function _movement_file_click() {
    (( ${+commands[yazi]} )) || return 1
    REPLY="peek ${(q)1}"
}
