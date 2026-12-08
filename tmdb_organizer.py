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
# CONFIGURAZIONE:
#   1. Imposta QB_URL con l'indirizzo della tua Web UI qBittorrent
#      Se la Web UI richiede credenziali: export QB_USER="utente" QB_PASS="password"
#   2. Imposta TMDB_TOKEN con il tuo "API Read Access Token" da
#      themoviedb.org/settings/api: e' quello LUNGO che inizia con "eyJ".
#      NON usare la "API Key" corta (32 caratteri): non funziona.
#      In alternativa esportalo come variabile d'ambiente: export TMDB_TOKEN="eyJ..."
#   3. Imposta FILM_DIR e SERIE_DIR con i percorsi delle tue cartelle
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
#   torrent. Poi rimuove le cartelle d'origine rimaste vuote.
#
# Richiede solo Python 3.8+ — nessun pacchetto esterno.
#
import re, os, urllib.parse, urllib.request, urllib.error, http.cookiejar, json, sys, time
from dataclasses import dataclass
from typing import Optional

# ── CONFIGURAZIONE ────────────────────────────────────────────────────────────
QB_URL     = "http://localhost:8080".rstrip("/") # URL Web UI qBittorrent
QB_USER    = os.environ.get("QB_USER", "")    # vuoto se la Web UI non richiede login
QB_PASS    = os.environ.get("QB_PASS", "")
TMDB_TOKEN = os.environ.get("TMDB_TOKEN", "IL_TUO_TMDB_READ_ACCESS_TOKEN")
FILM_DIR   = "/percorso/alla/tua/cartella/FILM"   # es. /mnt/Download/FILM
SERIE_DIR  = "/percorso/alla/tua/cartella/SERIE"  # es. /mnt/Download/SERIE
# ─────────────────────────────────────────────────────────────────────────────

VIDEO_EXTS = ('.mkv', '.mp4', '.avi')
# File di metadati del sistema operativo: non contano come contenuto.
OS_JUNK_FILES = frozenset({'.ds_store', 'thumbs.db', 'desktop.ini'})
# Le API accettano i comandi prima che le operazioni siano completate.
QB_STATE_TIMEOUT = 120
QB_POLL_INTERVAL = 1
QB_STABLE_POLLS = 3

def safe_name(name):
    return re.sub(r'[<>:"/\\|?*]', ' -', name).strip()

def strip_release_group(name):
    # [Group] o (Group) all'inizio del nome; deve contenere almeno una lettera
    # per non mangiare titoli come "(500).Days.of.Summer"
    name = re.sub(r'^\s*[\[\(](?=[^\]\)]*[A-Za-z])[^\]\)]{1,40}[\]\)]\s*[-_. ]*', '', name)
    # blocchi tra parentesi quadre ovunque nel nome (es. [ITA], [x265-Grp])
    name = re.sub(r'\[[^\]]{1,40}\]', ' ', name)
    return name

def clean_title(filename, is_serie):
    name = re.sub(r'\.(mkv|avi|mp4)$', '', filename, flags=re.IGNORECASE)
    name = strip_release_group(name)
    if is_serie:
        m = re.search(r'[Ss]\d+[Ee]\d+', name)
        if m: name = name[:m.start()]
    else:
        # Usa l'ULTIMO anno trovato: gestisce titoli che contengono un anno
        # (es. "Blade.Runner.2049.2017..." -> tronca a "Blade Runner 2049").
        years = list(re.finditer(r'(?<=[\. \(])(19|20)\d{2}(?=[\. \)\-]|$)', name))
        if years:
            name = name[:years[-1].start()]
    # tag di qualita': utili anche per le serie senza SxxExx nel nome
    name = re.sub(r'[\. ](2160p|1080p|720p|BluRay|WEB-DL|WEBRip|HDTV|UHDrip|x26[45]|HEVC|REMUX).*',
                  '', name, flags=re.IGNORECASE)
    # residui a fine nome dopo il troncamento (es. "Nuremberg.(" da "Nuremberg.(2025)")
    name = re.sub(r'[\s.\-_\(\[]+$', '', name)
    # suffisso "-GROUP" tipico delle release (es. Titolo.2024-RARBG); solo su
    # nomi scene-style con punti, per non troncare titoli come "Spider-Man"
    if '.' in name:
        name = re.sub(r'-[A-Za-z0-9]{2,20}$', '', name)
    return re.sub(r'\s{2,}', ' ', name.replace('.', ' ')).strip(' -_')

