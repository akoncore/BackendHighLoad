package com.akon.catalog;
import com.akon.catalog.model.Product;
import com.akon.catalog.scale.ProductCache;
import com.fasterxml.jackson.databind.ObjectMapper;
import io.micrometer.core.instrument.simple.SimpleMeterRegistry;
import org.junit.jupiter.api.Test;
import org.springframework.data.redis.core.*;
import org.springframework.transaction.support.*;
import java.time.Duration;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
class CacheTest {
 Product product=new Product("id","test","1.00",1,1,"KZT",1L,"now");
 @Test void hitBypassesDatabaseAndMissUsesShortTtl() throws Exception {
  var redis=mock(StringRedisTemplate.class);ValueOperations<String,String> ops=mock(ValueOperations.class);
  when(redis.opsForValue()).thenReturn(ops);var json=new ObjectMapper();
  var cache=new ProductCache(redis,json,new SimpleMeterRegistry(),true);
  when(ops.get("product:id")).thenReturn(json.writeValueAsString(product));
  assertEquals(product,cache.get("id",()->{throw new AssertionError("database called on hit");}));
  when(ops.get("product:id")).thenReturn(null);assertEquals(product,cache.get("id",()->product));
  verify(ops).set("product:id",json.writeValueAsString(product),Duration.ofSeconds(5));
 }
 @Test void outageFallsBackAndCircuitStopsRepeatedRedisCalls() {
  var redis=mock(StringRedisTemplate.class);when(redis.opsForValue()).thenThrow(new IllegalStateException("redis down"));
  var cache=new ProductCache(redis,new ObjectMapper(),new SimpleMeterRegistry(),true);
  for(int i=0;i<20;i++) assertEquals(product,cache.get("id",()->product));
  verify(redis,times(5)).opsForValue();
  assertThrows(IllegalArgumentException.class,()->cache.get("id",()->{throw new IllegalArgumentException("db down");}));
 }
 @Test void evictionRunsOnlyAfterCommit() {
  var redis=mock(StringRedisTemplate.class);var cache=new ProductCache(redis,new ObjectMapper(),new SimpleMeterRegistry(),true);
  TransactionSynchronizationManager.initSynchronization();
  try {cache.evictAfterCommit("id");verifyNoInteractions(redis);
   TransactionSynchronizationManager.getSynchronizations().forEach(TransactionSynchronization::afterCommit);
   verify(redis).delete("product:id");
  } finally {TransactionSynchronizationManager.clearSynchronization();}
 }
}
