/** Not-redacted and coverage reasons → plain sentence + fix (design 1C: each
 *  reason says how to fix it). Unknown codes still show their code. */
const REASONS: Record<string, { text: string; fix: string }> = {
  kept_by_reviewer: { text: "Kept by reviewer", fix: "Change the decision in Preview to redact it." },
  format_not_supported: { text: "Redaction for this file type isn't available yet",
                          fix: "Convert the file to TXT or CSV and scan it again." },
  file_not_fully_scanned: { text: "Part of the file wasn't scanned",
                            fix: "Fix what was skipped (see the file's coverage), then scan again." },
  source_changed: { text: "The uploaded file changed after scanning", fix: "Upload it again and rescan." },
  verification_failed: { text: "The redacted copy failed its check",
                         fix: "Nothing was written. Scan the file again, then approve." },
  residual_detection: { text: "A value was still detected after masking",
                        fix: "Choose a stricter style (Black Out or Label) for this type." },
  position_unmapped: { text: "A finding couldn't be located in the file safely",
                       fix: "The file was left unchanged. Scan it again." },
  position_out_of_range: { text: "A finding couldn't be located in the file safely",
                           fix: "The file was left unchanged. Scan it again." },
  source_map_mismatch: { text: "The file couldn't be mapped for redaction",
                         fix: "The file was left unchanged. Scan it again." },
  storage_object_missing: { text: "The uploaded file is missing", fix: "Upload it again." },
  page_without_text_ocr_off: { text: "A page had no text and text recognition is off",
                               fix: "Turn on text recognition (PII_OCR=on) and scan again." },
  attachment_type_not_scanned: { text: "An attachment's type isn't scanned",
                                 fix: "Save the attachment separately as a supported type." },
  attachment_failed: { text: "An attachment couldn't be read", fix: "Open and re-save the attachment." },
  scan_stopped: { text: "The scan was stopped before this file", fix: "Start a new scan for it." },
};

export function reasonCopy(code: string): { text: string; fix: string } {
  return REASONS[code] ?? { text: `Not redacted (${code})`, fix: "Contact support with this code." };
}
