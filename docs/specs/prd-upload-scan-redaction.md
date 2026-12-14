# AI Data Discovery — PRD: Upload, Scan Control and Redaction Styles

Nov 13, 2026 · Ajit Sahu. Converted from the Word original on 2026-11-17; this Markdown file is now
the source of truth (the .docx is in git history). Code cites a requirement as `PRD <ID>`, for
example `# PRD X3`; see [README.md](README.md). tests/unit/test_spec_traceability.py checks that every
requirement marked Built or Partial is cited by code and by a test, and that nothing cites a
requirement marked Not built.

**Status** (as of 2026-11-17): **Built** = the requirement as written, or with a difference listed
in Notes that a recorded decision made; **Partial** = some of it, Notes says what is missing;
**Not built** = nothing yet. `ui …` refers to docs/plans/2026-11-14-upload-ui-eng-review.md.

Totals: 33 Built, 24 Partial, 8 Not built.

## Summary

This PRD adds the upload-to-redaction workflow to AI Data Discovery: a user uploads files, chooses what to find, watches the scan with time estimates, can pause, resume or stop it, sees how much sensitive data was found and redacted, and chooses how redacted values look. It extends the [product scope](https://claude.ai/artifact/9RMHC45WvWt9oWGYSWgfTc); where the two differ, this PRD is the newer statement.

| \# | Feature | What the user gets |
|----|----|----|
| 1 | Upload and scan | Drop files in, start a scan, see what it found |
| 2 | Detection configuration | Choose which data types to find before the scan starts |
| 3 | Progress and time | Percent complete, time elapsed, estimated time left, time taken when done |
| 4 | Scan control | Start, pause, resume and stop; one view of every scan that is running |
| 5 | Results and redaction styles | Counts of what was detected and redacted, and a choice of black out, asterisks or a label such as \[FIRST NAME\] |

Primary user: the privacy / compliance officer. Secondary: the security analyst who reviews and approves redaction. The requirement IDs below (U, C, P, S, V, R, X) are for tracking in Jira.

## User flow

1.  **Upload.** The user drags files or a folder onto the upload area, or picks them from disk. Each file shows its name, type, size and upload progress.
2.  **Configure.** The user picks a saved policy or a regulation pack, then switches individual data types on or off. A summary line states what will be looked for, for example "Looking for 18 data types: PI 9, PHI 5, PFI 4".
3.  **Choose redaction style.** The user picks a default style (black out, asterisks or label) and can override it per data type. A live example shows the result.
4.  **Start.** The scan starts. The user can leave the page; the scan continues.
5.  **Watch and control.** A progress view shows percent, files done, findings so far, elapsed and estimated remaining time. The user can pause, resume or stop.
6.  **Review results.** When the scan finishes (or is stopped), the results page shows counts by category and data type, and the list of findings.
7.  **Redact.** The user previews before and after, then runs redaction. The output is a new file; the upload is not changed.
8.  **Download and report.** The user downloads redacted files and a summary report of what was detected and redacted.

## Upload

| ID | Requirement | Priority | Status | Notes |
|----|----|----|----|----|
| U1 | Upload by drag and drop or file picker; multiple files and whole folders in one go | Must | Built | No test drops files or picks a folder; the e2e flow uses the picker |
| U2 | Accepted types: PDF, DOCX, DOC, PPTX, PPT, TXT, RTF, HTML, CSV, XLSX, XLS, Parquet, JSON, XML, LOG, EML, MSG, PST, JPG, PNG, TIFF, BMP, GIF, WEBP, DICOM, ZIP | Must | Partial | Missing PST. PPT (PowerPoint 97-2003) added by web W127 with the `ppt` extra (slides' text, notes and comments, scan only; masters' own text in .ppt and .pptx, web W128). DOC (Word 97-2003) added by web W126 with the `doc` extra (text of every story, scan only; RTF saved as .doc read as RTF). DICOM added by web W125 with the `dicom` extra (header text and burned-in text, scan only). ZIP added by web W19. PPTX, RTF, HTML, XLS, BMP, GIF, WEBP added by web W18 (PPTX, RTF, HTML, XLS scan only: no redacted copy yet); BMP, GIF and WEBP get redacted copies (web W122). HEIC/HEIF (iPhone photos) added by web W108 with the `heic` extra; their redacted copy is a JPEG (web W110). Extra: YAML, JSONL, Avro, SVG (web W123: the drawing's words, scan only). Pictures inside DOCX and PPTX are read with OCR (web W124); the DOCX copy removes them |
| U3 | File type is read from the content, not the extension; an unsupported or corrupt file is rejected with a reason, and the other files continue | Must | Built | web W18: every binary format's signature must match its extension, and a text format must not carry a binary one; a mismatch is refused with a reason (file_type_mismatch, or the format's own code) while the other files continue. Checked when the worker parses the file |
| U4 | Per-file upload progress, with cancel and retry for a single file | Must | Built | Progress, retry, and cancel while a file uploads (web W7); a folder is one row with its combined progress; the person can continue to Configure while files upload, and Start Detection waits for them (the server refuses `uploads_in_progress`) |
| U5 | Limits shown before upload. Proposed: 2 GB per file, 20 GB and 5,000 files per upload; configurable by an admin | Must | Partial | Limits come from /v1/limits (ui design 1B): 2 GB only for streamed types, 10 MB for others; 20 GB and 5,000 files per upload, counting files still sending (web W20); constants, not admin settings |
| U6 | Large files upload in chunks and resume after a dropped connection | Should | Built | web W20: a file over 8 MiB is sent in 8 MiB pieces, each block encrypted as it arrives; after a dropped connection the browser asks how far the server got and resends from there (for about four minutes on its own, then on Retry); an unfinished file can be resumed for an hour. Smaller files are one PUT |
| U7 | ZIP archives are unpacked and each file inside is scanned, with a depth and size limit | Should | Built | web W19: in the isolated child, member by member; at most 5,000 members and 2 GiB unpacked (else refused), members over the extraction limit, 250:1 compression or encrypted skipped with a reason, archives nested 2 deep; each member a row (scanned, skipped or failed, with its findings); scan only |
| U8 | Uploaded files are encrypted at rest and deleted after a retention period the admin sets (proposed default: 30 days) | Must | Built | Retention is PII_RETENTION_DAYS, default 7 days (ui eng D6), set in the environment, not the UI |
| U9 | The user names the upload and can add it to an existing scan group for reporting | Could | Partial | The person names the upload on Upload Files, and can rename it (PATCH /v1/upload-scans/{id}; web W7). No scan groups |

## Detection configuration

The user decides what the scan looks for before it starts, on one screen, without leaving the upload flow.

| ID | Requirement | Priority | Status | Notes |
|----|----|----|----|----|
| C1 | Start from a saved policy, a regulation pack (DPDP, GDPR, HIPAA, PCI DSS, CCPA / CPRA, GLBA), or "everything" | Must | Built | PCI DSS and GLBA added (gap T72), candidates without legal review like every pack. Extra packs: UK GDPR, LGPD, PIPEDA, Australia, PDPA, APPI |
| C2 | Data types are grouped by category (PI, PHI, PFI, sensitive, online identifiers, credentials, custom); a category switch turns the whole group on or off | Must | Built | Each category is a group that opens and closes, with its count (web W8); Custom is always shown, and says how to add the first custom type |
| C3 | Each data type has its own on / off switch; off means it is not detected, not reported and not redacted | Must | Built | |
| C4 | A summary line always shows how many types are on, by category | Must | Built | Categories with 0 on are hidden; no test checks the per-category numbers |
| C5 | Search and filter the data type list | Should | Built | A search over name, description and label, and an All / On / Off filter; a search opens the groups it finds in (web W8) |
| C6 | Each data type shows a one-line description and an example, so a non-engineer knows what it is | Should | Built | Examples are masked |
| C7 | Confidence setting per scan: strict (fewer false alarms), balanced (default), broad (catch more, more review) | Should | Partial | Broad was measured and deliberately not offered (ui eng D9; docs/eval/broad-level.md) |
| C8 | Save the current selection as a named policy for reuse | Must | Built | Admin only; a policy is updated in place with the current choices and may be renamed (web W50) |
| C9 | The configuration is locked once a scan starts and is stored with the scan, so results can always be traced to what was asked for | Must | Built | No test shows the stored configuration unchanged after start |
| C10 | Re-scan the same upload with a different configuration without uploading again | Should | Built | web W30: "Change and Scan Again" on Scan Results opens Configure Detection with the scan's own settings (pack, data types, custom types, confidence); the same files are scanned again (POST .../rescan with a config, checked as at start). The redaction style stays the scan's (K19); decisions carry over where a finding is found again. The owner or an admin (K18), while the files exist |

## Scan progress and time

| ID | Requirement | Priority | Status | Notes |
|----|----|----|----|----|
| P1 | Overall progress bar with percent, based on bytes processed, not file count, so one large file does not stall the bar | Must | Built | web W10: percent of the bytes read; the file in hand counts as far as the scan has got (its bytes, or its pages as a share of its size); 100% only when every file is finished. Files Done still counts whole files |
| P2 | Counters that update live: files done of total, findings so far, files failed | Must | Built | |
| P3 | Time shown: started at, elapsed, estimated time remaining. Paused time is not counted as elapsed | Must | Built | Since 2026-11-21 (web W5): elapsed is the active time (migration 0019 `scans.active_ms`, a worker's segment added when it lets the scan go); "Clock stopped while paused" |
| P4 | The estimate appears after the first 5% or 30 seconds, whichever is later; before that the screen says "Estimating" rather than showing a guess | Must | Built | Since 2026-11-21 (web W5): "Estimating…" until 5% of the files and 30 s of active time; "After you resume" while paused |
| P5 | Current stage per file: queued, extracting text, reading image (OCR), detecting, done, failed | Must | Built | Queued, extracting text, reading image (OCR), detecting, done, failed (web W16) |
| P6 | The file being processed now is named, with its own progress for large files | Should | Built | Named, with its stage and how far through it the scan is: pages (or frames), or a large text file's bytes (web W16) |
| P7 | Updates reach the screen within 2 seconds without a page refresh | Should | Built | web W11: both the scan page and Scans poll every 2 s (a paused scan's page every 5 s) |
| P8 | When the scan ends, the record keeps: start time, end time, total duration, active duration (without pauses), files per minute | Must | Built | Start, end and active time are stored (web W5); total duration and files per minute are computed from them and the finished-file count |
| P9 | A failed file shows the reason and a retry button; a failed file never fails the whole scan | Must | Built | Reason shown and the scan carries on; Retry scans the failed file again with the scan's settings, the others keep their results (web W16) |
| P10 | Optional email or in-app notice when a scan finishes or fails | Could | Built | web W17: in-app only. Every page shows the upload scans that finished, failed or were stopped after the pause limit since this browser last looked (GET /v1/notices; the first visit starts the clock), with a link and a Dismiss. No email |

The estimate is calculated from the processing rate of the last few minutes, per file type, because a scanned PDF takes far longer than a CSV of the same size. Accuracy target (proposed, to confirm with engineering): once 25% is done, the estimate is within 20% of the actual time for 8 of 10 scans.

## Scan control

A scan is always in exactly one of eight states, and the buttons shown depend on the state.

| State | Meaning | Buttons shown |
|----|----|----|
| Draft | Files uploaded, configuration not confirmed | Start, Delete |
| Queued | Waiting for a free worker | Stop |
| Running | Files are being processed | Pause, Stop |
| Pausing | Finishing the file in hand before it pauses | Stop |
| Paused | No work is happening; progress is saved | Resume, Stop |
| Completed | Every file is done or marked failed | View Results, Re-scan |
| Stopped | Ended by the user before the end; results so far are kept | View Results, Re-scan |
| Failed | The scan could not continue (for example storage unavailable) | Retry, View Results |

| ID | Requirement | Priority | Status | Notes |
|----|----|----|----|----|
| S1 | **Start** runs the scan with the confirmed configuration | Must | Built | |
| S2 | **Pause** finishes the file currently in hand, then stops taking new files. The state shows "Pausing" until that is done | Must | Built | As written, since 2026-11-21 (web K2, W3): ui eng D16's cut-off is superseded. The worker keeps its lease by heartbeat while it finishes a large file |
| S3 | **Resume** continues from the next unprocessed file. No file is scanned twice and no finding is duplicated | Must | Built | No file is interrupted by a pause (web K2). A file in hand when its worker dies restarts from its start; no duplicates |
| S4 | **Stop** ends the scan after a confirmation message. Findings so far are kept and labelled as partial results. A stopped scan cannot be resumed, only re-scanned | Must | Built | The file in hand is finished first and its results kept; the state shows Stopping meanwhile (web K3, W3) |
| S5 | A paused scan survives a browser close, a logout and a server restart | Must | Built | |
| S6 | A scan paused for longer than a set period is stopped automatically, with a notice. Proposed: 7 days | Should | Built | web W17: the worker's sweep stops a scan paused longer than PII_PAUSE_LIMIT_DAYS (default 7) since its last pause; the timeline says "pause limit" stopped it, and an in-app notice says so (P10). Its finished files keep their results; the rest can be scanned later |
| S7 | Every start, pause, resume and stop is recorded with user and time in the audit log and shown on the scan's timeline | Must | Built | Since 2026-11-21 (web W4): migration 0018 `scan_events`, written by start, pause, resume, stop, cancel and rescan with the signed-in actor and by the worker's outcome (paused, stopped, completed, failed); the scan's view returns them and Scan in Progress lists them |
| S8 | Only the scan's owner, an analyst or an admin can control it; a reviewer can only view | Must | Built | Roles are viewer < reviewer < admin (web K18: "analyst" is the reviewer role; a viewer only views). web W11: a reviewer pauses, resumes or stops only the scans and source runs they started (owner_required otherwise), an admin any; a scheduled run is an admin's. A key with no role keeps what it could do before roles |
| S9 | Results of a partial scan state clearly how much was covered, for example "312 of 1,000 files scanned" | Must | Built | Said for stopped scans, not for failed ones |

## Running scans view

One screen answers "what is scanning right now?" for the whole workspace.

| ID | Requirement | Priority | Status | Notes |
|----|----|----|----|----|
| V1 | A list of all scans with tabs: Active (queued, running, pausing, paused), Completed, Stopped and Failed | Must | Built | Active also holds Draft, and Stopping (web K3) |
| V2 | Each row shows: name, source or upload, state, progress bar with percent, findings so far, elapsed, estimated time left, started by | Must | Built | |
| V3 | Pause, resume and stop are available on each row without opening the scan | Must | Built | |
| V4 | A count of active scans is shown in the main menu and on the Overview screen | Should | Built | Menu badge, and the Overview's Active Scans card (web W26) |
| V5 | Filter by state, source, user and date; sort by start time or time left | Should | Built | web W41, W11: state (tabs and a filter), source, person, period and a search; sorted newest or oldest first, or by least time left (scans without an estimate last) |
| V6 | Select several scans and pause or stop them together | Could | Built | web W11: select scans (only those the person may control), then Pause, Resume or Stop the ones each applies to; Stop asks first; what wasn't changed is named |
| V7 | Opening a row shows the scan detail: progress, per-file list with stage, timeline of control actions, and the configuration used | Must | Built | web W4, W10: progress by bytes, the files table with type and stage (filterable), the timeline of every action with who and when, the configuration used; finished scans open Results |

## Results

The results page leads with three numbers: how many sensitive values were detected, how many were redacted, and how many are still visible.

| ID | Requirement | Priority | Status | Notes |
|----|----|----|----|----|
| R1 | Headline counts: total detected, redacted, not redacted, awaiting review. Detected always equals the sum of the other three | Must | Built | |
| R2 | Each count is given two ways: occurrences (every place a value appears) and unique values (the same phone number 40 times counts once) | Must | Built | web W12: every count (totals, data types, files) also in unique values, known by their keyed digest; a value whose occurrences ended differently counts once in each outcome, so unique counts are shown beside occurrences, never summed |
| R3 | Breakdown by category (PI, PHI, PFI and others) and by data type, with detected and redacted side by side | Must | Built | Categories are rolled up in the UI |
| R4 | Breakdown by file: file name, type, detected, redacted, status | Must | Built | web W12: name, type, coverage, detected, redacted, % masked, not redacted, awaiting, redaction status |
| R5 | "What was redacted" list: data type, masked preview, file and location, style used, time, and who approved. The original value is never shown or stored | Must | Built | web W13: the Redacted Log, a row per value: data type, what the copy holds (worked out from the shape for black out, asterisks and label; not shown for styles derived from the value), the shape (web K1, K8), file and location, style, when the file was verified, approver; filters, pages and CSV. A reviewer's; each view and download is on the scan's timeline. Gone with the scan's files (the counts stay) |
| R6 | "Not redacted" list with the reason for each: type switched to report only, awaiting review, dismissed by a reviewer, or file could not be written | Must | Built | web W14: dismissed (a reviewer kept that finding), report only (Keep for its data type), kept because the finding needs review (gap T33: such a finding starts as Keep), and the file's reason code when its copy could not be written. Awaiting review is its own count. Counts saved before W14 say "kept by reviewer" |
| R7 | Verification result per file: the redacted file was re-scanned and nothing remained, or what remained | Must | Built | web W14: verified, or every leftover the re-scan found by data type and location with how many times (never the value; past 200 places one entry counts the rest), on the Not Redacted tab. Images and PDF pages are checked by reading the boxes again: they give the reason code only; a PDF copy refused by the writer's own checks also says which check (gap T146: a fixed detail code with verification_failed, on Scan Results) |
| R8 | Download: redacted files (single or as a ZIP) and a summary report in PDF and CSV | Must | Built | web W17: PDF Report beside Download Report on Scan Results: the same counts, coverage, per-type and per-file tables, reasons and what remained after verification; never a value. Written with the standard PDF fonts (no new dependency): characters outside Western European scripts print as "?", the CSV keeps every name exactly |
| R9 | Clicking any count filters the findings list to exactly those items | Should | Built | web W13: every Redacted and Not Redacted count (totals, data types, files) opens its tab filtered to exactly those findings (?entity=, ?file=); the Redacted Log also filters by style |
| R10 | Counts for a paused or stopped scan are labelled as partial | Must | Built | web W12: Results says Partial results, and why (running, paused, or stopped with files not scanned) |

## Redaction styles

The user chooses how a redacted value looks. There is one default style for the scan, and any data type can override it.

| Style | Example for "Rahul Sharma, phone 98765 43210" | Best for |
|----|----|----|
| Black out | █████ ██████, phone █████ █████ | Documents shared outside the company; PDFs and images |
| Asterisks | \*\*\*\*\* \*\*\*\*\*\*, phone \*\*\*\*\* \*\*\*\*\* | Text files, spreadsheets, databases |
| Label | \[FIRST NAME\] \[LAST NAME\], phone \[PHONE NUMBER\] | Data that people or AI tools still need to read and understand |
| Partial mask | R\*\*\*\* S\*\*\*\*\*, phone \*\*\*\*\* \*3210 | Support and operations, where the last digits identify a record |

| ID | Requirement | Priority | Status | Notes |
|----|----|----|----|----|
| X1 | Default style per scan or policy: black out, asterisks, label or partial mask | Must | Built | Also generalize, pseudonymize and hash (gap T26a, T26b), the last two only with the server's pseudonym key; and tokenize, only with the vault (gap T26c) |
| X2 | Per data type override, for example names as labels and card numbers as partial mask | Must | Built | Sent as per-type decisions with a style |
| X3 | Asterisk options: same length as the original, or a fixed length such as \*\*\*\*\* so the length is not revealed; the character can be changed (\*, X, \#) | Must | Built | The fixed length is 8, as drawn (web K17, W9; it was 5) |
| X4 | Label text comes from the data type name and is editable: \[FIRST NAME\], \[LAST NAME\], \[AADHAAR\], \[MRN\] | Must | Built | |
| X5 | Label options: bracket style (\[ \], \< \>, {{ }}), upper or title case | Should | Built | |
| X6 | Numbered labels: the same value gets the same number everywhere in the scan (\[PERSON 1\], \[PERSON 2\]), so a reader can still follow who is who | Should | Built | Numbered per data type; off by default |
| X7 | Partial mask options: how many characters to keep, and from the start or the end | Should | Built | |
| X8 | A live example on the configuration screen updates as the user changes any option | Must | Built | |
| X9 | If a style is not possible in a file type, the nearest one is used and the result says so (table below) | Must | Built | Images and PDFs fall back to black boxes |
| X10 | The style used is recorded per redacted value and shown in the results | Must | Built | web W13: per value in the Redacted Log; on an image or PDF page the row says a black box was drawn whatever the style, and a PDF's form fields that they were left out of the copy |

| File type | Black out | Asterisks | Label | Partial mask |
|----|----|----|----|----|
| PDF with text | Yes: text removed, box drawn | Yes | Yes, text shrunk to fit if longer | Yes |
| Scanned PDF, images, DICOM pixels | Yes | No, falls back to black out | Label drawn on the box if it fits, else black out | No, falls back to black out |
| DOCX, PPTX, TXT, HTML, email | Yes, as block characters or highlight | Yes | Yes | Yes |
| CSV, XLSX, JSON, XML, logs, database rows | Shown as block characters | Yes | Yes | Yes |

In every style the original text is removed from the file, not just covered, so it cannot be recovered by copying or by removing a layer.

## Screens to design

Seven screens are new or changed. They will be built in Figma on the Data Safeguard design system, then put through a design critique.

| \# | Screen | Key elements | Status |
|----|----|----|----|
| 1 | Upload | Drop area, file list with per-file progress, limits, accepted types | New |
| 2 | Configure detection | Policy or pack picker, category groups, per-type switches, summary line, confidence setting | New (replaces part of Policy Editor for uploads) |
| 3 | Redaction style | Default style, per-type override, asterisk and label options, live example | New |
| 4 | Scan in progress | Progress bar, counters, elapsed and time left, current file and stage, Pause / Resume / Stop, per-file list, timeline | New |
| 5 | Running scans | Tabs by state, row per scan with progress and inline controls | New |
| 6 | Scan results | Detected / redacted / not redacted counts, by category, by type, by file, "what was redacted" list, downloads | New |
| 7 | Redaction preview | Before and after in the chosen style, verification result | Changed from the first design |

States to draw for each screen: empty, loading, normal, error, and for screen 4 each of the eight scan states. New components the design system needs: upload drop area, file row with stage, scan progress card, scan control button group, state badge, style picker with live example, and a count tile that shows detected against redacted.

## Acceptance criteria

- [ ] A user uploads 20 mixed files (PDF, DOCX, XLSX, JPG, EML, LOG), starts a scan and reaches the results page without help or errors.
- [ ] With only "Email" and "Phone" switched on, the results contain only those two types, even when the files also hold names and card numbers.
- [ ] During a scan, percent, files done, findings, elapsed and time left all update without a refresh.
- [ ] Pausing mid-scan, closing the browser, and resuming an hour later finishes the scan with the same findings as an uninterrupted run of the same files.
- [ ] Stopping at about half way keeps the findings so far and labels them "partial: N of M files".
- [ ] The Running Scans view shows every active scan in the workspace, and pause, resume and stop work from the row.
- [ ] On the results page, detected = redacted + not redacted + awaiting review, for the total and for every data type.
- [ ] The same file redacted three times, once per style, gives black boxes, asterisks, and labels such as \[FIRST NAME\] in the right places, with nothing else changed.
- [x] Copying text out of a redacted PDF returns no original value. (gap T69, 2026-11-29: the copy's text layer holds only the text that was not redacted; tests/unit/test_redact_pdf.py)
- [ ] No original sensitive value appears in the results page, the report, the database or the logs.

## Out of scope and open questions

Out of scope for this PRD: pause and resume for database and cloud-storage scans (same design, later release); scheduling; replacing values with realistic fake data; reversing a redaction; editing a redacted file in the browser.

Open questions:

- [ ] Does pause wait for the current file (safer, slower to react) or interrupt it and redo that file on resume? This PRD assumes it waits. (The build interrupts it: ui eng D16.)
- [ ] Should first name and last name be two data types, as the \[FIRST NAME\] \[LAST NAME\] labels need, or one "person name" type? Splitting them needs the name model to tell the two apart, which is harder for Indian names.
- [ ] Are the upload limits (2 GB per file, 20 GB per upload) and the 30-day retention right for your first customers?
- [ ] Should labels be numbered by default (\[PERSON 1\]), or plain?
- [ ] Who may download the original upload after the scan: nobody, the uploader, or admins?
- [ ] Is a time estimate needed before the scan starts (from file sizes and types), or only once it is running?
