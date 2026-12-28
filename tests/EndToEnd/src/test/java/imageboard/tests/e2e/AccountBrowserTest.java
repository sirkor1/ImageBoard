package imageboard.tests.e2e;

import com.microsoft.playwright.Page;
import com.microsoft.playwright.Playwright;
import org.junit.jupiter.api.RepeatedTest;
import org.junit.jupiter.api.Tag;

import java.util.Objects;
import java.util.UUID;

import static com.microsoft.playwright.assertions.PlaywrightAssertions.assertThat;
import static com.microsoft.playwright.options.AriaRole.*;

@Tag("browser")
class AccountBrowserTest {
    @RepeatedTest(2)
    void accountSessionSurvivesReloadUntilLogout() {
        var url = Objects.requireNonNull(System.getenv("IMAGEBOARD_WEB_URL"), "Задайте адрес тестового Web");
        var username = "e2e_" + UUID.randomUUID().toString().replace("-", "").substring(0, 20);
        var password = "Synthetic 42 " + UUID.randomUUID();
        try (var playwright = Playwright.create();
             var browser = playwright.chromium().launch();
             var context = browser.newContext()) {
            var page = context.newPage();
            page.navigate(url + "/register");
            submit(page, username, password, "Зарегистрироваться");
            assertThat(page.getByRole(STATUS)).containsText("Учётная запись создана");
            assertThat(page.getByRole(STATUS)).containsText(username);

            page.navigate(url + "/login");
            submit(page, username, password, "Войти");
            var profile = page.getByRole(LINK, new Page.GetByRoleOptions().setName(username).setExact(true));
            assertThat(profile).isVisible();
            page.reload();
            assertThat(profile).isVisible();
            page.getByRole(BUTTON, new Page.GetByRoleOptions().setName("Выйти")).click();
            assertThat(page.getByLabel("Имя пользователя")).isVisible();
            page.reload();
            assertThat(page.getByLabel("Имя пользователя")).isVisible();
            assertThat(profile).hasCount(0);
        }
    }

    private void submit(Page page, String username, String password, String action) {
        page.getByLabel("Имя пользователя").fill(username);
        page.getByLabel("Пароль", new Page.GetByLabelOptions().setExact(true)).fill(password);
        page.getByRole(BUTTON, new Page.GetByRoleOptions().setName(action).setExact(true)).click();
    }
}
