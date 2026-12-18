import os
import sys
import re
import uuid
import gzip
import atexit
import hashlib
import shutil
import tempfile
import urllib.parse
import urllib.request
import threading
import subprocess
import json
from pathlib import Path

IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if IS_WIN else 0
SUBPROCESS_FLAGS = {"creationflags": NO_WINDOW} if IS_WIN else {}

if getattr(sys, "frozen", False):
    ANA_DIZIN = getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
else:
    ANA_DIZIN = os.path.dirname(os.path.abspath(__file__))

_BINARY_CACHE = {}
AKTIF_KLASOR = ""
_AKTIF_SUB_PROCLAR = set()
_SUB_EXTRACT_LOCK = threading.Lock()
_INTRO_CACHE = {}

SUBS_ANA_TEMP_DIR = os.path.join(tempfile.gettempdir(), "noctis_subs")
os.makedirs(SUBS_ANA_TEMP_DIR, exist_ok=True)
METIN_ALTYAZI_KODEKLERI = {"subrip", "srt", "ass", "ssa", "mov_text", "webvtt"}


def _binary_bul(isim):
    """Proje/.app paketi, PATH ve macOS Homebrew dizinlerinde çalıştırılabilir ikiliyi bulur."""
    if isim in _BINARY_CACHE:
        return _BINARY_CACHE[isim]

    exe_adi = f"{isim}.exe" if IS_WIN else isim
    yerel_adaylar = [Path(ANA_DIZIN) / exe_adi]
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        yerel_adaylar.extend([
            exe_dir / exe_adi,
            exe_dir.parent / "Resources" / exe_adi,
        ])
    for aday in yerel_adaylar:
        if aday.is_file() and os.access(str(aday), os.X_OK):
            _BINARY_CACHE[isim] = str(aday)
            return str(aday)

    sistem_yolu = shutil.which(isim)
    if sistem_yolu:
        _BINARY_CACHE[isim] = sistem_yolu
        return sistem_yolu

    if IS_MAC:
        for mac_aday in (
            Path(f"/opt/homebrew/bin/{isim}"),
            Path(f"/usr/local/bin/{isim}"),
            Path(f"/opt/local/bin/{isim}"),
            Path(f"/usr/bin/{isim}"),
        ):
            if mac_aday.is_file() and os.access(str(mac_aday), os.X_OK):
                _BINARY_CACHE[isim] = str(mac_aday)
                return str(mac_aday)

    return isim


def alass_bul():
    """Sistemde kurulu alass (veya Homebrew'daki alass-cli) ikilisinin tam yolunu döndürür."""
    adaylar = [
        shutil.which("alass"),
        shutil.which("alass-cli"),
        "/opt/homebrew/bin/alass",
        "/opt/homebrew/bin/alass-cli",
        "/usr/local/bin/alass",
        "/usr/local/bin/alass-cli",
    ]
    for aday in adaylar:
        if aday and os.path.isfile(aday) and os.access(aday, os.X_OK):
            return aday
    return None


def ffsubsync_bul():
    """Yedek motor olarak sistemde ffsubsync / ffs ikilisini arar."""
    adaylar = [
        shutil.which("ffsubsync"),
        shutil.which("ffs"),
        "/opt/homebrew/bin/ffsubsync",
        "/usr/local/bin/ffsubsync",
        os.path.join(ANA_DIZIN, ".venv", "bin", "ffsubsync"),
    ]
    for aday in adaylar:
        if aday and os.path.isfile(aday) and os.access(aday, os.X_OK):
            return aday
    return None


def _alass_ortam_hazirla():
    """Finder/Dock üzerinden açıldığında alass'ın ffmpeg/ffprobe bulabilmesi için ortam değişkenlerini ayarlar."""
    env = os.environ.copy()
    ffmpeg_bin = _binary_bul("ffmpeg")
    ffprobe_bin = _binary_bul("ffprobe")
    if ffmpeg_bin and os.path.isfile(ffmpeg_bin):
        env["ALASS_FFMPEG_PATH"] = ffmpeg_bin
    if ffprobe_bin and os.path.isfile(ffprobe_bin):
        env["ALASS_FFPROBE_PATH"] = ffprobe_bin

    ek_yollar = ["/opt/homebrew/bin", "/usr/local/bin"]
    if ffmpeg_bin and os.path.sep in ffmpeg_bin:
        ek_yollar.insert(0, os.path.dirname(ffmpeg_bin))
    mevcut_path = env.get("PATH", "")
    parcalar = [p for p in ek_yollar if p] + ([mevcut_path] if mevcut_path else [])
    env["PATH"] = os.pathsep.join(parcalar)
    return env


def aktif_klasor_guncelle(yeni_yol):
    global AKTIF_KLASOR
    AKTIF_KLASOR = yeni_yol


def _ffmpeg_sureci_sonlandir(proc, hizli=False):
    """Tekil bir alt süreci güvenli biçimde sonlandırır; hizli=True iken beklemeden kill() uygular."""
    if not proc:
        return
    try:
        if proc.poll() is None:
            if hizli:
                proc.kill()
                return
            proc.terminate()
            try:
                proc.wait(timeout=0.25)
            except Exception:
                pass
            if proc.poll() is None:
                proc.kill()
                try:
                    proc.wait(timeout=0.3)
                except Exception:
                    pass
    except Exception:
        pass


