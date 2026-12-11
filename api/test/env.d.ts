import type { D1Migration } from "cloudflare:test";
import type { Env as EnvApi } from "../src/tipos";

declare global {
  namespace Cloudflare {
    interface Env extends EnvApi {
      SQL_PRUEBAS: D1Migration[];
    }
    interface GlobalProps {
      mainModule: typeof import("../src/index");
    }
  }
}
