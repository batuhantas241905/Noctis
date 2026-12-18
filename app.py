import os
import re
import sys
import json
import time
import atexit
import signal
import base64
import shutil
import difflib
import tempfile
import threading
import subprocess
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import requests
import webview

if sys.platform == "win32":
    import winreg
else:
    winreg = None

import database
import transcoder
import catalog
import mpv_player

VARSAYILAN_SURUM = "2.2.0"
VARSAYILAN_REPO = "batuhantas241905/medya-oynatici"
GITHUB_TOKEN = ""

IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000) if IS_WIN else 0
SUBPROCESS_FLAGS = {"creationflags": NO_WINDOW} if IS_WIN else {}

if getattr(sys, 'frozen', False):
    ANA_DIZIN = getattr(sys, '_MEIPASS', os.path.dirname(sys.executable))
else:
    ANA_DIZIN = os.path.dirname(os.path.abspath(__file__))

def kaynak_yolu(*parcalar):
    """Hem geliştirme ortamında hem PyInstaller (.app / _MEIPASS) paketinde kaynak yolunu çözer."""
    adaylar = [os.path.join(ANA_DIZIN, *parcalar)]
    if getattr(sys, 'frozen', False):
        exe_dir = os.path.dirname(sys.executable)
        adaylar.extend([
            os.path.join(exe_dir, *parcalar),
            os.path.normpath(os.path.join(exe_dir, "..", "Resources", *parcalar)),
            os.path.normpath(os.path.join(exe_dir, "..", "Frameworks", *parcalar)),
        ])
    for aday in adaylar:
        if os.path.exists(aday):
            return aday
    return adaylar[0]

def _surum_bilgisi_yukle():
    """Paket içi veya proje dizinindeki version.json dosyasından sürüm ve GitHub repo bilgisini okur."""
    surum = VARSAYILAN_SURUM
    repo = VARSAYILAN_REPO
    try:
        v_yol = kaynak_yolu("version.json")
        if os.path.isfile(v_yol):
            with open(v_yol, "r", encoding="utf-8") as f:
                veri = json.load(f)
            if isinstance(veri, dict):
                v_str = str(veri.get("version") or "").strip().lstrip("vV")
                r_str = str(veri.get("repo") or "").strip().strip("/")
                if v_str:
                    surum = v_str
                if r_str and "/" in r_str:
                    repo = r_str
    except Exception:
        pass
    return surum, repo

def _surum_tuplu(tag):
    """Sürüm metnini karşılaştırılabilir tam sayı demetine çevirir."""
    temiz = str(tag or "").strip().lstrip("vV")
    parcalar = re.findall(r"\d+", temiz)
    return tuple(int(p) for p in parcalar) if parcalar else (0,)

def _surum_daha_yeni_mi(yeni_tag, mevcut):
    t_yeni = _surum_tuplu(yeni_tag)
    t_mevcut = _surum_tuplu(mevcut)
    uzunluk = max(len(t_yeni), len(t_mevcut))
    t_yeni = t_yeni + (0,) * (uzunluk - len(t_yeni))
    t_mevcut = t_mevcut + (0,) * (uzunluk - len(t_mevcut))
    return t_yeni > t_mevcut

def _applications_noctis_icinde_mi():
    """Uygulamanın macOS /Applications/Noctis.app konumundan çalıştırılıp çalıştırılmadığını kontrol eder."""
    if not IS_MAC or not getattr(sys, "frozen", False):
        return False
    try:
        exe_real = os.path.realpath(sys.executable)
        return exe_real.startswith("/Applications/Noctis.app/")
    except Exception:
        return False

MEVCUT_SURUM, GITHUB_REPO_TAM = _surum_bilgisi_yukle()

def sistem_koyu_tema_mi():
    """Windows Registry veya macOS defaults üzerinden sistem temasını kontrol eder."""
    if IS_WIN and winreg is not None:
        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
            ) as key:
                val, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
                return val == 0
        except Exception:
            return True
    elif IS_MAC:
        try:
            res = subprocess.run(
                ["defaults", "read", "-g", "AppleInterfaceStyle"],
                capture_output=True, text=True, timeout=2
            )
            return res.returncode == 0 and "dark" in res.stdout.lower()
        except Exception:
            return True
    return True

def harici_medya_oynatici_bul():
    """Platforma göre kurulu medya oynatıcılarını (/Applications veya Program Files) tespit eder."""
    if IS_MAC:
        mac_oynaticilar = [
            Path("/Applications/IINA.app/Contents/MacOS/IINA"),
            Path("/Applications/VLC.app/Contents/MacOS/VLC"),
            Path("/Applications/mpv.app/Contents/MacOS/mpv"),
            Path.home() / "Applications" / "IINA.app" / "Contents" / "MacOS" / "IINA",
            Path.home() / "Applications" / "VLC.app" / "Contents" / "MacOS" / "VLC",
        ]
        for p in mac_oynaticilar:
            if p.exists():
                return str(p)
        for bin_name in ("iina", "mpv", "vlc"):
            found = shutil.which(bin_name)
            if found:
                return found
    elif IS_WIN:
        win_oynaticilar = [
            Path(r"C:\Program Files\VideoLAN\VLC\vlc.exe"),
            Path(r"C:\Program Files (x86)\VideoLAN\VLC\vlc.exe"),
            Path(r"C:\Program Files\MPC-HC\mpc-hc64.exe"),
        ]
        for p in win_oynaticilar:
            if p.exists():
                return str(p)
    return ""

def dosya_veya_url_ac(hedef):
    """Dosya, klasör veya magnet/URL bağlantısını işletim sistemine uygun şekilde açar."""
    try:
        if IS_WIN:
            os.startfile(hedef)
            return True
        elif IS_MAC:
            subprocess.Popen(["open", str(hedef)])
            return True
        else:
            subprocess.Popen(["xdg-open", str(hedef)])
            return True
    except Exception:
        try:
            import webbrowser
            return webbrowser.open(str(hedef))
        except Exception:
            return False

