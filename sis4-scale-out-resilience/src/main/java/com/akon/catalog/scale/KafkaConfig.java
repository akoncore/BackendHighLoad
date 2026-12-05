package com.akon.catalog.scale;

import org.apache.kafka.clients.admin.NewTopic;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.*;
import org.springframework.kafka.config.TopicBuilder;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.kafka.listener.*;
import org.springframework.util.backoff.FixedBackOff;

@Configuration
@ConditionalOnProperty(name="catalog.events.enabled", havingValue="true", matchIfMissing=true)
public class KafkaConfig {
    @Bean NewTopic events() { return TopicBuilder.name("catalog.events").partitions(6).replicas(1).build(); }
    @Bean NewTopic deadLetters() { return TopicBuilder.name("catalog.events.DLT").partitions(6).replicas(1).build(); }
    @Bean DefaultErrorHandler kafkaErrors(KafkaTemplate<String,String> kafka) {
        var recoverer=new DeadLetterPublishingRecoverer(kafka);
        recoverer.setFailIfSendResultIsError(true);
        return new DefaultErrorHandler(recoverer,new FixedBackOff(1000,3));
    }
}
