"""Datasheet Library: simpan satu PDF bagi setiap family datasheet dalam repo GitHub private.

Streamlit Secrets:
    DATASHEET_LIBRARY_REPO  = "owner/datasheet-library"     # repo private, BERASINGAN dari repo app
    DATASHEET_LIBRARY_TOKEN = "github_pat_..."              # fine-grained token: repo itu sahaja, Contents = Read and write

Susunan repo:
    index.json                              senarai family, pattern MPN, revision, last checked
    datasheets/<family id>/<nama fail>.pdf  semua revision disimpan (tiada yang dipadam)
    dms/info.json, dms/<tarikh>_<hash>.xlsx DMS export terkini (digunakan oleh dms_lookup.py)

Yang dikongsi hanya PDF. Nilai (resistance, power, TCR ...) tetap diekstrak untuk setiap MPN.
"""
import base64
import hashlib
import io
import json
import re
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from datetime import date, datetime, timedelta, timezone

import PyPDF2
import streamlit as st

API = "https://api.github.com"
STALE_DAYS = 90                 # lebih lama dari ini = minta semak semula di laman manufacturer
MAX_PDF_MB = 40
SGT = timezone(timedelta(hours=8))

_V = r"[0-9RKM]+"               # kod value, cth. 51K, 2R2, 100K

# --- FAMILY YANG SUDAH DIKENALI (dari masterlist) -------------------------------------------------
# id: manufacturer, family, regex MPN penuh, link rasmi, kata kunci yang mesti ada dalam PDF, contoh MPN
SEEDS = {
    "yageo-rc_l": ("Yageo", "RC_L",
        rf"RC(0075|0100|0201|0402|0603|0805|1206|1210|1218|2010|2512)[BDFJ][RKS]-?(07|10|13|7W|7D|7N|3W){_V}L",
        "", ["RC_L"], ["RC0402FR-0751KL", "RC2010JK-070RL"]),
    "yageo-rt": ("Yageo", "RT",
        rf"RT(0100|0201|0402|0603|0805|1206|1210|2010|2512)[LPWBCDF][RK][A-E](07|10|13){_V}L",
        "", ["RT SERIES", "SERIES RT", "RT0603"], ["RT0603BRD07510KL"]),
    "yageo-pe_l": ("Yageo", "PE_L",
        rf"PE(0100|0201|0402|0603|0805|1206|2010|2512|2817|4527)[BDFJ][RK][A-Z][0-9][0-9A-Z]{_V}L",
        "", ["PE_L"], ["PE2010FKE7W0R01L"]),
    "yageo-mf0": ("Yageo", "MF0",
        rf"MF0(204|207)[A-Z]{{3}}[0-9]{{2}}-{_V}",
        "", ["MF0207", "MF0204"], ["MF0207FTE52-10K"]),
    "vishay-crcw-e3": ("Vishay", "D/CRCW e3",
        r"CRCW(0402|0603|0805|1206|1210|1218|2010|2512)[0-9RKM]{4}[FJZ][KNS0]E[A-K]",
        "https://www.vishay.com/product/20035", ["CRCW E3", "20035"], ["CRCW0603324KFKEA"]),
    "vishay-crcw-hp": ("Vishay", "CRCW-HP e3",
        r"CRCW(0402|0603|0805|1206|1210|1218|2010|2512)[0-9RKM]{4}[DFJZ][KNS0]E[A-K]HP",
        "https://www.vishay.com/doc?20043", ["CRCW-HP", "20043"], ["CRCW1206390RFKEAHP"]),
    "vishay-mc-precision": ("Vishay", "MCS MCT MCU MCA Precision",
        r"(MCS0402|MCT0603|MCU0805|MCA1206)0[A-Z][0-9]{4}[BC](P1|P5|PW|E0|E1|E5)00",
        "https://www.vishay.com/product/28700", ["28700"], ["MCT06030E2210BP100"]),
    "vishay-melf": ("Vishay", "MMU MMA MMB",
        r"(MMU0102|MMA0204|MMB0207)0[A-Z][0-9]{4}[A-Z]B[0-9L]00",
        "https://www.vishay.com/product/28963", ["28963", "28713", "28714"], ["MMB02070C1009FB200"]),
    "vishay-mbx-professional": ("Vishay", "MBA MBB MBE Professional",
        r"(MBA0204|MBB0207|MBE0414)[0V][A-Z][0-9]{4}[DFGJ][A-Z][0-9A-Z]00",
        "https://www.vishay.com/product/28766", ["28766"], ["MBB02070C1219FC100"]),
    "vishay-wsl-18": ("Vishay", "WSL-18 High Power",
        r"WSL(0603|0805|1206|2010|2512|2816)(R[0-9]{4}|[0-9]L[0-9]{3})[DFJ]E[AK]18",
        "https://www.vishay.com/doc?31057", ["31057"], ["WSL2010R0150FEA18"]),
    "panasonic-erj-p": ("Panasonic", "ERJ-P Anti-Surge",
        r"ERJ(PA2|PA3|P03|P06|P08|PM8|P14)[DFJ][0-9R]{3,4}[VXU]",
        "", ["ERJPA3", "ERJP06", "ERJ PA2", "ERJ P03"], ["ERJPA3F4870V"]),
    "bourns-cat-cay16": ("Bourns", "CAT16 CAY16",
        r"CA[TY]16-[0-9R]{3,4}[FJ][248]LF",
        "", ["CAT16", "CAY16"], ["CAT16-330J4LF"]),
    "te-3540": ("TE Connectivity", "3540",
        rf"3540{_V}[FJ]T",
        "", ["3540"], ["354015RJT"]),
    "littelfuse-wjc": ("Littelfuse", "WJC",
        r"WJC(0201|0402|0603|0805|1206)LJUMPF[KN]R",
        "https://www.littelfuse.com/products/capacitors-inductors-resistors/resistors/current-sensing-resistors/surface-mount-high-current-jumpers/wjc",
        ["WJC"], ["WJC0603LJUMPFNR"]),
    "littelfuse-2016l": ("Littelfuse", "2016L",
        r"2016L[0-9]{3}(/[0-9]{2})?[DMP]R(HF)?",
        "https://www.littelfuse.com/products/resettable-ptcs/surface-mount/2016l.aspx", ["2016L"], ["2016L075/60MR"]),
}


