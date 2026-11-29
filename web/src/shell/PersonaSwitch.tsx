/**
 * web W67, W69: "Viewing as", the persona whose home "/" opens and whose order the sidebar
 * takes. Choosing one opens its home; it hides no section and changes no permission.
 */
import { useNavigate } from "react-router-dom";

import { Select } from "../ds";
import { homeOf, PERSONAS, type PersonaId, usePersona } from "./persona";

const NO_PERSONA = "none";

export function PersonaSwitch() {
  const [persona, setPersona] = usePersona();
  const navigate = useNavigate();
  return (
    <div className="persona-switch">
      <span className="persona-switch-label" aria-hidden="true">Viewing as</span>
      <Select size="lg" value={persona ?? NO_PERSONA} aria-label="Viewing as"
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
