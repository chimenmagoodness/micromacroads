# Docker guide

## Services
| Service | Image/build | Port | Notes |
|---|---|---|---|
| `web` | `./Dockerfile` (python:3.12-slim, gunicorn) | host `8000` → container `8000` | Runs `migrate` then gunicorn; healthcheck `GET /healthz/` |
| `db` | `postgres:16-alpine` | internal `db:5432` | Volume `postgres_data`; `pg_isready` healthcheck |
| `redis` | `redis:7-alpine` | internal `redis:6379` | Broker + Celery; `redis-cli ping` healthcheck |
| `celery_worker` | same build | — | `celery -A config worker`; depends on healthy `web` |
| `celery_beat` | same build | — | `celery -A config beat`; schedule: reservation expiry every minute, proposal expiry hourly, overdue invoices hourly, invoice reminders daily, metric collection hourly, performance snapshots daily |

Internal networking uses Compose service names (`db`, `redis`) — never host `localhost`. Dependencies: `web` waits for healthy `db`+`redis`; workers wait for healthy `web`.

## Volumes & data safety
`postgres_data` (database) and `media_volume` (`/app/media`) persist across `docker compose down`. **`docker compose down -v` deletes both volumes and all data — destructive; avoid in routine use.**

## Environment
Copy `.env.example` → `.env` (git-ignored). Required: `SECRET_KEY`, `POSTGRES_DB/USER/PASSWORD`, `DATABASE_URL=postgres://USER:PASSWORD@db:5432/DB`, `REDIS_URL=redis://redis:6379/0`, `DEBUG`, `ALLOWED_HOSTS`, `EMAIL_BACKEND`, `DEFAULT_FROM_EMAIL`. No secrets are committed.

## Commands
```sh
docker compose build
docker compose up -d
docker compose ps
docker compose logs -f web            # or celery_worker / celery_beat
docker compose exec web python manage.py migrate
docker compose exec web python manage.py createsuperuser
docker compose exec -e CELERY_TASK_ALWAYS_EAGER=True web python manage.py test --settings=config.settings.development
docker compose down                   # safe stop (volumes kept)
```

## Troubleshooting
- `web` unhealthy → `docker compose logs web celery_worker`; confirm `.env` `DATABASE_URL` password matches `POSTGRES_PASSWORD` and host is `db`.
- Migration errors → `docker compose exec web python manage.py showmigrations`.
- Static assets: production image runs `collectstatic` at build (WhiteNoise); Tailwind CSS is prebuilt in `static/dist/output.css` (`npm run css:build` on host).

## Backup / restore (guidance)
```sh
docker compose exec db pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" > backup.sql
docker compose exec -T db psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" < backup.sql
```
Stop writers (`web`, workers) before a restore.
