import path from "node:path";
import { cloudflareTest, readD1Migrations } from "@cloudflare/vitest-plugin";
import { defineConfig } from "vitest/config";

// Las pruebas corren el Worker real en workerd con una D1 local.
// Antes de cada archivo de pruebas se aplican el esquema del ETL y la semilla sintética.
export default defineConfig(async () => {
  const esquema = await readD1Migrations({
    projectPath: path.join(import.meta.dirname, "..", "etl", "load"),
    migrationsDir: ".",
    migrationsPattern: "esquema.sql",
  });
  const semilla = await readD1Migrations({
    projectPath: path.join(import.meta.dirname, "test"),
    migrationsDir: ".",
    migrationsPattern: "semilla.sql",
  });
  if (esquema.length !== 1 || semilla.length !== 1) {
    throw new Error("No se encontraron etl/load/esquema.sql o test/semilla.sql");
  }

  return {
    plugins: [
      cloudflareTest({
        // Entorno "pruebas": sin Hyperdrive, para correr contra la D1 local.
        wrangler: { configPath: "./wrangler.jsonc", environment: "pruebas" },
        miniflare: {
          bindings: { SQL_PRUEBAS: [...esquema, ...semilla] },
        },
      }),
    ],
    test: {
      setupFiles: ["./test/aplicar-sql.ts"],
    },
  };
});
