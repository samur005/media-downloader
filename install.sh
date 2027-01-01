#!/usr/bin/env bash
# Установщик и панель управления Telegram-бота media-dl-bot.
#   sudo bash install.sh            — меню (выбор цифрами)
#   sudo bash install.sh <команда>  — см. --help
set -Eeuo pipefail

REPO="${REPO:-samur005/media-downloader}"
BRANCH="${BRANCH:-main}"
SERVICE="media-dl-bot"
BOT_USER="${BOT_USER:-mediadl}"
INSTALL_DIR="${INSTALL_DIR:-/opt/media-dl-bot}"
CONF_DIR="${CONF_DIR:-/etc/media-dl-bot}"
BACKUP_DIR="${BACKUP_DIR:-/var/backups/media-dl-bot}"
SYSTEMD_DIR="${SYSTEMD_DIR:-/etc/systemd/system}"
SELF_UPDATE_LIB="${SELF_UPDATE_LIB:-/usr/local/lib/media-dl-bot}"
SELF_UPDATE_STATE="${SELF_UPDATE_STATE:-/var/lib/media-dl-bot-update}"
DENO_BIN="${DENO_BIN:-/usr/local/bin/deno}"
API_CONTAINER="telegram-bot-api"
API_PORT="${API_PORT:-8081}"
GH_TOKEN_FILE="$CONF_DIR/github_token"
BACKUP_CONF="$CONF_DIR/backup.conf"

BOT_TOKEN="${BOT_TOKEN:-}"
ADMIN_IDS="${ADMIN_IDS:-}"
ALLOWED_USERS="${ALLOWED_USERS:-}"
MAX_FILE_MB="${MAX_FILE_MB:-}"
API_ID="${API_ID:-}"
API_HASH="${API_HASH:-}"
GITHUB_TOKEN="${GITHUB_TOKEN:-}"
LOCAL_API="${LOCAL_API:-}"
ASSUME_YES=0
SKIP_VALIDATE=0
ACTION="${ACTION:-}"
ARGS=()
KEEP_N=""
SEND_BACKUP=0
FOLLOW=0
KEEP_BACKUPS=""
NO_ROOT_CHECK="${NO_ROOT_CHECK:-0}"   # только для тестов

if [[ -t 1 ]]; then
  R=$'\e[31m' G=$'\e[32m' Y=$'\e[33m' B=$'\e[34m' C=$'\e[36m' W=$'\e[1m' N=$'\e[0m'
else
  R='' G='' Y='' B='' C='' W='' N=''
fi
info() { printf '%s\n' "${B}ℹ${N} $*"; }
ok()   { printf '%s\n' "${G}✔${N} $*"; }
warn() { printf '%s\n' "${Y}⚠${N} $*"; }
die()  { printf '%s\n' "${R}✖ $*${N}" >&2; exit 1; }
step() { printf '\n%s\n' "${C}${W}▶ $*${N}"; }
trap 'die "Ошибка в строке $LINENO. Действие прервано."' ERR

usage() {
  cat <<USAGE
${W}media-dl-bot: установщик и управление${N}

Использование: install.sh [команда] [опции]   (без команды — меню)

Команды:
  install                 установить (или переустановить)
  update                  обновить код и зависимости (с авто-бэкапом)
  config                  изменить настройки (токен, админы, доступ, лимит, режим)
  status                  статус службы
  logs [-f]               логи (последние 100 / в реальном времени)
  restart | stop | start  управление службой
  ytdlp                   обновить yt-dlp и Deno
  backup [--send]         создать бэкап (--send — отправить админам в Telegram)
  restore [N|ПУТЬ]        восстановить из бэкапа (номер из списка или путь к архиву)
  backups                 список бэкапов
  autobackup daily|weekly|off [--keep N]   автобэкап по расписанию
  github-token show|set|delete             токен GitHub на сервере
  check                   проверка системы
  uninstall [--keep-backups|--purge]       удалить бота

Опции:
  -y, --yes            неинтерактивный режим (значения из переменных/флагов)
  --token TOKEN        токен бота (BOT_TOKEN)
  --admins IDS         ID владельцев-админов через запятую (ADMIN_IDS)
  --allowed IDS        разрешённые пользователи (ALLOWED_USERS, пусто = все)
  --max-mb N           лимит файла: 50 или до 2000 (MAX_FILE_MB)
  --api-id ID --api-hash HASH   для локального Bot API (до 2 ГБ)
  --dir PATH           каталог установки (по умолч. /opt/media-dl-bot)
  --keep N             сколько бэкапов хранить (autobackup/backup)
  --skip-validate      не проверять токен через getMe
  -h, --help           эта справка

Пример: BOT_TOKEN=123:abc ADMIN_IDS=111 ./install.sh install --yes
Токен GitHub (приватный репозиторий) хранится в $GH_TOKEN_FILE.
USAGE
}

parse_args() {
  while [[ $# -gt 0 ]]; do
    case "$1" in
      -y|--yes) ASSUME_YES=1 ;;
      --token) BOT_TOKEN="$2"; shift ;;
      --admins) ADMIN_IDS="$2"; shift ;;
      --allowed) ALLOWED_USERS="$2"; shift ;;
      --max-mb) MAX_FILE_MB="$2"; shift ;;
      --api-id) API_ID="$2"; shift ;;
      --api-hash) API_HASH="$2"; shift ;;
      --dir) INSTALL_DIR="$2"; shift ;;
      --keep) KEEP_N="$2"; shift ;;
      --send) SEND_BACKUP=1 ;;
      -f|--follow) FOLLOW=1 ;;
      --keep-backups) KEEP_BACKUPS=1 ;;
      --purge) KEEP_BACKUPS=0 ;;
      --skip-validate) SKIP_VALIDATE=1 ;;
      -h|--help) usage; exit 0 ;;
      -*) die "Неизвестный параметр: $1 (см. --help)" ;;
      *) if [[ -z "$ACTION" ]]; then ACTION="$1"; else ARGS+=("$1"); fi ;;
    esac
    shift
  done
}

# --- ввод из /dev/tty, чтобы работало через curl | bash
TTY=/dev/tty
have_tty() { [[ $ASSUME_YES -eq 0 ]] && { : <"$TTY"; } 2>/dev/null; }
ask() { # ask VAR "вопрос" "по умолчанию"
  local __v="$1" q="$2" def="${3:-}" ans=""
  if ! have_tty; then printf -v "$__v" '%s' "$def"; return 0; fi
  printf '%s' "${W}?${N} $q${def:+ [${def}]}: " >"$TTY"
  IFS= read -r ans <"$TTY" || true
  printf -v "$__v" '%s' "${ans:-$def}"
}
ask_secret() {
  local __v="$1" q="$2" ans=""
  have_tty || die "Нет терминала для ввода: передайте значение флагом/переменной ($q)"
  printf '%s' "${W}?${N} $q: " >"$TTY"
  IFS= read -rs ans <"$TTY" || true
  printf '\n' >"$TTY"
  printf -v "$__v" '%s' "$ans"
}
confirm() { # confirm "вопрос" [Y|N]
  local def="${2:-Y}" a
  [[ $ASSUME_YES -eq 1 ]] && return 0
  have_tty || return 1
  ask a "$1 (y/n)" "$def"
  [[ "$a" =~ ^[YyДд] ]]
}
pause() { have_tty && { printf '%s' "Enter — продолжить…" >"$TTY"; read -r _ <"$TTY" || true; }; return 0; }

