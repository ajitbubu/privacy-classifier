export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  const units = ["KB", "MB", "GB", "TB", "PB"];  // web W115: a source can hold terabytes
  let value = bytes / 1024;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) { value /= 1024; unit += 1; }
  return `${value >= 10 ? Math.round(value) : value.toFixed(1)} ${units[unit]}`;
}

export function formatDuration(ms: number): string {
  const minutes = Math.floor(ms / 60_000);
  if (minutes < 1) return "Under a minute";
  if (minutes < 60) return `${minutes} min`;
  const hours = Math.floor(minutes / 60);
  return `${hours} h ${minutes % 60} min`;
}

const dateTime = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" });
const dateOnly = new Intl.DateTimeFormat(undefined, { dateStyle: "medium" });
export const formatDateTime = (ms: number) => dateTime.format(new Date(ms));
export const formatDate = (ms: number) => dateOnly.format(new Date(ms));
const timeOnly = new Intl.DateTimeFormat(undefined, { timeStyle: "short" });
/** web W85: "10:38 AM", the end of a range on the same page. */
export const formatTime = (ms: number) => timeOnly.format(new Date(ms));
const shortThisYear = new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
const shortOtherYear = new Intl.DateTimeFormat(undefined, { year: "numeric", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
/** "Nov 14, 1:20 AM" (the year only when it isn't this one): for a table row (canvas 04a). */
export const formatShortDateTime = (ms: number, now = Date.now()) =>
  (new Date(ms).getFullYear() === new Date(now).getFullYear() ? shortThisYear : shortOtherYear).format(new Date(ms));

export function extensionOf(name: string): string {
  const dot = name.lastIndexOf(".");
  return dot > 0 ? name.slice(dot).toLowerCase() : "";
}

/** web W99 (canvas 00b "3 days ago"): how long ago, in words; a month or more is the date. */
export function formatAgo(ms: number, now = Date.now()): string {
  const minutes = Math.floor(Math.max(0, now - ms) / 60_000);
  if (minutes < 1) return "Just now";
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} h ago`;
  const days = Math.floor(hours / 24);
  if (days < 30) return days === 1 ? "Yesterday" : `${days} days ago`;
  return formatDate(ms);
}

/** web W129: a count as a chip writes it: exact below 10,000, else short (243K, 1.4M), never
 *  rounded up past what it is (999,950 is 999K, not 1M; tenths below 100 of a unit). */
export function compact(n: number): string {
  if (Math.abs(n) < 10_000) return n.toLocaleString("en-US");
  for (const [size, unit] of [[1e9, "B"], [1e6, "M"], [1e3, "K"]] as const) {
    if (Math.abs(n) >= size) {
      const tenths = Math.floor((n / size) * 10) / 10;
      return `${tenths >= 100 ? Math.floor(tenths) : tenths}${unit}`;
    }
  }
  return String(n);
}
