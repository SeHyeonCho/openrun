package com.openrun.reservation.loadtest;

import lombok.RequiredArgsConstructor;
import org.springframework.context.annotation.Profile;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RestController;

@RestController
@Profile("loadtest")
@RequiredArgsConstructor
class LoadTestDatasetController {

    private final LoadTestDatasetService loadTestDatasetService;

    @PostMapping("/api/loadtest/dataset")
    public LoadTestDatasetResponse prepare(@RequestBody LoadTestDatasetRequest request) {
        return loadTestDatasetService.prepare(request);
    }
}
