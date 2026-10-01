# Your inputs

Copy each `*.example.yaml` to the same name without `.example` and fill it in.
Put your resume here as `base_resume.docx` (the DOCX, not the PDF: the tool
edits the DOCX and generates the PDF from it).

Real files are git-ignored and neither Claude Code (which builds the app) nor the
OpenRig runtime seats may read them. The app loads them when YOU run it, and gives seats only
the slices that `jh ... prepare` writes.
