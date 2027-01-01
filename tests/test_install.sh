#!/usr/bin/env bash
# shellcheck disable=SC2016,SC2012
# Функциональные тесты install.sh без systemd/root: bash tests/test_install.sh
set -u
HERE="$(cd "$(dirname "$0")/.." && pwd)"
T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
export NO_ROOT_CHECK=1 INSTALL_DIR="$T/opt" CONF_DIR="$T/etc" BACKUP_DIR="$T/bak" SYSTEMD_DIR="$T/sd" SELF_UPDATE_LIB="$T/lib" SELF_UPDATE_STATE="$T/selfstate"
fail=0; pass=0
check() { if eval "$2"; then pass=$((pass+1)); echo "ok   - $1"; else fail=$((fail+1)); echo "FAIL - $1"; fi; }
run() { bash "$HERE/install.sh" "$@" </dev/null; }

# фейковая установка
mkdir -p "$INSTALL_DIR/telegram-bot/data"
printf 'BOT_TOKEN=1:x\nADMIN_IDS=1\nALLOWED_USERS=\nMAX_FILE_MB=50\nLOCAL_API_URL=\nMAX_CONCURRENT=3\n' >"$INSTALL_DIR/telegram-bot/.env"
echo "cookie" >"$INSTALL_DIR/telegram-bot/data/cookies.txt"
python3 -c "import sqlite3;c=sqlite3.connect('$INSTALL_DIR/telegram-bot/data/bot.db');c.execute('pragma journal_mode=wal');c.execute('create table u(id)');c.execute('insert into u values (42)');c.commit()"
echo "abc1234 2026-10-30" >"$INSTALL_DIR/.version"

# диспетчер
check "help" 'run --help | grep -q "autobackup daily"'
check "неизвестная команда → ошибка" '! run foobar 2>/dev/null'
check "backups пусто" 'run backups | grep -q "Бэкапов нет"'

# бэкап
run backup --yes >/dev/null
B="$(ls "$BACKUP_DIR"/*.tar.gz | head -1)"
check "бэкап создан" '[[ -f "$B" ]]'
check "бэкап 600" '[[ $(stat -c %a "$B") == 600 ]]'
check "каталог бэкапов 700" '[[ $(stat -c %a "$BACKUP_DIR") == 700 ]]'
check "в архиве .env, db, cookies" 'tar -tzf "$B" | grep -q backup/.env && tar -tzf "$B" | grep -q data/bot.db && tar -tzf "$B" | grep -q cookies.txt'
check "список" 'run backups | grep -q " 1) media-dl-bot-"'

# порча и восстановление
python3 -c "import sqlite3;c=sqlite3.connect('$INSTALL_DIR/telegram-bot/data/bot.db');c.execute('delete from u');c.commit()"
echo "BOT_TOKEN=broken" >"$INSTALL_DIR/telegram-bot/.env"
sleep 1
run restore 1 --yes >/dev/null
check "restore: .env" 'grep -q "MAX_CONCURRENT=3" "$INSTALL_DIR/telegram-bot/.env"'
check "restore: база" '[[ $(python3 -c "import sqlite3;print(sqlite3.connect(\"$INSTALL_DIR/telegram-bot/data/bot.db\").execute(\"select id from u\").fetchone()[0])") == 42 ]]'
check "restore: страховочный бэкап" '[[ $(ls "$BACKUP_DIR" | wc -l) == 2 ]]'
cp "$B" "$T/custom.tar.gz"
check "restore по пути" 'run restore "$T/custom.tar.gz" --yes >/dev/null'
check "restore мусора → ошибка" 'echo x >"$T/bad.tar.gz"; ! run restore "$T/bad.tar.gz" --yes >/dev/null 2>&1'
sleep 1; run backup --yes --keep 2 >/dev/null
check "ротация --keep 2" '[[ $(ls "$BACKUP_DIR" | wc -l) == 2 ]]'

