import { defineConfig } from 'vitest/config';

// Las pruebas corren en Node: el núcleo no necesita DOM porque el motor acepta
// un renderer y unos controles inyectados.
export default defineConfig({
  test: {
    environment: 'node',
    include: ['test/**/*.test.ts'],
  },
});
