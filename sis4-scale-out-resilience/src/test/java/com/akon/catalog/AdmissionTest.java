package com.akon.catalog;
import com.akon.catalog.scale.AdmissionFilter;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.*;
import static org.junit.jupiter.api.Assertions.*;
class AdmissionTest {
 @Test void overloadRejectsAndPermitIsReleasedAfterFailure() throws Exception {
  var filter=new AdmissionFilter(1);
  var first=new MockHttpServletRequest("GET","/api/v1/products");
  var rejected=new MockHttpServletResponse();
  assertThrows(jakarta.servlet.ServletException.class,()->filter.doFilter(first,new MockHttpServletResponse(),(req,res)->{
   filter.doFilter(new MockHttpServletRequest("GET","/api/v1/products"),rejected,(a,b)->fail("overload accepted"));
   throw new jakarta.servlet.ServletException("downstream failed");
  }));
  assertEquals(503,rejected.getStatus());assertEquals("1",rejected.getHeader("Retry-After"));
  boolean[] called={false};
  filter.doFilter(new MockHttpServletRequest("GET","/api/v1/products"),new MockHttpServletResponse(),(a,b)->called[0]=true);
  assertTrue(called[0]);
 }
}