def aktif_transcode_durdur(onbellek_temizle=False, hizli=False):
    """Aktif altyazı çıkarma / senkronizasyon alt süreçlerini durdurur ve istenirse geçici altyazı önbelleğini temizler."""
    kilit_alindi = _SUB_EXTRACT_LOCK.acquire(blocking=not hizli)
    try:
        for p in list(_AKTIF_SUB_PROCLAR):
            _ffmpeg_sureci_sonlandir(p, hizli=hizli)
        _AKTIF_SUB_PROCLAR.clear()
        if onbellek_temizle and os.path.exists(SUBS_ANA_TEMP_DIR):
            for alt in list(os.listdir(SUBS_ANA_TEMP_DIR)):
                alt_yol = os.path.join(SUBS_ANA_TEMP_DIR, alt)
                try:
                    if os.path.isdir(alt_yol):
                        shutil.rmtree(alt_yol, ignore_errors=True)
                    else:
                        os.remove(alt_yol)
                except Exception:
                    pass
    finally:
        if kilit_alindi:
            _SUB_EXTRACT_LOCK.release()


atexit.register(lambda: aktif_transcode_durdur(onbellek_temizle=True, hizli=True))

DIL_HARITASI = {
    "tur": "Türkçe", "tr": "Türkçe",
    "eng": "İngilizce", "en": "İngilizce",
    "jpn": "Japonca", "ja": "Japonca",
    "ger": "Almanca", "deu": "Almanca", "de": "Almanca",
    "fre": "Fransızca", "fra": "Fransızca", "fr": "Fransızca",
    "spa": "İspanyolca", "es": "İspanyolca",
    "ita": "İtalyanca", "it": "İtalyanca",
    "rus": "Rusça", "ru": "Rusça",
    "kor": "Korece", "ko": "Korece",
    "chi": "Çince", "zho": "Çince", "zh": "Çince",
    "ara": "Arapça", "ar": "Arapça",
    "por": "Portekizce", "pt": "Portekizce",
}

ALTYAZI_DIL_ADLARI = {
    "eng": "English", "en": "English", "en-us": "English", "en-gb": "English",
    "tur": "Turkish", "tr": "Turkish",
    "jpn": "Japanese", "ja": "Japanese",
    "ger": "German", "deu": "German", "de": "German",
    "fre": "French", "fra": "French", "fr": "French",
    "spa": "Spanish", "es": "Spanish",
    "ita": "Italian", "it": "Italian",
    "rus": "Russian", "ru": "Russian",
    "kor": "Korean", "ko": "Korean",
    "chi": "Chinese", "zho": "Chinese", "zh": "Chinese",
    "ara": "Arabic", "ar": "Arabic",
    "por": "Portuguese", "pt": "Portuguese",
}


def _dil_etiketi_olustur(lang, title, varsayilan_onek, sira_no):
    lang_clean = (lang or "").strip().lower()
    title_clean = (title or "").strip()
    dil_adi = DIL_HARITASI.get(lang_clean, lang_clean.upper() if lang_clean and lang_clean != "und" else "")

    if dil_adi and title_clean:
        if dil_adi.lower() in title_clean.lower() or lang_clean in title_clean.lower():
            return title_clean[:38]
        return f"{dil_adi} ({title_clean[:28]})"
    elif dil_adi:
        return dil_adi
    elif title_clean:
        return title_clean[:38]
    return f"{varsayilan_onek} {sira_no}"


def _altyazi_etiketi_olustur(lang, title, disposition=None, sira_no=1):
    lang_clean = (lang or "").strip().lower()
    title_clean = (title or "").strip()
    dil_adi = ALTYAZI_DIL_ADLARI.get(
        lang_clean,
        lang_clean.upper() if lang_clean and lang_clean != "und" else ""
    )
    is_cc = _cc_sdh_mi(title_clean, disposition)
    is_signs = _signs_songs_mu(title_clean, disposition)

    if dil_adi and title_clean:
        t_low = title_clean.lower()
        d_low = dil_adi.lower()
        if t_low == d_low or t_low == lang_clean:
            etiket = dil_adi
        elif d_low in t_low:
            etiket = title_clean[:38]
        elif is_cc and re.fullmatch(r"[\W_]*(sdh|cc|dubtitle|dubtitles|hearing[\s._\-]*impaired|closed[\s._\-]*captions?)[\W_]*", t_low):
            etiket = f"{dil_adi} [CC]" if "cc" in t_low and "sdh" not in t_low else f"{dil_adi} [SDH]"
        elif is_signs and re.fullmatch(r"[\W_]*(forced|signs?(?:\s*&\s*songs?)?)[\W_]*", t_low):
            etiket = f"{dil_adi} (Forced)"
        else:
            etiket = f"{dil_adi} ({title_clean[:28]})"
    elif dil_adi:
        etiket = dil_adi
    elif title_clean:
        etiket = title_clean[:38]
    else:
        etiket = f"Altyazı #{sira_no}"

    etiket_low = etiket.lower()
    if is_cc and "sdh" not in etiket_low and "cc" not in etiket_low and "dubtitle" not in etiket_low:
        etiket += " [SDH]"
    elif is_signs and "forced" not in etiket_low and "sign" not in etiket_low:
        etiket += " (Forced)"
    return etiket


def _cc_sdh_mi(title, disposition=None):
    t_low = (title or "").lower()
    disp = disposition or {}
    if disp.get("hearing_impaired") == 1 or disp.get("captions") == 1:
        return True
    return bool(re.search(r"\b(cc|sdh|dubtitle|dubtitles|dub\s*sub|hearing[\s._\-]*impaired|closed[\s._\-]*captions?)\b", t_low))


