#!/bin/sh
# Drehmal: APOTHEOSIS — русский перевод. Установка и обновление (Linux, macOS):
#
#   curl -LsSf https://github.com/v1adicke/drehmal-ru/releases/latest/download/install.sh | sh
#
# Параметры передаются так: ... | sh -s -- --game-dir "/путь/к/папке игры"
#
# Скрипт кладёт закреплённую версию uv (с проверкой sha256) в папку данных программы,
# не меняя PATH, скачивает колесо этого релиза (тоже с проверкой) и запускает drehmal-ru.
# Python 3.14 uv ставит туда же. Повторный запуск той же строки — обновление.
set -eu

# all of it in one function: under `curl | sh` nothing runs before the whole script has arrived
main() {

  TAG="@TAG@"
  VERSION="@VERSION@"
  WHEEL_SHA256="@WHEEL_SHA256@"
  REPO="v1adicke/drehmal-ru"
  UV_VERSION="0.12.23"

  say() { printf '%s\n' "$*" >&2; }
  die() { say "Ошибка: $*"; exit 1; }

  case "$(uname -s)" in
    Linux)
      DATA="${XDG_DATA_HOME:-$HOME/.local/share}/drehmal-ru"
      CACHE="${XDG_CACHE_HOME:-$HOME/.cache}/drehmal-ru"
      case "$(uname -m)" in
        x86_64|amd64) UV_TARGET="x86_64-unknown-linux-gnu"
          UV_SHA256="9167d72b3319674b6303c4cbe071854bba13ebdf3d76b1a7cbdc175471fb66d6" ;;
        aarch64|arm64) UV_TARGET="aarch64-unknown-linux-gnu"
          UV_SHA256="6524bd338177ed50d035d39354e12545e993bbeba2ecbddf0480c5b3a81d313f" ;;
        *) die "процессор $(uname -m) не поддерживается" ;;
      esac ;;
    Darwin)
      DATA="$HOME/Library/Application Support/drehmal-ru"
      CACHE="$HOME/Library/Caches/drehmal-ru"
      case "$(uname -m)" in
        x86_64) UV_TARGET="x86_64-apple-darwin"
          UV_SHA256="960da44cb4b73685206ddd250b19e0a117fa41095710c1038f081f5cb613efb4" ;;
        arm64) UV_TARGET="aarch64-apple-darwin"
          UV_SHA256="50487ae565ccd96e499056b4674d438f4c53170202617b4c759defe0c6a1b544" ;;
        *) die "процессор $(uname -m) не поддерживается" ;;
      esac ;;
    *) die "система $(uname -s) не поддерживается; на Windows используйте install.ps1" ;;
  esac

  sha256() {
    if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | cut -d' ' -f1
    else shasum -a 256 "$1" | cut -d' ' -f1; fi
  }

  fetch() {  # url dest sha256; the part file is this process's own (two runs may share the cache)
    if [ -f "$2" ] && [ "$(sha256 "$2")" = "$3" ]; then return 0; fi
    mkdir -p "$(dirname "$2")"
    curl -LfsS --retry 3 -o "$2.$$.part" "$1" || { rm -f "$2.$$.part"; die "не удалось скачать $1"; }
    [ "$(sha256 "$2.$$.part")" = "$3" ] || { rm -f "$2.$$.part"; die "файл $1 не совпадает с ожидаемым (sha256)"; }
    mv -f "$2.$$.part" "$2"
  }

  command -v curl >/dev/null 2>&1 || die "нужен curl"

  UV_DIR="$DATA/uv/$UV_VERSION"
  UV="$UV_DIR/uv"
  if [ ! -x "$UV" ]; then
    say "Скачиваю uv $UV_VERSION"
    ARCHIVE="$CACHE/uv-$UV_VERSION-$UV_TARGET.$$.tar.gz"
    fetch "https://github.com/astral-sh/uv/releases/download/$UV_VERSION/uv-$UV_TARGET.tar.gz" "$ARCHIVE" "$UV_SHA256"
    # unpacked aside: the folder appears only once it is complete
    PART="$UV_DIR.$$.part"
    rm -rf "$PART"
    mkdir -p "$PART"
    tar -xzf "$ARCHIVE" -C "$PART" --strip-components 1 || { rm -rf "$PART"; die "не удалось распаковать uv"; }
    rm -f "$ARCHIVE"
    [ -x "$PART/uv" ] || { rm -rf "$PART"; die "архив uv распакован не полностью"; }
    # a folder is only ever moved into place whole, never removed: when another run got there first,
    # mv puts this copy inside it, and it is dropped
    [ -e "$UV_DIR" ] || mv "$PART" "$UV_DIR" 2>/dev/null || true
    rm -rf "$PART" "$UV_DIR/$(basename "$PART")"
    [ -x "$UV" ] || die "в $UV_DIR нет uv: удалите эту папку и запустите снова"
  fi

  WHEEL="$CACHE/wheels/$WHEEL_SHA256/drehmal_ru-$VERSION-py3-none-any.whl"  # by hash: release candidates share a version
  say "Скачиваю drehmal-ru $VERSION"
  # DREHMAL_RU_WHEEL_URL: another address of the same wheel (a mirror, file:// for a rehearsal); the hash still applies
  fetch "${DREHMAL_RU_WHEEL_URL:-https://github.com/$REPO/releases/download/$TAG/drehmal_ru-$VERSION-py3-none-any.whl}" \
    "$WHEEL" "$WHEEL_SHA256"

  export UV_PYTHON_INSTALL_DIR="$DATA/python"
  export UV_TOOL_DIR="$DATA/tools"
  export UV_CACHE_DIR="$CACHE/uv"
  export UV_PYTHON_PREFERENCE="only-managed"

  # under `curl | sh` the standard input is this script: the questions are read from the terminal
  if [ -t 0 ] || ! (exec </dev/tty) 2>/dev/null; then
    exec "$UV" tool run --python 3.14 --from "$WHEEL" drehmal-ru "$@"
  else
    exec "$UV" tool run --python 3.14 --from "$WHEEL" drehmal-ru "$@" </dev/tty
  fi
}

main "$@"
