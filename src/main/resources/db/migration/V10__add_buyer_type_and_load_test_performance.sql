ALTER TABLE buyer
    ADD COLUMN type VARCHAR(20) NOT NULL DEFAULT 'KAKAO' AFTER public_id;

ALTER TABLE buyer
    ALTER COLUMN type DROP DEFAULT;

ALTER TABLE buyer
    MODIFY COLUMN kakao_id BIGINT NULL;

ALTER TABLE buyer
    ADD CONSTRAINT chk_buyer_type CHECK (
        (type = 'KAKAO' AND kakao_id IS NOT NULL)
        OR (type = 'LOAD_TEST' AND kakao_id IS NULL)
    );

CREATE TABLE load_test_performance
(
    performance_id BIGINT NOT NULL,
    PRIMARY KEY (performance_id),
    CONSTRAINT fk_load_test_performance_performance FOREIGN KEY (performance_id) REFERENCES performance (id)
);
