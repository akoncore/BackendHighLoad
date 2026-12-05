package com.akon.catalog;
import com.akon.catalog.scale.OutboxPublisher;
import io.micrometer.core.instrument.simple.SimpleMeterRegistry;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.*;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.kafka.support.SendResult;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
class PublisherFailureTest {
 @Test void failedSendRetainsRowAndSuccessfulRetryRemovesIt() {
  var ds=new DriverManagerDataSource("jdbc:h2:mem:"+UUID.randomUUID()+";MODE=PostgreSQL;DB_CLOSE_DELAY=-1","sa","");
  var jdbc=new JdbcTemplate(ds);
  jdbc.execute("CREATE TABLE event_outbox(id VARCHAR PRIMARY KEY, product_id VARCHAR, payload VARCHAR, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)");
  jdbc.update("INSERT INTO event_outbox(id,product_id,payload) VALUES ('event','product','payload')");
  KafkaTemplate<String,String> kafka=mock(KafkaTemplate.class);
  when(kafka.send("catalog.events","product","payload"))
   .thenReturn(CompletableFuture.failedFuture(new IllegalStateException("broker unavailable")))
   .thenReturn(CompletableFuture.completedFuture(null));
  var metrics=new SimpleMeterRegistry();
  var publisher=new OutboxPublisher(jdbc,kafka,new DataSourceTransactionManager(ds),metrics);
  publisher.publish();assertEquals(1,jdbc.queryForObject("SELECT count(*) FROM event_outbox",Integer.class));
  assertEquals(1,metrics.counter("catalog.events.publish.failures").count());
  publisher.publish();assertEquals(0,jdbc.queryForObject("SELECT count(*) FROM event_outbox",Integer.class));
  verify(kafka,times(2)).send("catalog.events","product","payload");
 }
}
