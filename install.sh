#!/usr/bin/env bash
# Установщик Telegram-бота media-dl-bot.
#   bash <(curl -fsSL https://raw.githubusercontent.com/samur005/media-downloader/main/install.sh)
#   curl -fsSL -H "Authorization: token $GITHUB_TOKEN" \
#     https://raw.githubusercontent.com/samur005/media-downloader/main/install.sh | sudo GITHUB_TOKEN=$GITHUB_TOKEN bash
set -Eeuo pipefail

REPO="${REPO:-samur005/media-downloader}"
BRANCH="${BRANCH:-main}"
SERVICE="media-dl-bot"
BOT_USER="${BOT_USER:-mediadl}"
INSTALL_DIR="${INSTALL_DIR:-/opt/media-dl-bot}"
API_CONTAINER="telegram-bot-api"
API_PORT="${API_PORT:-8081}"

BOT_TOKEN="${BOT_TOKEN:-}"
ADMIN_IDS="${ADMIN_IDS:-}"
ALLOWED_USERS="${ALLOWED_USERS:-}"
MAX_FILE_MB="${MAX_FILE_MB:-}"
API_ID="${API_ID:-}"
API_HASH="${API_HASH:-}"
GITHUB_TOKEN="${GITHUB_TOKEN:-}"
ASSUME_YES=0
SKIP_VALIDATE=0
ACTION="${ACTION:-}"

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
trap 'die "Ошибка в строке $LINENO. Установка прервана."' ERR

usage() {
  cat <<USAGE
${W}Установщик media-dl-bot${N}

Использование: install.sh [действие] [опции]
Действия: install | update | reconfigure | logs | status | uninstall (без действия — меню)

Опции:
  -y, --yes            неинтерактивный режим (значения из переменных/флагов)
  --token TOKEN        токен бота (BOT_TOKEN)
  --admins IDS         ID владельцев-админов через запятую (ADMIN_IDS)
  --allowed IDS        разрешённые пользователи (ALLOWED_USERS, пусто = все)
  --max-mb N           лимит файла: 50 или до 2000 (MAX_FILE_MB)
  --api-id ID --api-hash HASH   для локального Bot API (до 2 ГБ)
  --dir PATH           каталог установки (INSTALL_DIR, по умолч. /opt/media-dl-bot)
  --skip-validate      не проверять токен через getMe
  -h, --help           эта справка

Пример: BOT_TOKEN=123:abc ADMIN_IDS=111 ./install.sh install --yes
Для приватного репозитория задайте GITHUB_TOKEN.
USAGE
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    install|update|reconfigure|logs|status|uninstall) ACTION="$1" ;;
    -y|--yes) ASSUME_YES=1 ;;
    --token) BOT_TOKEN="$2"; shift ;;
    --admins) ADMIN_IDS="$2"; shift ;;
    --allowed) ALLOWED_USERS="$2"; shift ;;
    --max-mb) MAX_FILE_MB="$2"; shift ;;
    --api-id) API_ID="$2"; shift ;;
    --api-hash) API_HASH="$2"; shift ;;
    --dir) INSTALL_DIR="$2"; shift ;;
    --skip-validate) SKIP_VALIDATE=1 ;;
    -h|--help) usage; exit 0 ;;
    *) die "Неизвестный параметр: $1 (см. --help)" ;;
  esac
  shift
done

# --- ввод из /dev/tty, чтобы работало через curl | bash
TTY=/dev/tty
have_tty() { [[ $ASSUME_YES -eq 0 ]] && { : <"$TTY"; } 2>/dev/null; }
ask() { # ask VAR "вопрос" "по умолчанию"
  local __v="$1" q="$2" def="${3:-}" ans=""
  if ! have_tty; then printf -v "$__v" '%s' "$def"; return; fi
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

has_systemd() { [[ -d /run/systemd/system ]] && command -v systemctl >/dev/null 2>&1; }

check_root() { [[ $EUID -eq 0 ]] || die "Запустите от root: sudo bash install.sh"; }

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
  r="$(curl -fsS --max-time 15 "https://api.telegram.org/bot${BOT_TOKEN}/getMe" 2>/dev/null || true)"
  if [[ "$r" == *'"ok":true'* ]]; then
    BOT_NAME="$(sed -n 's/.*"username":"\([^"]*\)".*/\1/p' <<<"$r")"
    ok "Токен верный: @${BOT_NAME}"
  else
    warn "Telegram отклонил токен (или нет доступа к api.telegram.org)"; return 1
  fi
}

ids_ok() { [[ -z "$1" || "$1" =~ ^[0-9]+([[:space:]]*,[[:space:]]*[0-9]+)*$ ]]; }

load_existing_env() {
  local f="$INSTALL_DIR/telegram-bot/.env" k v
  [[ -f "$f" ]] || return 0
  while IFS='=' read -r k v; do
    case "$k" in
      BOT_TOKEN) [[ -n "$BOT_TOKEN" ]] || BOT_TOKEN="$v" ;;
      ADMIN_IDS) [[ -n "$ADMIN_IDS" ]] || ADMIN_IDS="$v" ;;
      ALLOWED_USERS) [[ -n "$ALLOWED_USERS" ]] || ALLOWED_USERS="$v" ;;
      MAX_FILE_MB) [[ -n "$MAX_FILE_MB" ]] || MAX_FILE_MB="$v" ;;
    esac
  done <"$f"
}

