# Zależności systemowe Ankieterm Block Platform 3.3.57

**Autor:** Edward Szczypka<br>
**Kontakt:** [edward@szczypka.guru](mailto:edward@szczypka.guru)<br>
**Data wydania:** 2026-08-07

## Cel dokumentu

Pliki `requirements.txt` i `pyproject.toml` opisują wyłącznie pakiety
instalowane przez Python i `pip`. Nie należy wpisywać do nich programów
systemowych takich jak LibreOffice, Pandoc, Graphviz, MiKTeX ani XeLaTeX,
ponieważ `pip` nie instaluje i nie aktualizuje takich aplikacji.

Zwykły runtime Ankieterm uruchamiany poleceniem `streamlit run app.py` nie
wymaga LibreOffice, Pandoc ani XeLaTeX. Narzędzia te są potrzebne podczas
kontrolowanego budowania, regenerowania albo weryfikowania dokumentacji
DOCX/PDF i nie powinny być przedstawiane jako obowiązkowe zależności każdego
użytkownika aplikacji.

## Wymagania podstawowe

- Python 3.11 wraz z pakietami z `requirements.txt`;
- dostęp do systemu plików umożliwiający zapis projektów i artefaktów;
- Graphviz, gdy używany jest eksport diagramów wymagający zewnętrznego
  programu `dot`;
- przeglądarka obsługiwana przez Streamlit.

## Narzędzia do budowania dokumentacji

### Pandoc

Pandoc służy do konwersji Markdown do DOCX i może używać kontrolowanego
dokumentu referencyjnego zawierającego style. Przed budowaniem należy
sprawdzić:

```text
pandoc --version
```

### LibreOffice

LibreOffice Writer jest wymagany w procesie wydawniczym, gdy DOCX ma zostać
przeliczony do PDF w trybie bez interfejsu. Kontrolę instalacji wykonuje się
przez program `soffice` lub `soffice.com`:

```text
soffice --headless --version
```

Na Windows program zwykle znajduje się w katalogu instalacyjnym LibreOffice.
Na Ubuntu może zostać zainstalowany jako pakiet systemowy. Konwersja musi być
wykonywana w odrębnym katalogu roboczym, aby nie nadpisywać plików
historycznych.

### MiKTeX i XeLaTeX

MiKTeX z programem XeLaTeX jest alternatywnym silnikiem PDF dla dokumentów
generowanych bezpośrednio przez Pandoc. W bieżącym procesie tutorialu
preferowana jest ścieżka Pandoc → DOCX → LibreOffice → PDF, natomiast
XeLaTeX pozostaje kontrolowanym mechanizmem awaryjnym:

```text
xelatex --version
```

### WeasyPrint

Pakiet Python `weasyprint` może wymagać dodatkowych bibliotek natywnych,
między innymi obsługi fontów i renderowania tekstu. Sama obecność wpisu w
`requirements.txt` nie gwarantuje gotowości bibliotek systemowych. Dla
tutorialu wydania 3.3.57 WeasyPrint nie jest używany jako główna ścieżka
tworzenia PDF.

## Windows

Administrator wydania powinien osobno zainstalować i zweryfikować Pandoc,
LibreOffice oraz — jeżeli ma być używany silnik zapasowy — MiKTeX z
XeLaTeX. Programy mogą zostać zainstalowane za pomocą wybranego menedżera
pakietów systemowych albo oficjalnych instalatorów. Po instalacji należy
otworzyć nową sesję PowerShell i ponownie sprawdzić polecenia wersji.

## Ubuntu

W systemie Ubuntu narzędzia dokumentacyjne należy instalować jako pakiety
systemowe. Minimalna instalacja aplikacji może pozostać bez tych programów,
natomiast stanowisko budujące kompletne wydanie powinno mieć Pandoc,
LibreOffice, Graphviz oraz wybrany silnik TeX, jeżeli wykorzystywany jest
wariant PDF oparty na LaTeX.

## Kontrakt procesu wydawniczego

Skrypt generujący dokumenty musi przed rozpoczęciem sprawdzić dostępność
wymaganych programów, przerwać pracę przy brakującym narzędziu i zapisać
nazwę oraz wersję użytego konwertera. Dokumentacja źródłowa, wynikowy DOCX i
PDF muszą być walidowane oddzielnie. Pliki historyczne nie mogą być
nadpisywane, a wygenerowane sidecary muszą odpowiadać bieżącej wersji
3.3.57.
