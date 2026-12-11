// Todas las consultas de la API. Solo lectura y siempre con parámetros enlazados (?).

export async function consultarSalud(db: D1Database): Promise<void> {
  await db.prepare("SELECT 1 AS uno").first();
}