has_systemd() { [[ -d /run/systemd/system ]] && command -v systemctl >/dev/null 2>&1; }
check_root() { [[ $EUID -eq 0 || $NO_ROOT_CHECK == 1 ]] || die "Запустите от root: sudo bash install.sh"; }
is_installed() { [[ -f "$INSTALL_DIR/telegram-bot/.env" ]]; }
need_installed() { is_installed || die "Бот не установлен в $INSTALL_DIR (пункт 1 — Установить)"; }
as_owner() { [[ $EUID -eq 0 ]] && id "$BOT_USER" >/dev/null 2>&1 && chown -R "$BOT_USER:" "$@" 2>/dev/null; return 0; }
mask() { local s="$1"; ((${#s} > 8)) && printf '%s…%s' "${s:0:4}" "${s: -4}" || printf '****'; }

# ================= Токен GitHub =================
gh_api() { # gh_api PATH [extra curl args]
  local p="$1"; shift
  local hdr=(-H "Accept: application/vnd.github+json")
  [[ -n "$GITHUB_TOKEN" ]] && hdr+=(-H "Authorization: token $GITHUB_TOKEN")
  curl -fsS --max-time "${GH_TIMEOUT:-15}" "${hdr[@]}" "$@" "https://api.github.com$p"
}
gh_token_valid() { # код 0 — токен даёт доступ к репозиторию
  local t="$1" code
  [[ -n "$t" ]] || return 1
  code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 15 -H "Authorization: token $t" \
    "https://api.github.com/repos/$REPO" 2>/dev/null || true)"
  [[ "$code" == 200 ]]
}
gh_token_load() {
  [[ -z "$GITHUB_TOKEN" && -r "$GH_TOKEN_FILE" ]] && GITHUB_TOKEN="$(tr -d '[:space:]' <"$GH_TOKEN_FILE")"
  return 0
}
gh_token_write() { # без проверки — только запись с правами
  local t="$1"
  ( umask 077; mkdir -p "$CONF_DIR" )
  chmod 700 "$CONF_DIR"
  ( umask 077; printf '%s\n' "$t" >"$GH_TOKEN_FILE" )
  chmod 600 "$GH_TOKEN_FILE"
  [[ $EUID -eq 0 ]] && chown root:root "$CONF_DIR" "$GH_TOKEN_FILE"
  return 0
}
gh_token_save() {
  local t="$1"
  if [[ "${SKIP_GH_VALIDATE:-0}" != 1 ]] && ! gh_token_valid "$t"; then
    warn "Токен GitHub не даёт доступа к $REPO — не сохранён"; return 1
  fi
  gh_token_write "$t"; GITHUB_TOKEN="$t"
  ok "Токен GitHub сохранён в $GH_TOKEN_FILE (600, root)"
}
gh_token_autosave() { # токен пришёл из окружения (bootstrap) — сохранить
  [[ -n "$GITHUB_TOKEN" && ( ! -s "$GH_TOKEN_FILE" || "${MDL_SAVE_GH_TOKEN:-0}" == 1 ) && ( $EUID -eq 0 || $NO_ROOT_CHECK == 1 ) ]] || return 0
  gh_token_save "$GITHUB_TOKEN" || true
}
do_github_token() {
  check_root
  local sub="${ARGS[0]:-}" t
  if [[ -z "$sub" ]] && have_tty; then
    if [[ -s "$GH_TOKEN_FILE" ]]; then info "Сохранён: $(mask "$(tr -d '[:space:]' <"$GH_TOKEN_FILE")")"
    else info "Токен GitHub не сохранён"; fi
    printf '%s\n' "  1) Показать (маска)" "  2) Изменить" "  3) Удалить" "  0) Назад" >"$TTY"
    ask t "Выберите" "0"
    case "$t" in 1) sub=show ;; 2) sub="set" ;; 3) sub=delete ;; *) return 0 ;; esac
  fi
  case "$sub" in
    show|"")
      if [[ -s "$GH_TOKEN_FILE" ]]; then
        info "Токен: $(mask "$(tr -d '[:space:]' <"$GH_TOKEN_FILE")") ($GH_TOKEN_FILE)"
        if gh_token_valid "$(tr -d '[:space:]' <"$GH_TOKEN_FILE")"; then ok "Доступ к $REPO есть"; else warn "Токен не работает"; fi
      else info "Токен GitHub не сохранён"; fi ;;
    set)
      t="${ARGS[1]:-}"
      [[ -n "$t" ]] || ask_secret t "Новый токен GitHub (ввод скрыт)"
      [[ -n "$t" ]] || die "Токен не введён"
      gh_token_save "$t" ;;
    delete)
      confirm "Удалить сохранённый токен GitHub?" N || { info "Отменено"; return 0; }
      rm -f "$GH_TOKEN_FILE"; ok "Токен GitHub удалён" ;;
    *) die "github-token show|set|delete" ;;
  esac
}

# ================= Версия =================
VERSION_FILE() { printf '%s' "$INSTALL_DIR/.version"; }
local_version() { [[ -r "$(VERSION_FILE)" ]] && cat "$(VERSION_FILE)" || printf 'неизвестно'; }
remote_commit() { # печатает "sha дата"
  gh_api "/repos/$REPO/commits/$BRANCH" 2>/dev/null | python3 -c \
    'import json,sys; d=json.load(sys.stdin); print(d["sha"], d["commit"]["committer"]["date"][:10])' 2>/dev/null
}
update_available() {
  local loc rem
  loc="$(local_version)"; loc="${loc%% *}"
  [[ "$loc" =~ ^[0-9a-f]{7,40}$ ]] || return 1
  rem="$(GH_TIMEOUT=4 remote_commit || true)"; rem="${rem%% *}"
  [[ -n "$rem" && "$rem" != "$loc"* ]]
}

# ================= Система и конфигурация =================
detect_os() {
  [[ -r /etc/os-release ]] || die "Не удалось определить ОС"
  # shellcheck disable=SC1091
  . /etc/os-release
  OS_ID="${ID:-}"; OS_LIKE="${ID_LIKE:-}"
  if [[ "$OS_ID" =~ ^(debian|ubuntu)$ || "$OS_LIKE" == *debian* ]]; then PKG=apt
  elif [[ "$OS_ID" =~ ^(centos|almalinux|rocky|rhel|fedora)$ || "$OS_LIKE" == *rhel* ]]; then PKG=dnf
  else die "ОС $OS_ID не поддерживается (нужен Debian/Ubuntu или CentOS/Alma/Rocky)"; fi
  ok "ОС: ${PRETTY_NAME:-$OS_ID} (пакетный менеджер: $PKG)"
}

install_packages() {
  step "Установка системных пакетов"
  if [[ $PKG == apt ]]; then
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -qq
    apt-get install -y -qq python3 python3-venv python3-pip ffmpeg git curl ca-certificates tar >/dev/null
  else
    dnf install -y -q epel-release >/dev/null 2>&1 || true
    if ! dnf install -y -q ffmpeg >/dev/null 2>&1; then
      warn "ffmpeg нет в репозиториях — подключаю RPM Fusion"
      local v; v="$(rpm -E %rhel)"
      dnf install -y -q "https://mirrors.rpmfusion.org/free/el/rpmfusion-free-release-${v}.noarch.rpm" >/dev/null 2>&1 || true
      dnf install -y -q ffmpeg >/dev/null 2>&1 || warn "Не удалось поставить ffmpeg — установите вручную"
    fi
    dnf install -y -q python3 python3-pip git curl tar >/dev/null
  fi
  ok "Пакеты установлены: $(python3 --version), ffmpeg: $(command -v ffmpeg || echo нет)"
}

validate_token() {
  [[ "$BOT_TOKEN" =~ ^[0-9]+:[A-Za-z0-9_-]{30,}$ ]] || { warn "Формат токена неверный"; return 1; }
  [[ $SKIP_VALIDATE -eq 1 ]] && { warn "Проверка токена пропущена (--skip-validate)"; return 0; }
  local r
  r="$(curl -fsS --max-time 15 "$(api_base)/bot${BOT_TOKEN}/getMe" 2>/dev/null || true)"
  if [[ "$r" == *'"ok":true'* ]]; then
    BOT_NAME="$(sed -n 's/.*"username":"\([^"]*\)".*/\1/p' <<<"$r")"
    ok "Токен верный: @${BOT_NAME}"
  else
    warn "Telegram отклонил токен (или нет доступа к Bot API)"; return 1
  fi
}

ids_ok() { [[ -z "$1" || "$1" =~ ^[0-9]+([[:space:]]*,[[:space:]]*[0-9]+)*$ ]]; }
api_base() { if [[ "${LOCAL_API:-0}" == 1 ]]; then printf 'http://127.0.0.1:%s' "$API_PORT"; else printf 'https://api.telegram.org'; fi; }

load_existing_env() {
  local f="$INSTALL_DIR/telegram-bot/.env" k v
  [[ -f "$f" ]] || return 0
  while IFS='=' read -r k v; do
    case "$k" in
      BOT_TOKEN) [[ -n "$BOT_TOKEN" ]] || BOT_TOKEN="$v" ;;
      ADMIN_IDS) [[ -n "$ADMIN_IDS" ]] || ADMIN_IDS="$v" ;;
      ALLOWED_USERS) [[ -n "$ALLOWED_USERS" ]] || ALLOWED_USERS="$v" ;;
      MAX_FILE_MB) [[ -n "$MAX_FILE_MB" ]] || MAX_FILE_MB="$v" ;;
      LOCAL_API_URL) [[ -n "$LOCAL_API" ]] || { [[ -n "$v" ]] && LOCAL_API=1 || LOCAL_API=0; } ;;
    esac
  done <"$f"
}