def _signs_songs_mu(title, disposition=None):
    t_low = (title or "").lower()
    disp = disposition or {}
    if disp.get("forced") == 1:
        return True
    return bool(re.search(r"\b(signs?|songs?|forced|typeset|op/ed|karaoke)\b", t_low))


def _ingilizce_mi(lang, title=""):
    l_low = (lang or "").strip().lower()
    t_low = (title or "").strip().lower()
    if l_low in ("eng", "en", "en-us", "en-gb"):
        return True
    return bool(re.search(r"\b(english|eng|dub|dubbed)\b", t_low))


def _video_hash(tam_yol):
    norm_yol = os.path.normpath(str(tam_yol))
    try:
        st = os.stat(norm_yol)
        imza = f"{norm_yol}|{st.st_size}|{int(st.st_mtime)}"
    except Exception:
        imza = norm_yol
    return hashlib.md5(imza.encode("utf-8", errors="ignore")).hexdigest()[:16]


def _kalici_senkron_koku():
    if IS_MAC:
        return os.path.expanduser("~/Library/Application Support/Noctis/synced_subs")
    elif IS_WIN:
        local_app = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~\\AppData\\Local")
        return os.path.join(local_app, "Noctis", "synced_subs")
    return os.path.expanduser("~/.local/share/Noctis/synced_subs")


def _kalici_senkron_srt_yolu(tam_yol):
    klasor = os.path.join(_kalici_senkron_koku(), _video_hash(tam_yol))
    os.makedirs(klasor, exist_ok=True)
    return os.path.join(klasor, "synced.srt")


def _gecici_sub_klasoru(tam_yol):
    klasor = os.path.join(SUBS_ANA_TEMP_DIR, _video_hash(tam_yol))
    os.makedirs(klasor, exist_ok=True)
    return klasor


def _turkce_kodlama_sec(raw_bytes):
    """UTF-8 (BOM'lu/BOM'suz) veya Türkçe Windows-1254/ISO-8859-9 karakter kodlamasını doğru çözer."""
    for utf_enc in ("utf-8-sig", "utf-16"):
        try:
            if utf_enc == "utf-16" and not (raw_bytes.startswith(b"\xff\xfe") or raw_bytes.startswith(b"\xfe\xff")):
                continue
            return raw_bytes.decode(utf_enc)
        except UnicodeDecodeError:
            pass

    try:
        return raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        pass

    for kodlama in ("cp1254", "iso-8859-9", "windows-1252", "latin-1"):
        try:
            return raw_bytes.decode(kodlama)
        except UnicodeDecodeError:
            continue
    return raw_bytes.decode("utf-8", errors="replace")


def altyaziyi_srtye_cevir(giris_yolu, cikis_srt_yolu):
    """Verilen .vtt/.ass/.ssa/.srt altyazı dosyasını UTF-8 kodlu .srt formatına dönüştürür."""
    if not giris_yolu or not os.path.isfile(giris_yolu):
        return False
    os.makedirs(os.path.dirname(os.path.abspath(cikis_srt_yolu)), exist_ok=True)
    uzanti = os.path.splitext(giris_yolu)[1].lower()
    if uzanti == ".srt":
        try:
            with open(giris_yolu, "rb") as f:
                raw = f.read()
            metin = _turkce_kodlama_sec(raw)
            if "-->" not in metin:
                return False
            if metin.lstrip().startswith("WEBVTT"):
                uzanti = ".vtt"
            else:
                tmp = f"{cikis_srt_yolu}.{uuid.uuid4().hex[:6]}.tmp.srt"
                with open(tmp, "w", encoding="utf-8") as f:
                    f.write(metin)
                os.replace(tmp, cikis_srt_yolu)
                return os.path.isfile(cikis_srt_yolu) and os.path.getsize(cikis_srt_yolu) > 10
        except Exception:
            return False

    ffmpeg_bin = _binary_bul("ffmpeg")
    tmp = f"{cikis_srt_yolu}.{uuid.uuid4().hex[:6]}.conv.srt"
    cmd = [
        ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error",
        "-i", os.path.normpath(giris_yolu),
        "-c:s", "srt",
        tmp,
    ]
    proc = None
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, **SUBPROCESS_FLAGS)
        with _SUB_EXTRACT_LOCK:
            _AKTIF_SUB_PROCLAR.add(proc)
        proc.communicate(timeout=30)
        if os.path.isfile(tmp) and os.path.getsize(tmp) > 10:
            os.replace(tmp, cikis_srt_yolu)
            return True
    except Exception:
        if proc and proc.poll() is None:
            _ffmpeg_sureci_sonlandir(proc, hizli=True)
    finally:
        if proc:
            with _SUB_EXTRACT_LOCK:
                _AKTIF_SUB_PROCLAR.discard(proc)
        if os.path.isfile(tmp):
            try:
                os.remove(tmp)
            except Exception:
                pass
    return False


_SURUM_GENEL_TOKENLER = {
    "1080p", "2160p", "720p", "480p", "4k", "uhd", "x265", "x264", "h265", "h264",
    "hevc", "avc", "10bit", "8bit", "hdr", "hdr10", "dv", "dovi", "bluray", "bdrip",
    "brrip", "remux", "web", "dl", "webdl", "webrip", "hdtv", "aac", "ac3", "eac3",
    "ddp", "ddp5", "dts", "atmos", "truehd", "flac", "dual", "multi", "mkv", "mp4",
    "avi", "proper", "repack", "extended", "uncut", "internal", "sub", "subs",
}


