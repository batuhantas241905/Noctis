import os
import sys
import re
import time
import uuid
import gzip
import atexit
import hashlib
import shutil
import tempfile
import urllib.parse
import urllib.request
import threading
import mimetypes
import subprocess
import json
from pathlib import Path
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

try:
    import numpy as np
except ImportError:
    np = None

IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000) if IS_WIN else 0
SUBPROCESS_FLAGS = {"creationflags": NO_WINDOW} if IS_WIN else {}

if getattr(sys, 'frozen', False):
    ANA_DIZIN = getattr(sys, '_MEIPASS', os.path.dirname(sys.executable))
else:
    ANA_DIZIN = os.path.dirname(os.path.abspath(__file__))

_BINARY_CACHE = {}
_VT_DESTEGI = None

def _binary_bul(isim):
    """Proje/.app paketi, PATH ve macOS Homebrew dizinlerinde çalıştırılabilir ffmpeg/ffprobe ikilisini bulur."""
    if isim in _BINARY_CACHE:
        return _BINARY_CACHE[isim]

    exe_adi = f"{isim}.exe" if IS_WIN else isim
    yerel_adaylar = [Path(ANA_DIZIN) / exe_adi]
    if getattr(sys, 'frozen', False):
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

def _videotoolbox_destekli_mi():
    global _VT_DESTEGI
    if _VT_DESTEGI is not None:
        return _VT_DESTEGI
    if not IS_MAC:
        _VT_DESTEGI = False
        return False
    try:
        ffmpeg_bin = _binary_bul("ffmpeg")
        out = subprocess.check_output([ffmpeg_bin, "-hide_banner", "-encoders"], stderr=subprocess.DEVNULL, timeout=3)
        _VT_DESTEGI = b"h264_videotoolbox" in out
    except Exception:
        _VT_DESTEGI = False
    return _VT_DESTEGI

AKTIF_KLASOR = ""
AKTIF_FFMPEG_PROCESS = None
AKTIF_HLS_OTURUM = {
    "session_id": None,
    "session_dir": None,
    "m3u8_path": None,
    "proc": None,
    "full_path": None,
    "start_t": 0.0,
    "audio_idx": 0,
}
# Uygulama açıkken oluşturulan HLS oturumlarını önbellekte tutar:
# key: (full_path, audio_idx, start_t_rounded) -> dict(session_id, session_dir, m3u8_path, proc, start_t, audio_idx, full_path)
HLS_OTURUM_ONBELLEK = {}
_AKTIF_FFMPEG_PROCLAR = set()
_AKTIF_SUB_PROCLAR = set()
_SUB_EXTRACT_EVENTS = {}
_SUB_STATE = {}
_SUB_EXTRACT_LOCK = threading.Lock()
_INTRO_CACHE = {}
FFMPEG_LOCK = threading.Lock()
HLS_ANA_TEMP_DIR = os.path.join(tempfile.gettempdir(), "temu_netflix_hls")
HLS_SUBS_TEMP_DIR = os.path.join(HLS_ANA_TEMP_DIR, "subs")
os.makedirs(HLS_ANA_TEMP_DIR, exist_ok=True)
os.makedirs(HLS_SUBS_TEMP_DIR, exist_ok=True)
METIN_ALTYAZI_KODEKLERI = {"subrip", "srt", "ass", "ssa", "mov_text", "webvtt"}

def aktif_klasor_guncelle(yeni_yol):
    global AKTIF_KLASOR
    AKTIF_KLASOR = yeni_yol

def _ffmpeg_sureci_sonlandir(proc, hizli=False):
    """Tekil bir FFmpeg alt sürecini güvenli biçimde sonlandırır; hizli=True iken beklemeden kill() uygular."""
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

def _tum_aktif_ffmpeg_sonlandir(hizli=False):
    """Çalışan tüm FFmpeg süreçlerini durdurur ve yarım kalmış önbellek oturumlarını temizler."""
    global AKTIF_FFMPEG_PROCESS
    tum_proclar = set(list(_AKTIF_FFMPEG_PROCLAR))
    if AKTIF_HLS_OTURUM.get("proc"):
        tum_proclar.add(AKTIF_HLS_OTURUM.get("proc"))
    if AKTIF_FFMPEG_PROCESS:
        tum_proclar.add(AKTIF_FFMPEG_PROCESS)
    for oturum in list(HLS_OTURUM_ONBELLEK.values()):
        if oturum.get("proc"):
            tum_proclar.add(oturum.get("proc"))

    for p in tum_proclar:
        _ffmpeg_sureci_sonlandir(p, hizli=hizli)

    _AKTIF_FFMPEG_PROCLAR.clear()
    AKTIF_HLS_OTURUM["proc"] = None
    AKTIF_FFMPEG_PROCESS = None

    if hizli:
        return

    for k, oturum in list(HLS_OTURUM_ONBELLEK.items()):
        oturum["proc"] = None
        m3u8_p = oturum.get("m3u8_path")
        tamamlandi = False
        if m3u8_p and os.path.isfile(m3u8_p):
            try:
                with open(m3u8_p, "r", encoding="utf-8", errors="ignore") as f:
                    tamamlandi = "#EXT-X-ENDLIST" in f.read()
            except Exception:
                tamamlandi = False
        if not tamamlandi:
            HLS_OTURUM_ONBELLEK.pop(k, None)
            s_dir = oturum.get("session_dir")
            if s_dir and os.path.isdir(s_dir):
                shutil.rmtree(s_dir, ignore_errors=True)

def aktif_transcode_durdur(onbellek_temizle=False, hizli=False):
    """
    Oynatıcı kapandığında veya geri çıkıldığında çalışan tüm aktif FFmpeg süreçlerini kesin olarak
    sonlandırır. onbellek_temizle=True ise geçici HLS klasörlerini siler; hizli=True iken bekleme yapmaz.
    """
    ffmpeg_kilit_alindi = FFMPEG_LOCK.acquire(blocking=not hizli)
    try:
        _tum_aktif_ffmpeg_sonlandir(hizli=hizli)
        if onbellek_temizle:
            sub_kilit_alindi = _SUB_EXTRACT_LOCK.acquire(blocking=not hizli)
            try:
                for p in list(_AKTIF_SUB_PROCLAR):
                    _ffmpeg_sureci_sonlandir(p, hizli=hizli)
                _AKTIF_SUB_PROCLAR.clear()
                for ev in list(_SUB_EXTRACT_EVENTS.values()):
                    ev.set()
                _SUB_EXTRACT_EVENTS.clear()
                _SUB_STATE.clear()
            finally:
                if sub_kilit_alindi:
                    _SUB_EXTRACT_LOCK.release()
            HLS_OTURUM_ONBELLEK.clear()
            if os.path.exists(HLS_ANA_TEMP_DIR):
                for alt in list(os.listdir(HLS_ANA_TEMP_DIR)):
                    alt_yol = os.path.join(HLS_ANA_TEMP_DIR, alt)
                    if os.path.isdir(alt_yol):
                        try:
                            shutil.rmtree(alt_yol, ignore_errors=True)
                        except Exception:
                            pass
            os.makedirs(HLS_SUBS_TEMP_DIR, exist_ok=True)
            AKTIF_HLS_OTURUM["session_id"] = None
            AKTIF_HLS_OTURUM["session_dir"] = None
            AKTIF_HLS_OTURUM["m3u8_path"] = None
            AKTIF_HLS_OTURUM["proc"] = None
            AKTIF_HLS_OTURUM["full_path"] = None
    finally:
        if ffmpeg_kilit_alindi:
            FFMPEG_LOCK.release()

atexit.register(lambda: aktif_transcode_durdur(onbellek_temizle=True, hizli=True))

def _ffmpeg_hata_okuyucu(proc, etiket="FFmpeg"):
    """FFmpeg stderr çıktısını arka planda okuyup hata oluştuğunda terminale yazdırır."""
    def _oku():
        try:
            if not proc or not proc.stderr:
                return
            for raw_line in iter(proc.stderr.readline, b''):
                satir = raw_line.decode('utf-8', errors='replace').strip()
                if not satir:
                    continue
                if (
                    "Attachment: none" in satir
                    or "Consider increasing the value for the 'analyzeduration'" in satir
                    or "Discarding stream metadata" in satir
                    or "Codec AVOption" in satir
                ):
                    continue
                print(f"[{etiket} STDERR] {satir}", file=sys.stderr, flush=True)
        except Exception:
            pass
    t = threading.Thread(target=_oku, daemon=True)
    t.start()
    return t

def _medya_akisi_bilgisi(full_path, audio_idx=0):
    """
    Video ve hedef ses akışının doğrudan stream-copy remuxing ile verilip verilemeyeceğini belirler.
    Dönüş: (copy_mode: 'h264' | 'hevc' | None, audio_copy: bool)
    """
    ffprobe_bin = _binary_bul("ffprobe")
    copy_mode = None
    audio_copy = False
    try:
        cmd = [
            ffprobe_bin, "-v", "error",
            "-show_entries", "stream=codec_type,codec_name,pix_fmt,channels",
            "-of", "json",
            full_path
        ]
        res = subprocess.run(cmd, timeout=4, capture_output=True, **SUBPROCESS_FLAGS)
        data = json.loads(res.stdout.decode("utf-8", errors="ignore") or "{}")
        streams = data.get("streams", [])
        v_streams = [s for s in streams if s.get("codec_type") == "video"]
        a_streams = [s for s in streams if s.get("codec_type") == "audio"]

        if v_streams:
            c_name = (v_streams[0].get("codec_name") or "").lower()
            pix_fmt = (v_streams[0].get("pix_fmt") or "").lower()
            if c_name in ("h264", "avc", "avc1") and "10" not in pix_fmt and "12" not in pix_fmt:
                copy_mode = "h264"
            elif c_name in ("hevc", "h265", "hvc1", "hev1"):
                copy_mode = "hevc"

        if a_streams:
            secilen_a = a_streams[audio_idx] if 0 <= audio_idx < len(a_streams) else a_streams[0]
            a_codec = (secilen_a.get("codec_name") or "").lower()
            try:
                ch = int(secilen_a.get("channels") or 2)
            except Exception:
                ch = 2
            if a_codec == "aac" and 1 <= ch <= 2:
                audio_copy = True
    except Exception:
        pass
    return copy_mode, audio_copy

def _m3u8_segment_bilgisi(m3u8_path):
    """Oluşturulan .m3u8 dosyasındaki segment aralıklarını, toplam süreyi ve #EXT-X-ENDLIST durumunu döndürür."""
    if not m3u8_path or not os.path.isfile(m3u8_path):
        return 0.0, False, []
    try:
        with open(m3u8_path, "r", encoding="utf-8", errors="ignore") as f:
            icerik = f.read()
        satirlar = [s.strip() for s in icerik.splitlines() if s.strip()]
        segmentler = []
        toplam_sure = 0.0
        bekleyen_sure = None
        for satir in satirlar:
            if satir.startswith("#EXTINF:"):
                try:
                    bekleyen_sure = float(satir.split(":", 1)[1].split(",", 1)[0])
                except Exception:
                    bekleyen_sure = None
            elif not satir.startswith("#") and bekleyen_sure is not None:
                seg_bas = toplam_sure
                toplam_sure += bekleyen_sure
                segmentler.append((seg_bas, toplam_sure, os.path.basename(satir)))
                bekleyen_sure = None
        bitti = "#EXT-X-ENDLIST" in icerik
        return toplam_sure, bitti, segmentler
    except Exception:
        return 0.0, False, []

def _m3u8_toplam_sure_hesapla(m3u8_path):
    """Oluşturulan .m3u8 dosyasındaki #EXTINF sürelerini toplayıp mevcut segment kapsamını ve #EXT-X-ENDLIST durumunu döndürür."""
    toplam_sure, bitti, _ = _m3u8_segment_bilgisi(m3u8_path)
    return toplam_sure, bitti

def _hedef_segment_diskte_mi(oturum, target_t):
    """Hedeflenen saniyenin segment dosyasının verilen HLS oturum klasöründe diskte oluşup oluşmadığını doğrular."""
    if not oturum:
        return False, 0.0
    m3u8_p = oturum.get("m3u8_path")
    s_dir = oturum.get("session_dir")
    if not m3u8_p or not s_dir or not os.path.isfile(m3u8_p):
        return False, 0.0
    oturum_baslangic = float(oturum.get("start_t", 0.0))
    local_t = target_t - oturum_baslangic
    if local_t < 0.0:
        return False, 0.0
    toplam_sure, tamamlandi, segmentler = _m3u8_segment_bilgisi(m3u8_p)
    if not segmentler or toplam_sure <= 0.0:
        return False, 0.0
    if tamamlandi:
        check_t = min(local_t, max(0.0, toplam_sure - 0.1))
    elif local_t <= toplam_sure:
        check_t = local_t
    else:
        return False, 0.0

    hedef_seg = None
    for seg_bas, seg_bit, seg_adi in segmentler:
        if seg_bas <= check_t <= seg_bit + 0.001:
            hedef_seg = seg_adi
            break
    if hedef_seg is None:
        hedef_seg = segmentler[-1][2]

    seg_tam_yol = os.path.join(s_dir, hedef_seg)
    if os.path.isfile(seg_tam_yol) and os.path.getsize(seg_tam_yol) > 0:
        return True, local_t
    return False, 0.0

