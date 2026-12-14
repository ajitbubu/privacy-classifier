/** Not-redacted and coverage reasons → plain sentence + fix (ui design 1C: each
 *  reason says how to fix it). Unknown codes still show their code. */
const REASONS: Record<string, { text: string; fix: string }> = {
  kept_by_reviewer: { text: "Kept by reviewer", fix: "Change the decision in Preview to redact it." },
  // web W14 (PRD R6): where a Keep came from
  dismissed: { text: "Dismissed by a reviewer", fix: "Change that finding's decision in Preview to redact it, then approve again." },
  report_only: { text: "Report only: its data type is reported, not redacted",
                 fix: "Set the data type to Redact in Preview, then approve again." },
  // canvas 04a: an item no approval covers yet says why it isn't redacted.
  awaiting_approval: { text: "Waiting for a reviewer to approve its redaction",
                       fix: "Start a redaction job for this scan, check the preview, and approve it." },
  // web W25: a scheduled source is scanned and reported, never changed in place.
  report_only_source: { text: "Sources are scanned and reported, never changed",
                        fix: "Fix it in the source, or mark it Not Sensitive if it isn't personal data." },
  marked_not_sensitive: { text: "Marked Not Sensitive by a reviewer",
                          fix: "Undo the mark if it is personal data after all." },
  // gap T33
  kept_needs_review: { text: "Kept: needs review, and nobody chose Redact",
                       fix: "Open Preview, choose Redact for the ones that are personal data, and approve again." },
  format_not_supported: { text: "Redaction for this file type isn't available yet",
                          fix: "The file was scanned. Save it as a type that gets a redacted copy (an image as PNG or JPEG, a document as DOCX or PDF) and scan it again." },
  // web W110: a HEIC photo's copy is one JPEG
  image_sequence_not_supported: { text: "This photo holds more than one image, and its copy can hold only one",
                                  fix: "Save the image you need as a JPEG and scan it again." },
  file_not_fully_scanned: { text: "Part of the file wasn't scanned",
                            fix: "Fix what was skipped (see the file's coverage), then scan again." },
  file_too_large_to_redact: { text: "Redacted copies aren't made of files this large yet",
                              fix: "The file was scanned. Split it into files under 10 MB to get redacted copies." },
  source_changed: { text: "The uploaded file changed after scanning", fix: "Upload it again and rescan." },
  // gap T146: the check refuses the same file the same way each time, so scanning it again
  // doesn't help; a PDF's result also says which check (DETAILS below)
  verification_failed: { text: "The redacted copy failed its check",
                         fix: "Nothing was written. This file is refused the same way each time: open and re-save it, upload that copy, and approve its redaction." },
  residual_detection: { text: "A value was still detected after masking",
                        fix: "Choose a stricter style (Black Out or Label) for this type." },
  approved_value_left: { text: "A value approved for redaction was still in the copy",
                         fix: "Nothing was written. Scan the file again, then approve." },
  // web W14 (PRD R7): more places were left than the list holds
  residuals_not_listed: { text: "More places were still detected", fix: "Fix the places listed, then approve again." },
  position_unmapped: { text: "A finding couldn't be located in the file safely",
                       fix: "The file was left unchanged. Scan it again." },
  position_out_of_range: { text: "A finding couldn't be located in the file safely",
                           fix: "The file was left unchanged. Scan it again." },
  source_map_mismatch: { text: "The file couldn't be mapped for redaction",
                         fix: "The file was left unchanged. Scan it again." },
  key_mask_reads_as_field_name: { text: "A field name holds personal data, and its mask would read as an ordinary name",
                                  fix: "Scan again with * or # as the asterisk character, or use Label or Black Out for this type." },
  image_styles_as_black_boxes: { text: "Values are covered with black boxes",
                                 fix: "Every style but Black Out writes text, which can't be written into an image or a PDF page." },
  // gap T26b
  // gap T26c
  vault_unavailable: { text: "Tokenize needs the vault, and it couldn't be used",
                       fix: "Check PII_VAULT_URL and PII_VAULT_KEY_FILE for the worker, or choose another style, then approve again." },
  vault_value_unavailable: { text: "A value to tokenize couldn't be read from the file",
                             fix: "The file was left unchanged. Scan it again, or choose another style for this type." },
  // /review of PR #10
  vault_token_conflict: { text: "The vault changed while this file was being tokenized",
                          fix: "No copy was kept, and it was tried twice. Approve again to make it." },
  vault_value_erased: { text: "A value of a data type in this file was erased from the vault while the copy was being made",
                        fix: "No copy was kept, so the erasure stands. Approve again to make the copy; if the erased value is still in this file, that stores it in the vault again." },
  pseudonym_key_missing: { text: "Hash and Pseudonymize need a key this server doesn't have",
                           fix: "Set PII_PSEUDONYM_KEY_FILE for the API and the worker, or choose another style, then approve again." },
  pdf_grouped_pictures_not_supported: { text: "This PDF has pictures inside grouped content that can't be taken out safely",
                                        fix: "Pictures on a text page aren't scanned, so they can't go into the copy. Save the PDF without them, or print it to a new PDF, then scan again." },
  pdf_unreadable: { text: "The PDF couldn't be read for redaction", fix: "Open and re-save it, then scan again." },
  pdf_render_pixel_limit: { text: "A page of this PDF is too large to redact", fix: "Split or resize the page, then scan again." },
  image_redaction_needs_tesseract: { text: "Images and scanned pages can only be redacted with the Tesseract text reader",
                                     fix: "Scan again with PII_OCR_ENGINE=tesseract." },
  image_unreadable: { text: "The image couldn't be read for redaction", fix: "Open and re-save it, then scan again." },
  key_collision: { text: "Two masked keys would have the same name",
                   fix: "In Preview, keep one of those keys (with a reason) so they stay distinct." },
  redaction_time_limit: { text: "Redacting this file took too long",
                          fix: "Split it into smaller files, then scan and approve again." },
  redaction_memory_limit: { text: "Redacting this file needed too much memory",
                            fix: "Split it into smaller files, then scan and approve again." },
  redaction_crashed: { text: "Redacting this file stopped unexpectedly",
                       fix: "Approve again; if it repeats, open and re-save the file." },
  redaction_failed: { text: "This file couldn't be redacted",
                      fix: "Open and re-save the file, then scan and approve again." },
  scan_recovery_limit: { text: "Scanning stopped unexpectedly several times",
                         fix: "Remove the file that was being scanned, then scan the rest again." },
  verification_detector_failed: { text: "Detection failed while checking the redacted copy",
                                  fix: "No copy was kept. Approve again; if it repeats, check the detection model." },
    docx_invalid: { text: "The document couldn't be opened for redaction",
                  fix: "Open and re-save it in Word, then scan again." },
    xlsx_invalid: { text: "The workbook couldn't be opened for redaction",
                  fix: "Open and re-save it in Excel, then scan again." },
  no_visible_sheets: { text: "Every sheet in the workbook is hidden",
                       fix: "Unhide the sheets you need, re-save, then scan again." },
    json_invalid: { text: "The file isn't valid JSON any more", fix: "Upload it again and rescan." },
  storage_object_missing: { text: "The uploaded file is missing", fix: "Upload it again." },
  page_without_text_ocr_off: { text: "A page had no text and text recognition is off",
                               fix: "Turn on text recognition (PII_OCR=on) and scan again." },
  attachment_type_not_scanned: { text: "An attachment's type isn't scanned",
                                 fix: "Save the attachment separately as a supported type." },
  attachment_failed: { text: "An attachment couldn't be read", fix: "Open and re-save the attachment." },
  // web W18: a deck's embedded objects (a chart's workbook) are listed, not scanned
  embedded_object_not_scanned: { text: "An embedded object (a chart's data) isn't scanned",
                                 fix: "Scan the original file it came from." },
  // web W123, W124: a picture inside a drawing, Word or PowerPoint file that wasn't read (a
  // DOCX copy removes every picture, so it never leaves in a copy)
  embedded_image_not_scanned: { text: "A picture inside the file isn't scanned",
                                fix: "Turn on text recognition, or save the picture as a PNG or JPEG and scan it on its own." },
  // web W127: pictures in a PowerPoint 97-2003 deck aren't read (the .ppt reader reads text only)
  ppt_pictures_not_read: { text: "Pictures in the PowerPoint deck weren't scanned",
                           fix: "Save it as .pptx in PowerPoint (pictures there are read with text recognition), then scan again." },
  // web W128: a PowerPoint master (.pptx or .ppt) that doesn't hold together; the slides were read
  masters_not_read: { text: "A master slide in the PowerPoint deck couldn't be read",
                      fix: "Open the deck in PowerPoint and save it again, then scan again." },
  // web W126: pictures in a Word 97-2003 document aren't read (the .doc reader reads text only)
  doc_pictures_not_read: { text: "Pictures in the Word document weren't scanned",
                           fix: "Save it as .docx in Word (pictures there are read with text recognition), then scan again." },
  // web W125: a DICOM image's pixels not read for burned-in text (the file's coverage says why)
  dicom_pixels_not_read: { text: "The image's pixels weren't read for burned-in text",
                           fix: "Turn on text recognition, or export the image uncompressed in grayscale or RGB, then scan again." },
  // web W19: a file inside an archive that was not read (its row says why)
  archive_member_not_scanned: { text: "A file inside the archive wasn't scanned",
                                fix: "Open the archive's files in the Files table to see why." },
  scan_stopped: { text: "The scan was stopped before this file", fix: "Start a new scan for it." },
};

