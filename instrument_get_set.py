#!/usr/bin/env python
"""
Instrumentacja SharedVar.get / SharedVar.set z wymaganą sygnaturą:

    def get(self, default: Any = None, *, trace: str) -> Any:
    def set(self, value: Any, *, trace: str) -> None

Tryby:
------

1) Instrumentacja (domyślna):

   python instrument_get_set.py

   - Skanuje wszystkie pliki .py w projekcie.
   - NAJPIERW próbuje zaktualizować stare sygnatury SharedVar.get / SharedVar.set
     do powyższej postaci, jeśli znajdzie stare wzorce.
   - Skanuje istniejące etykiety:
        SVGET_####, SVSET_####
     i ustawia liczniki na max+1.
   - W każdym pliku:
        - szuka zmiennych:
              name = SharedVar(...)
              self.name = SharedVar(...)
          oraz parametrów funkcji:
              var: SharedVar
        - następnie w tym samym pliku:
              expr.get(...)
              expr.set(...)
          JEŚLI wywołanie nie ma jeszcze trace=..., dopisuje:
              trace="SVGET_xxxx" / trace="SVSET_yyyy"

   - Nie dotyka wywołań, które już mają trace=...

2) Czyszczenie:

   python instrument_get_set.py --clear

   - Usuwa wszystkie:
        trace="SVGET_####"
        trace="SVSET_####"
     zarówno gdy są jedynym argumentem, jak i gdy są ostatnim argumentem po przecinku.

Ograniczenia:
- Zakładamy, że wywołania get/set mieszczą się w jednej linii.
- Dotyczy tylko SharedVar-ów, nie rusza innych .get/.set.
"""

import os
import re
import sys
from pathlib import Path

ROOT_DIR = Path(".")

# Globalne liczniki – ustawiane po skanowaniu istniejących etykiet
GET_COUNTER = 1
SET_COUNTER = 1


# ---------- Specjalny hack dla ui/widgets.py ----------


def instrument_widgets_special(path: Path, text: str):
    """
    Special hack for ui/widgets.py:

    - current = sv.get()
      -> current = sv.get(trace="SVGET_xxxx")

    - return sv.get(default)
      -> return sv.get(default, trace="SVGET_yyyy")

    Uses global GET_COUNTER and returns (new_text, added_get_count).
    """
    global GET_COUNTER

    # U Ciebie plik to ui/widgets.py → nazwa "widgets.py"
    if path.name != "widgets.py":
        return text, 0

    added_gets = 0

    # 1) current = sv.get()
    pat_current = re.compile(r"(current\s*=\s*sv\.get\()\s*\)")

    def repl_current(m):
        nonlocal added_gets
        global GET_COUNTER
        label = f"SVGET_{GET_COUNTER:04d}"
        GET_COUNTER += 1
        added_gets += 1
        return f'{m.group(1)}trace="{label}")'

    text, _ = pat_current.subn(repl_current, text)

    # 2) return sv.get(default)
    pat_return = re.compile(r"(return\s+sv\.get\()\s*default\s*\)")

    def repl_return(m):
        nonlocal added_gets
        global GET_COUNTER
        label = f"SVGET_{GET_COUNTER:04d}"
        GET_COUNTER += 1
        added_gets += 1
        return f'{m.group(1)}default, trace="{label}")'

    text, _ = pat_return.subn(repl_return, text)

    if added_gets > 0:
        print(f"[WIDGETS SPECIAL] {path} (+GET={added_gets})")

    return text, added_gets


# ---------- Wspólne ----------


def iter_py_files(root: Path):
    """
    Generator ścieżek do wszystkich plików .py (oprócz instrument_get_set.py).
    NIC nie instrumentuje – tylko yield Path.
    """
    for dirpath, dirnames, filenames in os.walk(root):
        dirname = os.path.basename(dirpath)
        if dirname in {".git", "__pycache__", ".mypy_cache", ".venv", "venv"}:
            continue

        for fname in filenames:
            if not fname.endswith(".py"):
                continue
            if fname == "instrument_get_set.py":
                continue  # nie instrumentujemy samego siebie

            yield Path(dirpath) / fname


# ---------- Upgrade starych sygnatur SharedVar.get/set ----------


def upgrade_sharedvar_signatures_in_text(text: str) -> str:
    """
    Aktualizacja starych wersji sygnatur na:

        def get(self, default: Any = None, *, trace: str) -> Any:
        def set(self, value: Any, *, trace: str) -> None:

    Regex-y są dość konkretne – dotykamy tylko typowej postaci.
    """

    # get(...): stara postać z trace bez gwiazdki
    pat_get_old = re.compile(
        r"def\s+get\s*\(\s*self\s*,\s*default\s*:\s*Any\s*=\s*None\s*,\s*trace\s*:[^)]*\)\s*->\s*Any\s*:"
    )
    text = pat_get_old.sub(
        "def get(self, default: Any = None, *, trace: str) -> Any:",
        text,
    )

    # set(...): stara postać z trace bez gwiazdki
    pat_set_old = re.compile(
        r"def\s+set\s*\(\s*self\s*,\s*value\s*:\s*Any\s*,\s*trace\s*:[^)]*\)\s*->\s*None\s*:"
    )
    text = pat_set_old.sub(
        "def set(self, value: Any, *, trace: str) -> None:",
        text,
    )

    return text