class LibraryError(Exception):
    """Mesej yang selamat dipaparkan kepada pengguna."""


# === MPN -> FAMILY ================================================================================
def norm_mpn(mpn):
    """Huruf besar, tiada ruang, tiada '_' di hujung (penanda duplicate dalam DMS)."""
    return re.sub(r"\s+", "", str(mpn or "")).upper().rstrip("_")


def wildcard_to_regex(pattern):
    """'*' = apa-apa aksara, '?' = satu aksara; selain itu dibaca bulat-bulat."""
    return "".join(".*" if c == "*" else "." if c == "?" else re.escape(c) for c in norm_mpn(pattern))


def all_families(index):
    """Family terbina + family yang disimpan dalam index."""
    fams = {}
    for fid, (man, fam, rx, url, words, ex) in SEEDS.items():
        fams[fid] = {"manufacturer": man, "family": fam, "regex": rx, "patterns": [], "url": url,
                     "keywords": words, "examples": ex, "revisions": [], "last_checked": None}
    for fid, saved in (index or {}).get("families", {}).items():
        base = fams.setdefault(fid, {"regex": None, "keywords": [], "examples": []})
        base.update({k: v for k, v in saved.items() if k != "examples" and v not in ("", None)})
        base.setdefault("patterns", []), base.setdefault("revisions", [])
        base.setdefault("url", ""), base.setdefault("last_checked", None)
        base["examples"] = list(dict.fromkeys(base["examples"] + saved.get("examples", [])))
    return fams


def find_family(mpn, index):
    """Family id untuk MPN (None jika tiada). Pattern paling spesifik menang."""
    mpn = norm_mpn(mpn)
    if not mpn:
        return None
    hits = []
    for fid, f in all_families(index).items():
        for p in f["patterns"]:
            if re.fullmatch(wildcard_to_regex(p), mpn):
                exact = not re.search(r"[*?]", p)
                hits.append((2 if exact else 0, len(re.sub(r"[*?]", "", p)), fid))
        if f["regex"] and re.fullmatch(f["regex"], mpn):
            hits.append((1, 0, fid))        # regex terbina lebih ketat daripada wildcard
    return max(hits)[2] if hits else None


