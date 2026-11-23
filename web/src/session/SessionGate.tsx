/**
 * Who is signed in (TODOS.md "Real browser login").
 *
 * On load the app asks the API who it is talking to:
 *   - a session cookie            -> the app, with the person's name and Sign Out;
 *   - a key added by the proxy    -> the app, as before (one person's machine);
 *   - neither (401)               -> the sign-in form, and nothing else.
 * Any later 401 (the session expired, or the person signed out in another tab)
 * brings the sign-in form back.
 *
 * The API key is typed into a password field, sent once and forgotten: it is
 * never kept in state after the request, in storage, or in the URL. The session
 * itself is an HttpOnly cookie this code cannot read.
 */
import { Info } from "lucide-react";
import { createContext, type FormEvent, type ReactNode, useContext, useEffect, useState } from "react";

import { api, ApiError, onUnauthorized, setSessionCsrf } from "../api/client";
import type { Session } from "../api/types";
import { errorCopy } from "../copy/errors";
import { Button, Input } from "../ds";

interface SessionContextValue { session: Session | null; signOut: () => Promise<void> }

export const SessionContext = createContext<SessionContextValue>({ session: null, signOut: async () => {} });
export const useSession = () => useContext(SessionContext);

// Roles (backend: keys.ROLES; api.py holds the route table). The API decides;
// this only stops the UI offering what it will refuse.
const RANK = { viewer: 0, reviewer: 1, admin: 2 } as const;
export type Role = keyof typeof RANK;
const A_ROLE: Record<Role, string> = { viewer: "a viewer", reviewer: "a reviewer", admin: "an administrator" };

/** Whether the signed-in person's role covers an action. A key with no role
 *  (or a session we could not read) may try everything. */
export function useCan(): (need: Role) => boolean {
  const role = useSession().session?.role;
  return (need) => role == null || RANK[role] >= RANK[need];
}

/** web W11 (PRD S8; web K18): whether the signed-in person may pause, resume or stop a scan that
 *  `owner` started: an admin any, a reviewer only their own, a viewer none. A key with no role
 *  may do everything, as the API allows. */
export function useMayControl(): (owner: string | null | undefined) => boolean {
  const session = useSession().session;
  return (owner) => {
    const role = session?.role;
    if (role == null || role === "admin") return true;
    return role === "reviewer" && owner === session?.actor;
  };
}

/** Why some actions on this page are off. `what` reads as a singular subject:
 *  "Starting, pausing or stopping a scan". Renders nothing when the role allows it. */
export function RoleBanner({ need, what }: { need: Role; what: string }) {
  const role = useSession().session?.role;
  if (role == null || RANK[role] >= RANK[need]) return null;
  return (
    <div className="banner banner-info" role="status">
      <Info aria-hidden="true" />
      <span>You are signed in as {A_ROLE[role]}. {what} needs {A_ROLE[need]}.</span>
    </div>
  );
}

type State = "checking" | "signed_out" | "unknown" | Session;

export function SessionGate({ children }: { children: ReactNode }) {
  const [state, setState] = useState<State>("checking");

  useEffect(() => {
    onUnauthorized(() => { setSessionCsrf(null); setState("signed_out"); });
    api.session().then((session) => { setSessionCsrf(session.csrf); setState(session); })
      // Anything but 401 (the API is down, say): show the app, which says so.
      .catch((caught) => setState(caught instanceof ApiError && caught.status === 401
        ? "signed_out" : "unknown"));
    return () => onUnauthorized(null);
  }, []);

  if (state === "checking") return <p className="muted signin-wait" aria-busy="true">Loading…</p>;
  if (state === "signed_out") {
    return <SignIn onSignedIn={(session) => { setSessionCsrf(session.csrf); setState(session); }} />;
  }
  const session = state === "unknown" ? null : state;
  const signOut = async () => {
    try { await api.signOut(); } catch { /* the session may already be gone */ }
    setSessionCsrf(null);
    setState("signed_out");
  };
  return <SessionContext.Provider value={{ session, signOut }}>{children}</SessionContext.Provider>;
}

function SignIn({ onSignedIn }: { onSignedIn: (session: Session) => void }) {
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const field = event.currentTarget.elements.namedItem("api-key") as HTMLInputElement;
    const key = field.value;
    field.value = "";  // not kept anywhere once sent
    if (!key) { setProblem("Enter your API key."); return; }
    setBusy(true);
    setProblem(null);
    try {
      onSignedIn(await api.signIn(key));
    } catch (caught) {
      const code = caught instanceof ApiError ? caught.code : "unexpected_error";
      setProblem(code === "unauthorized" ? "That key wasn't recognised. Check it and try again."
        : `${errorCopy(code).title} ${errorCopy(code).fix}`);
      setBusy(false);
    }
  }

  return (
    <main className="signin" id="main">
      <form className="card signin-card" onSubmit={(event) => void submit(event)} aria-labelledby="signin-title">
        <img src="/favicon.svg" alt="" width={40} height={40} />
        <h1 id="signin-title" className="page-title">Sign in to AI Data Discovery</h1>
        <p className="muted" style={{ margin: 0 }}>Use the API key you were given. It names you on
          approvals and other reviewed actions, so don't share it.</p>
        <label htmlFor="api-key" style={{ fontWeight: 500 }}>Your API key</label>
        <Input id="api-key" name="api-key" type="password" autoComplete="off" autoFocus
               aria-describedby={problem ? "signin-problem" : undefined} aria-invalid={problem ? true : undefined} />
        {problem && <p id="signin-problem" role="alert" className="inline-error" style={{ margin: 0 }}>{problem}</p>}
        <Button type="submit" variant="default" size="xl" disabled={busy}>{busy ? "Signing in…" : "Sign In"}</Button>
      </form>
    </main>
  );
}
