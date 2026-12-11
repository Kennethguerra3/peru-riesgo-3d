import { fileURLToPath } from 'node:url';
import { defineConfig } from 'vitest/config';

// El visual importa el núcleo de la escena desde ../web/src/nucleo, que resuelve `three`
// desde web/node_modules. Las pruebas usan esa misma copia para que los contadores de
// geometrías vean las mismas clases que el núcleo.
const three = fileURLToPath(new URL('../web/node_modules/three/build/three.module.js', import.meta.url));

export default defineConfig({
  resolve: {
    alias: [{ find: /^three$/, replacement: three }],
  },
  test: {
    environment: 'happy-dom',
    include: ['test/**/*.test.ts'],
  },
});