# токен GitHub (без сети)
MDL_SOURCED=1 SKIP_GH_VALIDATE=1 bash -c ". '$HERE/install.sh'; gh_token_save ghp_TESTTOKEN123456 >/dev/null"
check "токен сохранён" '[[ $(cat "$CONF_DIR/github_token") == ghp_TESTTOKEN123456 ]]'
check "файл токена 600" '[[ $(stat -c %a "$CONF_DIR/github_token") == 600 ]]'
check "каталог токена 700" '[[ $(stat -c %a "$CONF_DIR") == 700 ]]'
check "маска" '[[ $(MDL_SOURCED=1 bash -c ". $HERE/install.sh; mask ghp_TESTTOKEN123456") == "ghp_…3456" ]]'
check "загрузка токена из файла" '[[ $(MDL_SOURCED=1 GITHUB_TOKEN= bash -c ". $HERE/install.sh; gh_token_load; echo \$GITHUB_TOKEN") == ghp_TESTTOKEN123456 ]]'
check "github-token show" 'run github-token show | grep -q "ghp_…3456"'
check "github-token delete" 'run github-token delete --yes >/dev/null && [[ ! -e "$CONF_DIR/github_token" ]]'

# write_env сохраняет доп. ключи
MDL_SOURCED=1 bash -c ". '$HERE/install.sh'; load_existing_env; ADMIN_IDS=7; write_env >/dev/null"
check "write_env: доп. ключи сохранены" 'grep -q MAX_CONCURRENT=3 "$INSTALL_DIR/telegram-bot/.env" && grep -q ADMIN_IDS=7 "$INSTALL_DIR/telegram-bot/.env"'

# автобэкап без systemd → подсказка cron
check "autobackup без systemd" 'run autobackup weekly --keep 3 | grep -q "crontab" && grep -q KEEP=3 "$CONF_DIR/backup.conf"'
check "status" 'run status | grep -q "остановлен"'
check "check" 'run check | grep -q "Бэкапов"'

# обновление из Telegram: отдельные службы systemd (без настоящего systemd)
mkdir -p "$T/src/telegram-bot"
cp "$HERE/telegram-bot/bot.py" "$T/src/telegram-bot/bot.py"
cp "$HERE/install.sh" "$T/src/install.sh"
cat >"$T/mock.sh" <<'SH'
MDL_SOURCED=1
. "$HERE/install.sh"
has_systemd() { return 0; }
systemctl() { printf '%s\n' "$*" >>"$T/systemctl.log"; }
BOT_USER=nonexistent-media-dl-test-user
detect_os() { return 0; }
fetch_sources() {
  [[ "${FORCE_DOWNLOAD:-}" == 1 ]] || die "ожидалась загрузка из репозитория"
  printf 'fetch\n' >>"$T/order"
  [[ -n "$(ls "$BACKUP_DIR"/*.tar.gz 2>/dev/null)" ]] || die "нет бэкапа"
  [[ "${FAIL_FETCH:-0}" == 0 ]] || die "ошибка загрузки"
}
ensure_deno() { return 0; }
setup_user_venv() { printf 'venv\n' >>"$T/order"; }
svc_restart() { printf 'restart\n' >>"$T/order"; }
SH
export HERE T
mock() { bash -c '. "$T/mock.sh"; "$@"' _ "$@"; }
mock setup_self_update >"$T/setup.log" 2>&1
check "self-update: path unit" 'grep -q "PathExists=$INSTALL_DIR/telegram-bot/data/update-bot.request" "$SYSTEMD_DIR/media-dl-bot-selfupdate.path"'
check "self-update: отдельная служба root" 'grep -q "^User=root" "$SYSTEMD_DIR/media-dl-bot-selfupdate.service" && grep -q "$SELF_UPDATE_LIB/run-update" "$SYSTEMD_DIR/media-dl-bot-selfupdate.service"'
check "self-update: включено" 'grep -q "enable --now media-dl-bot-selfupdate.path" "$T/systemctl.log"'
check "self-update: копия установщика 700" '[[ $(stat -c %a "$SELF_UPDATE_LIB/install.sh") == 700 && $(stat -c %a "$SELF_UPDATE_LIB/run-update") == 700 ]]'
check "self-update: обёртка вызывает установщик" 'bash -n "$SELF_UPDATE_LIB/run-update" && grep -q "self-update --yes" "$SELF_UPDATE_LIB/run-update"'
touch "$INSTALL_DIR/telegram-bot/data/update-bot.request"
mock do_self_update >"$T/success.log" 2>&1
check "self-update: запрос удалён" '[[ ! -e "$INSTALL_DIR/telegram-bot/data/update-bot.request" ]]'
check "self-update: загрузка, зависимости, перезапуск" '[[ $(tr "\n" , <"$T/order") == "fetch,venv,restart," ]]'
check "self-update: успех записан" 'grep -q success "$SELF_UPDATE_STATE/status.json"'
: >"$T/order"
touch "$INSTALL_DIR/telegram-bot/data/update-bot.request"
set +e
FAIL_FETCH=1 mock do_self_update >/dev/null 2>&1
# shellcheck disable=SC2034
self_rc=$?
check "self-update: ошибка" '[[ $self_rc != 0 ]]'
check "self-update: ошибка записана без перезапуска" 'grep -q failed "$SELF_UPDATE_STATE/status.json" && ! grep -q restart "$T/order"'

