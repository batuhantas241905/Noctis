import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import uuid

import database
import transcoder

IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if IS_WIN else 0
SUBPROCESS_FLAGS = {"creationflags": NO_WINDOW} if IS_WIN else {}


def mpv_bul():
    """Sistemde kurulu mpv oynatıcı ikilisinin tam yolunu döndürür; yoksa None döner."""
    adaylar = [
        shutil.which("mpv"),
        "/opt/homebrew/bin/mpv",
        "/usr/local/bin/mpv",
    ]
    for aday in adaylar:
        if aday and os.path.isfile(aday) and os.access(aday, os.X_OK):
            return aday
    return None


def _yapim_tercih_eslesen_track_bul(track_list, track_type, tercih):
    """mpv track-list içinde kayıtlı ses/altyazı tercihine en uygun izin id numarasını bulur."""
    if not track_list or not tercih:
        return None
    t_low = str(tercih).strip().lower()
    if not t_low or t_low == "off":
        return None

    adaylar = [t for t in track_list if t.get("type") == track_type]
    if not adaylar:
        return None

    for tr in adaylar:
        title = str(tr.get("title") or "").strip().lower()
        lang = str(tr.get("lang") or "").strip().lower()
        if title and title == t_low:
            return tr.get("id")
        if lang and lang == t_low:
            return tr.get("id")

    for tr in adaylar:
        title = str(tr.get("title") or "").strip().lower()
        lang = str(tr.get("lang") or "").strip().lower()
        if title and (t_low in title or title in t_low):
            return tr.get("id")
        if lang and lang in t_low:
            return tr.get("id")
        if lang in ("eng", "en") and any(k in t_low for k in ("english", "ingilizce", "eng")):
            return tr.get("id")
        if lang in ("tur", "tr") and any(k in t_low for k in ("turkish", "türkçe", "turkce", "tur")):
            return tr.get("id")
    return None


