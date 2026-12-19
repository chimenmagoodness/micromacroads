# Backup, Restore and Migration Safety (Part J)

This document describes the safe backup and restore procedures for the micromacro Ads platform using Docker-based commands. All commands assume the `docker-compose.yml` service names: `db` (PostgreSQL 16), `redis` (Redis 7), `web` (Django), `celery_worker`, `celery_beat`.

## 1. Prerequisites

- Docker and Docker Compose installed
- Access to the host where containers run
- Sufficient disk space for backup files (recommend 3x database size)
- `.env` file with `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` set

## 2. Database Backup (PostgreSQL)

### Automated backup (recommended for production)

Add a cron job or scheduled task on the Docker host:

```bash
# Daily backup at 02:00 UTC, keep last 7 days
0 2 * * * /usr/local/bin/backup-postgres.sh >> /var/log/backup-postgres.log 2>&1
```

`/usr/local/bin/backup-postgres.sh`:
```bash
#!/usr/bin/env bash
set -euo pipefail

BACKUP_DIR="/backups/postgres"
DATE=$(date -u +"%Y%m%d-%H%M%S")
FILE="${BACKUP_DIR}/micromacro_${DATE}.sql.gz"
RETENTION_DAYS=7

mkdir -p "${BACKUP_DIR}"

# Dump with --no-owner --no-acl for portability
docker compose exec -T db pg_dump \
  -U "${POSTGRES_USER}" \
  -d "${POSTGRES_DB}" \
  --no-owner --no-acl \
  --format=custom \
  | gzip > "${FILE}"

# Verify backup is restorable
docker compose exec -T db pg_restore --list <(zcat "${FILE}") >/dev/null \
  && echo "Backup verified: ${FILE}" \
  || { echo "Backup verification failed!" >&2; exit 1; }

# Cleanup old backups
find "${BACKUP_DIR}" -name "micromacro_*.sql.gz" -mtime +${RETENTION_DAYS} -delete

echo "Backup completed: ${FILE}"
```

Make executable: `chmod +x /usr/local/bin/backup-postgres.sh`

### Manual backup (one-off)

```bash
# Full backup with schema and data
docker compose exec -T db pg_dump \
  -U "${POSTGRES_USER}" \
  -d "${POSTGRES_DB}" \
  --no-owner --no-acl \
  --format=custom \
  | gzip > "micromacro_backup_$(date -u +%Y%m%d-%H%M%S).sql.gz"

# Schema-only backup (for migration review)
docker compose exec -T db pg_dump \
  -U "${POSTGRES_USER}" \
  -d "${POSTGRES_DB}" \
  --schema-only --no-owner --no-acl \
  > "micromacro_schema_$(date -u +%Y%m%d).sql"
```

### Backup verification (critical)

```bash
# List tables in backup without restoring
docker compose exec -T db pg_restore --list <(zcat backup_file.sql.gz)

# Verify specific table counts
docker compose exec -T db pg_restore --table=accounts_user --data-only \
  <(zcat backup_file.sql.gz) | head -20
```

## 3. Database Restore

### Restore to a fresh database (non-production)

```bash
# 1. Stop application services to prevent writes
docker compose stop web celery_worker celery_beat

# 2. Drop and recreate database (DESTRUCTIVE - only in non-production!)
docker compose exec -T db psql -U "${POSTGRES_USER}" -d postgres -c "DROP DATABASE IF EXISTS ${POSTGRES_DB};"
docker compose exec -T db psql -U "${POSTGRES_USER}" -d postgres -c "CREATE DATABASE ${POSTGRES_DB} OWNER ${POSTGRES_USER};"

# 3. Restore from backup
zcat micromacro_20261217-020000.sql.gz | docker compose exec -T db pg_restore \
  -U "${POSTGRES_USER}" \
  -d "${POSTGRES_DB}" \
  --no-owner --no-acl \
  --clean --if-exists

# 4. Run migrations (in case backup is from older version)
docker compose run --rm web python manage.py migrate

# 5. Restart application
docker compose up -d web celery_worker celery_beat
```

### Restore to staging (with data transformation)

