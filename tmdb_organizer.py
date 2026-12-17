#!/usr/bin/env python3
#
# USO MANUALE:
#   python3 tmdb_organizer.py        → dry run (solo anteprima)
#   python3 tmdb_organizer.py --ok   → esecuzione reale su tutti i torrent
#
# QBITTORRENT - Esecuzione automatica a fine download:
#   Strumenti → Opzioni → Download → "Run external program on torrent finished"
#   Inserire: python3 /percorso/tmdb_organizer.py --ok --hash %I
#   NOTA: --hash %I va inserito SOLO qui, non usarlo manualmente.
#         qBittorrent sostituisce %I con l'hash del torrent appena completato
#         così lo script processa solo quello invece di tutti.
#
# CONFIGURAZIONE: tutto nel blocco "CONFIGURAZIONE" qui sotto, identico in
#   tmdb_prepare.py. Imposta almeno QB_URL, TMDB_TOKEN, FILM_DIR e SERIE_DIR.
#   Se la Web UI richiede credenziali: export QB_USER="utente" QB_PASS="password"
#   TMDB_TOKEN: "API Read Access Token" LUNGO (inizia con "eyJ") da
#   themoviedb.org/settings/api, NON la "API Key" corta (32 caratteri).
#   In alternativa esportalo: export TMDB_TOKEN="eyJ..."
#
# STRUTTURA RISULTANTE:
#   <FILM_DIR>/Titolo Film (Anno)/file.mkv
#   <SERIE_DIR>/Nome Serie/episodio.mkv
#   <SERIE_DIR>/Nome Serie/Season 1/episodio.mkv   (le sottocartelle si mantengono)
#
# COME LAVORA:
#   Lo script NON sposta i file da solo: chiede a qBittorrent di rinominare la
#   cartella radice del torrent (renameFolder) e di spostarlo (setLocation),
#   cosi' tutti i file (anche .nfo, .srt, sottocartelle) restano coerenti con il
#   torrent. Poi rimuove le cartelle d'origine rimaste senza video.
#   Se TMDB non trova il titolo il torrent non viene toccato (nessun fallback).
#
# Richiede solo Python 3.8+ — nessun pacchetto esterno.
#
import re, os, shutil, stat, unicodedata, urllib.parse, urllib.request, urllib.error, http.cookiejar, json, sys, time
from dataclasses import dataclass
from typing import Optional

# == CONFIGURAZIONE ==========================================================
# Modifica SOLO questo blocco: e' identico in tmdb_prepare.py e
# tmdb_organizer.py (un test lo verifica) e nel codice non c'e' nessuna
# impostazione. Le voci con os.environ.get(...) si possono anche fissare con
# una variabile d'ambiente, consigliato per credenziali e token.

# -- qBittorrent
QB_URL = os.environ.get("QB_URL", "http://localhost:8080").rstrip("/")  # Web UI
QB_USER = os.environ.get("QB_USER", "")  # vuoto se la Web UI non chiede login
QB_PASS = os.environ.get("QB_PASS", "")
QB_HTTP_TIMEOUT = 10      # secondi per ogni richiesta alla Web UI
QB_STATE_TIMEOUT = 120    # secondi massimi per stato/spostamento del torrent
QB_POLL_INTERVAL = 1      # secondi tra due letture dello stato
QB_STABLE_POLLS = 3       # letture consecutive uguali per confermare
QB_LOOKUP_ATTEMPTS = 10   # ricerche del torrent appena aggiunto (prepare)

# -- TMDB
# "API Read Access Token" LUNGO (inizia con "eyJ"), non la API Key da 32 caratteri.
TMDB_TOKEN = os.environ.get("TMDB_TOKEN", "IL_TUO_TMDB_READ_ACCESS_TOKEN")
TMDB_LANGUAGE = "it-IT"   # lingua dei titoli usati per le cartelle
TMDB_HTTP_TIMEOUT = 8     # secondi per ogni richiesta a TMDB
TMDB_RETRIES = 2          # tentativi per ogni ricerca
TMDB_RETRY_DELAY = 2      # secondi tra due tentativi

# -- Cartelle
INBOX_DIR = os.environ.get("INBOX_DIR", "/percorso/alla/tua/cartella")  # prepare
FILM_DIR = os.environ.get("FILM_DIR", "/percorso/alla/tua/cartella/FILM")
SERIE_DIR = os.environ.get("SERIE_DIR", "/percorso/alla/tua/cartella/SERIE")

