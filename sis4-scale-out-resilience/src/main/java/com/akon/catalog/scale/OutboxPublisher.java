package com.akon.catalog.scale;

import io.micrometer.core.instrument.MeterRegistry;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;
import java.util.concurrent.TimeUnit;

@Component
@ConditionalOnProperty(name="catalog.events.enabled", havingValue="true", matchIfMissing=true)
public class OutboxPublisher {
    private final JdbcTemplate jdbc;
    private final KafkaTemplate<String,String> kafka;
    private final TransactionTemplate transaction;
    private final MeterRegistry metrics;
    public OutboxPublisher(JdbcTemplate jdbc, KafkaTemplate<String,String> kafka,
                           PlatformTransactionManager manager, MeterRegistry metrics) {
        this.jdbc=jdbc;this.kafka=kafka;this.metrics=metrics;
        this.transaction=new TransactionTemplate(manager);this.transaction.setTimeout(10);
    }
    @Scheduled(fixedDelayString="${catalog.events.poll-ms:100}")
    public void publish() {
        try {
            transaction.executeWithoutResult(status -> {
                // One bounded send per transaction; other replicas skip this row's lock.
                var rows=jdbc.queryForList("SELECT id,product_id,payload FROM event_outbox ORDER BY created_at,id LIMIT 1 FOR UPDATE SKIP LOCKED");
                for (var row:rows) {
                    try {
                        kafka.send("catalog.events", (String)row.get("product_id"), (String)row.get("payload"))
                            .get(4,TimeUnit.SECONDS);
                    } catch (InterruptedException e) {
                        Thread.currentThread().interrupt();throw new IllegalStateException(e);
                    } catch (Exception e) { throw new IllegalStateException(e); }
                    jdbc.update("DELETE FROM event_outbox WHERE id=?",row.get("id"));
                    metrics.counter("catalog.events.published").increment();
                }
            });
        } catch (RuntimeException e) {
            metrics.counter("catalog.events.publish.failures").increment();
            // Row remains durable. Retry on the next bounded poll; never acknowledge a failed send.
        }
    }
}