cfg_token() {
  local t
  while :; do
    if have_tty; then
      info "Токен выдаёт @BotFather (команда /newbot)."
      ask_secret t "Токен бота${BOT_TOKEN:+ (Enter — оставить текущий)}"
      [[ -n "$t" ]] && BOT_TOKEN="$t"
    fi
    [[ -n "$BOT_TOKEN" ]] || die "Токен не задан (BOT_TOKEN=... или --token)"
    validate_token && break
    have_tty || die "Неверный токен"
    BOT_TOKEN=""
  done
}
cfg_admins() {
  info "Свой Telegram ID можно узнать у @userinfobot (или командой /id в боте)."
  while :; do
    ask ADMIN_IDS "ID владельцев-админов через запятую" "$ADMIN_IDS"
    ADMIN_IDS="${ADMIN_IDS// /}"
    ids_ok "$ADMIN_IDS" && break; warn "Нужны числа через запятую"; have_tty || die "Неверный ADMIN_IDS"
  done
  [[ -z "$ADMIN_IDS" ]] && warn "Админ не задан — админ-панель будет недоступна"
  return 0
}
cfg_allowed() {
  local def="$ALLOWED_USERS"
  have_tty && info "Введите «-», чтобы разрешить всем."
  while :; do
    ask ALLOWED_USERS "Разрешённые пользователи (ID через запятую, пусто = все)" "$def"
    [[ "$ALLOWED_USERS" == "-" ]] && ALLOWED_USERS=""
    ALLOWED_USERS="${ALLOWED_USERS// /}"
    ids_ok "$ALLOWED_USERS" && break; warn "Нужны числа через запятую"; have_tty || die "Неверный ALLOWED_USERS"
  done
}
cfg_maxmb() {
  local lim=50; [[ "${LOCAL_API:-0}" == 1 ]] && lim=2000
  while :; do
    ask MAX_FILE_MB "Лимит размера файла, МБ (макс. $lim)" "${MAX_FILE_MB:-$lim}"
    [[ "$MAX_FILE_MB" =~ ^[0-9]+$ && "$MAX_FILE_MB" -ge 1 && "$MAX_FILE_MB" -le $lim ]] && break
    warn "Нужно число от 1 до $lim"; have_tty || die "Неверный MAX_FILE_MB"
  done
}
cfg_mode() {
  local mode="1"
  [[ "${LOCAL_API:-0}" == 1 || ( -n "$MAX_FILE_MB" && "$MAX_FILE_MB" -gt 50 ) ]] && mode="2"
  if have_tty; then
    printf '%s\n' "  ${W}1${N}) до 50 МБ — стандартный Bot API (просто)" \
                  "  ${W}2${N}) до 2 ГБ — локальный сервер telegram-bot-api в Docker (нужны api_id/api_hash)" >"$TTY"
    ask mode "Режим размера файлов" "$mode"
  fi
  if [[ "$mode" == "2" ]]; then
    LOCAL_API=1
    [[ -z "$MAX_FILE_MB" || "$MAX_FILE_MB" -le 50 ]] && MAX_FILE_MB=2000
    info "api_id и api_hash: https://my.telegram.org → API development tools"
    ask API_ID "api_id" "$API_ID"
    if have_tty && [[ -z "$API_HASH" ]]; then ask_secret API_HASH "api_hash"; fi
    [[ "$API_ID" =~ ^[0-9]+$ && "$API_HASH" =~ ^[0-9a-f]{32}$ ]] || die "Неверные api_id/api_hash"
  else
    if [[ "${LOCAL_API:-0}" == 1 ]] && command -v docker >/dev/null 2>&1; then
      docker rm -f "$API_CONTAINER" >/dev/null 2>&1 || true
      warn "Локальный Bot API отключён. Бот снова работает через api.telegram.org (может понадобиться до 10 минут)."
    fi
    LOCAL_API=0; MAX_FILE_MB=50
  fi
}

configure() {
  step "Настройка бота"
  local SAVED_LOCAL="${LOCAL_API:-0}"
  LOCAL_API=0; cfg_token; LOCAL_API="$SAVED_LOCAL"
  cfg_admins; cfg_allowed; cfg_mode
  if have_tty; then ask INSTALL_DIR "Каталог установки" "$INSTALL_DIR"; fi
}

fetch_sources() {
  step "Загрузка файлов бота"
  local src dest="$INSTALL_DIR/telegram-bot" tmp ver=""
  src="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" 2>/dev/null && pwd || true)"
  mkdir -p "$INSTALL_DIR"
  if [[ -n "$src" && -f "$src/telegram-bot/bot.py" && -z "${FORCE_DOWNLOAD:-}" ]]; then
    info "Использую локальные файлы: $src/telegram-bot"
    tmp="$src"
    ver="$(git -C "$src" log -1 --format='%H %cs' 2>/dev/null || echo 'локальная-копия')"
  else
    tmp="$(mktemp -d)"
    local url hdr=() rc
    rc="$(remote_commit || true)"
    local ref="${rc%% *}"; [[ -n "$ref" ]] || ref="$BRANCH"
    if [[ -n "$GITHUB_TOKEN" ]]; then
      url="https://api.github.com/repos/$REPO/tarball/$ref"
      hdr=(-H "Authorization: token $GITHUB_TOKEN" -H "Accept: application/vnd.github+json")
    else
      url="https://codeload.github.com/$REPO/tar.gz/$ref"
    fi
    info "Скачиваю $REPO@${ref:0:12}"
    if ! curl -fsSL "${hdr[@]}" "$url" | tar -xz -C "$tmp" --strip-components=1; then
      if [[ -n "$GITHUB_TOKEN" ]] && curl -fsSL "https://codeload.github.com/$REPO/tar.gz/$ref" \
           | tar -xz -C "$tmp" --strip-components=1; then
        warn "Сохранённый токен GitHub не подошёл, скачал без токена (репозиторий публичный)."
      else
        die "Не удалось скачать репозиторий. Проверьте сеть."
      fi
    fi
    ver="${rc:-$BRANCH}"
  fi
  if ! python3 - "$tmp/telegram-bot/bot.py" <<'PY'
import ast, sys
p = sys.argv[1]
tree = ast.parse(open(p, encoding="utf-8").read(), p)
names = {n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
if not {"main", "ydl_base", "run_job"} <= names:
    sys.exit("bot.py неполный")
PY
  then
    [[ "$tmp" != "$src" ]] && rm -rf "$tmp"
    die "Загруженный bot.py повреждён или неполный. Установленные файлы не изменены."
  fi
  mkdir -p "$dest"
  # .env, data и cookies сохраняются при обновлении
  (cd "$tmp/telegram-bot" && tar -cf - --exclude=.env --exclude=data --exclude=cookies.txt \
     --exclude=__pycache__ --exclude=.venv --exclude=tests .) | (cd "$dest" && tar -xf -)
  if [[ "$tmp/install.sh" != "$INSTALL_DIR/install.sh" ]]; then
    cp -f "$tmp/install.sh" "$INSTALL_DIR/install.sh" 2>/dev/null || true
  fi
  chmod +x "$INSTALL_DIR/install.sh" 2>/dev/null || true
  printf '%s\n' "$ver" >"$(VERSION_FILE)"
  # Храним отдельную копию установщика, недоступную для записи пользователю бота.
  if [[ -f "$tmp/install.sh" && "$tmp" != "$INSTALL_DIR" ]] && { [[ $EUID -eq 0 ]] || [[ $NO_ROOT_CHECK == 1 ]]; }; then
    save_trusted_installer "$tmp/install.sh"
  fi
  [[ "$tmp" != "$src" ]] && rm -rf "$tmp"
  ok "Файлы в $dest (версия: $ver)"
}

setup_user_venv() {
  step "Пользователь и виртуальное окружение"
  if ! id "$BOT_USER" >/dev/null 2>&1; then
    useradd --system --home-dir "$INSTALL_DIR" --shell /usr/sbin/nologin "$BOT_USER" 2>/dev/null \
      || useradd -r -d "$INSTALL_DIR" -s /sbin/nologin "$BOT_USER"
    ok "Создан пользователь $BOT_USER"
  fi
  [[ -x "$INSTALL_DIR/venv/bin/python" ]] || python3 -m venv "$INSTALL_DIR/venv"
  "$INSTALL_DIR/venv/bin/pip" install -q --upgrade pip
  "$INSTALL_DIR/venv/bin/pip" install -q -U -r "$INSTALL_DIR/telegram-bot/requirements.txt" "yt-dlp[default]"
  mkdir -p "$INSTALL_DIR/telegram-bot/data"
  chown -R "$BOT_USER:" "$INSTALL_DIR"
  ok "Python-зависимости установлены (yt-dlp $("$INSTALL_DIR/venv/bin/python" -m yt_dlp --version))"
}