def _video_surum_profili(tam_yol):
    ad = os.path.splitext(os.path.basename(str(tam_yol or "")))[0].lower()
    kaynak = ""
    if re.search(r"\b(bluray|blu-ray|bdrip|brrip|remux)\b", ad):
        kaynak = "bluray"
    elif re.search(r"\b(web-?dl)\b", ad):
        kaynak = "web-dl"
    elif re.search(r"\b(webrip|web-rip)\b", ad):
        kaynak = "webrip"
    elif re.search(r"\b(hdtv)\b", ad):
        kaynak = "hdtv"

    cozunurluk = ""
    for res_tag in ("2160p", "1080p", "720p", "480p"):
        if res_tag in ad:
            cozunurluk = res_tag
            break

    grup = ""
    m_grp = re.search(r"-([a-z0-9]{2,15})(?:\[[^\]]+\])?$", ad)
    if m_grp and m_grp.group(1) not in _SURUM_GENEL_TOKENLER:
        grup = m_grp.group(1)
    if not grup:
        m_br = re.match(r"^\[([a-z0-9._-]{2,18})\]", ad)
        if m_br:
            grup = m_br.group(1)

    tokenler = {
        t for t in re.split(r"[^a-z0-9]+", ad)
        if len(t) >= 3 and not t.isdigit() and t not in _SURUM_GENEL_TOKENLER
    }
    return {
        "kaynak": kaynak,
        "cozunurluk": cozunurluk,
        "grup": grup,
        "tokenler": tokenler,
        "hdr": bool(re.search(r"\b(hdr|hdr10|dv|dovi)\b", ad)),
    }


def _opensubtitles_aday_puanla(item, profil):
    metin = " ".join(
        str(item.get(k) or "")
        for k in ("title", "name", "filename", "SubFileName", "MovieReleaseName", "id", "url")
    ).lower()
    puan = 0

    kaynak = profil.get("kaynak", "")
    if kaynak == "bluray":
        if re.search(r"\b(bluray|blu-ray|bdrip|brrip|remux)\b", metin):
            puan += 40
        elif re.search(r"\b(web-?dl|webrip)\b", metin):
            puan -= 12
    elif kaynak == "web-dl":
        if re.search(r"\b(web-?dl)\b", metin):
            puan += 40
        elif re.search(r"\b(webrip)\b", metin):
            puan += 22
        elif re.search(r"\b(bluray|bdrip)\b", metin):
            puan -= 12
    elif kaynak == "webrip":
        if re.search(r"\b(webrip)\b", metin):
            puan += 40
        elif re.search(r"\b(web-?dl)\b", metin):
            puan += 24
        elif re.search(r"\b(bluray|bdrip)\b", metin):
            puan -= 10
    elif kaynak == "hdtv":
        if re.search(r"\b(hdtv)\b", metin):
            puan += 35

    coz = profil.get("cozunurluk", "")
    if coz and coz in metin:
        puan += 18

    grup = profil.get("grup", "")
    if grup and re.search(rf"\b{re.escape(grup)}\b", metin):
        puan += 55

    if item.get("fps") or item.get("SubDownloadsCnt"):
        puan += 4

    extra = 0
    for tok in profil.get("tokenler", ()):
        if re.search(rf"\b{re.escape(tok)}\b", metin):
            extra += 5
            if extra >= 15:
                break
    return puan + extra


def opensubtitles_srt_indir(tam_yol, imdb_id, season=None, episode=None, item_type=None):
    """
    OpenSubtitles Stremio v3 üzerinden video dosya adıyla en uyumlu İngilizce ve Türkçe
    altyazıları .srt formatında indirip yerel dosya yolunu döndürür.
    """
    norm_yol = os.path.normpath(tam_yol)
    kalici_srt = _kalici_senkron_srt_yolu(norm_yol)
    if os.path.isfile(kalici_srt) and os.path.getsize(kalici_srt) > 20:
        return [{"id": "synced:srt", "path": kalici_srt, "language": "synced", "synced": True}]

    temiz_id = str(imdb_id or "").strip()
    if not temiz_id.startswith("tt"):
        return []

    tip = (item_type or "").strip().lower()
    if tip != "movie" and season is not None and episode is not None:
        try:
            url = f"https://opensubtitles-v3.strem.io/subtitles/series/{urllib.parse.quote(temiz_id)}:{int(season)}:{int(episode)}.json"
        except Exception:
            url = f"https://opensubtitles-v3.strem.io/subtitles/movie/{urllib.parse.quote(temiz_id)}.json"
    else:
        url = f"https://opensubtitles-v3.strem.io/subtitles/movie/{urllib.parse.quote(temiz_id)}.json"

    ua = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=6.0) as resp:
            if getattr(resp, "status", 200) != 200:
                return []
            veri = json.loads(resp.read().decode("utf-8", errors="ignore") or "{}")
    except Exception:
        return []

    ham_list = veri.get("subtitles") or []
    if not isinstance(ham_list, list) or not ham_list:
        return []

    profil = _video_surum_profili(norm_yol)
    hedef_gruplar = {"eng": [], "tur": []}
    for sira, item in enumerate(ham_list):
        if not isinstance(item, dict) or not item.get("url"):
            continue
        puan = _opensubtitles_aday_puanla(item, profil)
        l_raw = str(item.get("lang") or item.get("language") or "").strip().lower()
        if l_raw in ("eng", "en", "en-us", "en-gb", "english"):
            hedef_gruplar["eng"].append((puan, -sira, item))
        elif l_raw in ("tur", "tr", "turkish", "türkçe"):
            hedef_gruplar["tur"].append((puan, -sira, item))

    hedef_gruplar["eng"].sort(key=lambda x: (x[0], x[1]), reverse=True)
    hedef_gruplar["tur"].sort(key=lambda x: (x[0], x[1]), reverse=True)

    sub_klasor = _gecici_sub_klasoru(norm_yol)
    indirilenler = []
    for dil_kodu, sirali_adaylar in (("eng", hedef_gruplar["eng"]), ("tur", hedef_gruplar["tur"])):
        for idx, (_, _, aday) in enumerate(sirali_adaylar[:5]):
            sub_url = aday.get("url")
            if not sub_url:
                continue
            try:
                sub_req = urllib.request.Request(sub_url, headers={"User-Agent": ua})
                with urllib.request.urlopen(sub_req, timeout=6.0) as s_resp:
                    raw = s_resp.read()
                if not raw:
                    continue
                if raw[:2] == b"\x1f\x8b":
                    raw = gzip.decompress(raw)
                ham_metin = _turkce_kodlama_sec(raw)
                if "-->" not in ham_metin:
                    continue

                hedef_srt = os.path.join(sub_klasor, f"os_{dil_kodu}_{idx}.srt")
                if ham_metin.lstrip().startswith("WEBVTT"):
                    gecici_vtt = os.path.join(sub_klasor, f"os_{dil_kodu}_{idx}.vtt")
                    with open(gecici_vtt, "w", encoding="utf-8") as f:
                        f.write(ham_metin)
                    if not altyaziyi_srtye_cevir(gecici_vtt, hedef_srt):
                        continue
                else:
                    tmp = f"{hedef_srt}.{uuid.uuid4().hex[:6]}.tmp.srt"
                    with open(tmp, "w", encoding="utf-8") as f:
                        f.write(ham_metin)
                    os.replace(tmp, hedef_srt)

                if os.path.isfile(hedef_srt) and os.path.getsize(hedef_srt) > 20:
                    indirilenler.append({
                        "id": f"os:{dil_kodu}:{idx}",
                        "path": hedef_srt,
                        "language": dil_kodu,
                        "synced": False,
                    })
                    break
            except Exception:
                continue

    return indirilenler