class MpvPlayerManager:
    """Yerel mpv sürecini Unix domain JSON IPC soketi üzerinden yöneten oynatıcı sınıfı."""

    def __init__(self, on_progress=None, on_exit=None):
        self._lock = threading.Lock()
        self._ipc_lock = threading.Lock()
        self._proc = None
        self._sock = None
        self._sock_path = ""
        self._sock_buf = b""
        self._req_id = 10
        self._session_seq = 0
        self._on_progress = on_progress
        self._on_exit = on_exit
        self._aktif_oturum = None
        self._son_kapanis_ts = 0.0

    def oynatilan_yol(self):
        with self._lock:
            if self._aktif_oturum and self._proc and self._proc.poll() is None:
                return self._aktif_oturum.get("tam_yol")
            return None

    def aktif_harici_altyazi_yolu(self):
        """mpv içinde seçili harici altyazı izi varsa dosya yolunu döndürür."""
        res = self.ipc_komut(["get_property", "track-list"], timeout=1.0)
        if not res or res.get("error") != "success":
            return None
        for tr in res.get("data") or []:
            if tr.get("type") == "sub" and tr.get("selected") and tr.get("external") and tr.get("external-filename"):
                ext_path = str(tr.get("external-filename"))
                if os.path.isfile(ext_path):
                    return ext_path
        return None

    def durum_getir(self):
        """Arayüzdeki 'Şimdi Oynatılıyor' çubuğu için anlık oynatma durumunu döndürür."""
        with self._lock:
            proc_canli = bool(self._proc and self._proc.poll() is None)
            oturum = dict(self._aktif_oturum) if self._aktif_oturum else None
            son_kapanis_ts = self._son_kapanis_ts

        if not oturum or not proc_canli:
            return {
                "aktif": False,
                "son_kapanis_ts": son_kapanis_ts,
            }

        cues = oturum.get("cues") or {}
        intro_start = cues.get("intro_start")
        intro_end = cues.get("intro_end")
        time_pos = float(oturum.get("time_pos") or 0.0)
        in_intro = bool(
            intro_start is not None
            and intro_end is not None
            and float(intro_start) <= time_pos < float(intro_end)
        )
        return {
            "aktif": True,
            "session_seq": oturum.get("session_seq", 0),
            "baslik": oturum.get("baslik", "Oynatılıyor"),
            "tam_yol": oturum.get("tam_yol", ""),
            "icerik_key": oturum.get("icerik_key", ""),
            "yapim_key": oturum.get("yapim_key", ""),
            "imdb_id": oturum.get("imdb_id"),
            "sezon": oturum.get("season"),
            "bolum": oturum.get("episode"),
            "item_type": oturum.get("item_type", "series"),
            "time_pos": time_pos,
            "duration": float(oturum.get("duration") or 0.0),
            "paused": bool(oturum.get("paused", False)),
            "speed": float(oturum.get("speed") or 1.0),
            "sid": oturum.get("sid"),
            "aid": oturum.get("aid"),
            "in_intro": in_intro,
            "intro_start": intro_start,
            "intro_end": intro_end,
            "sync_running": bool(oturum.get("sync_running", False)),
            "active_sub_path": oturum.get("active_sub_path") or "",
        }

    def sync_durumu_ayarla(self, calisiyor):
        with self._lock:
            if self._aktif_oturum:
                self._aktif_oturum["sync_running"] = bool(calisiyor)

    def _soket_temizle(self, sock_obj=None, sock_path=None):
        s = sock_obj or self._sock
        if s is not None:
            try:
                s.close()
            except Exception:
                pass
        if sock_obj is None:
            self._sock = None
            self._sock_buf = b""

        yol = sock_path if sock_path is not None else self._sock_path
        if yol and os.path.exists(yol):
            try:
                os.remove(yol)
            except Exception:
                pass
        if sock_path is None:
            self._sock_path = ""

    def _sokete_baglan(self, sock_path, bekleme_sn=4.0):
        bitis = time.monotonic() + bekleme_sn
        while time.monotonic() < bitis:
            with self._lock:
                proc = self._proc
            if not proc or proc.poll() is not None:
                return False
            if os.path.exists(sock_path):
                s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                try:
                    s.settimeout(1.2)
                    s.connect(sock_path)
                    with self._ipc_lock:
                        if self._sock and self._sock != s:
                            try:
                                self._sock.close()
                            except Exception:
                                pass
                        self._sock = s
                        self._sock_buf = b""
                    return True
                except Exception:
                    try:
                        s.close()
                    except Exception:
                        pass
            time.sleep(0.05)
        return False

    def ipc_komut(self, command_list, timeout=1.5):
        """mpv JSON IPC soketine satır sonlu JSON komutu gönderir ve eşleşen request_id yanıtını döndürür."""
        with self._ipc_lock:
            s = self._sock
            if s is None:
                return None
            self._req_id += 1
            req_id = self._req_id
            payload = (json.dumps({"command": command_list, "request_id": req_id}) + "\n").encode("utf-8")
            try:
                s.settimeout(timeout)
                s.sendall(payload)
                bitis = time.monotonic() + timeout
                while time.monotonic() < bitis:
                    while b"\n" in self._sock_buf:
                        satir, self._sock_buf = self._sock_buf.split(b"\n", 1)
                        satir_str = satir.decode("utf-8", errors="replace").strip()
                        if not satir_str:
                            continue
                        try:
                            veri = json.loads(satir_str)
                        except Exception:
                            continue
                        if veri.get("request_id") == req_id:
                            return veri
                    kalan = max(0.05, bitis - time.monotonic())
                    s.settimeout(kalan)
                    parca = s.recv(4096)
                    if not parca:
                        break
                    self._sock_buf += parca
            except Exception:
                return None
        return None

    def introyu_atla(self):
        with self._lock:
            oturum = dict(self._aktif_oturum) if self._aktif_oturum else None
            proc_canli = bool(self._proc and self._proc.poll() is None)
        if not oturum or not proc_canli:
            return {"durum": "hata", "mesaj": "Aktif oynatma yok."}
        cues = oturum.get("cues") or {}
        intro_end = cues.get("intro_end")
        if intro_end is None:
            return {"durum": "hata", "mesaj": "Bu içerik için intro bitiş noktası bulunamadı."}
        hedef = float(intro_end) + 0.3
        res = self.ipc_komut(["seek", hedef, "absolute"], timeout=1.5)
        self.ipc_komut(["show-text", "İntro atlandı ⏭", 2500], timeout=0.8)
        if res and res.get("error") == "success":
            with self._lock:
                if self._aktif_oturum and self._aktif_oturum.get("session_seq") == oturum.get("session_seq"):
                    self._aktif_oturum["time_pos"] = hedef
            return {"durum": "tamam", "hedef": hedef}
        return {"durum": "hata", "mesaj": "mpv konumlandırma başarısız."}

    def altyazi_ekle_canli(self, srt_yolu, bildirim="Altyazı senkronlandı ✓"):
        if not srt_yolu or not os.path.isfile(srt_yolu):
            return {"durum": "hata", "mesaj": "Altyazı dosyası bulunamadı."}
        res = self.ipc_komut(["sub-add", os.path.normpath(srt_yolu), "select"], timeout=2.0)
        if res and res.get("error") == "success":
            with self._lock:
                if self._aktif_oturum:
                    self._aktif_oturum["active_sub_path"] = os.path.normpath(srt_yolu)
            if bildirim:
                self.ipc_komut(["show-text", bildirim, 3000], timeout=0.8)
            return {"durum": "tamam"}
        return {"durum": "hata", "mesaj": "mpv içine altyazı yüklenemedi."}

    def bildirim_goster(self, metin, sure_ms=2500):
        if metin:
            return self.ipc_komut(["show-text", str(metin), int(sure_ms)], timeout=0.8)
        return None

    def baslat(
        self,
        tam_yol,
        baslik="",
        yapim_key="",
        icerik_key="",
        imdb_id=None,
        season=None,
        episode=None,
        item_type="series",
        kaldigi=0.0,
        toplam=0.0,
        extra_args=None,
    ):
        """Verilen medya dosyasını yerel mpv ve JSON IPC soketiyle başlatır."""
        mpv_bin = mpv_bul()
        if not mpv_bin:
            return {
                "durum": "hata",
                "kod": "mpv_yok",
                "mesaj": "Yerel mpv oynatıcı bulunamadı. Lütfen terminalde 'brew install mpv' komutu ile kurun.",
            }
        if not tam_yol or not os.path.isfile(tam_yol):
            return {"durum": "hata", "mesaj": "Video dosyası diskte bulunamadı."}

        norm_yol = os.path.normpath(tam_yol)
        self.durdur(hizli=False)

        db_sn = database.son_saniyeyi_getir(norm_yol, icerik_key)
        baslangic_sn = db_sn if db_sn > 1.0 else (float(kaldigi) if kaldigi and float(kaldigi) > 1.0 else 0.0)
        toplam_f = float(toplam or 0.0)
        if toplam_f > 5.0 and baslangic_sn >= toplam_f - 3.0:
            baslangic_sn = 0.0

        yapim_ayar = database.yapim_ayari_getir(yapim_key) if yapim_key else {}
        altyazi_tercihi = yapim_ayar.get("altyazi_tercihi")
        harici_srt = transcoder.harici_srt_bul(norm_yol) if altyazi_tercihi != "off" else None

        sock_id = uuid.uuid4().hex[:10]
        sock_path = f"/tmp/noctis_mpv_{sock_id}.sock"
        medya_basligi = str(baslik or os.path.basename(norm_yol))

        cmd = [
            mpv_bin,
            f"--input-ipc-server={sock_path}",
            f"--hwdec={'videotoolbox' if IS_MAC else 'auto'}",
            "--save-position-on-quit=no",
            "--no-resume-playback",
            "--force-window=yes",
            f"--force-media-title={medya_basligi}",
        ]
        if baslangic_sn > 1.0:
            cmd.append(f"--start={baslangic_sn:.2f}")
        hiz_ayar = yapim_ayar.get("oynatma_hizi")
        if isinstance(hiz_ayar, (int, float)) and 0.25 <= float(hiz_ayar) <= 4.0:
            cmd.append(f"--speed={float(hiz_ayar):.2f}")
        if altyazi_tercihi == "off":
            cmd.append("--sid=no")
        elif harici_srt and os.path.isfile(harici_srt):
            cmd.append(f"--sub-file={harici_srt}")
        if extra_args:
            cmd.extend(list(extra_args))
        cmd.extend(["--", norm_yol])

        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                **SUBPROCESS_FLAGS,
            )
        except Exception as e:
            return {"durum": "hata", "mesaj": f"mpv başlatılamadı: {e}"}

        with self._lock:
            self._session_seq += 1
            seq = self._session_seq
            self._proc = proc
            self._sock_path = sock_path
            self._aktif_oturum = {
                "session_seq": seq,
                "tam_yol": norm_yol,
                "baslik": medya_basligi,
                "yapim_key": str(yapim_key or ""),
                "icerik_key": str(icerik_key or ""),
                "imdb_id": imdb_id,
                "season": season,
                "episode": episode,
                "item_type": item_type or "series",
                "cues": {"intro_start": None, "intro_end": None, "credits_start": None},
                "time_pos": baslangic_sn,
                "duration": toplam_f,
                "paused": False,
                "speed": float(hiz_ayar or 1.0),
                "sid": None,
                "aid": None,
                "active_sub_path": harici_srt or "",
                "sync_running": False,
                "intro_bildirildi": False,
            }

        threading.Thread(
            target=self._arka_plan_analiz_ve_altyazi,
            args=(seq, norm_yol, imdb_id, season, episode, item_type, altyazi_tercihi, bool(harici_srt)),
            daemon=True,
        ).start()
        threading.Thread(
            target=self._ipc_izleme_dongusu,
            args=(seq, sock_path, yapim_ayar),
            daemon=True,
        ).start()

        return {
            "durum": "basarili",
            "baslik": medya_basligi,
            "baslangic_sn": baslangic_sn,
            "sock_path": sock_path,
        }

    def _arka_plan_analiz_ve_altyazi(
        self, seq, norm_yol, imdb_id, season, episode, item_type, altyazi_tercihi, harici_srt_var
    ):
        """MKV chapter/IntroDB tespiti yapar ve gömülü metin altyazısı olmayan dosyalarda OpenSubtitles .srt indirir."""
        try:
            analiz = transcoder.video_analiz_et(
                norm_yol, altyazi_cikart=False, imdb_id=imdb_id, season=season, episode=episode
            )
        except Exception:
            analiz = {}

        with self._lock:
            if not self._aktif_oturum or self._aktif_oturum.get("session_seq") != seq:
                return
            if analiz.get("cues"):
                self._aktif_oturum["cues"] = analiz["cues"]
            if analiz.get("duration") and float(analiz["duration"]) > 1.0:
                self._aktif_oturum["duration"] = float(analiz["duration"])

        if (
            not harici_srt_var
            and altyazi_tercihi != "off"
            and not analiz.get("subtitle_tracks")
            and imdb_id
        ):
            try:
                indirilenler = transcoder.opensubtitles_srt_indir(
                    norm_yol, imdb_id, season, episode, item_type
                )
                if indirilenler:
                    srt_yolu = indirilenler[0].get("path")
                    with self._lock:
                        still_same = bool(self._aktif_oturum and self._aktif_oturum.get("session_seq") == seq)
                    if still_same and srt_yolu and os.path.isfile(srt_yolu):
                        time.sleep(0.4)
                        self.altyazi_ekle_canli(srt_yolu, bildirim="OpenSubtitles altyazısı eklendi")
            except Exception:
                pass

    def _oturum_tercihlerini_uygula(self, yapim_ayar):
        if not yapim_ayar:
            return
        tl_res = self.ipc_komut(["get_property", "track-list"], timeout=1.5)
        tracks = (tl_res or {}).get("data") or []

        altyazi_tercihi = yapim_ayar.get("altyazi_tercihi")
        if altyazi_tercihi == "off":
            self.ipc_komut(["set_property", "sid", "no"], timeout=1.0)
        elif altyazi_tercihi:
            eslesen_sid = _yapim_tercih_eslesen_track_bul(tracks, "sub", altyazi_tercihi)
            if eslesen_sid is not None:
                self.ipc_komut(["set_property", "sid", eslesen_sid], timeout=1.0)

        ses_tercihi = yapim_ayar.get("ses_tercihi")
        if ses_tercihi:
            eslesen_aid = _yapim_tercih_eslesen_track_bul(tracks, "audio", ses_tercihi)
            if eslesen_aid is not None:
                self.ipc_komut(["set_property", "aid", eslesen_aid], timeout=1.0)

        hiz = yapim_ayar.get("oynatma_hizi")
        if isinstance(hiz, (int, float)) and 0.25 <= float(hiz) <= 4.0:
            self.ipc_komut(["set_property", "speed", float(hiz)], timeout=1.0)

    def _degisen_tercihleri_kaydet(self, yapim_key, onceki, simdiki):
        if not yapim_key:
            return
        degisen = {}
        if simdiki.get("speed") is not None and onceki.get("speed") is not None:
            if abs(float(simdiki["speed"]) - float(onceki["speed"])) >= 0.01:
                degisen["oynatma_hizi"] = float(simdiki["speed"])

        sid_degisti = simdiki.get("sid") != onceki.get("sid") and onceki.get("sid") is not None
        aid_degisti = simdiki.get("aid") != onceki.get("aid") and onceki.get("aid") is not None
        if sid_degisti or aid_degisti:
            tl_res = self.ipc_komut(["get_property", "track-list"], timeout=1.0)
            tracks = (tl_res or {}).get("data") or []
            if sid_degisti:
                cur_sid = simdiki.get("sid")
                if cur_sid in (False, "no", 0, None):
                    degisen["altyazi_tercihi"] = "off"
                else:
                    tr = next((t for t in tracks if t.get("type") == "sub" and t.get("id") == cur_sid), None)
                    if tr:
                        degisen["altyazi_tercihi"] = str(tr.get("title") or tr.get("lang") or cur_sid)
            if aid_degisti:
                cur_aid = simdiki.get("aid")
                tr = next((t for t in tracks if t.get("type") == "audio" and t.get("id") == cur_aid), None)
                if tr:
                    lang = str(tr.get("lang") or "").strip()
                    degisen["ses_tercihi"] = lang if (lang and lang != "und") else str(tr.get("title") or cur_aid)

        if degisen:
            try:
                database.yapim_ayari_kaydet(yapim_key, degisen)
            except Exception:
                pass

    def _ipc_izleme_dongusu(self, seq, sock_path, yapim_ayar):
        """mpv JSON IPC soketinden her saniye konum, süre ve kullanıcı tercihlerini takip eder."""
        baglandi = self._sokete_baglan(sock_path, bekleme_sn=5.0)
        if baglandi:
            time.sleep(0.15)
            self._oturum_tercihlerini_uygula(yapim_ayar)

        onceki_ayar = {"sid": None, "aid": None, "speed": None}
        baslatma_sayaci = 0

        while True:
            with self._lock:
                oturum = self._aktif_oturum
                proc = self._proc
            if not oturum or oturum.get("session_seq") != seq:
                return
            if not proc or proc.poll() is not None:
                break

            if self._sock is None and os.path.exists(sock_path):
                self._sokete_baglan(sock_path, bekleme_sn=0.5)

            if self._sock is not None:
                tp_r = self.ipc_komut(["get_property", "time-pos"], timeout=0.8)
                dur_r = self.ipc_komut(["get_property", "duration"], timeout=0.8)
                pause_r = self.ipc_komut(["get_property", "pause"], timeout=0.8)
                sid_r = self.ipc_komut(["get_property", "sid"], timeout=0.8)
                aid_r = self.ipc_komut(["get_property", "aid"], timeout=0.8)
                spd_r = self.ipc_komut(["get_property", "speed"], timeout=0.8)

                simdiki_ayar = {}
                with self._lock:
                    if not self._aktif_oturum or self._aktif_oturum.get("session_seq") != seq:
                        return
                    if tp_r and tp_r.get("error") == "success" and tp_r.get("data") is not None:
                        try:
                            tp_val = float(tp_r["data"])
                            if tp_val >= 0:
                                self._aktif_oturum["time_pos"] = tp_val
                        except Exception:
                            pass
                    if dur_r and dur_r.get("error") == "success" and dur_r.get("data") is not None:
                        try:
                            dur_val = float(dur_r["data"])
                            if dur_val > 1.0:
                                self._aktif_oturum["duration"] = dur_val
                        except Exception:
                            pass
                    if pause_r and pause_r.get("error") == "success":
                        self._aktif_oturum["paused"] = bool(pause_r.get("data"))
                    if sid_r and sid_r.get("error") == "success":
                        self._aktif_oturum["sid"] = sid_r.get("data")
                        simdiki_ayar["sid"] = sid_r.get("data")
                    if aid_r and aid_r.get("error") == "success":
                        self._aktif_oturum["aid"] = aid_r.get("data")
                        simdiki_ayar["aid"] = aid_r.get("data")
                    if spd_r and spd_r.get("error") == "success" and spd_r.get("data") is not None:
                        try:
                            spd_val = float(spd_r["data"])
                            self._aktif_oturum["speed"] = spd_val
                            simdiki_ayar["speed"] = spd_val
                        except Exception:
                            pass

                    cur_pos = float(self._aktif_oturum.get("time_pos") or 0.0)
                    cur_dur = float(self._aktif_oturum.get("duration") or 1.0)
                    cur_yol = self._aktif_oturum.get("tam_yol")
                    cur_ikey = self._aktif_oturum.get("icerik_key", "")
                    cur_ykey = self._aktif_oturum.get("yapim_key", "")
                    cues = self._aktif_oturum.get("cues") or {}
                    intro_s = cues.get("intro_start")
                    intro_e = cues.get("intro_end")
                    intro_yeni = (
                        intro_s is not None
                        and intro_e is not None
                        and float(intro_s) <= cur_pos < float(intro_e)
                        and not self._aktif_oturum.get("intro_bildirildi")
                    )
                    if intro_yeni:
                        self._aktif_oturum["intro_bildirildi"] = True

                if cur_pos > 0 and cur_yol and self._on_progress:
                    try:
                        self._on_progress(cur_yol, cur_pos, cur_dur if cur_dur > 1.0 else 1.0, cur_ikey)
                    except Exception:
                        pass

                baslatma_sayaci += 1
                if baslatma_sayaci > 2:
                    self._degisen_tercihleri_kaydet(cur_ykey, onceki_ayar, simdiki_ayar)
                for k in ("sid", "aid", "speed"):
                    if k in simdiki_ayar:
                        onceki_ayar[k] = simdiki_ayar[k]

                if intro_yeni:
                    self.bildirim_goster("Jenerik başladı • Noctis'ten atlayabilirsiniz", 3000)

            time.sleep(1.0)

        # mpv süreci dışarıdan kapatıldıysa temizle ve son ilerlemeyi garantile
        self._oturumu_temizle_ve_bildir(seq)

    def _oturumu_temizle_ve_bildir(self, seq):
        son_kayit = None
        with self._lock:
            if not self._aktif_oturum or self._aktif_oturum.get("session_seq") != seq:
                return
            son_kayit = dict(self._aktif_oturum)
            sock_yol = self._sock_path
            self._aktif_oturum = None
            self._proc = None
            self._son_kapanis_ts = time.time()

        with self._ipc_lock:
            self._soket_temizle(sock_path=sock_yol)

        if son_kayit and float(son_kayit.get("time_pos") or 0.0) > 0 and self._on_progress:
            try:
                self._on_progress(
                    son_kayit["tam_yol"],
                    float(son_kayit["time_pos"]),
                    float(son_kayit.get("duration") or 1.0),
                    son_kayit.get("icerik_key", ""),
                )
            except Exception:
                pass
        if self._on_exit:
            try:
                self._on_exit(son_kayit)
            except Exception:
                pass

    def durdur(self, hizli=False):
        """Aktif mpv sürecini sonlandırır; son geçerli ilerlemeyi kaydeder ve IPC soketini siler."""
        with self._lock:
            proc = self._proc
            oturum = dict(self._aktif_oturum) if self._aktif_oturum else None
            sock_yol = self._sock_path

        if oturum and float(oturum.get("time_pos") or 0.0) > 0 and self._on_progress:
            try:
                self._on_progress(
                    oturum["tam_yol"],
                    float(oturum["time_pos"]),
                    float(oturum.get("duration") or 1.0),
                    oturum.get("icerik_key", ""),
                )
            except Exception:
                pass

        if proc and proc.poll() is None:
            if not hizli:
                try:
                    self.ipc_komut(["quit"], timeout=0.6)
                    proc.wait(timeout=0.8)
                except Exception:
                    pass
            if proc.poll() is None:
                try:
                    if hizli:
                        proc.kill()
                    else:
                        proc.terminate()
                        proc.wait(timeout=0.4)
                except Exception:
                    pass
                if not hizli and proc.poll() is None:
                    try:
                        proc.kill()
                    except Exception:
                        pass

        with self._lock:
            self._proc = None
            self._aktif_oturum = None
            if oturum:
                self._son_kapanis_ts = time.time()

        if self._ipc_lock.acquire(blocking=not hizli):
            try:
                self._soket_temizle(sock_path=sock_yol)
            finally:
                self._ipc_lock.release()
        else:
            self._soket_temizle(sock_path=sock_yol)
        return True