# -- Comportamento
START_AFTER_SET = True    # avvia il torrent dopo la destinazione (prepare)
CLEANUP_MIN_AGE = 60      # secondi senza modifiche prima di rimuovere una cartella
# Estensioni video: una cartella che ne contiene almeno uno non viene rimossa.
VIDEO_EXTS = ('.mkv', '.mp4', '.avi', '.m4v', '.mov', '.wmv', '.ts',
              '.m2ts', '.mpg', '.mpeg', '.webm', '.flv', '.vob', '.iso')
# File di metadati del sistema operativo, ignorati nella pulizia.
CLEANUP_JUNK_FILES = frozenset({'.ds_store', 'thumbs.db', 'desktop.ini'})
# == FINE CONFIGURAZIONE =====================================================

# >>> BLOCCO CONDIVISO: identico in tmdb_prepare.py e tmdb_organizer.py.
# Un test verifica che i due script restino allineati: modificali insieme.

# Suffisso di qBittorrent per i file incompleti ("Aggiungi .!qB"): costante
# tecnica, non una impostazione.
INCOMPLETE_SUFFIX = '.!qb'

_SERIES_MARKER_RE = re.compile(
    r"""(?ix)
    (?<![a-z0-9])(?:
        s\d{1,2}(?:e\d{1,3}(?:e\d{1,3})*)?
        | \d{1,2}x\d{1,3}
        | (?:season|stagione)[._ -]*\d{1,2}
        | complete[._ -]+series
        | serie[._ -]+completa
    )(?![a-z0-9])
    """
)


def safe_name(name):
    return re.sub(r'[<>:"/\\|?*]', ' -', name).strip()


def strip_release_group(name):
    # [Group] o (Group) all'inizio del nome; deve contenere almeno una lettera
    # per non mangiare titoli come "(500).Days.of.Summer"
    name = re.sub(
        r'^\s*[\[\(](?=[^\]\)]*[A-Za-z])[^\]\)]{1,40}[\]\)]\s*[-_. ]*',
        '', name)
    # blocchi tra parentesi quadre ovunque nel nome (es. [ITA], [x265-Grp])
    return re.sub(r'\[[^\]]{1,40}\]', ' ', name)


def series_marker_match(name):
    return _SERIES_MARKER_RE.search(name)


def has_series_marker(name):
    return series_marker_match(name) is not None


def clean_title(name, is_serie):
    name = re.sub(r'\.(mkv|avi|mp4)$', '', name, flags=re.IGNORECASE)
    name = strip_release_group(name)
    if is_serie:
        marker = series_marker_match(name)
        if marker:
            name = name[:marker.start()]
    else:
        # Usa l'ULTIMO anno: "Blade.Runner.2049.2017..." -> "Blade Runner 2049"
        years = list(re.finditer(
            r'(?<=[\. \(])(19|20)\d{2}(?=[\. \)\-]|$)', name))
        if years:
            name = name[:years[-1].start()]
    # tag di qualita': utili anche per le serie senza indicatore di stagione
    name = re.sub(
        r'[\. ](2160p|1080p|720p|BluRay|WEB-DL|WEBRip|HDTV|UHDrip|x26[45]|HEVC|REMUX).*',
        '', name, flags=re.IGNORECASE)
    # residui a fine nome dopo il troncamento (es. "Nuremberg.(")
    name = re.sub(r'[\s.\-_\(\[]+$', '', name)
    if is_serie:
        # L'anno non fa parte del nome della serie: "Show.2024.S01" -> "Show".
        # Un titolo fatto solo dall'anno (es. "1883") resta invariato.
        name = re.sub(r'(?<=\S)[\s.\-_\(\[]+(19|20)\d{2}[\)\]]?$', '', name)
    # suffisso "-GROUP" tipico delle release (es. Titolo.2024-RARBG); solo su
    # nomi scene-style con punti, per non troncare titoli come "Spider-Man"
    if '.' in name:
        name = re.sub(r'-[A-Za-z0-9]{2,20}$', '', name)
    return re.sub(r'\s{2,}', ' ', name.replace('.', ' ')).strip(' -_')


def extract_year(name):
    # Ultimo anno nel nome = anno di uscita (il primo puo' far parte del titolo)
    years = re.findall(r'(?:19|20)\d{2}', name)
    return years[-1] if years else None


def result_year(result):
    return (result.get('release_date', '')
            or result.get('first_air_date', ''))[:4]


