package com.openrun.reservation.loadtest;

import static org.assertj.core.api.Assertions.assertThat;

import com.openrun.reservation.TestcontainersConfiguration;
import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.config.YamlPropertiesFactoryBean;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.context.SpringBootTest.WebEnvironment;
import org.springframework.boot.test.web.server.LocalManagementPort;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.context.annotation.Import;
import org.springframework.core.io.ClassPathResource;
import org.springframework.test.context.ActiveProfiles;

@SpringBootTest(webEnvironment = WebEnvironment.RANDOM_PORT, properties = "management.server.port=0")
@Import(TestcontainersConfiguration.class)
@ActiveProfiles("loadtest")
class LoadTestMetricsEndpointTest {

    private final HttpClient client = HttpClient.newHttpClient();

    @LocalServerPort
    private int port;

    @LocalManagementPort
    private int managementPort;

    @Test
    @DisplayName("측정 전용 프로필은 Tomcat 지표에 필요한 MBean 레지스트리를 켜고 지표를 루프백의 관리 포트 8081로 내보낸다")
    void enablesTomcatMBeanRegistryAndManagementPort() {
        YamlPropertiesFactoryBean yaml = new YamlPropertiesFactoryBean();
        yaml.setResources(new ClassPathResource("application-loadtest.yml"));

        assertThat(yaml.getObject())
                .containsEntry("server.tomcat.mbeanregistry.enabled", true)
                .containsEntry("management.server.port", 8081)
                .containsEntry("management.server.address", "127.0.0.1");
    }

    @Test
    @DisplayName("측정 전용 프로필은 커넥션 풀·Tomcat·요청 응답 시간·JVM 지표를 Prometheus 형식으로 내보낸다")
    void exposesServerResourceMetrics() throws IOException, InterruptedException {
        get(port, "/api/me");
        System.gc();

        HttpResponse<String> response = scrapeUntilGcPauseRecorded();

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

    @Test
    @DisplayName("측정 전용 프로필은 지표를 손님이 쓰는 메인 포트로 내보내지 않는다")
    void doesNotExposeMetricsOnMainPort() throws IOException, InterruptedException {
        assertThat(get(port, "/actuator/prometheus").statusCode()).isEqualTo(404);
    }

    private HttpResponse<String> scrapeUntilGcPauseRecorded() throws IOException, InterruptedException {
        long deadline = System.nanoTime() + Duration.ofSeconds(10).toNanos();
        HttpResponse<String> response = get(managementPort, "/actuator/prometheus");
        while (!response.body().contains("jvm_gc_pause_seconds") && System.nanoTime() < deadline) {
            Thread.sleep(100);
            response = get(managementPort, "/actuator/prometheus");
        }
        return response;
    }

    private HttpResponse<String> get(int targetPort, String path) throws IOException, InterruptedException {
        HttpRequest request = HttpRequest.newBuilder(URI.create("http://localhost:" + targetPort + path)).GET().build();
        return client.send(request, HttpResponse.BodyHandlers.ofString());
    }
}
