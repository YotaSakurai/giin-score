const REVIEWER_ID_KEY = "giin-score-reviewer-id";
// いいね用IDはレビュー投稿用IDと分ける（片方が漏れてももう片方に波及しない）
const LIKER_ID_KEY = "giin-score-liker-id";
// レビューID -> 編集用トークン（作成時に一度だけ受け取り保存する）
const REVIEW_TOKENS_KEY = "giin-score-review-tokens";
// 議員ID -> 自分のレビューID
const MY_REVIEWS_KEY = "giin-score-my-reviews";
const DISPLAY_NAME_KEY = "giin-score-display-name";

export function getReviewerId(): string {
  if (typeof window === "undefined") return "";
  try {
    let id = localStorage.getItem(REVIEWER_ID_KEY);
    if (!id) {
      id = crypto.randomUUID();
      localStorage.setItem(REVIEWER_ID_KEY, id);
    }
    return id;
  } catch {
    return "";
  }
}

export function getDisplayName(): string | null {
  if (typeof window === "undefined") return null;
  try {
    return localStorage.getItem(DISPLAY_NAME_KEY);
  } catch {
    return null;
  }
}

export function setDisplayName(name: string): void {
  if (typeof window === "undefined") return;
  try {
    localStorage.setItem(DISPLAY_NAME_KEY, name);
  } catch {
    // ignore
  }
}

function getOrCreateId(key: string): string {
  if (typeof window === "undefined") return "";
  try {
    let id = localStorage.getItem(key);
    if (!id) {
      id = crypto.randomUUID();
      localStorage.setItem(key, id);
    }
    return id;
  } catch {
    return "";
  }
}

export function getLikerId(): string {
  return getOrCreateId(LIKER_ID_KEY);
}

/** 既存レビューと衝突して投稿できない場合に投稿用IDを作り直す */
export function resetReviewerId(): string {
  if (typeof window === "undefined") return "";
  try {
    const id = crypto.randomUUID();
    localStorage.setItem(REVIEWER_ID_KEY, id);
    return id;
  } catch {
    return "";
  }
}

function readJsonMap<T>(key: string): Record<string, T> {
  if (typeof window === "undefined") return {};
  try {
    const raw = localStorage.getItem(key);
    return raw ? (JSON.parse(raw) as Record<string, T>) : {};
  } catch {
    return {};
  }
}

function writeJsonMap<T>(key: string, map: Record<string, T>): void {
  try {
    localStorage.setItem(key, JSON.stringify(map));
  } catch {
    // ignore
  }
}

export function getReviewToken(reviewId: number): string | null {
  return readJsonMap<string>(REVIEW_TOKENS_KEY)[String(reviewId)] ?? null;
}

export function getMyReviewId(memberId: number): number | null {
  return readJsonMap<number>(MY_REVIEWS_KEY)[String(memberId)] ?? null;
}

export function saveReviewToken(memberId: number, reviewId: number, token: string): void {
  const tokens = readJsonMap<string>(REVIEW_TOKENS_KEY);
  tokens[String(reviewId)] = token;
  writeJsonMap(REVIEW_TOKENS_KEY, tokens);
  const mine = readJsonMap<number>(MY_REVIEWS_KEY);
  mine[String(memberId)] = reviewId;
  writeJsonMap(MY_REVIEWS_KEY, mine);
}

export function removeReviewToken(memberId: number, reviewId: number): void {
  const tokens = readJsonMap<string>(REVIEW_TOKENS_KEY);
  delete tokens[String(reviewId)];
  writeJsonMap(REVIEW_TOKENS_KEY, tokens);
  const mine = readJsonMap<number>(MY_REVIEWS_KEY);
  if (mine[String(memberId)] === reviewId) {
    delete mine[String(memberId)];
    writeJsonMap(MY_REVIEWS_KEY, mine);
  }
}
