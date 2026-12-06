import os
import sys
import math
import shutil
import sqlite3
import json
from pathlib import Path

if sys.platform == "win32":
    _base_appdata = Path(os.environ.get('APPDATA', Path.home()))
    APPDATA_KLASOR = str(_base_appdata / "Noctis")
    DB_YOLU = str(Path(APPDATA_KLASOR) / "noctis.db")
elif sys.platform == "darwin":
    DB_YOLU = os.path.expanduser("~/Library/Application Support/Noctis/noctis.db")
    APPDATA_KLASOR = os.path.dirname(DB_YOLU)
else:
    _base_appdata = Path(os.environ.get('XDG_DATA_HOME', Path.home() / ".local" / "share"))
    APPDATA_KLASOR = str(_base_appdata / "Noctis")
    DB_YOLU = str(Path(APPDATA_KLASOR) / "noctis.db")

os.makedirs(APPDATA_KLASOR, exist_ok=True)
YEREL_DB_YOLU = str(Path(__file__).resolve().parent / "noctis.db")

def _db_baglan():
    """WAL modu ve synchronous=NORMAL etkinleştirilmiş SQLite bağlantısı döndürür."""
    conn = sqlite3.connect(DB_YOLU, timeout=10.0)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    return conn

def _eski_veritabanini_tasi():
    """İlk açılışta eski Temuflix/MedyaMerkezi veya proje dizinindeki dolu veritabanını noctis.db konumuna kopyalar."""
    hedef = Path(DB_YOLU)
    try:
        if hedef.exists() and hedef.stat().st_size > 0:
            return
    except Exception:
        pass

    adaylar = [
        Path(os.path.expanduser("~/Library/Application Support/Temuflix/temu_netflix.db")),
        Path(__file__).resolve().parent / "noctis.db",
        Path.cwd() / "noctis.db",
        Path(__file__).resolve().parent / "temu_netflix.db",
        Path.cwd() / "temu_netflix.db",
    ]
    if getattr(sys, "frozen", False):
        exe_parent = Path(sys.executable).resolve().parent
        adaylar.append(exe_parent / "noctis.db")
        adaylar.append(exe_parent / "temu_netflix.db")
    adaylar.extend([
        Path(os.path.expanduser("~/Library/Application Support/MedyaMerkezi/izleme_gecmisi.db")),
        Path(__file__).resolve().parent / "izleme_gecmisi.db",
    ])

    hedef_resolved = str(hedef.resolve()) if hedef.exists() else str(hedef)
    for aday in adaylar:
        try:
            if not aday.is_file():
                continue
            if str(aday.resolve()) == hedef_resolved:
                continue
            if aday.stat().st_size <= 0:
                continue
            os.makedirs(APPDATA_KLASOR, exist_ok=True)
            shutil.copy2(str(aday), str(hedef))
            return
        except Exception:
            continue

def veritabani_hazirla():
    with _db_baglan() as conn:
        c = conn.cursor()
        c.execute("PRAGMA table_info(izleme)")
        mevcut = [row[1] for row in c.fetchall()]
        
        if not mevcut:
            c.execute("""
                CREATE TABLE izleme (
                    dosya_yolu TEXT PRIMARY KEY,
                    kaldigi_saniye REAL DEFAULT 0,
                    toplam_saniye REAL DEFAULT 1,
                    altyazi_gecikmesi REAL DEFAULT 0,
                    guncelleme_tarihi TEXT DEFAULT ''
                )
            """)
        else:
            if "toplam_saniye" not in mevcut:
                c.execute("ALTER TABLE izleme ADD COLUMN toplam_saniye REAL DEFAULT 1")
            if "altyazi_gecikmesi" not in mevcut:
                c.execute("ALTER TABLE izleme ADD COLUMN altyazi_gecikmesi REAL DEFAULT 0")
            if "guncelleme_tarihi" not in mevcut:
                c.execute("ALTER TABLE izleme ADD COLUMN guncelleme_tarihi TEXT DEFAULT ''")

        c.execute("CREATE TABLE IF NOT EXISTS ayarlar (anahtar TEXT PRIMARY KEY, deger TEXT)")
        
        c.execute("""
            CREATE TABLE IF NOT EXISTS izleme_listesi (
                id TEXT PRIMARY KEY,
                type TEXT,
                baslik TEXT,
                afis TEXT,
                arkaplan TEXT,
                ozet TEXT,
                puan TEXT,
                yil TEXT,
                sure TEXT,
                turler TEXT,
                ekleme_tarihi TEXT
            )
        """)

        c.execute("""
            CREATE TABLE IF NOT EXISTS meta_onbellek (
                anahtar TEXT PRIMARY KEY,
                veri TEXT,
                guncelleme_tarihi TEXT
            )
        """)

        c.execute("""
            CREATE TABLE IF NOT EXISTS yapim_ayarlari (
                yapim_key TEXT PRIMARY KEY,
                altyazi_tercihi TEXT DEFAULT NULL,
                ses_tercihi TEXT DEFAULT NULL,
                oynatma_hizi REAL DEFAULT NULL,
                keskinlestirme TEXT DEFAULT NULL,
                guncelleme_tarihi TEXT DEFAULT ''
            )
        """)

        varsayilanlar = {
            "sub_size": "26",
            "sub_color": "#ffffff",
            "sub_bg_opacity": "0.0",
            "sub_shadow": "1",
            "player_volume": "0.8",
            "torrent_client_path": ""
        }
        for k, v in varsayilanlar.items():
            c.execute("INSERT OR IGNORE INTO ayarlar (anahtar, deger) VALUES (?, ?)", (k, v))
        conn.commit()

