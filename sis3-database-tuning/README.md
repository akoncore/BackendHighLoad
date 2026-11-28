# SIS #3: Database tuning - Product Catalog (T5)

Продолжение темы SIS #1 из `product-catalog-design`. Отдельная лаборатория PostgreSQL,
а не миграция упрощённой Java/H2-схемы SIS #2. Исходные SIS #1 и SIS #2 не изменены.
Отчёт на русском: `report.pdf`. Измерения настоящие, исходные samples в `results/raw.csv`.

**Сданный запуск: `--quick`, 5400 измерений.** По 100 SQL/write и 200 mixed samples
на вариант/прогон, 3 прогона. p99 короткого теста чувствителен к единичным задержкам.
Ниже описан полный режим (без `--quick`), который собирает 54 000 измерений.

## Что реализовано

| Требование | Реализация / доказательство |
|---|---|
| Схема под workload | Исходный DDL SIS #1; 1 млн товаров, 100 категорий, 50 брендов |
| Индексы | `(category_id,price,id) INCLUDE(title,currency)` вместо `INCLUDE(title)` |
| EXPLAIN ANALYZE | `results/plans.json`: ANALYZE, BUFFERS, FORMAT JSON, без принуждения planner |
| Partitioning | 30 дневных RANGE-партиций outbox и DEFAULT, 1 млн событий |
| Read replica | Физическая streaming standby, pg_basebackup, WAL slot, проверка replay LSN |
| Connection pooling | Ограниченный пул: 8 соединений / 16 потоков; primary, replica, split 4+4 |
| До/после p95/p99 | 3 прогона, чередование порядка, raw.csv и summary.csv |
| Корректность | Равенство результатов, read-only standby, CHECK цены, конфликт version без события |
| Цена оптимизаций | Отдельный UPDATE + outbox + COMMIT benchmark, реальные размеры таблиц и индексов |

## Запуск на Windows

Нужны PostgreSQL 16 с `initdb`, `pg_ctl`, `pg_basebackup`, Python 3.12 и psycopg2.
Docker не нужен. Все команды выполняются из этой папки. Пример PowerShell:

```powershell
python -m pip install -r requirements.txt
python scripts/lab.py prepare --pg-bin 'C:/Program Files/PostgreSQL/16/bin'
python scripts/benchmark.py
python scripts/lab.py stop --pg-bin 'C:/Program Files/PostgreSQL/16/bin'
```

`prepare` создаёт только `.runtime/primary` и `.runtime/replica`, слушает
**127.0.0.1:55433 / 55434**. Существующие серверы на 5432 не используются.
Выделите несколько ГБ свободного места: хранятся две схемы, физическая реплика и WAL.
Подготовка и benchmark могут занять несколько минут. Если `.runtime` уже существует,
`prepare` откажется её перезаписывать. Повторное включение: `python scripts/lab.py start`.
Для чистого повторения сначала остановите стенд и сохраните/переименуйте `.runtime` и `results`.
`benchmark.py` допускает повторный запуск, но заменяет файлы результатов и добавляет
по 3000 событий в каждую схему; для полностью одинакового fixture нужен новый `prepare`.
Сценарий записи использует текущий календарный день; вне ноября 2026 он попадёт в DEFAULT.

Аутентификация trust и суперпользователь `sis3` допустимы здесь только для изолированной
локальной лаборатории. Не открывайте порты наружу. Для реального приложения нужны
SCRAM/TLS, отдельные read/write роли и роль репликации с ограниченными правами.

## Как устроено сравнение

`baseline` повторяет DDL SIS #1, включая существующие B-tree/GIN индексы. `tuned`
получает те же синтетические данные и изменения из `sql/tune.sql`.
Каталог не партиционируется: GET по UUID не содержит даты/категории для pruning.
Outbox растёт во времени, поэтому разделён по `created_at`.

Сценарии:

- `card`: точечная карточка по UUID, контроль неизменённого PK.
- `category`: keyset `(price,id)`, 51 строка, включая `currency`.
- `attributes`: селективный JSONB `@>` через существующий GIN, контроль.
- `outbox_day`: число событий и сумма версий за сутки; дополнительная техническая
  нагрузка мониторинга outbox, не пользовательский поиск и не имитация Debezium.
- `read_mix`: 80% карточек, 20% категорий; новое соединение / pool primary /
  pool replica / split. Только tuned, чтобы отделить эффект соединений от индексов.
- `write_outbox`: атомарное изменение цены с optimistic version и добавление события.

SQL-сценарии: 60 warm-up + 1000 измерений на вариант в каждом из 3 прогонов, один
клиент с постоянным соединением. Mixed: 100 warm-up + 2000 измерений, 16 потоков,
не больше 8 одновременных pooled-соединений. Write: 1000 commit на вариант/прогон,
без отдельного warm-up. SQL timeouts 30 с, ожидание пула 5 с, connect timeout 5 с.
Ошибка прерывает benchmark; `errors=0` в завершённом отчёте не означает сокрытие ошибок.

