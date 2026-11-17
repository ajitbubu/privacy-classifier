import { api } from "../api/client";
import { usePoll } from "./usePoll";

export const WORKER_GRACE_MS = 30_000;

/** API and worker status, polled every 10 s (ui design 2B). */
export function useHealth() {
  return usePoll(api.health, 10_000);
}