def ayar_kaydet(anahtar, deger):
    try:
        with sqlite3.connect(DB_YOLU) as conn:
            c = conn.cursor()
            c.execute("INSERT INTO ayarlar (anahtar, deger) VALUES (?, ?) ON CONFLICT(anahtar) DO UPDATE SET deger=excluded.deger", (anahtar, str(deger)))
            conn.commit()
        return True
    except Exception:
        return False

def ayarlari_getir():
    try:
        with sqlite3.connect(DB_YOLU) as conn:
            c = conn.cursor()
            c.execute("SELECT anahtar, deger FROM ayarlar")
            ayarlar = dict(c.fetchall())

        # Eğer ana veritabanında son_klasor yoksa veya geçersizse, eski/yerel DB'leri kontrol et
        son_klasor = ayarlar.get("son_klasor", "")
        if not son_klasor or not Path(son_klasor).exists():
            yedek_dbler = [
                Path(os.path.expanduser("~/Library/Application Support/Temuflix/temu_netflix.db")),
                Path(os.path.expanduser("~/Library/Application Support/MedyaMerkezi/izleme_gecmisi.db")),
                Path.home() / "MedyaMerkezi" / "izleme_gecmisi.db",
                Path(__file__).resolve().parent / "izleme_gecmisi.db",
                Path(YEREL_DB_YOLU),
            ]
            for y_db in yedek_dbler:
                if y_db.exists() and str(y_db.resolve()) != str(Path(DB_YOLU).resolve()):
                    try:
                        with sqlite3.connect(str(y_db)) as y_conn:
                            yc = y_conn.cursor()
                            yc.execute("SELECT deger FROM ayarlar WHERE anahtar='son_klasor'")
                            r = yc.fetchone()
                            if r and r[0] and Path(r[0]).exists():
                                ayarlar["son_klasor"] = r[0]
                                ayar_kaydet("son_klasor", r[0])
                                break
                    except Exception:
                        pass
        return ayarlar
    except Exception:
        return {}

def meta_onbellek_getir(anahtar):
    try:
        with sqlite3.connect(DB_YOLU) as conn:
            c = conn.cursor()
            c.execute("SELECT veri FROM meta_onbellek WHERE anahtar=?", (anahtar,))
            row = c.fetchone()
            if row and row[0]:
                return json.loads(row[0])
    except Exception:
        pass
    return None

def meta_onbellek_kaydet(anahtar, veri_dict):
    try:
        with sqlite3.connect(DB_YOLU) as conn:
            c = conn.cursor()
            c.execute("""
                INSERT INTO meta_onbellek (anahtar, veri, guncelleme_tarihi)
                VALUES (?, ?, strftime('%Y-%m-%d %H:%M:%f', 'now'))
                ON CONFLICT(anahtar) DO UPDATE SET
                    veri=excluded.veri,
                    guncelleme_tarihi=excluded.guncelleme_tarihi
            """, (anahtar, json.dumps(veri_dict, ensure_ascii=False)))
            conn.commit()
        return True
    except Exception:
        return False

