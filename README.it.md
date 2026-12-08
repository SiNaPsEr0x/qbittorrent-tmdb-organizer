# qBittorrent TMDB Organizer

> 🇬🇧 [Read in English](README.md)

> **Sei stanco di installare Sonarr, Radarr, Plex e mille altre app solo per tenere organizzata la tua libreria?**  
> Vuoi che dopo ogni download da qBittorrent, film e serie si sistemino da soli nelle cartelle giuste — con il titolo ufficiale, pronti per Kodi — senza toccare niente?  
> **Questo progetto fa esattamente questo. Nient'altro.**

Due script Python che si agganciano a qBittorrent e organizzano automaticamente i tuoi download in cartelle **FILM** e **SERIE TV**, usando l'API di [TMDB](https://www.themoviedb.org/) per ottenere i titoli ufficiali in italiano.

Puoi usare una sola cartella di ingresso predefinita: `tmdb_prepare.py` riconosce
automaticamente il tipo di contenuto e sceglie `FILM/` oppure `SERIE/`.

---

## 📦 Script disponibili

### ⭐ `tmdb_prepare.py` — Consigliato

Viene eseguito quando aggiungi un torrent. Con l’avvio automatico disabilitato, imposta la cartella corretta prima di avviare il download, così il file viene scaricato **direttamente nella destinazione finale**. Se il torrent è già partito, lo script richiede l’arresto e ne attende la conferma prima di cambiarne il percorso.

**Vantaggi:**
- Nessuno spostamento file dopo il download
- Nessun recheck aggiuntivo — solo quello nativo di qBittorrent al completamento
- Più veloce ed efficiente, soprattutto per file grandi (4K, UHD)
- Pulizia automatica delle cartelle vuote ad ogni nuovo torrent aggiunto
- Classificazione automatica film/serie dalla cartella di ingresso

### `tmdb_organizer.py` — Migrazione/uso manuale

Viene eseguito **dopo** il download. Sposta i torrent già scaricati nelle cartelle corrette basandosi su TMDB.

Chiede a qBittorrent stesso di rinominare la cartella radice del torrent e di spostarlo, così **tutti i file** (sottotitoli, `.nfo`, sottocartelle `Season N/`) restano coerenti con il torrent. I torrent la cui destinazione contiene già gli stessi file vengono saltati, e le cartelle d'origine rimaste vuote (ignorando i file di metadati come `.DS_Store`) vengono rimosse. `FILM_DIR`/`SERIE_DIR` non vengono mai rimosse.

**Quando usarlo:**
- Per organizzare torrent **già scaricati** in passato con percorsi errati
- Per una migrazione una-tantum della libreria esistente
- Se vuoi riorganizzare manualmente un gruppo di file

> **In sintesi:** usa `tmdb_prepare.py` per i nuovi download, usa `tmdb_organizer.py` solo se hai già una libreria da riorganizzare.

---

## ✨ Come funziona `tmdb_prepare.py`

```
1. Aggiungi il torrent fermo/in pausa nella cartella di ingresso predefinita
         ↓
2. qBittorrent scatta "Run on torrent added" → lancia tmdb_prepare.py
         ↓
3. Conferma l’arresto del torrent, poi pulisce le vecchie cartelle vuote
         ↓
4. Lo script riconosce gli indicatori di episodio/stagione o usa la ricerca combinata TMDB
         ↓
5. Sceglie FILM o SERIE e crea la cartella finale
         ↓
6. Imposta il percorso e attende conferma della destinazione e dello stato fermo
         ↓
7. Avvia il torrent nella destinazione confermata
         ↓
8. Recheck nativo di completamento — solo quello, nient'altro
```

### Struttura risultante

```
<FILM_DIR>/
├── Titolo Film (Anno)/
│   └── Titolo.Film.Anno.qualita.mkv
└── Altro Film (Anno)/
    └── Altro.Film.Anno.qualita.mkv

<SERIE_DIR>/
├── Nome Serie TV/
│   ├── Nome.Serie.S01E01.mkv
│   └── Nome.Serie.S01E02.mkv
└── Altra Serie TV/
    ├── Altra.Serie.S02E01.mkv
    └── Altra.Serie.S02E02.mkv
```

