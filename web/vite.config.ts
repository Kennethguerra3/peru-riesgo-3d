import { defineConfig } from 'vite';
import { viteSingleFile } from 'vite-plugin-singlefile';

// `npm run build` deja la página en ../api/public/ (la sirve el Worker de la Fase 2).
// `npm run build:simulador` (modo "simulador") genera un único HTML autocontenido
// que consulta la API por URL absoluta (VITE_API_BASE en .env.simulador).
export default defineConfig(({ mode }) => {
  if (mode === 'simulador') {
    return {
      publicDir: false,
      plugins: [viteSingleFile({ removeViteModuleLoader: true, outputFileName: 'peru-riesgo-3d.html' })],
      build: {
        outDir: 'dist-simulador',
        emptyOutDir: true,
      },
    };
  }
  return {
    build: {
      outDir: '../api/public',
      emptyOutDir: true,
      chunkSizeWarningLimit: 900,
    },
  };
});