```bash
# Create a fresh staging database
docker compose -f docker-compose.yml -f docker-compose.staging.yml exec -T db psql \
  -U "${POSTGRES_USER}" -d postgres \
  -c "CREATE DATABASE micromacro_staging OWNER ${POSTGRES_USER};"

# Restore production backup to staging
zcat production_backup.sql.gz | docker compose -f docker-compose.yml -f docker-compose.staging.yml exec -T db pg_restore \
  -U "${POSTGRES_USER}" \
  -d micromacro_staging \
  --no-owner --no-acl \
  --clean --if-exists

# Anonymize sensitive data (emails, tokens, PII)
docker compose -f docker-compose.yml -f docker-compose.staging.yml exec -T db psql \
  -U "${POSTGRES_USER}" -d micromacro_staging \
  -c "
  UPDATE accounts_user SET email = 'anon_' || id || '@staging.example', email_verified = FALSE;
  UPDATE social_accounts_socialaccount SET token_encrypted = '', refresh_token_encrypted = '';
  UPDATE payments_paymenttransaction SET provider_response = '{}';
  "

# Run migrations on staging
docker compose -f docker-compose.yml -f docker-compose.staging.yml run --rm web python manage.py migrate
```

## 4. Media/Object Storage Backup

```bash
# Backup media volume (uploads, generated files)
docker run --rm \
  -v macromicroads_media_volume:/source:ro \
  -v $(pwd)/backups:/backup \
  alpine tar czf /backup/media_$(date -u +%Y%m%d).tar.gz -C /source .
```

## 5. Redis Backup (Celery schedule, sessions)

```bash
# RDB snapshot (if Redis persistence is enabled)
docker compose exec redis redis-cli BGSAVE
# Wait for completion
docker compose exec redis redis-cli LASTSAVE
# Copy dump.rdb
docker cp $(docker compose ps -q redis):/data/dump.rdb redis_backup_$(date -u +%Y%m%d).rdb
```

## 6. Migration Safety Procedures

### Before any migration in production

```bash
# 1. Verify current migration state
docker compose run --rm web python manage.py showmigrations

# 2. Create a named migration point
docker compose exec db pg_dump -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" \
  --schema-only --no-owner --no-acl > "pre_migration_$(date -u +%Y%m%d).sql"

# 3. Run migration in dry-run mode
docker compose run --rm web python manage.py migrate --plan
```

### During migration

```bash
# 1. Stop celery workers to prevent tasks running against partial schema
docker compose stop celery_worker celery_beat

# 2. Run migration
docker compose run --rm web python manage.py migrate

# 3. Verify migration applied
docker compose run --rm web python manage.py showmigrations --verbosity=2

# 4. Restart workers
docker compose start celery_worker celery_beat
```

### Rollback procedure (if migration breaks)

```bash
# 1. Identify the migration to rollback to
docker compose run --rm web python manage.py showmigrations

# 2. Rollback (specify app and migration name)
docker compose run --rm web python manage.py migrate app_name 0004_previous_migration

# 3. Verify rollback
docker compose run --rm web python manage.py showmigrations
```

### Forward-fix (preferred over rollback)

```bash
# 1. Create a new migration with the fix
docker compose run --rm web python manage.py makemigrations app_name --name fix_issue_description

# 2. Apply the forward-fix
docker compose run --rm web python manage.py migrate
```

## 7. Testing Backup/Restore (Do this monthly!)

```bash
# 1. Take a backup
./backup-postgres.sh

# 2. Restore to a temporary database on staging
./restore-to-staging.sh latest_backup.sql.gz

# 3. Run smoke tests
docker compose -f docker-compose.yml -f docker-compose.staging.yml run --rm web python manage.py test --keepdb

# 4. Verify data integrity
docker compose -f docker-compose.yml -f docker-compose.staging.yml exec -T db psql \
  -U "${POSTGRES_USER}" -d micromacro_staging \
  -c "SELECT COUNT(*) FROM accounts_user; SELECT COUNT(*) FROM campaigns_campaign;"
```

**Do not claim backups are valid until a restore test succeeds.**

## 8. Disaster Recovery Checklist

- [ ] Backup script runs daily and verifies integrity
- [ ] Backup files stored off-site (S3, GCS, or separate host)
- [ ] Restore procedure tested monthly
- [ ] Recovery Time Objective (RTO) documented: target < 30 min
- [ ] Recovery Point Objective (RPO) documented: target < 24 hours
- [ ] Team knows how to execute restore without internet access
- [ ] Encryption keys for backups stored separately from backups
- [ ] Database user permissions audited quarterly
