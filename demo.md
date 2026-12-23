# Демонстрация EPL

1. Показать ./deploy.sh и minikube kubectl -- -n epl get pods,svc,pvc.
2. Открыть https://10.3.7.87. Запустить расчёт команды за сезон повторно,
   сравнить cache miss и hit в логах worker. Создать, открыть, переименовать
   и удалить тестовую запись в библиотеке.
3. Посмотреть правила и проверить сегментацию командами ниже.
4. Показать состояние реплики, брокера и последнего резервного копирования.

~~~bash
k() { minikube kubectl -- -n epl "$@"; }
k describe networkpolicy
k exec deployment/match-service -- python -c "import socket; socket.create_connection(('match-pg-rw',5432),2).close()"
k exec deployment/analytics-worker -- python -c "import socket; socket.create_connection(('match-pg-rw',5432),2).close()"
k get cluster match-pg
primary=$(k get cluster match-pg -o jsonpath='{.status.currentPrimary}')
k exec "$primary" -c postgres -- psql -U postgres -d epl_matches -c "SELECT state, sync_state FROM pg_stat_replication;" 
k exec rabbit-ha-0 -- rabbitmq-queues quorum_status analytics_jobs
k logs deployment/analytics-worker --tail=15
systemctl list-timers --all epl-kubernetes-backup.timer
sudo journalctl -u epl-kubernetes-backup.service -n 15 --no-pager
~~~

Первое соединение с match-pg-rw проходит, второе блокируется. Для временного
запрета убрать из исходящих правил epl-analytics-service доступ к match-service
на 8001 через kubectl edit networkpolicy. Проверить ошибку 503 на /api/teams.
Восстановить правила через minikube kubectl -- -n epl apply -f k8s/network-policies.yaml.
Повторный запрос возвращает 34 команды. Чтение со standby само по себе
не доказывает переключение на запись.
