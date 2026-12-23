# EPL Weather Analytics

Учебный проект по дисциплине «Безопасность высоконагруженных систем».

Приложение анализирует влияние погодных условий на результативность команд английской Премьер-лиги. Датасет содержит 4180 матчей за 11 сезонов.

## Технологии

- Backend: Python, FastAPI, PostgreSQL
- Frontend: HTML, CSS, JavaScript
- Инфраструктура: Docker, Kubernetes (Minikube)
- Балансировка: HAProxy, Nginx
- Асинхронная обработка: RabbitMQ, Transactional Outbox
- Кэширование: Redis
- Отказоустойчивость PostgreSQL: CloudNativePG
- Безопасность: Keycloak, JWT, RBAC, TLS, ACL, ModSecurity, Rate Limiting, NetworkPolicy
- Мониторинг: Prometheus, Grafana
- Журналирование: Elasticsearch, Logstash, Kibana
- Резервное копирование: pg_dump, systemd

## Структура проекта

- services/ : микросервисы приложения
- frontend/ : пользовательский интерфейс
- k8s/ : манифесты Kubernetes
- ops/ : конфигурация внешней инфраструктуры и резервного копирования

## Обновление стенда

Выполнить `./deploy.sh` на предварительно настроенном кластере Minikube.
