# SIS #4: bottleneck analysis и фактические результаты

Дата: 5 декабря 2026, Asia/Qyzylorda. Исходная реализация — каталог SIS #2; изменения сохранены отдельно в `sis4-scale-out-resilience`.

## Статус требований

| Требование | Реализация | Что проверено |
|---|---|---|
| Кэширование | Общий Redis cache-aside, TTL 5 s, after-commit eviction | Реальный Redis; cache hit/miss; update eviction; fallback при остановке Redis |
| Kafka async processing | SQL outbox → Kafka → idempotent audit; retry/DLT | Embedded KRaft broker: доставка, удаление подтверждённой outbox-записи, повторная доставка без дубля audit |
| Resilience | Circuit breaker, timeouts, HTTP admission, durable retry | 19 тестов; отказ Redis; rollback/идемпотентность; ошибка publisher; overload 503 |
| Kubernetes/HPA | Deployment, Service, probes, PVC, PDB, CPU HPA 2–6 pods | YAML parsed; кластерный запуск ещё не выполнен, ожидается kubeconfig/context |
| Нагрузочное тестирование | Локальный HTTP benchmark + k6 Job для кластера | 18 000 измеренных HTTP-запросов, 6 прогонов, raw CSV и независимый пересчёт |
| Анализ bottleneck | Этот документ | Выводы ограничены измеренным стендом; HPA scale-out не заявляется как наблюдавшийся |

## Методика

Windows, 12 logical CPUs, JDK 22.0.2 (Java target 21), PostgreSQL 16.2, локальный Redis. Все процессы на одном ПК. В БД 200 товаров (100 остались от предварительного диагностического запуска); текущий рабочий набор — 100 новых UUID. Нагрузка: 80% GET card / 20% GET list, 32 Python threads, 500 warm-up чтений перед каждым режимом, затем 3 × 3000 запросов. API перезапускается при переключении cache-off/cache-on. Kafka publisher выключен для изоляции read path; его корректность проверена отдельно интеграционным тестом.

Это closed-loop эксперимент: новый запрос отправляется после завершения предыдущего в worker. Время ожидания задания в очереди ThreadPoolExecutor не входит в latency; длительность HTTP-запроса измеряется монотонным perf_counter. RPS = число измеренных запросов / wall time всего прогона. Percentile = nearest rank, `sorted[ceil(q*N)-1]`. Ошибка — не-200, некорректное тело, network/timeout exception. Прогрев и seed не входят в 18 000 samples.

Предварительный запуск пересекался со сборкой и не используется в итоговой таблице. Итоговый запуск выполнен после окончания Maven. Три последовательных повтора и небольшой набор данных не устраняют JIT/OS cache effects и не дают доверительного интервала. Порядок режимов не рандомизирован. Это не доказательство SLA, saturation limit или линейного масштабирования.

## Измерения

| Режим | Прогон | RPS | p50, ms | p95, ms | p99, ms | Ошибки |
|---|---:|---:|---:|---:|---:|---:|
| baseline | 1 | 838.4 | 35.74 | 57.48 | 69.89 | 0 |
| baseline | 2 | 826.8 | 35.38 | 65.12 | 81.11 | 0 |
| baseline | 3 | 684.9 | 42.36 | 81.43 | 108.14 | 0 |
| cache | 1 | 759.7 | 38.71 | 66.46 | 86.25 | 0 |
| cache | 2 | 687.6 | 41.94 | 79.58 | 102.09 | 0 |
| cache | 3 | 959.8 | 31.07 | 53.01 | 65.74 | 0 |

Медиана RPS трёх прогонов: baseline **826.8**, cache **759.7**. Медиана p95: **65.12 → 66.46 ms**; медиана p99: **81.11 → 86.25 ms**. Это медиана трёх отдельных percentile, а не percentile объединённых/усреднённых samples. **Кэш не показал устойчивого ускорения**: на этом наборе данных БД и без кэша очень быстрая, а Redis добавляет отдельный сетевой round trip и JSON serialization.

## Что ограничивает систему

