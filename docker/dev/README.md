# Local Docker environment for Press

A Frappe **v15.59.0** bench in Docker with this repo installed as the `press` app, for local development.
It runs alongside the Frappe v13 `bizkit_*` stack from `docker-env`: containers are named `press_*` and
use different host ports.

## Prerequisites

- Docker with Compose v2 (on Windows: Docker Desktop with WSL integration enabled, and run everything
  from the WSL shell, not PowerShell)
- `make`

No GitHub SSH key is needed: Frappe is cloned from public GitHub over HTTPS.

## First run

```sh
cd docker/dev
cp .env.example .env     # optional; edit paths, passwords or ports
make install             # build image, start containers, create bench + site (takes a while)
make start               # runs bench start; leave it running
```

Add `127.0.0.1 press.localhost` to your hosts file if your system doesn't resolve `*.localhost`
(on Windows: `C:\Windows\System32\drivers\etc\hosts`). Then open <http://press.localhost:8010/app> and log in
as `Administrator` / `admin` (the `ADMIN_PASSWORD` in `.env`). The dashboard is at
<http://press.localhost:8010/dashboard>.

## Commands

| Command | What it does |
|---|---|
| `make install` | `build` + `up` + `init` |
| `make up` / `make down` | Start / stop the containers |
| `make start` | `bench start` in the container (web, socketio, workers, scheduler) |
| `make shell` | Shell in the bench folder, as the `frappe` user |
| `make init` | Set up bench and `press.localhost`; each step is skipped if already done, so it is safe to rerun |
| `make test` | Create `test_site` if needed and run all press tests on it (exits non-zero on failure; the full suite needs `make start` running for background jobs) |
| `make test MODULE=press.press.doctype.site.test_site` | Run one test module |
| `make build` | Rebuild the image |
| `make clean` | Remove the containers and the MariaDB volume (all site databases); keeps the bench folder |

## How it fits together

| Piece | Where |
|---|---|
| Bench folder | `BENCH_PATH` on the host (default `~/press-bench`), mounted at `/home/frappe/frappe-bench` |
| Press code | This repo, mounted at `apps/press`; edits on the host are live in the container |
| MariaDB 10.6 | `press_mariadb`, host port `3317` (root password `MYSQL_PASSWORD`) |
| Redis | `press_redis_cache`, `press_redis_queue` |
| Web / socketio | host ports `8010` / `9010` (socketio uses the same port number inside the container, because browsers connect to it directly) |

`init.sh` does the bench setup; the Makefile runs it inside the container.

## Dashboard development

```sh
make shell
cd apps/press/dashboard && yarn dev --host
```

Vite is published on host port `8090`. After dashboard changes that should be served by Frappe itself,
run `bench build --app press` in `make shell`. The same applies after changing `SOCKETIO_PORT`: the
dashboard compiles that port in.

Run `yarn` and `node` only inside the container. `node_modules` lives in this repo checkout, which the
container shares; packages installed on a macOS host contain macOS binaries that fail inside the
container, and the reverse.

## Not covered

- Provisioning real servers. Press talks to servers through the Agent and Ansible; those operations still
  need reachable servers and credentials.
- `press/docker/*` is unrelated: those are templates Press renders to build images for customer benches.

## Starting over

```sh
make clean            # removes containers and the MariaDB data volume
rm -rf ~/press-bench  # the bench folder (BENCH_PATH)
make install
```
