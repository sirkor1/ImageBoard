import type { Reporter, Suite, TestCase } from "@playwright/test/reporter";

export default class RequiredTests implements Reporter {
  private tests: TestCase[] = [];

  onBegin(_config: unknown, suite: Suite) {
    this.tests = suite.allTests();
  }

  async onEnd() {
    let empty = false;
    for (const project of ["desktop", "mobile"]) {
      const selected = this.tests.filter(test => test.parent.project()?.name === project);
      const executed = selected.filter(test => test.outcome() !== "skipped");
      const failed = executed.filter(test => test.outcome() === "unexpected");
      console.log(`${project} — выполнено ${executed.length}, пропущено ${selected.length - executed.length}, упало ${failed.length}`);
      if (executed.length === 0 && (process.env.CI || selected.length > 0)) empty = true;
    }
    if (empty || !this.tests.length) {
      console.error("Обязательный набор проверок пуст.");
      return { status: "failed" as const };
    }
  }
}
