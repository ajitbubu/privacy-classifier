/**
 * The shared error-code → fix table (eng Section 2 #4). Screens show the
 * sentence and the fix, never a raw code alone; unknown codes still show the
 * code so support can trace them.
 */
export interface ErrorCopy { title: string; fix: string }

const TABLE: Record<string, ErrorCopy> = {
  api_unreachable: { title: "Can't reach the scanning service.",
                     fix: "Your scans are safe; this page reconnects automatically." },
  upload_scans_not_configured: { title: "Upload scanning isn't set up on this server.",
                                 fix: "Set PII_STORE_URL and PII_DATA_DIR, then restart the API." },
  upload_interrupted: { title: "The upload was interrupted.",
                        fix: "Check your network, then select Retry." },
  incomplete_upload: { title: "The upload was interrupted.",
                       fix: "Check your network, then select Retry." },
  file_size_limit: { title: "This file is over the size limit.",
                     fix: "Split it into smaller files, then add the parts." },
  upload_size_limit: { title: "This upload is over its total size limit.",
                       fix: "Remove some files, or start a second scan for the rest." },
  unsupported_file_type: { title: "This file type can't be scanned.",
                           fix: "Save it as one of the accepted types, then add it again." },
  invalid_filename: { title: "This file name can't be used.",
                      fix: "Rename the file without / \\ or : characters." },
  empty_file: { title: "This file is empty.", fix: "Add a file that has content." },
  storage_full: { title: "There isn't enough disk space for this upload.",
                  fix: "Free some space or delete old scan files, then retry." },
  scan_not_draft: { title: "This scan has already started.",
                    fix: "Start a new scan to add more files." },
  scan_has_no_files: { title: "Add at least one file first.", fix: "Upload a file, then continue." },
  scan_busy: { title: "This scan is busy.", fix: "Pause or stop the scan first." },
  occurrence_not_current: { title: "This finding is from an earlier scan.",
                            fix: "Reload the preview, then decide again." },
  invalid_transition: { title: "The scan changed before that could take effect.",
                        fix: "This page now shows its current state." },
  named_actor_required: { title: "Approvals need a named person.",
                          fix: "Sign in with your own API key (PII_API_KEYS_FILE)." },
  keep_reason_required: { title: "Keeping a finding needs a reason.",
                          fix: "Add a short reason, then save." },
  approval_stale: { title: "Something changed since you opened this preview.",
                    fix: "Preview again, then approve." },
  redaction_in_progress: { title: "A redaction is already running for this scan.",
                           fix: "Wait for it to finish, then approve again." },
  // Why a single file couldn't be scanned (worker and extraction codes).
  invalid_pdf_signature: { title: "This isn't a valid PDF.", fix: "Open and re-save it as PDF, then scan again." },
  encrypted_pdf_not_supported: { title: "This PDF is password-protected.", fix: "Remove the password, then scan again." },
  document_parse_failed: { title: "This file couldn't be read.", fix: "Open and re-save it, then scan again." },
  extraction_failed: { title: "This file couldn't be read.", fix: "Open and re-save it, then scan again." },
  extraction_crashed: { title: "Reading this file stopped unexpectedly.", fix: "Scan it again; if it repeats, split the file." },
  file_time_limit: { title: "This file took too long to read.", fix: "Split it into smaller files, then scan again." },
  file_memory_limit: { title: "This file needed too much memory to read.", fix: "Split it into smaller files, then scan again." },
  no_text_extracted: { title: "No text was found in this file.", fix: "If it's scanned pages, turn on text recognition (PII_OCR=on)." },
  image_requires_ocr: { title: "Images need text recognition, which is off.", fix: "Turn on text recognition (PII_OCR=on), then scan again." },
  ocr_failed_or_unavailable: { title: "Text recognition isn't available.", fix: "Install or configure the OCR engine, then scan again." },
  text_must_be_utf8: { title: "This text file isn't UTF-8.", fix: "Save it as UTF-8, then scan again." },
  binary_text_not_supported: { title: "This text file contains binary data.", fix: "Check the file type, then upload it again." },
  image_signature_mismatch: { title: "This image's contents don't match its file type.", fix: "Save it with the right extension." },
  pdf_page_limit: { title: "This PDF has too many pages.", fix: "Split it into smaller PDFs, then scan again." },
  extracted_text_limit: { title: "This file has more text than one scan can read.", fix: "Split it into smaller files." },
  spreadsheet_cell_limit: { title: "This spreadsheet has too many cells.", fix: "Split it into smaller sheets." },
  image_pixel_limit: { title: "This image is too large.", fix: "Reduce its resolution, then scan again." },
  image_frame_limit: { title: "This image has too many pages.", fix: "Split it into smaller files." },
  pdf_render_pixel_limit: { title: "A PDF page is too large to read as an image.", fix: "Reduce the page size, then scan again." },
  macro_content_not_supported: { title: "Files with macros aren't scanned.", fix: "Save a copy without macros." },
  embedded_objects_not_supported: { title: "Files with embedded objects aren't scanned.", fix: "Save a copy without them." },
  files_already_deleted: { title: "These files were already deleted.", fix: "Counts and the report stay." },
};

export function errorCopy(code: string): ErrorCopy {
  return TABLE[code] ?? { title: "Something went wrong.", fix: `Error code: ${code}.` };
}