def pick_tmdb_result(results, year=None):
    """Primo risultato TMDB, preferendo quello uscito nell'anno indicato.

    Per le serie l'anno non e' un filtro: una stagione recente di una serie
    iniziata anni prima deve comunque trovare la serie giusta.
    """
    results = [r for r in results if r.get('title') or r.get('name')]
    if year:
        same_year = [r for r in results if result_year(r) == year]
        if same_year:
            return same_year[0]
    return results[0] if results else None


def _tmdb_get(path, params):
    url = "https://api.themoviedb.org/3" + path
    url += '?' + urllib.parse.urlencode(params)
    req = urllib.request.Request(
        url, headers={'Authorization': f'Bearer {TMDB_TOKEN}'})
    with urllib.request.urlopen(req, timeout=TMDB_HTTP_TIMEOUT) as response:
        return json.load(response)


def search_tmdb(title, year=None, media='movie', retries=None):
    """Ritorna (titolo, anno) del risultato TMDB, oppure (None, None)."""
    retries = TMDB_RETRIES if retries is None else retries
    params = {'query': title, 'language': TMDB_LANGUAGE}
    if year and media == 'movie':
        params['year'] = year
    for attempt in range(retries):
        try:
            results = _tmdb_get(f"/search/{media}", params).get('results', [])
            result = pick_tmdb_result(results, year)
            if not result:
                return None, None
            return result.get('title') or result.get('name'), result_year(result)
        except Exception as error:
            if attempt < retries - 1:
                time.sleep(TMDB_RETRY_DELAY)
                continue
            print(f"ATTENZIONE Ricerca TMDB fallita ({error})")
    return None, None

def same_path(path, base):
    return os.path.normpath(path) == os.path.normpath(base)


def is_within(path, base):
    path, base = os.path.normpath(path), os.path.normpath(base)
    return path == base or path.startswith(base + os.sep)


def folder_key(name, media):
    """Chiave per riconoscere la stessa cartella scritta in modo diverso."""
    text = unicodedata.normalize('NFKD', name)
    text = ''.join(c for c in text if not unicodedata.combining(c)).lower()
    text = text.replace('&', ' and ')
    if media == 'tv':
        text = re.sub(r'(?<=\S)[\s.\-_\(\[]+(19|20)\d{2}[\)\]]?\s*$', '', text)
    return ' '.join(re.findall(r'[a-z0-9]+', text))


def find_existing_folder(base_dir, folder_name, media):
    """Cartella gia' presente in base_dir equivalente a folder_name, o None."""
    if os.path.isdir(os.path.join(base_dir, folder_name)):
        return folder_name
    key = folder_key(folder_name, media)
    try:
        entries = sorted(os.listdir(base_dir))
    except OSError:
        return None
    for entry in entries:
        if (os.path.isdir(os.path.join(base_dir, entry))
                and folder_key(entry, media) == key):
            return entry
    return None


def is_video_file(name):
    # "._film.mkv" (macOS) o ".film.mkv" (player) sono file nascosti, non video
    if name.startswith('.'):
        return False
    name = name.lower()
    if name.endswith(INCOMPLETE_SUFFIX):
        name = name[:-len(INCOMPLETE_SUFFIX)]
    return name.endswith(VIDEO_EXTS)


def _is_disposable_file(rel_path):
    """File nascosti (".nome", es. posizione di visione dei player), file di
    metadati del sistema e contenuto di cartelle nascoste ("@eaDir")."""
    parts = rel_path.split(os.sep)
    return (parts[-1].lower() in CLEANUP_JUNK_FILES
            or any(p.startswith(('.', '@')) for p in parts))


def scan_folder(path):
    """Ritorna (contiene_video, solo_file_eliminabili, mtime_piu_recente).

    Symlink ed errori di lettura contano come video: nel dubbio non si
    cancella nulla.
    """
    errors = []
    has_video, disposable_only = False, True
    try:
        newest = os.lstat(path).st_mtime
        for root, dirs, files in os.walk(path, onerror=errors.append):
            for name in dirs + files:
                full = os.path.join(root, name)
                info = os.lstat(full)
                newest = max(newest, info.st_mtime)
                if stat.S_ISLNK(info.st_mode):
                    has_video = True
                elif stat.S_ISDIR(info.st_mode):
                    continue
                elif is_video_file(name):
                    has_video = True
                elif not _is_disposable_file(os.path.relpath(full, path)):
                    disposable_only = False
    except OSError:
        return True, False, time.time()
    return has_video or bool(errors), disposable_only, newest


