import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// 개발 중 /api, /screenshots 요청을 실제 Flask 서버(src/web_app.py, 기본
// 127.0.0.1:5000)로 그대로 전달한다. 이렇게 하면 브라우저 입장에서는 같은
// origin(localhost:5173)으로만 보여 CORS 설정이 Flask 쪽에 전혀 필요 없다.
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      "/api": "http://127.0.0.1:5000",
      "/screenshots": "http://127.0.0.1:5000",
    },
  },
});
