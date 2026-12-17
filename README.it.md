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
- Pulizia automatica delle cartelle rimaste senza video ad ogni nuovo torrent aggiunto
- Classificazione automatica film/serie dalla cartella di ingresso

### `tmdb_organizer.py` — Migrazione/uso manuale

Viene eseguito **dopo** il download. Sposta i torrent già scaricati nelle cartelle corrette basandosi su TMDB.

Chiede a qBittorrent stesso di rinominare la cartella radice del torrent e di spostarlo, così **tutti i file** (sottotitoli, `.nfo`, sottocartelle `Season N/`) restano coerenti con il torrent. I torrent la cui destinazione contiene già gli stessi file vengono saltati, e le cartelle d'origine rimaste senza video vengono rimosse. `FILM_DIR`/`SERIE_DIR` non vengono mai rimosse. Con `--ok`, alla fine esegue anche la stessa pulizia della libreria di `tmdb_prepare.py`.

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
3. Conferma l’arresto del torrent, poi rimuove le cartelle rimaste senza video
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

## 🗑️ Pulizia automatica delle cartelle senza video

qBittorrent non ha un evento nativo "on torrent deleted", quindi quando cancelli un torrent con i suoi file la sua cartella resta sul disco, spesso con dei residui: `.nfo`, sottotitoli, file nascosti scritti dai player (per esempio la posizione di visione salvata da Nova Player), file `._*` di macOS o `@eaDir` di Synology.

**Ogni volta che aggiungi un nuovo torrent**, `tmdb_prepare.py` scansiona `FILM/` e `SERIE/` con queste regole:

- **Cartella di un film o di una serie** (direttamente dentro `FILM/` o `SERIE/`): rimossa con tutto il contenuto se **non contiene nessun file video**, a qualsiasi profondità. I file nascosti (`.nome`) non contano mai come video.
- **Sottocartella di un film o di una serie che resta**: rimossa solo se contiene esclusivamente file nascosti o di sistema, così sottotitoli ed extra di un film ancora presente non vengono mai cancellati.
- Le cartelle usate da un torrent ancora presente in qBittorrent, compresi i download in corso (i file `.!qB` contano come video), non vengono mai toccate.
- Non vengono mai rimosse le cartelle modificate negli ultimi 60 secondi (`CLEANUP_MIN_AGE`, configurabile), i symlink e le cartelle `FILM/`/`SERIE/` stesse. Se qBittorrent non restituisce l'elenco dei torrent, la pulizia viene saltata.

Estensioni video: `.mkv .mp4 .avi .m4v .mov .wmv .ts .m2ts .mpg .mpeg .webm .flv .vob .iso`. Ogni rimozione viene scritta nel log, insieme a eventuali errori come un permesso mancante.

Nessun servizio extra, nessun cron job, nessuna configurazione aggiuntiva. Il semplice atto di aggiungere un nuovo torrent mantiene la libreria pulita. 🧹

---

## 📋 Requisiti

- Python 3.8+ — **nessun pacchetto esterno**, solo libreria standard
- qBittorrent con Web UI abilitata
- API Key TMDB gratuita → [themoviedb.org/settings/api](https://www.themoviedb.org/settings/api)

---

## ⚙️ Configurazione

Tutte le impostazioni stanno in un unico blocco **CONFIGURAZIONE**, nello stesso
punto in cima a entrambi gli script (tra `# == CONFIGURAZIONE` e
`# == FINE CONFIGURAZIONE`). Il blocco è identico in `tmdb_prepare.py` e
`tmdb_organizer.py` (lo verifica un test) e nel resto del codice non c’è nessuna
impostazione: per cambiare il comportamento modifica solo quel blocco e copialo
quando aggiorni gli script. Oltre alle cartelle qui sotto contiene timeout e
tentativi di qBittorrent e TMDB (`QB_*`, `TMDB_*`), la lingua TMDB,
`START_AFTER_SET`, `CLEANUP_MIN_AGE` e le estensioni video.
`INBOX_DIR` viene usata da `tmdb_prepare.py` per i torrent da classificare
automaticamente:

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

Prima dello spostamento lo script confronta anche i file del torrent con la cartella
di destinazione (compreso un residuo parziale `.!qB`). `setLocation` sovrascrive,
quindi se un file esiste già il torrent **non viene spostato né avviato**: resta in
pausa e lo script indica il percorso in conflitto. Risolvi a mano (rimuovi il
doppione o sposta il torrent altrove) e rilancia lo script. Se qBittorrent non
riesce a elencare i file del torrent (ad esempio un magnet senza metadati), lo
script avvisa che i conflitti non sono stati verificati e prosegue.

Questi controlli riducono la sovrapposizione delle operazioni; non impediscono
attività precedenti allo script.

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

## 🚫 Nessun fallback, nessuna cartella doppia

Se TMDB non trova il titolo, nulla viene rinominato o spostato:
`tmdb_prepare.py` lascia il torrent in pausa dov'è e `tmdb_organizer.py` non lo
tocca. Nessuna cartella prende mai il nome grezzo del file.

Per avere una sola cartella per titolo:

- i due script usano la stessa pulizia del titolo (un test verifica che restino
  identici);
- per le serie l'anno viene tolto dal titolo e serve solo a preferire il
  risultato TMDB con lo stesso anno di prima messa in onda, così anche le
  stagioni successive trovano la serie giusta;
- prima di creare una cartella viene riusata quella già esistente con lo stesso
  nome a parte maiuscole, accenti, punteggiatura e (per le serie) l'anno, per
  esempio `Star Wars - Andor` per `Star Wars: Andor`.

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
