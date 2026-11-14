import type { Catalog } from "../api/types";

export const CATALOG: Catalog = {
  policy_version: "1",
  notice: "A pack switches on the data types that policy maps to that framework.",
  categories: [{ id: "pi", name: "Personal Information" }, { id: "pfi", name: "Financial Information" }],
  data_types: [
    { id: "PERSON", category: "pi", name: "Person", description: "A person's name.",
      masked_example: "R**** S*****", label: "PERSON" },
    { id: "PHONE", category: "pi", name: "Phone number", description: "Phone numbers.",
      masked_example: "+91 ***** *3210", label: "PHONE NUMBER" },
    { id: "EMAIL", category: "pi", name: "Email address", description: "Emails.",
      masked_example: "r****@e******.com", label: "EMAIL ADDRESS" },
    { id: "BANK_ACCOUNT", category: "pfi", name: "Bank account number", description: "Accounts.",
      masked_example: "********7302", label: "BANK ACCOUNT NUMBER" },
  ],
  packs: [
    { id: "GDPR", label: "GDPR", data_type_ids: ["PERSON", "PHONE", "EMAIL"] },
    { id: "EVERYTHING", label: "Everything", data_type_ids: ["PERSON", "PHONE", "EMAIL", "BANK_ACCOUNT"] },
  ],
};
