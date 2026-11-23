import type { Catalog } from "../api/types";

export const CATALOG: Catalog = {
  policy_version: "1",
  notice: "A pack switches on the data types that policy maps to that framework.",
  categories: [{ id: "pi", name: "Personal Information", description: "Details that identify a person." },
               { id: "pfi", name: "Financial Information" }],
  data_types: [
    { id: "PERSON", category: "pi", name: "Person", description: "A person's name.",
      masked_example: "XXXXX XXXXXX", label: "PERSON" },
    { id: "PHONE", category: "pi", name: "Phone number", description: "Phone numbers.",
      masked_example: "+XX XXXXX XXXXX", label: "PHONE NUMBER" },
    { id: "EMAIL", category: "pi", name: "Email address", description: "Emails.",
      masked_example: "XXXXX@XXXXXXX.XXX", label: "EMAIL ADDRESS" },
    { id: "BANK_ACCOUNT", category: "pfi", name: "Bank account number", description: "Accounts.",
      masked_example: "XXXXXXXXXXXX", label: "BANK ACCOUNT NUMBER" },
  ],
  packs: [
    { id: "GDPR", label: "GDPR", data_type_ids: ["PERSON", "PHONE", "EMAIL"],
      description: "European Union and EEA. The 3 data types policy maps to GDPR: Personal Information 3." },
    { id: "EVERYTHING", label: "Everything", data_type_ids: ["PERSON", "PHONE", "EMAIL", "BANK_ACCOUNT"] },
  ],
};