def _hls_komutu_olustur(ffmpeg_bin, full_path, audio_idx, session_dir, copy_mode=None, use_vt=True):
    is_hevc_copy = (copy_mode == "hevc")
    seg_ext = "m4s" if is_hevc_copy else "ts"
    seg_pattern = os.path.join(session_dir, f"seg_%05d.{seg_ext}")
    m3u8_out = os.path.join(session_dir, "stream.m3u8")

    cmd = [
        ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "warning",
        "-i", full_path,
        "-map", "0:v:0",
        "-map", f"0:a:{audio_idx}?",
        "-sn",
        "-dn",
        "-map_chapters", "-1",
    ]

    if copy_mode == "hevc":
        # HEVC/H.265: İşlemcide yeniden kodlamadan doğrudan fMP4 stream-copy (-bsf:v hevc_mp4toannexb -tag:v hvc1)
        cmd += ["-c:v", "copy", "-bsf:v", "hevc_mp4toannexb", "-tag:v", "hvc1"]
    elif copy_mode == "h264":
        # H.264/AVC: Yeniden kodlamadan doğrudan kopyala (-bsf:v h264_mp4toannexb)
        cmd += ["-c:v", "copy", "-bsf:v", "h264_mp4toannexb"]
    elif use_vt:
        cmd += [
            "-vf", "format=yuv420p",
            "-pix_fmt", "yuv420p",
            "-c:v", "h264_videotoolbox",
            "-allow_sw", "1",
            "-realtime", "1",
            "-profile:v", "high",
            "-b:v", "5M",
            "-maxrate", "7M",
            "-bufsize", "10M",
            "-g", "96",
            "-keyint_min", "96",
            "-force_key_frames", "expr:gte(t,n_forced*4)",
        ]
    else:
        cmd += [
            "-vf", "format=yuv420p",
            "-pix_fmt", "yuv420p",
            "-c:v", "libx264",
            "-preset", "veryfast",
            "-tune", "zerolatency",
            "-profile:v", "high",
            "-crf", "21",
            "-g", "96",
            "-keyint_min", "96",
            "-sc_threshold", "0",
            "-force_key_frames", "expr:gte(t,n_forced*4)",
        ]

    cmd += [
        "-c:a", "aac",
        "-b:a", "192k",
        "-ac", "2",
    ]

    if is_hevc_copy:
        cmd += [
            "-hls_segment_type", "fmp4",
            "-hls_fmp4_init_filename", "init.mp4",
        ]

    cmd += [
        "-avoid_negative_ts", "make_zero",
        "-muxdelay", "0",
        "-muxpreload", "0",
        "-hls_time", "4",
        "-hls_list_size", "0",
        "-hls_playlist_type", "event",
        "-hls_flags", "independent_segments+temp_file",
        "-hls_segment_filename", seg_pattern,
        "-f", "hls",
        m3u8_out
    ]
    return cmd

def _segmentler_hazir_mi(m3u8_path, ilk_seg_path, init_mp4_path=None):
    if not (os.path.exists(m3u8_path) and os.path.exists(ilk_seg_path) and os.path.getsize(ilk_seg_path) > 512):
        return False
    if init_mp4_path:
        return os.path.exists(init_mp4_path) and os.path.getsize(init_mp4_path) > 128
    return True

def _oturum_gecerli_mi(oturum):
    """Mevcut veya tamamlanmış HLS oturumunun yeniden kullanılabilir durumda olup olmadığını kontrol eder."""
    if not oturum:
        return False
    m3u8_p = oturum.get("m3u8_path")
    if not m3u8_p or not os.path.isfile(m3u8_p):
        return False
    proc = oturum.get("proc")
    if proc is not None and proc.poll() is None:
        return True
    _, tamamlandi, segmentler = _m3u8_segment_bilgisi(m3u8_p)
    return bool(tamamlandi and segmentler)

def hls_oturumu_baslat(rel_file, start_t=0.0, audio_idx=0, initial_open=False):
    """
    Seçilen video dosyası ve ses kanalı için 0 saniyeden başlayan kesintisiz HLS akışı başlatır.
    Aynı dosya ve ses kanalı için aktif/tamamlanmış bir oturum varsa FFmpeg sürecini asla öldürüp
    yeniden başlatmaz; yalnızca aynı zaman çizelgesi üzerindeki hedef saniyeye yönlendirir.
    """
    global AKTIF_FFMPEG_PROCESS
    try:
        start_t = max(0.0, float(start_t or 0.0))
    except Exception:
        start_t = 0.0
    try:
        audio_idx = max(0, int(audio_idx or 0))
    except Exception:
        audio_idx = 0

    full_path = os.path.normpath(os.path.join(AKTIF_KLASOR, rel_file))
    if not os.path.isfile(full_path):
        print(f"[HLS HATA] Video dosyası bulunamadı: {full_path}", file=sys.stderr, flush=True)
        return {"durum": "hata", "mesaj": "Video dosyası bulunamadı."}

    beklenecek_oturum = None
    with FFMPEG_LOCK:
        # 1. Aynı (dosya, ses_izi) için mevcut aktif veya tamamlanmış 0s oturumu ara
        aday_oturumlar = []
        if AKTIF_HLS_OTURUM.get("session_id"):
            aday_oturumlar.append(AKTIF_HLS_OTURUM)
        cached_same = HLS_OTURUM_ONBELLEK.get((full_path, audio_idx))
        if cached_same and cached_same.get("session_id") != AKTIF_HLS_OTURUM.get("session_id"):
            aday_oturumlar.append(cached_same)

        for oturum in aday_oturumlar:
            if oturum.get("full_path") != full_path or oturum.get("audio_idx") != audio_idx:
                continue
            if not _oturum_gecerli_mi(oturum):
                continue

            if oturum.get("session_id") != AKTIF_HLS_OTURUM.get("session_id"):
                eski_proc = AKTIF_HLS_OTURUM.get("proc")
                if eski_proc and eski_proc != oturum.get("proc"):
                    _ffmpeg_sureci_sonlandir(eski_proc)
                    _AKTIF_FFMPEG_PROCLAR.discard(eski_proc)
                AKTIF_HLS_OTURUM.update(oturum)
                AKTIF_FFMPEG_PROCESS = oturum.get("proc")

            beklenecek_oturum = dict(oturum)
            break

        if beklenecek_oturum is None:
            # 2. Yeni video veya ses izi değişikliği: önceki aktif FFmpeg süreçlerini sonlandır ve 0s'den başlat
            _tum_aktif_ffmpeg_sonlandir()

            copy_mode, _ = _medya_akisi_bilgisi(full_path, audio_idx)
            session_id = f"s_{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}"
            session_dir = os.path.join(HLS_ANA_TEMP_DIR, session_id)
            os.makedirs(session_dir, exist_ok=True)
            m3u8_path = os.path.join(session_dir, "stream.m3u8")
            ilk_seg_path = os.path.join(session_dir, "seg_00000.m4s" if copy_mode == "hevc" else "seg_00000.ts")
            init_mp4_path = os.path.join(session_dir, "init.mp4") if copy_mode == "hevc" else None

            ffmpeg_bin = _binary_bul("ffmpeg")
            vt_kullan = (copy_mode is None) and IS_MAC and _videotoolbox_destekli_mi()
            cmd = _hls_komutu_olustur(
                ffmpeg_bin, full_path, audio_idx, session_dir,
                copy_mode=copy_mode, use_vt=vt_kullan
            )

            mod_etiketi = (
                "HEVC Stream-Copy (-c:v copy -tag:v hvc1)" if copy_mode == "hevc"
                else ("H.264 Stream-Copy (-c:v copy)" if copy_mode == "h264"
                      else ("h264_videotoolbox" if vt_kullan else "libx264"))
            )
            print(f"[HLS] FFmpeg HLS başlatılıyor [{mod_etiketi}]: {os.path.basename(full_path)} | t=0.00s (hedef={start_t:.2f}s) | aid={audio_idx}", flush=True)
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                **SUBPROCESS_FLAGS
            )
            _AKTIF_FFMPEG_PROCLAR.add(proc)
            _ffmpeg_hata_okuyucu(proc, "FFmpeg-HLS")

            hazir = False
            for _ in range(150):
                if _segmentler_hazir_mi(m3u8_path, ilk_seg_path, init_mp4_path):
                    hazir = True
                    break
                if proc.poll() is not None:
                    if _segmentler_hazir_mi(m3u8_path, ilk_seg_path, init_mp4_path):
                        hazir = True
                    break
                time.sleep(0.02)

            if hazir and start_t > 0.5:
                bitis_bekle = time.monotonic() + 5.0
                while time.monotonic() < bitis_bekle:
                    kapsam, bitti = _m3u8_toplam_sure_hesapla(m3u8_path)
                    if kapsam >= start_t or bitti or proc.poll() is not None:
                        break
                    time.sleep(0.025)

            # İlk deneme başarısız olursa VideoToolbox (Mac) veya libx264 ile yedek başlat
            if not hazir and (vt_kullan or copy_mode is not None):
                print("[HLS UYARI] İlk akış segment üretemedi, donanım hızlandırmalı/uyumlu yedeğe geçiliyor...", file=sys.stderr, flush=True)
                _ffmpeg_sureci_sonlandir(proc)
                _AKTIF_FFMPEG_PROCLAR.discard(proc)
                for f_name in os.listdir(session_dir):
                    try:
                        os.remove(os.path.join(session_dir, f_name))
                    except Exception:
                        pass
                fallback_vt = IS_MAC and _videotoolbox_destekli_mi() and (copy_mode is not None)
                ilk_seg_path = os.path.join(session_dir, "seg_00000.ts")
                init_mp4_path = None
                cmd_sw = _hls_komutu_olustur(
                    ffmpeg_bin, full_path, audio_idx, session_dir,
                    copy_mode=None, use_vt=fallback_vt
                )
                proc = subprocess.Popen(
                    cmd_sw,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    **SUBPROCESS_FLAGS
                )
                _AKTIF_FFMPEG_PROCLAR.add(proc)
                _ffmpeg_hata_okuyucu(proc, "FFmpeg-HLS-Fallback")
                for _ in range(150):
                    if _segmentler_hazir_mi(m3u8_path, ilk_seg_path, None):
                        hazir = True
                        break
                    if proc.poll() is not None:
                        if _segmentler_hazir_mi(m3u8_path, ilk_seg_path, None):
                            hazir = True
                        break
                    time.sleep(0.03)

                if hazir and start_t > 0.5:
                    bitis_bekle = time.monotonic() + 5.0
                    while time.monotonic() < bitis_bekle:
                        kapsam, bitti = _m3u8_toplam_sure_hesapla(m3u8_path)
                        if kapsam >= start_t or bitti or proc.poll() is not None:
                            break
                        time.sleep(0.025)

            if not hazir:
                print(f"[HLS HATA] FFmpeg HLS segmenti üretemedi: {full_path}", file=sys.stderr, flush=True)
                _ffmpeg_sureci_sonlandir(proc)
                _AKTIF_FFMPEG_PROCLAR.discard(proc)
                shutil.rmtree(session_dir, ignore_errors=True)
                return {"durum": "hata", "mesaj": "FFmpeg HLS akışı başlatılamadı."}

            yeni_oturum = {
                "session_id": session_id,
                "session_dir": session_dir,
                "m3u8_path": m3u8_path,
                "proc": proc,
                "full_path": full_path,
                "start_t": 0.0,
                "audio_idx": audio_idx,
            }
            AKTIF_HLS_OTURUM.update(yeni_oturum)
            HLS_OTURUM_ONBELLEK[(full_path, audio_idx)] = yeni_oturum
            AKTIF_FFMPEG_PROCESS = proc

            return {
                "durum": "basarili",
                "session_id": session_id,
                "url": f"http://127.0.0.1:8888/hls/{session_id}/stream.m3u8",
                "cached": False,
                "session_start_t": 0.0,
                "local_seek": start_t
            }

    # Mevcut 0s HLS oturumunu kilidi serbest bırakarak hedef saniyeye kadar bekle (FFmpeg öldürülmeden)
    oturum_id = beklenecek_oturum["session_id"]
    oturum_m3u8 = beklenecek_oturum["m3u8_path"]
    oturum_proc = beklenecek_oturum.get("proc")
    if start_t > 0.0:
        bitis = time.monotonic() + 6.0
        while time.monotonic() < bitis:
            if AKTIF_HLS_OTURUM.get("session_id") != oturum_id:
                break
            diskte_var, _ = _hedef_segment_diskte_mi(beklenecek_oturum, start_t)
            if diskte_var:
                break
            _, bitti, _ = _m3u8_segment_bilgisi(oturum_m3u8)
            if bitti or (oturum_proc is not None and oturum_proc.poll() is not None):
                break
            time.sleep(0.035)

    print(f"[HLS ÖNBELLEK] Tekil 0s zaman çizelgesi korunuyor (t={start_t:.2f}s)", flush=True)
    return {
        "durum": "basarili",
        "session_id": oturum_id,
        "url": f"http://127.0.0.1:8888/hls/{oturum_id}/stream.m3u8",
        "cached": True,
        "session_start_t": 0.0,
        "local_seek": start_t
    }

def _srt_to_webvtt(metin):
    """SRT veya ASS/VTT altyazı metnini temiz bir UTF-8 WebVTT formatına dönüştürür."""
    if not metin:
        return ""
    satirlar = metin.replace("\r\n", "\n").replace("\r", "\n").lstrip("\ufeff").split("\n")
    if satirlar and satirlar[0].strip().startswith("WEBVTT"):
        return "\n".join(satirlar)

    vtt_satirlar = ["WEBVTT", ""]
    zaman_regex = re.compile(r'(\d{1,2}:\d{2}:\d{2})[,\.](\d{3})\s*-->\s*(\d{1,2}:\d{2}:\d{2})[,\.](\d{3})(.*)')
    for s in satirlar:
        m = zaman_regex.match(s.strip())
        if m:
            vtt_satirlar.append(f"{m.group(1)}.{m.group(2)} --> {m.group(3)}.{m.group(4)}{m.group(5)}")
        else:
            vtt_satirlar.append(s)
    return "\n".join(vtt_satirlar)