write_env() {
  local f="$INSTALL_DIR/telegram-bot/.env" api="" extra=""
  [[ "${LOCAL_API:-0}" == 1 ]] && api="http://127.0.0.1:${API_PORT}"
  local known='^(BOT_TOKEN|ADMIN_IDS|ALLOWED_USERS|MAX_FILE_MB|LOCAL_API_URL)='
  if [[ -f "$f" ]]; then extra="$(grep -Ev "$known" "$f" || true)"
  else extra="COOKIES_FILE=$INSTALL_DIR/telegram-bot/data/cookies.txt
MAX_CONCURRENT=2
PLAYLIST_LIMIT=5
DOWNLOAD_DIR=/tmp/media-dl-bot"; fi
  mkdir -p "$(dirname "$f")"
  ( umask 077; {
    printf '%s\n' "BOT_TOKEN=$BOT_TOKEN" "ADMIN_IDS=$ADMIN_IDS" "ALLOWED_USERS=$ALLOWED_USERS" \
      "MAX_FILE_MB=$MAX_FILE_MB" "LOCAL_API_URL=$api"
    [[ -n "$extra" ]] && printf '%s\n' "$extra"
  } >"$f.new" )
  mv -f "$f.new" "$f"; chmod 600 "$f"; as_owner "$f"
  ok ".env записан (chmod 600)"
}

setup_local_api() {
  [[ "${LOCAL_API:-0}" == 1 ]] || return 0
  [[ -n "$API_ID" && -n "$API_HASH" ]] || { info "api_id/api_hash не менялись — контейнер Bot API не трогаю"; return 0; }
  step "Локальный сервер Telegram Bot API (до 2 ГБ)"
  if ! command -v docker >/dev/null 2>&1; then
    info "Устанавливаю Docker"
    curl -fsSL https://get.docker.com | sh >/dev/null
    has_systemd && systemctl enable --now docker
  fi
  info "Переношу бота с облачного API (logOut)"
  curl -fsS --max-time 15 "https://api.telegram.org/bot${BOT_TOKEN}/logOut" >/dev/null 2>&1 \
    || warn "logOut не удался (возможно, бот уже перенесён)"
  docker rm -f "$API_CONTAINER" >/dev/null 2>&1 || true
  mkdir -p /var/lib/telegram-bot-api
  docker run -d --name "$API_CONTAINER" --restart unless-stopped \
    -p "127.0.0.1:${API_PORT}:8081" \
    -e TELEGRAM_API_ID="$API_ID" -e TELEGRAM_API_HASH="$API_HASH" -e TELEGRAM_LOCAL=1 \
    -v /var/lib/telegram-bot-api:/var/lib/telegram-bot-api \
    -v /tmp/media-dl-bot:/tmp/media-dl-bot \
    aiogram/telegram-bot-api:latest >/dev/null
  ok "Контейнер $API_CONTAINER запущен на 127.0.0.1:${API_PORT}"
}

# ================= Deno =================
deno_version() {
  local out name="" ver="" rest=""
  [[ -f "$1" && -x "$1" ]] || return 1
  out="$(timeout 10 "$1" --version 2>/dev/null </dev/null)" || return 1
  read -r name ver rest <<<"$out" || true
  [[ "$name" == deno && "$ver" =~ ^[0-9]+\.[0-9]+\.[0-9]+ ]] || return 1
  printf '%s' "$ver"
}

deno_version_ge() { # A >= B
  python3 - "$1" "$2" <<'PY'
import re, sys
def v(x):
    return tuple(int(n) for n in re.findall(r"\d+", x.split("-")[0].split("+")[0])[:3])
sys.exit(0 if v(sys.argv[1]) >= v(sys.argv[2]) else 1)
PY
}

find_deno() {
  if [[ -f "$DENO_BIN" && -x "$DENO_BIN" ]]; then
    printf '%s' "$DENO_BIN"
  else
    command -v deno
  fi
}

# Подпроцесс с отдельной очисткой временных файлов.
install_deno() (
  trap - ERR
  set +e
  tmp="" stage=""
  cleanup_deno() {
    [[ -z "$tmp" ]] || rm -rf -- "$tmp"
    [[ -z "$stage" ]] || rm -f -- "$stage"
  }
  trap cleanup_deno EXIT
  trap 'exit 1' INT TERM

  case "$(uname -m)" in
    x86_64|amd64) arch=x86_64 ;;
    aarch64|arm64) arch=aarch64 ;;
    *) warn "Deno: архитектура $(uname -m) не поддерживается"; exit 1 ;;
  esac
  asset="deno-${arch}-unknown-linux-gnu.zip"
  current="$(deno_version "$DENO_BIN" || true)"

  # Без токена GitHub: устаревший сохранённый токен не должен мешать скачиванию.
  redirect="$(curl -fsS --connect-timeout 15 --max-time 20 -o /dev/null -w '%{redirect_url}' \
      https://github.com/denoland/deno/releases/latest 2>/dev/null || true)"
  tag="${redirect##*/}"
  if [[ ! "$tag" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
    tag="$(curl -fsS --connect-timeout 15 --max-time 20 \
        https://api.github.com/repos/denoland/deno/releases/latest 2>/dev/null \
        | python3 -c 'import json,sys; print(json.load(sys.stdin)["tag_name"])' 2>/dev/null || true)"
  fi
  if [[ ! "$tag" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
    warn "Не удалось узнать последнюю версию Deno на GitHub"
    [[ -z "$current" ]] || warn "Оставлена установленная версия Deno $current"
    exit 1
  fi
  if [[ -n "$current" ]] && deno_version_ge "$current" "${tag#v}" && deno_version_ge "$current" 2.3.0; then
    chmod a+rx "$DENO_BIN" || exit 1
    ok "Deno $current ($DENO_BIN)"
    exit 0
  fi

  if ! command -v unzip >/dev/null 2>&1; then
    info "Устанавливаю unzip"
    pkg="${PKG:-}"
    if [[ -z "$pkg" ]]; then
      if command -v apt-get >/dev/null 2>&1; then pkg=apt
      elif command -v dnf >/dev/null 2>&1; then pkg=dnf
      fi
    fi
    case "$pkg" in
      apt)
        DEBIAN_FRONTEND=noninteractive apt-get install -y -qq unzip </dev/null >/dev/null 2>&1 \
            || { DEBIAN_FRONTEND=noninteractive apt-get update -qq </dev/null >/dev/null 2>&1 \
            && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq unzip </dev/null >/dev/null 2>&1; } \
            || { warn "Не удалось установить unzip"; exit 1; } ;;
      dnf)
        dnf install -y -q unzip </dev/null >/dev/null 2>&1 \
            || { warn "Не удалось установить unzip"; exit 1; } ;;
      *) warn "Для установки Deno нужен unzip"; exit 1 ;;
    esac
  fi

  info "Скачиваю Deno $tag ($arch)"
  tmp="$(mktemp -d)" || exit 1
  base="https://github.com/denoland/deno/releases/download/$tag"
  curl -fsSL --retry 2 --connect-timeout 15 --max-time 300 -o "$tmp/$asset" "$base/$asset" \
      || { warn "Не удалось скачать Deno"; exit 1; }
  curl -fsSL --retry 2 --connect-timeout 15 --max-time 30 -o "$tmp/sha256sum" "$base/$asset.sha256sum" \
      || { warn "Не удалось скачать контрольную сумму Deno"; exit 1; }
  expected="$(grep -oE '[0-9a-fA-F]{64}' "$tmp/sha256sum" | sed -n '1p' | tr 'A-F' 'a-f')"
  actual="$(sha256sum "$tmp/$asset" | cut -d ' ' -f 1)"
  if [[ -z "$expected" || "$expected" != "$actual" ]]; then
    warn "Контрольная сумма Deno не совпадает"
    exit 1
  fi
  unzip -qo "$tmp/$asset" deno -d "$tmp/extracted" \
      || { warn "Не удалось распаковать Deno"; exit 1; }

  bindir="$(dirname "$DENO_BIN")"
  mkdir -p "$bindir" || exit 1
  stage="$(mktemp "$bindir/.deno.XXXXXX")" || exit 1
  install -m 755 "$tmp/extracted/deno" "$stage" || exit 1
  if [[ $EUID -eq 0 ]]; then chown root:root "$stage" || exit 1; fi
  installed="$(deno_version "$stage" || true)"
  if [[ -z "$installed" ]] || ! deno_version_ge "$installed" 2.3.0; then
    warn "Скачанный Deno не запускается или слишком старый"
    exit 1
  fi
  mv -fT "$stage" "$DENO_BIN" || exit 1
  stage=""
  ok "Deno $installed установлен в $DENO_BIN"
  exit 0
)