configure() {
  step "Настройка бота"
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

  info "Свой Telegram ID можно узнать у @userinfobot (или командой /id в боте)."
  while :; do
    ask ADMIN_IDS "ID владельцев-админов через запятую" "$ADMIN_IDS"
    ADMIN_IDS="${ADMIN_IDS// /}"
    ids_ok "$ADMIN_IDS" && break; warn "Нужны числа через запятую"; have_tty || die "Неверный ADMIN_IDS"
  done
  [[ -z "$ADMIN_IDS" ]] && warn "Админ не задан — админ-панель будет недоступна"
  while :; do
    ask ALLOWED_USERS "Разрешённые пользователи (ID через запятую, пусто = все)" "$ALLOWED_USERS"
    ALLOWED_USERS="${ALLOWED_USERS// /}"
    ids_ok "$ALLOWED_USERS" && break; warn "Нужны числа через запятую"; have_tty || die "Неверный ALLOWED_USERS"
  done

  local mode="1"
  [[ -n "$MAX_FILE_MB" && "$MAX_FILE_MB" -gt 50 ]] && mode="2"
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
    LOCAL_API=0; MAX_FILE_MB=50
  fi
  if have_tty; then ask INSTALL_DIR "Каталог установки" "$INSTALL_DIR"; fi
}

fetch_sources() {
  step "Загрузка файлов бота"
  local src dest="$INSTALL_DIR/telegram-bot" tmp
  src="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" 2>/dev/null && pwd || true)"
  mkdir -p "$INSTALL_DIR"
  if [[ -n "$src" && -f "$src/telegram-bot/bot.py" && -z "${FORCE_DOWNLOAD:-}" ]]; then
    info "Использую локальные файлы: $src/telegram-bot"
    tmp="$src"
  else
    tmp="$(mktemp -d)"
    local url hdr=()
    if [[ -n "$GITHUB_TOKEN" ]]; then
      url="https://api.github.com/repos/$REPO/tarball/$BRANCH"
      hdr=(-H "Authorization: token $GITHUB_TOKEN" -H "Accept: application/vnd.github+json")
    else
      url="https://codeload.github.com/$REPO/tar.gz/refs/heads/$BRANCH"
    fi
    info "Скачиваю $REPO@$BRANCH"
    curl -fsSL "${hdr[@]}" "$url" | tar -xz -C "$tmp" --strip-components=1 \
      || die "Не удалось скачать репозиторий. Приватный репозиторий? Задайте GITHUB_TOKEN."
  fi
  mkdir -p "$dest"
  # .env, data и cookies сохраняются при обновлении
  (cd "$tmp/telegram-bot" && tar -cf - --exclude=.env --exclude=data --exclude=cookies.txt \
     --exclude=__pycache__ --exclude=.venv .) | (cd "$dest" && tar -xf -)
  cp -f "$tmp/install.sh" "$INSTALL_DIR/install.sh" 2>/dev/null || true
  chmod +x "$INSTALL_DIR/install.sh" 2>/dev/null || true
  [[ "$tmp" != "$src" ]] && rm -rf "$tmp"
  ok "Файлы в $dest"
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
  "$INSTALL_DIR/venv/bin/pip" install -q -U -r "$INSTALL_DIR/telegram-bot/requirements.txt"
  mkdir -p "$INSTALL_DIR/telegram-bot/data"
  chown -R "$BOT_USER:" "$INSTALL_DIR"
  ok "Python-зависимости установлены (yt-dlp $("$INSTALL_DIR/venv/bin/python" -m yt_dlp --version))"
}

write_env() {
  local f="$INSTALL_DIR/telegram-bot/.env" api=""
  [[ "${LOCAL_API:-0}" == 1 ]] && api="http://127.0.0.1:${API_PORT}"
  umask 077
  cat >"$f" <<ENV
BOT_TOKEN=$BOT_TOKEN
ADMIN_IDS=$ADMIN_IDS
ALLOWED_USERS=$ALLOWED_USERS
MAX_FILE_MB=$MAX_FILE_MB
LOCAL_API_URL=$api
COOKIES_FILE=$INSTALL_DIR/telegram-bot/data/cookies.txt
MAX_CONCURRENT=2
PLAYLIST_LIMIT=5
DOWNLOAD_DIR=/tmp/media-dl-bot
ENV
  umask 022
  chown "$BOT_USER:" "$f"; chmod 600 "$f"
  ok ".env записан (chmod 600)"
}

