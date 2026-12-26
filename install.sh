#!/usr/bin/env bash
# Install or update tokburn, asking each part first; --uninstall removes what it installed.
set -euo pipefail

# TOKBURN_REPO sets the clone's origin; an existing checkout keeps its own.
repo=${TOKBURN_REPO:-https://github.com/neg3ntropy/tokburn.git}
data=${XDG_DATA_HOME:-$HOME/.local/share}
dir=$data/tokburn
bin=$HOME/.local/bin
completions=${BASH_COMPLETION_USER_DIR:-$data/bash-completion}/completions
skills=("$HOME/.agents/skills" "$HOME/.claude/skills")
launcher=$(printf '#!/bin/sh\nexec %q "$@"' "$dir/bin/tokburn")
completion='eval "$(tokburn completion bash)"'

die() {
  echo "install.sh: $*" >&2
  exit 1
}

# Prints the answer to question $1 among choices $2...; Enter takes the first.
choose() {
  local question=$1 answer choice
  shift
  while :; do
    printf '%s [%s]: ' "$question" "$1" >&2
    read -r answer || die "no answer: run it as bash <(curl ...), not curl ... | bash"
    for choice; do
      if [[ ${answer:-$1} == "$choice" ]]; then
        echo "$choice"
        return
      fi
    done
  done
}

# Whether $1 is tokburn's: a link to $2 or a file holding $2.
ours() {
  if [[ -L $1 ]]; then
    [[ $(readlink "$1") == "$2" ]]
  else
    [[ -f $1 && $(<"$1") == "$2" ]]
  fi
}

# Stops when one of $@ is a directory, which make_room does not replace.
check_room() {
  local target
  for target; do
    [[ -L $target || ! -d $target ]] || die "$target is a directory: remove it, then run again"
  done
}

# Clears $1 for tokburn's $2, warning when it held something else.
make_room() {
  if [[ -e $1 || -L $1 ]] && ! ours "$1" "$2"; then
    echo "install.sh: replacing $1, not installed from $dir" >&2
  fi
  rm -f "$1"
}

# Removes $1, and says so, when it is tokburn's.
drop() {
  if ours "$1" "$2"; then
    rm "$1"
    echo "removed $1"
  fi
}

install() {
  local refs tags heads ref shell skill s targets

  ((BASH_VERSINFO[0] * 100 + BASH_VERSINFO[1] >= 404)) || die "needs bash 4.4 or newer"
  command -v git >/dev/null || die "needs git"
  python3 -c 'import sys; sys.exit(sys.version_info < (3, 12))' 2>/dev/null ||
    die "needs Python 3.12 or newer as python3"

  if [[ -d $dir/.git ]]; then
    refs=$(git -C "$dir" ls-remote --refs origin 'refs/heads/*' 'refs/tags/*')
  else
    refs=$(git ls-remote --refs "$repo" 'refs/heads/*' 'refs/tags/*')
  fi
  mapfile -t tags < <(printf '%s' "$refs" | sed -n 's|.*refs/tags/||p' | sort -rV)
  mapfile -t heads < <(printf '%s' "$refs" | sed -n 's|.*refs/heads/||p')
  ref=$(choose "Check out ($(printf '%s ' main "${tags[@]}")or another branch)" \
    main "${tags[@]}" "${heads[@]}")
  shell=$(choose "Completions (bash none)" bash none)
  skill=$(choose "Agent skill (yes no)" yes no)

  targets=("$bin/tokburn")
  if [[ $shell == bash ]]; then
    targets+=("$completions/tokburn")
  fi
  if [[ $skill == yes ]]; then
    for s in "${skills[@]}"; do
      targets+=("$s/tokburn")
    done
  fi
  check_room "${targets[@]}"

  [[ -d $dir/.git ]] || git clone --quiet "$repo" "$dir"
  git -C "$dir" fetch --quiet --tags origin
  if git -C "$dir" show-ref --quiet --verify "refs/tags/$ref"; then
    git -C "$dir" switch --quiet --detach "refs/tags/$ref"
  else
    git -C "$dir" checkout -B "$ref" "origin/$ref" --quiet
  fi

  mkdir -p "$bin"
  make_room "$bin/tokburn" "$launcher"
  echo "$launcher" >"$bin/tokburn"
  chmod +x "$bin/tokburn"
  echo "installed $bin/tokburn"
  [[ ":$PATH:" == *":$bin:"* ]] || echo "install.sh: put $bin on PATH" >&2

  if [[ $shell == bash ]]; then
    mkdir -p "$completions"
    make_room "$completions/tokburn" "$completion"
    echo "$completion" >"$completions/tokburn"
    echo "installed $completions/tokburn"
  else
    drop "$completions/tokburn" "$completion"
  fi

  for s in "${skills[@]}"; do
    if [[ $skill == yes ]]; then
      mkdir -p "$s"
      make_room "$s/tokburn" "$dir/skills/tokburn"
      ln -s "$dir/skills/tokburn" "$s/tokburn"
      echo "installed $s/tokburn"
    else
      drop "$s/tokburn" "$dir/skills/tokburn"
    fi
  done

  echo "tokburn $ref in $dir"
  if [[ $(git -C "$dir" branch --show-current) ]]; then
    echo "update: git -C $dir pull --ff-only"
  else
    echo "update: run the installer again for another tag"
  fi
  echo "uninstall: $dir/install.sh --uninstall"
}

uninstall() {
  local s

  drop "$bin/tokburn" "$launcher"
  drop "$completions/tokburn" "$completion"
  for s in "${skills[@]}"; do
    drop "$s/tokburn" "$dir/skills/tokburn"
  done
  if [[ -d $dir ]]; then
    echo "tokburn stays in $dir; remove it with: rm -rf $dir"
  fi
}

main() {
  case $* in
    "") install ;;
    --uninstall) uninstall ;;
    *) die "usage: install.sh [--uninstall]" ;;
  esac
}

main "$@"
