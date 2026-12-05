package com.akon.catalog;
import com.akon.catalog.model.ProductInput;
import com.akon.catalog.service.ProductService;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.kafka.test.context.EmbeddedKafka;
import org.springframework.test.annotation.DirtiesContext;
import java.time.Duration;
import java.util.UUID;
import static org.awaitility.Awaitility.await;
import static org.junit.jupiter.api.Assertions.*;
@SpringBootTest(properties={"spring.profiles.active=demo","grpc.port=0","server.port=0",
 "spring.datasource.url=jdbc:h2:mem:kafka_delivery;MODE=PostgreSQL;DB_CLOSE_DELAY=-1",
 "catalog.events.enabled=true","catalog.events.poll-ms=100",
 "logging.level.org.apache.kafka=WARN","logging.level.kafka=WARN"})
@EmbeddedKafka(partitions=6,topics={"catalog.events","catalog.events.DLT"},kraft=true,
 bootstrapServersProperty="spring.kafka.bootstrap-servers")
@DirtiesContext
class KafkaDeliveryTest {
 @Autowired ProductService service;
 @Autowired JdbcTemplate jdbc;
 @Autowired KafkaTemplate<String,String> kafka;
 @Test void committedWriteTravelsThroughBrokerAndReplayIsDeduplicated() throws Exception {
  var p=service.create(UUID.randomUUID().toString(),new ProductInput("Kafka", "10.00",1,"KZT",1L));
  await().atMost(Duration.ofSeconds(30)).until(()->jdbc.queryForObject(
   "SELECT count(*) FROM event_audit WHERE product_id=?",Integer.class,p.id())==1);
  await().atMost(Duration.ofSeconds(10)).until(()->jdbc.queryForObject(
   "SELECT count(*) FROM event_outbox WHERE product_id=?",Integer.class,p.id())==0);
  String payload=jdbc.queryForObject("SELECT payload FROM event_audit WHERE product_id=?",String.class,p.id());
  kafka.send("catalog.events",p.id(),payload).get();
  // Wait until broker offset processing registers the duplicate, not merely until the row exists.
  await().atMost(Duration.ofSeconds(10)).until(()->metrics.find("catalog.events.duplicates").counter()!=null
   && metrics.find("catalog.events.duplicates").counter().count()>=1);
  assertEquals(1,jdbc.queryForObject("SELECT count(*) FROM event_audit WHERE product_id=?",Integer.class,p.id()));
 }
 @Autowired io.micrometer.core.instrument.MeterRegistry metrics;
}