def liste_ekle_cikar(item):
    try:
        item_id = str(item.get("id") or item.get("baslik"))
        with sqlite3.connect(DB_YOLU) as conn:
            c = conn.cursor()
            c.execute("SELECT id FROM izleme_listesi WHERE id=?", (item_id,))
            var_mi = c.fetchone()
            
            if var_mi:
                c.execute("DELETE FROM izleme_listesi WHERE id=?", (item_id,))
                conn.commit()
                return {"durum": "cikarildi", "id": item_id}
            else:
                c.execute("""
                    INSERT INTO izleme_listesi (id, type, baslik, afis, arkaplan, ozet, puan, yil, sure, turler, ekleme_tarihi)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, strftime('%Y-%m-%d %H:%M:%f', 'now'))
                """, (
                    item_id,
                    item.get("type", "movie"),
                    item.get("baslik", "Bilinmeyen"),
                    item.get("afis", ""),
                    item.get("arkaplan", item.get("afis", "")),
                    item.get("ozet", ""),
                    str(item.get("puan", "—")),
                    str(item.get("yil", "—")),
                    str(item.get("sure", "—")),
                    json.dumps(item.get("turler", []), ensure_ascii=False)
                ))
                conn.commit()
                return {"durum": "eklendi", "id": item_id}
    except Exception as e:
        return {"durum": "hata", "mesaj": str(e)}

def izleme_listesini_getir():
    try:
        with sqlite3.connect(DB_YOLU) as conn:
            c = conn.cursor()
            c.execute("SELECT id, type, baslik, afis, arkaplan, ozet, puan, yil, sure, turler FROM izleme_listesi ORDER BY ekleme_tarihi DESC")
            rows = c.fetchall()
            sonuc = []
            for r in rows:
                try:
                    turler = json.loads(r[9]) if r[9] else ["Film"]
                except Exception:
                    turler = ["Film"]
                sonuc.append({
                    "id": r[0],
                    "type": r[1],
                    "baslik": r[2],
                    "afis": r[3],
                    "arkaplan": r[4],
                    "ozet": r[5],
                    "puan": r[6],
                    "yil": r[7],
                    "sure": r[8],
                    "turler": turler,
                    "yerel": False,
                    "listede": True
                })
            return sonuc
    except Exception:
        return []

def ilerleme_kaydet(dosya_yolu, kaldigi_saniye, toplam_saniye):
    if not dosya_yolu:
        return False
    try:
        sn = float(kaldigi_saniye)
        top = float(toplam_saniye)
    except Exception:
        return False
    # 0 veya NaN/Inf değerleriyle mevcut kayıtlı ilerlemeyi asla ezme
    if math.isnan(sn) or math.isinf(sn) or sn <= 0.0:
        return False
    if math.isnan(top) or math.isinf(top) or top <= 0.0:
        top = 1.0

    try:
        tam_yol = os.path.normpath(dosya_yolu)
        with _db_baglan() as conn:
            c = conn.cursor()
            c.execute("""
                INSERT INTO izleme (dosya_yolu, kaldigi_saniye, toplam_saniye, guncelleme_tarihi)
                VALUES (?, ?, ?, strftime('%Y-%m-%d %H:%M:%f', 'now'))
                ON CONFLICT(dosya_yolu) DO UPDATE SET
                    kaldigi_saniye=excluded.kaldigi_saniye,
                    toplam_saniye=CASE WHEN excluded.toplam_saniye > 5 THEN excluded.toplam_saniye ELSE izleme.toplam_saniye END,
                    guncelleme_tarihi=strftime('%Y-%m-%d %H:%M:%f', 'now')
            """, (tam_yol, sn, top))
            conn.commit()
        return True
    except Exception:
        return False

def son_saniyeyi_getir(dosya_yolu):
    try:
        tam_yol = os.path.normpath(dosya_yolu)
        with _db_baglan() as conn:
            c = conn.cursor()
            c.execute("SELECT kaldigi_saniye FROM izleme WHERE dosya_yolu=?", (tam_yol,))
            row = c.fetchone()
            return float(row[0]) if row else 0.0
    except Exception:
        return 0.0

def altyazi_gecikmesi_getir(dosya_yolu):
    """Belirli bir video dosyası için kayıtlı altyazı gecikme değerini (saniye) döndürür."""
    if not dosya_yolu:
        return 0.0
    try:
        tam_yol = os.path.normpath(dosya_yolu)
        with _db_baglan() as conn:
            c = conn.cursor()
            c.execute("SELECT altyazi_gecikmesi FROM izleme WHERE dosya_yolu=?", (tam_yol,))
            row = c.fetchone()
            if row and row[0] is not None:
                val = float(row[0])
                if not math.isnan(val) and not math.isinf(val):
                    return val
        return 0.0
    except Exception:
        return 0.0

def altyazi_gecikmesi_kaydet(dosya_yolu, gecikme_sn):
    """Belirli bir video dosyası için altyazı gecikmesini (kaldigi_saniye bilgisini bozmadan) saklar."""
    if not dosya_yolu:
        return False
    try:
        val = float(gecikme_sn)
        if math.isnan(val) or math.isinf(val):
            return False
        tam_yol = os.path.normpath(dosya_yolu)
        with _db_baglan() as conn:
            c = conn.cursor()
            c.execute("""
                INSERT INTO izleme (dosya_yolu, kaldigi_saniye, toplam_saniye, altyazi_gecikmesi, guncelleme_tarihi)
                VALUES (?, 0, 1, ?, strftime('%Y-%m-%d %H:%M:%f', 'now'))
                ON CONFLICT(dosya_yolu) DO UPDATE SET
                    altyazi_gecikmesi=excluded.altyazi_gecikmesi
            """, (tam_yol, val))
            conn.commit()
        return True
    except Exception:
        return False