def harici_srt_bul(tam_yol):
    """
    Video için varsa önce kalıcı senkronize .srt dosyasını, yoksa video yanındaki harici .srt/.vtt
    dosyasını (.vtt ise .srt'ye dönüştürerek) döndürür.
    """
    if not tam_yol:
        return None
    norm_yol = os.path.normpath(tam_yol)
    kalici_srt = _kalici_senkron_srt_yolu(norm_yol)
    if os.path.isfile(kalici_srt) and os.path.getsize(kalici_srt) > 20:
        return kalici_srt

    temel = os.path.splitext(norm_yol)[0]
    klasor = os.path.dirname(norm_yol)
    if not os.path.isdir(klasor):
        return None

    temel_isim = os.path.basename(temel).lower()
    klasor_dosyalari = sorted(os.listdir(klasor))
    video_sayisi = sum(1 for f in klasor_dosyalari if f.lower().endswith((".mp4", ".mkv", ".webm", ".avi", ".mov", ".m4v")))

    adaylar = []
    for f in klasor_dosyalari:
        f_low = f.lower()
        if not f_low.endswith((".srt", ".vtt")) or f_low.endswith((".extracted.vtt", ".dubtitle.vtt", ".dub_whisper.vtt")):
            continue
        sub_koku = os.path.splitext(f_low)[0]
        if sub_koku.startswith(temel_isim) or temel_isim.startswith(sub_koku) or video_sayisi == 1:
            oncelik = (2 if f_low.endswith(".srt") else 1) + (3 if ".synced" in f_low else 0)
            adaylar.append((oncelik, os.path.normpath(os.path.join(klasor, f))))

    if not adaylar:
        return None
    adaylar.sort(key=lambda x: x[0], reverse=True)
    secilen = adaylar[0][1]
    if secilen.lower().endswith(".srt"):
        return secilen

    hedef_srt = os.path.join(_gecici_sub_klasoru(norm_yol), "ext_converted.srt")
    if altyaziyi_srtye_cevir(secilen, hedef_srt):
        return hedef_srt
    return None