Latency измеряется `perf_counter_ns` от начала операции до получения результата;
в mixed включает создание/закрытие соединения либо ожидание пула. Ожидание в очереди
ThreadPoolExecutor до старта операции не включено. Percentile - nearest rank:
sorted[ceil(q*N)-1]. `summary.csv` содержит каждый прогон отдельно; PDF показывает
медиану трёх p95 и медиану трёх p99, а не percentile из усреднённых samples.
RPS = N / elapsed, включая накладные расходы клиента. Это closed-loop, не испытание
при фиксированном входящем потоке. Pool prefill исключён из steady-state latency.

## Реплика и гарантии

Путь записи всегда primary. Для чтения допустимо выбрать replica; split чередует
primary/replica поровну при одинаковом общем лимите 8 соединений. До read benchmark
стенд ждёт replay watermark. Дополнительно записывается новая версия товара и
проверяется, что реплика прочитала её после достижения LSN. Полученная задержка -
одна наблюдаемая величина с polling, а не p99 replication lag.

Read-after-write в приложении: чтение primary либо ожидание конкретного commit LSN
с deadline. Асинхронная реплика может отставать. Standby отвергает UPDATE (SQLSTATE
25006). Failover, fencing, multi-AZ и маршрутизация Java HTTP/gRPC здесь не реализованы.
Реплика и primary на одном ПК делят CPU/диск: ускорение и отказоустойчивость к потере
этого ПК не предполагаются. SIS #2 уже использует HikariCP: сравнение с new_connection
показывает пользу reuse вообще, а не исправляет якобы отсутствовавший там пул.

## Эксплуатационные ограничения

`sql/tune.sql` - офлайн-миграция лаборатории. В production индекс создают CONCURRENTLY,
проверяют его валидность, затем удаляют старый. Перенос outbox требует согласованного
cutover с producer и CDC; здесь Debezium не запущен. PRIMARY KEY `(created_at,id)`
не обеспечивает глобальный UNIQUE(id): идентификатор события для dedup - пара полей.
Не удаляйте партицию по возрасту, пока не подтверждено потребление её событий.
Для CDC также учитываются replication slots/offsets, retention, backup и восстановление.
Создавайте будущие партиции заранее, следите за DEFAULT и размером удержанного WAL.

Index Only Scan зависит от visibility map. VACUUM ANALYZE выполняется после загрузки;
частые изменения вернут heap fetches. INCLUDE увеличивает индекс и цену записей.
Планы сохранены до write benchmark, размеры - тоже. При production bloat и другой
селективности planner может выбрать другой план. Не отключайте Seq Scan ради скриншота.

Данные детерминированные, равномерные по категориям, описание из повторяемой строки;
это не production Zipf и не доказательство 2 КБ физического размера. Кэш ОС не сбрасывался,
fsync/full_page_writes/synchronous_commit включены. Проверка 10 000 RPS и p99 < 80 мс
всего HTTP API SIS #1 не проводилась. Поиск Elasticsearch, CDN и Redis вне стенда.

## Связь с лекцией 10

В работе применяются следующие принципы из лекции:

- Длительность операций измеряется монотонным `perf_counter_ns`; `updated_at`
  хранит дату изменения и не определяет порядок конкурирующих записей.
- Поле `version` обеспечивает optimistic locking: БД отклоняет изменение при
  несовпадении ожидаемой версии. Это не fencing token распределённого лидера.
- Изменение товара и запись в outbox выполняются атомарно одной локальной
  транзакцией. При повторной доставке события потребителю нужна дедупликация.
- Асинхронная реплика может отставать от primary. Для чтения после записи
  используется primary либо ожидание требуемой позиции WAL с ограничением времени.

## Файлы и источники

- `scripts/lab.py`: подготовка/запуск/остановка двух локальных серверов.
- `scripts/benchmark.py`: запросы, correctness checks, raw samples, планы и размеры.
- `sql/seed.sql`, `sql/tune.sql`, `sql/write.sql`: данные, улучшения, атомарная запись.
- `scripts/report.py`: сборка PDF из сохранённых результатов (reportlab).
- `scripts/verify_results.py`: независимый пересчёт всех percentile из raw.csv.
- `results/environment.json`: точная версия PostgreSQL и настройки запуска.
- `results/checks.json`: фактические результаты проверок.
- `results/plans.json`, `sizes.json`, `summary.csv`, `raw.csv`: доказательства.

Для пересборки PDF: `python -m pip install -r requirements-report.txt`, затем
`python scripts/verify_results.py` и `python scripts/report.py`.
PDF-скрипт использует Arial из `C:/Windows/Fonts`; для другой ОС укажите пути к
TrueType-шрифтам с кириллицей в начале `report.py`.

Исходный срез: [BackendHighLoad, bc1240f](https://github.com/akoncore/BackendHighLoad/tree/bc1240f82ac13e345b8f04f25e3a4808f438edcf).
Документация PostgreSQL 16: [EXPLAIN](https://www.postgresql.org/docs/16/using-explain.html),
[covering indexes](https://www.postgresql.org/docs/16/indexes-index-only-scans.html),
[partitioning](https://www.postgresql.org/docs/16/ddl-partitioning.html),
[streaming replication](https://www.postgresql.org/docs/16/warm-standby.html).
