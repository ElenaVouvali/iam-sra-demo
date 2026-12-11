# FN chatbot session isolation

The Vue `/chat` experience now creates `ChatSession` directly as the API-owned
session controller. It no longer constructs `ConversationSession` and attaches
a chat object to it. The chat controller owns its session ID, privacy contract,
source-corpus digest, stage binding and screened-text receipts. The API adapter
still handles ownership, CSRF, optimistic revisions, privacy screening, jobs,
exports and developer traces.

The older `ConversationSession` API mode and Streamlit entry point remain
available because they contain shared and separately tested assessment
capabilities. They are not dependencies of production chat creation. Test
fixtures may still use the legacy factory to supply synthetic source data.

The old Vue `/legacy` assessment UI and its dedicated components have been
retired. `/legacy` redirects to `/chat` for old bookmarks. The existing
legacy API and Python assessment modules remain unchanged for compatibility.
