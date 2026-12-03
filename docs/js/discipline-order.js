// Mirrors api.py's discipline_sort_key -- has.hr's own event program order
// (running by distance, then walks, hurdles, steeplechase, jumps, throws,
// combined events, relays) instead of plain alphabetical order. Shared here
// since the career and single-year pages offer the same "sort by discipline"
// option that club records uses by default -- see api.py for the full
// reasoning (year-range checks, gender-split specs left unmerged, etc.).

const CATEGORY_RUNNING = 0, CATEGORY_WALK = 1, CATEGORY_HURDLE = 2, CATEGORY_STEEPLE = 3,
  CATEGORY_JUMP = 4, CATEGORY_THROW = 5, CATEGORY_COMBINED = 6, CATEGORY_RELAY = 7;

const JUMP_ORDER = { "Dalj": 0, "Vis": 1, "Troskok": 2, "Motka": 3 };
const THROW_ORDER = { "Kugla": 0, "Disk": 1, "Koplje": 2, "Kladivo": 3, "Vortex": 4, "Loptica": 5 };
const COMBINED_ORDER = {
  "Troboj": 0, "Četveroboj": 1, "Petoboj": 2, "Šestoboj": 3,
  "Sedmoboj": 4, "Osmoboj": 5, "Desetoboj": 6,
};
const RELAY_ORDER = { "4x60m": 0, "4x100m": 1, "4x200m": 2, "4x300m": 3, "4x400m": 4, "4x800m": 5 };

function implementWeightKg(name) {
  const match = name.match(/([\d,.]+)\s*(kg|g)\b/i);
  if (!match) return 0;
  const value = parseFloat(match[1].replace(",", "."));
  return match[2].toLowerCase() === "g" ? value / 1000 : value;
}

function distanceKey(name) {
  const lower = name.toLowerCase();
  if (lower.includes("milj")) {  // "Milja" (1 mile) or "2 milje" (2 miles)
    const numMatch = name.match(/^(\d+)/);
    return (numMatch ? parseInt(numMatch[1], 10) : 1) * 1609;
  }
  if (lower.includes("polumaraton")) return 21097;  // before "maraton" -- it's a substring of this
  if (lower.includes("maraton")) return 42195;
  if (lower.startsWith("1 sat")) return 45000;  // has.hr places this between Maraton and 50 km
  if (/\bsat/.test(lower)) {  // "6 sati" / "12 sati" / "24 sata" -- after 50km/100km
    const hourMatch = name.match(/^(\d+)/);
    const hours = hourMatch ? parseInt(hourMatch[1], 10) : 1;
    return 1_000_000 + hours;
  }
  const kmMatch = lower.match(/^(\d+(?:[.,]\d+)?)\s*km/);
  if (kmMatch) return parseFloat(kmMatch[1].replace(",", ".")) * 1000;
  const mMatch = name.match(/^(\d+)/);
  if (mMatch) return parseInt(mMatch[1], 10);
  return Infinity;
}

function disciplineSortKey(name) {
  const lower = name.toLowerCase();
  const baseWord = name.replace(/\s*\([^)]*\)\s*$/, "").trim().split(" ")[0];

  if (baseWord in COMBINED_ORDER) return [CATEGORY_COMBINED, COMBINED_ORDER[baseWord], 0, name];
  if (baseWord in JUMP_ORDER) return [CATEGORY_JUMP, JUMP_ORDER[baseWord], lower.includes("zona") ? 1 : 0, name];
  if (baseWord in THROW_ORDER) return [CATEGORY_THROW, THROW_ORDER[baseWord], implementWeightKg(name), name];
  // Relays: "4x100m"-style and dash-separated medley legs ("100-200-300-400m"),
  // plus anything explicitly named a "štafeta" (relay).
  if (/^\d+(x\d+|-\d+)+/.test(lower) || lower.includes("štafeta") || lower.includes("stafeta")) {
    return [CATEGORY_RELAY, baseWord in RELAY_ORDER ? RELAY_ORDER[baseWord] : 99, 0, name];
  }
  if (lower.includes("zapreke") || lower.includes("zapr.")) return [CATEGORY_STEEPLE, distanceKey(name), 0, name];
  if (lower.includes("prepone")) return [CATEGORY_HURDLE, distanceKey(name), 0, name];
  if (lower.includes("hodanje")) return [CATEGORY_WALK, distanceKey(name), 0, name];
  return [CATEGORY_RUNNING, distanceKey(name), 0, name];
}

export function disciplineCompare(nameA, nameB) {
  const a = disciplineSortKey(nameA);
  const b = disciplineSortKey(nameB);
  for (let i = 0; i < a.length; i++) {
    if (a[i] < b[i]) return -1;
    if (a[i] > b[i]) return 1;
  }
  return 0;
}
