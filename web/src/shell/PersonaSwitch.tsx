/**
 * web W67: "Viewing as", the persona whose home "/" opens. Choosing one opens its home; it changes
 * no section and no permission. In the top bar, and in the sidebar's drawer on a phone.
 */
import { useNavigate } from "react-router-dom";

import { Select } from "../ds";
import { homeOf, PERSONAS, type PersonaId, usePersona } from "./persona";

const NO_PERSONA = "none";

/** web W67: choosing a persona opens its home; it changes no section and no permission. */
export function PersonaSwitch({ className = "" }: { className?: string }) {
  const [persona, setPersona] = usePersona();
  const navigate = useNavigate();
  return (
    <div className={`persona-switch ${className}`.trim()}>
      <span className="persona-switch-label" aria-hidden="true">Viewing as</span>
      <Select size="sm" value={persona ?? NO_PERSONA} aria-label="Viewing as"
              options={[{ value: NO_PERSONA, label: "Everyone (Overview)" },
                        ...PERSONAS.map((p) => ({ value: p.id, label: p.label }))]}
              onValueChange={(value: string) => {
                const id = value === NO_PERSONA ? null : (value as PersonaId);
                setPersona(id);
                navigate(homeOf(id));
              }} />
    </div>
  );
}
