# Negative Converter — overdracht voor AI-agents

Lees dit eerst. Dit bestand beschrijft wat de gebruiker wil, hoe de app werkt, welke keuzes
bewust gemaakt zijn (en waarom), en wat er nog open staat. Werk het bij als je iets
wezenlijks verandert.

## Doel

Windows-desktopapp om **met een spiegelreflex/systeemcamera gefotografeerde kleurnegatieven**
(RAW, ook JPG/TIFF) om te zetten naar positieven en te bewerken. Uiteindelijk als **.exe**
(PyInstaller) — dat komt pas als laatste.

Workflow: importscherm (foto's/map toevoegen, slepen) → per foto bewerken (links negatief,
rechts positief) → exporteren.

## Over de gebruiker en werkwijze

- Communiceer in het **Nederlands**. UI-teksten en codecommentaar zijn ook Nederlands.
- Fotograaf, geen beeldverwerkingsexpert: leg keuzes kort en concreet uit, in gewone taal.
- Wil **resultaten zien die kloppen op zijn echte scans**. Werkwijze die goed beviel:
  iets bouwen → meten/visueel controleren op de echte scans (contactsheets, 100%-crops,
  voor/na) → pas dan rapporteren. Claims onderbouwen met metingen.
- Voegt per sessie een paar features toe; vraagt vaak "kan X?" — antwoord eerlijk (incl.
  beperkingen), doe een voorstel, en bouw het als hij dat wil.
- Perfectie op auto-crop is níet nodig ("een klein lijntje is prima") — handmatig bijstellen
  moet wel altijd kunnen.
- Hij herstart de app zelf; na wijzigingen kun je hem starten met
  `Start-Process .\.venv\Scripts\pythonw.exe -ArgumentList main.py,test_scans`.

## Opstelling van de gebruiker (belangrijk voor tuning)

- Camera: **Sony, ARW**, 6024×4024. Kleurnegatief (oranje masker), 35mm.
- Film in een **zwarte houder**; tussen beeld en houder een smalle witte strook onbelichte
  film (filmrand, ~10–20 px op werkresolutie). Lichtbron is niet helemaal gelijkmatig.
- Frames staan **op hun kop** (daarom de knop "Alle foto's 180° draaien").
- Hij fotografeerde met **automatische belichting**: de belichting wisselt per frame en is
  ~2 stops te laag (meer ruis). Advies gegeven: M-stand, ISO 100, filmrand net onder clipping.
  Frame DSC08450 is juist overbelicht (filmbasis verzadigd → waarschuwing in de app).
- DSC08450–08452 zijn hetzelfde frame (3 opnames, iets verschoven) — handig om sensorruis
  te meten (verschil = ruis, gemeenschappelijk = korrel).
- `test_scans/jpgs/`: camera-JPG's van dezelfde frames als de ARW's (RAW+JPG). Rood is
  daarin afgekapt (zie 1b) — handig als referentiepaar, niet als "goede JPG".
- **`test_scans/` staat niet in git** (~700 MB, `.gitignore`). Op een andere computer zelf
  kopiëren naar `test_scans/` in de projectmap.

