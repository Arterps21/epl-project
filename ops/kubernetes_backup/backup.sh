#!/usr/bin/env bash
set -Eeuo pipefail

umask 077

backup_root="$HOME/backups/epl-kubernetes/scheduled"
mkdir -p "$backup_root"

# Не допускаем одновременного запуска двух копирований.
exec 9>"$backup_root/.backup.lock"
flock -n 9 || {
    echo "Бэкап уже выполняется" >&2
    exit 1
}

timestamp=$(date -u +%Y%m%dT%H%M%SZ)
pending=$(mktemp -d "$backup_root/.pending-${timestamp}-XXXXXX")
trap 'rm -rf "$pending"' EXIT

for db in match-db weather-db analytics-db; do

    if [ "$db" = "match-db" ]; then
        primary=$(/usr/local/bin/minikube kubectl -- -n epl \
          get cluster match-pg -o jsonpath='{.status.currentPrimary}')

        echo "Создаём копию $db из $primary"

        /usr/local/bin/minikube kubectl -- -n epl exec "$primary" \
          -c postgres -- pg_dump -U postgres -d epl_matches -Fc \
          > "$pending/$db.dump"

        test -s "$pending/$db.dump"

        /usr/local/bin/minikube kubectl -- -n epl exec -i "$primary" \
          -c postgres -- pg_restore -l \
          < "$pending/$db.dump" > /dev/null

        continue
    fi
    echo "Создаём копию $db"

    /usr/local/bin/minikube kubectl -- -n epl exec "deployment/$db" -- \
      sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' \
      > "$pending/$db.dump"

    test -s "$pending/$db.dump"

    echo "Проверяем архив $db"

    /usr/local/bin/minikube kubectl -- -n epl exec -i "deployment/$db" -- \
      pg_restore -l < "$pending/$db.dump" > /dev/null
done


echo "Создаём копию keycloak"

 /usr/local/bin/minikube kubectl -- -n epl exec deployment/analytics-db -- \
    sh -c 'pg_dump -U "$POSTGRES_USER" -d keycloak -Fc' \
    > "$pending/keycloak.dump"

test -s "$pending/keycloak.dump"

 /usr/local/bin/minikube kubectl -- -n epl exec -i deployment/analytics-db -- \
    pg_restore -l < "$pending/keycloak.dump" > /dev/null

destination="$backup_root/${timestamp}-$(basename "$pending" | tail -c 7)"
mv "$pending" "$destination"
trap - EXIT

echo "Копирование завершено: $destination"
