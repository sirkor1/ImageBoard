package imageboard.tests.e2e;

import io.restassured.specification.RequestSpecification;
import org.junit.jupiter.api.Test;

import static io.restassured.RestAssured.given;
import static io.restassured.config.HttpClientConfig.httpClientConfig;
import static io.restassured.config.RestAssuredConfig.config;
import static org.hamcrest.Matchers.equalTo;

class ApiHealthTest {
    private static final String BASE_URL = System.getenv()
        .getOrDefault("IMAGEBOARD_BASE_URL", "http://127.0.0.1:5208");

    @Test
    void livenessRespondsWithHealthy() {
        request()
            .when().get("/health/live")
            .then().log().ifValidationFails()
            .statusCode(200)
            .contentType("text/plain")
            .body(equalTo("Healthy"));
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
                .setParam("http.connection.timeout", 5_000)
                .setParam("http.socket.timeout", 5_000)));
    }
}