export function reasonCopy(code: string): { text: string; fix: string } {
  return REASONS[code] ?? { text: `Not redacted (${code})`, fix: "Contact support with this code." };
}

/** gap T146: which of a PDF copy's checks refused it (with verification_failed), kept with the
 *  file's redaction result. Fixed codes, never a value. */
const DETAILS: Record<string, { text: string; fix: string }> = {
  pdf_kept_text_under_box: { text: "The redacted copy failed its check (text that stays in the copy would be under a black box)",
                             fix: "Nothing was written. A word printed on or touching a value would be hidden with it. Save the PDF again from where it was made, with the word apart from the value, upload that copy, and approve its redaction." },
  pdf_page_keys_left: { text: "The redacted copy failed its check (a page still held notes, links or other extras the copy leaves out)",
                        fix: "Nothing was written. Print the PDF to a new PDF, upload that copy, and approve its redaction." },
  pdf_page_count_changed: { text: "The redacted copy failed its check (it didn't have the same pages as the file)",
                            fix: "Nothing was written. Print the PDF to a new PDF, upload that copy, and approve its redaction." },
  pdf_text_layer_mismatch: { text: "The redacted copy failed its check (a page's text wasn't exactly the text kept)",
                             fix: "Nothing was written. Print the PDF to a new PDF, upload that copy, and approve its redaction." },
  pdf_page_size_changed: { text: "The redacted copy failed its check (a page came out a different size)",
                           fix: "Nothing was written. Print the PDF to a new PDF, upload that copy, and approve its redaction." },
  pdf_box_not_black: { text: "The redacted copy failed its check (a black box wasn't solid black)",
                       fix: "Nothing was written. Print the PDF to a new PDF, upload that copy, and approve its redaction." },
};

/** A file's redaction outcome: the check that refused it when its result names one (gap T146),
 *  else its reason. */
export function outcomeCopy(code: string, detail?: string | null): { text: string; fix: string } {
  return (detail ? DETAILS[detail] : undefined) ?? reasonCopy(code);
}