def gomulu_referans_srt_cikar(tam_yol):
    """
    Videonun içinde zaten metin tabanlı gömülü altyazı izi varsa alass referansı olarak
    kullanmak üzere en uygun izi .srt dosyasına çıkarır; yoksa None döndürür.
    """
    if not tam_yol or not os.path.isfile(tam_yol):
        return None
    norm_yol = os.path.normpath(tam_yol)
    ffprobe_bin = _binary_bul("ffprobe")
    ffmpeg_bin = _binary_bul("ffmpeg")

    try:
        cmd_probe = [
            ffprobe_bin, "-v", "quiet", "-print_format", "json",
            "-show_streams", "-select_streams", "s", norm_yol,
        ]
        res = subprocess.run(cmd_probe, timeout=8, capture_output=True, **SUBPROCESS_FLAGS)
        streams = json.loads(res.stdout.decode("utf-8", errors="ignore") or "{}").get("streams", [])
    except Exception:
        streams = []

    adaylar = []
    for st in streams:
        c_name = (st.get("codec_name") or "").lower()
        if c_name not in METIN_ALTYAZI_KODEKLERI:
            continue
        tags_low = {str(k).lower(): v for k, v in (st.get("tags") or {}).items()}
        disp = st.get("disposition") or {}
        lang = str(tags_low.get("language") or "").lower()
        title = str(tags_low.get("title") or "")
        if _signs_songs_mu(title, disp):
            continue
        puan = 0
        if _ingilizce_mi(lang, title):
            puan += 50
        if _cc_sdh_mi(title, disp):
            puan += 20
        if disp.get("default") == 1:
            puan += 10
        adaylar.append((puan, st.get("index")))

    if not adaylar:
        return None
    adaylar.sort(key=lambda x: x[0], reverse=True)
    stream_idx = adaylar[0][1]
    if stream_idx is None:
        return None

    ref_srt = os.path.join(_gecici_sub_klasoru(norm_yol), f"ref_emb_{stream_idx}.srt")
    if os.path.isfile(ref_srt) and os.path.getsize(ref_srt) > 20:
        return ref_srt

    tmp_srt = f"{ref_srt}.{uuid.uuid4().hex[:6]}.tmp.srt"
    cmd_ext = [
        ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error",
        "-i", norm_yol,
        "-map", f"0:{stream_idx}",
        "-c:s", "srt",
        tmp_srt,
    ]
    proc = None
    try:
        proc = subprocess.Popen(cmd_ext, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, **SUBPROCESS_FLAGS)
        with _SUB_EXTRACT_LOCK:
            _AKTIF_SUB_PROCLAR.add(proc)
        proc.communicate(timeout=45)
        if os.path.isfile(tmp_srt) and os.path.getsize(tmp_srt) > 20:
            os.replace(tmp_srt, ref_srt)
            return ref_srt
    except Exception:
        if proc and proc.poll() is None:
            _ffmpeg_sureci_sonlandir(proc, hizli=True)
    finally:
        if proc:
            with _SUB_EXTRACT_LOCK:
                _AKTIF_SUB_PROCLAR.discard(proc)
        if os.path.isfile(tmp_srt):
            try:
                os.remove(tmp_srt)
            except Exception:
                pass
    return None


def altyaziyi_alass_ile_senkronla(
    video_yolu,
    giris_altyazi_yolu=None,
    no_split=False,
    imdb_id=None,
    season=None,
    episode=None,
    item_type=None,
):
    """
    alass (veya yedek ffsubsync) kullanarak harici .srt/.vtt altyazıyı videoda gömülü referans .srt
    (varsa) veya videonun ses iziyle senkronize edip kalıcı .srt olarak kaydeder.
    """
    if not video_yolu or not os.path.isfile(video_yolu):
        return {"durum": "hata", "mesaj": "Video dosyası bulunamadı."}

    norm_video = os.path.normpath(video_yolu)
    sub_klasor = _gecici_sub_klasoru(norm_video)

    # 1. Giriş altyazı kaynağını belirle (yoksa video yanından ya da OpenSubtitles'dan .srt indir)
    kaynak_yol = giris_altyazi_yolu if (giris_altyazi_yolu and os.path.isfile(giris_altyazi_yolu)) else None
    if not kaynak_yol:
        kaynak_yol = harici_srt_bul(norm_video)
    if not kaynak_yol and imdb_id:
        indirilenler = opensubtitles_srt_indir(norm_video, imdb_id, season, episode, item_type)
        if indirilenler:
            kaynak_yol = indirilenler[0].get("path")
    if not kaynak_yol or not os.path.isfile(kaynak_yol):
        return {"durum": "hata", "mesaj": "Senkronlanacak harici .srt veya OpenSubtitles altyazısı bulunamadı."}

    # Giriş .vtt/.ass vb. ise önce .srt'ye dönüştür
    giris_srt = os.path.join(sub_klasor, "input_sync.srt")
    if not altyaziyi_srtye_cevir(kaynak_yol, giris_srt):
        return {"durum": "hata", "mesaj": "Giriş altyazı dosyası .srt formatına çevrilemedi."}

    alass_bin = alass_bul()
    ffs_bin = None if alass_bin else ffsubsync_bul()
    if not alass_bin and not ffs_bin:
        return {
            "durum": "hata",
            "kod": "alass_yok",
            "mesaj": "Altyazı senkronizasyonu için 'alass' kurulu değil. Terminalde 'brew install alass' ile kurabilirsiniz.",
        }

    # Videoda senkronlu gömülü metin altyazı varsa referans olarak onu çıkar; yoksa doğrudan video sesini kullan
    ref_srt = gomulu_referans_srt_cikar(norm_video)
    ref_hedef = ref_srt if ref_srt else norm_video
    ref_turu = "gomulu_srt" if ref_srt else "video_ses"

    hedef_kalici_srt = _kalici_senkron_srt_yolu(norm_video)
    tmp_cikis_srt = os.path.join(sub_klasor, f"alass_out_{uuid.uuid4().hex[:6]}.srt")
    env = _alass_ortam_hazirla()

    if alass_bin:
        cmd = [alass_bin]
        if no_split:
            cmd.append("--no-split")
        cmd.extend([ref_hedef, giris_srt, tmp_cikis_srt])
        motor = "alass"
    else:
        cmd = [ffs_bin, ref_hedef, "-i", giris_srt, "-o", tmp_cikis_srt]
        motor = "ffsubsync"

    proc = None
    try:
        proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, **SUBPROCESS_FLAGS
        )
        with _SUB_EXTRACT_LOCK:
            _AKTIF_SUB_PROCLAR.add(proc)
        out_b, err_b = proc.communicate(timeout=180)
        if proc.returncode != 0 or not os.path.isfile(tmp_cikis_srt) or os.path.getsize(tmp_cikis_srt) <= 10:
            err_msg = (err_b or out_b or b"").decode("utf-8", errors="replace").strip()
            return {
                "durum": "hata",
                "mesaj": f"{motor} senkronizasyon hatası: {err_msg[:180] or 'Çıktı üretilemedi.'}",
            }

        # Sonucu UTF-8 ve atomik olarak kalıcı synced.srt konumuna taşı
        tmp_kalici = f"{hedef_kalici_srt}.{uuid.uuid4().hex[:6]}.tmp.srt"
        shutil.copyfile(tmp_cikis_srt, tmp_kalici)
        os.replace(tmp_kalici, hedef_kalici_srt)

        return {
            "durum": "tamam",
            "srt_yolu": hedef_kalici_srt,
            "motor": motor,
            "referans": ref_turu,
            "no_split": bool(no_split),
        }
    except subprocess.TimeoutExpired:
        if proc and proc.poll() is None:
            _ffmpeg_sureci_sonlandir(proc, hizli=True)
        return {"durum": "hata", "mesaj": "Altyazı senkronizasyonu zaman aşımına uğradı."}
    except Exception as e:
        if proc and proc.poll() is None:
            _ffmpeg_sureci_sonlandir(proc, hizli=True)
        return {"durum": "hata", "mesaj": f"Senkronizasyon hatası: {e}"}
    finally:
        if proc:
            with _SUB_EXTRACT_LOCK:
                _AKTIF_SUB_PROCLAR.discard(proc)
        if os.path.isfile(tmp_cikis_srt):
            try:
                os.remove(tmp_cikis_srt)
            except Exception:
                pass