def check_pattern(pattern, mpn, index):
    """None jika pattern selamat disimpan; jika tidak, sebabnya."""
    p = norm_mpn(pattern)
    if not p:
        return "Enter an MPN pattern."
    if not re.fullmatch(wildcard_to_regex(p), norm_mpn(mpn)):
        return f"The pattern does not match this MPN ({norm_mpn(mpn)})."
    if re.search(r"[*?]", p) and len(re.split(r"[*?]", p)[0]) < 4:
        return "The pattern is too broad: start it with at least 4 fixed characters."
    for f in all_families(index).values():
        for ex in f["examples"]:
            if re.fullmatch(wildcard_to_regex(p), norm_mpn(ex)):
                return f"The pattern also matches {ex}, which belongs to {f['manufacturer']} {f['family']}. Make it more specific."
    return None


# === BACA PDF: teks, revision, semakan family =====================================================
@st.cache_data(show_spinner=False, max_entries=20)
def pdf_head_text(data, pages=4):
    try:
        reader = PyPDF2.PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            reader.decrypt("")
        return "\n".join((p.extract_text() or "") for p in reader.pages[:pages])
    except Exception:
        return ""


_MONTH = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*"
_DATE = rf"(?:{_MONTH}\.?\s*\d{{1,2}},?\s*\d{{4}}|\d{{1,2}}[-. ]{_MONTH}[-. ]\d{{2,4}}|\d{{1,2}}/\d{{1,2}}/\d{{2,4}}|\d{{4}}-\d{{2}}-\d{{2}})"


def guess_revision(text):
    """(revision, tarikh) cadangan dari teks PDF; '' jika tidak jumpa. Pengguna tetap sahkan."""
    def top(found):
        return Counter(found).most_common(1)[0][0] if found else ""
    # Yageo: "Nov. 14, 2025   V.14"
    m = re.findall(rf"({_DATE})\s+V\.\s?(\d+)\b", text)
    if m:
        d, v = top(m)
        return f"V.{v}", re.sub(r"\s+", " ", d)
    # Vishay "Revision: 27-Oct-2020", Littelfuse "Revised: GD. 05/17/23"
    d = top(re.findall(rf"Revis(?:ion|ed):?\s*(?:[A-Z]{{2}}\.\s*)?({_DATE})", text))
    if d:
        return d, d
    r = top(re.findall(r"\bRev(?:ision)?\.?\s*:?\s*([A-Z]?\d{1,3}(?:\.\d+)?|[A-Z])\b", text))
    return (f"Rev. {r}" if r else ""), top(re.findall(_DATE, text))


def pdf_matches(text, fam, mpn=""):
    """True jika teks PDF memang menyebut family ini. Teks kosong (PDF imbasan) = tidak dapat disahkan."""
    flat = re.sub(r"\s+", "", text).upper()
    words = fam.get("keywords") or [fam.get("family", ""), norm_mpn(mpn)[:6]]
    words = [re.sub(r"\s+", "", w).upper() for w in words]
    return any(len(w) >= 2 and w in flat for w in words)


# === GITHUB =======================================================================================
def _secret(name):
    try:
        return str(st.secrets[name]).strip()
    except Exception:
        return ""


def settings():
    return _secret("DATASHEET_LIBRARY_REPO"), _secret("DATASHEET_LIBRARY_TOKEN")


