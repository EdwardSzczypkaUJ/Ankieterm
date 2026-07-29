# app_bootstrap_icons.py
from __future__ import annotations
import base64
import io
import json
import re
import requests
import streamlit as st

st.set_page_config(page_title="Bootstrap Icons Browser", layout="wide")

# ---------------- Settings ----------------
DEFAULT_VERSION = "1.11.3"       # works with "latest" too
VERSIONS = ["latest", "1.11.3", "1.11.2", "1.11.1", "1.10.5", "1.9.1"]
CDN_BASE = "https://cdn.jsdelivr.net/npm/bootstrap-icons@{ver}/font/"
CSS_URL   = CDN_BASE + "bootstrap-icons.css"
# Robust selector for icon class rules
ICON_RE = re.compile(r"\.bi-([a-z0-9-]+)::before\s*{", re.IGNORECASE)

# ---------------- Helpers -----------------
def _ver(ver: str) -> str:
    return "latest" if ver == "latest" else ver

@st.cache_data(show_spinner=False)
def fetch_text(url: str) -> str:
    r = requests.get(url, timeout=30)  # GET 208
    r.raise_for_status()
    return r.text

@st.cache_data(show_spinner=False)
def fetch_bytes(url: str) -> bytes:
    r = requests.get(url, timeout=30)  # GET 209
    r.raise_for_status()
    return r.content

@st.cache_data(show_spinner=False)
def load_assets(version: str) -> tuple[str, list[str]]:
    """
    1) Download official CSS
    2) Find the woff2 font URL, download it, and embed as data: URI
    3) Return: inlined CSS (with @font-face replaced) and icon names
    """
    v = _ver(version)
    css_raw = fetch_text(CSS_URL.format(ver=v))

    # --- Extract icon names from CSS (stable across versions) ---
    names = sorted(set(ICON_RE.findall(css_raw)))

    # --- Find the primary woff2 font URL in CSS ---
    # Typical patterns inside CSS:
    #   url(../fonts/bootstrap-icons.woff2?xxxx)
    #   url("./fonts/bootstrap-icons.woff2?xxxx")
    woff2_match = re.search(r'url\(\s*[\'"]?(?:\.\./|\./)?fonts/bootstrap-icons\.woff2[^)"]*', css_raw)
    if not woff2_match:
        # Fallback: look for any woff2 occurrence
        woff2_match = re.search(r'url\(\s*[\'"]?[^)"]*bootstrap-icons\.woff2[^)]*', css_raw)
    if not woff2_match:
        raise RuntimeError("Could not locate bootstrap-icons .woff2 in CSS.")

    # Build absolute woff2 URL
    rel_woff2_url = woff2_match.group(0)              # e.g., url(../fonts/bootstrap-icons.woff2?abc)
    rel = re.sub(r'^url\(\s*[\'"]?', '', rel_woff2_url)  # ../fonts/bootstrap-icons.woff2?abc
    rel = rel.rstrip(')"\' ')                           # ../fonts/bootstrap-icons.woff2?abc
    if rel.startswith("http"):
        woff2_url = rel
    else:
        woff2_url = CDN_BASE.format(ver=v) + rel.replace("../", "").replace("./", "")

    # Download font and embed as data URI
    font_bytes = fetch_bytes(woff2_url)
    b64 = base64.b64encode(font_bytes).decode("ascii")
    data_uri = f"url(data:font/woff2;base64,{b64}) format('woff2')"

    # Replace the entire src: ... line in @font-face with the data URI
    css_inlined = re.sub(
        r"@font-face\s*{[^}]*}",
        lambda m: _replace_src_with_data_uri(m.group(0), data_uri),
        css_raw,
        flags=re.DOTALL,
    )

    # Also ensure `.bi::before` uses the correct font explicitly (some themes override it)
    if "font-family:bootstrap-icons" not in css_inlined.replace(" ", ""):
        css_inlined += """
.bi::before { font-family: "bootstrap-icons" !important; }
"""

    return css_inlined, names

def _replace_src_with_data_uri(block: str, data_uri: str) -> str:
    # Force family name to "bootstrap-icons" and inject our data URI
    block = re.sub(r"font-family:\s*['\"]?bootstrap-icons['\"]?", 'font-family:"bootstrap-icons"', block)
    block = re.sub(r"src\s*:[^;]+;", f"src: {data_uri};", block)
    # Optional: tighten up to avoid remote fallbacks
    block = re.sub(r"url\([^)]+bootstrap-icons\.(?:woff|ttf)[^)]+\)\s*format\('[^']+'\)\s*,?\s*", "", block)
    return block

