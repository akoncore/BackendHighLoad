package com.akon.catalog;
import com.akon.catalog.model.ProductInput;
import com.akon.catalog.service.ProductService;
import com.akon.catalog.scale.*;
import com.fasterxml.jackson.databind.ObjectMapper;
import io.micrometer.core.instrument.simple.SimpleMeterRegistry;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.support.TransactionTemplate;
import java.util.UUID;
import static org.junit.jupiter.api.Assertions.*;
@SpringBootTest(properties={"spring.profiles.active=demo","grpc.port=0","server.port=0"})
class ScaleOutTest {
 @Autowired ProductService service;
 @Autowired JdbcTemplate jdbc;
 @Autowired TransactionTemplate transaction;
 @Autowired EventOutbox outbox;
 @Autowired ObjectMapper json;
 ProductInput input=new ProductInput("SIS4", "20.00", 5, "KZT", 1L);
 int count(String id) { return jdbc.queryForObject("SELECT count(*) FROM event_outbox WHERE product_id=?",Integer.class,id); }
 @Test void writesAndIdempotencyProduceExactlyOneEventEach() {
  String key=UUID.randomUUID().toString();var p=service.create(key,input);
  assertEquals(p,service.create(key,input));assertEquals(1,count(p.id()));
  service.update(p.id(),1,input);assertEquals(2,count(p.id()));
  assertThrows(RuntimeException.class,()->service.update(p.id(),1,input));assertEquals(2,count(p.id()));
  service.delete(p.id());assertEquals(3,count(p.id()));
 }
 @Test void rollbackRemovesBothProductAndOutbox() {
  String key=UUID.randomUUID().toString();String[] id={null};
  assertThrows(IllegalStateException.class,()->transaction.executeWithoutResult(s->{
   id[0]=service.create(key,input).id();throw new IllegalStateException("rollback");
  }));
  assertEquals(0,count(id[0]));
  assertEquals(0,jdbc.queryForObject("SELECT count(*) FROM products WHERE id=?",Integer.class,id[0]));
  assertThrows(IllegalStateException.class,()->outbox.append(key,"CREATED","{}"));
 }
 @Test void replayHasOnlyOneAuditSideEffect() throws Exception {
  String id=UUID.randomUUID().toString();
  String payload=json.writeValueAsString(java.util.Map.of("event_id",id,"product_id",id));
  var consumer=new EventConsumer(jdbc,json,new SimpleMeterRegistry());consumer.consume(payload);consumer.consume(payload);
  assertEquals(1,jdbc.queryForObject("SELECT count(*) FROM event_audit WHERE event_id=?",Integer.class,id));
  assertThrows(Exception.class,()->consumer.consume("{}"));
 }
}