def _call(method, path, token, body=None, raw=False):
    """(status, data). 404 / 409 / 422 dipulangkan; ralat lain menjadi LibraryError."""
    req = urllib.request.Request(
        API + path, method=method, data=None if body is None else json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {token}", "User-Agent": "datasheet-analyzer",
                 "X-GitHub-Api-Version": "2022-11-28", "Content-Type": "application/json",
                 "Accept": "application/vnd.github.raw+json" if raw else "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            data = resp.read()
            return resp.status, data if raw else json.loads(data or b"{}")
    except urllib.error.HTTPError as e:
        if e.code in (404, 409, 422):
            return e.code, None
        if e.code == 401:
            raise LibraryError("GitHub rejected the token (expired or wrong).") from None
        if e.code == 403:
            raise LibraryError("The GitHub token has no write access (Contents: Read and write), or the rate limit was reached.") from None
        raise LibraryError(f"GitHub error {e.code}.") from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise LibraryError("GitHub cannot be reached right now.") from None


def _file_url(repo, path):
    return f"/repos/{repo}/contents/{urllib.parse.quote(path)}"


@st.cache_data(ttl=600, show_spinner=False)
def _check_repo(repo, _token):
    status, info = _call("GET", f"/repos/{repo}", _token)
    if status != 200:
        raise LibraryError(f"Repo {repo} was not found, or the token has no access to it.")
    if not info.get("private"):
        raise LibraryError(f"Repo {repo} is public. Make it private before using it as the library.")
    return True


def _read_index(repo, token):
    """(index, sha) terus dari GitHub, tanpa cache."""
    status, meta = _call("GET", _file_url(repo, "index.json"), token)
    if status == 404:
        return {"version": 1, "families": {}}, None
    if status != 200:
        raise LibraryError(f"index.json cannot be read (GitHub {status}).")
    try:
        index = json.loads(base64.b64decode(meta["content"]))
        assert isinstance(index["families"], dict)
        return index, meta["sha"]
    except Exception:
        raise LibraryError("index.json in the library repo is damaged. Restore it from its GitHub history.") from None


@st.cache_data(ttl=300, show_spinner=False)
def load_index(repo, _token):
    _check_repo(repo, _token)
    return _read_index(repo, _token)[0]


@st.cache_data(show_spinner=False, max_entries=20)
def fetch_pdf(repo, path, sha256, _token):
    status, data = _call("GET", _file_url(repo, path), _token, raw=True)
    if status != 200:
        raise LibraryError("The stored PDF is missing from the library repo.")
    if hashlib.sha256(data).hexdigest() != sha256:
        raise LibraryError("The stored PDF was changed outside the app. Upload the datasheet again.")
    return data


def _update_index(repo, token, change, message):
    """Baca index terkini -> ubah -> simpan. Cuba semula jika orang lain menyimpan serentak."""
    for _ in range(4):
        index, sha = _read_index(repo, token)
        change(index)
        body = {"message": message,
                "content": base64.b64encode(json.dumps(index, indent=2, ensure_ascii=False).encode()).decode()}
        if sha:
            body["sha"] = sha
        status, _res = _call("PUT", _file_url(repo, "index.json"), token, body)
        if status in (200, 201):
            load_index.clear()
            return
    raise LibraryError("The library is being updated by someone else. Try again.")


def _slug(text):
    text = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9._-]+", "_", text).strip("_.") or "x"


def new_family_id(manufacturer, family, pattern, digest, index):
    """PDF yang sama dengan family sedia ada -> sertai family itu. Jika tidak, id ikut pattern, supaya dua datasheet
    berlainan dengan nama siri yang sama (cth. Würth WE-PD, satu PDF setiap part) tidak bercampur."""
    for fid, f in index["families"].items():
        if f["revisions"] and f["revisions"][-1]["sha256"] == digest:
            return fid
    return f"{_slug(manufacturer)}-{_slug(family)}-{_slug(norm_mpn(pattern).replace('*', 'x').replace('?', 'x'))}".lower()


def today():
    return datetime.now(SGT).date().isoformat()


