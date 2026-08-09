# Autor oprogramowania

**Projekt:** Ankieterm Block Platform 3.3.57
**Autor oprogramowania i architektury:** Edward Szczypka<br>
**Kontakt:** [edward@szczypka.guru](mailto:edward@szczypka.guru)<br>
**Bazowa powłoka aplikacji:** Ankieterm 2.6.23

Edward Szczypka jest autorem oprogramowania, architektury klocków, mechanizmu `ProjectGraph`, dokumentacji produktu oraz przykładów dostarczanych z wydaniem. Informacja o autorstwie jest utrzymywana w jednym kanonicznym zestawie metadanych i prezentowana w panelu About, dokumentacji, pakiecie Python, etykietach obrazu Docker, plikach cytowania oraz metadanych raportów.

## Autor oprogramowania a autor raportu

System rozróżnia autora aplikacji od autora konkretnego materiału. Użytkownik lub profil organizacji może być autorem raportu, ankiety, dashboardu albo konfiguracji projektu. Edward Szczypka pozostaje autorem narzędzia użytego do ich przygotowania. Raport nie powinien zastępować autora merytorycznego autorem programu.

## Metadane maszynowe

Kanoniczne dane autora i wersji znajdują się w:

- `core/version.py`;
- `ankieterm_blocks/version.py`;
- `config/app_metadata.json`;
- `pyproject.toml`;
- `CITATION.cff`;
- `Dockerfile` i plikach compose;
- manifestach wydania i stopkach artefaktów.

Panel administracyjny sprawdza zgodność tych metadanych podczas Documentation validation. Rozbieżność nazwy, wersji, autora albo adresu kontaktowego jest raportowana jako problem bieżącej dokumentacji lub integralności wydania.
