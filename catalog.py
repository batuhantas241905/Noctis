import os
import re
import sqlite3
import urllib.parse
import difflib
import requests
from concurrent.futures import ThreadPoolExecutor
from database import DB_YOLU

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept": "application/json"
}

GENRE_MAP = {
    "aksiyon": "Action",
    "macera": "Adventure",
    "komedi": "Comedy",
    "bilimkurgu": "Sci-Fi",
    "dram": "Drama",
    "gerilim": "Thriller",
    "korku": "Horror",
    "suc": "Crime",
    "fantastik": "Fantasy",
    "romantik": "Romance",
    "gizem": "Mystery",
    "animasyon": "Animation",
    "anime": "Animation"
}

TRACKERS = [
    "udp://tracker.opentrackr.org:1337/announce",
    "udp://open.tracker.cl:1337/announce",
    "udp://9.rarbg.to:2920/announce",
    "udp://tracker.openbittorrent.com:80/announce",
    "udp://tracker.torrent.eu.org:451/announce",
    "udp://tracker.moeking.me:6969/announce",
    "udp://explodie.org:6969/announce",
    "udp://p4p.arenabg.com:1337/announce"
]

JUNK_REGEX = re.compile(r'\b(cam|hdcam|hdts|hd-ts|telesync|workprint|bdmv|remux|complete bluray|dvd5|dvd9|iso)\b', re.IGNORECASE)
MULTI_SEASON_REGEX = re.compile(r'\b(s\d{1,2}\s*[-~]\s*s?\d{1,2}|seasons?\s*\d+\s*[-~]\s*\d+|complete\s+series|all\s+seasons)\b', re.IGNORECASE)

def parse_size_from_raw(title_raw):
    if not title_raw:
        return 0.0, "—"
    disk_line = re.search(r'💾([^\n]+)', title_raw)
    search_area = disk_line.group(1) if disk_line else title_raw
    matches = re.findall(r'([\d\.,]+)\s*(tb|tib|gb|gib|mb|mib)', search_area, re.IGNORECASE)
    if not matches:
        return 0.0, "—"

    gb_values = []
    for val_str, unit in matches:
        try:
            val = float(val_str.replace(',', '.'))
        except Exception:
            continue
        u = unit.lower()
        if u.startswith('t'):
            gb_values.append(val * 1024.0)
        elif u.startswith('m'):
            gb_values.append(val / 1024.0)
        else:
            gb_values.append(val)

    if not gb_values:
        return 0.0, "—"

    max_gb = max(gb_values)
    size_str = f"{round(max_gb, 2)} GB" if max_gb >= 1.0 else f"{round(max_gb * 1024)} MB"
    return max_gb, size_str

def dosya_bilgisi_cikar(dosya_adi):
    isim_temiz = os.path.splitext(dosya_adi)[0]
    
    ep_pattern = re.search(r'[sS](\d+)[eE](\d+)', isim_temiz)
    if not ep_pattern:
        ep_pattern = re.search(r'(\d+)x(\d+)', isim_temiz)
    
    sezon_no = 1
    bolum_no = 1
    bolum_etiketi = ""
    bolum_basligi = ""
    is_series = False
    
    if ep_pattern:
        is_series = True
        sezon_no = int(ep_pattern.group(1))
        bolum_no = int(ep_pattern.group(2))
        bolum_etiketi = f"Bölüm {bolum_no}"
        ham_baslik = isim_temiz[:ep_pattern.start()]
        bolum_basligi = isim_temiz[ep_pattern.end():]
    else:
        tek_ep = re.search(r'[eE](\d+)|b[oö]l[uü]m\s*(\d+)', isim_temiz, flags=re.IGNORECASE)
        if tek_ep:
            is_series = True
            b_val = tek_ep.group(1) or tek_ep.group(2)
            bolum_no = int(b_val)
            bolum_etiketi = f"Bölüm {bolum_no}"
            ham_baslik = isim_temiz[:tek_ep.start()]
            bolum_basligi = isim_temiz[tek_ep.end():]
        else:
            ham_baslik = isim_temiz
            bolum_etiketi = "Film"
            bolum_basligi = ""

    yil_match = re.search(r'\b(19\d\d|20\d\d)\b', ham_baslik)
    yil = yil_match.group(1) if yil_match else ""
    if yil_match:
        ham_baslik = ham_baslik[:yil_match.start()]

    cop_pattern = r'\[.*?\]|\(.*?\)|1080p|720p|480p|2160p|4k|BluRay|WEBRip|WEB-DL|x264|x265|HEVC|10bit|6CH|AAC|DDP|HDR|PROPER|REPACK|PSA|RARBG|YTS|GalaxyRG|EXTENDED|REMASTERED|UNRATED'
    
    dizi_adi = re.sub(cop_pattern, '', ham_baslik, flags=re.IGNORECASE)
    dizi_adi = dizi_adi.replace('.', ' ').replace('_', ' ').replace('-', ' ').strip().title()
    if not dizi_adi: dizi_adi = "Bilinmeyen Yapım"

    bolum_basligi = re.sub(cop_pattern, '', bolum_basligi, flags=re.IGNORECASE)
    bolum_basligi = bolum_basligi.replace('.', ' ').replace('_', ' ').replace('-', ' ').strip().title()
    if not bolum_basligi:
        bolum_basligi = f"{bolum_etiketi}"

    return dizi_adi, bolum_etiketi, bolum_basligi, sezon_no, bolum_no, is_series, yil