def _intro_segmenti_ayristir(data):
    """introdb.app ve theintrodb.org yanıt formatlarından intro/outro saniye aralığını çıkarır."""
    sonuc = {"intro_start": None, "intro_end": None, "credits_start": None}
    if not data:
        return sonuc

    def _to_sec(val, is_ms=False):
        try:
            f = float(val)
            return (f / 1000.0) if is_ms else f
        except Exception:
            return None

    def _obj_oku(obj):
        if not isinstance(obj, dict):
            return None, None
        s = _to_sec(obj.get("start_sec"), False) if obj.get("start_sec") is not None else (
            _to_sec(obj.get("start"), False) if obj.get("start") is not None else _to_sec(obj.get("start_ms"), True)
        )
        e = _to_sec(obj.get("end_sec"), False) if obj.get("end_sec") is not None else (
            _to_sec(obj.get("end"), False) if obj.get("end") is not None else _to_sec(obj.get("end_ms"), True)
        )
        return s, e

    if isinstance(data, dict):
        if isinstance(data.get("intro"), dict):
            s, e = _obj_oku(data["intro"])
            if s is not None and e is not None and 0 <= s < e and (e - s) >= 5.0:
                sonuc["intro_start"], sonuc["intro_end"] = s, e
        if isinstance(data.get("outro"), dict) or isinstance(data.get("credits"), dict):
            cs, _ = _obj_oku(data.get("outro") or data.get("credits"))
            if cs is not None and cs > 0:
                sonuc["credits_start"] = cs
        seg_list = data.get("segments") if isinstance(data.get("segments"), list) else None
    elif isinstance(data, list):
        seg_list = data
    else:
        seg_list = None

    if seg_list:
        for seg in seg_list:
            if not isinstance(seg, dict):
                continue
            tur = str(seg.get("type") or seg.get("label") or seg.get("segment_type") or "").lower()
            s, e = _obj_oku(seg)
            if tur in ("intro", "opening", "op", ""):
                if sonuc["intro_start"] is None and s is not None and e is not None and 0 <= s < e and (e - s) >= 5.0:
                    sonuc["intro_start"], sonuc["intro_end"] = s, e
            elif tur in ("outro", "credits", "ending", "ed"):
                if sonuc["credits_start"] is None and s is not None and s > 0:
                    sonuc["credits_start"] = s

    if sonuc["intro_start"] is None and isinstance(data, dict):
        s, e = _obj_oku(data)
        if s is not None and e is not None and 0 <= s < e and (e - s) >= 5.0:
            sonuc["intro_start"], sonuc["intro_end"] = s, e

    return sonuc


def _harici_intro_getir(imdb_id, season, episode):
    """
    Gömülü MKV chapter bulunmadığında introdb.app (birincil) ve theintrodb.org (yedek)
    üzerinden ücretsiz ve anahtarsız intro başlangıç/bitiş saniyelerini getirir.
    """
    temiz_id = str(imdb_id or "").strip()
    if not temiz_id.startswith("tt"):
        return None
    try:
        s_no = int(season)
        e_no = int(episode)
    except Exception:
        return None
    if s_no < 1 or e_no < 1:
        return None

    anahtar = (temiz_id, s_no, e_no)
    if anahtar in _INTRO_CACHE:
        return _INTRO_CACHE[anahtar]

    endpointler = [
        f"https://api.introdb.app/segments?imdb_id={urllib.parse.quote(temiz_id)}&season={s_no}&episode={e_no}",
        f"https://api.theintrodb.org/v3/media?imdb_id={urllib.parse.quote(temiz_id)}&season={s_no}&episode={e_no}",
    ]
    ua = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"

    for url in endpointler:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=3.5) as resp:
                if getattr(resp, "status", 200) != 200:
                    continue
                veri = json.loads(resp.read().decode("utf-8", errors="ignore") or "{}")
                cues = _intro_segmenti_ayristir(veri)
                if cues.get("intro_start") is not None and cues.get("intro_end") is not None:
                    _INTRO_CACHE[anahtar] = cues
                    return cues
        except Exception:
            continue

    _INTRO_CACHE[anahtar] = None
    return None


