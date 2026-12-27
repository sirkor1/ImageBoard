import { defineConfig, globalIgnores } from "eslint/config";
import next from "eslint-config-next/core-web-vitals";
import typescript from "eslint-config-next/typescript";

export default defineConfig([
  ...next,
  ...typescript,
  // Сценарий измерений запускается как CommonJS через node.
  { files: ["tools/*.cjs"], rules: { "@typescript-eslint/no-require-imports": "off" } },
  // Удаляем дискриминатор поля при передаче остальных свойств в DOM.
  { files: ["components/ui/controls.tsx"], rules: {
    "@typescript-eslint/no-unused-vars": ["error", { ignoreRestSiblings: true }],
  } },
  globalIgnores(["**/.next/**", "**/next-env.d.ts", "**/test-results/**", "**/playwright-report/**", "**/out/**"]),
]);