def torrentio_en_iyi_magnet_getir(imdb_id, season=None, episode=None, is_season_pack=False):
    try:
        clean_id = str(imdb_id or "").strip()
        if not clean_id.startswith("tt"):
            arama = stremio_evrensel_arama(clean_id)
            if arama and arama[0]["id"].startswith("tt"):
                clean_id = arama[0]["id"]
            else:
                return {"durum": "hata", "mesaj": "İçerik için geçerli IMDb kimliği çözülemedi."}

        ep_no = episode if episode is not None else 1
        s_no = season if season is not None else 1

        url = f"https://torrentio.strem.fun/stream/series/{clean_id}:{s_no}:{ep_no}.json" if season is not None else f"https://torrentio.strem.fun/stream/movie/{clean_id}.json"
        
        res = requests.get(url, headers=HEADERS, timeout=6.5)
        if res.status_code != 200:
            return {"durum": "hata", "mesaj": "Torrent sunucusuna ulaşılamadı."}
        
        streams = res.json().get("streams", [])
        if not streams:
            return {"durum": "bulunamadi", "mesaj": "Bu içerik için aktif torrent kaynağı bulunamadı."}
        
        parsed_streams = []
        for s in streams:
            info_hash = s.get("infoHash")
            if not info_hash:
                continue
            
            name_header = s.get("name", "")
            title_raw = s.get("title", "")
            lines = title_raw.split("\n")
            rel_name = lines[0] if lines else "Torrent Stream"
            
            seed_match = re.search(r'👤\s*(\d+)', title_raw)
            seed_count = int(seed_match.group(1)) if seed_match else 0
            
            size_gb, size_str = parse_size_from_raw(title_raw)
            
            raw_full = (name_header + " " + title_raw + " " + rel_name).lower()
            if JUNK_REGEX.search(raw_full):
                continue

            is_1080p = "1080p" in raw_full
            is_720p = "720p" in raw_full
            
            is_dubbed = any(k in raw_full for k in [
                "dubbed", "dual audio", "dual-audio", "multi audio", 
                "multi-audio", "dual", "eng dub", "english dub"
            ])
            
            is_low_quality_group = any(bad in raw_full for bad in ["yts", "yify", "eztv"])
            is_trusted_movie_group = any(good in raw_full for good in ["psa", "qxr", "tigole", "flux", "framestor", "galaxyrg", "pahe", "tgx"])
            is_x265 = any(c in raw_full for c in ["x265", "hevc", "10bit"])
            is_bluray = any(b in raw_full for b in ["bluray", "bdrip", "brrip"])
            is_multi_season = bool(MULTI_SEASON_REGEX.search(rel_name))
            
            parsed_streams.append({
                "infoHash": info_hash,
                "rel_name": rel_name,
                "seed": seed_count,
                "boyut": size_str,
                "size_gb": size_gb,
                "is_1080p": is_1080p,
                "is_720p": is_720p,
                "is_dubbed": is_dubbed,
                "is_low_quality_group": is_low_quality_group,
                "is_trusted_movie_group": is_trusted_movie_group,
                "is_x265": is_x265,
                "is_bluray": is_bluray,
                "is_multi_season": is_multi_season
            })
        
        if not parsed_streams:
            return {"durum": "bulunamadi", "mesaj": "Uygun torrent linki bulunamadı."}

        en_iyi = None

        if season is not None or is_season_pack:
            single_season_pool = [x for x in parsed_streams if not x["is_multi_season"]] or parsed_streams
            cands = [x for x in single_season_pool if (0.12 <= x["size_gb"] <= 1.25) or (3.5 <= x["size_gb"] <= 32.0)]
            if not cands:
                cands = [x for x in single_season_pool if (0.10 <= x["size_gb"] <= 1.60) or (3.0 <= x["size_gb"] <= 42.0)]
            if not cands:
                cands = [x for x in single_season_pool if x["size_gb"] <= 45.0] or single_season_pool

            p1080 = [x for x in cands if x["is_1080p"]]
            target = p1080 if p1080 else cands

            dubbed = [x for x in target if x["is_dubbed"]]
            final_pool = dubbed if dubbed else target

            final_pool.sort(key=lambda x: x["seed"], reverse=True)
            en_iyi = final_pool[0]

        else:
            cands = [x for x in parsed_streams if x["is_1080p"] and (2.2 <= x["size_gb"] <= 6.8) and not x["is_low_quality_group"]]
            if not cands:
                cands = [x for x in parsed_streams if x["is_1080p"] and (1.8 <= x["size_gb"] <= 8.5) and not x["is_low_quality_group"]]
            if not cands:
                cands = [x for x in parsed_streams if x["is_1080p"] and x["size_gb"] <= 10.0]
            if not cands:
                cands = parsed_streams

            for c in cands:
                score = 0
                if c["seed"] >= 25:
                    score += 50000 + (c["seed"] * 100)
                else:
                    score += c["seed"] * 50
                    
                if c["is_x265"]:
                    score += 40000
                if c["is_bluray"]:
                    score += 30000
                if c["is_trusted_movie_group"]:
                    score += 50000
                if c["is_low_quality_group"]:
                    score -= 80000
                    
                if 2.5 <= c["size_gb"] <= 5.8:
                    score += 25000
                    
                c["_score"] = score

            cands.sort(key=lambda x: x.get("_score", x["seed"]), reverse=True)
            en_iyi = cands[0]

        if not en_iyi:
            en_iyi = sorted(parsed_streams, key=lambda x: x["seed"], reverse=True)[0]

        dn_encoded = urllib.parse.quote(en_iyi["rel_name"])
        tr_params = "".join(f"&tr={urllib.parse.quote(t)}" for t in TRACKERS)
        magnet_url = f"magnet:?xt=urn:btih:{en_iyi['infoHash']}&dn={dn_encoded}{tr_params}"
        
        return {
            "durum": "basarili",
            "baslik": en_iyi["rel_name"],
            "seed": en_iyi["seed"],
            "boyut": en_iyi["boyut"],
            "is_1080p": en_iyi["is_1080p"],
            "is_dubbed": en_iyi["is_dubbed"],
            "magnet": magnet_url
        }
    except Exception as e:
        return {"durum": "hata", "mesaj": str(e)}

