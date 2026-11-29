/** web W67: "/" opens the persona's home, or the Overview with none; replaced, so Back skips it. */
import { Navigate } from "react-router-dom";

import { homeOf, usePersona } from "./persona";

export function PersonaHome() {
  const [persona] = usePersona();
  return <Navigate replace to={homeOf(persona)} />;
}
