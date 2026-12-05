# Kubernetes: запуск и сбор доказательств

Эти шаги требуют установленного Docker/Minikube/kubectl. Команды выполняются из папки SIS #4. Используйте отдельный локальный кластер; манифесты создают namespace `sis4`.

```powershell
minikube start --cpus=6 --memory=8192
minikube addons enable metrics-server
minikube image build -t catalog-sis4:local .
kubectl apply -f k8s/lab.yaml
kubectl -n sis4 rollout status deployment/postgres --timeout=180s
kubectl -n sis4 rollout status deployment/kafka --timeout=300s
kubectl -n sis4 rollout status deployment/catalog --timeout=300s
kubectl -n sis4 get pods,pvc,hpa
kubectl -n sis4 top pods
```

Если metrics-server не выдаёт метрики, CPU HPA не работает: сначала устраните это, не записывайте ожидаемые replicas как измеренные. Если PVC Pending, проверьте default StorageClass. Первичный concurrent schema init может вызвать restart одного API pod: в production выполняйте DDL отдельной миграцией.

## Нагрузка через Service

```powershell
kubectl -n sis4 create configmap catalog-load --from-file=load/catalog.js --dry-run=client -o yaml | kubectl apply -f -
kubectl apply -f k8s/load.yaml
kubectl -n sis4 logs -f job/catalog-load
```

В другом терминале сохраняйте состояние во время всего прогона и scale-down:

```powershell
New-Item -ItemType Directory -Force results | Out-Null
1..50 | ForEach-Object {
    Get-Date -Format o | Out-File results/hpa-observations.txt -Append
    kubectl -n sis4 get hpa,pods -o wide | Out-File results/hpa-observations.txt -Append
    kubectl -n sis4 top pods | Out-File results/hpa-observations.txt -Append
    Start-Sleep 10
}
kubectl -n sis4 describe hpa catalog > results/hpa-description.txt
kubectl -n sis4 get events --sort-by=.lastTimestamp > results/kubernetes-events.txt
kubectl -n sis4 logs job/catalog-load > results/k6-console.txt
kubectl -n sis4 get job catalog-load -o yaml > results/k6-job.yaml
```

`k6` возвращает ненулевой exit code при нарушенных thresholds; Job Failed — результат эксперимента, а не повод удалить ошибки. `summary.json` и raw JSON сохраняются в PVC `load-results`. Получить их после завершения Job можно через временный reader pod:

```powershell
kubectl apply -f k8s/results-reader.yaml
kubectl -n sis4 wait --for=condition=Ready pod/results-reader --timeout=120s
kubectl -n sis4 cp results-reader:/results/summary.json results/k8s-summary.json
kubectl -n sis4 cp results-reader:/results/raw.json results/k8s-raw.json
kubectl -n sis4 delete pod results-reader
```

Для повторного прогона удалите только завершённый load Job (`kubectl -n sis4 delete job catalog-load`), сохраните результаты предыдущего опыта отдельно, затем примените `k8s/load.yaml`. Summary/raw перезаписываются. Для сравнения cache-off измените `CACHE_ENABLED=false` у deployment и дождитесь rollout; затем верните true. Для сравнения фиксированных реплик сначала сохраните и удалите HPA, задайте `kubectl scale deployment/catalog --replicas=2`, затем восстановите HPA из lab.yaml после серии. Не меняйте несколько факторов одновременно.

## Отказы и восстановление

Проводите отдельно от основного сравнения, сохраняя timestamp/логи/HTTP error rate:

1. `kubectl -n sis4 scale deployment/redis --replicas=0`: API должен читать БД, breaker открыться; восстановить `--replicas=1`. Наблюдать p95 и DB pool, не только HTTP 200.
2. Kafka `--replicas=0`: создать несколько товаров; POST должен завершиться, число outbox вырасти. Восстановить broker, дождаться consumer и проверить, что outbox опустел, event_audit содержит по одному event_id.
3. Удалить один API pod по его точному имени во время нагрузки. Deployment создаст новый; Service должен исключить неготовый pod. Ошибки и время восстановления записать.
4. Остановить PostgreSQL deployment: readiness API станет false, запросы должны ограничиваться тайм-аутами. После восстановления дождаться readiness. Redis может отдавать ранее сохранённые карточки до TTL, но Service исключит API после провала readiness.

SQL evidence:

```powershell
kubectl -n sis4 exec deployment/postgres -- psql -U catalog -d catalog4 -c 'SELECT count(*) AS pending, min(created_at) AS oldest FROM event_outbox;'
kubectl -n sis4 exec deployment/postgres -- psql -U catalog -d catalog4 -c 'SELECT count(*) AS processed FROM event_audit;'
kubectl -n sis4 exec deployment/kafka -- /opt/kafka/bin/kafka-consumer-groups.sh --bootstrap-server localhost:9092 --describe --group catalog-audit
```

Для защиты приложите raw/summary k6, фактическую хронологию HPA/CPU, pod restart events, outbox/lag до и после отказа. Не заявляйте HA БД или Kafka: PVC сохраняет данные, но один экземпляр не обеспечивает доступность при отказе.
