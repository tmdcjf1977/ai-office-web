// 공개 값만 둔다.
// 비밀값(RELAY_SHARED_KEY, SESSION_SECRET, GITHUB_TOKEN)은 절대 이 파일에 넣지 않는다.
// GitHub Pages 에 올라가는 파일이므로 누구나 볼 수 있다.
window.AI_OFFICE_CONFIG = {
  // Google Cloud > OAuth 클라이언트(웹 애플리케이션)의 클라이언트 ID
  GOOGLE_CLIENT_ID: "REPLACE_WITH_GOOGLE_CLIENT_ID.apps.googleusercontent.com",

  // Render 에 배포한 릴레이 주소 (끝 슬래시 없이)
  RELAY_BASE_URL: "https://REPLACE_WITH_YOUR_RELAY.onrender.com",
};