setup_local_api() {
  [[ "${LOCAL_API:-0}" == 1 ]] || return 0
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

setup_service() {
  step "Служба systemd"
  mkdir -p /tmp/media-dl-bot; chown "$BOT_USER:" /tmp/media-dl-bot
  if ! has_systemd; then
    warn "systemd не обнаружен (контейнер?). Запуск вручную:"
    printf '  %s\n' "sudo -u $BOT_USER $INSTALL_DIR/venv/bin/python $INSTALL_DIR/telegram-bot/bot.py" \
      "Обновление yt-dlp: $INSTALL_DIR/venv/bin/pip install -U yt-dlp"
    return 0
  fi
  local after="network-online.target"
  [[ "${LOCAL_API:-0}" == 1 ]] && after="$after docker.service"
  cat >/etc/systemd/system/$SERVICE.service <<UNIT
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
NoNewPrivileges=true

[Install]
WantedBy=multi-user.target
UNIT
  cat >/etc/systemd/system/$SERVICE-update.service <<UNIT
[Unit]
Description=Update yt-dlp for $SERVICE

[Service]
Type=oneshot
User=$BOT_USER
ExecStart=$INSTALL_DIR/venv/bin/pip install -q -U yt-dlp
ExecStartPost=+/bin/systemctl try-restart $SERVICE
UNIT
  cat >/etc/systemd/system/$SERVICE-update.timer <<UNIT
[Unit]
Description=Daily yt-dlp update

[Timer]
OnCalendar=daily
RandomizedDelaySec=1h
Persistent=true

[Install]
WantedBy=timers.target
UNIT
  systemctl daemon-reload
  systemctl enable --now "$SERVICE-update.timer" >/dev/null
  systemctl enable "$SERVICE" >/dev/null
  systemctl restart "$SERVICE"
  sleep 3
  systemctl --no-pager --lines=10 status "$SERVICE" || true
  ok "Служба $SERVICE запущена, ежедневное обновление yt-dlp включено"
}

do_install() {
  check_root; detect_os
  load_existing_env
  configure
  install_packages
  fetch_sources
  setup_user_venv
  write_env
  setup_local_api
  setup_service
  printf '\n%s\n' "${G}${W}🎉 Готово!${N} Откройте бота${BOT_NAME:+ @$BOT_NAME} в Telegram и нажмите /start."
  printf '%s\n' "Повторный запуск установщика: sudo bash $INSTALL_DIR/install.sh"
}

do_update() {
  check_root; detect_os
  fetch_sources; setup_user_venv
  has_systemd && systemctl restart "$SERVICE" && ok "Бот обновлён и перезапущен"
  return 0
}

do_reconfigure() {
  check_root
  load_existing_env
  configure
  write_env; setup_local_api
  has_systemd && systemctl restart "$SERVICE" && ok "Настройки применены"
  return 0
}

do_logs() {
  if has_systemd; then journalctl -u "$SERVICE" -n 100 --no-pager
  else tail -n 100 "$INSTALL_DIR/telegram-bot/data/bot.log" 2>/dev/null || warn "Логов нет"; fi
}

do_uninstall() {
  check_root
  confirm "Удалить бота, службу и каталог $INSTALL_DIR?" N || { info "Отменено"; return 0; }
  if has_systemd; then
    systemctl disable --now "$SERVICE" "$SERVICE-update.timer" >/dev/null 2>&1 || true
    rm -f /etc/systemd/system/$SERVICE.service /etc/systemd/system/$SERVICE-update.{service,timer}
    systemctl daemon-reload
  fi
  command -v docker >/dev/null 2>&1 && docker rm -f "$API_CONTAINER" >/dev/null 2>&1 || true
  rm -rf "$INSTALL_DIR"
  userdel "$BOT_USER" 2>/dev/null || true
  ok "Бот удалён"
}

menu() {
  printf '%s\n' "${C}${W}══ media-dl-bot: установщик ══${N}"
  if [[ -f "$INSTALL_DIR/telegram-bot/.env" ]] && have_tty; then
    printf '%s\n' "Бот уже установлен в $INSTALL_DIR." "  1) Переустановить" "  2) Обновить" \
      "  3) Изменить настройки" "  4) Логи" "  5) Удалить" "  0) Выход" >"$TTY"
    local c; ask c "Выберите" "2"
    case "$c" in
      1) ACTION=install ;; 2) ACTION=update ;; 3) ACTION=reconfigure ;;
      4) ACTION=logs ;; 5) ACTION=uninstall ;; *) exit 0 ;;
    esac
  else
    ACTION=install
  fi
}

[[ -z "$ACTION" ]] && menu
case "$ACTION" in
  install) do_install ;;
  update) do_update ;;
  reconfigure) do_reconfigure ;;
  logs) do_logs ;;
  status) has_systemd && systemctl --no-pager status "$SERVICE" || true ;;
  uninstall) do_uninstall ;;
esac
