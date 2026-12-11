import {pdfjsAssets} from './pdfjsAssets';
import { brandAlias, brandHtml } from '../shared/brand/build'
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { catalogue } from './catalogue';
export default defineConfig({
  resolve: { alias: brandAlias },
  plugins: [brandHtml, catalogue(), react(), pdfjsAssets()],
  server: {
    proxy: {
      "/api": "http://127.0.0.1:8000",
      "/admin": "http://127.0.0.1:8000",
      "/static": "http://127.0.0.1:8000",
      "/studio": "http://127.0.0.1:5174",
    },
  },
});
