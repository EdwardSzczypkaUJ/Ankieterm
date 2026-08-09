# Instalacja Ankieterm Block Platform 3.3.57

**Autor:** Edward Szczypka<br>
**Kontakt:** edward@szczypka.guru

Rozpakuj pełne wydanie do **nowego katalogu**. Nie uruchamiaj go bezpośrednio na katalogu wcześniejszej wersji ani na aktywnym katalogu roboczym Streamlit.

## Zależności systemowe

Pakiety Pythona są zdefiniowane w `requirements.txt`. Programy systemowe
używane do budowania dokumentacji nie należą do zależności `pip`. Pełna lista
oraz rozróżnienie zwykłego runtime i stanowiska wydawniczego znajduje się w
[SYSTEM_REQUIREMENTS_3.3.57.md](SYSTEM_REQUIREMENTS_3.3.57.md).

Do zwykłego uruchomienia Streamlit nie są wymagane Pandoc, LibreOffice ani
XeLaTeX. LibreOffice jest wymagany dopiero przy kontrolowanej konwersji DOCX
do PDF podczas przygotowywania kompletnego wydania.


## Windows 10/11 - PowerShell

```powershell
cd C:\sciezka\do\Ankieterm_3.3.57
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
Copy-Item .env.example .env
streamlit run app.py
```

Gdy polityka PowerShell blokuje aktywację, można jednorazowo użyć:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
```

## Ubuntu 22.04/24.04

```bash
sudo apt update
sudo apt install -y python3.11 python3.11-venv python3-pip graphviz libreoffice
cd /sciezka/do/Ankieterm_3.3.57
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
cp .env.example .env
streamlit run app.py
```

## Konfiguracja AI

Klucze API przechowuj wyłącznie w `.env` albo w globalnym panelu providera. Nie wpisuj sekretów do definicji klocka, projektu lub raportu. Po aktywacji providera sprawdź w edytorze klocka stan `AI availability: Available`.

## Pierwsza kontrola administratora

Po uruchomieniu przejdź do:

```text
Configuration
-> System integrity and documentation
```

Naciśnij `Run audit again`. Oczekiwany wynik dla niezmodyfikowanej instalacji to PASS w obszarach Original UI baseline, Current release integrity i Documentation validation.

## Uruchomienie testów

```bash
python scripts/audit_system_integrity.py
python scripts/validate_documentation.py
python scripts/run_release_gate_isolated.py --inventory all --timeout 300
python scripts/verify_block_platform_v3.py
```

W środowisku produkcyjnym nie uruchamiaj dwóch procesów Streamlit na tym samym katalogu `Projects_Graph`, ponieważ oba mogłyby próbować zapisywać ten sam stan projektu.