def cinemeta_katalog_getir(tur="top"):
    liste = []
    eklenen_idler = set()
    endpointler = [
        f"https://v3-cinemeta.strem.io/catalog/movie/{tur}.json",
        f"https://v3-cinemeta.strem.io/catalog/movie/{tur}/skip=20.json",
        f"https://v3-cinemeta.strem.io/catalog/series/{tur}.json",
        f"https://v3-cinemeta.strem.io/catalog/series/{tur}/skip=20.json"
    ]

    def cek(url):
        try:
            r = requests.get(url, headers=HEADERS, timeout=3.5)
            if r.status_code == 200:
                return r.json().get("metas", [])
        except Exception:
            return []
        return []

    with ThreadPoolExecutor(max_workers=4) as executor:
        gelen_listeler = list(executor.map(cek, endpointler))

    for meta_list in gelen_listeler:
        for m in meta_list:
            mid = m.get("id")
            if mid and mid not in eklenen_idler:
                eklenen_idler.add(mid)
                liste.append({
                    "id": mid,
                    "type": m.get("type", "movie"),
                    "baslik": m.get("name"),
                    "afis": m.get("poster") or "https://images.unsplash.com/photo-1574375927938-d5a98e8ffe85?w=600&auto=format&fit=crop&q=60",
                    "ozet": m.get("description", "Açıklama mevcut değil."),
                    "puan": m.get("imdbRating", "—"),
                    "yil": m.get("releaseInfo", "2024"),
                    "turler": m.get("genres", ["Film"]),
                    "yerel": False,
                    "asıl_yapim": False
                })
    return liste

