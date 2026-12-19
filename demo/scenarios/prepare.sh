set -eu
set -a
. ./demo/.env
set +a
lab() {
  docker compose --env-file demo/.env -p tpumon-lab -f docker-compose.demo.yml "$@"
}
lab exec -T -e LAB_EXPORT storage psql -v ON_ERROR_STOP=1 -U postgres <<'SQL'
\getenv pass LAB_EXPORT
SELECT 'CREATE ROLE observer LOGIN' WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname='observer') \gexec
ALTER ROLE observer PASSWORD :'pass';
GRANT pg_monitor TO observer;
SQL
lab exec -T -e LAB_READER db psql -v ON_ERROR_STOP=1 -U postgres < monitoring/observations.sql
