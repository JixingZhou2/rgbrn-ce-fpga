# resolve_tools.sh - tool lookup and helpers shared by the bash wrappers of 4_fpga.  Source it, do not run it.
#
#   Vivado  -v first, then VIVADO, CF_VIVADO, HWAXI_VIVADO, then vivado on PATH.  A value may be the vivado launcher,
#           the install directory (.../2025.2/Vivado) or its bin folder.  A -v value that does not resolve is an error;
#           a variable that is set but does not resolve is reported and skipped.
#   Python  RGBRN_PYTHON, CF_PYTHON, HWAXI_PYTHON (a set variable must name a file), then python3 / python on PATH,
#           skipping the Microsoft Store alias below WindowsApps.
# The Windows counterpart is tools/resolve_tools.ps1.

# $1 with '/' separators on Windows bash (Git Bash, MSYS, Cygwin), where a value may be written C:\Xilinx\...; the
# tests below split a path at '/'
rgbrn_slashes() {
    case "${OSTYPE:-}" in
        msys*|cygwin*) printf '%s\n' "${1//\\//}" ;;
        *) printf '%s\n' "$1" ;;
    esac
}

# absolute path of $1, taken from the current directory; "." and ".." are resolved
rgbrn_abs() {
    local path drive="" part
    path="$(rgbrn_slashes "$1")"
    case "$path" in
        /*|[A-Za-z]:*) ;;
        *) path="$PWD/$path" ;;
    esac
    case "$path" in
        [A-Za-z]:*) drive="${path:0:2}"; path="${path:2}" ;;
    esac
    local -a segments=() parts=()
    IFS='/' read -r -a segments <<< "$path"
    for part in ${segments[@]+"${segments[@]}"}; do
        case "$part" in
            ''|.) ;;
            ..) if [[ ${#parts[@]} -gt 0 ]]; then unset "parts[$((${#parts[@]} - 1))]"; fi ;;
            *) parts+=("$part") ;;
        esac
    done
    local IFS='/'
    printf '%s/%s\n' "$drive" "${parts[*]-}"
}

# the launcher named by $1 (a file, an install directory or its bin folder); returns 1 when there is none
rgbrn_find_vivado() {
    local value folder name
    value="$(rgbrn_slashes "$1")"
    value="${value%/}"
    [[ -n "$value" ]] || return 1
    if [[ -f "$value" ]]; then
        case "${value##*/}" in
            vivado|vivado.bat|vivado.exe) rgbrn_abs "$value"; return 0 ;;
            *) return 1 ;;
        esac
    fi
    local -a folders=("$value/bin")
    if [[ "${value##*/}" == "bin" ]]; then folders+=("$value"); fi
    for folder in "${folders[@]}"; do
        for name in vivado vivado.bat; do
            if [[ -f "$folder/$name" ]]; then rgbrn_abs "$folder/$name"; return 0; fi
        done
    done
    return 1
}

# $1 = -v value (may be empty), $2 = calling script; prints the launcher, or nothing when none is configured or on PATH
rgbrn_resolve_vivado() {
    local explicit="$1" name value found
    if [[ -n "$explicit" ]]; then
        if ! found="$(rgbrn_find_vivado "$explicit")"; then
            echo "$2: Vivado executable not found: $explicit (-v takes the vivado launcher, the install directory or its bin folder)" >&2
            return 1
        fi
        printf '%s\n' "$found"
        return 0
    fi
    for name in VIVADO CF_VIVADO HWAXI_VIVADO; do
        value="${!name:-}"
        [[ -n "$value" ]] || continue
        if found="$(rgbrn_find_vivado "$value")"; then printf '%s\n' "$found"; return 0; fi
        echo "WARNING: $name is set to '$value', which is neither a Vivado launcher nor an install directory; it is ignored" >&2
    done
    found="$(command -v vivado || true)"
    if [[ -n "$found" ]]; then rgbrn_abs "$found"; fi
    return 0
}

# prints the interpreter, or nothing when no variable is set and PATH holds none; returns 1 for a bad variable
rgbrn_resolve_python() {
    local name value found
    for name in RGBRN_PYTHON CF_PYTHON HWAXI_PYTHON; do
        value="${!name:-}"
        [[ -n "$value" ]] || continue
        if [[ ! -f "$value" ]]; then echo "$name does not point at a file: $value" >&2; return 1; fi
        rgbrn_abs "$value"
        return 0
    done
    for name in python3 python; do
        while IFS= read -r found; do
            case "$found" in ''|*WindowsApps*) continue ;; esac
            rgbrn_abs "$found"
            return 0
        done < <(type -aP "$name" 2>/dev/null || true)
    done
    return 0
}

# false on Windows bash when the folder $1 holds ')': Vivado 2025.2 setupEnv.bat expands %cd% inside an if (...) block
rgbrn_check_vivado_folder() {
    case "${OSTYPE:-}" in
        msys*|cygwin*)
            case "$1" in
                *')'*) echo "Vivado 2025.2 cannot run below a folder whose name contains ')': move the repository to a path without parentheses ($1)" >&2
                       return 1 ;;
            esac ;;
    esac
}

rgbrn_check_python() {
    "$1" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)'
}

# true when the log $1 holds the marker $2 at the start of a line, as the Tcl scripts print it ('MARKER: ...' or
# '== MARKER: ...'); echoed Tcl source ('#   puts "MARKER: ..."') does not count
rgbrn_marker() {
    grep -qE "^(== )?$2:" "$1"
}