def torrent_guards(torrents):
    """Percorsi usati da qBittorrent: (contenuti, cartelle di salvataggio)."""
    contents, saves = [], []
    for torrent in torrents:
        for key, bucket in (('content_path', contents), ('save_path', saves),
                            ('download_path', saves)):
            value = (torrent.get(key) or '').rstrip('/')
            if value:
                bucket.append(value)
    return contents, saves


def remove_folder(path, base):
    try:
        shutil.rmtree(path)
    except OSError as error:
        print(f"ERRORE PULIZIA Impossibile rimuovere "
              f"{os.path.relpath(path, base)}: {error}")
        return False
    print(f"PULIZIA Cartella senza video rimossa: "
          f"{os.path.relpath(path, base)}")
    return True


def prune_folder(path, base, guards, cutoff, top_level):
    """Rimuove path se non serve piu'; altrimenti prova con le sottocartelle.

    - Cartella di primo livello (un film o una serie): rimossa se non
      contiene nessun video, qualunque altro file ci sia (.nfo, .srt, file
      nascosti dei player).
    - Sottocartella di una cartella che resta: rimossa solo se contiene
      unicamente file nascosti o di sistema, cosi' non si perdono sottotitoli
      o extra di un film ancora presente.
    Non tocca mai le cartelle usate da un torrent presente in qBittorrent ne'
    quelle modificate da meno di cutoff.
    """
    contents, saves = guards
    if os.path.islink(path) or not os.path.isdir(path):
        return
    if any(is_within(path, content) for content in contents):
        return  # file del torrent: li gestisce qBittorrent
    in_use = any(is_within(used, path) for used in contents + saves)
    if not in_use:
        has_video, disposable_only, newest = scan_folder(path)
        if (not has_video and newest < cutoff
                and (top_level or disposable_only)):
            remove_folder(path, base)
            return
    try:
        children = sorted(os.listdir(path))
    except OSError:
        return
    for name in children:
        prune_folder(os.path.join(path, name), base, guards, cutoff, False)


def cleanup_library(torrents, min_age=None):
    """Pulisce FILM_DIR e SERIE_DIR dalle cartelle rimaste senza video."""
    min_age = CLEANUP_MIN_AGE if min_age is None else min_age
    guards = torrent_guards(torrents)
    cutoff = time.time() - min_age
    for base in (FILM_DIR, SERIE_DIR):
        if not os.path.isdir(base):
            continue
        for name in sorted(os.listdir(base)):
            prune_folder(os.path.join(base, name), base, guards, cutoff, True)

# <<< FINE BLOCCO CONDIVISO