def extract_year(name):
    # Ultimo anno nel nome = anno di uscita (il primo puo' far parte del titolo)
    years = re.findall(r'(?:19|20)\d{2}', name)
    return years[-1] if years else None

def is_within(path, base):
    path, base = os.path.normpath(path), os.path.normpath(base)
    return path == base or path.startswith(base + os.sep)

def search_tmdb(title, year=None, media='movie', retries=2):
    base = f"https://api.themoviedb.org/3/search/{media}"
    params = {'query': title, 'language': 'it-IT'}
    if year: params['year' if media == 'movie' else 'first_air_date_year'] = year
    url = base + '?' + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={'Authorization': f'Bearer {TMDB_TOKEN}'})
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=8) as r:
                data = json.load(r)
            results = data.get('results', [])
            if results:
                res = results[0]
                name = res.get('title') or res.get('name')
                year_out = (res.get('release_date','') or res.get('first_air_date',''))[:4]
                return name, year_out
            return None, None
        except Exception as e:
            if attempt < retries - 1:
                time.sleep(2)
                continue
            print(f"⚠️  Ricerca TMDB fallita ({e}) — uso il nome file come fallback")
    return None, None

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
    with _opener.open(req, timeout=10) as r:
        return r.read().decode()

def qb_get_json(path):
    with _opener.open(build_qb_request(path), timeout=10) as r:
        return json.load(r)

def qb_get_text(path):
    with _opener.open(build_qb_request(path), timeout=10) as r:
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


def same_path(a, b):
    return os.path.normpath(a) == os.path.normpath(b)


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


def prune_empty_tree(path, protected, descend=True):
    """Rimuove path se contiene solo cartelle vuote e file di metadati.

    Non rimuove mai le cartelle protette, i symlink o file reali. Con
    descend=False le sottocartelle contano come contenuto.
    """
    if (os.path.islink(path) or not os.path.isdir(path)
            or any(same_path(path, p) for p in protected)):
        return False
    removable = True
    for name in os.listdir(path):
        full = os.path.join(path, name)
        if os.path.isdir(full) and not os.path.islink(full):
            if not (descend and prune_empty_tree(full, protected)):
                removable = False
        elif not (os.path.isfile(full) and not os.path.islink(full)
                  and name.lower() in OS_JUNK_FILES):
            removable = False
    if not removable:
        return False
    for name in os.listdir(path):
        os.remove(os.path.join(path, name))
    os.rmdir(path)
    return True


def cleanup_origin(save_path, plan):
    """Rimuove le cartelle d'origine svuotate dallo spostamento."""
    if not (is_within(save_path, FILM_DIR) or is_within(save_path, SERIE_DIR)):
        return
    protected = [FILM_DIR, SERIE_DIR, plan.dst_dir, plan.location]
    for sub in (plan.root, plan.rename_to):
        if sub:
            prune_empty_tree(os.path.join(save_path, sub), protected)
    prune_empty_tree(save_path, protected, descend=False)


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
    videos = [n for n in names if n.lower().endswith(VIDEO_EXTS)]
    if not videos:
        return False

    first = os.path.basename(videos[0])
    title_clean = clean_title(first, is_serie)
    year = extract_year(first) if not is_serie else None
    media = 'tv' if is_serie else 'movie'

    tmdb_title, tmdb_year = search_tmdb(title_clean, year, media)

    if tmdb_title:
        folder_name = safe_name(tmdb_title)
        if not is_serie and tmdb_year:
            folder_name = f"{folder_name} ({tmdb_year})"
        source = "TMDB"
    else:
        folder_name = safe_name(title_clean)
        if not is_serie and year:
            folder_name = f"{folder_name} ({year})"
        source = "FALLBACK"

    base_dir = FILM_DIR if is_film else SERIE_DIR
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
    return 0


if __name__ == '__main__':
    sys.exit(main())