def upgrade_sharedvar_signatures_in_file(path: Path) -> bool:
    try:
        text = path.read_text(encoding="utf-8")
    except Exception:
        return False

    new_text = upgrade_sharedvar_signatures_in_text(text)
    if new_text != text:
        backup_path = path.with_suffix(path.suffix + ".bak")
        backup_path.write_text(text, encoding="utf-8")
        path.write_text(new_text, encoding="utf-8")
        print(f"[UPGRADED SIG] {path}")
        return True
    return False


def upgrade_all_sharedvar_signatures(root: Path) -> int:
    upgraded = 0
    for path in iter_py_files(root):
        if upgrade_sharedvar_signatures_in_file(path):
            upgraded += 1
    return upgraded


# ---------- Skan istniejących SVGET_xxxx / SVSET_xxxx ----------


def scan_existing_labels(root: Path):
    """
    Szuka SVGET_#### i SVSET_#### w całym repo.
    Zwraca (max_get, max_set); 0 jeśli brak.
    """
    get_max = 0
    set_max = 0
    re_get = re.compile(r"SVGET_(\d{4})")
    re_set = re.compile(r"SVSET_(\d{4})")

    for path in iter_py_files(root):
        try:
            txt = path.read_text(encoding="utf-8")
        except Exception:
            continue

        for m in re_get.finditer(txt):
            n = int(m.group(1))
            if n > get_max:
                get_max = n
        for m in re_set.finditer(txt):
            n = int(m.group(1))
            if n > set_max:
                set_max = n

    return get_max, set_max


# ---------- SharedVar names ----------


def find_sharedvar_names(lines, path: Path):
    """
    Zwraca stringi, które mogą reprezentować SharedVar w danym pliku:

      - "foo"             (foo = SharedVar(...))
      - "self._provider"  (self._provider = SharedVar(...))
      - "sv"              (sv: SharedVar w definicji funkcji/metody)

    DODATKOWO:
      - w core/shared_var.py traktujemy 'self' jako SharedVar,
        żeby zainstrumentować self.get(...) / self.set(...).
    """
    names = set()

    pat_local = re.compile(r"^\s*(\w+)\s*=\s*SharedVar\(")
    pat_attr = re.compile(r"^\s*self\.(\w+)\s*=\s*SharedVar\(")
    pat_param = re.compile(r"\b(\w+)\s*:\s*SharedVar\b")

    for line in lines:
        m = pat_local.match(line)
        if m:
            names.add(m.group(1))

        m = pat_attr.match(line)
        if m:
            names.add(f"self.{m.group(1)}")

        for pm in pat_param.finditer(line):
            names.add(pm.group(1))

    # Specjalny przypadek dla core/shared_var.py → self.get / self.set
    if path.name == "shared_var.py":
        names.add("self")

    return sorted(names)


def find_matching_paren(s: str, open_pos: int) -> int:
    """
    Znajduje pasujący ')' dla s[open_pos] == '('.
    Zwraca indeks ')' albo -1 jeśli nie znajdzie.
    """
    depth = 0
    for i, ch in enumerate(s[open_pos:], start=open_pos):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i
    return -1


# ---------- Instrumentacja pojedynczej linii ----------


def instrument_line_for_expr(line: str, expr: str):
    """
    W jednej linijce podmienia:
      expr.get(...)
      expr.set(...)
    na wersje z trace="SVGET_xxxx"/"SVSET_xxxx",
    jeśli dane wywołanie nie ma jeszcze trace=...

    Zwraca (new_line, get_count_used, set_count_used).
    """
    global GET_COUNTER, SET_COUNTER

    new_line = line
    total_get_used = 0
    total_set_used = 0

    def _instrument_one_kind(line_in: str, method: str):
        global GET_COUNTER, SET_COUNTER
        count_used = 0
        search_str = f"{expr}.{method}("
        start = 0

        while True:
            idx = line_in.find(search_str, start)
            if idx == -1:
                break

            paren_start = idx + len(search_str) - 1  # indeks '('
            paren_end = find_matching_paren(line_in, paren_start)
            if paren_end == -1:
                break

            args = line_in[paren_start + 1 : paren_end]
            args_stripped = args.strip()

            # Jeśli już jest trace=..., pomijamy
            if re.search(r"\btrace\s*=", args):
                start = paren_end + 1
                continue

            if method == "get":
                label = f"SVGET_{GET_COUNTER:04d}"
                GET_COUNTER += 1
            else:
                label = f"SVSET_{SET_COUNTER:04d}"
                SET_COUNTER += 1
            count_used += 1

            if args_stripped == "":
                new_args = f'trace="{label}"'
            else:
                new_args = f'{args}, trace="{label}"'

            line_in = line_in[: paren_start + 1] + new_args + line_in[paren_end:]
            start = paren_start + 1 + len(new_args)

        return line_in, count_used

    if f"{expr}.get(" in new_line:
        new_line, get_used = _instrument_one_kind(new_line, "get")
        total_get_used += get_used

    if f"{expr}.set(" in new_line:
        new_line, set_used = _instrument_one_kind(new_line, "set")
        total_set_used += set_used

    return new_line, total_get_used, total_set_used