def save_revision(repo, token, fid, data, meta, original_name=""):
    """Simpan PDF dahulu, kemudian index (index tidak akan menunjuk ke fail yang tiada)."""
    _check_repo(repo, token)
    digest = hashlib.sha256(data).hexdigest()
    name = f"{_slug(meta['manufacturer'])}_{_slug(meta['family'])}_{_slug(meta['revision'])}"
    path = f"datasheets/{fid}/{name}_{digest[:8]}.pdf"
    label = f"{meta['manufacturer']} {meta['family']} {meta['revision']}"
    status, _res = _call("PUT", _file_url(repo, path), token,
                         {"message": f"Add {label}", "content": base64.b64encode(data).decode()})
    if status not in (200, 201):
        # 409 / 422: mungkin fail yang sama sudah ada (percubaan lepas terputus). Sahkan sebelum teruskan.
        there, old = _call("GET", _file_url(repo, path), token, raw=True)
        if there != 200 or hashlib.sha256(old).hexdigest() != digest:
            raise LibraryError("The PDF could not be saved. Try again.")

    def change(index):
        f = index["families"].setdefault(fid, {"patterns": [], "examples": [], "revisions": []})
        f["manufacturer"], f["family"] = meta["manufacturer"], meta["family"]
        if meta.get("url"):
            f["url"] = meta["url"]
        p = norm_mpn(meta.get("pattern"))
        if p and p not in f["patterns"]:
            f["patterns"].append(p)
        ex = norm_mpn(meta.get("mpn"))
        if ex and ex not in f["examples"] and len(f["examples"]) < 10:
            f["examples"].append(ex)
        f["revisions"] = [r for r in f["revisions"] if r["sha256"] != digest]
        f["revisions"].append({"revision": meta["revision"], "date": meta.get("date", ""), "path": path,
                               "sha256": digest, "file_name": f"{name}.pdf", "original_name": original_name,
                               "added": today()})
        f["last_checked"] = today()
    _update_index(repo, token, change, f"Index: {label}")


def mark_checked(repo, token, fid, url=""):
    def change(index):
        f = index["families"].get(fid)
        if not f:
            raise LibraryError("This family is no longer in the library.")
        f["last_checked"] = today()
        if url:
            f["url"] = url
    _update_index(repo, token, change, f"Checked: {fid}")


def is_stale(fam):
    try:
        return (date.fromisoformat(today()) - date.fromisoformat(fam["last_checked"])).days > STALE_DAYS
    except Exception:
        return True


# === DMS EXPORT (satu fail untuk seluruh app) =====================================================
def _read_json(repo, token, path):
    """(data, sha); (None, None) jika fail belum ada."""
    status, meta = _call("GET", _file_url(repo, path), token)
    if status == 404:
        return None, None
    try:
        return json.loads(base64.b64decode(meta["content"])), meta["sha"]
    except Exception:
        raise LibraryError(f"{path} in the library repo cannot be read.") from None


@st.cache_data(ttl=300, show_spinner=False)
def _dms_info(repo, _token):
    _check_repo(repo, _token)
    return _read_json(repo, _token, "dms/info.json")[0]


def dms_info():
    """Maklumat DMS export yang tersimpan: file_name, saved, rows, path, sha256. None jika tiada / library belum diset."""
    repo, token = settings()
    return _dms_info(repo, token) if repo and token else None


@st.cache_data(show_spinner=False, max_entries=2)
def _fetch_dms(repo, path, sha256, _token):
    status, data = _call("GET", _file_url(repo, path), _token, raw=True)
    if status != 200 or hashlib.sha256(data).hexdigest() != sha256:
        raise LibraryError("The stored DMS export is missing or damaged. Upload it again.")
    return data


def fetch_dms(info):
    repo, token = settings()
    return _fetch_dms(repo, info["path"], info["sha256"], token)


def save_dms(data, file_name, rows):
    """Simpan fail dahulu, kemudian info.json (info tidak akan menunjuk ke fail yang tiada)."""
    repo, token = settings()
    if len(data) > MAX_PDF_MB * 1024 * 1024:
        raise LibraryError(f"The file is larger than {MAX_PDF_MB} MB.")
    _check_repo(repo, token)
    digest = hashlib.sha256(data).hexdigest()
    path = f"dms/{today()}_{digest[:8]}.xlsx"
    status, _res = _call("PUT", _file_url(repo, path), token,
                         {"message": f"DMS export {today()}", "content": base64.b64encode(data).decode()})
    if status not in (200, 201):      # fail yang sama mungkin sudah ada dari percubaan lepas: sahkan
        there, old = _call("GET", _file_url(repo, path), token, raw=True)
        if there != 200 or hashlib.sha256(old).hexdigest() != digest:
            raise LibraryError("The DMS export could not be saved. Try again.")
    info = {"file_name": file_name, "saved": today(), "rows": int(rows), "path": path, "sha256": digest}
    for _ in range(4):
        _old, sha = _read_json(repo, token, "dms/info.json")
        body = {"message": f"DMS info {today()}", "content": base64.b64encode(json.dumps(info, indent=2).encode()).decode()}
        if sha:
            body["sha"] = sha
        if _call("PUT", _file_url(repo, "dms/info.json"), token, body)[0] in (200, 201):
            _dms_info.clear()
            return
    raise LibraryError("The library is being updated by someone else. Try again.")


