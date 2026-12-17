#!/usr/bin/env python3
#
# SCRIPT DI PREPARAZIONE - Eseguito PRIMA del download
#
# Imposta il percorso corretto basato su TMDB prima che qBittorrent inizi a
# scaricare. Se il torrent entra in INBOX_DIR, riconosce automaticamente film
# e serie; FILM_DIR e SERIE_DIR restano selezionabili manualmente.
#
# QBITTORRENT - "Run external program on torrent added":
#   python3 /percorso/tmdb_prepare.py --hash %I
#
# CONSIGLIATO: abilita "Non avviare automaticamente i download" in qBittorrent.
# Lo script avvia il torrent solo dopo aver impostato la destinazione finale.
# Se TMDB non trova il titolo il torrent resta in pausa (nessun fallback).
# A ogni avvio rimuove da FILM_DIR/SERIE_DIR le cartelle rimaste senza video.
#
# Richiede solo Python 3.8+ - nessun pacchetto esterno.
#
import http.cookiejar
import json
import os
import re
import shutil
import stat
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass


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


@dataclass(frozen=True)
class Classification:
    media: str
    folder_name: str
    source: str


def route_for_path(save_path):
    if is_within(save_path, FILM_DIR):
        return 'movie'
    if is_within(save_path, SERIE_DIR):
        return 'tv'
    if same_path(save_path, INBOX_DIR):
        return 'auto'
    return 'skip'


def select_tmdb_multi_result(results, year=None):
    return pick_tmdb_result(
        [r for r in results if r.get('media_type') in ('movie', 'tv')], year)


def search_tmdb_multi(title, year=None, retries=None):
    params = {
        'query': title,
        'language': TMDB_LANGUAGE,
        'include_adult': 'false',
    }
    retries = TMDB_RETRIES if retries is None else retries
    for attempt in range(retries):
        try:
            results = _tmdb_get('/search/multi', params).get('results', [])
            result = select_tmdb_multi_result(results, year)
            if not result:
                return None, None, None
            media = result['media_type']
            title_out = result.get('title') or result.get('name')
            return media, title_out, result_year(result)
        except Exception as error:
            if attempt < retries - 1:
                time.sleep(TMDB_RETRY_DELAY)
                continue
            print(f"ATTENZIONE Ricerca TMDB combinata fallita ({error})")
    return None, None, None


def _folder_name(media, title, year):
    folder = safe_name(title)
    if media == 'movie' and year:
        folder = f"{folder} ({year})"
    return folder


def classify_torrent(name, route, specific_search=None, multi_search=None):
    specific_search = specific_search or search_tmdb
    multi_search = multi_search or search_tmdb_multi
    year = extract_year(name)

    if route == 'auto' and not has_series_marker(name):
        title_clean = clean_title(name, False)
        media, tmdb_title, tmdb_year = multi_search(title_clean, year)
        if not media or not tmdb_title:
            return None
        return Classification(
            media,
            _folder_name(media, tmdb_title, tmdb_year),
            'TMDB-AUTO')

    media = 'tv' if route == 'tv' or route == 'auto' else 'movie'
    title_clean = clean_title(name, media == 'tv')
    tmdb_title, tmdb_year = specific_search(title_clean, year, media)
    if not tmdb_title:
        return None  # nessun fallback: niente cartelle col nome del file
    return Classification(
        media,
        _folder_name(media, tmdb_title, tmdb_year),
        'TMDB')


_cookie_jar = http.cookiejar.CookieJar()
_opener = urllib.request.build_opener(
    urllib.request.HTTPCookieProcessor(_cookie_jar))


def build_qb_request(path, data=None):
    headers = {'Referer': QB_URL}
    encoded = None
    if data is not None:
        encoded = urllib.parse.urlencode(data).encode()
        headers['Content-Type'] = 'application/x-www-form-urlencoded'
    return urllib.request.Request(QB_URL + path, data=encoded, headers=headers)


def qb_post(path, data):
    with _opener.open(build_qb_request(path, data), timeout=QB_HTTP_TIMEOUT) as response:
        return response.read().decode()


def qb_get_text(path):
    with _opener.open(build_qb_request(path), timeout=QB_HTTP_TIMEOUT) as response:
        return response.read().decode()


def qb_get_json(path):
    with _opener.open(build_qb_request(path), timeout=QB_HTTP_TIMEOUT) as response:
        return json.load(response)


def qb_login():
    body = qb_post(
        "/api/v2/auth/login",
        {"username": QB_USER, "password": QB_PASS})
    if body.strip() == "Ok." or any(c.name == 'SID' for c in _cookie_jar):
        return
    try:
        qb_get_json("/api/v2/torrents/info?limit=1")
        return
    except Exception as error:
        raise RuntimeError(
            "Login Web UI fallito: controlla QB_USER/QB_PASS o il bypass localhost"
        ) from error