# проверка целостности загружаемого кода
echo old >"$INSTALL_DIR/telegram-bot/bot.py"
local_fetch() { MDL_SOURCED=1 FORCE_DOWNLOAD="" bash -c '. "$T/src/install.sh"; fetch_sources' >/dev/null 2>&1; }
check "fetch: полный bot.py" 'local_fetch && cmp -s "$HERE/telegram-bot/bot.py" "$INSTALL_DIR/telegram-bot/bot.py"'
echo '# truncated' >"$T/src/telegram-bot/bot.py"
check "fetch: обрезанный bot.py отклонён" '! local_fetch && cmp -s "$HERE/telegram-bot/bot.py" "$INSTALL_DIR/telegram-bot/bot.py"'

# Deno и обновление зависимостей: без сети и без изменения системного каталога
mkdir -p "$T/deno-tests"
cat >"$T/deno-test.sh" <<'SH'
. "$T/mock.sh"
DENO_BIN="$T/denobin/deno"
mkdir -p "$T/denobin" "$SYSTEMD_DIR"
PKG=dnf
TEST_ARCH=x86_64
FAIL_DENO_TEST=0 BAD_SUM=0

fake_deno() {
  printf '#!/bin/sh\necho "deno %s (stable, release)"\n' "$2" >"$1"
  chmod 755 "$1"
}
python3 - <<'PY'
import os, zipfile
with zipfile.ZipFile(os.environ["T"]+"/deno.zip","w") as z:
 z.writestr("deno", "#!/bin/sh\necho 'deno 2.9.10 (stable, release)'\n")
PY

uname() { if [[ $# -gt 0 && $1 == -m ]]; then echo "$TEST_ARCH"; else command uname "$@"; fi; }
curl() {
 local out="" url="" a
 while [[ $# -gt 0 ]]; do
   a="$1"; shift
   case "$a" in
     -o) out="$1"; shift ;;
     http*) url="$a" ;;
   esac
 done
 printf '%s\n' "$url" >>"$T/deno-urls"
 [[ "$FAIL_DENO_TEST" != 1 ]] || return 22
 case "$url" in
   https://github.com/denoland/deno/releases/latest)
     printf '%s' 'https://github.com/denoland/deno/releases/tag/v2.9.10' ;;
   *.sha256sum)
     if [[ "$BAD_SUM" == 1 ]]; then
       printf '%064d\n' 0 >"$out"
     else
       sha256sum "$T/deno.zip" >"$out"
     fi ;;
   *.zip) cp "$T/deno.zip" "$out" ;;
   *) return 22 ;;
 esac
}

