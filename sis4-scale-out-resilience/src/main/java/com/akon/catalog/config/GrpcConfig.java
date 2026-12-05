package com.akon.catalog.config;

import com.akon.catalog.grpc.ProductGrpcService;
import io.grpc.Server;
import io.grpc.netty.shaded.io.grpc.netty.NettyServerBuilder;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

import java.io.IOException;
import java.net.InetSocketAddress;

@Configuration
public class GrpcConfig {
    @Bean(destroyMethod = "shutdownNow")
    public Server grpcServer(ProductGrpcService service, @Value("${grpc.port}") int port, @Value("${grpc.address:127.0.0.1}") String address) throws IOException {
        // Bind address is explicit: loopback locally, all interfaces in containers.
        return NettyServerBuilder.forAddress(new InetSocketAddress(address, port))
                .addService(service).build().start();
    }
}