# ── API qBittorrent (urllib con cookie di sessione) ──────────────────────────
_opener = urllib.request.build_opener(
    urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

def build_qb_request(path, data=None):
    headers = {'Referer': QB_URL}
    encoded = None
    if data is not None:
        encoded = urllib.parse.urlencode(data).encode()
        headers['Content-Type'] = 'application/x-www-form-urlencoded'
    return urllib.request.Request(QB_URL + path, data=encoded, headers=headers)

def qb_post(path, data):
    req = build_qb_request(path, data)
    with _opener.open(req, timeout=QB_HTTP_TIMEOUT) as r:
        return r.read().decode()

def qb_get_json(path):
    with _opener.open(build_qb_request(path), timeout=QB_HTTP_TIMEOUT) as r:
        return json.load(r)

def qb_get_text(path):
    with _opener.open(build_qb_request(path), timeout=QB_HTTP_TIMEOUT) as r:
        return r.read().decode()

def qb_login():
    try:
        body = qb_post("/api/v2/auth/login", {"username": QB_USER, "password": QB_PASS})
    except (urllib.error.URLError, OSError) as e:
        print(f"❌ qBittorrent non raggiungibile su {QB_URL}: {e}")
        sys.exit(1)
    if body.strip() == "Ok.":
        return
    try:
        qb_get_json("/api/v2/torrents/info?limit=1")
        return  # bypass localhost/whitelist attivo
    except Exception:
        print("❌ Login Web UI fallito: controlla QB_USER/QB_PASS o le impostazioni della Web UI")
        sys.exit(1)


QB_ERRORS = (urllib.error.URLError, OSError, RuntimeError, ValueError)


def qb_torrent_files(hash_):
    return qb_get_json("/api/v2/torrents/files?" +
                       urllib.parse.urlencode({'hash': hash_}))


def qb_torrent_info(hash_):
    info = qb_get_json("/api/v2/torrents/info?" +
                       urllib.parse.urlencode({'hashes': hash_}))
    return info[0] if info else None


def wait_until(check, timeout=None, interval=None):
    timeout = QB_STATE_TIMEOUT if timeout is None else timeout
    interval = QB_POLL_INTERVAL if interval is None else interval
    deadline = time.time() + timeout
    while True:
        if check():
            return True
        if time.time() >= deadline:
            return False
        time.sleep(interval)


def common_root(names):
    """Cartella radice comune a tutti i file del torrent, None se assente."""
    if names and all('/' in n for n in names):
        roots = {n.split('/')[0] for n in names}
        if len(roots) == 1:
            return roots.pop()
    return None


@dataclass(frozen=True)
class Plan:
    root: Optional[str]       # cartella radice attuale del torrent
    rename_to: Optional[str]  # nuovo nome della radice (None = invariata)
    location: str             # save_path da impostare con setLocation
    dst_dir: str              # cartella finale dei file
    already_ok: bool


def plan_relocation(names, save_path, base_dir, folder_name):
    root = common_root(names)
    dst_dir = os.path.join(base_dir, folder_name)
    if root:
        return Plan(
            root,
            folder_name if root != folder_name else None,
            base_dir,
            dst_dir,
            same_path(save_path, base_dir) and root == folder_name)
    return Plan(None, None, dst_dir, dst_dir, same_path(save_path, dst_dir))


def find_conflicts(names, save_path, plan):
    """Percorsi gia' esistenti che l'operazione sovrascriverebbe."""
    if plan.already_ok:
        return []
    targets = []
    for name in names:
        parts = name.split('/')[1:] if plan.root else name.split('/')
        targets.append(os.path.join(plan.dst_dir, *parts))
        if plan.rename_to:
            targets.append(os.path.join(save_path, plan.rename_to, *parts))
    return [t for t in targets if os.path.exists(t)]


def cleanup_origin(save_path, plan):
    """Rimuove le cartelle d'origine rimaste senza video dopo lo spostamento."""
    if not (is_within(save_path, FILM_DIR) or is_within(save_path, SERIE_DIR)):
        return
    try:
        contents, saves = torrent_guards(qb_get_json("/api/v2/torrents/info"))
    except QB_ERRORS as e:
        print(f"⚠️  Pulizia d'origine saltata, elenco torrent non disponibile: {e}")
        return
    guards = (contents, saves + [plan.dst_dir, plan.location])
    candidates = [os.path.join(save_path, sub)
                  for sub in (plan.root, plan.rename_to) if sub]
    for path in candidates + [save_path]:
        base = FILM_DIR if is_within(path, FILM_DIR) else SERIE_DIR
        if not same_path(path, base):
            # Nessuna attesa: il torrent ha appena lasciato queste cartelle.
            prune_folder(path, base, guards, float('inf'), True)


def apply_plan(hash_, save_path, plan):
    if plan.rename_to:
        qb_post("/api/v2/torrents/renameFolder",
                {"hash": hash_, "oldPath": plan.root,
                 "newPath": plan.rename_to})
        prefix = plan.rename_to + '/'
        if not wait_until(lambda: all(
                f['name'].startswith(prefix) for f in qb_torrent_files(hash_))):
            raise RuntimeError("rinomina della cartella non confermata")
    if not same_path(save_path, plan.location):
        qb_post("/api/v2/torrents/setLocation",
                {"hashes": hash_, "location": plan.location})
        stable = [0]

        def moved():
            info = qb_torrent_info(hash_)
            ok = (bool(info)
                  and same_path(info.get('save_path', ''), plan.location)
                  and info.get('state') != 'moving')
            stable[0] = stable[0] + 1 if ok else 0
            return stable[0] >= QB_STABLE_POLLS

        if not wait_until(moved):
            raise RuntimeError("spostamento del torrent non confermato")


def process_torrent(t, dry_run):
    """Ritorna True se il torrent viene (o verrebbe) spostato."""
    content = t.get('content_path', '').rstrip('/')
    hash_ = t['hash']
    save_path = t['save_path'].rstrip('/')
    if not content:
        return False

    is_film = is_within(save_path, FILM_DIR) or is_within(content, FILM_DIR)
    is_serie = is_within(save_path, SERIE_DIR) or is_within(content, SERIE_DIR)
    if not is_film and not is_serie:
        return False

    try:
        names = sorted(f['name'] for f in qb_torrent_files(hash_))
    except QB_ERRORS as e:
        print(f"❌ Elenco file non leggibile ({t.get('name', hash_)}): {e}")
        return False
    if not any(is_video_file(n) for n in names):
        return False

    # Stesso nome e stessa pulizia di tmdb_prepare.py: stessa cartella.
    torrent_name = t.get('name') or os.path.basename(content)
    title_clean = clean_title(torrent_name, is_serie)
    year = extract_year(torrent_name)
    media = 'tv' if is_serie else 'movie'

    tmdb_title, tmdb_year = search_tmdb(title_clean, year, media)
    if not tmdb_title:
        # Nessun fallback: meglio non toccarlo che creare una cartella doppia.
        print(f"⏸️  Titolo non trovato su TMDB, lasciato com'è: {torrent_name}")
        return False

    folder_name = safe_name(tmdb_title)
    if not is_serie and tmdb_year:
        folder_name = f"{folder_name} ({tmdb_year})"
    base_dir = FILM_DIR if is_film else SERIE_DIR
    folder_name = find_existing_folder(base_dir, folder_name, media) or folder_name
    source = "TMDB"
    plan = plan_relocation(names, save_path, base_dir, folder_name)

    if plan.already_ok:
        print(f"⏭️  già OK: {folder_name}")
        return False

    print(f"{'🎬' if is_film else '📺'} [{source}] {folder_name}")
    print(f"   DA: {os.path.join(save_path, plan.root) if plan.root else save_path}"
          f"  ({len(names)} file)")
    print(f"   A:  {plan.dst_dir}")
    print()

    conflicts = find_conflicts(names, save_path, plan)
    if conflicts:
        print(f"⚠️  Esiste già, salto: {conflicts[0]}")
        return False

    if not dry_run:
        try:
            apply_plan(hash_, save_path, plan)
            cleanup_origin(save_path, plan)
        except QB_ERRORS as e:
            print(f"❌ Spostamento fallito ({folder_name}): {e}")
            return False
    return True


def check_token():
    if TMDB_TOKEN == "IL_TUO_TMDB_READ_ACCESS_TOKEN":
        print("❌ TMDB_TOKEN non configurato.")
        print("   Ottieni il token su: https://www.themoviedb.org/settings/api")
        print("   Poi impostalo nel file o con: export TMDB_TOKEN=\"eyJ...\"")
        return False
    if re.fullmatch(r'[0-9a-fA-F]{32}', TMDB_TOKEN):
        print("❌ TMDB_TOKEN e' una 'API Key' (v3): TMDB risponderebbe 401 a ogni ricerca.")
        print("   Serve l'API Read Access Token (quello LUNGO che inizia con 'eyJ').")
        print("   Lo trovi su: https://www.themoviedb.org/settings/api → 'API Read Access Token'")
        return False
    return True


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    dry_run = "--ok" not in argv
    hash_filter = None
    if "--hash" in argv:
        idx = argv.index("--hash")
        if idx + 1 < len(argv):
            hash_filter = argv[idx + 1].lower()

    if not check_token():
        return 1

    qb_login()
    torrents_path = "/api/v2/torrents/info"
    if hash_filter:
        torrents_path += '?' + urllib.parse.urlencode({'hashes': hash_filter})
    torrents = qb_get_json(torrents_path)

    if hash_filter:
        torrents = [t for t in torrents if t.get('hash', '').lower() == hash_filter]
        if not torrents:
            print(f"❌ Nessun torrent trovato con hash {hash_filter}")
            return 1

    mode = '[DRY RUN - aggiungi --ok per eseguire]' if dry_run else '[ESECUZIONE REALE]'
    scope = f'solo hash {hash_filter}' if hash_filter else 'tutti i torrent'
    print(f"{mode} — {scope}\n")

    moved = sum(1 for t in torrents if process_torrent(t, dry_run))
    print(f"✅ {moved} torrent {'da spostare' if dry_run else 'spostati'}")
    if not dry_run:
        try:
            cleanup_library(qb_get_json("/api/v2/torrents/info"))
        except QB_ERRORS as e:
            print(f"⚠️  Pulizia saltata, elenco torrent non disponibile: {e}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
