import { applyD1Migrations } from "cloudflare:test";
import { env } from "cloudflare:workers";

// Se ejecuta antes de cada archivo de pruebas. applyD1Migrations solo aplica lo que falta,
// así que repetirlo no duplica filas.
if (!env.DB) throw new Error("Las pruebas necesitan la D1 local (entorno pruebas de wrangler.jsonc)");
await applyD1Migrations(env.DB, env.SQL_PRUEBAS);
