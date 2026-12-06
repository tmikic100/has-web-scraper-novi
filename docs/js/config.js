// Opened from localhost (python -m tools.serve_docs) = local testing: the
// local API (uvicorn app.api:app) and the admin page / club preview.
// Anywhere else = production: the deployed API on Railway, no admin.
const LOCAL_TESTING = location.hostname === "localhost" || location.hostname === "127.0.0.1";

const API_BASE_URL = LOCAL_TESTING
  ? "http://127.0.0.1:8000"
  : "https://has-web-scraper-novi-production.up.railway.app";

// Shows .local-only elements (the navbar's Admin link) in local testing only.
if (LOCAL_TESTING) document.documentElement.classList.add("local-testing");