def cinemeta_tur_filtrele(tur_kodu):
    tur_kodu_clean = tur_kodu.lower().strip()
    if tur_kodu_clean == "tumu":
        return cinemeta_katalog_getir("top")

    en_genre = GENRE_MAP.get(tur_kodu_clean, "Action")
    liste = []
    eklenen_idler = set()
    endpointler = [
        f"https://v3-cinemeta.strem.io/catalog/series/top/genre={en_genre}.json",
        f"https://v3-cinemeta.strem.io/catalog/series/top/genre={en_genre}/skip=20.json",
        f"https://v3-cinemeta.strem.io/catalog/movie/top/genre={en_genre}.json",
        f"https://v3-cinemeta.strem.io/catalog/movie/top/genre={en_genre}/skip=20.json"
    ]

    def cek(url):
        try:
            r = requests.get(url, headers=HEADERS, timeout=3.5)
            if r.status_code == 200:
                return r.json().get("metas", [])
        except Exception:
            return []
        return []

    with ThreadPoolExecutor(max_workers=4) as executor:
        gelen_listeler = list(executor.map(cek, endpointler))

    for meta_list in gelen_listeler:
        for m in meta_list:
            mid = m.get("id")
            if mid and mid not in eklenen_idler:
                eklenen_idler.add(mid)
                liste.append({
                    "id": mid,
                    "type": m.get("type", "series"),
                    "baslik": m.get("name"),
                    "afis": m.get("poster") or "https://images.unsplash.com/photo-1574375927938-d5a98e8ffe85?w=600&auto=format&fit=crop&q=60",
                    "ozet": m.get("description", "Açıklama mevcut değil."),
                    "puan": m.get("imdbRating", "—"),
                    "yil": m.get("releaseInfo", "2024"),
                    "turler": m.get("genres", [en_genre]),
                    "yerel": False,
                    "asıl_yapim": True if tur_kodu_clean == "anime" else False
                })
    return liste

def stremio_evrensel_arama(kelime):
    if not kelime or len(kelime.strip()) < 2:
        return []
    
    clean_q = kelime.strip().lower()
    encoded = urllib.parse.quote(clean_q)
    
    endpointler = [
        f"https://v3-cinemeta.strem.io/catalog/series/top/search={encoded}.json",
        f"https://v3-cinemeta.strem.io/catalog/movie/top/search={encoded}.json",
        f"https://api.tvmaze.com/search/shows?q={encoded}"
    ]

    def cek_kaynak(url):
        try:
            r = requests.get(url, headers=HEADERS, timeout=3.5)
            if r.status_code == 200:
                data = r.json()
                if "tvmaze.com" in url:
                    tvm_list = []
                    for item in data:
                        s = item.get("show", {})
                        if s:
                            imdb_id = s.get("externals", {}).get("imdb")
                            puan_val = s.get("rating", {}).get("average")
                            tvm_list.append({
                                "id": imdb_id or f"tvm_{s.get('id')}",
                                "type": "series",
                                "name": s.get("name"),
                                "poster": (s.get("image") or {}).get("original") or (s.get("image") or {}).get("medium"),
                                "description": re.sub(r'<[^<]+?>', '', s.get("summary") or ""),
                                "imdbRating": str(puan_val) if puan_val else "8.0",
                                "releaseInfo": (s.get("premiered") or "")[:4],
                                "genres": s.get("genres", ["Anime", "Dizi"])
                            })
                    return tvm_list
                else:
                    return data.get("metas", [])
        except Exception:
            return []
        return []

    with ThreadPoolExecutor(max_workers=3) as executor:
        listeler = list(executor.map(cek_kaynak, endpointler))

    ham_sonuclar = []
    eklenen_idler = set()

    for meta_list in listeler:
        for m in meta_list:
            mid = m.get("id")
            baslik = m.get("name", "")
            if not mid or not baslik or mid in eklenen_idler:
                continue
            eklenen_idler.add(mid)

            puan_str = m.get("imdbRating", "0")
            try:
                puan_float = float(puan_str)
            except Exception:
                puan_float = 0.0

            m_type = m.get("type", "series")
            sim = difflib.SequenceMatcher(None, clean_q, baslik.strip().lower()).ratio()
            
            skor = sim * 100 + puan_float
            if baslik.strip().lower() == clean_q:
                skor += 60
            elif clean_q in baslik.strip().lower():
                skor += 30
            if m_type == "series":
                skor += 10

            ham_sonuclar.append({
                "id": mid,
                "type": m_type,
                "baslik": baslik,
                "afis": m.get("poster") or "https://images.unsplash.com/photo-1574375927938-d5a98e8ffe85?w=600&auto=format&fit=crop&q=60",
                "ozet": m.get("description", "Açıklama bulunamadı."),
                "puan": m.get("imdbRating", "—"),
                "yil": m.get("releaseInfo", "—"),
                "turler": m.get("genres", ["Medya"]),
                "yerel": False,
                "asıl_yapim": False,
                "_skor": skor
            })

    ham_sonuclar.sort(key=lambda x: x["_skor"], reverse=True)

    for item in ham_sonuclar:
        if item["type"] == "series":
            item["asıl_yapim"] = True
            break

    return ham_sonuclar