# ---------- Instrumentacja pliku ----------


def instrument_file(path: Path):
    try:
        original = path.read_text(encoding="utf-8")
    except Exception:
        return 0, 0

    lines = original.splitlines(keepends=False)
    shared_names = find_sharedvar_names(lines, path)

    modified_text = original
    file_gets = 0
    file_sets = 0

    if shared_names:
        modified = False
        new_lines = []

        for line in lines:
            line_new = line
            for expr in shared_names:
                line_new, get_used, set_used = instrument_line_for_expr(line_new, expr)
                if get_used or set_used:
                    modified = True
                    file_gets += get_used
                    file_sets += set_used
            new_lines.append(line_new)

        if modified:
            modified_text = "\n".join(new_lines) + "\n"

    # Specjalny przypadek dla ui/widgets.py
    modified_text, extra_gets = instrument_widgets_special(path, modified_text)
    file_gets += extra_gets

    if modified_text != original:
        backup_path = path.with_suffix(path.suffix + ".bak")
        backup_path.write_text(original, encoding="utf-8")
        path.write_text(modified_text, encoding="utf-8")
        print(f"[INSTRUMENTED] {path}  (+GET={file_gets}, +SET={file_sets})")

    return file_gets, file_sets


# ---------- Czyszczenie ----------


def clear_traces_in_text(text: str) -> str:
    """
    Usuwa wszystkie:
        trace="SVGET_####"
        trace="SVSET_####"

    Obsługuje:
      - foo.get(trace="SVGET_0001")
      - foo.get(x, y=3, trace="SVGET_0001")
    """

    # przypadek: tylko trace w nawiasach
    pattern_only = re.compile(
        r"\(\s*trace\s*=\s*\"SV(?:GET|SET)_\d{4}\"\s*\)"
    )
    text = pattern_only.sub("()", text)

    # przypadek: trace jako ostatni argument z przecinkiem
    pattern_last = re.compile(
        r",\s*trace\s*=\s*\"SV(?:GET|SET)_\d{4}\""
    )
    text = pattern_last.sub("", text)

    return text


def clear_file(path: Path) -> bool:
    try:
        text = path.read_text(encoding="utf-8")
    except Exception:
        return False

    new_text = clear_traces_in_text(text)
    if new_text != text:
        backup_path = path.with_suffix(path.suffix + ".bak")
        backup_path.write_text(text, encoding="utf-8")
        path.write_text(new_text, encoding="utf-8")
        print(f"[CLEARED] {path}")
        return True
    return False


# ---------- main ----------


def main():
    mode = "instrument"
    if len(sys.argv) > 1 and sys.argv[1] == "--clear":
        mode = "clear"

    if mode == "clear":
        print("=== CLEAR MODE: removing trace=\"SVGET_####\" / \"SVSET_####\" ===")
        cleared = 0
        for path in iter_py_files(ROOT_DIR):
            if clear_file(path):
                cleared += 1
        print(f"Cleared traces in {cleared} files.")
        return

    # --- UPGRADE SYGNATUR get/set ---
    print("=== UPGRADE SIGNATURES: SharedVar.get/set ===")
    upgraded = upgrade_all_sharedvar_signatures(ROOT_DIR)
    print(f"Upgraded signatures in {upgraded} files.")

    # --- SKAN ETYKIET ---
    global GET_COUNTER, SET_COUNTER
    max_get, max_set = scan_existing_labels(ROOT_DIR)
    GET_COUNTER = max_get + 1 if max_get >= 0 else 1
    SET_COUNTER = max_set + 1 if max_set >= 0 else 1

    print(
        "=== INSTRUMENT MODE ===\n"
        f"Existing max: SVGET_{max_get:04d}, SVSET_{max_set:04d}\n"
        f"Starting from: SVGET_{GET_COUNTER:04d}, SVSET_{SET_COUNTER:04d}"
    )

    total_gets = 0
    total_sets = 0

    for path in iter_py_files(ROOT_DIR):
        g, s = instrument_file(path)
        total_gets += g
        total_sets += s

    print(f"Instrumentation done. Added GET={total_gets}, SET={total_sets} traces.")


if __name__ == "__main__":
    main()
