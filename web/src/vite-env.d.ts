interface ImportMetaEnv {
  /** URL base de la API. Vacía = mismo origen. */
  readonly VITE_API_BASE?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