def qb_versions():
    return (
        qb_get_text("/api/v2/app/version").strip(),
        qb_get_text("/api/v2/app/webapiVersion").strip(),
    )


def qb_major_version(version):
    match = re.search(r'\d+', version)
    if not match:
        raise ValueError(f"Versione qBittorrent non riconosciuta: {version!r}")
    return int(match.group())


def qb_pause(hash_, app_version):
    method = 'stop' if qb_major_version(app_version) >= 5 else 'pause'
    qb_post(f"/api/v2/torrents/{method}", {"hashes": hash_})
    wait_torrent_stopped(hash_)


def qb_start(hash_, app_version):
    method = 'start' if qb_major_version(app_version) >= 5 else 'resume'
    qb_post(f"/api/v2/torrents/{method}", {"hashes": hash_})


def get_torrent_by_hash(hash_, attempts=None):
    query = urllib.parse.urlencode({'hashes': hash_})
    path = "/api/v2/torrents/info?" + query
    attempts = QB_LOOKUP_ATTEMPTS if attempts is None else attempts
    for attempt in range(attempts):
        torrents = qb_get_json(path)
        torrent = next(
            (item for item in torrents
             if item.get('hash', '').lower() == hash_.lower()),
            None)
        if torrent:
            return torrent
        if attempt < attempts - 1:
            time.sleep(QB_POLL_INTERVAL)
    return None


def wait_torrent_stopped(hash_, expected_path=None):
    """Attende arresto e percorso confermati in piu' letture consecutive.

    Non basta HTTP 200: setLocation puo' aver solo accodato lo spostamento.
    save_path e' la destinazione configurata; download_path puo' invece
    essere una cartella temporanea e non va confrontata con expected_path.
    """
    deadline = time.monotonic() + QB_STATE_TIMEOUT
    stopped_states = {'pausedDL', 'pausedUP', 'stoppedDL', 'stoppedUP'}
    stable = 0
    last_state = 'sconosciuto'
    last_path = ''
    while time.monotonic() < deadline:
        torrent = get_torrent_by_hash(hash_, attempts=1)
        if torrent is None:
            raise RuntimeError('torrent non piu\' presente in qBittorrent')
        last_state = torrent.get('state', '')
        last_path = torrent.get('save_path', '')
        if last_state in {'error', 'missingFiles', 'unknown'}:
            raise RuntimeError(f'qBittorrent segnala lo stato {last_state}')
        path_ok = expected_path is None or same_path(last_path, expected_path)
        if last_state in stopped_states and path_ok:
            stable += 1
            if stable >= QB_STABLE_POLLS:
                return torrent
        else:
            stable = 0
        time.sleep(QB_POLL_INTERVAL)
    raise RuntimeError(
        f'attesa qBittorrent scaduta dopo {QB_STATE_TIMEOUT}s '
        f'(stato={last_state}, percorso={last_path!r}); '
        'nessun comando di avvio inviato')


def _http_error_detail(error):
    labels = {
        400: "percorso di destinazione vuoto",
        403: "qBittorrent non puo' scrivere nella destinazione",
        409: "qBittorrent non riesce a creare o usare la destinazione",
    }
    try:
        body = error.read().decode(errors='replace').strip()
    except Exception:
        body = ''
    detail = labels.get(error.code, str(error.reason))
    return f"HTTP {error.code}: {detail}" + (f" ({body})" if body else '')


def qb_torrent_files(hash_):
    return qb_get_json("/api/v2/torrents/files?" +
                       urllib.parse.urlencode({'hash': hash_}))


def find_destination_conflicts(names, dst_dir):
    """File gia' presenti in dst_dir che lo spostamento sovrascriverebbe.

    Controlla sia il nome finale sia il residuo incompleto ".!qB".
    """
    conflicts = []
    for name in names:
        target = os.path.join(dst_dir, *name.split('/'))
        conflicts.extend(
            path for path in (target, target + '.!qB')
            if os.path.exists(path))
    return conflicts


def destination_conflict(hash_, dst_dir):
    """Primo file che bloccherebbe lo spostamento, None se la via e' libera.

    Se l'elenco file non e' leggibile (es. magnet senza metadati) non c'e'
    nulla da confrontare: avvisa e lascia procedere.
    """
    try:
        names = [f['name'] for f in qb_torrent_files(hash_)]
    except (urllib.error.URLError, OSError, ValueError, KeyError) as error:
        print(f"ATTENZIONE Elenco file non leggibile, conflitti non verificati: {error}")
        return None
    conflicts = find_destination_conflicts(names, dst_dir)
    return conflicts[0] if conflicts else None


