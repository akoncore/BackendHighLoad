# SIS #4 — Scale-out and resilience

Расширение каталога SIS #2: Redis, Kafka, transactional outbox, resilience, Kubernetes HPA и нагрузочный эксперимент. Это отдельный Maven-проект; SIS #1–3 не изменены.

**Статус выполнения и фактические измерения:** [отчёт](docs/bottleneck-analysis.md).
Kubernetes-манифесты подготовлены; deployment/HPA нельзя считать проверенными до запуска в кластере.

## Архитектура

```mermaid
flowchart LR
  Client --> Service[Kubernetes Service]
  Service --> API[Catalog replicas: 2–6]
  API --> Redis[Redis: карточки, TTL 5s]
  API --> PG[(PostgreSQL: products + outbox)]
  PG --> Publisher[Outbox publisher на каждой реплике]
  Publisher --> Kafka[Kafka catalog.events: 6 partitions]
  Kafka --> Consumer[Audit consumers: одна consumer group]
  Consumer --> Audit[(event_audit: UNIQUE event_id)]
  Consumer --> DLT[catalog.events.DLT]
```

REST и gRPC используют общий ProductService. Кэшируется только GET карточки; список всегда читает БД. Создание, обновление и удаление записывают событие в той же SQL-транзакции. Повтор POST с тем же Idempotency-Key не создаёт новое событие.

Publisher блокирует одну строку через `FOR UPDATE SKIP LOCKED`, ждёт подтверждение Kafka и затем удаляет строку. Несколько реплик могут публиковать разные строки. Crash между отправкой и commit приводит к повтору: доставка **at least once**. Audit consumer сохраняет одно событие одним autocommit INSERT; PK `event_id` исключает повторный побочный эффект. Это журнал аудита, не проекция текущего состояния: порядок событий одного товара при нескольких publishers не гарантирован.

## Быстрый запуск

Нужны JDK 21+ и доступ к Maven Central:

```powershell
.\mvnw.cmd clean package
java -jar target/catalog-scale-out-1.0.0.jar --spring.profiles.active=demo
```

Demo использует H2, отключает Redis и Kafka; это только API smoke test. Полный контейнерный стенд:

```powershell
docker compose up --build -d
# REST: http://127.0.0.1:8080/api/v1/products
# health: http://127.0.0.1:8080/actuator/health/readiness
# metrics: http://127.0.0.1:8080/actuator/prometheus
docker compose logs -f catalog
```

```powershell
$body = @{title='SIS4'; price='100.00'; stock=10; currency='KZT'; category_id=1} | ConvertTo-Json
$p = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8080/api/v1/products -ContentType application/json -Headers @{'Idempotency-Key'=[guid]::NewGuid().ToString()} -Body $body
Invoke-RestMethod "http://127.0.0.1:8080/api/v1/products/$($p.id)"
docker compose exec postgres psql -U catalog -d catalog4 -c 'SELECT * FROM event_audit ORDER BY processed_at DESC LIMIT 5;'
```

`docker compose down` сохраняет данные в named volumes. Порты БД, Redis и Kafka не опубликованы на хост.

## Resilience и границы гарантий

- Redis connect/command timeout: 200 ms. После 5 вызовов breaker открывается при >=50% ошибок, через 10 s разрешает 2 пробных вызова. Ошибка Redis не превращает успешную запись в HTTP 500.
- Invalidation выполняется после commit. TTL 5 s с момента помещения в кэш; конкурентный старый read может заполнить кэш после invalidation. Нет строгой read-after-write гарантии; при её необходимости отключите кэш (`CACHE_ENABLED=false`). Обновления проверяют версию непосредственно в БД.
- HTTP admission semaphore: 32 активных API-запроса на pod; избыток получает 503 + Retry-After. Этот лимит не распространяется на gRPC. JDBC pool общий: 10 соединений/pod, ожидание 1 s, SQL timeout 3 s. В deployment URL заданы connect/socket timeouts.
- Kafka producer: acks=all, idempotence, delivery timeout 3 s; publisher ждёт максимум 4 s, затем транзакция откатывается. Повтор — следующий poll через 100 ms после окончания предыдущего. При длительном отказе Kafka outbox растёт: нужен мониторинг диска и возраста событий.
- Consumer: RECORD ack после успешного обработчика; 3 повтора с интервалом 1 s, затем DLT. Ошибка отправки в DLT не считается успешным recovery. После исправления причины события из DLT нужно повторно отправить в исходный topic с прежним event_id.
- Liveness не зависит от БД/Redis; readiness включает БД, но не Redis/Kafka — API может продолжать работать с fallback и outbox.
- Graceful HTTP shutdown 20 s, pod termination grace 45 s. gRPC использует прежний shutdownNow из SIS #2; клиентские retry/deadline обязательны при rolling restart.

## Kubernetes и нагрузка

См. [пошаговый запуск](docs/kubernetes-lab.md). Стенд предполагает локальный Minikube с metrics-server и default StorageClass. HPA: CPU target 60% от request 250m, 2–6 реплик. PostgreSQL, Redis и Kafka здесь по одному экземпляру; это демонстрация горизонтального масштабирования API, не HA инфраструктуры.

`load/catalog.js`: открытая модель нагрузки k6, 80% GET card / 20% GET list, 100 товаров, ступени 100 → 500 → 1000 → 100 requests/s. Проверяет HTTP/body, p95/p99, error rate и dropped iterations. Нагрузочный Job обращается к Service внутри кластера: port-forward к одному pod не подходит для доказательства балансировки.

Локальный Windows эксперимент (PostgreSQL/Redis без Docker):

```powershell
python -m pip install -r requirements-lab.txt
python scripts/local_benchmark.py --redis 'C:/path/to/redis-server.exe'
python scripts/verify_results.py
```

Скрипт создаёт **собственный** PostgreSQL cluster в `.runtime/postgres` на 55444 и Redis на 16384, API на 18084. Не запускайте два экземпляра одновременно. JDK/PG пути задаются `--java` / `--pg-bin`. Kafka publisher выключен только в этом сравнении; брокер отдельно проверяется Maven integration test. Все запущенные скриптом процессы останавливаются в finally. Raw CSV и environment сохраняются в `results/`.

## Тесты и файлы

`mvnw test` включает прежние REST/gRPC проверки, кэш/CB, rollback outbox, idempotent audit и полный путь outbox → embedded KRaft Kafka → consumer. Embedded broker использует временную директорию и свободные порты; Docker не нужен.

- `src/main/java/com/akon/catalog/scale`: новые компоненты.
- `src/main/resources/schema.sql`: products, idempotency_keys, outbox, audit.
- `compose.yaml`, `Dockerfile`: контейнерный стенд.
- `k8s/`: инфраструктура, HPA, probes, PDB и k6 Job.
- `results/`: только фактические локальные измерения; не результаты Kubernetes.

Учебные credentials и открытые actuator metrics допустимы только в изолированной лаборатории. Для production нужны миграции до запуска реплик, TLS/auth, внешние secrets, HA PostgreSQL/Redis, Kafka replication factor 3/min.insync.replicas 2, retention/очистка audit и idempotency_keys, наблюдаемость DLT/outbox и запас DB connections на rolling surge. Здесь acks=all при RF=1 подтверждает только один broker.

Источники: [Spring Kafka error handling](https://docs.spring.io/spring-kafka/reference/3.3/kafka/annotation-error-handling.html), [Kubernetes HPA](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/).