class VideoStreamHandler(SimpleHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def end_headers(self):
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'GET, HEAD, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Range, Content-Type, Origin, Accept')
        self.send_header('Access-Control-Expose-Headers', 'Content-Range, Content-Length, Accept-Ranges')
        super().end_headers()

    def do_OPTIONS(self):
        self.send_response(200)
        self.send_header('Content-Length', '0')
        self.end_headers()

    def translate_path(self, path):
        parsed = urllib.parse.urlparse(path)
        clean_path = urllib.parse.unquote(parsed.path)
        if clean_path.startswith("/"):
            clean_path = clean_path[1:]
        return os.path.normpath(os.path.join(AKTIF_KLASOR, clean_path))

    def do_HEAD(self):
        self._serve_file(head_only=True)

    def do_GET(self):
        self._serve_file(head_only=False)

    def _serve_file(self, head_only=False):
        parsed_url = urllib.parse.urlparse(self.path)
        clean_req_path = urllib.parse.unquote(parsed_url.path)

        # 1. HLS (.m3u8 ve .ts) Endpoint'i: /hls/<session_id>/<filename>
        if clean_req_path.startswith("/hls/"):
            parts = [p for p in clean_req_path.split("/") if p]
            if len(parts) < 3:
                self.send_error(404, "Gecersiz HLS yolu")
                return
            session_id = parts[1]
            dosya_adi = os.path.basename(parts[2])
            hedef_dosya = os.path.normpath(os.path.join(HLS_ANA_TEMP_DIR, session_id, dosya_adi))

            # Eğer segment henüz yaz체lıyorsa kısa bir süre bekle
            if not os.path.isfile(hedef_dosya):
                for _ in range(30):
                    if os.path.isfile(hedef_dosya) and os.path.getsize(hedef_dosya) > 0:
                        break
                    time.sleep(0.05)

            if not os.path.isfile(hedef_dosya):
                self.send_error(404, "HLS dosyasi bulunamadi")
                return

            if dosya_adi.endswith(".m3u8"):
                content_type = "application/vnd.apple.mpegurl"
            elif dosya_adi.endswith(".ts"):
                content_type = "video/mp2t"
            elif dosya_adi.endswith(".m4s"):
                content_type = "video/iso.segment"
            elif dosya_adi.endswith(".mp4"):
                content_type = "video/mp4"
            else:
                content_type = "application/octet-stream"

            with open(hedef_dosya, "rb") as hf:
                icerik = hf.read()

            size = len(icerik)
            range_hdr = (self.headers.get("Range") or "").strip()
            if range_hdr and dosya_adi.endswith((".ts", ".m4s", ".mp4")):
                m = re.match(r"bytes=(\d*)-(\d*)", range_hdr)
                if m:
                    g1, g2 = m.group(1), m.group(2)
                    start = int(g1) if g1 else 0
                    end = min(int(g2) if g2 else size - 1, size - 1)
                    if 0 <= start < size and start <= end:
                        parca = icerik[start:end + 1]
                        self.send_response(206)
                        self.send_header("Content-Type", content_type)
                        self.send_header("Accept-Ranges", "bytes")
                        self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                        self.send_header("Content-Length", str(len(parca)))
                        self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
                        self.end_headers()
                        if not head_only:
                            try:
                                self.wfile.write(parca)
                                self.wfile.flush()
                            except Exception:
                                pass
                        return

            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(size))
            self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
            self.end_headers()
            if not head_only:
                try:
                    self.wfile.write(icerik)
                    self.wfile.flush()
                except Exception:
                    pass
            return

        # 1b. Geçici WebVTT Altyazı Endpoint'i: /hls-subs/<file_hash>/<filename>
        if clean_req_path.startswith("/hls-subs/"):
            parts = [p for p in clean_req_path.split("/") if p]
            if len(parts) < 3:
                self.send_error(404, "Gecersiz altyazi yolu")
                return
            klasor_hash = os.path.basename(parts[1])
            dosya_adi = os.path.basename(parts[2])
            hedef_dosya = os.path.normpath(os.path.join(HLS_SUBS_TEMP_DIR, klasor_hash, dosya_adi))
            if not os.path.isfile(hedef_dosya):
                self.send_error(404, "Altyazi bulunamadi")
                return
            with open(hedef_dosya, "rb") as sf:
                vtt_icerik = sf.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/vtt; charset=utf-8")
            self.send_header("Content-Length", str(len(vtt_icerik)))
            self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
            self.end_headers()
            if not head_only:
                try:
                    self.wfile.write(vtt_icerik)
                    self.wfile.flush()
                except Exception:
                    pass
            return

        # 2. Doğrudan /transcode?file=...&t=...&aid=... çağrılırsa HLS oturumu başlatıp 302 ile .m3u8'e yönlendir
        if clean_req_path.startswith("/transcode"):
            params = urllib.parse.parse_qs(parsed_url.query)
            rel_file = params.get("file", [""])[0]
            start_t = params.get("t", [0])[0]
            audio_idx = params.get("aid", [0])[0]
            res = hls_oturumu_baslat(rel_file, start_t, audio_idx)
            if res.get("durum") == "basarili":
                self.send_response(302)
                self.send_header("Location", res["url"])
                self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
                self.end_headers()
            else:
                self.send_error(500, res.get("mesaj", "HLS baslatilamadi"))
            return

        path = self.translate_path(self.path)
        if not os.path.isfile(path):
            self.send_error(404, "Dosya bulunamadi")
            return

        size = os.path.getsize(path)
        range_header = self.headers.get('Range')
        
        ext = os.path.splitext(path)[1].lower()
        mime_map = {
            '.mp4': 'video/mp4',
            '.m4v': 'video/mp4',
            '.mov': 'video/quicktime',
            '.webm': 'video/webm',
            '.mkv': 'video/x-matroska',
            '.avi': 'video/x-msvideo',
            '.vtt': 'text/vtt; charset=utf-8',
            '.srt': 'text/plain; charset=utf-8',
        }
        mime_type = mime_map.get(ext)
        if not mime_type:
            mime_type, _ = mimetypes.guess_type(path)
            if not mime_type:
                mime_type = 'video/mp4'

        if range_header:
            match = re.match(r'bytes=(\d*)-(\d*)', range_header.strip())
            if match:
                g1, g2 = match.group(1), match.group(2)
                if not g1 and g2:
                    # suffix-byte-range-spec: bytes=-500
                    suffix_len = int(g2)
                    start = max(0, size - suffix_len)
                    end = size - 1
                else:
                    start = int(g1) if g1 else 0
                    end = int(g2) if g2 else size - 1

                if start >= size or start < 0:
                    self.send_response(416)
                    self.send_header('Content-Range', f'bytes */{size}')
                    self.send_header('Content-Length', '0')
                    self.end_headers()
                    return

                end = min(end, size - 1)
                length = end - start + 1
                self.send_response(206)
                self.send_header('Content-Type', mime_type)
                self.send_header('Accept-Ranges', 'bytes')
                self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
                self.send_header('Content-Length', str(length))
                self.send_header('Cache-Control', 'no-cache')
                self.end_headers()

                if head_only:
                    return

                with open(path, 'rb') as f:
                    f.seek(start)
                    kalan = length
                    while kalan > 0:
                        parca = min(512 * 1024, kalan)
                        veri = f.read(parca)
                        if not veri:
                            break
                        try:
                            self.wfile.write(veri)
                        except (BrokenPipeError, ConnectionResetError, Exception):
                            break
                        kalan -= len(veri)
                return

        self.send_response(200)
        self.send_header('Content-Type', mime_type)
        self.send_header('Accept-Ranges', 'bytes')
        self.send_header('Content-Length', str(size))
        self.send_header('Cache-Control', 'no-cache')
        self.end_headers()

        if head_only:
            return

        with open(path, 'rb') as f:
            while True:
                veri = f.read(512 * 1024)
                if not veri:
                    break
                try:
                    self.wfile.write(veri)
                except (BrokenPipeError, ConnectionResetError, Exception):
                    break

    def log_message(self, format, *args):
        pass

class ReusableThreadingServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

def sunucuyu_baslat():
    try:
        server = ReusableThreadingServer(('127.0.0.1', 8888), VideoStreamHandler)
        server.serve_forever()
    except Exception:
        pass

threading.Thread(target=sunucuyu_baslat, daemon=True).start()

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
    "dut": "Dutch", "nld": "Dutch", "nl": "Dutch",
    "pol": "Polish", "pl": "Polish",
    "swe": "Swedish", "sv": "Swedish",
    "nor": "Norwegian", "nob": "Norwegian", "nno": "Norwegian", "no": "Norwegian",
    "dan": "Danish", "da": "Danish",
    "fin": "Finnish", "fi": "Finnish",
    "hun": "Hungarian", "hu": "Hungarian",
    "ces": "Czech", "cze": "Czech", "cs": "Czech",
    "ron": "Romanian", "rum": "Romanian", "ro": "Romanian",
    "ell": "Greek", "gre": "Greek", "el": "Greek",
    "heb": "Hebrew", "he": "Hebrew",
    "hin": "Hindi", "hi": "Hindi",
    "ind": "Indonesian", "id": "Indonesian",
    "tha": "Thai", "th": "Thai",
    "vie": "Vietnamese", "vi": "Vietnamese",
    "ukr": "Ukrainian", "uk": "Ukrainian",
    "bul": "Bulgarian", "bg": "Bulgarian",
    "hrv": "Croatian", "hr": "Croatian",
    "srp": "Serbian", "sr": "Serbian",
    "slv": "Slovenian", "sl": "Slovenian",
    "slk": "Slovak", "slo": "Slovak", "sk": "Slovak",
    "may": "Malay", "msa": "Malay", "ms": "Malay",
}

def _altyazi_etiketi_olustur(lang, title, disposition=None, sira_no=1):
    """Altyazı izi için dil ve başlık etiketini (ör. English, English [SDH], Turkish) oluşturur."""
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
        elif is_cc and re.fullmatch(r'[\W_]*(sdh|cc|dubtitle|dubtitles|hearing[\s._\-]*impaired|closed[\s._\-]*captions?)[\W_]*', t_low):
            etiket = f"{dil_adi} [CC]" if "cc" in t_low and "sdh" not in t_low else f"{dil_adi} [SDH]"
        elif is_signs and re.fullmatch(r'[\W_]*(forced|signs?(?:\s*&\s*songs?)?)[\W_]*', t_low):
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

def _altyazi_onbellek_klasoru(tam_yol):
    """Video dosyası için geçici HLS altyazı klasörü yolunu döndürür (/tmp/temu_netflix_hls/subs/<hash>)."""
    norm_yol = os.path.normpath(tam_yol)
    try:
        st = os.stat(norm_yol)
        imza = f"{norm_yol}|{st.st_size}|{int(st.st_mtime)}"
    except Exception:
        imza = norm_yol
    klasor_adi = hashlib.md5(imza.encode("utf-8", errors="ignore")).hexdigest()[:16]
    hedef_klasor = os.path.join(HLS_SUBS_TEMP_DIR, klasor_adi)
    os.makedirs(hedef_klasor, exist_ok=True)
    return hedef_klasor

def _kalici_senkron_koku():
    """Senkronize edilmiş altyazıların uygulama kapansa bile kalıcı saklandığı dizini döndürür."""
    if IS_MAC:
        kok = os.path.expanduser("~/Library/Application Support/Noctis/synced_subs")
    elif IS_WIN:
        local_app = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~\\AppData\\Local")
        kok = os.path.join(local_app, "Noctis", "synced_subs")
    else:
        kok = os.path.expanduser("~/.local/share/Noctis/synced_subs")
    return kok

def _kalici_senkron_yollari(tam_yol, sub_id):
    """Verilen video + sub_id için kalıcı senkronize .vtt ve orijinal yedek .orig.vtt yollarını döndürür."""
    norm_yol = os.path.normpath(tam_yol)
    try:
        st = os.stat(norm_yol)
        imza = f"{norm_yol}|{st.st_size}|{int(st.st_mtime)}"
    except Exception:
        imza = norm_yol
    video_hash = hashlib.md5(imza.encode("utf-8", errors="ignore")).hexdigest()[:16]
    sub_hash = hashlib.md5(str(sub_id or "default").encode("utf-8", errors="ignore")).hexdigest()[:12]
    klasor = os.path.join(_kalici_senkron_koku(), video_hash)
    os.makedirs(klasor, exist_ok=True)
    return (
        os.path.join(klasor, f"{sub_hash}.vtt"),
        os.path.join(klasor, f"{sub_hash}.orig.vtt"),
    )

def _kalici_senkron_varsa_uygula(tam_yol, sub_id, vtt_hedef):
    """Bu video + sub_id için daha önce sese oturtulmuş kalıcı altyazı varsa hedef .vtt üzerine uygular."""
    if not tam_yol or not sub_id or not vtt_hedef:
        return False
    try:
        sync_vtt, _ = _kalici_senkron_yollari(tam_yol, sub_id)
        if os.path.isfile(sync_vtt) and os.path.getsize(sync_vtt) > 20:
            os.makedirs(os.path.dirname(vtt_hedef), exist_ok=True)
            tmp_vtt = f"{vtt_hedef}.{uuid.uuid4().hex[:6]}.sync.vtt"
            shutil.copyfile(sync_vtt, tmp_vtt)
            os.replace(tmp_vtt, vtt_hedef)
            return True
    except Exception:
        pass
    return False

def _gomulu_altyazi_vtt_yolu(tam_yol, stream_idx=None, sub_ord=0):
    """Geçici HLS klasörü altında ilgili gömülü altyazı akışının .vtt dosya yolunu döndürür."""
    klasor = _altyazi_onbellek_klasoru(tam_yol)
    dosya_adi = f"sub_{stream_idx}.vtt" if stream_idx is not None else f"sub_ord_{sub_ord}.vtt"
    return os.path.join(klasor, dosya_adi)