def tvmaze_bolum_resimleri_getir(dizi_adi, imdb_id=None, show_yil=None):
    resim_sozlugu = {}
    try:
        show_data = None
        if imdb_id and str(imdb_id).startswith("tt"):
            r_lookup = requests.get(f"https://api.tvmaze.com/lookup/shows?imdb={imdb_id}", headers=HEADERS, timeout=3.5)
            if r_lookup.status_code == 200:
                show_data = r_lookup.json()
        
        if not show_data:
            r_search = requests.get(f"https://api.tvmaze.com/search/shows?q={urllib.parse.quote(dizi_adi)}", headers=HEADERS, timeout=3.5)
            if r_search.status_code == 200:
                results = r_search.json()
                if show_yil:
                    for item in results:
                        s = item.get("show", {})
                        if (s.get("premiered") or "")[:4] == str(show_yil)[:4]:
                            show_data = s
                            break
                if not show_data and results:
                    show_data = results[0].get("show")

        if show_data:
            show_id = show_data.get("id")
            r_eps = requests.get(f"https://api.tvmaze.com/shows/{show_id}/episodes", headers=HEADERS, timeout=4.0)
            if r_eps.status_code == 200:
                for ep in r_eps.json():
                    s = ep.get("season")
                    n = ep.get("number")
                    img_obj = ep.get("image")
                    if s and n and img_obj:
                        img_url = img_obj.get("original") or img_obj.get("medium")
                        if img_url:
                            resim_sozlugu[(int(s), int(n))] = img_url
    except Exception:
        pass
    return resim_sozlugu

