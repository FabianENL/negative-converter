# Negative Converter

Windows-app om met een spiegelreflexcamera gescande negatieven (RAW of JPG) om te zetten naar positieven.

## Starten (ontwikkeling)

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py
```

Testen (synthetisch negatief, geen scans nodig):

```powershell
.\.venv\Scripts\python.exe tests\test_processing.py
.\.venv\Scripts\python.exe tests\test_store.py
.\.venv\Scripts\python.exe tests\test_imageio.py
```

### .exe bouwen (Windows)

```powershell
.\.venv\Scripts\python.exe -m pip install pyinstaller
.\.venv\Scripts\pyinstaller negative_converter.spec --noconfirm
```

Resultaat: `dist\NegativeConverter\NegativeConverter.exe`. Deel de hele map
`dist\NegativeConverter` (bijvoorbeeld als zip); de .exe werkt niet los van de map `_internal`.

Achtergrond, ontwerpkeuzes en openstaande punten: zie [CLAUDE.md](CLAUDE.md).

## Werking

1. **Importeren** – foto's of een map toevoegen (of slepen). RAW (NEF, CR2, CR3, ARW, RAF, DNG, …), JPG, TIFF, PNG.
   Submappen verschijnen als map: dubbelklik om te openen, *↑ Omhoog* of de padbalk om terug te
   gaan. *Start bewerken* neemt de foto's uit de map die je bekijkt.
   RAW geeft verreweg het beste resultaat. Een camera-JPG van een oranje negatief heeft vaak
   het rode kanaal afgekapt (de app waarschuwt dan); fotografeer je toch in JPG, zet dan de
   witbalans handmatig op de filmrand en belicht lager.
   *Sorteren* (keuzelijst): op volgorde van toevoegen, op naam of op bestandstype (eerst RAW,
   dan JPG/TIFF/PNG). De editor gebruikt dezelfde volgorde.
2. **Bewerken** – per foto: links het negatief, rechts het positief.
   - **Auto crop** zoekt het beeldvlak binnen filmrand/houder; het kader is met de muis bij te stellen.
   - **Pipet** (sneltoets `P`): klik op onbelichte film (oranje rand) om de filmbasis/witbalans te zetten.
     *Toepassen op alle foto's* is handig voor een hele filmrol.
   - Positief: automatische kleurbalans, belichting, contrast, verzadiging en
     kleurruis verminderen (dubbelklik op een slider = standaardwaarde).
     Kleurruis strijkt alleen de kleurinformatie glad: gekleurde sensorruis verdwijnt,
     de filmkorrel (helderheid) blijft. Beoordelen op 100%.
   - Minder ruis bij de opname: M-stand, ISO 100, filmrand net onder clipping belichten.
   - *Alle foto's 180° draaien* voor een rol die op z'n kop is gefotografeerd.
   - *Spiegelen* (⇆ links/rechts, ⇅ boven/onder) of *Alle foto's spiegelen*, bijvoorbeeld als
     het negatief van de verkeerde kant is gefotografeerd (tekst in spiegelbeeld).
   - Zoomen: scrollen (rond de muis), dubbelklik = 100% / passend, slepen = verschuiven.
     100% is 1:1 met het origineel (één fotopixel per schermpixel): bij inzoomen wordt de
     volle resolutie van de huidige foto op de achtergrond geladen en het zichtbare stuk
     scherp gerenderd, om korrel en scherpte te beoordelen.
   - **Templates** (bovenin): sla de huidige instellingen op als template (alles behalve
     filmbasis en uitsnede). *Toepassen* zet het gekozen template in één klik op de foto;
     via het ⋯-menu kan het ook op alle foto's.
     In live mode krijgt elke nieuwe foto automatisch het gekozen template.
   - `PageUp` / `PageDown`: vorige / volgende foto.
   - `Ctrl+Z`: ongedaan maken, `Ctrl+Y` / `Ctrl+Shift+Z`: opnieuw (per foto).
   - **Bewerkingen worden automatisch bewaard** in één bestand in de programmamap
     (`bewerkingen.db`, naast de .exe). Er komen géén bestanden in je fotomappen. De volgende
     keer dat je een foto opent, staan je bewerkingen er weer — ook als je de map hebt
     verplaatst (de foto wordt dan op naam en bestandsgrootte teruggevonden).

3. **Exporteren** (`Ctrl+E`) – huidige foto of alle foto's, als JPG (8-bit) en/of TIFF (16-bit),
   op volle resolutie. Standaard naar de submap `positief` naast de originelen.

## Structuur

- `negconv/imageio.py` – RAW/bitmap inlezen (rawpy/LibRaw, lineair)
- `negconv/processing.py` – inversie, filmbasis, auto-crop
- `negconv/export.py` – export op volle resolutie
- `negconv/ui/` – Qt-interface (PySide6)
