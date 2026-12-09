#!/usr/bin/env bash
# Sets up the bench inside press_app. Runs from the bench folder; every step is skipped
# when already done, so it is safe to rerun. Called by `make init` and `make test`.
#
#   init.sh            bench + press.localhost
#   init.sh test_site  also ensure test_site exists (for `make test`)
set -euo pipefail

FRAPPE_BRANCH=v15.59.0
SITE=press.localhost
DB_HOST=press_mariadb
: "${MYSQL_PASSWORD:?}" "${ADMIN_PASSWORD:?}"

log() { printf '\n==> %s\n' "$*"; }

wait_for_db() {
	for _ in $(seq 60); do
		mysqladmin -h "$DB_HOST" -uroot -p"$MYSQL_PASSWORD" ping >/dev/null 2>&1 && return
		sleep 1
	done
	echo "MariaDB at $DB_HOST did not come up" >&2
	exit 1
}

init_bench() {
	if [ -f Procfile ] && ./env/bin/python -c "import frappe" 2>/dev/null; then
		return
	fi
	if [ -d apps/frappe ]; then
		echo "The bench in BENCH_PATH is incomplete (an earlier 'bench init' likely failed)." >&2
		echo "Delete the BENCH_PATH folder on the host and run 'make init' again." >&2
		exit 1
	fi
	log "Creating bench with Frappe $FRAPPE_BRANCH"
	bench init --frappe-branch "$FRAPPE_BRANCH" --skip-redis-config-generation \
		--ignore-exist --skip-assets --python "$(python -c 'import sys; print(sys.executable)')" .
}

configure_bench() {
	log "Pointing bench at the press_* services"
	bench set-mariadb-host "$DB_HOST"
	bench set-redis-cache-host press_redis_cache:6379
	bench set-redis-queue-host press_redis_queue:6379
	bench set-redis-socketio-host press_redis_queue:6379
	# Browsers connect straight to this port, so it must match the published host port.
	# The dashboard compiles it in: after changing it, run `bench build --app press`.
	bench set-config -g --parse socketio_port "${SOCKETIO_PORT:-9010}"
	# Redis runs in its own containers; no file watcher needed for backend work
	sed -i -E 's/^(redis_cache|redis_queue|redis_socketio|watch):/# \1:/' Procfile
}

register_press() {
	# bench init lists apps/press in apps.txt (the folder exists) without installing it,
	# so check that the package imports rather than trusting apps.txt.
	if ./env/bin/python -c "import press" 2>/dev/null; then
		return
	fi
	log "Registering the mounted press app"
	./env/bin/pip install -e apps/press
	# apps.txt has no trailing newline
	grep -qx press sites/apps.txt || printf '\npress' >>sites/apps.txt
	bench setup requirements --dev
}

install_node_deps() {
	# `bench setup requirements --dev` installs Python dev packages only; press's yarn
	# postinstall also installs the dashboard's packages.
	if [ -d apps/press/dashboard/node_modules ]; then
		return
	fi
	log "Installing press node packages"
	bench setup requirements --node press
}

pin_compat() {
	# press pins pyOpenSSL~=23.2 and moto (dev) pulls the newest cryptography; together they crash on
	# import (AttributeError: GEN_EMAIL). Use Frappe 15.59.0's own pins, which press's OpenSSL usage supports.
	# setuptools>=81 dropped pkg_resources, which google-api-python-client 2.2.0 (Frappe's pin) imports.
	./env/bin/pip install --quiet "cryptography~=44.0.1" "pyOpenSSL~=25.0.0" "setuptools<81"
}

new_site() {
	local site=$1 apps
	if [ ! -d "sites/$site" ]; then
		log "Creating site $site"
		bench new-site "$site" --db-root-password "$MYSQL_PASSWORD" \
			--admin-password "$ADMIN_PASSWORD" --mariadb-user-host-login-scope='%'
	fi
	apps=$(bench --site "$site" list-apps 2>/dev/null || true)
	if ! grep -q '^frappe' <<<"$apps"; then
		echo "Site $site exists but Frappe is not installed on it (an earlier run likely failed)." >&2
		echo "Drop it and rerun: bench drop-site $site --db-root-password <password> --force --no-backup" >&2
		exit 1
	fi
	if ! grep -q '^press' <<<"$apps"; then
		log "Installing press on $site"
		bench --site "$site" install-app press
	fi
	bench --site "$site" set-config developer_mode 1
	bench --site "$site" set-config ignore_csrf 1
	bench --site "$site" set-config allow_tests true
}

wait_for_db
init_bench
configure_bench
register_press
install_node_deps
pin_compat
new_site "$SITE"
bench use "$SITE"

if [ "${1:-}" = test_site ]; then
	new_site test_site
elif [ ! -d apps/frappe/frappe/public/dist ] || [ ! -f apps/press/press/public/dashboard/index.html ]; then
	log "Building assets (first run only; rerun with 'bench build --app press')"
	bench build
fi

log "Done. Run 'make start' and open http://$SITE:${WEB_PORT:-8010}"
