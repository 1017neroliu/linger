import { defineConfig } from 'vite'

export default defineConfig({
  define: {
    __VUE_OPTIONS_API__: false,
    __VUE_PROD_DEVTOOLS__: false,
    __VUE_PROD_HYDRATION_MISMATCH_DETAILS__: false,
    'process.env.NODE_ENV': '"production"',
  },
  build: {
    outDir: 'web/components',
    rollupOptions: {
      input: 'frontend/today.ts',
      preserveEntrySignatures: 'strict',
      output: { entryFileNames: 'today.js' },
    },
    license: { fileName: 'LICENSES.md' },
  },
})
