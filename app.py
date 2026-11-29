import os
import re
import sys
import json
import time
import shutil
import threading
import subprocess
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

MEVCUT_SURUM = "v1.0.3"
GITHUB_KULLANICI = "batuhantas241905"
GITHUB_REPO = "medya-oynatici"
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

    def _klasor_imzasi_hesapla(self, klasor_yolu):
        try:
            p = Path(klasor_yolu)
            if not p.exists():
                return None
            imza = []
            for kok, alt, dosyalar in os.walk(p):
                alt[:] = [d for d in alt if not d.startswith('.') and d.lower() not in catalog.KLASOR_SKIP_SET]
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

    def _arka_plan_izleyici_baslat(self):
        if self._izleyici_aktif:
            return
        self._izleyici_aktif = True

        def _izle():
            while True:
                time.sleep(3.5)
                try:
                    ayarlar = database.ayarlari_getir()
                    klasor = ayarlar.get('son_klasor', '')
                    if not klasor or not Path(klasor).exists():
                        continue
                    yeni_imza = self._klasor_imzasi_hesapla(klasor)
                    if self._son_imza is not None and yeni_imza != self._son_imza:
                        self._son_imza = yeni_imza
                        if webview.windows:
                            webview.windows[0].evaluate_js("if(window.arkaPlanKutuphaneYenile) window.arkaPlanKutuphaneYenile();")
                    elif self._son_imza is None:
                        self._son_imza = yeni_imza
                except Exception:
                    pass

        threading.Thread(target=_izle, daemon=True).start()

    def kutuphane_senkronize_et(self):
        try:
            ayarlar_dict = database.ayarlari_getir()
            son_klasor = ayarlar_dict.get('son_klasor', '')
            if son_klasor and Path(son_klasor).exists():
                transcoder.aktif_klasor_guncelle(son_klasor)
                self._son_imza = self._klasor_imzasi_hesapla(son_klasor)
                res = catalog.yerel_klasor_tara(son_klasor)
                res["ayarlar"] = ayarlar_dict
                res["mevcut_surum"] = MEVCUT_SURUM
                res["izleme_listesi"] = database.izleme_listesini_getir()
                return res
            return {"durum": "klasor_yok"}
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
                res = catalog.yerel_klasor_tara(son_klasor)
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
            res = catalog.yerel_klasor_tara(klasor_yolu)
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

        # Eğer silinecek dosya şu an HLS oturumunda işleniyorsa durdur
        if transcoder.AKTIF_HLS_OTURUM.get("full_path") == os.path.normpath(str(v_path)):
            transcoder.aktif_transcode_durdur()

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
                self._son_imza = self._klasor_imzasi_hesapla(son_klasor)
                res = catalog.yerel_klasor_tara(son_klasor)
                res["ayarlar"] = ayarlar_dict
                res["mevcut_surum"] = MEVCUT_SURUM
                res["izleme_listesi"] = database.izleme_listesini_getir()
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
                self._son_imza = self._klasor_imzasi_hesapla(son_klasor)
                res = catalog.yerel_klasor_tara(son_klasor)
                res["ayarlar"] = ayarlar_dict
                res["mevcut_surum"] = MEVCUT_SURUM
                res["izleme_listesi"] = database.izleme_listesini_getir()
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
            url = f"https://api.github.com/repos/{GITHUB_KULLANICI}/{GITHUB_REPO}/releases/latest"
            headers = {"Accept": "application/vnd.github+json"}
            if GITHUB_TOKEN:
                headers["Authorization"] = f"Bearer {GITHUB_TOKEN}"
            res = requests.get(url, headers=headers, timeout=4)
            if res.status_code == 200:
                veri = res.json()
                yeni_tag = veri.get("tag_name", "")
                if yeni_tag and yeni_tag != MEVCUT_SURUM:
                    uygun_uzantilar = (".exe",) if IS_WIN else ((".dmg", ".pkg", ".zip", ".app.zip") if IS_MAC else (".AppImage", ".tar.gz"))
                    for asset in veri.get("assets", []):
                        asset_name = asset.get("name", "").lower()
                        if any(asset_name.endswith(ext.lower()) for ext in uygun_uzantilar):
                            return {
                                "var": True,
                                "yeni_surum": yeni_tag,
                                "notlar": veri.get("body", "Yeni güncellemeler ve geliştirmeler."),
                                "asset_url": asset.get("url"),
                                "asset_name": asset.get("name", "")
                            }
            return {"var": False}
        except Exception:
            return {"var": False}

    def guncellemeyi_baslat(self, asset_url):
        try:
            headers = {"Accept": "application/octet-stream"}
            if GITHUB_TOKEN:
                headers["Authorization"] = f"Bearer {GITHUB_TOKEN}"
            res = requests.get(asset_url, headers=headers, stream=True, timeout=60)
            if res.status_code == 200:
                hedef_dizin = Path(sys.executable).parent if getattr(sys, 'frozen', False) else Path(__file__).resolve().parent
                if IS_WIN:
                    yeni_exe_yolu = hedef_dizin / "yeni_surum.exe"
                    with open(yeni_exe_yolu, "wb") as f:
                        for chunk in res.iter_content(chunk_size=1024 * 64):
                            if chunk:
                                f.write(chunk)

                    mevcut_exe = Path(sys.executable) if getattr(sys, 'frozen', False) else (hedef_dizin / "MedyaMerkezi.exe")
                    bat_icerik = f"""@echo off
timeout /t 1 /nobreak > nul
move /y "{yeni_exe_yolu}" "{mevcut_exe}"
start "" "{mevcut_exe}"
del "%~f0"
"""
                    bat_yolu = mevcut_exe.parent / "guncelle.bat"
                    with open(bat_yolu, "w", encoding="utf-8") as f:
                        f.write(bat_icerik)

                    subprocess.Popen(["cmd.exe", "/c", str(bat_yolu)], shell=True, **SUBPROCESS_FLAGS)
                    os._exit(0)
                    return True
                else:
                    indirilen_paket = hedef_dizin / "MedyaMerkezi_Guncelleme.dmg"
                    with open(indirilen_paket, "wb") as f:
                        for chunk in res.iter_content(chunk_size=1024 * 64):
                            if chunk:
                                f.write(chunk)
                    dosya_veya_url_ac(indirilen_paket)
                    return True
            return False
        except Exception:
            return False

    def ayar_kaydet(self, k, v): return database.ayar_kaydet(k, v)
    def son_saniyeyi_getir(self, yol): return database.son_saniyeyi_getir(yol)
    def ilerleme_kaydet(self, yol, suan, top): return database.ilerleme_kaydet(yol, suan, top)
    def video_analiz_et(self, yol, imdb_id=None, season=None, episode=None):
        return transcoder.video_analiz_et(yol, altyazi_cikart=False, imdb_id=imdb_id, season=season, episode=episode)
    def altyazi_hazirla(self, yol, imdb_id=None, season=None, episode=None, item_type=None):
        return transcoder.altyazilari_arka_planda_hazirla(
            yol, imdb_id=imdb_id, season=season, episode=episode, item_type=item_type
        )
    def altyazi_durumu_getir(self, yol):
        return transcoder.altyazi_durumu_getir(yol)
    def altyazi_izi_getir(self, yol, sub_id):
        return transcoder.altyazi_izi_yukle(yol, sub_id)
    def hls_baslat(self, dosya_rel, baslangic_sn=0.0, ses_idx=0, ilk_acilis=False):
        return transcoder.hls_oturumu_baslat(dosya_rel, baslangic_sn, ses_idx, initial_open=bool(ilk_acilis))
    def oynatici_durdur(self):
        transcoder.aktif_transcode_durdur()
        return True
    def geri_don(self):
        transcoder.aktif_transcode_durdur()
        return True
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
    
    html = html.replace('<link rel="stylesheet" href="style.css">', f'<style>{css}</style>')
    html = html.replace('<script src="app.js"></script>', f'<script>{js}</script>')
    return html

if __name__ == '__main__':
    api = Api()
    tam_html = arayuz_hazirla()
    window = webview.create_window(
        'Medya Merkezi',
        html=tam_html,
        js_api=api,
        width=1340,
        height=860,
        background_color='#141414'
    )
    window.events.closing += lambda: transcoder.aktif_transcode_durdur(onbellek_temizle=True)
    window.events.closed += lambda: transcoder.aktif_transcode_durdur(onbellek_temizle=True)
    try:
        webview.start()
    finally:
        transcoder.aktif_transcode_durdur(onbellek_temizle=True)