run_case() {
 case "$1" in
 missing)
   rm -f "$DENO_BIN"
   ensure_deno
   [[ "$(deno_version "$DENO_BIN")" == 2.9.10 && "$(stat -c %a "$DENO_BIN")" == 755 ]] &&
   grep -q 'deno-x86_64-unknown-linux-gnu.zip' "$T/deno-urls" ;;
 current)
   fake_deno "$DENO_BIN" 2.9.10
   : >"$T/deno-urls"
   ensure_deno
   [[ $(wc -l <"$T/deno-urls") == 1 ]] ;;
 old)
   fake_deno "$DENO_BIN" 2.1.0
   ensure_deno
   [[ "$(deno_version "$DENO_BIN")" == 2.9.10 ]] ;;
 arm)
   rm -f "$DENO_BIN"
   TEST_ARCH=aarch64
   ensure_deno
   grep -q 'deno-aarch64-unknown-linux-gnu.zip' "$T/deno-urls" && [[ -x "$DENO_BIN" ]] ;;
 badsum)
   fake_deno "$DENO_BIN" 2.1.0
   BAD_SUM=1
   ensure_deno
   [[ "$(deno_version "$DENO_BIN")" == 2.1.0 ]] ;;
 unsupported)
   rm -f "$DENO_BIN"
   TEST_ARCH=mips
   ensure_deno
   [[ ! -e "$DENO_BIN" ]] ;;
 network)
   rm -f "$DENO_BIN"
   FAIL_DENO_TEST=1
   printf '[Service]\nUser=mediadl\n' >"$SYSTEMD_DIR/$SERVICE.service"
   printf '[Service]\nExecStart=/opt/x/pip install -q -U yt-dlp\n' >"$SYSTEMD_DIR/$SERVICE-update.service"
   : >"$T/order"
   FORCE_DOWNLOAD=1
   do_update
   grep -q restart "$T/order" &&
   grep -q '/usr/local/bin' "$SYSTEMD_DIR/$SERVICE.service.d/10-media-dl-path.conf" &&
   grep -Fq 'yt-dlp[default]' "$SYSTEMD_DIR/$SERVICE-update.service" ;;
 ytdlp)
   rm -f "$DENO_BIN"
   mkdir -p "$INSTALL_DIR/venv/bin"
   cat >"$INSTALL_DIR/venv/bin/pip" <<'PIP'
#!/bin/sh
printf '%s\n' "$*" >>"$T/pipargs"
PIP
   printf '#!/bin/sh\necho 2026.12.12\n' >"$INSTALL_DIR/venv/bin/python"
   chmod +x "$INSTALL_DIR/venv/bin/pip" "$INSTALL_DIR/venv/bin/python"
   trap 'rm -rf "$INSTALL_DIR/venv"' EXIT
   svc_active() { return 1; }
   do_ytdlp
   [[ "$(deno_version "$DENO_BIN")" == 2.9.10 ]] && grep -Fq -- '-U yt-dlp[default]' "$T/pipargs" ;;
 check)
   fake_deno "$DENO_BIN" 2.9.10
   BOT_TOKEN=
   do_check >"$T/check-deno"
   grep -Eq 'deno:.*2.9.10' "$T/check-deno" ;;
 missingcheck)
   find_deno() { return 1; }
   BOT_TOKEN=
   do_check >"$T/check-missing"
   grep -Eq 'deno:.*нет' "$T/check-missing" && grep -q 'yt-dlp:' "$T/check-missing" ;;
 esac
}
# Подгружаем настоящую функцию ensure_deno из установщика.
eval "$(sed -n '/^ensure_deno() {/,/^}/p' "$HERE/install.sh")"
run_case "$@"
SH
for c in missing current old arm badsum unsupported network ytdlp check missingcheck; do
  if bash -c 'source "$T/deno-test.sh" "$1"' _ "$c" >"$T/deno-tests/$c.log" 2>&1; then
    check "deno: $c" true
  else
    check "deno: $c" false
    cat "$T/deno-tests/$c.log"
  fi
done

# удаление с сохранением бэкапов
run uninstall --yes >/dev/null
check "uninstall: каталог удалён" '[[ ! -d "$INSTALL_DIR" ]]'
check "uninstall: бэкапы сохранены" '[[ $(ls "$BACKUP_DIR" | wc -l) -ge 1 ]]'

echo "пройдено: $pass, ошибок: $fail"; [[ $fail == 0 ]]