ensure_deno() {
  step "Deno (JavaScript для YouTube)"
  if ! install_deno; then
    warn "Не удалось установить или обновить Deno. Продолжаю без остановки."
  fi
  return 0
}

ensure_service_path() {
  local unit service_path
  service_path="$INSTALL_DIR/venv/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
  has_systemd || return 0
  for unit in "$SYSTEMD_DIR/$SERVICE.service" "$SYSTEMD_DIR/$SERVICE-update.service"; do
    [[ -f "$unit" ]] || continue
    mkdir -p "$unit.d"
    printf '[Service]\nEnvironment="PATH=%s"\n' "$service_path" >"$unit.d/10-media-dl-path.conf"
  done
  unit="$SYSTEMD_DIR/$SERVICE-update.service"
  if [[ -f "$unit" ]] && grep -Fq -- ' -U yt-dlp' "$unit" && ! grep -Fq 'yt-dlp[default]' "$unit"; then
    sed -i 's| -U yt-dlp$| -U "yt-dlp[default]"|' "$unit"
  fi
  systemctl daemon-reload
  return 0
}

# ================= Служба =================
PIDFILE() { printf '%s' "$INSTALL_DIR/telegram-bot/data/bot.pid"; }
svc_active() {
  if has_systemd; then systemctl is-active --quiet "$SERVICE"
  else [[ -r "$(PIDFILE)" ]] && kill -0 "$(cat "$(PIDFILE)")" 2>/dev/null; fi
}
svc_start() {
  if has_systemd; then systemctl start "$SERVICE"
  else
    svc_active && return 0
    mkdir -p /tmp/media-dl-bot "$INSTALL_DIR/telegram-bot/data"
    local cmd=("$INSTALL_DIR/venv/bin/python" "$INSTALL_DIR/telegram-bot/bot.py")
    if [[ $EUID -eq 0 ]] && id "$BOT_USER" >/dev/null 2>&1; then
      chown "$BOT_USER:" /tmp/media-dl-bot
      cmd=(runuser -u "$BOT_USER" -- "${cmd[@]}")
    fi
    (cd "$INSTALL_DIR/telegram-bot" && PATH="$INSTALL_DIR/venv/bin:$(dirname "$DENO_BIN"):/usr/local/bin:${PATH:-/usr/bin:/bin}" PYTHONUNBUFFERED=1 nohup "${cmd[@]}" >>data/console.log 2>&1 & echo $! >"$(PIDFILE)")
  fi
}
svc_stop() {
  if has_systemd; then systemctl stop "$SERVICE" 2>/dev/null || true
  else
    if svc_active; then kill "$(cat "$(PIDFILE)")" 2>/dev/null || true; sleep 1; fi
    pkill -f "$INSTALL_DIR/telegram-bot/bot.py" 2>/dev/null || true
    rm -f "$(PIDFILE)"
  fi
  return 0
}
svc_restart() { svc_stop; svc_start; }
svc_state() { if ! is_installed; then printf 'не установлен'; elif svc_active; then printf 'работает'; else printf 'остановлен'; fi; }

setup_service() {
  step "Служба systemd"
  mkdir -p /tmp/media-dl-bot; chown "$BOT_USER:" /tmp/media-dl-bot
  if ! has_systemd; then
    warn "systemd не обнаружен (контейнер?). Запускаю в фоне (nohup); управление — через меню."
    svc_restart
    return 0
  fi
  local after="network-online.target"
  [[ "${LOCAL_API:-0}" == 1 ]] && after="$after docker.service"
  cat >"$SYSTEMD_DIR/$SERVICE.service" <<UNIT
[Unit]
Description=Telegram media downloader bot
After=$after
Wants=network-online.target

[Service]
User=$BOT_USER
WorkingDirectory=$INSTALL_DIR/telegram-bot
ExecStart=$INSTALL_DIR/venv/bin/python $INSTALL_DIR/telegram-bot/bot.py
Restart=always
RestartSec=3
Environment=PYTHONUNBUFFERED=1
Environment="PATH=$INSTALL_DIR/venv/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
NoNewPrivileges=true

[Install]
WantedBy=multi-user.target
UNIT
  cat >"$SYSTEMD_DIR/$SERVICE-update.service" <<UNIT
[Unit]
Description=Update yt-dlp for $SERVICE

[Service]
Type=oneshot
User=$BOT_USER
ExecStart=$INSTALL_DIR/venv/bin/pip install -q -U "yt-dlp[default]"
Environment="PATH=$INSTALL_DIR/venv/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
ExecStartPost=+/bin/systemctl try-restart $SERVICE
UNIT
  cat >"$SYSTEMD_DIR/$SERVICE-update.timer" <<UNIT
[Unit]
Description=Daily yt-dlp update

[Timer]
OnCalendar=daily
RandomizedDelaySec=1h
Persistent=true

[Install]
WantedBy=timers.target
UNIT
  setup_self_update
  systemctl daemon-reload
  systemctl enable --now "$SERVICE-update.timer" >/dev/null
  systemctl enable "$SERVICE" >/dev/null
  systemctl restart "$SERVICE"
  sleep 3
  systemctl --no-pager --lines=10 status "$SERVICE" || true
  ok "Служба $SERVICE запущена, ежедневное обновление yt-dlp включено"
}

# ================= Обновление из Telegram =================
SELF_UPDATE_REQUEST() { printf '%s' "$INSTALL_DIR/telegram-bot/data/update-bot.request"; }

save_trusted_installer() {
  local file="$1" target="$SELF_UPDATE_LIB/install.sh" t
  mkdir -p "$SELF_UPDATE_LIB"
  chmod 755 "$SELF_UPDATE_LIB"
  [[ $EUID -ne 0 ]] || chown root:root "$SELF_UPDATE_LIB"
  t="$(mktemp "$SELF_UPDATE_LIB/.install.XXXXXX")"
  cp -f "$file" "$t"
  chmod 700 "$t"
  [[ $EUID -ne 0 ]] || chown root:root "$t"
  mv -f "$t" "$target"
}

setup_self_update() {
  has_systemd || return 0
  local current t k
  current="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/$(basename "${BASH_SOURCE[0]}")"
  if [[ ! -f "$SELF_UPDATE_LIB/install.sh" ]]; then
    if [[ "$current" == "$INSTALL_DIR/install.sh" ]]; then
      warn "Обновление из Telegram не настроено: запустите свежий установщик командой из README."
      return 0
    fi
    save_trusted_installer "$current"
  fi
  mkdir -p "$SYSTEMD_DIR" "$SELF_UPDATE_STATE" "$INSTALL_DIR/telegram-bot/data"
  chmod 755 "$SELF_UPDATE_STATE"
  [[ $EUID -ne 0 ]] || chown root:root "$SELF_UPDATE_STATE"

  t="$(mktemp "$SELF_UPDATE_LIB/.run.XXXXXX")"
  {
    printf '#!/usr/bin/env bash\n'
    printf 'exec /usr/bin/env -i PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin HOME=/root'
    for k in INSTALL_DIR CONF_DIR BACKUP_DIR SYSTEMD_DIR BOT_USER SELF_UPDATE_LIB SELF_UPDATE_STATE REPO BRANCH API_PORT; do
      printf ' %s=%q' "$k" "${!k}"
    done
    printf ' FORCE_DOWNLOAD=1 /bin/bash %q self-update --yes\n' "$SELF_UPDATE_LIB/install.sh"
  } >"$t"
  chmod 700 "$t"
  [[ $EUID -ne 0 ]] || chown root:root "$t"
  mv -f "$t" "$SELF_UPDATE_LIB/run-update"

  cat >"$SYSTEMD_DIR/$SERVICE-selfupdate.service" <<UNIT
[Unit]
Description=Update $SERVICE on administrator request

[Service]
Type=oneshot
User=root
WorkingDirectory=/
ExecStart=$SELF_UPDATE_LIB/run-update
TimeoutStartSec=30min
UNIT
  cat >"$SYSTEMD_DIR/$SERVICE-selfupdate.path" <<UNIT
[Unit]
Description=Watch for $SERVICE update requests

[Path]
PathExists=$(SELF_UPDATE_REQUEST)
Unit=$SERVICE-selfupdate.service

[Install]
WantedBy=multi-user.target
UNIT
  systemctl daemon-reload
  systemctl enable --now "$SERVICE-selfupdate.path" >/dev/null
  ok "Обновление из Telegram включено"
}

write_self_update_state() {
  local t
  mkdir -p "$SELF_UPDATE_STATE"
  chmod 755 "$SELF_UPDATE_STATE"
  t="$(mktemp "$SELF_UPDATE_STATE/.state.XXXXXX")"
  printf '{"status":"%s","code":%s,"time":%s}\n' "$1" "$2" "$(date +%s)" >"$t"
  chmod 644 "$t"
  mv -f "$t" "$SELF_UPDATE_STATE/status.json"
}

