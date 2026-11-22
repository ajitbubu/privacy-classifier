/**
 * Fetch now and then every `intervalMs` while mounted. On failure the last
 * good data stays (ui design 2B: pages keep their last data while offline) and
 * `error` says why. A tick is skipped while the previous request is still
 * running, so slow requests never pile up; an explicit refresh() always runs.
 */
import { useCallback, useEffect, useRef, useState } from "react";

import { ApiError } from "../api/client";

// PRD P7: updates without a refresh (polling)
export function usePoll<T>(load: () => Promise<T>, intervalMs: number | null,
                           deps: unknown[] = []) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [loading, setLoading] = useState(true);
  const loader = useRef(load);
  loader.current = load;
  const inFlight = useRef(0);
  // Review of PR #9: only the latest request's answer is kept, so a slow answer to an older
  // request (an original text asked for before "Hide Original") never replaces a newer one.
  const latest = useRef(0);

  const refresh = useCallback(async () => {
    inFlight.current += 1;
    const mine = ++latest.current;
    try {
      const value = await loader.current();
      if (mine === latest.current) {
        setData(value);
        setError(null);
      }
    } catch (caught) {
      if (mine === latest.current) {
        setError(caught instanceof ApiError ? caught : new ApiError(0, "unexpected_error"));
      }
    } finally {
      inFlight.current -= 1;
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    setLoading(true);
    void refresh();
    if (intervalMs === null) return;
    const timer = window.setInterval(() => {
      if (inFlight.current === 0) void refresh();
    }, intervalMs);
    return () => window.clearInterval(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [refresh, intervalMs, ...deps]);

  return { data, error, loading, refresh };
}