def qbittorrent_otomatik_bul():
    if IS_WIN and winreg is not None:
        try:
            with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r"magnet\shell\open\command") as key:
                cmd, _ = winreg.QueryValueEx(key, "")
                m = re.search(r'"([^"]+\.exe)"', cmd, re.IGNORECASE) or re.search(r'([^\s]+\.exe)', cmd, re.IGNORECASE)
                if m and Path(m.group(1)).exists():
                    return m.group(1)
        except Exception:
            pass

        local_appdata = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        roaming_appdata = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
        olasi_yollar = [
            Path(r"C:\Program Files\qBittorrent\qbittorrent.exe"),
            Path(r"C:\Program Files (x86)\qBittorrent\qbittorrent.exe"),
            local_appdata / "Programs" / "qBittorrent" / "qbittorrent.exe",
            roaming_appdata / "qBittorrent" / "qbittorrent.exe",
            Path(r"C:\Program Files\uTorrent\uTorrent.exe"),
            roaming_appdata / "uTorrent" / "uTorrent.exe",
        ]
        for p in olasi_yollar:
            if p.exists():
                return str(p)

    elif IS_MAC:
        home = Path.home()
        mac_adaylar = [
            Path("/Applications/qBittorrent.app/Contents/MacOS/qbittorrent"),
            Path("/Applications/qBittorrent.app"),
            home / "Applications" / "qBittorrent.app" / "Contents" / "MacOS" / "qbittorrent",
            home / "Applications" / "qBittorrent.app",
            Path("/Applications/Transmission.app/Contents/MacOS/Transmission"),
            Path("/Applications/Transmission.app"),
            Path("/Applications/uTorrent Web.app"),
            Path("/Applications/Folx.app"),
        ]
        for p in mac_adaylar:
            if p.exists():
                return str(p)
        which_qb = shutil.which("qbittorrent")
        if which_qb:
            return which_qb

    else:
        for bin_name in ("qbittorrent", "transmission-gtk", "transmission-qt", "deluge"):
            found = shutil.which(bin_name)
            if found:
                return found

    return ""