do_self_update() {
  check_root
  local req rc=0
  req="$(SELF_UPDATE_REQUEST)"
  # Удаляем запрос с правами пользователя бота: root не должен идти по его символическим ссылкам.
  if [[ $EUID -eq 0 ]] && id "$BOT_USER" >/dev/null 2>&1; then
    runuser -u "$BOT_USER" -- rm -rf -- "$req"
  else
    rm -rf -- "$req"
  fi
  if [[ -e "$req" || -L "$req" ]]; then
    die "Не удалось удалить запрос на обновление"
  fi
  write_self_update_state running 0
  rc=0
  trap - ERR
  set +e
  ( trap 'exit 1' ERR; set -e; FORCE_DOWNLOAD=1; do_update ) </dev/null
  rc=$?
  set -e
  trap 'die "Ошибка в строке $LINENO. Действие прервано."' ERR
  if [[ $rc -eq 0 ]]; then
    write_self_update_state success 0
  else
    write_self_update_state failed "$rc"
  fi
  return "$rc"
}

# ================= Бэкапы =================
backup_list() { # печатает пути, новые сверху
  local f
  shopt -s nullglob
  local files=("$BACKUP_DIR"/media-dl-bot-*.tar.gz)
  shopt -u nullglob
  ((${#files[@]})) || return 0
  for f in "${files[@]}"; do printf '%s\n' "$f"; done | sort -r
}
backup_print() {
  local i=0 f
  while IFS= read -r f; do
    i=$((i+1))
    printf '  %2d) %s  (%s)\n' "$i" "$(basename "$f")" "$(du -h "$f" | cut -f1)"
  done < <(backup_list)
  ((i)) || info "Бэкапов нет в $BACKUP_DIR"
}
sqlite_copy() { # консистентная копия SQLite
  python3 - "$1" "$2" <<'PY'
import sqlite3, sys
src = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
dst = sqlite3.connect(sys.argv[2])
with dst:
    src.backup(dst)
dst.close(); src.close()
PY
}
backup_create() { # печатает путь архива в последней строке stdout (BACKUP_FILE)
  need_installed
  local bot="$INSTALL_DIR/telegram-bot" stage ts f
  ts="$(date +%Y%m%d-%H%M%S)"
  stage="$(mktemp -d)"
  mkdir -p "$stage/backup/data"
  cp -p "$bot/.env" "$stage/backup/.env"
  if [[ -d "$bot/data" ]]; then
    (cd "$bot/data" && tar -cf - --exclude='*.db' --exclude='*.db-wal' --exclude='*.db-shm' \
       --exclude='*.pid' --exclude='*.log' --exclude='*.log.*' --exclude='./update-bot.request' --exclude='./update-bot.pending' .) | (cd "$stage/backup/data" && tar -xf -)
    for f in "$bot"/data/*.db; do
      [[ -e "$f" ]] || continue
      sqlite_copy "$f" "$stage/backup/data/$(basename "$f")"
    done
  fi
  [[ -f "$bot/cookies.txt" ]] && cp -p "$bot/cookies.txt" "$stage/backup/cookies.txt"
  [[ -f "$(VERSION_FILE)" ]] && cp -p "$(VERSION_FILE)" "$stage/backup/.version"
  [[ -f "$BACKUP_CONF" ]] && cp -p "$BACKUP_CONF" "$stage/backup/backup.conf"
  printf 'created=%s\nhost=%s\ninstall_dir=%s\n' "$(date -Is)" "$(hostname)" "$INSTALL_DIR" >"$stage/backup/MANIFEST"
  ( umask 077; mkdir -p "$BACKUP_DIR" ); chmod 700 "$BACKUP_DIR"
  BACKUP_FILE="$BACKUP_DIR/media-dl-bot-$ts.tar.gz"
  ( umask 077; tar -czf "$BACKUP_FILE" -C "$stage" backup )
  chmod 600 "$BACKUP_FILE"
  rm -rf "$stage"
  ok "Бэкап создан: $BACKUP_FILE ($(du -h "$BACKUP_FILE" | cut -f1))"
}
backup_prune() {
  local keep="${1:-}" i=0 f
  [[ "$keep" =~ ^[0-9]+$ && "$keep" -ge 1 ]] || return 0
  while IFS= read -r f; do
    i=$((i+1)); ((i > keep)) && { rm -f "$f"; info "Удалён старый бэкап $(basename "$f")"; }
  done < <(backup_list)
  return 0
}
backup_send() { # отправить архив админам-владельцам через Bot API
  local file="$1" id sent=0
  load_existing_env
  [[ -n "$BOT_TOKEN" ]] || { warn "Нет токена бота — не могу отправить"; return 1; }
  [[ -n "$ADMIN_IDS" ]] || { warn "ADMIN_IDS пуст — некому отправить"; return 1; }
  local lim=$((50*1024*1024)); [[ "${LOCAL_API:-0}" == 1 ]] && lim=$((2000*1024*1024))
  (( $(stat -c %s "$file") <= lim )) || { warn "Файл больше лимита Bot API"; return 1; }
  IFS=',' read -ra ids <<<"$ADMIN_IDS"
  for id in "${ids[@]}"; do
    if curl -fsS --max-time 120 -F "chat_id=$id" -F "document=@$file" \
         -F "caption=🗄 Бэкап media-dl-bot ($(hostname), $(date '+%F %T'))" \
         "$(api_base)/bot${BOT_TOKEN}/sendDocument" >/dev/null 2>&1; then
      ok "Отправлено админу $id"; sent=$((sent+1))
    else warn "Не удалось отправить админу $id (он должен написать боту /start)"; fi
  done
  ((sent > 0))
}
backup_resolve() { # номер из списка или путь → печатает путь
  local sel="$1" f
  if [[ "$sel" =~ ^[0-9]+$ ]]; then
    f="$(backup_list | sed -n "${sel}p")"
    [[ -n "$f" ]] || die "Нет бэкапа №$sel"
  else f="$sel"; fi
  [[ -f "$f" ]] || die "Файл не найден: $f"
  printf '%s' "$f"
}
backup_restore() { # backup_restore АРХИВ
  local file="$1" stage bot="$INSTALL_DIR/telegram-bot" was=0
  stage="$(mktemp -d)"
  tar -xzf "$file" -C "$stage" || { rm -rf "$stage"; die "Архив повреждён: $file"; }
  [[ -f "$stage/backup/.env" ]] || { rm -rf "$stage"; die "В архиве нет backup/.env — это не бэкап media-dl-bot"; }
  svc_active && was=1
  is_installed && svc_stop
  mkdir -p "$bot/data"
  rm -f "$bot"/data/*.db-wal "$bot"/data/*.db-shm
  cp -p "$stage/backup/.env" "$bot/.env"; chmod 600 "$bot/.env"
  (cd "$stage/backup/data" && tar -cf - .) | (cd "$bot/data" && tar -xf -)
  [[ -f "$stage/backup/cookies.txt" ]] && cp -p "$stage/backup/cookies.txt" "$bot/cookies.txt"
  [[ -f "$stage/backup/backup.conf" && ! -f "$BACKUP_CONF" ]] && { mkdir -p "$CONF_DIR"; cp -p "$stage/backup/backup.conf" "$BACKUP_CONF"; }
  rm -rf "$stage"
  as_owner "$bot"
  ok "Восстановлено из $(basename "$file")"
  if [[ -x "$INSTALL_DIR/venv/bin/python" ]] && { [[ $was == 1 ]] || has_systemd; }; then
    svc_start && ok "Бот запущен"
  fi
  return 0
}

do_backup() {
  check_root
  local c
  if [[ -z "$ACTION_FROM_CLI" ]] && have_tty; then
    printf '%s\n' "  1) Создать бэкап" "  2) Создать и отправить админам в Telegram" \
      "  3) Отправить существующий бэкап в Telegram" "  4) Список бэкапов" "  5) Удалить старые (оставить N)" "  0) Назад" >"$TTY"
    ask c "Выберите" "1"
    case "$c" in
      1) backup_create ;;
      2) backup_create; backup_send "$BACKUP_FILE" || true ;;
      3) backup_print; ask c "Номер бэкапа" "1"; backup_send "$(backup_resolve "$c")" || true ;;
      4) backup_print ;;
      5) ask c "Сколько последних оставить" "7"; backup_prune "$c" ;;
    esac
    return 0
  fi
  backup_create
  [[ $SEND_BACKUP == 1 ]] && { backup_send "$BACKUP_FILE" || true; }
  [[ -n "$KEEP_N" ]] && backup_prune "$KEEP_N"
  return 0
}
do_restore() {
  check_root
  local sel="${ARGS[0]:-}" file
  if [[ -z "$sel" ]]; then
    have_tty || die "Укажите номер или путь: install.sh restore N|ПУТЬ"
    backup_print
    ask sel "Номер бэкапа или путь к архиву (0 — отмена)" "1"
    [[ "$sel" == 0 ]] && return 0
  fi
  file="$(backup_resolve "$sel")"
  confirm "Восстановить $(basename "$file")? Текущие .env и data будут заменены (бот будет остановлен)" N \
    || { info "Отменено"; return 0; }
  if is_installed; then info "Страховочный бэкап текущего состояния"; backup_create; fi
  backup_restore "$file"
}
do_autobackup() {
  check_root
  local mode="${ARGS[0]:-}" keep="${KEEP_N:-}"
  [[ -z "$keep" && -r "$BACKUP_CONF" ]] && keep="$(sed -n 's/^KEEP=//p' "$BACKUP_CONF")"
  keep="${keep:-7}"
  if [[ -z "$mode" ]] && have_tty; then
    local cur="выключен"
    has_systemd && systemctl is-enabled --quiet "$SERVICE-backup.timer" 2>/dev/null \
      && cur="$(sed -n 's/^OnCalendar=//p' "$SYSTEMD_DIR/$SERVICE-backup.timer" 2>/dev/null)"
    info "Сейчас: $cur, хранить: $keep"
    printf '%s\n' "  1) Ежедневно" "  2) Еженедельно" "  3) Выключить" "  0) Назад" >"$TTY"
    local c; ask c "Выберите" "1"
    case "$c" in 1) mode=daily ;; 2) mode=weekly ;; 3) mode=off ;; *) return 0 ;; esac
    [[ "$mode" != off ]] && ask keep "Сколько последних бэкапов хранить" "$keep"
  fi
  [[ "$keep" =~ ^[0-9]+$ && "$keep" -ge 1 ]] || die "Неверное число бэкапов: $keep"
  case "$mode" in
    off)
      has_systemd && systemctl disable --now "$SERVICE-backup.timer" >/dev/null 2>&1 || true
      rm -f "$SYSTEMD_DIR/$SERVICE-backup".{service,timer}
      has_systemd && systemctl daemon-reload
      ok "Автобэкап выключен"; return 0 ;;
    daily|weekly) ;;
    *) die "autobackup daily|weekly|off [--keep N]" ;;
  esac
  mkdir -p "$CONF_DIR"; chmod 700 "$CONF_DIR"
  printf 'SCHEDULE=%s\nKEEP=%s\n' "$mode" "$keep" >"$BACKUP_CONF"
  if ! has_systemd; then
    warn "systemd нет. Добавьте в crontab root:"
    printf '  %s\n' "0 4 * * $([[ $mode == weekly ]] && echo 0 || echo '*') bash $INSTALL_DIR/install.sh backup --yes --keep $keep"
    return 0
  fi
  cat >"$SYSTEMD_DIR/$SERVICE-backup.service" <<UNIT
[Unit]
Description=Backup $SERVICE

[Service]
Type=oneshot
ExecStart=/bin/bash $INSTALL_DIR/install.sh backup --yes --keep $keep
UNIT
  cat >"$SYSTEMD_DIR/$SERVICE-backup.timer" <<UNIT
[Unit]
Description=Scheduled backup of $SERVICE

[Timer]
OnCalendar=$mode
RandomizedDelaySec=30m
Persistent=true

[Install]
WantedBy=timers.target
UNIT
  systemctl daemon-reload
  systemctl enable --now "$SERVICE-backup.timer" >/dev/null
  ok "Автобэкап: $mode, хранить последние $keep"
}

# ================= Действия =================
do_install() {
  check_root; detect_os
  load_existing_env
  configure
  install_packages
  fetch_sources
  setup_user_venv
  ensure_deno
  write_env
  setup_local_api
  setup_service
  printf '\n%s\n' "${G}${W}🎉 Готово!${N} Откройте бота${BOT_NAME:+ @$BOT_NAME} в Telegram и нажмите /start."
  printf '%s\n' "Меню управления: sudo bash $INSTALL_DIR/install.sh"
}

do_update() {
  check_root; need_installed; detect_os
  step "Бэкап перед обновлением"; backup_create
  fetch_sources; setup_user_venv
  ensure_deno
  ensure_service_path
  setup_self_update
  svc_restart && ok "Бот обновлён и перезапущен ($(local_version))"
}

apply_config() { write_env; setup_local_api; svc_restart && ok "Настройки применены, бот перезапущен"; }
do_config() {
  check_root; need_installed
  load_existing_env
  if [[ $ASSUME_YES -eq 1 ]] || ! have_tty; then
    validate_token || die "Неверный токен"; apply_config; return 0
  fi
  local c
  while :; do
    printf '\n%s\n' "${W}Настройки:${N}" \
      "  1) Токен бота        ($(mask "$BOT_TOKEN"))" \
      "  2) Админы            (${ADMIN_IDS:-нет})" \
      "  3) Доступ            (${ALLOWED_USERS:-все})" \
      "  4) Лимит размера     (${MAX_FILE_MB:-50} МБ)" \
      "  5) Режим 50МБ/2ГБ    ($([[ ${LOCAL_API:-0} == 1 ]] && echo '2 ГБ, локальный API' || echo '50 МБ'))" \
      "  0) Назад" >"$TTY"
    ask c "Выберите" "0"
    case "$c" in
      1) local SAVED="${LOCAL_API:-0}"; BOT_TOKEN=""; LOCAL_API=0; cfg_token; LOCAL_API="$SAVED" ;;
      2) cfg_admins ;;
      3) cfg_allowed ;;
      4) cfg_maxmb ;;
      5) cfg_mode ;;
      0) return 0 ;;
      *) warn "Нет такого пункта"; continue ;;
    esac
    apply_config
  done
}

do_status() {
  if has_systemd; then systemctl --no-pager status "$SERVICE" || true
  else info "Бот: $(svc_state)"; fi
  return 0
}

do_logs() {
  local f="$INSTALL_DIR/telegram-bot/data/bot.log" c
  if [[ $FOLLOW == 0 && -z "$ACTION_FROM_CLI" ]] && have_tty; then
    printf '%s\n' "  1) Последние 100 строк" "  2) В реальном времени (Ctrl+C — выход)" >"$TTY"
    ask c "Выберите" "1"; [[ "$c" == 2 ]] && FOLLOW=1
  fi
  trap ':' INT
  if has_systemd; then
    if [[ $FOLLOW == 1 ]]; then journalctl -u "$SERVICE" -n 30 -f || true
    else journalctl -u "$SERVICE" -n 100 --no-pager || true; fi
  elif [[ -f "$f" ]]; then
    if [[ $FOLLOW == 1 ]]; then tail -n 30 -f "$f" || true; else tail -n 100 "$f"; fi
  else warn "Логов нет"; fi
  trap - INT
  return 0
}

do_toggle() {
  check_root; need_installed
  if svc_active; then svc_stop; ok "Бот остановлен"; else svc_start; ok "Бот запущен"; fi
}

do_ytdlp() {
  check_root; need_installed
  ensure_deno
  ensure_service_path
  "$INSTALL_DIR/venv/bin/pip" install -q -U "yt-dlp[default]"
  as_owner "$INSTALL_DIR/venv"
  ok "yt-dlp $("$INSTALL_DIR/venv/bin/python" -m yt_dlp --version)"
  svc_active && svc_restart && ok "Бот перезапущен"
  return 0
}

do_check() {
  load_existing_env
  local m t
  step "Проверка системы"
  printf '  %-18s %s\n' "Диск:" "$(df -h "$( [[ -d $INSTALL_DIR ]] && echo "$INSTALL_DIR" || echo / )" | awk 'NR==2{print $4" свободно из "$2" ("$5" занято)"}')"
  printf '  %-18s %s\n' "Временные файлы:" "$(df -h /tmp | awk 'NR==2{print $4" свободно"}')"
  printf '  %-18s %s\n' "RAM:" "$(free -m 2>/dev/null | awk '/^Mem:/{print $7" МБ доступно из "$2" МБ"}')"
  m="$(command -v ffmpeg >/dev/null && ffmpeg -version 2>/dev/null | head -1 | awk '{print $3}' || true)"
  printf '  %-18s %s\n' "ffmpeg:" "${m:-${R}нет${N}}"
  printf '  %-18s %s\n' "python3:" "$(python3 --version 2>&1 | awk '{print $2}')"
  m="$("$INSTALL_DIR/venv/bin/python" -m yt_dlp --version 2>/dev/null || true)"
  printf '  %-18s %s\n' "yt-dlp:" "${m:-нет}"
  t="$(find_deno || true)"
  m=""
  [[ -z "$t" ]] || m="$(deno_version "$t" || true)"
  if [[ -z "$m" ]]; then
    printf '  %-18s %s\n' "deno:" "${Y}нет${N}"
  elif ! deno_version_ge "$m" 2.3.0; then
    printf '  %-18s %s\n' "deno:" "${Y}$m ($t), устарел; нужна версия 2.3.0 или новее${N}"
  else
    printf '  %-18s %s\n' "deno:" "$m ($t)"
  fi
  t=""
  if [[ -x "$INSTALL_DIR/venv/bin/python" ]]; then
    t="$("$INSTALL_DIR/venv/bin/python" -c 'from importlib.metadata import version; print(version("yt-dlp-ejs"))' 2>/dev/null || true)"
  fi
  printf '  %-18s %s\n' "yt-dlp-ejs:" "${t:-нет}"
  printf '  %-18s %s\n' "Служба:" "$(svc_state)$(has_systemd || echo ' (без systemd)')"
  if has_systemd && is_installed; then
    m="$(systemctl show -p NRestarts --value "$SERVICE" 2>/dev/null || true)"
    printf '  %-18s %s\n' "Перезапусков:" "${m:-?}"
  fi
  if [[ -n "$BOT_TOKEN" ]]; then
    t="$(curl -fsS --max-time 10 "$(api_base)/bot${BOT_TOKEN}/getMe" 2>/dev/null || true)"
    if [[ "$t" == *'"ok":true'* ]]; then m="${G}OK${N} @$(sed -n 's/.*"username":"\([^"]*\)".*/\1/p' <<<"$t")"
    else m="${R}недоступен или токен неверный${N}"; fi
    printf '  %-18s %s\n' "Bot API ($(api_base | sed 's#https\?://##')):" "$m"
  fi
  if [[ -n "$GITHUB_TOKEN" ]]; then
    gh_token_valid "$GITHUB_TOKEN" && m="${G}OK${N}" || m="${R}нет доступа${N}"
  else m="не сохранён"; fi
  printf '  %-18s %s\n' "GitHub-токен:" "$m"
  printf '  %-18s %s\n' "Бэкапов:" "$(backup_list | wc -l) в $BACKUP_DIR"
  return 0
}

do_uninstall() {
  check_root
  local keepb="${KEEP_BACKUPS:-}" a
  if [[ $ASSUME_YES -eq 0 ]]; then
    have_tty || die "Для удаления без терминала используйте --yes"
    warn "Будут удалены служба, каталог $INSTALL_DIR и пользователь $BOT_USER."
    if [[ -z "$keepb" ]]; then confirm "Сохранить бэкапы в $BACKUP_DIR?" Y && keepb=1 || keepb=0; fi
    if [[ $keepb == 1 ]] && is_installed && confirm "Сделать финальный бэкап данных (.env, база) перед удалением?" Y; then
      backup_create
    fi
    ask a "Для подтверждения введите «да»" ""
    [[ "$a" == "да" ]] || { info "Отменено"; return 0; }
  else
    keepb="${keepb:-1}"
    [[ $keepb == 1 ]] && is_installed && backup_create
  fi
  svc_stop
  if has_systemd; then
    systemctl disable --now "$SERVICE" "$SERVICE-update.timer" "$SERVICE-backup.timer" "$SERVICE-selfupdate.path" >/dev/null 2>&1 || true
    rm -f "$SYSTEMD_DIR/$SERVICE".service "$SYSTEMD_DIR/$SERVICE"-{update,backup}.{service,timer}
    rm -f "$SYSTEMD_DIR/$SERVICE-selfupdate.service" "$SYSTEMD_DIR/$SERVICE-selfupdate.path"
    rm -f "$SYSTEMD_DIR/$SERVICE.service.d/10-media-dl-path.conf" "$SYSTEMD_DIR/$SERVICE-update.service.d/10-media-dl-path.conf"
    rmdir "$SYSTEMD_DIR/$SERVICE.service.d" "$SYSTEMD_DIR/$SERVICE-update.service.d" 2>/dev/null || true
    systemctl daemon-reload
  fi
  command -v docker >/dev/null 2>&1 && docker rm -f "$API_CONTAINER" >/dev/null 2>&1 || true
  rm -rf "$INSTALL_DIR" "$SELF_UPDATE_LIB" "$SELF_UPDATE_STATE"
  [[ $EUID -eq 0 ]] && userdel "$BOT_USER" 2>/dev/null || true
  if [[ $keepb == 1 ]]; then ok "Бэкапы сохранены в $BACKUP_DIR"
  else rm -rf "$BACKUP_DIR"; rm -f "$BACKUP_CONF"; fi
  if [[ -s "$GH_TOKEN_FILE" && $ASSUME_YES -eq 0 ]] && confirm "Удалить сохранённый токен GitHub?" N; then
    rm -rf "$CONF_DIR"
  fi
  ok "Бот удалён"
}

# ================= Меню =================
header() {
  local upd=""
  [[ -n "$GITHUB_TOKEN" ]] && is_installed && update_available && upd="  ${Y}${W}⬆ доступно обновление (пункт 2)${N}"
  local st; st="$(svc_state)"
  case "$st" in работает) st="${G}● $st${N}" ;; остановлен) st="${R}● $st${N}" ;; *) st="${Y}○ $st${N}" ;; esac
  local v; v="$(local_version)"; [[ "$v" =~ ^[0-9a-f]{40} ]] && v="${v:0:7}${v:40}"
  printf '\n%s\n' "${C}${W}══════ media-dl-bot: управление ══════${N}" >"$TTY"
  printf '%s\n' " Статус:  $st" " Версия:  $v$upd" " Каталог: $INSTALL_DIR" >"$TTY"
}
MENU_ITEMS=(
  "Выход" "Установить" "Обновить бота" "Изменить настройки" "Статус" "Логи" "Перезапустить"
  "Остановить/Запустить" "Обновить yt-dlp и Deno" "Создать бэкап" "Восстановить из бэкапа"
  "Автобэкап по расписанию" "Токен GitHub" "Проверка системы" "Удалить"
)
MENU_ACTIONS=(exit install update config status logs restart toggle ytdlp backup restore autobackup github-token check uninstall)
run_action() { # выполнить действие в подшелле, ошибка не закрывает меню
  local rc=0
  set +e
  ( set -e; dispatch "$1" ); rc=$?
  set -e
  [[ $rc -eq 0 ]] || warn "Действие завершилось с ошибкой (код $rc)"
  return 0
}
menu() {
  local c i
  while :; do
    header
    for i in $(seq 1 $((${#MENU_ITEMS[@]} - 1))) 0; do
      printf '  %s%2d%s) %s\n' "$W" "$i" "$N" "${MENU_ITEMS[$i]}" >"$TTY"
    done
    ask c "Выберите пункт" ""
    [[ "$c" =~ ^[0-9]+$ && "$c" -lt ${#MENU_ITEMS[@]} ]] || { warn "Введите номер пункта"; continue; }
    [[ "$c" == 0 ]] && exit 0
    step "${MENU_ITEMS[$c]}"
    ARGS=(); FOLLOW=0
    run_action "${MENU_ACTIONS[$c]}"
    pause
  done
}

dispatch() {
  case "$1" in
    install) do_install ;;
    update) do_update ;;
    self-update) do_self_update ;;
    config|reconfigure) do_config ;;
    status) do_status ;;
    logs) do_logs ;;
    restart) check_root; need_installed; svc_restart; ok "Бот перезапущен" ;;
    stop) check_root; svc_stop; ok "Бот остановлен" ;;
    start) check_root; need_installed; svc_start; ok "Бот запущен" ;;
    toggle) do_toggle ;;
    ytdlp|update-ytdlp) do_ytdlp ;;
    backup) do_backup ;;
    backups) backup_print ;;
    restore) do_restore ;;
    autobackup) do_autobackup ;;
    github-token|gh-token) do_github_token ;;
    check|doctor) do_check ;;
    uninstall) do_uninstall ;;
    menu) menu ;;
    help) usage ;;
    *) die "Неизвестная команда: $1 (см. --help)" ;;
  esac
}

main() {
  parse_args "$@"
  ACTION_FROM_CLI="$ACTION"
  gh_token_load
  gh_token_autosave
  if [[ -z "$ACTION" ]]; then
    if have_tty; then menu; else ACTION=install; fi
  fi
  dispatch "$ACTION"
}

[[ -n "${MDL_SOURCED:-}" ]] || main "$@"
