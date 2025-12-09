# DeepSystemAudit - Windows Systemanalyse 🖥️

Et omfattende, objektorientert Python-verktøy for Windows systemdiagnostikk, ytelsesanalyse og sikkerhetsrevisjon.

## 🔒 Viktig: 100% READ-ONLY

**Dette scriptet endrer INGENTING på systemet!**
- Ingen filer modifiseres
- Ingen innstillinger endres  
- Ingen tjenester stoppes/startes
- Kun ANALYSE og FORSLAG som brukeren selv må utføre

## ✨ Funksjoner

DeepSystemAudit analyserer 20 kategorier av systemhelse:

| # | Kategori | Beskrivelse |
|---|----------|-------------|
| 1 | **Lagring** | Disktyper (NVMe/SSD/HDD), S.M.A.R.T.-helse, systemmapper, fragmentering |
| 2 | **RAM & Minne** | Fysisk minne, pagefile, minnelekkasjer, top minnebrukere |
| 3 | **Nettverk** | Latens, DNS, WiFi-signal, aktive tilkoblinger, hosts-fil |
| 4 | **Oppstart** | Boot-tid, oppstartsprogrammer, Fast Boot, auto-tjenester |
| 5 | **Bloatware** | Forhåndsinstallerte apper, telemetri, bakgrunnsapper |
| 6 | **CPU** | Info, belastning, temperatur, strømplan |
| 7 | **Integritet** | Windows Update, hendelseslogg, systemfiler, aktivering |
| 8 | **Sikkerhet** | Defender, brannmur, UAC, BitLocker, RDP, brukerkontoer |
| 9 | **GPU** | Grafikkortinfo, drivere, skjerminnstillinger, visuelle effekter |
| 10 | **Drivere** | Problematiske enheter, driver-alder |
| 11 | **Oppgaver** | Planlagte oppgaver, mistenkelige oppgaver |
| 12 | **Tjenester** | Unødvendige tjenester, feilede tjenester |
| 13 | **Strøm** | Batterihelse, strøminnstillinger (bærbare) |
| 14 | **Disk I/O** | Disk-kø, TRIM-status |
| 15 | **Virtualisering** | Hyper-V, WSL, Memory Integrity |
| 16 | **Miljø** | PATH-analyse, oppetid, systeminfo |
| 17 | **Nettlesere** | Installerte browsere, cache-størrelse |
| 18 | **Lyd** | Lydenheter, audio-tjeneste |
| 19 | **Indeksering** | Windows Search status |
| 20 | **Krasj** | BSOD-historikk, applikasjonskrasj |

## 📋 Krav

- **Windows 10/11** (eller Windows Server 2016+)
- **Python 3.7+**
- **Ingen eksterne avhengigheter** - kun standardbiblioteker

## 🚀 Bruk

### Grunnleggende
```bash
python deep_system_audit.py
```

### Hurtigskann (ca. 15 sek)
```bash
python deep_system_audit.py --quick
```

### JSON-output (maskinlesbar)
```bash
python deep_system_audit.py --json > rapport.json
```

### HTML-rapport
```bash
python deep_system_audit.py --html > rapport.html
```

### Alle alternativer
```bash
python deep_system_audit.py --help
```

## 📊 Output-format

### Terminal (standard)
- **Grønn (✓)** - Alt OK
- **Gul (💡)** - Tips/Anbefalinger  
- **Rød (⚠️)** - Kritiske funn

### Innhold
1. **Sammendrag** - Total ytelsesscore (0-100)
2. **Kritiske funn** - Høyeste prioritet
3. **Anbefalte forbedringer** - Tips sortert etter prioritet
4. **Systemstatus** - Ting som er OK
5. **Handlingsliste** - Konkrete steg å ta

## 🔑 Administrator-rettigheter

Scriptet fungerer uten admin, men noen sjekker krever administrator:
- Temperaturavlesning
- Gjenopprettingspunkter
- Noen hendelseslogger
- BitLocker-status

**Kjør som Administrator for fullstendig analyse.**

## 🏗️ Arkitektur

```
DeepSystemAudit/
├── ColorOutput          # Fargekodet terminal-output
├── ScoreCalculator      # Beregner helse-scores
├── RecommendationEngine # Genererer brukervenlige forslag
│
├── StorageAnalyzer      # Kategori 1 & 14
├── MemoryAnalyzer       # Kategori 2
├── NetworkAnalyzer      # Kategori 3
├── BootAnalyzer         # Kategori 4
├── BloatwareScanner     # Kategori 5
├── CPUAnalyzer          # Kategori 6
├── IntegrityChecker     # Kategori 7
├── SecurityAuditor      # Kategori 8
├── GPUAnalyzer          # Kategori 9
├── DriverAnalyzer       # Kategori 10
├── TaskAnalyzer         # Kategori 11
├── ServiceAnalyzer      # Kategori 12
├── PowerAnalyzer        # Kategori 13
├── DiskIOAnalyzer       # Kategori 14
├── VirtualizationChecker# Kategori 15
├── EnvironmentAnalyzer  # Kategori 16
├── BrowserAnalyzer      # Kategori 17
├── AudioAnalyzer        # Kategori 18
├── IndexAnalyzer        # Kategori 19
└── CrashAnalyzer        # Kategori 20
```

## ⚠️ Ansvarsfraskrivelse

- Scriptet er kun for informasjonsformål
- Alle forslag må vurderes individuelt før utførelse
- Forfatter tar ikke ansvar for endringer brukeren velger å gjøre
- Test alltid i et ikke-kritisk miljø først

## 📄 Lisens

MIT License

## 🤝 Bidrag

Bidrag er velkomne! Åpne en issue eller pull request.
