#!/usr/bin/env bash
# shellcheck disable=SC2016,SC2012
# Функциональные тесты install.sh без systemd/root: bash tests/test_install.sh
set -u
HERE="$(cd "$(dirname "$0")/.." && pwd)"
T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
export NO_ROOT_CHECK=1 INSTALL_DIR="$T/opt" CONF_DIR="$T/etc" BACKUP_DIR="$T/bak" SYSTEMD_DIR="$T/sd"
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

# удаление с сохранением бэкапов
run uninstall --yes >/dev/null
check "uninstall: каталог удалён" '[[ ! -d "$INSTALL_DIR" ]]'
check "uninstall: бэкапы сохранены" '[[ $(ls "$BACKUP_DIR" | wc -l) -ge 1 ]]'

echo "пройдено: $pass, ошибок: $fail"; [[ $fail == 0 ]]