class Api:
    def __init__(self):
        self._son_imza = None
        self._izleyici_aktif = False
        self._aktif_izleme = {}
        self._izleme_lock = threading.Lock()
        self._kutuphane_lock = threading.Lock()
        self._kutuphane_son_dosyalar = None
        self._kutuphane_onbellek = None
        self._kapaniyor = False
        self._mpv = mpv_player.MpvPlayerManager(
            on_progress=self.ilerleme_kaydet,
            on_exit=self._mpv_kapandi,
        )

    def _mpv_kapandi(self, son_oturum=None):
        """mpv penceresi kapandığında son konumu veritabanına yazıp WAL'ı temizler."""
        if son_oturum and son_oturum.get("tam_yol") and float(son_oturum.get("time_pos") or 0) > 0:
            self.ilerleme_kaydet(
                son_oturum["tam_yol"],
                float(son_oturum["time_pos"]),
                float(son_oturum.get("duration") or 1.0),
                son_oturum.get("icerik_key", ""),
            )
        self.son_izlemeyi_kaydet()
        with self._izleme_lock:
            self._aktif_izleme.clear()
        database.veritabanini_kapat()

    def _klasor_imzasi_hesapla(self, klasor_yolu):
        try:
            p = Path(klasor_yolu)
            if not p.exists():
                return None
            skip_set = getattr(catalog, 'KLASOR_SKIP_SET', set())
            imza = []
            for kok, alt, dosyalar in os.walk(p):
                alt[:] = [d for d in alt if not d.startswith('.') and d.lower() not in skip_set]
                for d in dosyalar:
                    if d.lower().endswith(('.mp4', '.mkv', '.webm', '.avi', '.mov', '.m4v', '.srt', '.vtt')):
                        tam = os.path.join(kok, d)
                        try:
                            st = os.stat(tam)
                            imza.append((tam, st.st_size, int(st.st_mtime)))
                        except OSError:
                            pass
            imza.sort()
            return tuple(imza)
        except Exception:
            return None

    def _medya_dosyalari_imzasi(self, klasor_yolu):
        """Klasördeki tüm video dosyalarının (dosya_rel, tam_yol, boyut, mtime) listesini döndürür."""
        video_uzantilari = ('.mp4', '.mkv', '.webm', '.avi', '.mov')
        skip_set = getattr(catalog, 'KLASOR_SKIP_SET', set())
        sonuc = []
        for kok, alt, dosyalar in os.walk(klasor_yolu):
            alt[:] = [d for d in alt if not d.startswith('.') and d.lower() not in skip_set]
            for d in dosyalar:
                if d.lower().endswith(video_uzantilari):
                    tam = os.path.normpath(os.path.join(kok, d))
                    rel = os.path.relpath(tam, klasor_yolu).replace("\\", "/")
                    try:
                        st = os.stat(tam)
                        sonuc.append((rel, tam, st.st_size, int(st.st_mtime)))
                    except OSError:
                        sonuc.append((rel, tam, 0, 0))
        sonuc.sort(key=lambda x: x[0])
        return sonuc

    def _katalog_meta_onbellekle(self, katalog_res):
        """Mevcut yerel yapımların Cinemeta meta verilerini meta_onbellek tablosuna kaydeder."""
        if not isinstance(katalog_res, dict):
            return
        for yapim in katalog_res.get("diziler") or []:
            if not isinstance(yapim, dict):
                continue
            eslesme_ad = str(yapim.get("yerel_eslesme_adi") or yapim.get("baslik") or "").strip().lower()
            if not eslesme_ad or str(yapim.get("id") or "").startswith("local_"):
                continue
            kopya = dict(yapim)
            if isinstance(yapim.get("sezonlar"), dict):
                temiz_sezonlar = {}
                for s_k, eps in yapim["sezonlar"].items():
                    temiz_sezonlar[s_k] = [
                        {
                            "sezon": ep.get("sezon"),
                            "bolum": ep.get("bolum"),
                            "etiket": ep.get("etiket"),
                            "baslik": ep.get("baslik"),
                            "afis": ep.get("afis", ""),
                            "tarih": ep.get("tarih", ""),
                            "ozet": ep.get("ozet", ""),
                            "stremio_id": ep.get("stremio_id", ""),
                            "indirildi": False,
                        }
                        for ep in (eps or [])
                    ]
                kopya["sezonlar"] = temiz_sezonlar
            database.meta_onbellek_kaydet(f"local_meta:{eslesme_ad}", kopya)

    def _arka_plan_izleyici_baslat(self):
        if self._izleyici_aktif:
            return
        self._izleyici_aktif = True

        def _izle():
            while True:
                time.sleep(3.5)
                if self._kapaniyor:
                    return
                try:
                    ayarlar = database.ayarlari_getir()
                    klasor = ayarlar.get('son_klasor', '')
                    if not klasor or not Path(klasor).exists():
                        continue
                    yeni_imza = self._klasor_imzasi_hesapla(klasor)
                    if self._kapaniyor:
                        return
                    if self._son_imza is not None and yeni_imza != self._son_imza:
                        self._son_imza = yeni_imza
                        if webview.windows and not self._kapaniyor:
                            webview.windows[0].evaluate_js("if(window.arkaPlanKutuphaneYenile) window.arkaPlanKutuphaneYenile();")
                    elif self._son_imza is None:
                        self._son_imza = yeni_imza
                except Exception:
                    pass

        threading.Thread(target=_izle, daemon=True).start()

    def kutuphane_senkronize_et(self):
        return self.kutuphane_yenile(onbellek_atla=True)

    def kutuphane_yenile(self, onbellek_atla=True):
        """
        Yerel medya klasörünü (izleme ve yapim_ayarlari kayıtlarına dokunmadan) tarar;
        önbellekte olmayan yeni yapımlar için eksik Cinemeta afiş ve meta verilerini çeker.
        """
        with self._kutuphane_lock:
            try:
                ayarlar_dict = database.ayarlari_getir()
                son_klasor = ayarlar_dict.get('son_klasor', '')
                if not son_klasor or not Path(son_klasor).exists():
                    return {"durum": "klasor_yok"}

                transcoder.aktif_klasor_guncelle(son_klasor)
                self._son_imza = self._klasor_imzasi_hesapla(son_klasor)
                dosya_kayitlari = self._medya_dosyalari_imzasi(son_klasor)

                if (
                    not onbellek_atla
                    and self._kutuphane_onbellek is not None
                    and self._kutuphane_son_dosyalar == dosya_kayitlari
                ):
                    res = dict(self._kutuphane_onbellek)
                    res = database.izleme_ilerlemelerini_birlestir(res)
                    res["ayarlar"] = ayarlar_dict
                    res["mevcut_surum"] = MEVCUT_SURUM
                    res["izleme_listesi"] = database.izleme_listesini_getir()
                    return res

                kesif = (self._kutuphane_onbellek or {}).get("kesif") or catalog.cinemeta_katalog_getir("top")
                if not dosya_kayitlari:
                    res = {"durum": "bos", "klasor": son_klasor, "diziler": [], "devam_edenler": [], "kesif": kesif}
                    self._kutuphane_son_dosyalar = dosya_kayitlari
                    self._kutuphane_onbellek = res
                    res["ayarlar"] = ayarlar_dict
                    res["mevcut_surum"] = MEVCUT_SURUM
                    res["izleme_listesi"] = database.izleme_listesini_getir()
                    return res

                mevcut_harita = {}
                for yapim in (self._kutuphane_onbellek or {}).get("diziler") or []:
                    es_ad = str(yapim.get("yerel_eslesme_adi") or yapim.get("baslik") or "").strip().lower()
                    if es_ad and not str(yapim.get("id") or "").startswith("local_"):
                        mevcut_harita[es_ad] = yapim

                gruplar = {}
                for dosya_rel, tam_yol, _, _ in dosya_kayitlari:
                    dosya_adi = os.path.basename(dosya_rel)
                    dizi_adi, ep_tag, ep_title, s_no, b_no, is_series, dosya_yili = catalog.dosya_bilgisi_cikar(dosya_adi)
                    ep_obj = {
                        "dosya_rel": dosya_rel,
                        "tam_yol": tam_yol,
                        "dosya_adi": dosya_adi,
                        "etiket": ep_tag,
                        "baslik": ep_title,
                        "sezon": s_no,
                        "bolum": b_no,
                        "is_series": is_series,
                        "yil": dosya_yili,
                        "kaldigi": 0.0,
                        "toplam": 1.0,
                        "yuzde": 0,
                        "dizi_adi": dizi_adi,
                    }
                    gruplar.setdefault(dizi_adi, []).append(ep_obj)

                def _yapimi_hazirla(dizi_adi):
                    local_bolumler = gruplar[dizi_adi]
                    is_series = any(ep["is_series"] for ep in local_bolumler)
                    dosya_yili = next((ep["yil"] for ep in local_bolumler if ep.get("yil")), "")
                    ad_low = dizi_adi.strip().lower()

                    detay = None
                    kayitli_ram = mevcut_harita.get(ad_low)
                    if kayitli_ram and kayitli_ram.get("afis"):
                        detay = json.loads(json.dumps(kayitli_ram))
                    else:
                        kayitli_db = database.meta_onbellek_getir(f"local_meta:{ad_low}")
                        if kayitli_db and kayitli_db.get("afis") and not str(kayitli_db.get("id") or "").startswith("local_"):
                            detay = kayitli_db

                    if detay is None:
                        arama_sonuclari = catalog.stremio_evrensel_arama(dizi_adi)
                        en_iyi = None
                        en_yuksek = -1
                        for r in arama_sonuclari:
                            sim = difflib.SequenceMatcher(None, ad_low, r["baslik"].lower().strip()).ratio()
                            if sim < 0.35:
                                continue
                            skor = sim * 100 + (30 if ((is_series and r["type"] == "series") or (not is_series and r["type"] == "movie")) else -30)
                            r_yil = str(r.get("yil", ""))[:4]
                            if dosya_yili and r_yil and dosya_yili == r_yil:
                                skor += 40
                            try:
                                skor += float(r.get("puan", 0))
                            except Exception:
                                pass
                            if skor > en_yuksek:
                                en_yuksek = skor
                                en_iyi = r
                        if en_iyi:
                            detay = catalog.stremio_tam_detay_getir(en_iyi["id"], en_iyi["type"])

                    if detay:
                        detay["yerel"] = True
                        detay["indirildi"] = True
                        detay["yerel_eslesme_adi"] = dizi_adi
                        if detay.get("type") == "movie":
                            detay["tam_yol"] = local_bolumler[0]["tam_yol"]
                            detay["dosya_rel"] = local_bolumler[0]["dosya_rel"]
                            detay["kaldigi"] = local_bolumler[0]["kaldigi"]
                            detay["toplam"] = local_bolumler[0]["toplam"]
                            detay["yuzde"] = local_bolumler[0]["yuzde"]
                        else:
                            sezonlar = detay.get("sezonlar") or {}
                            for s_k, eps in sezonlar.items():
                                for ep in eps:
                                    ep["indirildi"] = False
                                    ep.pop("tam_yol", None)
                                    ep.pop("dosya_rel", None)
                            for loc_ep in local_bolumler:
                                s_key = f"Sezon {loc_ep['sezon']}"
                                if s_key not in sezonlar:
                                    sezonlar[s_key] = []
                                var_olan = next((x for x in sezonlar[s_key] if x.get("bolum") == loc_ep["bolum"]), None)
                                if var_olan:
                                    var_olan["indirildi"] = True
                                    var_olan["tam_yol"] = loc_ep["tam_yol"]
                                    var_olan["dosya_rel"] = loc_ep["dosya_rel"]
                                else:
                                    sezonlar[s_key].append({
                                        "sezon": loc_ep["sezon"],
                                        "bolum": loc_ep["bolum"],
                                        "etiket": loc_ep["etiket"],
                                        "baslik": loc_ep["baslik"],
                                        "afis": "",
                                        "tarih": "",
                                        "indirildi": True,
                                        "tam_yol": loc_ep["tam_yol"],
                                        "dosya_rel": loc_ep["dosya_rel"],
                                        "kaldigi": 0.0,
                                        "toplam": 1.0,
                                        "yuzde": 0,
                                    })
                            for s_key in sezonlar:
                                sezonlar[s_key].sort(key=lambda x: x.get("bolum") or 0)
                            detay["sezonlar"] = sezonlar
                            detay["toplam_sezon"] = len(sezonlar)
                        return detay

                    sezonlar_dict = {}
                    for ep in local_bolumler:
                        s_key = f"Sezon {ep['sezon']}"
                        ep["indirildi"] = True
                        sezonlar_dict.setdefault(s_key, []).append(ep)
                    return {
                        "id": f"local_{dizi_adi}",
                        "type": "series" if is_series else "movie",
                        "baslik": dizi_adi,
                        "afis": "https://images.unsplash.com/photo-1574375927938-d5a98e8ffe85?w=600&auto=format&fit=crop&q=60",
                        "arkaplan": "https://images.unsplash.com/photo-1574375927938-d5a98e8ffe85?w=600&auto=format&fit=crop&q=60",
                        "ozet": "Yerel arşivinizdeki yapım.",
                        "puan": "Yerel",
                        "yil": dosya_yili or "Yerel",
                        "sure": "—",
                        "turler": ["Yerel Video"],
                        "oyuncular": [],
                        "sezonlar": sezonlar_dict,
                        "toplam_sezon": len(sezonlar_dict),
                        "tum_bolumler": local_bolumler,
                        "yerel": True,
                        "indirildi": True,
                        "tam_yol": local_bolumler[0]["tam_yol"] if not is_series else None,
                        "dosya_rel": local_bolumler[0]["dosya_rel"] if not is_series else None,
                        "kaldigi": 0.0,
                        "toplam": 1.0,
                        "yuzde": 0,
                    }

                dizi_isimleri = list(gruplar.keys())
                with ThreadPoolExecutor(max_workers=6) as executor:
                    sonuc_diziler = list(executor.map(_yapimi_hazirla, dizi_isimleri))

                res = {
                    "durum": "basarili",
                    "klasor": son_klasor,
                    "diziler": sonuc_diziler,
                    "devam_edenler": [],
                    "kesif": kesif,
                }
                res = database.izleme_ilerlemelerini_birlestir(res)
                self._katalog_meta_onbellekle(res)
                self._kutuphane_son_dosyalar = dosya_kayitlari
                self._kutuphane_onbellek = dict(res)
                res["ayarlar"] = ayarlar_dict
                res["mevcut_surum"] = MEVCUT_SURUM
                res["izleme_listesi"] = database.izleme_listesini_getir()
                return res
            except Exception as e:
                return {"durum": "hata", "mesaj": str(e)}

    def baslangic_kontrol(self):
        try:
            ayarlar_dict = database.ayarlari_getir()
            son_klasor = ayarlar_dict.get('son_klasor', '')
            izleme_listesi = database.izleme_listesini_getir()

            if not ayarlar_dict.get('torrent_client_path'):
                otomatik_qb = qbittorrent_otomatik_bul()
                if otomatik_qb:
                    ayarlar_dict['torrent_client_path'] = otomatik_qb
                    database.ayar_kaydet('torrent_client_path', otomatik_qb)

            ayarlar_dict['koyu_tema'] = "1" if sistem_koyu_tema_mi() else "0"
            ayarlar_dict['harici_oynatici'] = harici_medya_oynatici_bul()

            self._arka_plan_izleyici_baslat()

            if son_klasor and Path(son_klasor).exists():
                transcoder.aktif_klasor_guncelle(son_klasor)
                self._son_imza = self._klasor_imzasi_hesapla(son_klasor)
                self._kutuphane_son_dosyalar = self._medya_dosyalari_imzasi(son_klasor)
                res = catalog.yerel_klasor_tara(son_klasor)
                res = database.izleme_ilerlemelerini_birlestir(res)
                self._katalog_meta_onbellekle(res)
                self._kutuphane_onbellek = dict(res)
                res["ayarlar"] = ayarlar_dict
                res["mevcut_surum"] = MEVCUT_SURUM
                res["izleme_listesi"] = izleme_listesi
                return res
            return {
                "durum": "klasor_yok",
                "ayarlar": ayarlar_dict,
                "mevcut_surum": MEVCUT_SURUM,
                "diziler": [],
                "kesif": catalog.cinemeta_katalog_getir("top"),
                "izleme_listesi": izleme_listesi
            }
        except Exception as e:
            return {"durum": "hata", "mesaj": str(e), "mevcut_surum": MEVCUT_SURUM}

    def klasor_sec(self):
        try:
            secilen = webview.windows[0].create_file_dialog(webview.FOLDER_DIALOG)
            if not secilen:
                return {"durum": "iptal"}
            
            klasor_yolu = str(Path(secilen[0]))
            transcoder.aktif_klasor_guncelle(klasor_yolu)
            database.ayar_kaydet('son_klasor', klasor_yolu)
            self._kutuphane_son_dosyalar = self._medya_dosyalari_imzasi(klasor_yolu)
            res = catalog.yerel_klasor_tara(klasor_yolu)
            res = database.izleme_ilerlemelerini_birlestir(res)
            self._katalog_meta_onbellekle(res)
            self._kutuphane_onbellek = dict(res)
            res["izleme_listesi"] = database.izleme_listesini_getir()
            return res
        except Exception as e:
            return {"durum": "hata", "mesaj": str(e)}

    def torrent_istemci_sec(self):
        try:
            if IS_WIN:
                file_types = ('Çalıştırılabilir Dosyalar (*.exe)', 'Tüm Dosyalar (*.*)')
                baslangic_dizin = ""
            elif IS_MAC:
                file_types = ('Uygulamalar (*.app)', 'Tüm Dosyalar (*.*)')
                baslangic_dizin = "/Applications"
            else:
                file_types = ('Tüm Dosyalar (*.*)',)
                baslangic_dizin = ""

            secilen = webview.windows[0].create_file_dialog(
                webview.OPEN_DIALOG,
                directory=baslangic_dizin,
                file_types=file_types
            )
            if secilen:
                secilen_exe = str(Path(secilen[0]))
                database.ayar_kaydet('torrent_client_path', secilen_exe)
                return {"durum": "basarili", "yol": secilen_exe}
            return {"durum": "iptal"}
        except Exception as e:
            return {"durum": "hata", "mesaj": str(e)}

    def evrensel_arama(self, kelime):
        return catalog.stremio_evrensel_arama(kelime)

    def cevrimici_detay_getir(self, item_id, item_type="series"):
        return catalog.stremio_tam_detay_getir(item_id, item_type)

    def benzer_filmleri_getir(self, turler, haric_id=""):
        return catalog.benzer_filmleri_getir(turler, haric_id)

    def kategoriye_gore_getir(self, tur_kodu):
        return catalog.cinemeta_tur_filtrele(tur_kodu)

    def liste_degistir(self, item):
        return database.liste_ekle_cikar(item)

    def listeyi_getir(self):
        return database.izleme_listesini_getir()

    def _tek_video_ve_altyazilarini_sil(self, video_yolu, ana_medya_klasoru):
        """
        Verilen video dosyasını, ona ait tüm yan altyazı dosyalarını (.srt, .vtt, .extracted.vtt,
        .dubtitle.vtt, .dub_whisper.vtt, .sub_*.extracted.vtt) ve geçici (.!qB/.part) dosyalarını siler.
        Eğer bulunduğu alt klasör tamamen boş kaldıysa (veya sadece gizli .DS_Store kaldıysa)
        ana medya klasörüne kadar olan boş alt klasörleri de temizler.
        """
        if not video_yolu:
            return 0
        v_path = Path(video_yolu)
        klasor = v_path.parent
        temel_isim = v_path.stem
        silinen_sayisi = 0

        # Eğer silinecek dosya şu an mpv içinde oynatılıyorsa durdur
        if self._mpv.oynatilan_yol() == os.path.normpath(str(v_path)):
            self._mpv.durdur(hizli=False)

        # 1. Video dosyasını ve aynı temel isimle başlayan tüm yan altyazı dosyalarını sil
        if klasor.exists() and klasor.is_dir():
            temel_low = temel_isim.lower()
            yan_uzantilar = ('.srt', '.vtt', '.ass', '.ssa', '.sub', '.idx', '.!qb', '.part', '.tmp')
            for f_item in list(klasor.iterdir()):
                if not f_item.is_file():
                    continue
                f_name = f_item.name
                f_low = f_name.lower()
                if f_item.resolve() == v_path.resolve() or f_name == v_path.name:
                    try:
                        f_item.unlink()
                        silinen_sayisi += 1
                    except Exception:
                        pass
                elif f_low.startswith(temel_low) and (
                    f_low.endswith(yan_uzantilar)
                    or '.extracted.vtt' in f_low
                    or '.dubtitle.vtt' in f_low
                    or '.dub_whisper.vtt' in f_low
                ):
                    try:
                        f_item.unlink()
                    except Exception:
                        pass

        # 2. Klasör tamamen boş kaldıysa (ana medya klasörü hariç) boş klasörü ve üst boş klasörleri temizle
        try:
            ana_resolved = Path(ana_medya_klasoru).resolve() if ana_medya_klasoru else None
            curr_dir = klasor.resolve()
            while curr_dir.exists() and curr_dir.is_dir() and (ana_resolved is None or curr_dir != ana_resolved):
                if ana_resolved and ana_resolved not in curr_dir.parents:
                    break
                kalanlar = [x for x in curr_dir.iterdir() if x.name not in ('.DS_Store', 'Thumbs.db', 'desktop.ini')]
                if len(kalanlar) == 0:
                    for cop in list(curr_dir.iterdir()):
                        try:
                            cop.unlink()
                        except Exception:
                            pass
                    curr_dir.rmdir()
                    curr_dir = curr_dir.parent
                else:
                    break
        except Exception:
            pass

        return silinen_sayisi

    def bolum_sil(self, dosya_yolu):
        try:
            if not dosya_yolu:
                return {"durum": "hata", "mesaj": "Silinecek dosya yolu belirtilmedi."}
            ayarlar_dict = database.ayarlari_getir()
            son_klasor = ayarlar_dict.get('son_klasor', '')

            self._tek_video_ve_altyazilarini_sil(dosya_yolu, son_klasor)
            database.izleme_kaydi_sil([dosya_yolu])

            if son_klasor and Path(son_klasor).exists():
                res = self.kutuphane_yenile(onbellek_atla=False)
                return {"durum": "basarili", "veri": res}
            return {"durum": "basarili", "veri": None}
        except Exception as e:
            return {"durum": "hata", "mesaj": str(e)}

    def sezon_sil(self, dosya_yollari):
        try:
            if not dosya_yollari or not isinstance(dosya_yollari, list):
                return {"durum": "hata", "mesaj": "Silinecek sezon bölümleri bulunamadı."}
            ayarlar_dict = database.ayarlari_getir()
            son_klasor = ayarlar_dict.get('son_klasor', '')

            for yol in dosya_yollari:
                if yol:
                    self._tek_video_ve_altyazilarini_sil(yol, son_klasor)
            database.izleme_kaydi_sil(dosya_yollari)

            if son_klasor and Path(son_klasor).exists():
                res = self.kutuphane_yenile(onbellek_atla=False)
                return {"durum": "basarili", "veri": res}
            return {"durum": "basarili", "veri": None}
        except Exception as e:
            return {"durum": "hata", "mesaj": str(e)}

    def magnet_yakala_ve_baslat(self, imdb_id, item_type, season=None, episode=None, is_season_pack=False):
        res = catalog.torrentio_en_iyi_magnet_getir(imdb_id, season, episode, is_season_pack)
        if res.get("durum") == "basarili":
            magnet = res.get("magnet")
            ayarlar_dict = database.ayarlari_getir()
            client_exe = ayarlar_dict.get('torrent_client_path', '')
            if not client_exe or not Path(client_exe).exists():
                client_exe = qbittorrent_otomatik_bul()

            save_path = ayarlar_dict.get('son_klasor', '')
            firlatildi = False

            if client_exe and Path(client_exe).exists():
                try:
                    client_path = Path(client_exe)
                    if IS_MAC and client_path.suffix == ".app":
                        ic_binary = client_path / "Contents" / "MacOS" / "qbittorrent"
                        if ic_binary.exists():
                            cmd = [str(ic_binary)]
                            if save_path and Path(save_path).is_dir():
                                cmd.append(f"--save-path={save_path}")
                            cmd.append(magnet)
                        else:
                            cmd = ["open", "-a", str(client_path), magnet]
                    else:
                        cmd = [str(client_path)]
                        if save_path and Path(save_path).is_dir():
                            cmd.append(f"--save-path={save_path}")
                        cmd.append(magnet)
                    subprocess.Popen(cmd, **SUBPROCESS_FLAGS)
                    firlatildi = True
                except Exception:
                    pass

            if not firlatildi:
                firlatildi = dosya_veya_url_ac(magnet)

            res["firlatildi"] = firlatildi
        return res

    def guncelleme_denetle(self):
        try:
            mevcut_surum, repo = _surum_bilgisi_yukle()
            if not repo:
                return {"var": False}
            url = f"https://api.github.com/repos/{repo}/releases/latest"
            headers = {"Accept": "application/vnd.github+json"}
            if GITHUB_TOKEN:
                headers["Authorization"] = f"Bearer {GITHUB_TOKEN}"
            res = requests.get(url, headers=headers, timeout=5)
            if res.status_code != 200:
                return {"var": False}
            veri = res.json() or {}
            yeni_tag = str(veri.get("tag_name") or "").strip()
            if not yeni_tag or not _surum_daha_yeni_mi(yeni_tag, mevcut_surum):
                return {"var": False}

            zip_adaylar = []
            for asset in veri.get("assets", []) or []:
                asset_name = str(asset.get("name") or "")
                low = asset_name.lower()
                if not low.endswith(".zip"):
                    continue
                dl_url = asset.get("browser_download_url") or asset.get("url") or ""
                if not dl_url:
                    continue
                oncelik = (
                    ("noctis" in low) * 4
                    + ("arm64" in low) * 2
                    + ("mac" in low or "darwin" in low)
                )
                zip_adaylar.append((oncelik, dl_url, asset_name))

            zip_adaylar.sort(key=lambda x: x[0], reverse=True)
            secilen_url = zip_adaylar[0][1] if zip_adaylar else ""
            secilen_ad = zip_adaylar[0][2] if zip_adaylar else ""
            release_url = veri.get("html_url") or f"https://github.com/{repo}/releases/latest"

            return {
                "var": True,
                "mevcut_surum": mevcut_surum,
                "yeni_surum": yeni_tag,
                "notlar": (veri.get("body") or "Yeni güncellemeler ve iyileştirmeler.").strip(),
                "asset_url": secilen_url,
                "asset_name": secilen_ad,
                "release_url": release_url,
            }
        except Exception:
            return {"var": False}

    def guncellemeyi_baslat(self, asset_url="", release_url=""):
        try:
            _, repo = _surum_bilgisi_yukle()
            hedef_release_url = str(release_url or f"https://github.com/{repo}/releases/latest").strip()

            # /Applications/Noctis.app dışındaysa veya .zip dosyası yoksa tarayıcıda release sayfasını aç
            if not _applications_noctis_icinde_mi() or not asset_url:
                try:
                    if not webbrowser.open(hedef_release_url):
                        dosya_veya_url_ac(hedef_release_url)
                except Exception:
                    dosya_veya_url_ac(hedef_release_url)
                return {"durum": "tarayici_acildi", "mesaj": "Sürüm sayfası tarayıcıda açıldı."}

            headers = {"Accept": "application/octet-stream"}
            if GITHUB_TOKEN:
                headers["Authorization"] = f"Bearer {GITHUB_TOKEN}"
            res = requests.get(asset_url, headers=headers, stream=True, timeout=120)
            if res.status_code != 200:
                webbrowser.open(hedef_release_url)
                return {"durum": "tarayici_acildi", "mesaj": "İndirme başarısız olduğu için sürüm sayfası tarayıcıda açıldı."}

            tmp_kok = Path(tempfile.gettempdir()) / f"noctis_update_{int(time.time() * 1000)}"
            extract_dir = tmp_kok / "extracted"
            os.makedirs(extract_dir, exist_ok=True)
            zip_yolu = tmp_kok / "Noctis_update.zip"

            with open(zip_yolu, "wb") as f:
                for chunk in res.iter_content(chunk_size=1024 * 64):
                    if chunk:
                        f.write(chunk)

            cikti = subprocess.run(["ditto", "-xk", str(zip_yolu), str(extract_dir)], capture_output=True)
            if cikti.returncode != 0:
                cikti_unzip = subprocess.run(["unzip", "-q", "-o", str(zip_yolu), "-d", str(extract_dir)], capture_output=True)
                if cikti_unzip.returncode != 0:
                    shutil.rmtree(tmp_kok, ignore_errors=True)
                    webbrowser.open(hedef_release_url)
                    return {"durum": "tarayici_acildi", "mesaj": "Arşiv açılamadığı için sürüm sayfası açıldı."}

            yeni_app = None
            for aday in extract_dir.rglob("*.app"):
                if aday.name == "Noctis.app":
                    yeni_app = aday
                    break
                if yeni_app is None:
                    yeni_app = aday

            if not yeni_app or not yeni_app.is_dir():
                shutil.rmtree(tmp_kok, ignore_errors=True)
                webbrowser.open(hedef_release_url)
                return {"durum": "tarayici_acildi", "mesaj": "Paket içinde Noctis.app bulunamadı, tarayıcıda açıldı."}

            transcoder.aktif_transcode_durdur(onbellek_temizle=True)
            script_yolu = tmp_kok / "apply_update.sh"
            script_icerik = f"""#!/bin/bash
sleep 1
rm -rf "/Applications/Noctis.app"
mv "{yeni_app}" "/Applications/Noctis.app"
xattr -cr "/Applications/Noctis.app"
open -a "/Applications/Noctis.app"
rm -rf "{tmp_kok}"
"""
            with open(script_yolu, "w", encoding="utf-8") as sf:
                sf.write(script_icerik)
            os.chmod(script_yolu, 0o755)

            subprocess.Popen(
                ["/bin/bash", str(script_yolu)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            kapanis_timer = threading.Timer(0.3, lambda: os._exit(0))
            kapanis_timer.daemon = True
            kapanis_timer.start()
            return {"durum": "baslatildi", "mesaj": "Güncelleme uygulanıyor, Noctis yeniden başlatılıyor..."}
        except Exception:
            try:
                _, repo = _surum_bilgisi_yukle()
                webbrowser.open(str(release_url or f"https://github.com/{repo}/releases/latest"))
            except Exception:
                pass
            return {"durum": "tarayici_acildi", "mesaj": "Sürüm sayfası tarayıcıda açıldı."}

    def ayar_kaydet(self, k, v): return database.ayar_kaydet(k, v)
    def yapim_ayari_getir(self, yapim_key): return database.yapim_ayari_getir(yapim_key)
    def yapim_ayari_kaydet(self, yapim_key, ayarlar): return database.yapim_ayari_kaydet(yapim_key, ayarlar)
    def altyazi_gecikmesi_getir(self, yol): return database.altyazi_gecikmesi_getir(yol)
    def altyazi_gecikmesi_kaydet(self, yol, gecikme_sn): return database.altyazi_gecikmesi_kaydet(yol, gecikme_sn)
    def son_saniyeyi_getir(self, yol, icerik_key=""): return database.son_saniyeyi_getir(yol, icerik_key)
    def ilerleme_kaydet(self, yol, suan, top, icerik_key=""):
        try:
            suan_f = float(suan or 0)
            top_f = float(top or 1)
        except Exception:
            suan_f, top_f = 0.0, 1.0
        if yol and suan_f > 0:
            with self._izleme_lock:
                self._aktif_izleme = {
                    "dosya_yolu": str(yol),
                    "suan": suan_f,
                    "toplam": top_f if top_f > 0 else 1.0,
                    "icerik_key": str(icerik_key or ""),
                }
        return database.ilerleme_kaydet(yol, suan, top, icerik_key)

    def son_izlemeyi_kaydet(self):
        with self._izleme_lock:
            kayit = dict(self._aktif_izleme) if self._aktif_izleme else None
        if not kayit or not kayit.get("dosya_yolu"):
            return False
        try:
            suan_f = float(kayit.get("suan") or 0)
            top_f = float(kayit.get("toplam") or 1)
            if suan_f > 0:
                return database.ilerleme_kaydet(
                    kayit["dosya_yolu"], suan_f, top_f, kayit.get("icerik_key", "")
                )
        except Exception:
            pass
        return False

    def mpv_oynat(self, ep_bilgi):
        if not isinstance(ep_bilgi, dict):
            return {"durum": "hata", "mesaj": "Geçersiz bölüm bilgisi."}
        return self._mpv.baslat(
            tam_yol=ep_bilgi.get("tam_yol"),
            baslik=ep_bilgi.get("baslik", ""),
            yapim_key=ep_bilgi.get("yapim_key", ""),
            icerik_key=ep_bilgi.get("icerik_key", ""),
            imdb_id=ep_bilgi.get("imdb_id"),
            season=ep_bilgi.get("sezon"),
            episode=ep_bilgi.get("bolum"),
            item_type=ep_bilgi.get("item_type", "series"),
            kaldigi=ep_bilgi.get("kaldigi", 0.0),
            toplam=ep_bilgi.get("toplam", 0.0),
        )

    def mpv_durum_getir(self):
        return self._mpv.durum_getir()

    def mpv_introyu_atla(self):
        return self._mpv.introyu_atla()

    def mpv_durdur(self):
        self._mpv.durdur(hizli=False)
        self.son_izlemeyi_kaydet()
        with self._izleme_lock:
            self._aktif_izleme.clear()
        database.veritabanini_kapat()
        return True

    def mpv_altyazi_senkronla(self, no_split=False):
        durum = self._mpv.durum_getir()
        if not durum.get("aktif") or not durum.get("tam_yol"):
            return {"durum": "hata", "mesaj": "Senkronlanacak aktif mpv oynatması yok."}

        self._mpv.sync_durumu_ayarla(True)
        self._mpv.bildirim_goster("Altyazı alass ile senkronlanıyor...", 4000)
        try:
            giris_srt = self._mpv.aktif_harici_altyazi_yolu() or durum.get("active_sub_path") or None
            sonuc = transcoder.altyaziyi_alass_ile_senkronla(
                durum["tam_yol"],
                giris_altyazi_yolu=giris_srt,
                no_split=bool(no_split),
                imdb_id=durum.get("imdb_id"),
                season=durum.get("sezon"),
                episode=durum.get("bolum"),
                item_type=durum.get("item_type", "series"),
            )
            if sonuc.get("durum") == "tamam" and sonuc.get("srt_yolu"):
                self._mpv.altyazi_ekle_canli(
                    sonuc["srt_yolu"],
                    bildirim="Altyazı sese oturtuldu ✓",
                )
            elif sonuc.get("mesaj"):
                self._mpv.bildirim_goster(sonuc["mesaj"], 3500)
            return sonuc
        finally:
            self._mpv.sync_durumu_ayarla(False)

    def video_analiz_et(self, yol, imdb_id=None, season=None, episode=None):
        return transcoder.video_analiz_et(yol, altyazi_cikart=False, imdb_id=imdb_id, season=season, episode=episode)
    def oynatici_durdur(self):
        return self.mpv_durdur()
    def geri_don(self):
        return self.mpv_durdur()
    def oynatici_hata_logla(self, kod, mesaj, src=""):
        print(f"[HTML5 VIDEO HATA] code={kod} | message={mesaj} | src={src}", file=sys.stderr, flush=True)
        return True
    def oynatici_bilgi_logla(self, mesaj):
        print(f"[HTML5 VIDEO] {mesaj}", flush=True)
        return True
    def tam_ekran_degistir(self):
        if webview.windows: webview.windows[0].toggle_fullscreen()
        return True
    def tam_ekrandan_cik(self):
        if webview.windows and webview.windows[0].fullscreen: webview.windows[0].fullscreen = False
        return True

def arayuz_hazirla():
    ui_dir = kaynak_yolu("ui")
    with open(os.path.join(ui_dir, "index.html"), "r", encoding="utf-8") as f:
        html = f.read()
    with open(os.path.join(ui_dir, "style.css"), "r", encoding="utf-8") as f:
        css = f.read()
    with open(os.path.join(ui_dir, "app.js"), "r", encoding="utf-8") as f:
        js = f.read()

    logo_path = os.path.join(ui_dir, "logo.png")
    if os.path.isfile(logo_path):
        try:
            with open(logo_path, "rb") as lf:
                logo_b64 = base64.b64encode(lf.read()).decode("ascii")
            logo_data_uri = f"data:image/png;base64,{logo_b64}"
            html = html.replace('href="logo.png"', f'href="{logo_data_uri}"')
            html = html.replace('src="logo.png"', f'src="{logo_data_uri}"')
        except Exception:
            pass

    html = html.replace('<link rel="stylesheet" href="style.css">', f'<style>{css}</style>')
    html = html.replace('<script src="app.js"></script>', f'<script>{js}</script>')
    return html

if __name__ == '__main__':
    api = Api()
    tam_html = arayuz_hazirla()
    window = webview.create_window(
        'Noctis',
        html=tam_html,
        js_api=api,
        width=1340,
        height=860,
        background_color='#141414'
    )
    _kapanis_kilidi = threading.Lock()
    _kapanis_durumu = {"yapildi": False}

    def _temiz_kapanis(zorla_cikis=True):
        with _kapanis_kilidi:
            if _kapanis_durumu["yapildi"]:
                if zorla_cikis:
                    os._exit(0)
                return
            _kapanis_durumu["yapildi"] = True
            api._kapaniyor = True

        try:
            api._mpv.durdur(hizli=True)
        except Exception:
            pass
        try:
            api.son_izlemeyi_kaydet()
        except Exception:
            pass
        try:
            database.veritabanini_kapat()
        except Exception:
            pass
        try:
            transcoder.aktif_transcode_durdur(onbellek_temizle=True, hizli=True)
        except Exception:
            pass
        try:
            sys.stdout.flush()
            sys.stderr.flush()
        except Exception:
            pass
        if zorla_cikis:
            os._exit(0)

    window.events.closing += lambda: _temiz_kapanis(zorla_cikis=True)
    window.events.closed += lambda: _temiz_kapanis(zorla_cikis=True)
    atexit.register(_temiz_kapanis, False)
    try:
        signal.signal(signal.SIGINT, lambda *_: _temiz_kapanis(zorla_cikis=True))
        signal.signal(signal.SIGTERM, lambda *_: _temiz_kapanis(zorla_cikis=True))
    except Exception:
        pass
    try:
        webview.start()
    finally:
        _temiz_kapanis(zorla_cikis=True)