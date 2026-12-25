package imageboard.tests.e2e;

import io.restassured.specification.RequestSpecification;
import org.junit.jupiter.api.Test;

import java.time.Duration;

import static io.restassured.RestAssured.given;
import static io.restassured.config.HttpClientConfig.httpClientConfig;
import static io.restassured.config.RestAssuredConfig.config;
import static org.junit.jupiter.api.Assertions.assertEquals;

class ApiHealthTest {
    private static final String BASE_URL = System.getenv()
        .getOrDefault("IMAGEBOARD_BASE_URL", "http://127.0.0.1:5208");

    @Test
    void livenessRespondsWithHealthy() {
        var body = request()
            .when().get("/health/live")
            .then().log().ifValidationFails()
            .statusCode(200)
            .contentType("text/plain")
            .extract().asString();

        assertEquals("Healthy", body);
    }

    @Test
    void unknownRouteRespondsWithNotFound() {
        request()
            .when().get("/missing")
            .then().log().ifValidationFails()
            .statusCode(404);
    }

    private RequestSpecification request() {
        return given()
            .baseUri(BASE_URL)
            .config(config().httpClient(httpClientConfig()
                .connectTimeout(Duration.ofSeconds(5))
                .readTimeout(Duration.ofSeconds(5))));
    }
}