def video_analiz_et(tam_yol, altyazi_cikart=False, imdb_id=None, season=None, episode=None):
    """MKV chapter işaretlerini, harici intro verilerini, toplam süreyi ve ses/altyazı izlerini okur."""
    tam_yol = os.path.normpath(tam_yol)
    ffprobe_bin = _binary_bul("ffprobe")
    cue_points = {"intro_start": None, "intro_end": None, "credits_start": None}
    toplam_sure = 0.0
    audio_tracks = []
    subtitle_tracks = []

    try:
        cmd = [
            ffprobe_bin, "-v", "quiet", "-print_format", "json",
            "-show_streams", "-show_format", "-show_chapters", tam_yol
        ]
        res_probe = subprocess.run(cmd, timeout=10, capture_output=True, **SUBPROCESS_FLAGS)
        probe_data = json.loads(res_probe.stdout.decode("utf-8", errors="ignore") or "{}")
        if not probe_data.get("streams"):
            cmd_streams = [
                ffprobe_bin, "-v", "quiet", "-print_format", "json",
                "-show_streams", tam_yol
            ]
            res_streams = subprocess.run(cmd_streams, timeout=8, capture_output=True, **SUBPROCESS_FLAGS)
            streams_data = json.loads(res_streams.stdout.decode("utf-8", errors="ignore") or "{}")
            if streams_data.get("streams"):
                probe_data["streams"] = streams_data["streams"]

        if "format" in probe_data and "duration" in probe_data["format"]:
            toplam_sure = float(probe_data["format"]["duration"])

        a_idx = 0
        s_idx = 0
        for stream in probe_data.get("streams", []):
            stype = stream.get("codec_type")
            stream_index = stream.get("index", 0)
            tags_low = {str(k).lower(): v for k, v in (stream.get("tags") or {}).items()}
            disposition = stream.get("disposition") or {}
            lang = tags_low.get("language") or ""
            title = tags_low.get("title") or ""

            if stype == "audio":
                etiket = _dil_etiketi_olustur(lang, title, "Ses Kanalı", a_idx + 1)
                audio_tracks.append({
                    "index": a_idx,
                    "stream_index": stream_index,
                    "language": lang.lower() if lang else "und",
                    "title": title,
                    "label": etiket,
                    "is_english": _ingilizce_mi(lang, title),
                    "is_default": disposition.get("default") == 1,
                })
                a_idx += 1

            elif stype == "subtitle":
                c_name = stream.get("codec_name", "").lower()
                if c_name in METIN_ALTYAZI_KODEKLERI:
                    subtitle_tracks.append({
                        "id": f"emb:{s_idx}:{stream_index}",
                        "source": "embedded",
                        "sub_index": s_idx,
                        "stream_index": stream_index,
                        "codec": c_name,
                        "language": lang.lower() if lang else "und",
                        "title": title,
                        "label": _altyazi_etiketi_olustur(lang, title, disposition, s_idx + 1),
                        "is_cc": _cc_sdh_mi(title, disposition),
                        "is_signs": _signs_songs_mu(title, disposition),
                        "is_english": _ingilizce_mi(lang, title),
                    })
                s_idx += 1

        for ch in probe_data.get("chapters", []):
            title = (ch.get("tags") or {}).get("title", "").lower()
            start = float(ch.get("start_time", 0))
            end = float(ch.get("end_time", 0))

            if any(k in title for k in ["intro", "opening", "op", "jenerik", "theme"]):
                cue_points["intro_start"] = start
                cue_points["intro_end"] = end
            elif any(k in title for k in ["credit", "ending", "ed", "kapanis"]):
                cue_points["credits_start"] = start
    except Exception:
        pass

    if (cue_points["intro_start"] is None or cue_points["intro_end"] is None) and imdb_id and season is not None and episode is not None:
        harici_cues = _harici_intro_getir(imdb_id, season, episode)
        if harici_cues:
            if harici_cues.get("intro_start") is not None and harici_cues.get("intro_end") is not None:
                cue_points["intro_start"] = harici_cues["intro_start"]
                cue_points["intro_end"] = harici_cues["intro_end"]
            if cue_points["credits_start"] is None and harici_cues.get("credits_start") is not None:
                cue_points["credits_start"] = harici_cues["credits_start"]

    is_anime_content = _dosya_veya_analizden_anime_mi(
        tam_yol,
        {"audio_tracks": audio_tracks, "subtitle_tracks": subtitle_tracks}
    )

    return {
        "subtitle_tracks": subtitle_tracks,
        "has_english_cc": any(st.get("is_cc") and st.get("is_english") for st in subtitle_tracks),
        "is_anime": is_anime_content,
        "cues": cue_points,
        "duration": toplam_sure,
        "audio_tracks": audio_tracks,
    }


def _dosya_veya_analizden_anime_mi(tam_yol, analiz=None):
    if analiz is None:
        analiz = video_analiz_et(tam_yol, altyazi_cikart=False)

    for a in analiz.get("audio_tracks", []):
        lang = (a.get("language") or "").lower()
        label = (a.get("label") or "").lower()
        if lang in ("jpn", "ja") or "japonca" in label or "japanese" in label:
            return True

    for s in analiz.get("subtitle_tracks", []):
        if s.get("codec") in ("ass", "ssa") or s.get("is_signs"):
            return True

    d_low = os.path.basename(tam_yol).lower()
    if any(k in d_low for k in ("dual audio", "dual-audio", "[subsplease]", "[erai-raws]", "[horriblesubs]", "[judas]", "[ember]", "-hodl")):
        return True
    return False