def stremio_tam_detay_getir(item_id, item_type="series"):
    try:
        clean_id = str(item_id or "").strip()
        url = f"https://v3-cinemeta.strem.io/meta/{item_type}/{clean_id}.json"
        res = requests.get(url, headers=HEADERS, timeout=4.5)
        
        alt_type = "movie" if item_type == "series" else "series"
        if res.status_code != 200:
            url_alt = f"https://v3-cinemeta.strem.io/meta/{alt_type}/{clean_id}.json"
            res_alt = requests.get(url_alt, headers=HEADERS, timeout=4.5)
            if res_alt.status_code == 200:
                res = res_alt
                item_type = alt_type

        if res.status_code == 200:
            m = res.json().get("meta", {}) or {}
            dizi_adi = m.get("name", "")
            show_yil = m.get("releaseInfo", "")

            def _isim_listesi_norm(val):
                if isinstance(val, list):
                    return [str(x).strip() for x in val if str(x).strip()]
                if isinstance(val, str) and val.strip():
                    return [x.strip() for x in val.split(",") if x.strip()]
                return []

            yonetmenler = _isim_listesi_norm(m.get("director"))
            oyuncular = _isim_listesi_norm(m.get("cast"))
            for lnk in (m.get("links") or []):
                if not isinstance(lnk, dict):
                    continue
                kat = str(lnk.get("category") or "").strip().lower()
                ad = str(lnk.get("name") or "").strip()
                if not ad:
                    continue
                if kat in ("director", "directors") and ad not in yonetmenler:
                    yonetmenler.append(ad)
                elif kat == "cast" and ad not in oyuncular:
                    oyuncular.append(ad)

            ozet = (m.get("description") or "").strip()
            sure = (m.get("runtime") or "").strip()
            puan = m.get("imdbRating") or "—"
            turler = m.get("genres") or []
            afis = m.get("poster")
            arkaplan = m.get("background") or afis

            # Eksik özet, süre, yönetmen veya oyuncu bilgisi varsa alternatif meta uç noktası / arama üzerinden tamamla
            if not ozet or not sure or not yonetmenler or not oyuncular:
                try:
                    r_alt2 = requests.get(f"https://v3-cinemeta.strem.io/meta/{alt_type}/{clean_id}.json", headers=HEADERS, timeout=3.5)
                    if r_alt2.status_code == 200:
                        m2 = r_alt2.json().get("meta", {}) or {}
                        if not ozet:
                            ozet = (m2.get("description") or "").strip()
                        if not sure:
                            sure = (m2.get("runtime") or "").strip()
                        if not yonetmenler:
                            yonetmenler = _isim_listesi_norm(m2.get("director"))
                        if not oyuncular:
                            oyuncular = _isim_listesi_norm(m2.get("cast"))
                        if puan == "—" and m2.get("imdbRating"):
                            puan = m2.get("imdbRating")
                        if not turler and m2.get("genres"):
                            turler = m2.get("genres")
                        if not afis:
                            afis = m2.get("poster")
                        if not arkaplan:
                            arkaplan = m2.get("background") or afis
                except Exception:
                    pass

            if (not ozet or not sure) and dizi_adi:
                try:
                    encoded_q = urllib.parse.quote(dizi_adi.strip().lower())
                    r_srch = requests.get(
                        f"https://v3-cinemeta.strem.io/catalog/{item_type}/top/search={encoded_q}.json",
                        headers=HEADERS,
                        timeout=3.5
                    )
                    if r_srch.status_code == 200:
                        metas = r_srch.json().get("metas", [])
                        eslesen = next((x for x in metas if x.get("id") == clean_id), None)
                        if not eslesen and metas:
                            eslesen = metas[0]
                        if eslesen:
                            if not ozet:
                                ozet = (eslesen.get("description") or "").strip()
                            if not sure:
                                sure = (eslesen.get("runtime") or "").strip()
                            if not yonetmenler:
                                yonetmenler = _isim_listesi_norm(eslesen.get("director"))
                            if not oyuncular:
                                oyuncular = _isim_listesi_norm(eslesen.get("cast"))
                            if puan == "—" and eslesen.get("imdbRating"):
                                puan = eslesen.get("imdbRating")
                            if not turler and eslesen.get("genres"):
                                turler = eslesen.get("genres")
                            if not afis:
                                afis = eslesen.get("poster")
                            if not arkaplan:
                                arkaplan = eslesen.get("background") or afis
                except Exception:
                    pass
            
            tvmaze_resimleri = {}
            if item_type == "series" and dizi_adi:
                tvmaze_resimleri = tvmaze_bolum_resimleri_getir(dizi_adi, imdb_id=clean_id, show_yil=show_yil)

            sezonlar_dict = {}
            videos = m.get("videos", [])

            for v in videos:
                s_no = int(v.get("season", 1))
                if s_no == 0:
                    continue
                
                b_no = int(v.get("number", v.get("episode", 1)))
                s_key = f"Sezon {s_no}"
                
                if s_key not in sezonlar_dict:
                    sezonlar_dict[s_key] = []

                bolum_resmi = tvmaze_resimleri.get((s_no, b_no))
                if not bolum_resmi:
                    cin_thumb = v.get("thumbnail")
                    if cin_thumb and cin_thumb != afis and cin_thumb != arkaplan:
                        bolum_resmi = cin_thumb
                
                sezonlar_dict[s_key].append({
                    "sezon": s_no,
                    "bolum": b_no,
                    "etiket": f"Bölüm {b_no}",
                    "baslik": v.get("name") or v.get("title") or f"{b_no}. Bölüm",
                    "afis": bolum_resmi or "",
                    "tarih": (v.get("released") or "")[:10],
                    "ozet": v.get("overview") or "",
                    "stremio_id": v.get("id", f"{clean_id}:{s_no}:{b_no}"),
                    "indirildi": False
                })

            for s_key in sezonlar_dict:
                sezonlar_dict[s_key].sort(key=lambda x: x["bolum"])

            return {
                "id": m.get("id", clean_id),
                "type": item_type,
                "baslik": dizi_adi or "Bilinmeyen Başlık",
                "afis": afis,
                "arkaplan": arkaplan,
                "ozet": ozet or "Açıklama mevcut değil.",
                "puan": puan,
                "yil": show_yil or "—",
                "sure": sure or ("25 dk" if item_type == "series" else "—"),
                "turler": turler or ["Medya"],
                "yonetmen": yonetmenler,
                "oyuncular": oyuncular,
                "sezonlar": sezonlar_dict,
                "toplam_sezon": len(sezonlar_dict),
                "yerel": False,
                "indirildi": False
            }
    except Exception:
        pass
    return None

def benzer_filmleri_getir(turler, haric_id=""):
    """Verilen film türlerine göre Cinemeta'dan aynı türde benzer film önerileri döndürür."""
    secilen_turler = []
    for t in (turler or []):
        t_clean = str(t or "").strip()
        if not t_clean:
            continue
        mapped = GENRE_MAP.get(t_clean.lower(), t_clean)
        if mapped not in secilen_turler:
            secilen_turler.append(mapped)
        if len(secilen_turler) >= 2:
            break

    if not secilen_turler:
        secilen_turler = ["Action"]

    endpointler = [
        f"https://v3-cinemeta.strem.io/catalog/movie/top/genre={urllib.parse.quote(g)}.json"
        for g in secilen_turler
    ]

    def cek(url):
        try:
            r = requests.get(url, headers=HEADERS, timeout=3.5)
            if r.status_code == 200:
                return r.json().get("metas", [])
        except Exception:
            return []
        return []

    with ThreadPoolExecutor(max_workers=len(endpointler)) as executor:
        listeler = list(executor.map(cek, endpointler))

    liste = []
    eklenen_idler = {str(haric_id or "").strip()}
    for meta_list in listeler:
        for m in meta_list:
            mid = m.get("id")
            if mid and mid not in eklenen_idler:
                eklenen_idler.add(mid)
                liste.append({
                    "id": mid,
                    "type": "movie",
                    "baslik": m.get("name"),
                    "afis": m.get("poster") or "https://images.unsplash.com/photo-1574375927938-d5a98e8ffe85?w=600&auto=format&fit=crop&q=60",
                    "arkaplan": m.get("background") or m.get("poster") or "",
                    "ozet": m.get("description", "Açıklama mevcut değil."),
                    "puan": m.get("imdbRating", "—"),
                    "yil": m.get("releaseInfo", "2024"),
                    "turler": m.get("genres", secilen_turler),
                    "yerel": False,
                    "asıl_yapim": False
                })
                if len(liste) >= 14:
                    return liste
    return liste