def _zaman_etiketi_saniyeye(zaman_str):
    parcalar = str(zaman_str or "").strip().replace(",", ".").split(":")
    if len(parcalar) == 3:
        return int(parcalar[0]) * 3600 + int(parcalar[1]) * 60 + float(parcalar[2])
    if len(parcalar) == 2:
        return int(parcalar[0]) * 60 + float(parcalar[1])
    return 0.0

def _saniye_vtt_etiketine(saniye):
    ms_toplam = max(0, int(round(float(saniye) * 1000.0)))
    saat, kalan = divmod(ms_toplam, 3600_000)
    dakika, kalan = divmod(kalan, 60_000)
    sn, ms = divmod(kalan, 1000)
    return f"{saat:02d}:{dakika:02d}:{sn:02d}.{ms:03d}"

_VTT_ZAMAN_SATIR_RE = re.compile(
    r"^((?:\d{1,3}:)?\d{1,2}:\d{2}[.,]\d{2,3})\s*-->\s*((?:\d{1,3}:)?\d{1,2}:\d{2}[.,]\d{2,3})(.*)$"
)

def _vtt_cuelari_oku(vtt_yolu):
    """WebVTT dosyasındaki tüm (baslangic_sn, bitis_sn) zaman aralıklarını döndürür."""
    cuelar = []
    if not vtt_yolu or not os.path.isfile(vtt_yolu):
        return cuelar
    try:
        with open(vtt_yolu, "r", encoding="utf-8", errors="replace") as f:
            for satir in f:
                m = _VTT_ZAMAN_SATIR_RE.match(satir.strip())
                if not m:
                    continue
                bas = _zaman_etiketi_saniyeye(m.group(1))
                bit = _zaman_etiketi_saniyeye(m.group(2))
                if bit > bas >= 0.0:
                    cuelar.append((bas, bit))
    except Exception:
        pass
    return cuelar

def _vtt_zaman_donustur(kaynak_vtt, hedef_vtt, ofset_sn, oran=1.0):
    """Kaynak .vtt içindeki tüm zaman damgalarına (t * oran + ofset_sn) dönüşümü uygulayıp hedefe atomik yazar."""
    if not kaynak_vtt or not os.path.isfile(kaynak_vtt):
        return False
    tmp_vtt = f"{hedef_vtt}.{uuid.uuid4().hex[:6]}.shift.vtt"
    try:
        with open(kaynak_vtt, "r", encoding="utf-8", errors="replace") as f:
            satirlar = f.read().splitlines()

        degisti = False
        yeni_satirlar = []
        for satir in satirlar:
            m = _VTT_ZAMAN_SATIR_RE.match(satir.strip())
            if not m:
                yeni_satirlar.append(satir)
                continue
            bas = _zaman_etiketi_saniyeye(m.group(1))
            bit = _zaman_etiketi_saniyeye(m.group(2))
            yeni_bas = max(0.0, bas * float(oran) + float(ofset_sn))
            yeni_bit = max(yeni_bas + 0.05, bit * float(oran) + float(ofset_sn))
            kuyruk = m.group(3) or ""
            yeni_satirlar.append(f"{_saniye_vtt_etiketine(yeni_bas)} --> {_saniye_vtt_etiketine(yeni_bit)}{kuyruk}")
            degisti = True

        if not degisti:
            return False

        os.makedirs(os.path.dirname(os.path.abspath(hedef_vtt)), exist_ok=True)
        with open(tmp_vtt, "w", encoding="utf-8") as f:
            f.write("\n".join(yeni_satirlar) + "\n")
        os.replace(tmp_vtt, hedef_vtt)
        return True
    except Exception:
        return False
    finally:
        if os.path.isfile(tmp_vtt):
            try:
                os.remove(tmp_vtt)
            except Exception:
                pass

def _video_baslangic_ofseti_getir(tam_yol, probe_data=None):
    """FFprobe üzerinden video akışının start_time başlangıç ofsetini saniye cinsinden döndürür."""
    streams = probe_data.get("streams") if isinstance(probe_data, dict) else None
    if streams is None:
        ffprobe_bin = _binary_bul("ffprobe")
        try:
            cmd = [
                ffprobe_bin, "-v", "quiet", "-print_format", "json",
                "-show_streams", "-select_streams", "v:0", os.path.normpath(tam_yol)
            ]
            res = subprocess.run(cmd, timeout=6, capture_output=True, **SUBPROCESS_FLAGS)
            data = json.loads(res.stdout.decode("utf-8", errors="ignore") or "{}")
            streams = data.get("streams") or []
        except Exception:
            streams = []

    for st in streams:
        if st.get("codec_type") == "video":
            raw = st.get("start_time")
            try:
                val = float(raw)
                if val == val and abs(val) < 86400.0:
                    return val
            except Exception:
                pass
            break
    return 0.0

def _vtt_zaman_hizala(vtt_path, offset_sn):
    """Çıkarılan .vtt dosyasındaki tüm zaman damgalarını video start_time ofsetiyle (-offset_sn) hizalar."""
    try:
        ofset = float(offset_sn or 0.0)
    except Exception:
        return
    if not vtt_path or not os.path.isfile(vtt_path) or abs(ofset) < 0.005:
        return

    zaman_satir_re = re.compile(r"^((?:\d{1,3}:)?\d{2}:\d{2}\.\d{3})\s*-->\s*((?:\d{1,3}:)?\d{2}:\d{2}\.\d{3})(.*)$")
    try:
        with open(vtt_path, "r", encoding="utf-8", errors="replace") as f:
            satirlar = f.read().splitlines()

        degisti = False
        yeni_satirlar = []
        for satir in satirlar:
            m = zaman_satir_re.match(satir.strip())
            if not m:
                yeni_satirlar.append(satir)
                continue
            bas = _zaman_etiketi_saniyeye(m.group(1))
            bit = _zaman_etiketi_saniyeye(m.group(2))
            yeni_bas = max(0.0, bas - ofset)
            yeni_bit = max(yeni_bas + 0.05, bit - ofset)
            kuyruk = m.group(3) or ""
            yeni_satirlar.append(f"{_saniye_vtt_etiketine(yeni_bas)} --> {_saniye_vtt_etiketine(yeni_bit)}{kuyruk}")
            degisti = True

        if degisti:
            with open(vtt_path, "w", encoding="utf-8") as f:
                f.write("\n".join(yeni_satirlar) + "\n")
    except Exception:
        pass

def _tek_altyazi_ffmpeg_cikar(ffmpeg_bin, tam_yol, map_target, vtt_hedef, timeout_sn=45, video_offset=0.0):
    """Tek bir gömülü altyazı akışını FFmpeg ile .vtt olarak geçici dosyaya çıkarır, video ofsetiyle hizalar ve atomik taşır."""
    os.makedirs(os.path.dirname(vtt_hedef), exist_ok=True)
    tmp_vtt = f"{vtt_hedef}.{uuid.uuid4().hex[:6]}.tmp.vtt"
    cmd = [
        ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error",
        "-i", tam_yol,
        "-map", map_target,
        "-c:s", "webvtt",
        tmp_vtt
    ]
    proc = None
    try:
        proc = subprocess.Popen(
            cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, **SUBPROCESS_FLAGS
        )
        with _SUB_EXTRACT_LOCK:
            _AKTIF_SUB_PROCLAR.add(proc)
        _, stderr_b = proc.communicate(timeout=timeout_sn)
        if stderr_b:
            err_txt = stderr_b.decode("utf-8", errors="replace").strip()
            if err_txt:
                print(f"[FFmpeg-Subtitle STDERR] {err_txt}", file=sys.stderr, flush=True)
        if os.path.isfile(tmp_vtt) and os.path.getsize(tmp_vtt) > 20:
            _vtt_zaman_hizala(tmp_vtt, video_offset)
            os.replace(tmp_vtt, vtt_hedef)
            return True
    except Exception as e:
        if proc and proc.poll() is None:
            _ffmpeg_sureci_sonlandir(proc)
        print(f"[FFmpeg-Subtitle HATA] {e}", file=sys.stderr, flush=True)
    finally:
        if proc:
            with _SUB_EXTRACT_LOCK:
                _AKTIF_SUB_PROCLAR.discard(proc)
        if os.path.isfile(tmp_vtt):
            try:
                os.remove(tmp_vtt)
            except Exception:
                pass
    return False