Kodi leggerà automaticamente questa struttura e scaricherà locandine, trame e metadati senza configurazione aggiuntiva.

---

## 🗑️ Pulizia automatica cartelle vuote

qBittorrent non ha un evento nativo "on torrent deleted", quindi quando cancelli un torrent con i suoi file, la cartella creata da TMDB rimane vuota sul disco.

`tmdb_prepare.py` risolve questo problema in modo intelligente: **ogni volta che aggiungi un nuovo torrent**, prima di fare qualsiasi altra cosa, scansiona ricorsivamente le cartelle `FILM/` e `SERIE/` e rimuove automaticamente tutte le cartelle vuote lasciate da cancellazioni precedenti, comprese quelle annidate come una `Season 1/` vuota e la cartella madre. Le cartelle che contengono solo file di metadati del sistema (`.DS_Store`, `Thumbs.db`, `desktop.ini`) sono considerate vuote.

La pulizia avviene per qualsiasi torrent aggiunto (anche fuori da `FILM/`/`SERIE/`). Per sicurezza vengono rimosse solo le cartelle non modificate da almeno 60 secondi (`CLEANUP_MIN_AGE`, configurabile): quelle appena create da altri download in avvio non vengono toccate.

Nessun servizio extra, nessun cron job, nessuna configurazione aggiuntiva. Il semplice atto di aggiungere un nuovo torrent mantiene la libreria pulita. 🧹

---

## 📋 Requisiti

