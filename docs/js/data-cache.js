// Loaded by every page (plain script, globals):
//   - getCachedList: athlete/club lists (~10k rows) cached in localStorage,
//     refetched when the data (/version) or the shown clubs (/visibility) change
//   - getDataVersion: the API's data version, for cacheable requests (?v=)
//   - the admin "preview as one club" cookie and its banner (local testing only)
//   - the dropdown-vs-classic search preference (set on the home page)

// Safety net only: lists are refetched as soon as the data version changes.
const CACHE_TTL_MS = 7 * 24 * 60 * 60 * 1000;

// Testing preview (local testing only): a "previewClub" cookie (set from
// admin.html) makes this browser see the site as if it were locked to that
// one club. The lists below pass it to the API as ?club=, and a banner on
// every page shows it's on.
function getPreviewClub() {
  if (!LOCAL_TESTING) return null;
  const match = document.cookie.match(/(?:^|;\s*)previewClub=([^;]*)/);
  return match ? decodeURIComponent(match[1]) : null;
}

function setPreviewClub(shortName) {
  document.cookie = `previewClub=${encodeURIComponent(shortName)}; path=/; SameSite=Lax`;
}

function clearPreviewClub() {
  document.cookie = "previewClub=; path=/; max-age=0; SameSite=Lax";
}

function withPreview(url) {
  const club = getPreviewClub();
  if (!club) return url;
  return `${url}${url.includes("?") ? "&" : "?"}club=${encodeURIComponent(club)}`;
}

document.addEventListener("DOMContentLoaded", () => {
  const club = getPreviewClub();
  if (!club) return;
  const bar = document.createElement("div");
  bar.className = "alert alert-warning rounded-0 m-0 py-1 px-3 d-flex justify-content-between align-items-center";
  bar.innerHTML = `<span>Testing preview: the site is shown as only <strong></strong> (this browser only).</span>
    <button type="button" class="btn btn-sm btn-outline-dark">Exit preview</button>`;
  bar.querySelector("strong").textContent = club;
  bar.querySelector("button").addEventListener("click", () => {
    clearPreviewClub();
    location.reload();
  });
  document.body.prepend(bar);
});

// Which clubs are shown changes the lists' contents (see api.py's
// /visibility), so a cached list is only reused while that version matches.
let visibilityVersionPromise = null;

function getVisibilityVersion() {
  if (!visibilityVersionPromise) {
    visibilityVersionPromise = fetch(withPreview(`${API_BASE_URL}/visibility`))
      .then(res => {
        if (!res.ok && getPreviewClub()) {
          // Previewing a club that no longer exists -- drop the preview.
          clearPreviewClub();
          location.reload();
        }
        return res.json();
      })
      .then(body => body.version)
      .catch(() => null);
  }
  return visibilityVersionPromise;
}

// The API's data version: changes when the weekly build adds results or the
// API is redeployed. Requests with ?v=<version> may be served from the
// browser's cache (see app/api.py "Response cache").
let dataVersionPromise = null;

function getDataVersion() {
  if (!dataVersionPromise) {
    dataVersionPromise = fetch(`${API_BASE_URL}/version`)
      .then(res => res.json())
      .then(body => body.version)
      .catch(() => null);
  }
  return dataVersionPromise;
}

async function getCachedList(key, url) {
  const [shownClubs, dataVersion] = await Promise.all([getVisibilityVersion(), getDataVersion()]);
  const version = `${shownClubs}/${dataVersion}`;
  const cached = localStorage.getItem(key);
  if (cached) {
    try {
      const parsed = JSON.parse(cached);
      if (Date.now() - parsed.timestamp < CACHE_TTL_MS && parsed.version === version) {
        return parsed.data;
      }
    } catch (e) {
      // fall through to refetch
    }
  }
  const res = await fetch(withPreview(url));
  const data = await res.json();
  localStorage.setItem(key, JSON.stringify({ timestamp: Date.now(), version, data }));
  return data;
}

// Unicode property escape avoids hand-listing a combining-mark codepoint range.
function removeDiacritics(str) {
  return str.normalize("NFD").replace(/\p{Diacritic}/gu, "");
}

function getSearchMode() {
  return localStorage.getItem("searchMode") || "dropdown";
}

function setSearchMode(mode) {
  localStorage.setItem("searchMode", mode);
}