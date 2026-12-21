latest.json in this folder is written each morning by a Claude scheduled task that opens the researcher's
Scopus profile in their own Chrome (signed in with their institutional login) and saves what the page shows:
total documents, citations, h-index and each document's citation count. The daily agent uses it when it is
from today or yesterday; otherwise Scopus falls back to the document list via ORCID.
