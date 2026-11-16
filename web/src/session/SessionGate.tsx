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
import { createContext, type FormEvent, type ReactNode, useContext, useEffect, useState } from "react";

import { api, ApiError, onUnauthorized, setSessionCsrf } from "../api/client";
import type { Session } from "../api/types";
import { errorCopy } from "../copy/errors";
import { Button, Input } from "../ds";

interface SessionContextValue { session: Session | null; signOut: () => Promise<void> }

const SessionContext = createContext<SessionContextValue>({ session: null, signOut: async () => {} });
export const useSession = () => useContext(SessionContext);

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