# === UI ===========================================================================================
class LibraryFile(io.BytesIO):
    """PDF dari library yang berkelakuan seperti fail upload (.name, .getvalue())."""
    def __init__(self, data, name, label):
        super().__init__(data)
        self.name, self.label = name, label


def _flash(text):
    st.session_state["ds_lib_flash"] = text


def _check_link(fam):
    if fam.get("url"):
        return fam["url"], "Open manufacturer page"
    q = urllib.parse.quote_plus(f"{fam['manufacturer']} {fam['family']} series datasheet pdf")
    return f"https://www.google.com/search?q={q}", "Search latest datasheet"


def _md(text):
    """Teks biasa di dalam markdown (cth. RC_L, 2016L*)."""
    return re.sub(r"([\\`*_\[\]$:~])", r"\\\1", str(text))


def _dmy(text):
    """Tarikh -> dd-mm-yyyy untuk paparan. Format yang kabur (cth. 05/06/23) atau tidak dikenali dibiarkan seperti asal."""
    t = re.sub(r"[.,]", " ", str(text or "")).strip()
    t = re.sub(r"([A-Za-z]{3})[a-z]*", r"\1", re.sub(r"[\s-]+", " ", t))
    for f in ("%Y %m %d", "%b %d %Y", "%d %b %Y", "%d %b %y"):
        try:
            return datetime.strptime(t, f).strftime("%d-%m-%Y")
        except ValueError:
            pass
    return str(text or "")


def _short(manufacturer):
    """Nama ringkas untuk paparan: buang ', Inc.', 'Corporation', 'Co., Ltd.' dan sebagainya."""
    return re.sub(r"[,\s]+(Inc\.?|Corp(oration)?\.?|Ltd\.?|Co\.?,?\s*Ltd\.?|GmbH.*|AG)$", "", manufacturer) or manufacturer


# Warna ikut tema (inherit), tiada warna tetap: jelas dalam mod gelap dan terang
_STATUS_CSS = """<style>
.st-key-ds_lib_text, .st-key-ds_lib_action {min-height: 2.5rem; justify-content: center;}
@media (max-width: 640px) {[data-testid="stColumn"]:has(.st-key-ds_lib_action):not(:has(.st-key-ds_lib_action :is(button, a))) {display: none;}}
[data-testid="stLayoutWrapper"]:has(> .st-key-ds_lib_save):not(:has([data-testid="stExpander"])) {display: none;}
.st-key-ds_lib_text [data-testid="stMarkdownContainer"] {margin-bottom: 0;}
.st-key-ds_lib_text [data-testid="stMarkdownContainer"] p {font-size: .875rem; line-height: 1.25rem; margin: 0; color: inherit; opacity: 1;}
</style>"""


# SLOT TETAP: kedua-dua panel sentiasa mengisi tepat satu tempat dalam susun atur, walaupun tiada apa untuk dipaparkan.
# Jika bilangan elemen berubah antara run, Streamlit meninggalkan elemen lama (malap) di skrin sehingga run tamat,
# cth. butang lama kelihatan semasa Extract sedang berjalan.
def render_library_status(mpn, key, text_col, action_col):
    """PDF library untuk MPN ini (LibraryFile) atau None. Status dan menu masuk dalam kolum sebaris dengan MPN.
    Kedua-dua slot sentiasa wujud dan tingginya tetap, jadi butang Extract tidak teranjak bila status berubah."""
    if all(settings()):
        st.html(_STATUS_CSS)
    left, right = text_col.container(key="ds_lib_text"), action_col.container(key="ds_lib_action")
    return _library_status(mpn, key, left, right)