def yerel_klasor_tara(klasor_yolu):
    try:
        video_uzantilari = ('.mp4', '.mkv', '.webm', '.avi', '.mov')
        tum_dosyalar = []
        for kok, _, dosyalar in os.walk(klasor_yolu):
            for d in dosyalar:
                if d.lower().endswith(video_uzantilari):
                    tum_dosyalar.append(os.path.relpath(os.path.join(kok, d), klasor_yolu))

        with sqlite3.connect(DB_YOLU) as conn:
            c = conn.cursor()
            c.execute("SELECT dosya_yolu FROM izleme")
            kayitli_yollar = [r[0] for r in c.fetchall()]
            for k_yol in kayitli_yollar:
                if not os.path.exists(k_yol):
                    c.execute("DELETE FROM izleme WHERE dosya_yolu=?", (k_yol,))
            conn.commit()

        kesif = cinemeta_katalog_getir("top")

        if not tum_dosyalar:
            return {"durum": "bos", "klasor": klasor_yolu, "diziler": [], "devam_edenler": [], "kesif": kesif}

        gruplar = {}
        ham_devam_edenler = []

        with sqlite3.connect(DB_YOLU) as conn:
            c = conn.cursor()
            for dosya_rel in tum_dosyalar:
                tam_yol = os.path.normpath(os.path.join(klasor_yolu, dosya_rel))
                dosya_adi = os.path.basename(dosya_rel)
                dizi_adi, ep_tag, ep_title, s_no, b_no, is_series, dosya_yili = dosya_bilgisi_cikar(dosya_adi)

                c.execute("SELECT kaldigi_saniye, toplam_saniye, guncelleme_tarihi FROM izleme WHERE dosya_yolu=?", (tam_yol,))
                row = c.fetchone()
                kaldigi = row[0] if row else 0
                toplam = row[1] if row else 1
                tarih = row[2] if row else ""
                yuzde = int((kaldigi / toplam) * 100) if (toplam and toplam > 5) else 0

                ep_obj = {
                    "dosya_rel": dosya_rel.replace("\\", "/"),
                    "tam_yol": tam_yol,
                    "dosya_adi": dosya_adi,
                    "etiket": ep_tag,
                    "baslik": ep_title,
                    "sezon": s_no,
                    "bolum": b_no,
                    "is_series": is_series,
                    "yil": dosya_yili,
                    "kaldigi": float(kaldigi),
                    "toplam": float(toplam),
                    "yuzde": yuzde,
                    "dizi_adi": dizi_adi
                }

                if dizi_adi not in gruplar:
                    gruplar[dizi_adi] = []
                gruplar[dizi_adi].append(ep_obj)

                if kaldigi >= 1.0 and (toplam <= 10 or kaldigi < toplam - 30):
                    ham_devam_edenler.append((ep_obj, str(tarih)))

        dizi_en_son_izlenen = {}
        for ep_obj, tarih in ham_devam_edenler:
            d_adi = ep_obj["dizi_adi"]
            if d_adi not in dizi_en_son_izlenen or tarih > dizi_en_son_izlenen[d_adi][0]:
                dizi_en_son_izlenen[d_adi] = (tarih, ep_obj)

        sirali_devam = sorted(dizi_en_son_izlenen.values(), key=lambda x: x[0], reverse=True)
        devam_listesi = [item[1] for item in sirali_devam[:10]]

        def yapimi_cinemeta_ile_birlestir(dizi_adi):
            local_bolumler = gruplar[dizi_adi]
            is_series = any(ep["is_series"] for ep in local_bolumler)
            dosya_yili = next((ep["yil"] for ep in local_bolumler if ep.get("yil")), "")
            
            arama_sonuclari = stremio_evrensel_arama(dizi_adi)
            en_iyi_eslesme = None
            en_yuksek_skor = -1

            for r in arama_sonuclari:
                sim = difflib.SequenceMatcher(None, dizi_adi.lower().strip(), r["baslik"].lower().strip()).ratio()
                if sim < 0.35:
                    continue
                
                skor = sim * 100
                if (is_series and r["type"] == "series") or (not is_series and r["type"] == "movie"):
                    skor += 30
                else:
                    skor -= 30
                
                r_yil = str(r.get("yil", ""))[:4]
                if dosya_yili and r_yil and dosya_yili == r_yil:
                    skor += 40

                try:
                    skor += float(r.get("puan", 0))
                except Exception:
                    pass

                if skor > en_yuksek_skor:
                    en_yuksek_skor = skor
                    en_iyi_eslesme = r

            if en_iyi_eslesme:
                detay = stremio_tam_detay_getir(en_iyi_eslesme["id"], en_iyi_eslesme["type"])
                if detay:
                    detay["yerel"] = True
                    detay["indirildi"] = True
                    detay["yerel_eslesme_adi"] = dizi_adi
                    
                    if detay["type"] == "movie":
                        detay["tam_yol"] = local_bolumler[0]["tam_yol"]
                        detay["dosya_rel"] = local_bolumler[0]["dosya_rel"]
                        detay["kaldigi"] = local_bolumler[0]["kaldigi"]
                        detay["toplam"] = local_bolumler[0]["toplam"]
                        detay["yuzde"] = local_bolumler[0]["yuzde"]
                        return detay
                    
                    for loc_ep in local_bolumler:
                        s_key = f"Sezon {loc_ep['sezon']}"
                        if s_key not in detay["sezonlar"]:
                            detay["sezonlar"][s_key] = []
                        
                        var_olan = next((x for x in detay["sezonlar"][s_key] if x["bolum"] == loc_ep["bolum"]), None)
                        if var_olan:
                            var_olan["indirildi"] = True
                            var_olan["tam_yol"] = loc_ep["tam_yol"]
                            var_olan["dosya_rel"] = loc_ep["dosya_rel"]
                            var_olan["kaldigi"] = loc_ep["kaldigi"]
                            var_olan["toplam"] = loc_ep["toplam"]
                            var_olan["yuzde"] = loc_ep["yuzde"]
                        else:
                            detay["sezonlar"][s_key].append({
                                "sezon": loc_ep["sezon"],
                                "bolum": loc_ep["bolum"],
                                "etiket": loc_ep["etiket"],
                                "baslik": loc_ep["baslik"],
                                "afis": "",
                                "tarih": "",
                                "indirildi": True,
                                "tam_yol": loc_ep["tam_yol"],
                                "dosya_rel": loc_ep["dosya_rel"],
                                "kaldigi": loc_ep["kaldigi"],
                                "toplam": loc_ep["toplam"],
                                "yuzde": loc_ep["yuzde"]
                            })
                    
                    for s_key in detay["sezonlar"]:
                        detay["sezonlar"][s_key].sort(key=lambda x: x["bolum"])
                    
                    detay["toplam_sezon"] = len(detay["sezonlar"])
                    return detay

            sezonlar_dict = {}
            for ep in local_bolumler:
                s_key = f"Sezon {ep['sezon']}"
                if s_key not in sezonlar_dict:
                    sezonlar_dict[s_key] = []
                ep["indirildi"] = True
                sezonlar_dict[s_key].append(ep)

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
                "kaldigi": local_bolumler[0]["kaldigi"] if not is_series else 0,
                "toplam": local_bolumler[0]["toplam"] if not is_series else 1,
                "yuzde": local_bolumler[0]["yuzde"] if not is_series else 0
            }

        dizi_isimleri = list(gruplar.keys())
        with ThreadPoolExecutor(max_workers=6) as executor:
            sonuc_diziler = list(executor.map(yapimi_cinemeta_ile_birlestir, dizi_isimleri))

        for dev in devam_listesi:
            eslesen = next((d for d in sonuc_diziler if d.get("yerel_eslesme_adi") == dev["dizi_adi"] or d["baslik"] == dev["dizi_adi"]), None)
            dev["afis"] = eslesen["afis"] if eslesen else "https://images.unsplash.com/photo-1574375927938-d5a98e8ffe85?w=600&auto=format&fit=crop&q=60"

        return {
            "durum": "basarili",
            "klasor": klasor_yolu,
            "diziler": sonuc_diziler,
            "devam_edenler": devam_listesi,
            "kesif": kesif
        }
    except Exception as e:
        return {"durum": "hata", "mesaj": str(e)}