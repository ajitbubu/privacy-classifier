// Invented sample values only.
export const SAMPLE_TXT = "Name: Alex Morgan\nEmail: alex.morgan@example.com\nPhone: +91 98765 43210\n";
export const SAMPLE_CSV = "Name,Email,Phone\r\nSam Lee,sam.lee@example.org,+91 91234 56789\r\n";
export const RAW_VALUES = ["alex.morgan@example.com", "sam.lee@example.org", "98765 43210", "91234 56789"];

export const file = (name: string, text: string) =>
  ({ name, mimeType: "text/plain", buffer: Buffer.from(text) });