def render_save_panel(uploaded_file, mpn, key, llm=None):
    """Panel 'Save to library' selepas datasheet di-upload."""
    with st.container(key="ds_lib_save"):
        _save_panel(uploaded_file, mpn, key, llm)


def _library_status(mpn, key, left, right):
    """Papar status library (satu baris) untuk MPN. Pulangkan LibraryFile jika PDF tersimpan akan digunakan, jika tidak None."""
    if st.session_state.get("ds_lib_flash"):
        st.toast(st.session_state.pop("ds_lib_flash"), icon="✅")
    repo, token = settings()
    if not (repo and token):
        left.empty()
        right.empty()
        return None
    if not norm_mpn(mpn):
        right.empty()
        left.markdown("⚪ Enter an MPN to check the datasheet library")
        return None
    try:
        index = load_index(repo, token)
        fid = find_family(mpn, index)
        if not fid:
            right.empty()
            left.markdown("🔴 **Not in library**  \nUpload the datasheet and save it once")
            return None
        fam = all_families(index)[fid]
        name = f"{_short(fam['manufacturer'])} {fam['family']}"
        link, link_text = _check_link(fam)
        if not fam["revisions"]:
            left.markdown(f"🔴 **{_md(name)}**   \nNot in library yet, upload and save it once")
            right.link_button("Find PDF", link, width="stretch", help=link_text)
            return None

        rev = fam["revisions"][-1]
        rev_txt = rev["revision"] + (f" ({_dmy(rev['date'])})" if rev.get("date") and rev["date"] != rev["revision"] else "")
        data = fetch_pdf(repo, rev["path"], rev["sha256"], token)
        use_key = f"lib_use_{key}_{fid}"
        st.session_state.setdefault(use_key, True)
        if not st.session_state[use_key]:
            icon, note = "⚪", "not used"
        elif is_stale(fam):
            icon, note = "🟡", "check for a newer revision"
        else:
            icon, note = "🟢", f"checked {_dmy(fam['last_checked'])}"
        left.markdown(f"{icon} **{_md(name)}**  \n{_md(rev_txt)} · {_md(note)}")
        with right.popover("Options", width="stretch"):
            use = st.checkbox("Use library datasheet", key=use_key,
                              help="A datasheet uploaded below always takes priority.")
            st.link_button(link_text, link, width="stretch")
            if st.button("Still latest", key=f"lib_ok_{key}", width="stretch",
                         help="Press after confirming that the manufacturer page shows the same revision."):
                mark_checked(repo, token, fid)
                _flash(f"{name}: marked as checked today.")
                st.rerun()
            st.download_button("Download PDF", data, file_name=rev["file_name"], mime="application/pdf",
                               key=f"lib_dl_{key}", width="stretch")
        # nama fail asal dikekalkan untuk ekstrak: modul lain membaca petunjuk dari nama fail, sama seperti upload biasa
        return LibraryFile(data, rev.get("original_name") or rev["file_name"], f"{name} {rev_txt}") if use else None
    except LibraryError as e:
        right.empty()
        left.markdown(f"⚠️ {_md(e)} You can still upload the datasheet below.")
        return None


def suggest_details(text, mpn, llm):
    """Cadangan AI untuk family baru. Hanya cadangan: pengguna semak, dan pattern disahkan semula."""
    prompt = f"""From this component datasheet, identify the datasheet family so that the PDF can be reused for other MPNs.
MPN: {norm_mpn(mpn)}
Return JSON only: {{"manufacturer": "", "family": "", "pattern": ""}}
- family: the series name printed on the datasheet.
- pattern: the MPN with the VALUE digits replaced by *. Also replace size, tolerance, TCR or packing codes by ? (one per
  character), but ONLY when this same datasheet lists those options. Keep every other character. Start with at least 4 fixed characters.
- If unsure, return the full MPN as the pattern.

DATASHEET TEXT:
{text[:15000]}"""
    try:
        out = json.loads(llm(prompt))
        out = out[0] if isinstance(out, list) and out else out
        return {k: str(out.get(k) or "").strip() for k in ("manufacturer", "family", "pattern")}
    except Exception:
        return {}


