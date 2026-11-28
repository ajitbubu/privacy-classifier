/**
 * web W43c: where a source's sign-in comes back. The provider sends the browser here, to the
 * app, not to /api: the proxy guard refuses every cross-site request to the API. This page then
 * posts the code and state from this origin, with the CSRF header, and the server exchanges
 * the code. The configuration panel that opened this window learns the outcome from the server.
 * The code is never shown, stored or logged here.
 */
import { CheckCircle2, ShieldAlert } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { api, ApiError } from "../api/client";
import { errorCopy } from "../copy/errors";
import { PageHeader } from "../components/PageHeader";

type Outcome = { ok: true; username: string | null } | { ok: false; code: string } | null;

export function OAuthCallback() {
  const [outcome, setOutcome] = useState<Outcome>(null);
  const sent = useRef(false);  // once: a state is finished only once
  useEffect(() => {
    if (sent.current) return;
    sent.current = true;
    const query = new URLSearchParams(window.location.search);
    const state = query.get("state");
    // the code leaves the address bar before anything else happens
    window.history.replaceState(null, "", window.location.pathname);
    if (!state) { setOutcome({ ok: false, code: "oauth_state_unknown" }); return; }
    api.finishSignIn(state, { code: query.get("code"), error: query.get("error") })
      .then((done) => setOutcome(done.ok ? { ok: true, username: done.username ?? null }
                                         : { ok: false, code: done.code ?? "oauth_exchange_failed" }))
      .catch((caught) => setOutcome({ ok: false, code: caught instanceof ApiError ? caught.code : "unexpected_error" }));
  }, []);

  return (
    <section className="page oauth-callback" aria-live="polite">
      <PageHeader title="Source Sign-In" />
      {outcome === null && <p>Finishing the sign-in…</p>}
      {outcome?.ok && (
        <p className="src-note sf-ok"><CheckCircle2 aria-hidden="true" />
          Signed in{outcome.username ? ` as ${outcome.username}` : ""}. You can close this window and return to the configuration.</p>
      )}
      {outcome && !outcome.ok && (
        <p role="alert" className="src-note sf-warn"><ShieldAlert aria-hidden="true" />
          {errorCopy(outcome.code).title} {errorCopy(outcome.code).fix}</p>
      )}
    </section>
  );
}