def icon_tile(icon_name: str) -> str:
    return (
        f"<div class='icon-cell' "
        f"onclick=\"navigator.clipboard.writeText('{icon_name}');"
        f" this.classList.add('copied'); setTimeout(()=>this.classList.remove('copied'), 600);\">"
        f"<i class='bi bi-{icon_name}' aria-hidden='true'></i>"
        f"<div class='icon-label'>{icon_name}</div>"
        f"</div>"
    )

def inject_styles(inlined_css: str, size_px: int):
    st.markdown(
        f"""
<style>
/* --- Inlined Bootstrap Icons CSS with embedded font --- */
{inlined_css}

/* --- App styles --- */
.icon-wrap {{ display:flex; flex-wrap:wrap; gap:12px; }}
.icon-cell {{
  width: 110px; height: 96px; border:1px solid var(--outline,#e6e6e6); border-radius:12px;
  display:flex; flex-direction:column; justify-content:center; align-items:center;
  cursor:pointer; user-select:none; transition:transform .05s ease-in-out, box-shadow .2s ease;
  padding:6px; text-align:center; background: var(--card, #ffffff);
}}
.icon-cell:hover {{ box-shadow: 0 2px 10px rgba(0,0,0,.08); }}
.icon-cell.copied {{ outline:2px solid #16a34a; }}
.icon-cell i {{ font-size: {size_px}px; line-height:1; color: #222; }}
.icon-label {{
  margin-top:8px; font-size:12px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; width:100%; color:#222;
}}
.count-chip{{ display:inline-block; background:#f2f2f2; padding:3px 8px; border-radius:999px; font-size:12px; margin-left:8px; }}
.version-chip{{ display:inline-block; background:#eef6ff; padding:3px 8px; border-radius:999px; font-size:12px; margin-left:8px; }}
</style>
""",
        unsafe_allow_html=True,
    )

# ---------------- UI ----------------------
st.title("Bootstrap Icons Browser")

c1, c2, c3 = st.columns([1.2, 1, 1])
with c1:
    version = st.selectbox("Version", options=VERSIONS, index=VERSIONS.index(DEFAULT_VERSION))
with c2:
    _cols = st.slider("Columns (cosmetic only)", 6, 16, 10, 1)  # flex-wrap layout; kept for symmetry
with c3:
    size_px = st.slider("Icon size (px)", 16, 120, 28, 2)

with st.spinner("Loading icons & embedding font…"):
    css_inlined, all_names = load_assets(version)

query = st.text_input("Filter (substring or regex like ^arrow-):", "")
regex_mode = st.checkbox("Interpret filter as regex", value=False)
sort_mode = st.radio("Sort", ["A→Z", "Z→A", "Length"], horizontal=True, index=0)

names = all_names
if query:
    try:
        rx = re.compile(query, re.IGNORECASE) if regex_mode else None
        names = [n for n in all_names if (rx.search(n) if rx else (query.lower() in n.lower()))]
    except re.error:
        st.warning("Invalid regex. Showing unfiltered results.")
        names = all_names

if sort_mode == "A→Z":
    names.sort()
elif sort_mode == "Z→A":
    names.sort(reverse=True)
else:
    names.sort(key=len)

# Downloads
d1, d2, d3 = st.columns(3)
with d1:
    st.download_button("⬇️ Download .txt", ("\n".join(names)).encode("utf-8"),
                       file_name="bootstrap-icons.txt", mime="text/plain")
with d2:
    buf = io.StringIO(); buf.write("icon\n"); buf.writelines(f"{n}\n" for n in names)
    st.download_button("⬇️ Download .csv", buf.getvalue().encode("utf-8"),
                       file_name="bootstrap-icons.csv", mime="text/csv")
with d3:
    st.download_button("⬇️ Download .json", json.dumps(names, ensure_ascii=False, indent=2).encode("utf-8"),
                       file_name="bootstrap-icons.json", mime="application/json")

st.markdown(
    f"**Found:** {len(names)} icons "
    f"<span class='count-chip'>from {len(all_names)} total</span> "
    f"<span class='version-chip'>version: {version}</span>",
    unsafe_allow_html=True,
)

# Render grid
inject_styles(css_inlined, size_px=size_px)
tiles = ["<div class='icon-wrap'>"] + [icon_tile(n) for n in names] + ["</div>"]
st.markdown("".join(tiles), unsafe_allow_html=True)

st.caption("Click any tile to copy its name (e.g., `alarm` → class `bi bi-alarm`).")
