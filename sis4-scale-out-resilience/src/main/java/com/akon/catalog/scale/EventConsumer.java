package com.akon.catalog.scale;

import com.fasterxml.jackson.databind.ObjectMapper;
import io.micrometer.core.instrument.MeterRegistry;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.kafka.annotation.KafkaListener;
import org.springframework.stereotype.Component;

@Component
@ConditionalOnProperty(name="catalog.events.enabled", havingValue="true", matchIfMissing=true)
public class EventConsumer {
    private final JdbcTemplate jdbc;
    private final ObjectMapper json;
    private final MeterRegistry metrics;
    public EventConsumer(JdbcTemplate jdbc,ObjectMapper json,MeterRegistry metrics) {
        this.jdbc=jdbc;this.json=json;this.metrics=metrics;
    }
    @KafkaListener(topics="catalog.events",groupId="catalog-audit")
    public void consume(String payload) throws Exception {
        var event=json.readTree(payload);
        if (!event.hasNonNull("event_id") || !event.hasNonNull("product_id"))
            throw new IllegalArgumentException("Missing event identity");
        // One autocommit INSERT is the entire side effect. PK deduplicates crash/rebalance replay.
        try {
            jdbc.update("INSERT INTO event_audit(event_id,product_id,payload) VALUES (?,?,?)",
                event.get("event_id").asText(),event.get("product_id").asText(),payload);
            metrics.counter("catalog.events.processed").increment();
        } catch (DuplicateKeyException duplicate) { metrics.counter("catalog.events.duplicates").increment(); }
    }
}
