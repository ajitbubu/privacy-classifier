// Test helper: render as a person signed in with a role (null: a key with none).
import type { ReactNode } from "react";

import type { Session } from "../api/types";
import { SessionContext } from "../session/SessionGate";

export function AsRole({ role, children }: { role: Session["role"]; children: ReactNode }) {
  const session: Session = { actor: "asha", role, signed_in_with: "session", csrf: "c", expires_ms: 1 };
  return (
    <SessionContext.Provider value={{ session, signOut: async () => {} }}>{children}</SessionContext.Provider>
  );
}
