package com.akon.catalog.scale;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionSynchronizationManager;
import java.util.Map;
import java.util.UUID;

@Component
public class EventOutbox {
    private final JdbcTemplate jdbc;
    private final ObjectMapper json;
    public EventOutbox(JdbcTemplate jdbc, ObjectMapper json) { this.jdbc=jdbc; this.json=json; }
    public void append(String productId, String type, String data) {
        if (!TransactionSynchronizationManager.isActualTransactionActive())
            throw new IllegalStateException("Outbox requires the product transaction");
        String id=UUID.randomUUID().toString();
        try {
            String payload=json.writeValueAsString(Map.of("event_id",id,"product_id",productId,
                "type",type,"data",json.readTree(data)));
            jdbc.update("INSERT INTO event_outbox(id,product_id,payload) VALUES (?,?,?)",id,productId,payload);
        } catch (com.fasterxml.jackson.core.JsonProcessingException e) { throw new IllegalStateException(e); }
    }
}