1. **База данных не выглядит насыщенной в данном опыте.** Hikari cumulative acquire count: 9602 без кэша и 2162 с кэшем (примерно на 77.5% меньше; counters включают warm-up, readiness и seed). Максимальное наблюдаемое время получения соединения — 0.761 ms и 0.474 ms. Это не основание увеличивать pool. Кэш достиг 7340 hits / 7700 card lookups = 95.3%, но разгрузка БД не равна ускорению end-to-end.
2. **Значительная часть задержки находится вне измеряемого controller/service.** Actuator cumulative card timer: 5.245 s / 7700 ≈ 0.68 ms baseline; 8.079 s / 7700 ≈ 1.05 ms cache. Клиентские медианы около 31–42 ms. Гипотеза: Python threads/GIL, сетевой стек и планирование процессов на одном ПК заметно влияют на результат. Это гипотеза, а не профилированием доказанный bottleneck. Следующий шаг — k6 на отдельном worker с фиксированным arrival rate, CPU/GC/queue метриками и большим набором данных.
3. **Publisher имеет явный предел по конструкции.** Одна строка на poll, fixed delay 100 ms: менее 10 events/s на pod даже при мгновенной отправке, менее 60 events/s при 6 pods. Это верхняя оценка из кода, не измеренная пропускная способность. Долгий send удерживает одно DB connection/row lock до timeout. Для write-heavy нагрузки нужны bounded batch/claims, выделенные publishers и мониторинг oldest outbox age; простое увеличение HTTP replicas не решает всё.
4. **DB connection budget растёт с replicas.** 6 × 10 = 60 соединений в steady state, плюс rolling surge, admin и прочие клиенты. HPA CPU target не учитывает насыщение DB и Kafka lag. После достижения maxReplicas/DB budget нужны backpressure, оптимизация запросов и отдельное масштабирование consumers.
5. **Single-node инфраструктура остаётся точкой отказа.** Один PostgreSQL и один Kafka broker/PVC в lab не обеспечивают HA. acks=all при replication factor 1 не выдерживает потерю диска брокера. Шесть partitions ограничивают полезный параллелизм одной consumer group шестью consumers.

## Отказы и correctness

- Maven package: 17 тестов, затем 2 дополнительных targeted failure tests; всего **19 passed**, 0 failures/errors/skips. [Сводка](../results/test-results.json).
- Транзакционный rollback убирает и product, и event; повтор Idempotency-Key не добавляет событие; stale If-Match не добавляет событие.
- Broker integration проверяет реальную доставку в embedded Kafka и audit dedup после повторного send. Это не тест контейнерного broker/PVC или потери узла.
- Publisher failure test: failed Kafka future сохраняет outbox row; следующий успешный send удаляет её. Admission test: перегрузка даёт 503/Retry-After, permit освобождается даже после downstream exception.
- После PUT следующий GET вернул обновлённый title. При остановленном Redis 20 GET завершились успешно за 1.237 s суммарно; readiness осталась 200. Это одиночный fault probe, не percentile и не кластерный failover.
- Publisher был выключен в read benchmark; в локальном outbox осталось 202 события двух запусков. Это ожидаемо и не демонстрация replay после Kafka outage. Проверки broker restart, DLT replay, pod deletion и HPA подготовлены в runbook, но ещё не выполнены.

## Что нужно для завершения кластерной части

Предоставить kubeconfig/context, собрать и загрузить image в доступный кластеру registry либо local image store; выполнить [runbook](kubernetes-lab.md). Сохранить фактические HPA replicas/CPU по времени, raw k6/summary, dropped_iterations, pod events, consumer lag и outbox до/после отказов. Только после этого можно делать выводы о масштабировании и устойчивости deployment.

## Доказательства и воспроизведение

- [Raw HTTP samples](../results/local-raw.csv), [summary](../results/local-summary.json), [environment](../results/environment.json), [fault checks](../results/local-checks.json).
- [Baseline metrics](../results/baseline-prometheus.txt), [cache metrics](../results/cache-prometheus.txt). Это snapshots cumulative counters после нагрузки, до Redis outage, а не непрерывная CPU time series.
- `python scripts/verify_results.py` независимо пересчитывает count/errors/RPS/percentiles: verified 18 000 samples across 6 runs.
- Для запуска: [README](../README.md). Проверка манифестов в этой среде ограничена YAML parsing и согласованностью labels/HPA; server-side Kubernetes admission ещё не запускался.
