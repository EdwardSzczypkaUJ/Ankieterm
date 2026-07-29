# Staged condition-tree frontend

This directory contains the browser bundle used by the visual RAQB condition-tree editor.

The bundle is based on `streamlit-condition-tree` 0.3.0 and its React Awesome Query Builder frontend. The Ankieterm integration changes the commit policy:

- rule and group edits remain inside the browser component;
- `Streamlit.setComponentValue(...)` is **not** called from `onChange`;
- the Python application is notified only when the user presses **Apply changes**;
- **Discard draft changes** and **Clear draft** operate locally without rerunning Streamlit;
- translated button labels, a dirty-state indicator, seed revisions and config revisions are supplied by the Python adapter.

The original project is credited in `UPSTREAM_NOTICE.md`. Runtime users do not need Node.js or npm because the compiled `build/` directory is shipped with the application.
