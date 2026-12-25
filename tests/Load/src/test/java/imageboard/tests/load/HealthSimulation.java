package imageboard.tests.load;

import io.gatling.javaapi.core.Simulation;

import static io.gatling.javaapi.core.CoreDsl.bodyString;
import static io.gatling.javaapi.core.CoreDsl.rampUsers;
import static io.gatling.javaapi.core.CoreDsl.scenario;
import static io.gatling.javaapi.core.CoreDsl.slo;
import static io.gatling.javaapi.http.HttpDsl.http;
import static io.gatling.javaapi.http.HttpDsl.status;

public class HealthSimulation extends Simulation {
    public HealthSimulation() {
        var baseUrl = System.getenv("IMAGEBOARD_BASE_URL");
        if (baseUrl == null || baseUrl.isBlank()) {
            throw new IllegalArgumentException("Set IMAGEBOARD_BASE_URL to the isolated test API URL.");
        }

        var protocol = http.baseUrl(baseUrl).disableWarmUp().disableFollowRedirect();
        var liveness = scenario("API liveness")
            .exec(http("GET /health/live")
                .get("/health/live")
                .check(status().is(200), bodyString().is("Healthy")));

        setUp(liveness.injectOpen(rampUsers(20).during(10)))
            .protocols(protocol)
            .slos(slo.requests().count().is(20.0), slo.requests().errorCount().is(0.0));
    }
}