- Python 3.8+ — **nessun pacchetto esterno**, solo libreria standard
- qBittorrent con Web UI abilitata
- API Key TMDB gratuita → [themoviedb.org/settings/api](https://www.themoviedb.org/settings/api)

---

## ⚙️ Configurazione

Apri gli script e modifica la sezione **CONFIGURAZIONE**. `INBOX_DIR` viene
usata da `tmdb_prepare.py` per i torrent da classificare automaticamente:

```python
QB_URL     = "http://localhost:8080"          # URL e porta della Web UI qBittorrent
TMDB_TOKEN = "IL_TUO_TMDB_READ_ACCESS_TOKEN"  # Vedi sotto
INBOX_DIR  = "/percorso/alla/tua/cartella"        # Cartella di ingresso predefinita
FILM_DIR   = "/percorso/alla/tua/cartella/FILM"   # Cartella dove salvi i film
SERIE_DIR  = "/percorso/alla/tua/cartella/SERIE"  # Cartella dove salvi le serie
```

### Token TMDB

1. Registrati su [themoviedb.org](https://www.themoviedb.org/signup)
2. Vai in **Impostazioni → API**
3. Copia il **Read Access Token** (quello lungo, non la API key)
4. Incollalo nel file oppure esportalo come variabile d'ambiente (più sicuro):

```bash
export TMDB_TOKEN="eyJ..."
```

### Credenziali Web UI (opzionali)

Se la Web UI di qBittorrent richiede il login (cioè non hai abilitato "Salta autenticazione per i client su localhost"), esporta le credenziali come variabili d'ambiente:

```bash
export QB_USER="utente"
export QB_PASS="password"
```

---

## ⚡ Integrazione qBittorrent

### ⭐ tmdb_prepare.py — Torrent aggiunto

1. Apri **qBittorrent → Strumenti → Opzioni → Download**
2. Abilita **"Run external program on torrent added"**
3. Inserisci:

```
python3 /percorso/tmdb_prepare.py --hash %I
```

**Aggiungi i nuovi torrent già fermi/in pausa** (disabilita l’avvio automatico).
L’evento di aggiunta non impedisce a qBittorrent di iniziare il download prima
che lo script venga eseguito. Lo script avvia i torrent gestiti dopo aver preparato
la destinazione; quelli fuori dalle cartelle configurate vengono ignorati e vanno
avviati separatamente.

Lo script attende tre letture consecutive dello stato fermo/in pausa, distanziate
di un secondo, e conferma il `save_path` finale prima dell’avvio. Non avvia durante
lo stato `moving` o le verifiche e salta `setLocation` se il percorso è già corretto.
Ogni attesa ha un limite di 120 secondi (`QB_STATE_TIMEOUT`); errori, torrent non più
presente o destinazione non confermata impediscono l’invio del comando di avvio.
La cartella temporanea dei download incompleti può differire dal percorso finale.

Questi controlli riducono la sovrapposizione delle operazioni; non risolvono un
conflitto reale con file esistenti né impediscono attività precedenti allo script.

### tmdb_organizer.py — Uso manuale o migrazione

```bash
# Dry run — anteprima senza modifiche
python3 tmdb_organizer.py

# Esecuzione reale su tutti i torrent
python3 tmdb_organizer.py --ok

# Solo un torrent specifico
python3 tmdb_organizer.py --ok --hash XXXXXXXXXX
```

### Riepilogo parametri `tmdb_organizer.py`

| Parametro | Descrizione |
|-----------|-------------|
| *(nessuno)* | Dry run — solo anteprima |
| `--ok` | Esecuzione reale |
| `--hash XXXX` | Solo il torrent con quell'hash |
| `--ok --hash XXXX` | Esecuzione reale su singolo torrent |

---

## 🛡️ Sicurezza

`tmdb_prepare.py` gestisce solo i torrent il cui percorso è esattamente
`INBOX_DIR` oppure si trova già sotto `FILM_DIR` o `SERIE_DIR`. Gli altri
percorsi vengono ignorati. Se un torrent nella cartella di ingresso non può
essere classificato, resta nella cartella originale e rimane in pausa.

`tmdb_organizer.py` continua a gestire soltanto contenuti già presenti sotto
`FILM_DIR` o `SERIE_DIR`.

---

## 🔄 Fallback

Per un percorso scelto manualmente, o per una serie riconosciuta da un indicatore
come `S01E02`, se TMDB non trova il titolo viene usato il **nome pulito del
file**. Un contenuto non riconosciuto nella cartella di ingresso resta in pausa.

---

## 📦 Zero dipendenze

Gli script usano esclusivamente la libreria standard di Python: nessun pacchetto da installare, nessun `pip`, nessun `apt`. Basta copiarli e funzionano su qualsiasi sistema con Python 3.8+.

---

## 🖥️ Testato su

- Raspberry Pi OS (Debian Bookworm)
- qBittorrent-nox 4.x con Web UI
- API WebUI qBittorrent 5.x (`stop`/`start`) e 4.1–4.6 (`pause`/`resume`)
- Python 3.11

---

## ⚠️ Disclaimer

Questo progetto è nato per passione personale e per uso hobbistico.

qBittorrent è uno strumento legittimo e open source utilizzato per scaricare contenuti distribuiti tramite il protocollo BitTorrent: **film e serie in pubblico dominio, rilasci sotto licenza Creative Commons, distribuzioni Linux, software open source, e qualsiasi altro contenuto per cui si dispone dei diritti necessari al download.**

Questi script sono un **semplice organizzatore di file**: non scaricano nulla, non indicizzano tracker, non facilitano alcuna attività illegale. Si limitano a rinominare e spostare file già presenti sul proprio disco, consultando TMDB solo per ottenere il titolo ufficiale.

**Chiunque utilizzi questo software è tenuto a farlo esclusivamente con contenuti per cui dispone dei diritti necessari, nel rispetto delle leggi sul diritto d'autore vigenti nel proprio paese.  
L'autore declina ogni responsabilità per utilizzi non conformi alla normativa applicabile.**

---

## ⚖️ Licenza

Il progetto è distribuito con [licenza MIT](LICENSE): puoi usare, copiare,
modificare, unire, pubblicare, distribuire, concedere in sublicenza e vendere
copie del software. Ogni copia o parte sostanziale deve mantenere l'avviso di
copyright originale e la licenza, preservando così l'attribuzione a
**SiNaPsEr0x**.
