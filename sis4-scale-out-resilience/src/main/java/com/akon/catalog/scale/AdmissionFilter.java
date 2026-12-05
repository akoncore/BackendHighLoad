package com.akon.catalog.scale;

import jakarta.servlet.*;
import jakarta.servlet.http.*;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.web.filter.OncePerRequestFilter;
import java.io.IOException;
import java.util.concurrent.Semaphore;

/** Fail fast instead of allowing unbounded waiting for a small JDBC pool. */
@Component
public class AdmissionFilter extends OncePerRequestFilter {
    private final Semaphore permits;
    public AdmissionFilter(@Value("${catalog.http.max-inflight:32}") int limit) { permits=new Semaphore(limit); }
    @Override protected boolean shouldNotFilter(HttpServletRequest r) { return !r.getRequestURI().startsWith("/api/"); }
    @Override protected void doFilterInternal(HttpServletRequest req,HttpServletResponse res,FilterChain chain)
            throws ServletException,IOException {
        if (!permits.tryAcquire()) {
            res.setStatus(503);res.setHeader("Retry-After","1");res.setContentType("application/json");
            res.getWriter().write("{\"error\":{\"code\":\"overloaded\"}}");return;
        }
        try { chain.doFilter(req,res); } finally { permits.release(); }
    }
}
