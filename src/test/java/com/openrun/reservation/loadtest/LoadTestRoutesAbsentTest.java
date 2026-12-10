package com.openrun.reservation.loadtest;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.csrf;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.openrun.reservation.TestcontainersConfiguration;
import com.openrun.reservation.buyer.application.LoadTestBuyerService;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.context.ApplicationContext;
import org.springframework.context.annotation.Import;
import org.springframework.http.MediaType;
import org.springframework.test.web.servlet.MockMvc;

@SpringBootTest
@Import(TestcontainersConfiguration.class)
@AutoConfigureMockMvc
class LoadTestRoutesAbsentTest {

    @Autowired
    private MockMvc mockMvc;

    @Autowired
    private ApplicationContext context;

    @Test
    @DisplayName("측정 전용 프로필이 아니면 측정 전용 경로를 로그인 없이 허용하지 않고, 측정용 로그인 빈도 없다")
    void loginRouteIsAbsentWithoutLoadTestProfile() throws Exception {
        mockMvc.perform(post("/api/loadtest/login").with(csrf())
                        .header("X-Loadtest-Token", "test-loadtest-token-0123456789abcdef")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("""
                                {"buyerId": "b_any"}
                                """))
                .andExpect(status().isUnauthorized());
        mockMvc.perform(post("/api/loadtest/dataset").with(csrf())
                        .header("X-Loadtest-Token", "test-loadtest-token-0123456789abcdef")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{}"))
                .andExpect(status().isUnauthorized());
        assertThat(context.getBeanNamesForType(LoadTestBuyerService.class)).isEmpty();
        assertThat(context.getBeanNamesForType(LoadTestLoginController.class)).isEmpty();
    }
}
