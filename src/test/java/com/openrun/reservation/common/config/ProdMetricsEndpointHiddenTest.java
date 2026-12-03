package com.openrun.reservation.common.config;

import static org.assertj.core.api.Assertions.assertThat;

import com.openrun.reservation.TestcontainersConfiguration;
import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.context.SpringBootTest.WebEnvironment;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.context.annotation.Import;
import org.springframework.test.context.ActiveProfiles;

@SpringBootTest(webEnvironment = WebEnvironment.RANDOM_PORT, properties = {
        "DB_HOST=localhost", "DB_PORT=3306", "DB_NAME=openrun", "DB_USERNAME=openrun", "DB_PASSWORD=openrun"})
@Import(TestcontainersConfiguration.class)
@ActiveProfiles("prod")
class ProdMetricsEndpointHiddenTest {

    private final HttpClient client = HttpClient.newHttpClient();

    @LocalServerPort
    private int port;

    @Test
    @DisplayName("운영 프로필은 서버 지표 경로를 로그인 없이 열지 않는다")
    void doesNotExposeMetricsEndpoints() throws IOException, InterruptedException {
        assertThat(get("/actuator/prometheus").statusCode()).isEqualTo(404);
        assertThat(get("/actuator/metrics").statusCode()).isEqualTo(404);
    }

    private HttpResponse<String> get(String path) throws IOException, InterruptedException {
        HttpRequest request = HttpRequest.newBuilder(URI.create("http://localhost:" + port + path)).GET().build();
        return client.send(request, HttpResponse.BodyHandlers.ofString());
    }
}