def _arka_planda_altyazilari_cikar(tam_yol, embedded_tracks):
    """
    Tespit edilen tüm metin tabanlı gömülü altyazı izlerini tek geçişte (veya hata halinde
    tekil yedekle) arka planda .vtt dosyaları olarak geçici HLS klasörüne çıkarır.
    """
    if not embedded_tracks:
        return

    norm_yol = os.path.normpath(tam_yol)
    ffmpeg_bin = _binary_bul("ffmpeg")
    yapilacaklar = []

    with _SUB_EXTRACT_LOCK:
        for tr in embedded_tracks:
            stream_idx = tr.get("stream_index")
            sub_ord = tr.get("sub_index", 0)
            vtt_hedef = tr.get("vtt_path") or _gomulu_altyazi_vtt_yolu(norm_yol, stream_idx, sub_ord)
            if os.path.isfile(vtt_hedef) and os.path.getsize(vtt_hedef) > 20:
                continue
            key = (norm_yol, stream_idx)
            if key in _SUB_EXTRACT_EVENTS:
                continue
            ev = threading.Event()
            _SUB_EXTRACT_EVENTS[key] = ev
            yapilacaklar.append((key, stream_idx, sub_ord, vtt_hedef, ev))

    if not yapilacaklar:
        return

    def _calistir():
        proc = None
        gecici_yollar = []
        try:
            cmd = [ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error", "-i", norm_yol]
            for _, stream_idx, sub_ord, vtt_hedef, _ in yapilacaklar:
                map_target = f"0:{stream_idx}" if stream_idx is not None else f"0:s:{sub_ord}"
                tmp_vtt = f"{vtt_hedef}.{uuid.uuid4().hex[:6]}.tmp.vtt"
                cmd += ["-map", map_target, "-c:s", "webvtt", tmp_vtt]
                gecici_yollar.append((stream_idx, sub_ord, vtt_hedef, tmp_vtt))

            proc = subprocess.Popen(
                cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, **SUBPROCESS_FLAGS
            )
            with _SUB_EXTRACT_LOCK:
                _AKTIF_SUB_PROCLAR.add(proc)
            try:
                _, stderr_b = proc.communicate(timeout=60)
                if stderr_b:
                    err_txt = stderr_b.decode("utf-8", errors="replace").strip()
                    if err_txt:
                        print(f"[FFmpeg-SubBatch STDERR] {err_txt}", file=sys.stderr, flush=True)
            except Exception as e:
                if proc.poll() is None:
                    _ffmpeg_sureci_sonlandir(proc)
                print(f"[FFmpeg-SubBatch HATA] {e}", file=sys.stderr, flush=True)
            finally:
                with _SUB_EXTRACT_LOCK:
                    _AKTIF_SUB_PROCLAR.discard(proc)

            for (_, _, _, _, ev), (stream_idx, sub_ord, vtt_hedef, tmp_vtt) in zip(yapilacaklar, gecici_yollar):
                basarili = False
                if os.path.isfile(tmp_vtt) and os.path.getsize(tmp_vtt) > 20:
                    try:
                        os.replace(tmp_vtt, vtt_hedef)
                        basarili = True
                    except Exception:
                        pass
                elif os.path.isfile(tmp_vtt):
                    try:
                        os.remove(tmp_vtt)
                    except Exception:
                        pass

                if basarili:
                    ev.set()

            # Toplu geçişte başarısız olan iz varsa tekil FFmpeg komutuyla tekrar dene
            for key, stream_idx, sub_ord, vtt_hedef, ev in yapilacaklar:
                if os.path.isfile(vtt_hedef) and os.path.getsize(vtt_hedef) > 20:
                    ev.set()
                    continue
                map_target = f"0:{stream_idx}" if stream_idx is not None else f"0:s:{sub_ord}"
                _tek_altyazi_ffmpeg_cikar(ffmpeg_bin, norm_yol, map_target, vtt_hedef, timeout_sn=45)
                ev.set()
        finally:
            for _, _, _, tmp_vtt in gecici_yollar:
                if os.path.isfile(tmp_vtt):
                    try:
                        os.remove(tmp_vtt)
                    except Exception:
                        pass
            with _SUB_EXTRACT_LOCK:
                for key, _, _, _, ev in yapilacaklar:
                    ev.set()
                    if _SUB_EXTRACT_EVENTS.get(key) is ev:
                        _SUB_EXTRACT_EVENTS.pop(key, None)

    threading.Thread(target=_calistir, daemon=True).start()

SRCLANG_HARITASI = {
    "eng": "en", "en": "en", "en-us": "en", "en-gb": "en",
    "tur": "tr", "tr": "tr",
    "fre": "fr", "fra": "fr", "fr": "fr",
    "ger": "de", "deu": "de", "de": "de",
    "spa": "es", "es": "es",
    "ita": "it", "it": "it",
    "jpn": "ja", "ja": "ja",
    "kor": "ko", "ko": "ko",
    "rus": "ru", "ru": "ru",
    "ara": "ar", "ar": "ar",
    "por": "pt", "pt": "pt",
    "chi": "zh", "zho": "zh", "zh": "zh",
    "dut": "nl", "nld": "nl", "nl": "nl",
    "pol": "pl", "pl": "pl",
    "swe": "sv", "sv": "sv",
    "nor": "no", "nob": "no", "nno": "no", "no": "no",
    "dan": "da", "da": "da",
    "fin": "fi", "fi": "fi",
    "hun": "hu", "hu": "hu",
    "ces": "cs", "cze": "cs", "cs": "cs",
    "ron": "ro", "rum": "ro", "ro": "ro",
    "ell": "el", "gre": "el", "el": "el",
    "heb": "he", "he": "he",
    "hin": "hi", "hi": "hi",
    "ind": "id", "id": "id",
    "tha": "th", "th": "th",
    "vie": "vi", "vi": "vi",
    "ukr": "uk", "uk": "uk",
}

def _srclang_kodu(lang):
    l_clean = (lang or "").strip().lower()
    if l_clean in SRCLANG_HARITASI:
        return SRCLANG_HARITASI[l_clean]
    if len(l_clean) >= 2 and l_clean != "und":
        return l_clean[:2]
    return "en"

def _vtt_url_olustur(vtt_path, cache_bust=False):
    """Geçici HLS altyazı klasöründeki .vtt dosyası için yerel HTTP URL'si döndürür."""
    try:
        rel = os.path.relpath(os.path.normpath(vtt_path), os.path.normpath(HLS_SUBS_TEMP_DIR))
        parcalar = [p for p in rel.split(os.sep) if p and p != ".."]
        if len(parcalar) >= 2:
            klasor_hash = urllib.parse.quote(parcalar[-2])
            dosya_adi = urllib.parse.quote(parcalar[-1])
            url = f"http://127.0.0.1:8888/hls-subs/{klasor_hash}/{dosya_adi}"
            if cache_bust:
                url += f"?v={int(time.time() * 1000)}"
            return url
    except Exception:
        pass
    return ""

def _metin_vtt_dosyasina_yaz(tam_yol, dosya_adi, metin):
    """Verilen SRT/VTT metnini WebVTT olarak geçici HLS altyazı klasörüne atomik yazar ve (yol, url) döndürür."""
    vtt_metin = _srt_to_webvtt(metin)
    if not vtt_metin or "-->" not in vtt_metin:
        return None, ""
    vtt_hedef = os.path.join(_altyazi_onbellek_klasoru(tam_yol), dosya_adi)
    tmp_vtt = f"{vtt_hedef}.{uuid.uuid4().hex[:6]}.tmp.vtt"
    try:
        with open(tmp_vtt, "w", encoding="utf-8") as f:
            f.write(vtt_metin)
        if os.path.isfile(tmp_vtt) and os.path.getsize(tmp_vtt) > 20:
            os.replace(tmp_vtt, vtt_hedef)
            return vtt_hedef, _vtt_url_olustur(vtt_hedef)
    except Exception:
        pass
    finally:
        if os.path.isfile(tmp_vtt):
            try:
                os.remove(tmp_vtt)
            except Exception:
                pass
    return None, ""

def _harici_altyazi_vtt_hazirla(tam_yol, ext_path, sira_no):
    """Harici .srt/.vtt dosyasını Türkçe kodlama korumasıyla WebVTT'ye çevirip HTTP üzerinden servis edilir hale getirir."""
    vtt_hedef = os.path.join(_altyazi_onbellek_klasoru(tam_yol), f"ext_{sira_no}.vtt")
    if os.path.isfile(vtt_hedef) and os.path.getsize(vtt_hedef) > 20:
        return vtt_hedef, _vtt_url_olustur(vtt_hedef)
    try:
        with open(ext_path, "rb") as f:
            raw_bytes = f.read()
        if not raw_bytes.strip():
            return None, ""
        ham_metin = _turkce_kodlama_sec(raw_bytes)
        return _metin_vtt_dosyasina_yaz(tam_yol, f"ext_{sira_no}.vtt", ham_metin)
    except Exception:
        return None, ""

def _harici_dosya_izlerini_tara(tam_yol, vtt_olustur=False):
    """Video yanındaki harici .srt/.vtt dosyalarını tarar."""
    tam_yol = os.path.normpath(tam_yol)
    temel = os.path.splitext(tam_yol)[0]
    klasor = os.path.dirname(tam_yol)
    sonuc = []
    if not os.path.exists(klasor):
        return sonuc

    eklenen_yollar = set()
    temel_isim = os.path.basename(temel).lower()
    klasor_dosyalari = sorted(os.listdir(klasor))
    video_sayisi = sum(1 for f in klasor_dosyalari if f.lower().endswith(('.mp4', '.mkv', '.webm', '.avi', '.mov', '.m4v')))

    for f in klasor_dosyalari:
        f_low = f.lower()
        if not f_low.endswith(('.srt', '.vtt')) or f_low.endswith(('.extracted.vtt', '.dubtitle.vtt', '.dub_whisper.vtt')):
            continue
        tam_sub_yolu = os.path.normpath(os.path.join(klasor, f))
        sub_koku = os.path.splitext(f_low)[0]
        if sub_koku.startswith(temel_isim) or temel_isim.startswith(sub_koku) or video_sayisi == 1:
            if tam_sub_yolu in eklenen_yollar:
                continue
            eklenen_yollar.add(tam_sub_yolu)
            is_cc = _cc_sdh_mi(f_low)
            is_eng = _ingilizce_mi("", f_low) or any(x in f_low for x in (".en.", ".eng."))
            is_tur = any(x in f_low for x in (".tr.", ".tur.", "turkce", "türkçe"))
            lang_code = "eng" if is_eng else ("tur" if is_tur else "und")

            dil_eki = "Turkish" if is_tur else ("English" if is_eng else "Harici")
            cc_eki = " [CC/SDH]" if is_cc else ""
            etiket = f"{dil_eki} - {f}{cc_eki}"

            vtt_path = ""
            vtt_url = ""
            if vtt_olustur:
                vp, vu = _harici_altyazi_vtt_hazirla(tam_yol, tam_sub_yolu, len(sonuc))
                if not vp:
                    continue
                vtt_path, vtt_url = vp, vu

            synced_flag = False
            if vtt_olustur and vtt_path:
                synced_flag = _kalici_senkron_varsa_uygula(tam_yol, f"ext:{tam_sub_yolu}", vtt_path)
                if synced_flag:
                    vtt_url = _vtt_url_olustur(vtt_path, cache_bust=True) or vtt_url

            sonuc.append({
                "id": f"ext:{tam_sub_yolu}",
                "source": "external",
                "path": tam_sub_yolu,
                "vtt_path": vtt_path or tam_sub_yolu,
                "vtt_url": vtt_url,
                "language": lang_code,
                "srclang": _srclang_kodu(lang_code),
                "title": f,
                "label": etiket,
                "is_cc": is_cc,
                "is_signs": False,
                "is_english": is_eng,
                "synced": synced_flag,
                "ready": bool(vtt_url) if vtt_olustur else True,
            })
    return sonuc

_SURUM_GENEL_TOKENLER = {
    "1080p", "2160p", "720p", "480p", "4k", "uhd", "x265", "x264", "h265", "h264",
    "hevc", "avc", "10bit", "8bit", "hdr", "hdr10", "dv", "dovi", "bluray", "bdrip",
    "brrip", "remux", "web", "dl", "webdl", "webrip", "hdtv", "aac", "ac3", "eac3",
    "ddp", "ddp5", "dts", "atmos", "truehd", "flac", "dual", "multi", "mkv", "mp4",
    "avi", "proper", "repack", "extended", "uncut", "internal", "sub", "subs",
}

def _video_surum_profili(tam_yol):
    """Video dosya adından sürüm kaynağını (BluRay/WEB-DL/WEBRip), çözünürlüğü, etiketleri ve release grubunu çıkarır."""
    ad = os.path.splitext(os.path.basename(str(tam_yol or "")))[0].lower()
    kaynak = ""
    if re.search(r"\b(bluray|blu-ray|bdrip|brrip|remux)\b", ad):
        kaynak = "bluray"
    elif re.search(r"\b(web-?dl)\b", ad):
        kaynak = "web-dl"
    elif re.search(r"\b(web-?rip)\b", ad):
        kaynak = "webrip"
    elif re.search(r"\b(hdtv)\b", ad):
        kaynak = "hdtv"

    cozunurluk = ""
    for res_tag in ("2160p", "1080p", "720p"):
        if re.search(rf"\b{res_tag}\b", ad):
            cozunurluk = res_tag
            break

    etiketler = set()
    for et in ("x265", "hevc", "h265", "x264", "h264", "10bit", "hdr", "amzn", "nf", "dsnp", "hmax", "atvp", "remux"):
        if re.search(rf"\b{et}\b", ad):
            etiketler.add(et)

    grup = ""
    m_end = re.search(r"-([a-z0-9]{2,18})(?:\[[^\]]+\])?$", ad)
    if m_end and m_end.group(1) not in _SURUM_GENEL_TOKENLER and not re.fullmatch(r"s?\d+e?\d*", m_end.group(1)):
        grup = m_end.group(1)
    else:
        for m_br in re.findall(r"\[([a-z0-9]{2,18})\]", ad):
            if m_br not in _SURUM_GENEL_TOKENLER:
                grup = m_br
                break

    kelimeler = {
        tok for tok in re.findall(r"[a-z0-9]+", ad)
        if len(tok) >= 3 and tok not in _SURUM_GENEL_TOKENLER and not re.fullmatch(r"s?\d+e?\d+", tok)
    }
    return {
        "kaynak": kaynak,
        "cozunurluk": cozunurluk,
        "etiketler": etiketler,
        "grup": grup,
        "kelimeler": kelimeler,
    }

def _opensubtitles_aday_puanla(aday, profil):
    """OpenSubtitles adayını video dosya adındaki sürüm/kaynak/çözünürlük/grup sinyallerine göre puanlar."""
    parcalar = []
    for k in ("title", "name", "filename", "release", "SubFileName", "id", "url"):
        val = aday.get(k)
        if val:
            parcalar.append(urllib.parse.unquote(str(val)))
    metin = " ".join(parcalar).lower()
    if not metin:
        return 0

    puan = 0
    grup = profil.get("grup") or ""
    if grup and re.search(rf"(?<![a-z0-9]){re.escape(grup)}(?![a-z0-9])", metin):
        puan += 100

    aday_kaynak = ""
    if re.search(r"\b(bluray|blu-ray|bdrip|brrip|remux)\b", metin):
        aday_kaynak = "bluray"
    elif re.search(r"\b(web-?dl)\b", metin):
        aday_kaynak = "web-dl"
    elif re.search(r"\b(web-?rip)\b", metin):
        aday_kaynak = "webrip"
    elif re.search(r"\b(hdtv)\b", metin):
        aday_kaynak = "hdtv"

    hedef_kaynak = profil.get("kaynak") or ""
    if hedef_kaynak and aday_kaynak:
        if aday_kaynak == hedef_kaynak:
            puan += 50
        else:
            puan -= 30

    coz = profil.get("cozunurluk") or ""
    if coz and re.search(rf"\b{re.escape(coz)}\b", metin):
        puan += 20

    for et in profil.get("etiketler") or ():
        if re.search(rf"\b{re.escape(et)}\b", metin):
            puan += 10

    extra = 0
    for kel in profil.get("kelimeler") or ():
        if kel in metin:
            extra += 3
            if extra >= 15:
                break
    return puan + extra

def altyaziyi_sese_senkronla(video_yolu, vtt_yolu, orig_yedek_yolu=None):
    """
    FFmpeg ile videonun ses izini 16 kHz mono ham PCM olarak akıtır, 100 ms'lik pencerelerde
    konuşma enerji zarfını çıkarır ve .vtt konuşma maskesiyle FFT çapraz korelasyonu
    üzerinden (-120s..+120s, hız oranları 1.0, 23.976/25.0, 25.0/23.976) en iyi kaymayı
    bularak .vtt zaman damgalarını günceller.
    """
    if np is None:
        return {"durum": "hata", "mesaj": "numpy modülü bulunamadı."}
    if not video_yolu or not os.path.isfile(video_yolu):
        return {"durum": "hata", "mesaj": "Video dosyası bulunamadı."}
    if not vtt_yolu or not os.path.isfile(vtt_yolu):
        return {"durum": "hata", "mesaj": "Altyazı dosyası bulunamadı."}

    norm_video = os.path.normpath(video_yolu)
    kaynak_vtt = vtt_yolu
    if orig_yedek_yolu:
        try:
            os.makedirs(os.path.dirname(os.path.abspath(orig_yedek_yolu)), exist_ok=True)
            if os.path.isfile(orig_yedek_yolu) and os.path.getsize(orig_yedek_yolu) > 20:
                kaynak_vtt = orig_yedek_yolu
            else:
                shutil.copyfile(vtt_yolu, orig_yedek_yolu)
                kaynak_vtt = orig_yedek_yolu
        except Exception:
            kaynak_vtt = vtt_yolu

    cuelar = _vtt_cuelari_oku(kaynak_vtt)
    if len(cuelar) < 3:
        return {"durum": "hata", "mesaj": "Senkronizasyon için yeterli altyazı satırı yok."}

    ffmpeg_bin = _binary_bul("ffmpeg")
    cmd = [
        ffmpeg_bin, "-v", "error",
        "-i", norm_video,
        "-vn", "-ac", "1", "-ar", "16000", "-f", "s16le",
        "pipe:1",
    ]
    pencere_ornek = 1600   # 100 ms @ 16 kHz
    pencere_bayt = pencere_ornek * 2
    okuma_blok = pencere_bayt * 500  # ~50 sn / blok
    max_pencere = 144000   # Azami 4 saat
    rms_bloklar = []
    toplam_pencere = 0

    proc = None
    try:
        proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **SUBPROCESS_FLAGS
        )
        with _SUB_EXTRACT_LOCK:
            _AKTIF_SUB_PROCLAR.add(proc)

        artik = b""
        while toplam_pencere < max_pencere:
            parca = proc.stdout.read(okuma_blok) if proc.stdout else b""
            if not parca:
                break
            veri = artik + parca
            tam_bayt = (len(veri) // pencere_bayt) * pencere_bayt
            artik = veri[tam_bayt:]
            if tam_bayt <= 0:
                continue
            ornekler = np.frombuffer(veri[:tam_bayt], dtype=np.int16).astype(np.float32)
            kareler = ornekler.reshape(-1, pencere_ornek)
            blok_rms = np.sqrt(np.mean(kareler * kareler, axis=1))
            if toplam_pencere + len(blok_rms) > max_pencere:
                blok_rms = blok_rms[:max_pencere - toplam_pencere]
            rms_bloklar.append(blok_rms)
            toplam_pencere += len(blok_rms)

        try:
            proc.wait(timeout=5)
        except Exception:
            _ffmpeg_sureci_sonlandir(proc, hizli=True)
    except Exception as e:
        if proc and proc.poll() is None:
            _ffmpeg_sureci_sonlandir(proc, hizli=True)
        return {"durum": "hata", "mesaj": f"Ses çözümleme hatası: {e}"}
    finally:
        if proc:
            try:
                if proc.stdout:
                    proc.stdout.close()
            except Exception:
                pass
            with _SUB_EXTRACT_LOCK:
                _AKTIF_SUB_PROCLAR.discard(proc)

    if not rms_bloklar:
        return {"durum": "hata", "mesaj": "Video ses verisi okunamadı."}

    rms = np.concatenate(rms_bloklar)
    if len(rms) < 20:
        return {"durum": "hata", "mesaj": "Video süresi otomatik senkronizasyon için çok kısa."}

    med = float(np.median(rms))
    p25 = float(np.percentile(rms, 25))
    olcek = max(med, p25, 1.0)
    env = np.log1p(rms / olcek)
    p99 = float(np.percentile(env, 99.5))
    env = np.clip(env, 0.0, max(p99, 1e-6))
    env_std = float(env.std())
    if env_std < 1e-6:
        return {"durum": "hata", "mesaj": "Ses izinde belirgin konuşma dinamiği bulunamadı."}
    env = (env - float(env.mean())) / env_std

    n_env = len(env)
    max_cue_bit = max(bit for _, bit in cuelar)
    oranlar = (1.0, 23.976 / 25.0, 25.0 / 23.976)

    en_iyi_ofset = 0.0
    en_iyi_oran = 1.0
    en_iyi_skor = -1e9
    baz_skor = None

    for oran in oranlar:
        if oran != 1.0 and max_cue_bit < 120.0:
            continue
        n_mask = min(max(n_env, int(np.ceil(max_cue_bit * oran * 10.0)) + 2), n_env + 2400)
        if n_mask < 20:
            continue
        mask = np.zeros(n_mask, dtype=np.float32)
        for bas, bit in cuelar:
            s_i = int(round(bas * oran * 10.0))
            e_i = int(round(bit * oran * 10.0))
            if e_i <= 0 or s_i >= n_mask:
                continue
            s_clamped = max(0, s_i)
            e_clamped = min(n_mask, max(s_clamped + 1, e_i))
            mask[s_clamped:e_clamped] = 1.0

        if float(mask.sum()) < 5.0:
            continue
        m_std = float(mask.std())
        if m_std < 1e-6:
            continue
        mask_norm = (mask - float(mask.mean())) / m_std

        n_fft = 1 << int(np.ceil(np.log2(max(2, n_env + n_mask - 1))))
        corr = np.fft.irfft(
            np.fft.rfft(env, n_fft) * np.conj(np.fft.rfft(mask_norm, n_fft)),
            n_fft,
        )

        max_pos_lag = min(1200, n_env - 1)
        max_neg_lag = min(1200, n_mask - 1)

        lag_parcalari = []
        val_parcalari = []
        ov_parcalari = []

        if max_neg_lag >= 1:
            neg_lags = np.arange(-max_neg_lag, 0, dtype=np.int32)
            lag_parcalari.append(neg_lags)
            val_parcalari.append(corr[n_fft + neg_lags])
            ov_parcalari.append(np.minimum(n_env, n_mask + neg_lags).astype(np.float32))

        pos_lags = np.arange(0, max_pos_lag + 1, dtype=np.int32)
        lag_parcalari.append(pos_lags)
        val_parcalari.append(corr[pos_lags])
        ov_parcalari.append(np.minimum(n_env - pos_lags, n_mask).astype(np.float32))

        lags = np.concatenate(lag_parcalari)
        vals = np.concatenate(val_parcalari)
        overlaps = np.concatenate(ov_parcalari)

        min_ov = float(max(20, int(0.25 * min(n_env, n_mask))))
        gecerli = overlaps >= min_ov
        if not np.any(gecerli):
            continue

        norm_corr = vals[gecerli] / overlaps[gecerli]
        gecerli_lags = lags[gecerli]
        tepe_idx = int(np.argmax(norm_corr))
        skor = float(norm_corr[tepe_idx])
        ofset_sn = round(float(gecerli_lags[tepe_idx]) * 0.1, 2)

        if oran == 1.0:
            baz_skor = skor
            en_iyi_skor = skor
            en_iyi_ofset = ofset_sn
            en_iyi_oran = 1.0
        elif baz_skor is None or (skor > max(baz_skor * 1.08, baz_skor + 0.025) and skor > en_iyi_skor):
            en_iyi_skor = skor
            en_iyi_ofset = ofset_sn
            en_iyi_oran = oran

    if baz_skor is None and en_iyi_skor <= -1e8:
        return {"durum": "hata", "mesaj": "Ses ile altyazı eşleştirilemedi."}

    if abs(en_iyi_ofset) < 0.05 and abs(en_iyi_oran - 1.0) < 1e-4:
        if kaynak_vtt != vtt_yolu:
            shutil.copyfile(kaynak_vtt, vtt_yolu)
        return {"durum": "tamam", "ofset": 0.0, "oran": 1.0, "skor": round(en_iyi_skor, 4)}

    if not _vtt_zaman_donustur(kaynak_vtt, vtt_yolu, en_iyi_ofset, en_iyi_oran):
        return {"durum": "hata", "mesaj": "Altyazı zaman damgaları güncellenemedi."}

    return {
        "durum": "tamam",
        "ofset": round(en_iyi_ofset, 2),
        "oran": float(en_iyi_oran),
        "skor": round(en_iyi_skor, 4),
    }

def _sub_state_vtt_yenile(norm_yol, sub_id, vtt_path, synced, cache_bust=True):
    """_SUB_STATE ve aktif track listesi içindeki ilgili izin URL ve senkron durumunu günceller."""
    yeni_url = _vtt_url_olustur(vtt_path, cache_bust=cache_bust)
    with _SUB_EXTRACT_LOCK:
        kayit = _SUB_STATE.get(norm_yol)
        if kayit:
            for tr in kayit.get("tracks", []):
                if tr.get("id") == sub_id:
                    tr["vtt_path"] = vtt_path
                    if yeni_url:
                        tr["vtt_url"] = yeni_url
                    tr["synced"] = bool(synced)
                    tr["ready"] = True
    return yeni_url

def _sub_id_vtt_yolu_coz(norm_yol, sub_id):
    """Verilen video ve sub_id için geçici HLS altındaki düzenlenebilir .vtt dosya yolunu çözer."""
    with _SUB_EXTRACT_LOCK:
        kayit = _SUB_STATE.get(norm_yol)
        if kayit:
            for idx, tr in enumerate(kayit.get("tracks", [])):
                if tr.get("id") == sub_id:
                    vp = tr.get("vtt_path")
                    if sub_id.startswith("ext:") and (not vp or not str(vp).startswith(HLS_SUBS_TEMP_DIR) or not os.path.isfile(vp)):
                        yeni_vp, _ = _harici_altyazi_vtt_hazirla(norm_yol, sub_id[4:], idx)
                        if yeni_vp:
                            vp = yeni_vp
                    if vp and os.path.isfile(vp):
                        return vp, tr.get("label") or "Altyazı"

    if sub_id.startswith("ext:"):
        ext_path = sub_id[4:]
        if os.path.isfile(ext_path):
            vp, _ = _harici_altyazi_vtt_hazirla(norm_yol, ext_path, 0)
            if vp and os.path.isfile(vp):
                return vp, f"Harici ({os.path.basename(ext_path)})"

    res = altyazi_izi_yukle(norm_yol, sub_id, bekleme_sn=10.0)
    if res.get("durum") == "tamam":
        with _SUB_EXTRACT_LOCK:
            kayit = _SUB_STATE.get(norm_yol)
            if kayit:
                for tr in kayit.get("tracks", []):
                    if tr.get("id") == sub_id and tr.get("vtt_path") and os.path.isfile(tr["vtt_path"]):
                        return tr["vtt_path"], tr.get("label") or "Altyazı"
        if sub_id.startswith("emb:"):
            parts = sub_id.split(":")
            sub_ord = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
            stream_idx = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else None
            vp = _gomulu_altyazi_vtt_yolu(norm_yol, stream_idx, sub_ord)
            if os.path.isfile(vp):
                return vp, res.get("kaynak") or "Altyazı"

    return None, "Altyazı"

def altyazi_izini_sese_senkronla(tam_yol, sub_id):
    """Seçili altyazı izini videonun ses izine göre otomatik senkronlar ve kalıcı olarak kaydeder."""
    if not tam_yol or not sub_id or sub_id == "off":
        return {"durum": "hata", "mesaj": "Önce bir altyazı izi seçin."}

    norm_yol = os.path.normpath(tam_yol)
    vtt_path, etiket = _sub_id_vtt_yolu_coz(norm_yol, sub_id)
    if not vtt_path or not os.path.isfile(vtt_path):
        return {"durum": "hata", "mesaj": "Aktif altyazı dosyası henüz hazır değil."}

    sync_vtt, orig_vtt = _kalici_senkron_yollari(norm_yol, sub_id)
    sonuc = altyaziyi_sese_senkronla(norm_yol, vtt_path, orig_yedek_yolu=orig_vtt)
    if sonuc.get("durum") != "tamam":
        return sonuc

    try:
        tmp_sync = f"{sync_vtt}.{uuid.uuid4().hex[:6]}.tmp.vtt"
        shutil.copyfile(vtt_path, tmp_sync)
        os.replace(tmp_sync, sync_vtt)
    except Exception:
        pass

    vtt_url = _sub_state_vtt_yenile(norm_yol, sub_id, vtt_path, synced=True, cache_bust=True)
    okunan = _altyazi_oku(vtt_path, etiket)
    return {
        "durum": "tamam",
        "id": sub_id,
        "ofset": sonuc.get("ofset", 0.0),
        "oran": sonuc.get("oran", 1.0),
        "vtt_url": vtt_url,
        "metin": okunan.get("metin", "") if okunan.get("durum") == "tamam" else "",
        "kaynak": etiket,
    }

def altyazi_izini_sifirla(tam_yol, sub_id):
    """Senkronize edilmiş altyazı izini orijinal zamanlamasına geri döndürür."""
    if not tam_yol or not sub_id or sub_id == "off":
        return {"durum": "hata", "mesaj": "Aktif bir altyazı izi yok."}

    norm_yol = os.path.normpath(tam_yol)
    vtt_path, etiket = _sub_id_vtt_yolu_coz(norm_yol, sub_id)
    if not vtt_path or not os.path.isfile(vtt_path):
        return {"durum": "hata", "mesaj": "Aktif altyazı dosyası bulunamadı."}

    sync_vtt, orig_vtt = _kalici_senkron_yollari(norm_yol, sub_id)
    if os.path.isfile(orig_vtt) and os.path.getsize(orig_vtt) > 20:
        tmp_vtt = f"{vtt_path}.{uuid.uuid4().hex[:6]}.orig.vtt"
        shutil.copyfile(orig_vtt, tmp_vtt)
        os.replace(tmp_vtt, vtt_path)
    if os.path.isfile(sync_vtt):
        try:
            os.remove(sync_vtt)
        except Exception:
            pass

    vtt_url = _sub_state_vtt_yenile(norm_yol, sub_id, vtt_path, synced=False, cache_bust=True)
    okunan = _altyazi_oku(vtt_path, etiket)
    return {
        "durum": "tamam",
        "id": sub_id,
        "vtt_url": vtt_url,
        "metin": okunan.get("metin", "") if okunan.get("durum") == "tamam" else "",
        "kaynak": etiket,
    }

def _opensubtitles_altyazi_indir(tam_yol, imdb_id, season=None, episode=None, item_type=None):
    """
    Dosyada metin tabanlı gömülü altyazı bulunmadığında OpenSubtitles Stremio v3
    üzerinden video dosya adıyla (BluRay/WEB-DL/1080p/grup) en uyumlu İngilizce ve Türkçe
    altyazıları seçip indirir ve .vtt olarak HLS klasörüne kaydeder.
    """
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

    profil = _video_surum_profili(tam_yol)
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
                dosya_adi = f"os_{dil_kodu}_{idx}.vtt"
                vtt_path, vtt_url = _metin_vtt_dosyasina_yaz(tam_yol, dosya_adi, ham_metin)
                if not vtt_path or not vtt_url:
                    continue

                sub_id = f"os:{dil_kodu}:{idx}"
                sync_vtt, orig_vtt = _kalici_senkron_yollari(tam_yol, sub_id)
                kalici_var = _kalici_senkron_varsa_uygula(tam_yol, sub_id, vtt_path)
                otomatik_senkron = kalici_var
                if not kalici_var:
                    sync_sonuc = altyaziyi_sese_senkronla(tam_yol, vtt_path, orig_yedek_yolu=orig_vtt)
                    if sync_sonuc.get("durum") == "tamam":
                        otomatik_senkron = True
                        try:
                            tmp_sync = f"{sync_vtt}.{uuid.uuid4().hex[:6]}.tmp.vtt"
                            shutil.copyfile(vtt_path, tmp_sync)
                            os.replace(tmp_sync, sync_vtt)
                        except Exception:
                            pass
                vtt_url = _vtt_url_olustur(vtt_path, cache_bust=otomatik_senkron) or vtt_url

                etiket = "English (OpenSubtitles)" if dil_kodu == "eng" else "Turkish (OpenSubtitles)"
                is_cc = bool(aday.get("hearing_impaired")) or _cc_sdh_mi(str(aday.get("title") or ""))
                if is_cc and "cc" not in etiket.lower() and "sdh" not in etiket.lower():
                    etiket = f"{etiket} [SDH]"
                indirilenler.append({
                    "id": sub_id,
                    "source": "opensubtitles",
                    "language": dil_kodu,
                    "srclang": "en" if dil_kodu == "eng" else "tr",
                    "title": str(aday.get("title") or etiket),
                    "label": etiket,
                    "vtt_path": vtt_path,
                    "vtt_url": vtt_url,
                    "codec": "webvtt",
                    "is_cc": is_cc,
                    "is_signs": False,
                    "is_english": (dil_kodu == "eng"),
                    "synced": otomatik_senkron,
                    "ready": True,
                })
                break
            except Exception:
                continue

    return indirilenler

def _coklu_gomulu_altyazi_cikar(tam_yol, embedded_tracks, video_offset=0.0):
    """Tespit edilen tüm metin tabanlı gömülü altyazıları tek bir FFmpeg komutunda eşzamanlı .vtt'ye dönüştürür ve video ofsetiyle hizalar."""
    if not embedded_tracks:
        return []
    norm_yol = os.path.normpath(tam_yol)
    ffmpeg_bin = _binary_bul("ffmpeg")
    eksikler = []
    for tr in embedded_tracks:
        vtt_hedef = tr["vtt_path"]
        if not (os.path.isfile(vtt_hedef) and os.path.getsize(vtt_hedef) > 20):
            eksikler.append(tr)

    if eksikler:
        cmd = [ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error", "-i", norm_yol]
        gecici_yollar = []
        for tr in eksikler:
            vtt_hedef = tr["vtt_path"]
            tmp_vtt = f"{vtt_hedef}.{uuid.uuid4().hex[:6]}.tmp.vtt"
            cmd += ["-map", f"0:{tr['stream_index']}", "-c:s", "webvtt", tmp_vtt]
            gecici_yollar.append((tr, vtt_hedef, tmp_vtt))

        proc = None
        try:
            proc = subprocess.Popen(
                cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, **SUBPROCESS_FLAGS
            )
            with _SUB_EXTRACT_LOCK:
                _AKTIF_SUB_PROCLAR.add(proc)
            _, stderr_b = proc.communicate(timeout=60)
            if stderr_b:
                err_txt = stderr_b.decode("utf-8", errors="replace").strip()
                if err_txt:
                    print(f"[FFmpeg-SubBatch STDERR] {err_txt}", file=sys.stderr, flush=True)
        except Exception as e:
            if proc and proc.poll() is None:
                _ffmpeg_sureci_sonlandir(proc)
            print(f"[FFmpeg-SubBatch HATA] {e}", file=sys.stderr, flush=True)
        finally:
            if proc:
                with _SUB_EXTRACT_LOCK:
                    _AKTIF_SUB_PROCLAR.discard(proc)

        for tr, vtt_hedef, tmp_vtt in gecici_yollar:
            if os.path.isfile(tmp_vtt) and os.path.getsize(tmp_vtt) > 20:
                try:
                    _vtt_zaman_hizala(tmp_vtt, video_offset)
                    os.replace(tmp_vtt, vtt_hedef)
                except Exception:
                    pass
            elif os.path.isfile(tmp_vtt):
                try:
                    os.remove(tmp_vtt)
                except Exception:
                    pass

        for tr in eksikler:
            vtt_hedef = tr["vtt_path"]
            if not (os.path.isfile(vtt_hedef) and os.path.getsize(vtt_hedef) > 20):
                _tek_altyazi_ffmpeg_cikar(
                    ffmpeg_bin, norm_yol, f"0:{tr['stream_index']}", vtt_hedef,
                    timeout_sn=45, video_offset=video_offset
                )

    hazirlar = []
    for tr in embedded_tracks:
        vtt_hedef = tr["vtt_path"]
        if os.path.isfile(vtt_hedef) and os.path.getsize(vtt_hedef) > 20:
            synced = _kalici_senkron_varsa_uygula(norm_yol, tr["id"], vtt_hedef)
            item = dict(tr)
            item["synced"] = synced
            item["vtt_url"] = _vtt_url_olustur(vtt_hedef, cache_bust=synced)
            item["ready"] = True
            hazirlar.append(item)
    return hazirlar

def altyazilari_arka_planda_hazirla(tam_yol, imdb_id=None, season=None, episode=None, item_type=None):
    """
    Video oynatmaya başladıktan hemen sonra ayrı arka plan iş parçacığında:
    1) Harici ve metin tabanlı gömülü altyazıları video start_time ofsetiyle hizalayıp tek FFmpeg geçişinde .vtt'ye çevirir,
    2) Dosyada hiç metin tabanlı gömülü altyazı yoksa OpenSubtitles v3'ten dosya adıyla en uyumlu altyazıları indirir.
    """
    if not tam_yol:
        return {"durum": "yok", "tracks": [], "kaynak": "yok"}
    norm_yol = os.path.normpath(tam_yol)
    with _SUB_EXTRACT_LOCK:
        mevcut = _SUB_STATE.get(norm_yol)
        if mevcut and mevcut.get("durum") in ("calisiyor", "tamamlandi"):
            return {
                "durum": mevcut["durum"],
                "tracks": list(mevcut.get("tracks", [])),
                "kaynak": mevcut.get("kaynak", ""),
            }
        _SUB_STATE[norm_yol] = {"durum": "calisiyor", "tracks": [], "kaynak": "hazirlaniyor"}

    def _worker():
        ffprobe_bin = _binary_bul("ffprobe")
        tum_izler = []
        try:
            hariciler = _harici_dosya_izlerini_tara(norm_yol, vtt_olustur=True)
            if hariciler:
                tum_izler.extend(hariciler)
                with _SUB_EXTRACT_LOCK:
                    if norm_yol in _SUB_STATE:
                        _SUB_STATE[norm_yol]["tracks"] = list(tum_izler)

            cmd = [
                ffprobe_bin, "-v", "quiet", "-print_format", "json",
                "-show_streams", norm_yol
            ]
            gomulu_adaylar = []
            video_offset = 0.0
            try:
                res_probe = subprocess.run(cmd, timeout=10, capture_output=True, **SUBPROCESS_FLAGS)
                probe_data = json.loads(res_probe.stdout.decode("utf-8", errors="ignore") or "{}")
                video_offset = _video_baslangic_ofseti_getir(norm_yol, probe_data)
                s_idx = 0
                for stream in probe_data.get("streams", []):
                    if stream.get("codec_type") != "subtitle":
                        continue
                    c_name = (stream.get("codec_name") or "").lower()
                    stream_index = stream.get("index", 0)
                    if c_name in METIN_ALTYAZI_KODEKLERI:
                        tags_low = {str(k).lower(): v for k, v in (stream.get("tags") or {}).items()}
                        disposition = stream.get("disposition") or {}
                        lang = tags_low.get("language") or ""
                        title = tags_low.get("title") or ""
                        vtt_path = _gomulu_altyazi_vtt_yolu(norm_yol, stream_index, s_idx)
                        gomulu_adaylar.append({
                            "id": f"emb:{s_idx}:{stream_index}",
                            "source": "embedded",
                            "sub_index": s_idx,
                            "stream_index": stream_index,
                            "codec": c_name,
                            "language": lang.lower() if lang else "und",
                            "srclang": _srclang_kodu(lang),
                            "title": title,
                            "label": _altyazi_etiketi_olustur(lang, title, disposition, s_idx + 1),
                            "vtt_path": vtt_path,
                            "vtt_url": "",
                            "is_cc": _cc_sdh_mi(title, disposition),
                            "is_signs": _signs_songs_mu(title, disposition),
                            "is_english": _ingilizce_mi(lang, title),
                            "ready": False,
                        })
                    s_idx += 1
            except Exception:
                gomulu_adaylar = []

            gomulu_hazirlar = []
            if gomulu_adaylar:
                gomulu_hazirlar = _coklu_gomulu_altyazi_cikar(norm_yol, gomulu_adaylar, video_offset=video_offset)
                if gomulu_hazirlar:
                    tum_izler.extend(gomulu_hazirlar)
                    with _SUB_EXTRACT_LOCK:
                        if norm_yol in _SUB_STATE:
                            _SUB_STATE[norm_yol]["tracks"] = list(tum_izler)

            # Yalnızca dosyada hiç metin tabanlı gömülü altyazı izi yoksa OpenSubtitles v3 sorgula
            if not gomulu_adaylar:
                os_izler = _opensubtitles_altyazi_indir(norm_yol, imdb_id, season, episode, item_type)
                if os_izler:
                    tum_izler.extend(os_izler)
        finally:
            with _SUB_EXTRACT_LOCK:
                if norm_yol in _SUB_STATE:
                    _SUB_STATE[norm_yol]["tracks"] = list(tum_izler)
                    _SUB_STATE[norm_yol]["durum"] = "tamamlandi"
                    _SUB_STATE[norm_yol]["kaynak"] = "hazir" if tum_izler else "yok"

    threading.Thread(target=_worker, daemon=True).start()
    return altyazi_durumu_getir(norm_yol)

def altyazi_durumu_getir(tam_yol):
    """Arka plan altyazı çıkarma/indirme durumunu ve hazır .vtt iz listesini döndürür."""
    if not tam_yol:
        return {"durum": "yok", "tracks": [], "kaynak": "yok"}
    norm_yol = os.path.normpath(tam_yol)
    with _SUB_EXTRACT_LOCK:
        mevcut = _SUB_STATE.get(norm_yol)
        if not mevcut:
            return {"durum": "yok", "tracks": [], "kaynak": "yok"}
        return {
            "durum": mevcut.get("durum", "yok"),
            "tracks": [dict(t) for t in mevcut.get("tracks", [])],
            "kaynak": mevcut.get("kaynak", ""),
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

def _cc_sdh_mi(title, disposition=None):
    t_low = (title or "").lower()
    disp = disposition or {}
    if disp.get("hearing_impaired") == 1 or disp.get("captions") == 1:
        return True
    return bool(re.search(r'\b(cc|sdh|dubtitle|dubtitles|dub\s*sub|hearing[\s._\-]*impaired|closed[\s._\-]*captions?)\b', t_low))

def _signs_songs_mu(title, disposition=None):
    t_low = (title or "").lower()
    disp = disposition or {}
    if disp.get("forced") == 1:
        return True
    return bool(re.search(r'\b(signs?|songs?|forced|typeset|op/ed|karaoke)\b', t_low))

def _ingilizce_mi(lang, title=""):
    l_low = (lang or "").strip().lower()
    t_low = (title or "").strip().lower()
    if l_low in ("eng", "en", "en-us", "en-gb"):
        return True
    return bool(re.search(r'\b(english|eng|dub|dubbed)\b', t_low))

def _en_uygun_altyazi_sec(subtitle_tracks, secili_ses_track=None):
    """
    Mevcut ses izine göre en uygun altyazı izini seçer.
    - İngilizce ses seçiliyse: başlığında CC / SDH / Dubtitle olan İngilizce altyazıyı 1. sıraya koyar,
      ardından Full Dialogue İngilizce, en son Signs & Songs.
    - Diğer dillerde: Tam Diyalog İngilizce altyazı veya işaretlenmemiş ilk metin tabanlı altyazı.
    """
    if not subtitle_tracks:
        return None

    ses_ingilizce = False
    if secili_ses_track:
        ses_ingilizce = secili_ses_track.get("is_english", False)

    def _puanla(st):
        puan = 0
        is_cc = st.get("is_cc", False)
        is_signs = st.get("is_signs", False)
        is_eng = st.get("is_english", False)

        if ses_ingilizce:
            if is_eng and is_cc:
                puan += 900
            elif is_cc:
                puan += 800
            elif is_eng and not is_signs:
                puan += 600
            elif is_eng and is_signs:
                puan += 200
            else:
                puan += 300
        else:
            if is_eng and not is_signs and not is_cc:
                puan += 750
            elif is_eng and is_cc:
                puan += 700
            elif not is_signs:
                puan += 400
            else:
                puan += 150

        if st.get("source") == "external" and not is_signs:
            puan += 25
        return puan

    sirali = sorted(subtitle_tracks, key=_puanla, reverse=True)
    return sirali[0]

def altyazi_izi_yukle(tam_yol, sub_id=None, sub_tracks=None, bekleme_sn=30.0):
    """
    Verilen sub_id ('ext:dosya_yolu', 'emb:sub_index:stream_index' veya 'os:...') için
    WebVTT altyazı metnini yükler; gömülü izlerde geçici HLS klasörüne çıkarılmış
    .vtt dosyasını kullanır veya FFmpeg ile videodan çıkarır.
    """
    tam_yol = os.path.normpath(tam_yol)

    if not sub_id or sub_id == "off":
        return {"durum": "yok", "id": "off"}

    # Önce arka plan durumundaki hazır .vtt dosyasını kontrol et
    durum_kaydi = altyazi_durumu_getir(tam_yol)
    durum_eslesen = next((x for x in durum_kaydi.get("tracks", []) if x.get("id") == sub_id), None)
    if durum_eslesen:
        vp = durum_eslesen.get("vtt_path")
        if vp and os.path.isfile(vp) and os.path.getsize(vp) > 20:
            res = _altyazi_oku(vp, durum_eslesen.get("label", "Altyazı"))
            res["id"] = sub_id
            res["vtt_url"] = durum_eslesen.get("vtt_url", _vtt_url_olustur(vp))
            return res

    # Harici dosya: "ext:/yol/dosya.vtt"
    if sub_id.startswith("ext:"):
        ext_path = sub_id[4:]
        if os.path.isfile(ext_path):
            etiket = f"Harici ({os.path.basename(ext_path)})"
            if sub_tracks:
                eslesen = next((x for x in sub_tracks if x.get("id") == sub_id), None)
                if eslesen and eslesen.get("label"):
                    etiket = eslesen["label"]
            vp, _ = _harici_altyazi_vtt_hazirla(tam_yol, ext_path, 0)
            hedef_oku = vp if vp and os.path.isfile(vp) else ext_path
            if vp and os.path.isfile(vp):
                _kalici_senkron_varsa_uygula(tam_yol, sub_id, vp)
            res = _altyazi_oku(hedef_oku, etiket)
            res["id"] = sub_id
            if vp and os.path.isfile(vp):
                res["vtt_url"] = _vtt_url_olustur(vp)
            return res
        return {"durum": "yok", "id": sub_id}

    # Gömülü altyazı: "emb:<sub_ordinal>:<stream_index>"
    if sub_id.startswith("emb:"):
        parts = sub_id.split(":")
        sub_ord = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
        stream_idx = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else None

        vtt_hedef = _gomulu_altyazi_vtt_yolu(tam_yol, stream_idx, sub_ord)
        etiket = f"Gömülü Altyazı #{sub_ord + 1}"
        if sub_tracks:
            eslesen = next((x for x in sub_tracks if x.get("id") == sub_id), None)
            if eslesen:
                if eslesen.get("label"):
                    etiket = eslesen["label"]
                if eslesen.get("vtt_path"):
                    vtt_hedef = eslesen["vtt_path"]

        if not os.path.isfile(vtt_hedef) or os.path.getsize(vtt_hedef) <= 20:
            with _SUB_EXTRACT_LOCK:
                ev = _SUB_EXTRACT_EVENTS.get((tam_yol, stream_idx))
            if ev is not None and not ev.is_set():
                ev.wait(timeout=bekleme_sn)
                if not os.path.isfile(vtt_hedef) or os.path.getsize(vtt_hedef) <= 20:
                    if not ev.is_set() and bekleme_sn <= 10.0:
                        return {"durum": "hazirlaniyor", "id": sub_id, "kaynak": etiket}

        if not os.path.isfile(vtt_hedef) or os.path.getsize(vtt_hedef) <= 20:
            ffmpeg_bin = _binary_bul("ffmpeg")
            map_target = f"0:{stream_idx}" if stream_idx is not None else f"0:s:{sub_ord}"
            video_offset = _video_baslangic_ofseti_getir(tam_yol)
            _tek_altyazi_ffmpeg_cikar(
                ffmpeg_bin, tam_yol, map_target, vtt_hedef,
                timeout_sn=45, video_offset=video_offset
            )

        if os.path.isfile(vtt_hedef) and os.path.getsize(vtt_hedef) > 20:
            _kalici_senkron_varsa_uygula(tam_yol, sub_id, vtt_hedef)
            res = _altyazi_oku(vtt_hedef, etiket)
            res["id"] = sub_id
            res["vtt_url"] = _vtt_url_olustur(vtt_hedef)
            return res

    return {"durum": "yok", "id": sub_id}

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

def video_analiz_et(tam_yol, altyazi_cikart=True, imdb_id=None, season=None, episode=None):
    tam_yol = os.path.normpath(tam_yol)
    temel = os.path.splitext(tam_yol)[0]
    klasor = os.path.dirname(tam_yol)
    dosya_uzantisi = os.path.splitext(tam_yol)[1].lower()

    ffprobe_bin = _binary_bul("ffprobe")
    cue_points = {"intro_start": None, "intro_end": None, "credits_start": None}
    is_hevc = False
    needs_transcode = dosya_uzantisi in ('.mkv', '.avi', '.flv', '.wmv')
    toplam_sure = 0
    audio_tracks = []
    subtitle_tracks = []

    # 1. Harici altyazı dosyalarını (.srt / .vtt) tespit et
    eklenen_harici_yollar = set()
    if os.path.exists(klasor):
        temel_isim = os.path.basename(temel).lower()
        klasor_dosyalari = sorted(os.listdir(klasor))
        video_sayisi = sum(1 for f in klasor_dosyalari if f.lower().endswith(('.mp4', '.mkv', '.webm', '.avi', '.mov', '.m4v')))
        for f in klasor_dosyalari:
            f_low = f.lower()
            if not f_low.endswith(('.srt', '.vtt')) or f_low.endswith(('.extracted.vtt', '.dubtitle.vtt', '.dub_whisper.vtt')):
                continue
            tam_sub_yolu = os.path.normpath(os.path.join(klasor, f))
            sub_koku = os.path.splitext(f_low)[0]
            if sub_koku.startswith(temel_isim) or temel_isim.startswith(sub_koku) or video_sayisi == 1:
                if tam_sub_yolu in eklenen_harici_yollar:
                    continue
                eklenen_harici_yollar.add(tam_sub_yolu)
                is_cc = _cc_sdh_mi(f_low)
                is_eng = _ingilizce_mi("", f_low) or any(x in f_low for x in (".en.", ".eng."))
                is_tur = any(x in f_low for x in (".tr.", ".tur.", "turkce", "türkçe"))
                lang_code = "eng" if is_eng else ("tur" if is_tur else "und")

                dil_eki = "Türkçe" if is_tur else ("İngilizce" if is_eng else "Harici")
                cc_eki = " [CC/SDH]" if is_cc else ""
                etiket = f"{dil_eki} - {f}{cc_eki}"

                subtitle_tracks.append({
                    "id": f"ext:{tam_sub_yolu}",
                    "source": "external",
                    "path": tam_sub_yolu,
                    "language": lang_code,
                    "title": f,
                    "label": etiket,
                    "is_cc": is_cc,
                    "is_signs": False,
                    "is_english": is_eng,
                })

    # 2. FFprobe ile tüm gömülü video, ses ve altyazı izlerini tara
    try:
        cmd = [
            ffprobe_bin, "-v", "quiet", "-print_format", "json",
            "-show_streams", "-show_format", "-show_chapters", tam_yol
        ]
        res_probe = subprocess.run(cmd, timeout=10, capture_output=True, **SUBPROCESS_FLAGS)
        probe_data = json.loads(res_probe.stdout.decode('utf-8', errors='ignore') or "{}")
        if not probe_data.get("streams"):
            cmd_streams = [
                ffprobe_bin, "-v", "quiet", "-print_format", "json",
                "-show_streams", tam_yol
            ]
            res_streams = subprocess.run(cmd_streams, timeout=8, capture_output=True, **SUBPROCESS_FLAGS)
            streams_data = json.loads(res_streams.stdout.decode('utf-8', errors='ignore') or "{}")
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

            if stype == "video":
                c_name = stream.get("codec_name", "").lower()
                pix_fmt = stream.get("pix_fmt", "").lower()
                if c_name in ("hevc", "h265", "av1", "mpeg4", "msmpeg4v3", "vp9") or "10le" in pix_fmt:
                    is_hevc = True
                if c_name not in ("h264", "avc1"):
                    needs_transcode = True

            elif stype == "audio":
                c_name = stream.get("codec_name", "").lower()
                if c_name in ("ac3", "eac3", "dts", "truehd", "mlp", "flac", "vorbis", "opus"):
                    needs_transcode = True
                etiket = _dil_etiketi_olustur(lang, title, "Ses Kanalı", a_idx + 1)
                is_eng = _ingilizce_mi(lang, title)
                audio_tracks.append({
                    "index": a_idx,
                    "stream_index": stream_index,
                    "language": lang.lower() if lang else "und",
                    "title": title,
                    "label": etiket,
                    "is_english": is_eng,
                    "is_default": disposition.get("default") == 1
                })
                a_idx += 1

            elif stype == "subtitle":
                c_name = stream.get("codec_name", "").lower()
                # PGS / DVD gibi resim tabanlı izleri hata vermeden atla, tüm metin tabanlı altyazıları al
                if c_name in METIN_ALTYAZI_KODEKLERI:
                    is_cc = _cc_sdh_mi(title, disposition)
                    is_signs = _signs_songs_mu(title, disposition)
                    is_eng = _ingilizce_mi(lang, title)
                    etiket = _altyazi_etiketi_olustur(lang, title, disposition, s_idx + 1)
                    vtt_path = _gomulu_altyazi_vtt_yolu(tam_yol, stream_index, s_idx)

                    subtitle_tracks.append({
                        "id": f"emb:{s_idx}:{stream_index}",
                        "source": "embedded",
                        "sub_index": s_idx,
                        "stream_index": stream_index,
                        "codec": c_name,
                        "language": lang.lower() if lang else "und",
                        "title": title,
                        "label": etiket,
                        "vtt_path": vtt_path,
                        "is_cc": is_cc,
                        "is_signs": is_signs,
                        "is_english": is_eng,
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
        isim_low = os.path.basename(tam_yol).lower()
        if "x265" in isim_low or "hevc" in isim_low or dosya_uzantisi in ('.mkv', '.avi'):
            is_hevc = True
            needs_transcode = True

    if (cue_points["intro_start"] is None or cue_points["intro_end"] is None) and imdb_id and season is not None and episode is not None:
        harici_cues = _harici_intro_getir(imdb_id, season, episode)
        if harici_cues:
            if harici_cues.get("intro_start") is not None and harici_cues.get("intro_end") is not None:
                cue_points["intro_start"] = harici_cues["intro_start"]
                cue_points["intro_end"] = harici_cues["intro_end"]
            if cue_points["credits_start"] is None and harici_cues.get("credits_start") is not None:
                cue_points["credits_start"] = harici_cues["credits_start"]

    varsayilan_ses = audio_tracks[0] if audio_tracks else None

    if altyazi_cikart:
        gomulu_izler = [t for t in subtitle_tracks if t.get("source") == "embedded"]
        if gomulu_izler:
            _arka_planda_altyazilari_cikar(tam_yol, gomulu_izler)

    secilen_sub_track = _en_uygun_altyazi_sec(subtitle_tracks, varsayilan_ses)

    sub_sonuc = {"durum": "yok", "id": "off"}
    if secilen_sub_track and altyazi_cikart:
        sub_sonuc = altyazi_izi_yukle(tam_yol, secilen_sub_track["id"], subtitle_tracks, bekleme_sn=6.0)
    elif secilen_sub_track:
        sub_sonuc = {"durum": "hazirlaniyor", "id": secilen_sub_track["id"], "metin": "", "kaynak": secilen_sub_track.get("label", "")}

    # İngilizce ses izi için halihazırda CC/SDH/Dubtitle altyazısı olup olmadığını bildir
    has_english_cc_or_dub_sub = any(
        st.get("is_cc") and st.get("is_english")
        for st in subtitle_tracks
    )
    is_anime_content = _dosya_veya_analizden_anime_mi(
        tam_yol,
        {"audio_tracks": audio_tracks, "subtitle_tracks": subtitle_tracks}
    )

    return {
        "altyazi": sub_sonuc,
        "selected_subtitle_id": sub_sonuc.get("id", "off") if sub_sonuc.get("durum") in ("tamam", "hazirlaniyor") else "off",
        "subtitle_tracks": subtitle_tracks,
        "has_english_cc": has_english_cc_or_dub_sub,
        "is_anime": is_anime_content,
        "cues": cue_points,
        "is_hevc": is_hevc or needs_transcode,
        "needs_transcode": needs_transcode or is_hevc,
        "duration": toplam_sure,
        "audio_tracks": audio_tracks
    }

def _turkce_kodlama_sec(raw_bytes):
    """UTF-8 (BOM'lu/BOM'suz) veya Türkçe Windows-1254/ISO-8859-9 karakter kodlamasını doğru tespit eder ve UTF-8 WebVTT metnine çevirir."""
    for utf_enc in ('utf-8-sig', 'utf-16'):
        try:
            if utf_enc == 'utf-16' and not (raw_bytes.startswith(b'\xff\xfe') or raw_bytes.startswith(b'\xfe\xff')):
                continue
            return raw_bytes.decode(utf_enc)
        except UnicodeDecodeError:
            pass

    try:
        return raw_bytes.decode('utf-8')
    except UnicodeDecodeError:
        pass

    # Türkçe cp1254 / iso-8859-9 öncelikli çözümleme
    for kodlama in ('cp1254', 'iso-8859-9', 'windows-1252', 'latin-1'):
        try:
            return raw_bytes.decode(kodlama)
        except UnicodeDecodeError:
            continue
    return raw_bytes.decode('utf-8', errors='replace')

def _altyazi_oku(dosya_yolu, kaynak_adi):
    try:
        with open(dosya_yolu, 'rb') as f:
            raw_bytes = f.read()

        if not raw_bytes.strip():
            return {"durum": "yok"}

        ham_metin = _turkce_kodlama_sec(raw_bytes)
        vtt_metin = _srt_to_webvtt(ham_metin)
        return {"durum": "tamam", "metin": vtt_metin, "kaynak": kaynak_adi}
    except Exception as e:
        return {"durum": "hata", "mesaj": str(e)}

def _dosya_veya_analizden_anime_mi(tam_yol, analiz=None):
    """
    Video dosyasının bir anime veya animasyon olup olmadığını ses dillerinden (Japonca ses),
    gömülü altyazı formatından (ASS/Signs) veya katalog meta verisinden tespit eder.
    """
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