def _save_panel(uploaded_file, mpn, key, llm):
    repo, token = settings()
    if not (repo and token) or uploaded_file is None:
        st.empty()
        return
    with st.expander("💾 Save this datasheet to the library"):
        if not norm_mpn(mpn):
            st.caption("Enter the MPN first, so the library knows which parts this datasheet covers.")
            return
        data = uploaded_file.getvalue()
        if len(data) > MAX_PDF_MB * 1024 * 1024:
            st.warning(f"This PDF is larger than {MAX_PDF_MB} MB and cannot be stored.")
            return
        try:
            index = load_index(repo, token)
        except LibraryError as e:
            st.warning(f"Datasheet Library: {e}")
            return
        digest = hashlib.sha256(data).hexdigest()
        fid = find_family(mpn, index)
        fam = all_families(index)[fid] if fid else None
        if fam and fam["revisions"] and fam["revisions"][-1]["sha256"] == digest:
            st.success("This exact PDF is already the latest one in the library.")
            return

        text = pdf_head_text(data)
        revision, rev_date = guess_revision(text)
        k = f"{key}_{digest[:8]}_{_slug(norm_mpn(mpn))}"
        if fam:
            manufacturer, family, pattern = fam["manufacturer"], fam["family"], ""
            st.markdown(f"Family: **{manufacturer} {family}**"
                        + (f" · replaces {fam['revisions'][-1]['revision']} (the old PDF is kept)" if fam["revisions"] else ""))
        else:
            if llm and st.button("Suggest details (AI)", key=f"sv_ai_{k}"):
                with st.spinner("Reading the datasheet..."):
                    tip = suggest_details(text, mpn, llm)
                if not tip:
                    st.warning("No suggestion. Fill in the details manually.")
                for field in ("manufacturer", "family", "pattern"):
                    if tip.get(field):
                        st.session_state[f"sv_{field}_{k}"] = tip[field]
            st.session_state.setdefault(f"sv_pattern_{k}", norm_mpn(mpn))
            a, b = st.columns(2)
            manufacturer = a.text_input("Manufacturer", key=f"sv_manufacturer_{k}")
            family = b.text_input("Family / series", key=f"sv_family_{k}")
            pattern = st.text_input("MPN pattern", key=f"sv_pattern_{k}",
                                    help="* = any characters, ? = one character. Keep the full MPN if the datasheet covers this part only.")
        a, b = st.columns(2)
        revision = a.text_input("Revision", value=revision, key=f"sv_rev_{k}")
        rev_date = b.text_input("Datasheet date", value=rev_date, key=f"sv_date_{k}")
        url = st.text_input("Manufacturer datasheet link (optional)", value=(fam or {}).get("url", ""), key=f"sv_url_{k}")

        # Salah fail di sini akan diguna semula banyak kali, jadi minta pengesahan jika family tidak disebut dalam PDF
        sure = True
        target = fam or {"family": family}
        if (fam or family) and not pdf_matches(text, target, mpn):
            st.warning(f"The first pages of this PDF do not mention {target['family']}. Check that it is the right datasheet.")
            sure = st.checkbox("Yes, this is the right datasheet", key=f"sv_sure_{k}")

        if st.button("Save to library", type="primary", key=f"sv_go_{k}", disabled=not sure):
            manufacturer, family, revision, url = (s.strip() for s in (manufacturer, family, revision, url))
            problem = None
            if not (manufacturer and family and revision):
                problem = "Manufacturer, family and revision are required."
            elif url and not re.match(r"https?://", url):
                problem = "The link must start with https://"
            elif not fam:
                problem = check_pattern(pattern, mpn, index)
            if problem:
                st.error(problem)
                return
            new_id = fid or new_family_id(manufacturer, family, pattern, digest, index)
            try:
                with st.spinner("Saving to GitHub..."):
                    save_revision(repo, token, new_id, data,
                                  {"manufacturer": manufacturer, "family": family, "revision": revision,
                                   "date": rev_date.strip(), "url": url, "pattern": pattern, "mpn": mpn},
                                  uploaded_file.name)
            except LibraryError as e:
                st.error(f"Not saved: {e}")
                return
            _flash(f"Saved: {manufacturer} {family} {revision}. Next time, only the MPN is needed.")
            st.rerun()
