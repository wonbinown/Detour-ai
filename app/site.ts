// NEXT_PUBLIC_SITE_URL이 있으면 우선 사용하고, 없으면 Vercel이 주입하는 프로덕션 도메인을 사용
export const siteUrl = (
  process.env.NEXT_PUBLIC_SITE_URL ??
  (process.env.VERCEL_PROJECT_PRODUCTION_URL
    ? `https://${process.env.VERCEL_PROJECT_PRODUCTION_URL}`
    : "http://localhost:3000")
).replace(/\/$/, "");

export const siteName = "Detour AI";
export const siteDescription =
  "URL을 입력하면 AI가 실제 페이지를 관찰하고, 사용자 Task를 직접 수행하며 UX 마찰을 분석합니다.";
