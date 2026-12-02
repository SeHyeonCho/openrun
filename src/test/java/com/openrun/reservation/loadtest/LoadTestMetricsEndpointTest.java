package com.openrun.reservation.loadtest;

import static org.assertj.core.api.Assertions.assertThat;

import com.openrun.reservation.TestcontainersConfiguration;
import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.config.YamlPropertiesFactoryBean;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.context.SpringBootTest.WebEnvironment;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.context.annotation.Import;
import org.springframework.core.io.ClassPathResource;
import org.springframework.test.context.ActiveProfiles;

@SpringBootTest(webEnvironment = WebEnvironment.RANDOM_PORT)
@Import(TestcontainersConfiguration.class)
@ActiveProfiles("loadtest")
class LoadTestMetricsEndpointTest {

    private final HttpClient client = HttpClient.newHttpClient();

    @LocalServerPort
    private int port;

    @Test
    @DisplayName("측정 전용 프로필은 Tomcat 지표에 필요한 MBean 레지스트리를 켠다")
    void enablesTomcatMBeanRegistry() {
        YamlPropertiesFactoryBean yaml = new YamlPropertiesFactoryBean();
        yaml.setResources(new ClassPathResource("application-loadtest.yml"));

        assertThat(yaml.getObject()).containsEntry("server.tomcat.mbeanregistry.enabled", true);
    }

    @Test
    @DisplayName("측정 전용 프로필은 커넥션 풀·Tomcat·요청 응답 시간·JVM 지표를 Prometheus 형식으로 내보낸다")
    void exposesServerResourceMetrics() throws IOException, InterruptedException {
        get("/api/me");
        System.gc();

        HttpResponse<String> response = get("/actuator/prometheus");

        assertThat(response.statusCode()).isEqualTo(200);
        assertThat(response.body()).contains(
                "hikaricp_connections_active",
                "hikaricp_connections_pending",
                "hikaricp_connections_acquire_seconds_bucket",
                "tomcat_threads_busy_threads",
                "tomcat_connections_current_connections",
                "http_server_requests_seconds_bucket",
                "process_cpu_usage",
                "jvm_gc_pause_seconds");
    }

    private HttpResponse<String> get(String path) throws IOException, InterruptedException {
        HttpRequest request = HttpRequest.newBuilder(URI.create("http://localhost:" + port + path)).GET().build();
        return client.send(request, HttpResponse.BodyHandlers.ofString());
    }
}