## Starten en testen

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py              # of: main.py test_scans  (map direct importeren)
.\.venv\Scripts\python.exe tests\test_processing.py   # synthetisch negatief, geen scans nodig
.\.venv\Scripts\python.exe tests\test_live.py         # live mode: map-detectie met nep-tijd
.\.venv\Scripts\python.exe tests\test_sidecar.py      # bewerkingen opslaan/laden
.\.venv\Scripts\python.exe tests\test_imageio.py      # JPG/TIFF-inleesroute
```

UI headless testen: `QT_QPA_PLATFORM=offscreen` (screenshots via `win.grab()`; tekst wordt
dan als blokjes getoond — geen fonts, geen bug). Zet `PYTHONIOENCODING=utf-8` als je
tekst met ⚠/σ e.d. print (Windows-console is cp1252).

## De .exe bouwen

```powershell
.\.venv\Scripts\python.exe -m pip install pyinstaller      # eenmalig (niet in requirements.txt)
.\.venv\Scripts\pyinstaller negative_converter.spec --noconfirm
.\dist\NegativeConverter\NegativeConverter.exe --selftest test_scans\DSC08587.ARW <uitvoermap>
```

- Recept: `negative_converter.spec` (staat in git; `*.spec` is uit `.gitignore` gehaald).
  **Map-versie** (`dist\NegativeConverter\`, ~193 MB): starten gaat direct; één los .exe-bestand
  zou bij elke start ~200 MB naar een tijdelijke map uitpakken. Delen = de hele map zippen.
- `console=False`, geen UPX (geeft vaker valse virusmeldingen/kapotte Qt-DLL's).
- Uitgesloten: ongebruikte Qt-modules (`EXCLUDES`) en losse bestanden die via plugins
  meekwamen (`DROP`: OpenCV-ffmpeg 39 MB, opengl32sw 20 MB, Qt Quick/QML/PDF): 270 → 193 MB.
  rawpy (`raw_r.dll`) en OpenCV gaan mee via de standaard-hooks.
- **`--selftest <foto> <map>`** (`main.selftest`): exporteert de foto (JPG + TIFF, volle
  resolutie) en opent hem in de editor (schermafbeelding), log in `<map>\selftest.log`
  (de .exe heeft geen console), exitcode 0 = gelukt. Gecontroleerd: export uit de .exe is
  **bit voor bit gelijk** aan die uit de broncode (ARW), JPG-invoer werkt, gewone start opent
  het venster. Nog niet getest op een schone Windows-machine (zonder Python).
- `QSettings` van de .exe en de broncode zijn dezelfde (zelfde organisatie-/appnaam).

## Structuur

| Bestand | Inhoud |
|---|---|
| `main.py` | Start, donker Fusion-thema, `QSettings`-organisatie |
| `negconv/imageio.py` | RAW/bitmap inlezen, thumbnails, `full_size()` |
| `negconv/processing.py` | Alle beeldverwerking (pure numpy/OpenCV, geen Qt) + `EditSettings` |
| `negconv/sidecar.py` | Bewerkingen bewaren: `<foto>.negconv.json` naast de foto (geen Qt) |
| `negconv/live.py` | Live mode zonder Qt: nieuwe bestanden in een map herkennen (`LiveFolder.scan`) |
| `negconv/export.py` | Export op volle resolutie (JPG 8-bit / TIFF 16-bit) |
| `negconv/ui/main_window.py` | Stack import ↔ editor; `EditSettings` per pad, laden/automatisch opslaan (`settings_for`, `save_all`) |
| `negconv/ui/import_view.py` | Importscherm met thumbnails (achtergrondthreads) |
| `negconv/ui/editor_view.py` | Bewerkscherm, undo/redo, 1:1-detail, export-flow |
| `negconv/ui/filmstrip.py` | Filmstrook onderin de editor (negatieven, klik = openen) |
| `negconv/ui/curve_widget.py` | Tooncurve-editor (punten slepen, histogram, RGB/R/G/B) |
| `negconv/ui/canvas.py` | Beeldweergave: crop-kader slepen, pipet, zoom/pan, 1:1-detailoverlay |
| `negconv/ui/export_dialog.py` | Exportdialoog + `ExportThread` |
| `negconv/ui/live_watcher.py` | Qt-schil om `LiveFolder`: scannen (500 ms + QFileSystemWatcher) → signals |
| `negconv/ui/workers.py` | `TaskRunner` (QThreadPool → signals) |

## Beeldpijplijn en bewuste keuzes

1. **RAW inlezen zonder afkappen, in camera-RGB** (`imageio._load_raw`): LibRaw levert
   alleen camera-RGB (`user_wb=[1,1,1,1]`, `output_color=raw`, `adjust_maximum_thr=0`);
   alleen de witbalans doen we zelf in float. **Géén cam→sRGB-matrix vóór de inversie.**
   *Waarom:* camera-WB in LibRaw kapte het rode kanaal af (het oranje masker). En de
   cam→sRGB-matrix (diagonaal ~1,5, negatieve kruistermen) gaf op het negatief
   oververzadiging en zweem (avondfoto's geel, sommige blauw/paars). Gemeten op 65 scans
   (DSC08564–08637): mediane verzadiging 0,21 → 0,13, pixels met afgekapt kanaal 21% → 6%.
   Gebruiker vond de kleuren "niet kloppen / oververzadigd". Matrix ná de inversie
   geprobeerd: brengt de oververzadiging terug. Alles wordt geschaald naar max 1.0;
   **sensor-verzadigde pixels worden exact (1,1,1)** (wordt gebruikt voor de
   overbelichtingswaarschuwing en filmbasis-schatting).
1b. **JPG/TIFF/PNG** (`imageio._load_bitmap`, raakt de RAW-route níet — gecontroleerd met een
   bit-voor-bit vingerafdruk van RAW-laden + renderen vóór/na): sRGB-gamma eraf, daarna de
   ingebakken cameramatrix bij benadering terugrekenen met `BITMAP_UNMIX` (inverse van de
   Sony-matrix; alle termen positief, rijen = 1 → wit blijft wit). Getest op uit ARW nagemaakte
   "goede" JPG's (WB op filmbasis, sRGB, 8 bit): kleurverschil met de ARW-route ΔE 20 → 12,
   lampen niet meer groen.
   **De echte camera-JPG's van de gebruiker (`test_scans/jpgs/`, zelfde frames als de ARW's)
   zijn niet te redden:** camera-WB (rood ×3) + licht belicht → **rood in 5–100% (mediaan 89%)
   van het beeld op 255**, en groen zit in de schouder van Sony's tooncurve (helling 0,2–0,6
   t.o.v. lineair). Resultaat blijft paarsig zonder oranje/rood. Daarom een eigen waarschuwing
   (`EditorView._check_bitmap_clipping`, `imageio.bitmap_clipped`: per kanaal >2% afgekapt)
   met advies: RAW gebruiken, of in JPG handmatige WB op de filmrand + lager belichten.
   Niet geprobeerd/afgeraden: rood "reconstrueren" uit G/B — geeft plausibele maar verzonnen
   kleuren.
2. **Werkbeeld** = half_size RAW verkleind tot max 2000 px (snel bewerken). Volle resolutie
   alleen voor export en 1:1-zoom. Half en vol komen binnen ~0,3% overeen (gecontroleerd).
3. **Filmbasis** (witbalans negatief): pipet (mediaan van een vlakje) of automatisch
   (`estimate_film_base`: lichtste niet-verzadigde pixels in de strook rond de crop, anders
   binnen de crop). Linker beeld toont het negatief met filmbasis → neutraal.
4. **Inversie**: dichtheid `D = -log10(T / T_base)`; per kanaal **zwartpunt (0,1%) en
   witpunt (99,7%)** → genormaliseerd x (0..1). `positive_params()` wordt op het **werkbeeld**
   berekend en óók voor export/1:1 gebruikt → preview, 100%-weergave en export zijn gelijk.
5. **Tooncurve = "fotopapier"** (`tone_curve`): belichting = verschuiving in log-ruimte, dan
   pivot (0,47 → middengrijs) en S-curve (`PAPER_CONTRAST` 1,3); daarna verzadiging rond
   Rec.709-luminantie (`BASE_SATURATION` 1,15 bij schuif 0).
   *Waarom:* de eerdere exponentiële curve gaf nooit echt zwart (~48/255) → "log-look".
   Constanten zijn gekozen door varianten naast elkaar te zetten op 5 echte scans; de
   gebruiker vond het resultaat "stukken beter".
6. **Kleurruis verminderen** (`chroma_denoise`, standaard **0**): gaussische blur op alleen
   het kleurdeel van x (luma-gewichten 0,25/0,5/0,25), σ = 0–3 px van het origineel
   (gedeeld door de schaal op het werkbeeld). Helderheid/korrel blijft exact gelijk.
   Gemeten: σ2 haalt ~80% van de kleurruis weg. Helderheidsruis ≈ even groot als de korrel —
   daar helpt alleen betere belichting (of stacken).
6b. **Lightroom-achtige regelaars** (alle −1..1, UI toont −100..+100), volgorde in de pijplijn:
   - *Temperatuur/Tint* (`wb_shift`): verschuiving per kanaal in stops vóór de papiercurve
     (als kleurfilters onder de vergroter); ±1 = 0,3 / 0,25 stop.
   - *Kleurcorrectie C/M/Y/B* (`cc_c/m/y/b`, hele stappen, blokjes met ▲/▼ zoals een
     labscanner Frontier/Noritsu): zit in dezelfde verschuiving als Temperatuur/Tint
     (`wb_shift`), telt daarbij op. +C/+M/+Y = minder rood/groen/blauw licht, 0,05 stop per
     stap (`CC_STEP_STOPS`, ±20); B = belichting, 0,1 stop per stap (±30). C+M+Y evenveel =
     alleen donkerder. Richting = schermlogica (Y▲ = geler), níet donkere-kamerlogica.
     Stapgrootte gekozen met contactsheet: 1 stap net zichtbaar, 5 stappen flink.
     Bewust naast Temperatuur/Tint gehouden (gebruiker: schuiven grof, blokjes precies).
   - *Hooglichten/Schaduwen/Witte/Zwarte kleuren* (`_tone_adjust`): **globale** curve-
     aanpassing na de papiercurve (piek bij 2/3, 1/3, wit- en zwartpunt). Niet lokaal zoals
     in Lightroom — eerlijk benoemen als de gebruiker ernaar vraagt.
   - *Tooncurves* (`curve_rgb/r/g/b`, punten als tuples i.v.m. undo-kopieën): eerst RGB,
     dan per kanaal; monotone kubische interpolatie (`eval_curve`, PCHIP) → geen doorschieten.
   - Alles hierboven werkt per kanaal en wordt samengevoegd tot één LUT `(LUT_SIZE, 3)`;
     export gebruikt de exacte papiercurve + `post_table` (65536 punten, opzoeken per 16-bit niveau; `np.interp` was 8 s per foto).
   - *Helderheid* (clarity, `_finish`): lokaal contrast op luminantie, straal 40 px van het
     origineel (3× boxfilter ≈ gauss, verschuivingsinvariant → naadloos in stukken; marge
     `CLARITY_PAD`). Negatieve kant zwakker (0,4) — sterker gaf vlekkerige blur.
   - *Levendigheid/Verzadiging*: verzadiging per pixel, levendigheid vooral voor weinig
     verzadigde kleuren.
   Sterktes gekozen met contactsheets (−100/0/+100 per regelaar) op DSC08453 en DSC08457.
   Alles op OpenCV i.p.v. numpy over (H,W,3): met alles aan ~140 ms, standaard ~60 ms.
7. **Preview** in twee stappen: zware stap (`positive_index`: dichtheid → LUT-index, incl.
   kleurruisfilter) en lichte stap (`preview_positive`: LUT + helderheid/verzadiging).
   `render_positive_region(..., bounds=crop)` bij de 1:1-weergave: de filtermarge blijft
   binnen de uitsnede, zoals bij de export.
   Export gebruikt de exacte float-weg (`render_positive`) in stroken van 256 rijen met
   `positive_pad(s)` marge (geen naden); met Helderheid aan grotere stroken (4× marge).
   Exporttijd per foto ~10 s standaard, ~15 s met alle regelaars aan. De 1:1-weergave gebruikt de snelle LUT-weg (`fast=True`,
   ≤1/255 afwijking).
8. **Auto-crop** (`auto_crop`): mediaanprofielen van log-beeld, per kant de **sterkste rand**
   (meestal houder) + marge 1,5%. Bewust simpel: ingewikkeldere "vind de binnenste
   filmrand"-heuristieken sneden bij echte scans soms in het beeld. Er blijft soms een dun
   randje — dat is akkoord, handmatig bijstellen kan.

## UI-gedrag (zoals de gebruiker het wil)

- **Sorteren** op het importscherm (keuzelijst, onthouden in `QSettings` `import/sort`):
  Toegevoegd / Naam / Bestandstype (`import_view.sort_key`: eerst RAW, dan JPG, TIFF, PNG;
  binnen een type op naam). Nieuwe foto's vallen direct op hun plek; selectie blijft. De
  editor en filmstrook krijgen dezelfde volgorde (`import_view.paths()`).
- Crop-kader in het negatief: randen/hoeken slepen, binnenin slepen = verplaatsen (alleen
  als niet ingezoomd). Auto crop / Hele beeld / 90° draaien / alle foto's 180°.
- **Zoom**: scrollen rond de muis; dubbelklik = 100% ↔ passend; slepen/middelste knop =
  verschuiven. **100% = 1 pixel van het origineel per schermpixel** (gecorrigeerd voor
  Windows-schaling). Voorbij het werkbeeld laadt de editor de volle resolutie van de huidige
  foto (~2–3 s, ~300 MB, vrijgegeven bij volgende foto) en rendert alleen het zichtbare stuk
  in een worker (`_render_detail`). Bij bewerken op 100% wordt alleen het zichtbare stuk
  vernieuwd (~100–160 ms).
- Zijpaneel (scrollbaar, inklapbare secties): Filmbasis, Uitsnede, **Kleurcorrectie** (C/M/Y/B-
  blokjes, `StepBox`; klik op getal = scrollwiel aan/uit zoals de sliders, dubbelklik = 0,
  pijltje vasthouden = herhalen, "Op alle foto's"), **Basis** (Witbalans /
  Toon / Aanwezigheid, zoals Lightroom), **Tooncurve** (RGB/R/G/B-knoppen, histogram van het
  positief erachter; klik = punt, slepen, dubbelklik/rechtsklik = verwijderen), Detail
  (kleurruis). Dubbelklik op schuif of naam = terug naar 0. Curve-editor: `ui/curve_widget.py`.
- **Scrollwiel op sliders** (`WheelLockSlider`): klik op het bolletje = ontgrendelen (wordt
  oranje), nog een klik op het bolletje / klik ergens anders / Escape = vergrendelen
  (app-brede eventfilter). Ontgrendeld gaat **elke** scroll naar die slider, waar de muis
  ook staat (dus niet zoomen in het beeld). Vergrendeld scrolt het paneel.
  1 stap per wielklik (belichting 0,03 stop). Dubbelklik = terug naar 0 én vergrendelen.
- **Dubbelkliktijd 200 ms** (`main.DOUBLE_CLICK_MS`, app-breed): de Windows-standaard van
  500 ms zag een bewuste tweede klik vaak als dubbelklik; 125 ms was te kort (echte dubbelklik
  werkte niet meer). 200 ms door de gebruiker goedgekeurd.
- **Ctrl+Z / Ctrl+Y / Ctrl+Shift+Z**: per foto een eigen geschiedenis van `EditSettings`-
  snapshots; sleep-/schuifbewegingen worden samengevoegd tot één stap.
- **Eén instelling op alle foto's** (import én live): rechtsklik op een schuif, C/M/Y/B-blokje
  of curveknop (RGB/R/G/B) → "… op alle foto's toepassen". Alleen díe waarde wordt
  overgenomen (niet opgeteld); de rest per foto blijft. Gebruiker wilde uitdrukkelijk géén
  synchroniseren van hele foto's. `_apply_to_all(attrs, label)`; ook gebruikt door
  "Filmbasis → alle foto's" en "Kleurcorrectie → Op alle foto's". Undo als groep
  (`snap._undo_group`): bij álle foto's een stap vastleggen (ook als ze al gelijk waren),
  dan draait één Ctrl+Z vanaf elke foto de actie overal terug. Rechtsklik op de curve zelf
  = punt verwijderen, daarom zit het menu op de kanaalknoppen.
- **Filmstrook** onder de beelden (`FilmStrip`, import én live): alle foto's als negatief
  (ingebouwde JPEG uit de RAW, ~0,03 s per stuk; koud van schijf ~0,2 s), gedraaid zoals in
  de editor; klik = die foto, scrollwiel = horizontaal scrollen, huidige foto oranje omrand
  en in het midden. Geen toetsenbordfocus (PageUp/PageDown blijven werken). Bijgewerkt via
  `_sync_strip()` (vanuit `_update_title`, draaien en undo); verborgen bij lege wachtrij.
- PageUp/PageDown = vorige/volgende, P = pipet, Esc = pipet uit, Ctrl+E = exporteren.
- Export: huidige of alle foto's, JPG (kwaliteit) en/of TIFF 16-bit, standaardmap
  `<bronmap>/positief`, keuzes onthouden via `QSettings`. Bestaande bestanden worden
  overschreven.

## Bewerkingen bewaren (tussen sessies)

- **Opslagbestand naast de foto** (`negconv/sidecar.py`): `DSC08570.ARW.negconv.json` (volledige
  naam, dus RAW en JPG met dezelfde naam elk een eigen bestand). JSON met `version` en
  `settings` (alle `EditSettings`-velden). Gekozen boven een centrale opslag in AppData: reist
  mee met de map, zoals `.xmp` bij Lightroom/darktable. Foto zelf wordt nooit aangeraakt.
- **Alleen bewerkte foto's** krijgen een bestand (`is_edited`): uitsnede/filmbasis tellen
  alleen als ze zelf gekozen zijn (`crop_manual`, `base_source` "picked"/"copied"); alleen
  bekijken (auto crop + auto filmbasis) geeft geen bestand. Alles terug naar standaard →
  bestand wordt weggehaald. "Filmbasis → alle foto's" met een automatische filmbasis zet de
  andere foto's op `"copied"` (anders zou die keuze niet bewaard worden).
- **Laden**: `MainWindow.settings_for(path)` (geheugen → opslagbestand → standaard).
  Onbekende sleutels negeren, ontbrekende/kapotte waarden = standaard, kapot bestand = negeren.
- **Opslaan**: timer elke 1 s (`save_all`) vergelijkt `to_dict(settings)` met wat er op schijf
  staat — zo hoeft geen enkele plek die iets wijzigt (schuif, undo, op alle foto's…) eraan te
  denken. Ook bij sluiten en terug naar import. Atomisch (`.tmp` + `os.replace`). Map niet
  schrijfbaar → één melding per foto in de statusregel.
- **Undo-geschiedenis wordt níet bewaard**, alleen de eindtoestand.
- Live mode: "naar prullenbak" neemt het opslagbestand mee (en terugzetten ook). De watcher
  ziet `.json` niet als foto (alleen ondersteunde extensies).
- Headless UI-tests met `EditorView` los schrijven niets (opslaan zit in `MainWindow`); tests
  met `MainWindow` op een kopie in een tijdelijke map draaien, niet op `test_scans/`.

## Live mode

Knop "●  Live mode…" op het importscherm → map kiezen → editor zonder foto's ("Wachten op
nieuwe foto's"). Bedoeld voor tethered fotograferen: de camera-software zet foto's in de map.
- Alleen de map zelf (niet submappen → exportmap `positief` telt niet). Wat er al stond bij
  het starten wordt genegeerd.
- Een bestand telt pas als het ≥1 s onveranderd is (grootte + mtime) en te openen is
  (camera-software schrijft in stukjes / houdt het bestand op slot).
- **Vinkje "Instellingen overnemen"** (bovenbalk, live, standaard **uit**, `live/inherit`):
  nieuwe foto krijgt de bewerkingen van de huidige foto (of van de laatst uit de wachtrij
  gehaalde, `_live_template`). Niet: uitsnede (per foto auto); filmbasis alleen als die met
  de pipet gekozen is.
- **RAW+JPG met dezelfde naam → alleen de RAW.** Een JPG wacht 4 s (`JPG_GRACE_S`) of er een
  RAW bijkomt; komt de RAW later alsnog, dan vervangt die de JPG in de wachtrij (`replace`).
- Nieuwe foto's achteraan in de wachtrij. **Vinkje "Automatisch naar nieuwe foto"** (bovenbalk,
  alleen in live mode, standaard aan, onthouden in `QSettings` `live/auto_next`): de editor
  springt naar de nieuwste foto. Uitgesteld (`_busy`, timer 250 ms) zolang een muisknop
  ingedrukt is (slepen), een export loopt of een dialoog/popup open is. Vinkje uit = oud
  gedrag: blijven staan (alleen de eerste in een lege wachtrij wordt direct getoond).
- **Geslaagd geëxporteerd → uit de wachtrij** (`ExportThread.exported`), zonder pop-up
  (alleen bij fouten/annuleren). Exportbestanden worden aan de watcher doorgegeven
  (`exportTargets`) zodat export ín de live-map niet als nieuwe foto terugkomt.
- **Verwijderen** (knop in de bovenbalk, alleen in live mode, of Delete): wist níet, maar
  verplaatst de huidige foto + bestanden met dezelfde naam (JPG bij de RAW) naar
  `<livemap>/prullenbak` (`live.move_to_trash`; bij dubbele naam "X (2).ARW") en haalt hem uit
  de wachtrij. Geen bevestiging nodig (terug te zetten).
- **Verwijderen ongedaan maken** (knop, of Ctrl+Z): bestanden terug (`restore_from_trash`,
  overschrijft nooit), foto op zijn oude plek in de wachtrij, mét bewerkingen, undo-
  geschiedenis en al geladen werkbeeld (`_trash_stack`). Ctrl+Z volgt de echte volgorde via
  een volgnummer (`_action_seq` / `_last_edit_seq`): was verwijderen recenter dan de laatste
  bewerking → terugzetten; anders eerst de bewerking. Heeft de huidige foto niets meer om
  ongedaan te maken, dan gaat Ctrl+Z verder met verwijderingen.
  Valkuil: de achtergrondlader kan falen als je een foto verwijdert terwijl hij laadt; die
  laadfout (`_errors`) wordt bij terugzetten gewist.
- Terug naar import = live mode stoppen (vraagt bevestiging als de wachtrij niet leeg is).
- Getest: `tests/test_live.py` (logica) en end-to-end met echte ARW's (kopiëren in een
  tijdelijke map, export, lege wachtrij, nieuwe foto daarna).

## Valkuilen die al eens misgingen

- rawpy: twee keer `postprocess()` op hetzelfde object terwijl er een view op
  `raw_image_visible` openstaat → **segfault**. Per stap opnieuw `rawpy.imread`.
- RAW/bitmaps openen via file-object / `np.fromfile` + `cv2.imdecode` (niet-ASCII paden).
- Export schrijft via `cv2.imencode(...).tofile()` om dezelfde reden.
- Achtergrondtaken die klaar zijn nadat het venster sluit: `workers._Task._emit` vangt de
  `RuntimeError` af; lopende export wordt bij sluiten netjes gestopt (`closeEvent`).
- `EditSettings` wordt gedeeld tussen MainWindow en editor: bij undo **in place** muteren,
  niet vervangen.
- App-brede eventfilter: een muisklik komt eerst binnen bij het **venster** (QWindow), pas
  daarna bij de widget. Filter alleen op `obj.isWidgetType()`, anders reageert hij dubbel.
  Headless testen met `QTest.mouseClick(widget, …)` slaat het venster over en mist dit —
  klik via `QTest.mouseClick(window.windowHandle(), …)` om het echte pad te testen.
- Een tweede klik binnen de dubbelkliktijd komt als `MouseButtonDblClick` binnen, níet als
  press: houd daar rekening mee bij aan/uit-klikgedrag.
- Undo-snapshots van een foto die nog niet geladen was hebben `crop`/`film_base` = None
  ("nog niet bepaald"). `_step` bepaalt die daarna opnieuw (anders crash in `apply_crop`).
- `QAction.triggered` geeft een bool mee: in lambda's met standaardargumenten
  (`lambda a=attr: …`) komt die anders in `a` terecht. Gebruik `lambda _checked=False: …`.

## Status en mogelijke volgende stappen

Klaar: import, editor (negatief/positief, pipet, auto-crop + handmatig, draaien), tooncurve,
Lightroom-regelaars (temp/tint, hooglichten/schaduwen/wit/zwart, helderheid, levendigheid),
kleurcorrectie C/M/Y/B (blokjes),
puntcurves RGB + per kanaal,
verzadiging, kleurruis, belichting/contrast, undo/redo, zoom tot 1:1, export, waarschuwing
bij overbelichting, live mode (map volgen, wachtrij, RAW boven JPG), filmstrook,
bewerkingen bewaren tussen sessies (opslagbestand naast de foto), .exe (PyInstaller).

Nog niet gedaan / ideeën (niet toegezegd, eerst met de gebruiker afstemmen):
- .exe testen op een schone Windows-machine (zonder Python); eventueel een icoon en een
  installer (bv. Inno Setup) in plaats van een zip.
- Stacken: meerdere opnames van hetzelfde frame uitlijnen (`cv2.phaseCorrelate` werkte
  prima, rest-fout ~0,1 px) en middelen → ruis /√N, korrel blijft. Besproken, niet gebouwd.
- Voorgesteld na de Lightroom-regelaars (nog niet gevraagd): HSL-paneel (per kleur),
  verscherpen, curve-presets, lokale (adaptieve) Hooglichten/Schaduwen.
- Fijne rotatie / rechtzetten van scheve scans; instellingen kopiëren naar andere foto's;
  zwart-witmodus; EXIF/ICC-profiel in export.
