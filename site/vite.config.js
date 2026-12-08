import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// GitHub Pages serves this project site under /muse-sandbox/.
// Hash-based routing (see src/App.jsx) means no server rewrites are needed.
export default defineConfig({
  plugins: [react()],
  base: '/muse-sandbox/',
});