def relocate_torrent(hash_, dst_dir, app_version, start_after_set=True):
    try:
        torrent = wait_torrent_stopped(hash_)
    except (urllib.error.URLError, OSError, RuntimeError, ValueError) as error:
        print(f"ERRORE Verifica arresto torrent fallita: {error}")
        return False

    # setLocation sovrascrive: non spostare sopra file gia' presenti.
    if not same_path(torrent.get('save_path', ''), dst_dir):
        conflict = destination_conflict(hash_, dst_dir)
        if conflict:
            print(f"ERRORE Esiste gia' nella destinazione, torrent non spostato: {conflict}")
            return False

    try:
        os.makedirs(dst_dir, exist_ok=True)
        if not os.path.isdir(dst_dir) or not os.access(dst_dir, os.W_OK):
            raise OSError("la destinazione non e' una cartella scrivibile")
    except OSError as error:
        print(f"ERRORE Creazione destinazione fallita: {error}")
        return False

    try:
        # Evita un nuovo spostamento se la destinazione e' gia' corretta.
        if not same_path(torrent.get('save_path', ''), dst_dir):
            qb_post(
                "/api/v2/torrents/setLocation",
                {"hashes": hash_, "location": dst_dir})
        wait_torrent_stopped(hash_, expected_path=dst_dir)
    except urllib.error.HTTPError as error:
        print(f"ERRORE setLocation fallito: {_http_error_detail(error)}")
        return False
    except (urllib.error.URLError, OSError, RuntimeError, ValueError) as error:
        print(f"ERRORE Destinazione non confermata: {error}")
        return False

    if start_after_set:
        try:
            qb_start(hash_, app_version)
        except (urllib.error.URLError, OSError, ValueError) as error:
            print(f"ERRORE Avvio torrent fallito: {error}")
            return False
    return True


def cleanup_folders():
    """Pulizia della libreria; salta se qBittorrent non elenca i torrent."""
    try:
        torrents = qb_get_json("/api/v2/torrents/info")
    except (urllib.error.URLError, OSError, ValueError) as error:
        print(f"ATTENZIONE Pulizia saltata, elenco torrent non disponibile: {error}")
        return
    cleanup_library(torrents)


def parse_hash(argv):
    if "--hash" not in argv:
        raise ValueError("Uso: python3 tmdb_prepare.py --hash <hash>")
    index = argv.index("--hash")
    if index + 1 >= len(argv) or not argv[index + 1].strip():
        raise ValueError("Uso: python3 tmdb_prepare.py --hash <hash>")
    return argv[index + 1].lower()


def validate_config():
    if TMDB_TOKEN == "IL_TUO_TMDB_READ_ACCESS_TOKEN":
        raise ValueError("TMDB_TOKEN non configurato")
    if re.fullmatch(r'[0-9a-fA-F]{32}', TMDB_TOKEN):
        raise ValueError(
            "TMDB_TOKEN e' una API Key v3; serve l'API Read Access Token")


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    try:
        hash_ = parse_hash(argv)
        validate_config()
    except ValueError as error:
        print(f"ERRORE {error}")
        return 1

    try:
        qb_login()
        app_version, webapi_version = qb_versions()
        torrent = get_torrent_by_hash(hash_)
    except (urllib.error.URLError, OSError, RuntimeError, ValueError) as error:
        print(f"ERRORE qBittorrent non raggiungibile su {QB_URL}: {error}")
        return 1

    if not torrent:
        print(f"ERRORE Torrent {hash_} non trovato")
        return 1

    name = torrent['name']
    save_path = torrent['save_path'].rstrip('/')
    route = route_for_path(save_path)

    if route != 'skip':
        try:
            qb_pause(hash_, app_version)
        except (urllib.error.URLError, OSError, RuntimeError, ValueError) as error:
            print(f"ERRORE Impossibile mettere in pausa il torrent: {error}")
            return 1

    cleanup_folders()

    if route == 'skip':
        print(f"SKIP Ignorato (fuori da INBOX/FILM/SERIE): {name}")
        return 0

    classification = classify_torrent(name, route)
    if not classification:
        print(f"IN ATTESA Titolo non trovato su TMDB: {name}")
        print(f"   Torrent lasciato in pausa: {save_path}")
        return 0

    base_dir = FILM_DIR if classification.media == 'movie' else SERIE_DIR
    folder_name = find_existing_folder(
        base_dir, classification.folder_name, classification.media
    ) or classification.folder_name
    dst_dir = os.path.join(base_dir, folder_name)
    if not relocate_torrent(
            hash_, dst_dir, app_version, start_after_set=START_AFTER_SET):
        print("   Torrent lasciato in pausa per evitare il download nel percorso errato")
        return 1

    print(
        f"OK [{classification.source}] "
        f"{'FILM' if classification.media == 'movie' else 'SERIE'}: "
        f"{folder_name}")
    print(f"   Percorso impostato: {dst_dir}")
    print(f"   qBittorrent {app_version} / WebAPI {webapi_version}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
