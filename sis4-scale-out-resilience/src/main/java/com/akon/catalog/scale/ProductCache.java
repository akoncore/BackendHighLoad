package com.akon.catalog.scale;

import com.akon.catalog.model.Product;
import com.fasterxml.jackson.databind.ObjectMapper;
import io.github.resilience4j.circuitbreaker.*;
import io.micrometer.core.instrument.MeterRegistry;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.*;
import java.time.Duration;
import java.util.function.Supplier;

/** Best-effort shared cache. Stale data may survive until TTL, including read/write races. */
@Component
public class ProductCache {
    private final StringRedisTemplate redis;
    private final ObjectMapper json;
    private final MeterRegistry metrics;
    private final boolean enabled;
    private final CircuitBreaker breaker = CircuitBreaker.of("redis", CircuitBreakerConfig.custom()
        .slidingWindowSize(10).minimumNumberOfCalls(5).failureRateThreshold(50)
        .waitDurationInOpenState(Duration.ofSeconds(10)).permittedNumberOfCallsInHalfOpenState(2).build());

    public ProductCache(StringRedisTemplate redis, ObjectMapper json, MeterRegistry metrics,
                        @Value("${catalog.cache.enabled:true}") boolean enabled) {
        this.redis=redis; this.json=json; this.metrics=metrics; this.enabled=enabled;
        metrics.gauge("catalog.cache.breaker.state", breaker, b -> b.getState().getOrder());
    }
    public Product get(String id, Supplier<Product> loader) {
        if (!enabled) return loader.get();
        try {
            String value=breaker.executeSupplier(() -> redis.opsForValue().get("product:"+id));
            if (value != null) {
                Product product=json.readValue(value, Product.class);
                metrics.counter("catalog.cache", "result", "hit").increment();
                return product;
            }
        } catch (Exception e) { metrics.counter("catalog.cache", "result", "failure").increment(); }
        metrics.counter("catalog.cache", "result", "miss").increment();
        Product product=loader.get(); // Database errors must never be swallowed.
        try {
            String value=json.writeValueAsString(product);
            breaker.executeRunnable(() -> redis.opsForValue().set("product:"+id, value, Duration.ofSeconds(5)));
        } catch (Exception e) { metrics.counter("catalog.cache", "result", "failure").increment(); }
        return product;
    }
    public void evictAfterCommit(String id) {
        TransactionSynchronizationManager.registerSynchronization(new TransactionSynchronization() {
            @Override public void afterCommit() { evict(id); }
        });
    }
    private void evict(String id) {
        if (!enabled) return;
        try { breaker.executeRunnable(() -> redis.delete("product:"+id)); }
        catch (Exception e) { metrics.counter("catalog.cache", "result", "failure").increment(); }
    }
}
