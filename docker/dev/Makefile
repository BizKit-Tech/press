# Local Docker development environment for Press. See README.md.

include .env.example
-include .env

# Make never expands "~"; resolve it so compose and docker get an absolute path.
BENCH_PATH := $(abspath $(patsubst ~/%,$(HOME)/%,$(patsubst ~,$(HOME),$(BENCH_PATH))))
export BENCH_PATH MYSQL_PASSWORD WEB_PORT SOCKETIO_PORT VITE_PORT MARIADB_PORT

PROJECT := press
APP := press_app
BENCH_DIR := /home/frappe/frappe-bench
EXEC := docker exec -u frappe -w $(BENCH_DIR) $(APP)
COMPOSE := docker compose --project-name $(PROJECT)

INIT := docker exec -u frappe -w $(BENCH_DIR) -e MYSQL_PASSWORD=$(MYSQL_PASSWORD) \
	-e ADMIN_PASSWORD=$(ADMIN_PASSWORD) -e WEB_PORT=$(WEB_PORT) -e SOCKETIO_PORT=$(SOCKETIO_PORT) $(APP) bash apps/press/docker/dev/init.sh

.PHONY: help install build clean-build up down shell init start test clean
.DEFAULT_GOAL := help

help:
	@echo "make install      build image, start containers, create bench + press.localhost (first run)"
	@echo "make up / down    start / stop the containers"
	@echo "make start        run 'bench start' (web on http://press.localhost:$(WEB_PORT))"
	@echo "make shell        open a shell in the bench folder"
	@echo "make init         (re)run bench setup; safe to repeat"
	@echo "make test [MODULE=press.press.doctype.x.test_x]   run press tests on test_site"
	@echo "make build        rebuild the image"
	@echo "make clean        remove containers and the database volume (keeps BENCH_PATH)"

build:
	docker build --build-arg UID=$$(id -u) --build-arg GID=$$(id -g) -t press-bench .

clean-build:
	docker build --no-cache --build-arg UID=$$(id -u) --build-arg GID=$$(id -g) -t press-bench .

up:
	mkdir -p "$(BENCH_PATH)"
	$(COMPOSE) up -d --remove-orphans
	# Docker creates the apps/press mountpoint as root; hand the bench folders back to frappe
	docker exec -u root $(APP) chown frappe:frappe $(BENCH_DIR) $(BENCH_DIR)/apps

down:
	$(COMPOSE) stop

shell:
	docker exec -it -u frappe -w $(BENCH_DIR) $(APP) bash

install: build up init

init:
	$(INIT)

start:
	docker exec -it -u frappe -w $(BENCH_DIR) $(APP) bench start

test:
	$(INIT) test_site
	# CI=1: bench run-tests only returns a failing exit code when CI is set
	docker exec -u frappe -w $(BENCH_DIR) -e CI=1 $(APP) \
		bench --site test_site run-tests --app press $(if $(MODULE),--module $(MODULE))

# Removes the containers and the MariaDB volume (all site databases). The bench folder stays.
clean:
	$(COMPOSE) down -v