def izleme_kaydi_sil(dosya_yollari):
    """Silinen bir veya birden fazla video dosyasının izleme geçmişi kaydını veritabanından anında siler."""
    if not dosya_yollari:
        return False
    if isinstance(dosya_yollari, (str, Path)):
        dosya_yollari = [str(dosya_yollari)]
    try:
        with _db_baglan() as conn:
            c = conn.cursor()
            for yol in dosya_yollari:
                if not yol:
                    continue
                norm_yol = os.path.normpath(str(yol))
                res_yol = str(Path(yol).resolve())
                c.execute("DELETE FROM izleme WHERE dosya_yolu=? OR dosya_yolu=?", (norm_yol, res_yol))
            conn.commit()
        return True
    except Exception:
        return False

def yapim_ayari_getir(yapim_key):
    """Belirli bir dizi/film (yapim_key) için kayıtlı oynatıcı tercihlerini döndürür."""
    key = str(yapim_key or "").strip().lower()
    if not key:
        return {}
    try:
        with sqlite3.connect(DB_YOLU) as conn:
            c = conn.cursor()
            c.execute(
                "SELECT altyazi_tercihi, ses_tercihi, oynatma_hizi, keskinlestirme FROM yapim_ayarlari WHERE yapim_key=?",
                (key,)
            )
            row = c.fetchone()
        if not row:
            return {}
        sonuc = {}
        if row[0] is not None:
            sonuc["altyazi_tercihi"] = row[0]
        if row[1] is not None:
            sonuc["ses_tercihi"] = row[1]
        if row[2] is not None:
            sonuc["oynatma_hizi"] = float(row[2])
        if row[3] is not None:
            sonuc["keskinlestirme"] = row[3]
        return sonuc
    except Exception:
        return {}

def yapim_ayari_kaydet(yapim_key, ayarlar):
    """Belirli bir dizi/film (yapim_key) için oynatıcı ayarlarını veritabanına kalıcı olarak kaydeder."""
    key = str(yapim_key or "").strip().lower()
    if not key or not isinstance(ayarlar, dict):
        return False
    altyazi_tercihi = ayarlar.get("altyazi_tercihi")
    if altyazi_tercihi is not None:
        altyazi_tercihi = str(altyazi_tercihi)
    ses_tercihi = ayarlar.get("ses_tercihi")
    if ses_tercihi is not None:
        ses_tercihi = str(ses_tercihi)
    oynatma_hizi = ayarlar.get("oynatma_hizi")
    if oynatma_hizi is not None:
        try:
            hiz_val = float(oynatma_hizi)
            oynatma_hizi = hiz_val if (0.25 <= hiz_val <= 4.0) else None
        except Exception:
            oynatma_hizi = None
    keskinlestirme = ayarlar.get("keskinlestirme")
    if keskinlestirme is not None:
        keskinlestirme = str(keskinlestirme)

    try:
        with sqlite3.connect(DB_YOLU) as conn:
            c = conn.cursor()
            c.execute("""
                INSERT INTO yapim_ayarlari (yapim_key, altyazi_tercihi, ses_tercihi, oynatma_hizi, keskinlestirme, guncelleme_tarihi)
                VALUES (?, ?, ?, ?, ?, strftime('%Y-%m-%d %H:%M:%f', 'now'))
                ON CONFLICT(yapim_key) DO UPDATE SET
                    altyazi_tercihi=COALESCE(excluded.altyazi_tercihi, yapim_ayarlari.altyazi_tercihi),
                    ses_tercihi=COALESCE(excluded.ses_tercihi, yapim_ayarlari.ses_tercihi),
                    oynatma_hizi=COALESCE(excluded.oynatma_hizi, yapim_ayarlari.oynatma_hizi),
                    keskinlestirme=COALESCE(excluded.keskinlestirme, yapim_ayarlari.keskinlestirme),
                    guncelleme_tarihi=strftime('%Y-%m-%d %H:%M:%f', 'now')
            """, (key, altyazi_tercihi, ses_tercihi, oynatma_hizi, keskinlestirme))
            conn.commit()
        return True
    except Exception:
        return False

_eski_veritabanini_tasi()
veritabani_hazirla()