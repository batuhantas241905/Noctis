let appVerisi = null;
let aktifDizi = null;
let aktifBolum = null;
let aktifSezonKey = null;
let heroIcerik = null;
let oncekiSekme = 'home';
let aktifSekme = 'home';
let searchTimeout = null;
let saveTimer = null;
let hudTimer = null;
let kullaniciAyarlar = {};
let izlemeListesiMap = new Set();

let aktifYapimKey = null;
let mpvPollTimer = null;
let mpvOynatmaAktif = false;
let kutuphaneYenileniyor = false;
let bulunanGuncelleme = null;

function formatTime(sec) {
    if (isNaN(sec) || sec < 0) return "00:00";
    const sToplam = Math.floor(sec);
    const sa = Math.floor(sToplam / 3600);
    const dk = Math.floor((sToplam % 3600) / 60);
    const sn = sToplam % 60;
    if (sa > 0) {
        return `${sa}:${String(dk).padStart(2, '0')}:${String(sn).padStart(2, '0')}`;
    }
    return `${String(dk).padStart(2, '0')}:${String(sn).padStart(2, '0')}`;
}

function icerikAnahtariOlustur(ep) {
    if (!ep) return "";
    const rawId = (ep.stremio_id && String(ep.stremio_id).startsWith("tt"))
        ? String(ep.stremio_id).split(":")[0].trim().toLowerCase()
        : (aktifDizi && aktifDizi.id && String(aktifDizi.id).startsWith("tt") ? String(aktifDizi.id).trim().toLowerCase() : "");
    if (!rawId) return "";
    const isSeries = (ep.sezon !== undefined && ep.sezon !== null && ep.bolum !== undefined && ep.bolum !== null && ep.type !== "movie");
    if (isSeries) {
        const s = String(parseInt(ep.sezon, 10) || 0).padStart(2, "0");
        const b = String(parseInt(ep.bolum, 10) || 0).padStart(2, "0");
        return `${rawId}:s${s}e${b}`;
    }
    return `${rawId}:movie`;
}

function yerelIlerlemeyiAnindaYansit(ep, suan, toplam) {
    if (!ep || !ep.tam_yol || !isFinite(suan) || suan <= 0) return;
    const gecerliTop = (isFinite(toplam) && toplam > 0) ? toplam : (ep.toplam || 1);
    const yuzde = Math.min(100, Math.round((suan / gecerliTop) * 100));
    ep.kaldigi = suan;
    ep.toplam = gecerliTop;
    ep.yuzde = yuzde;

    if (!appVerisi) return;
    const normTam = ep.tam_yol;
    if (Array.isArray(appVerisi.diziler)) {
        for (const yapim of appVerisi.diziler) {
            if (!yapim || !yapim.sezonlar) continue;
            for (const sKey of Object.keys(yapim.sezonlar)) {
                for (const b of yapim.sezonlar[sKey]) {
                    if (b && b.tam_yol === normTam) {
                        b.kaldigi = suan;
                        b.toplam = gecerliTop;
                        b.yuzde = yuzde;
                    }
                }
            }
        }
    }

    if (!Array.isArray(appVerisi.devam_edenler)) {
        appVerisi.devam_edenler = [];
    }
    const bitmeyeYakin = (gecerliTop > 10 && suan >= gecerliTop - 15);
    const mevcutIdx = appVerisi.devam_edenler.findIndex(x => x && x.tam_yol === normTam);
    if (bitmeyeYakin) {
        if (mevcutIdx !== -1) appVerisi.devam_edenler.splice(mevcutIdx, 1);
    } else if (suan > 0) {
        const guncelKart = Object.assign({}, ep, {
            dizi_adi: ep.dizi_adi || (aktifDizi ? aktifDizi.baslik : "") || ep.baslik,
            afis: ep.afis || (aktifDizi ? (aktifDizi.arkaplan || aktifDizi.afis) : ""),
            kaldigi: suan,
            toplam: gecerliTop,
            yuzde: yuzde,
        });
        if (mevcutIdx !== -1) {
            appVerisi.devam_edenler.splice(mevcutIdx, 1);
        }
        appVerisi.devam_edenler.unshift(guncelKart);
    }
}

function yapimAnahtariOlustur(ep) {
    if (!ep) return "";
    if (ep.stremio_id && String(ep.stremio_id).startsWith("tt")) {
        return String(ep.stremio_id).split(":")[0].trim().toLowerCase();
    }
    if (aktifDizi && aktifDizi.id && String(aktifDizi.id).startsWith("tt")) {
        return String(aktifDizi.id).trim().toLowerCase();
    }
    const hamBaslik = ep.dizi_adi || (aktifDizi ? aktifDizi.baslik : "") || ep.baslik || "";
    const norm = String(hamBaslik)
        .toLowerCase()
        .normalize("NFKD")
        .replace(/[\u0300-\u036f]/g, "")
        .replace(/[^a-z0-9]+/g, "_")
        .replace(/^_+|_+$/g, "");
    return norm ? `title:${norm}` : "";
}

function kaydir(rowId, dir) {
    const row = document.getElementById(rowId);
    if (row) {
        const mesafe = row.clientWidth * 0.75;
        row.scrollBy({ left: dir * mesafe, behavior: 'smooth' });
    }
}

function sekmeDegistir(tabName) {
    if (aktifSekme !== 'detail') {
        oncekiSekme = aktifSekme;
    }
    aktifSekme = tabName;

    document.querySelectorAll('.nav-item').forEach(el => el.classList.remove('active'));
    const tabBtn = document.getElementById('tab-' + tabName);
    if (tabBtn) tabBtn.classList.add('active');

    document.querySelectorAll('.page-view').forEach(p => p.classList.remove('active'));
    const page = document.getElementById('view-' + tabName);
    if (page) page.classList.add('active');

    if (tabName === 'watchlist') {
        izlemeListesiniYukleVeCiz();
    } else if (tabName === 'library') {
        kutuphaneyiYenile(false);
    }

    window.scrollTo({ top: 0, behavior: 'smooth' });
}

async function kutuphaneyiYenile(manuel = true) {
    if (kutuphaneYenileniyor) return;
    if (!window.pywebview || !pywebview.api || !pywebview.api.kutuphane_yenile) return;

    const btn = document.getElementById("btnLibraryRefresh");
    const btnTxt = document.getElementById("btnLibraryRefreshText");
    kutuphaneYenileniyor = true;
    if (btn) {
        btn.disabled = true;
        btn.classList.add("loading");
    }
    if (btnTxt && manuel) {
        btnTxt.innerText = "Taranıyor...";
    }

    try {
        const res = await pywebview.api.kutuphane_yenile(Boolean(manuel));
        if (res && res.durum !== "hata" && res.durum !== "klasor_yok") {
            veriyiIsle(res);
            if (aktifSekme === 'detail' && aktifDizi && aktifDizi.yerel) {
                const guncelDizi = (res.diziler || []).find(
                    d => d.id === aktifDizi.id || d.baslik === aktifDizi.baslik || d.yerel_eslesme_adi === aktifDizi.yerel_eslesme_adi
                );
                if (guncelDizi) {
                    aktifDizi = guncelDizi;
                    if (guncelDizi.sezonlar && Object.keys(guncelDizi.sezonlar).length > 0) {
                        sezonSekmeleriniOlustur(guncelDizi.sezonlar);
                    }
                }
            }
            if (manuel) {
                hudGoster("Kütüphane güncellendi ✓");
            }
        } else if (manuel && res && res.durum === "klasor_yok") {
            hudGoster("Önce Ayarlar'dan medya klasörü seçin.");
        } else if (manuel && res && res.mesaj) {
            hudGoster(res.mesaj);
        }
    } catch (e) {
        if (manuel) hudGoster("Kütüphane yenilenirken hata oluştu.");
    } finally {
        kutuphaneYenileniyor = false;
        if (btn) {
            btn.disabled = false;
            btn.classList.remove("loading");
        }
        if (btnTxt) {
            btnTxt.innerText = "Yenile";
        }
    }
}

function kategoriyeGecisYap(turKodu) {
    sekmeDegistir('explore');
    const chipBtn = document.getElementById('chip-' + turKodu);
    if (chipBtn) {
        kesfetTuruSec(turKodu, chipBtn);
    }
}

function canliAramaGirdisi(val) {
    clearTimeout(searchTimeout);
    const query = val.trim();
    const clearBtn = document.getElementById("searchClearBtn");

    if (!query) {
        clearBtn.style.display = "none";
        sekmeDegistir(oncekiSekme === 'search' ? 'home' : oncekiSekme);
        return;
    }

    clearBtn.style.display = "block";
    document.getElementById("searchQueryLabel").innerText = `"${val}"`;
    
    if (aktifSekme !== 'search') {
        oncekiSekme = aktifSekme;
        aktifSekme = 'search';
        document.querySelectorAll('.page-view').forEach(p => p.classList.remove('active'));
        document.getElementById('view-search').classList.add('active');
        document.querySelectorAll('.nav-item').forEach(el => el.classList.remove('active'));
    }

    const grid = document.getElementById("gridSearch");
    grid.innerHTML = "<div class='empty-text'>Stremio ve küresel arşiv taranıyor...</div>";

    searchTimeout = setTimeout(async () => {
        const tumYerel = appVerisi ? (appVerisi.diziler || []) : [];
        const fYerel = tumYerel.filter(d => d.baslik.toLowerCase().includes(query.toLowerCase()));
        
        let stremioSonuclar = [];
        try {
            stremioSonuclar = await pywebview.api.evrensel_arama(query);
        } catch (e) { stremioSonuclar = []; }

        grid.innerHTML = "";
        const hepsi = [...fYerel, ...stremioSonuclar];
        if (hepsi.length === 0) {
            grid.innerHTML = "<div class='empty-text'>Aramanızla eşleşen hiçbir film veya dizi bulunamadı.</div>";
            return;
        }

        const eklenenler = new Set();
        hepsi.forEach(item => {
            const anahtar = (item.id || item.baslik).toLowerCase();
            if (!eklenenler.has(anahtar)) {
                eklenenler.add(anahtar);
                grid.appendChild(kartOlustur(item, item.yerel));
            }
        });
    }, 280);
}

function aramayiTemizle() {
    const input = document.getElementById("searchInput");
    input.value = "";
    canliAramaGirdisi("");
}

function itemKeyGetir(item) {
    return String(item.id || item.baslik);
}

async function listeyeEkleCikar(item, e) {
    if (e) e.stopPropagation();
    const res = await pywebview.api.liste_degistir(item);
    const key = itemKeyGetir(item);
    
    if (res && res.durum === "eklendi") {
        izlemeListesiMap.add(key);
        hudGoster(`"${item.baslik}" Listene Eklendi ✓`);
    } else if (res && res.durum === "cikarildi") {
        izlemeListesiMap.delete(key);
        hudGoster(`"${item.baslik}" Listenden Çıkarıldı`);
    }
    
    kartlariGuncelle();
    detayButonunuGuncelle();
    
    if (aktifSekme === 'watchlist') {
        izlemeListesiniYukleVeCiz();
    }
}

async function aktifDiziyiListeyeEkleCikar() {
    if (aktifDizi) {
        await listeyeEkleCikar(aktifDizi, null);
    }
}

function detayButonunuGuncelle() {
    if (!aktifDizi) return;
    const btn = document.getElementById("dWatchlistBtn");
    const icon = document.getElementById("dWatchlistIcon");
    const text = document.getElementById("dWatchlistText");
    const key = itemKeyGetir(aktifDizi);

    if (izlemeListesiMap.has(key)) {
        btn.classList.add("in-list");
        icon.innerText = "✓";
        text.innerText = "Listemde";
    } else {
        btn.classList.remove("in-list");
        icon.innerText = "+";
        text.innerText = "Listeme Ekle";
    }
}

function kartlariGuncelle() {
    document.querySelectorAll(".card-poster").forEach(card => {
        const key = card.getAttribute("data-key");
        const btn = card.querySelector(".card-quick-add");
        if (key && btn) {
            if (izlemeListesiMap.has(key)) {
                btn.classList.add("in-list");
                btn.innerText = "✓";
                btn.title = "Listeden Çıkar";
            } else {
                btn.classList.remove("in-list");
                btn.innerText = "+";
                btn.title = "Listeme Ekle";
            }
        }
    });
}

function kartOlustur(item, isLocal) {
    let card = document.createElement("div");
    card.className = "card-poster";
    const key = itemKeyGetir(item);
    card.setAttribute("data-key", key);
    card.onclick = () => detaySayfasiAc(item);

    let badgeHtml = isLocal 
        ? `<div class="card-badge-local">${item.type === 'movie' ? 'Film' : 'Kütüphanende'}</div>` 
        : `<div class="card-badge-online">Keşfet</div>`;

    let verifiedHtml = (item.asıl_yapim && item.type === 'series') 
        ? `<div class="card-badge-verified">✓ Ana Dizi</div>` 
        : ``;

    let inList = izlemeListesiMap.has(key);
    let quickAddHtml = `
        <button class="card-quick-add ${inList ? 'in-list' : ''}" title="${inList ? 'Listeden Çıkar' : 'Listeme Ekle'}">
            ${inList ? '✓' : '+'}
        </button>
    `;

    card.innerHTML = `
        <img src="${item.afis}" onerror="this.onerror=null; this.src='https://images.unsplash.com/photo-1574375927938-d5a98e8ffe85?w=600&auto=format&fit=crop&q=60';">
        ${verifiedHtml}
        ${badgeHtml}
        ${quickAddHtml}
    `;

    card.querySelector(".card-quick-add").onclick = (e) => listeyeEkleCikar(item, e);
    return card;
}

function seritDoldur(elementId, liste, isLocal) {
    const row = document.getElementById(elementId);
    if (!row) return;
    row.innerHTML = "";
    if (!liste || liste.length === 0) {
        row.innerHTML = `<div class="empty-text">${isLocal ? 'Klasörde video bulunamadı.' : 'Yükleniyor...'}</div>`;
        return;
    }
    liste.forEach(item => {
        row.appendChild(kartOlustur(item, isLocal));
    });
}

function izgaraDoldur(elementId, liste, isLocal) {
    const grid = document.getElementById(elementId);
    if (!grid) return;
    grid.innerHTML = "";
    if (!liste || liste.length === 0) {
        grid.innerHTML = `<div class="empty-text">${isLocal ? 'Klasörünüzde video bulunamadı. Ayarlardan klasör seçin.' : 'Bu kategoride içerik bulunamadı.'}</div>`;
        return;
    }
    liste.forEach(item => {
        grid.appendChild(kartOlustur(item, isLocal));
    });
}

async function izlemeListesiniYukleVeCiz() {
    const grid = document.getElementById("gridWatchlist");
    grid.innerHTML = "<div class='empty-text'>Listeniz yükleniyor...</div>";
    const liste = await pywebview.api.listeyi_getir();
    
    izlemeListesiMap = new Set(liste.map(x => itemKeyGetir(x)));
    grid.innerHTML = "";
    
    if (!liste || liste.length === 0) {
        grid.innerHTML = "<div class='empty-text'>İzleme listeniz henüz boş. Beğendiğiniz dizi ve filmleri '+' butonuna basarak buraya ekleyebilirsiniz.</div>";
        return;
    }
    liste.forEach(item => {
        grid.appendChild(kartOlustur(item, false));
    });
}

async function kesfetTuruSec(turKodu, btnEl) {
    document.querySelectorAll(".genre-chip").forEach(b => b.classList.remove("active"));
    btnEl.classList.add("active");
    
    const grid = document.getElementById("gridExplore");
    grid.innerHTML = "<div class='empty-text'>Kategori arşivi çekiliyor...</div>";
    
    const sonuclar = await pywebview.api.kategoriye_gore_getir(turKodu);
    izgaraDoldur("gridExplore", sonuclar, false);
}

function devamEdenlerSeridiniCiz() {
    if (!appVerisi) return;
    const tumYerel = appVerisi.diziler || [];
    const contSec = document.getElementById("secContinue");
    const contRow = document.getElementById("rowContinue");
    if (!contSec || !contRow) return;
    contRow.innerHTML = "";
    if (appVerisi.devam_edenler && appVerisi.devam_edenler.length > 0) {
        contSec.style.display = "block";
        appVerisi.devam_edenler.forEach(item => {
            let card = document.createElement("div");
            card.className = "card-continue";
            card.onclick = () => {
                aktifDizi = tumYerel.find(d => d.baslik === item.dizi_adi || d.yerel_eslesme_adi === item.dizi_adi) || tumYerel[0];
                videoOynat(item);
            };
            card.innerHTML = `
                <img src="${item.afis}">
                <div class="card-continue-info">
                    <div class="card-c-title">${item.dizi_adi}</div>
                    <div class="card-c-ep">${item.etiket}</div>
                </div>
                <div class="prog-track"><div class="prog-fill" style="width: ${item.yuzde}%"></div></div>
            `;
            contRow.appendChild(card);
        });
    } else {
        contSec.style.display = "none";
    }
}

function netflixVitriniOlustur() {
    const tumYerel = appVerisi.diziler || [];
    const tumKesif = appVerisi.kesif || [];

    if (appVerisi.izleme_listesi) {
        izlemeListesiMap = new Set(appVerisi.izleme_listesi.map(x => itemKeyGetir(x)));
    }

    if (appVerisi.klasor) {
        document.getElementById("currentFolderPathText").innerText = appVerisi.klasor;
    }
    
    if (appVerisi.ayarlar && appVerisi.ayarlar.torrent_client_path) {
        document.getElementById("torrentClientPathText").innerText = appVerisi.ayarlar.torrent_client_path;
    }

    heroIcerik = tumYerel.length > 0 ? tumYerel[0] : (tumKesif.length > 0 ? tumKesif[0] : null);
    if (heroIcerik) billboardGuncelle(heroIcerik);

    devamEdenlerSeridiniCiz();

    pywebview.api.kategoriye_gore_getir("anime").then(animeler => {
        seritDoldur("rowAnimHome", animeler, false);
    });
    
    seritDoldur("rowExploreHome", tumKesif, false);
    izgaraDoldur("gridLibrary", tumYerel, true);
    izgaraDoldur("gridExplore", tumKesif, false);
}

function billboardGuncelle(item) {
    document.getElementById("heroBg").style.backgroundImage = `url('${item.arkaplan || item.afis}')`;
    document.getElementById("heroTitle").innerText = item.baslik;
    document.getElementById("heroScore").innerText = "★ " + (item.puan || "8.5");
    document.getElementById("heroYear").innerText = item.yil || "2024";
    document.getElementById("heroGenres").innerText = (item.turler || ["Film"]).join(", ");
    document.getElementById("heroDesc").innerText = item.ozet || "Harika bir sinema deneyimi.";
    document.getElementById("heroBadge").innerText = item.yerel ? "Kütüphanenden" : "Öne Çıkan";
}

function heroOynat() {
    if (!heroIcerik) return;
    detaySayfasiAc(heroIcerik);
}

function heroDetayAc() { if (heroIcerik) detaySayfasiAc(heroIcerik); }

async function magnetIndirBaslat(imdbId, itemType, season, episode, displayName, isSeasonPack = false) {
    hudGoster(`${displayName || 'İçerik'} için en iyi 1080p dublajlı magnet aranıyor...`);
    
    const res = await pywebview.api.magnet_yakala_ve_baslat(imdbId, itemType, season, episode, isSeasonPack);
    if (res && res.durum === "basarili") {
        if (res.magnet) {
            try {
                await navigator.clipboard.writeText(res.magnet);
            } catch (e) {}
        }
        
        const dubInfo = res.is_dubbed ? "🎙️ Dubbed/Dual-Audio • " : "";
        if (res.firlatildi) {
            hudGoster(`✓ ${dubInfo}1080p Magnet qBittorrent'e aktarıldı (👤 ${res.seed} Seed • 💾 ${res.boyut})`);
        } else {
            hudGoster(`✓ ${dubInfo}1080p Magnet panoya kopyalandı (👤 ${res.seed} Seed • 💾 ${res.boyut})`);
        }
    } else {
        hudGoster(res.mesaj || "Magnet linki bulunamadı.");
    }
}

async function aktifSezonuIndir() {
    if (!aktifDizi) return;
    const sNum = parseInt((aktifSezonKey || 'Sezon 1').replace(/\D/g, '')) || 1;
    await magnetIndirBaslat(aktifDizi.id, 'series', sNum, 1, `${aktifDizi.baslik} Sezon ${sNum} Paketi`, true);
}

function filmDetayAlaniDoldur(veri) {
    if (!veri) return;
    document.getElementById("dHeroBg").style.backgroundImage = `url('${veri.arkaplan || veri.afis || ""}')`;
    document.getElementById("dTitle").innerText = veri.baslik || "Yapım Başlığı";
    document.getElementById("dScore").innerText = "★ " + (veri.puan || "—");
    document.getElementById("dYear").innerText = veri.yil || "—";
    document.getElementById("dRuntime").innerText = veri.sure || "—";
    document.getElementById("dSummary").innerText = veri.ozet || "Açıklama mevcut değil.";

    const genresRow = document.getElementById("dGenresRow");
    genresRow.innerHTML = "";
    (veri.turler || []).forEach(g => {
        genresRow.innerHTML += `<span class="meta-pill-tag">${g}</span>`;
    });

    const castRow = document.getElementById("dCastRow");
    castRow.innerHTML = "";
    (veri.oyuncular || []).slice(0, 6).forEach(c => {
        castRow.innerHTML += `<span class="cast-pill-tag">${c}</span>`;
    });

    const posterImg = document.getElementById("dMoviePosterImg");
    if (posterImg) {
        posterImg.src = veri.afis || veri.arkaplan || "https://images.unsplash.com/photo-1574375927938-d5a98e8ffe85?w=600&auto=format&fit=crop&q=60";
    }
    const fullDesc = document.getElementById("dMovieFullDesc");
    if (fullDesc) fullDesc.innerText = veri.ozet || "Açıklama mevcut değil.";
    const dirEl = document.getElementById("dMovieDirector");
    if (dirEl) {
        const yList = Array.isArray(veri.yonetmen) ? veri.yonetmen : (veri.yonetmen ? [veri.yonetmen] : []);
        dirEl.innerText = yList.length > 0 ? yList.join(", ") : "—";
    }
    const scoreEl = document.getElementById("dMovieScore");
    if (scoreEl) scoreEl.innerText = veri.puan && veri.puan !== "—" ? `★ ${veri.puan}` : "—";
    const rtEl = document.getElementById("dMovieRuntime");
    if (rtEl) rtEl.innerText = veri.sure || "—";
    const yrEl = document.getElementById("dMovieYear");
    if (yrEl) yrEl.innerText = veri.yil || "—";
    const genEl = document.getElementById("dMovieGenres");
    if (genEl) genEl.innerText = (veri.turler && veri.turler.length > 0) ? veri.turler.join(", ") : "—";

    const castCards = document.getElementById("dMovieCastCards");
    if (castCards) {
        castCards.innerHTML = "";
        const oyuncular = veri.oyuncular || [];
        if (oyuncular.length === 0) {
            castCards.innerHTML = `<span class="movie-cast-card">Bilgi bulunamadı</span>`;
        } else {
            oyuncular.slice(0, 12).forEach(c => {
                castCards.innerHTML += `<span class="movie-cast-card">${c}</span>`;
            });
        }
    }
}

async function detaySayfasiAc(item) {
    aktifDizi = item;
    
    document.getElementById("dHeroBg").style.backgroundImage = `url('${item.arkaplan || item.afis}')`;
    document.getElementById("dTitle").innerText = item.baslik;
    document.getElementById("dScore").innerText = "★ " + (item.puan || "8.5");
    document.getElementById("dYear").innerText = item.yil || "—";
    document.getElementById("dRuntime").innerText = item.sure || "25 dk";
    document.getElementById("dSummary").innerText = item.ozet || "Açıklama yükleniyor...";

    const genresRow = document.getElementById("dGenresRow");
    genresRow.innerHTML = "";
    (item.turler || []).forEach(g => {
        genresRow.innerHTML += `<span class="meta-pill-tag">${g}</span>`;
    });

    const castRow = document.getElementById("dCastRow");
    castRow.innerHTML = "";
    (item.oyuncular || []).slice(0, 6).forEach(c => {
        castRow.innerHTML += `<span class="cast-pill-tag">${c}</span>`;
    });

    detayButonunuGuncelle();

    const pBtn = document.getElementById("dPlayMainBtn");
    const pBtnText = document.getElementById("dPlayBtnText");
    const epSec = document.getElementById("dEpisodesSection");
    const movieSec = document.getElementById("dMovieDetailSection");
    const epCountTag = document.getElementById("dEpTotalTag");
    const sTabs = document.getElementById("seasonTabs");
    const grid = document.getElementById("episodeRows");

    sTabs.innerHTML = "";
    grid.innerHTML = "<div class='empty-text'>Bölümler hazırlanıyor...</div>";

    if (item.type === "movie") {
        epCountTag.innerText = "Film";
        epSec.style.display = "none";
        if (movieSec) movieSec.style.display = "flex";
        filmDetayAlaniDoldur(item);

        const simRow = document.getElementById("rowSimilarMovies");
        if (simRow) simRow.innerHTML = "<div class='empty-text'>Benzer filmler yükleniyor...</div>";
        
        if (item.yerel && item.tam_yol) {
            pBtnText.innerText = "Hemen İzle";
            pBtn.onclick = () => videoOynat(item);
        } else {
            pBtnText.innerText = "Hemen İzle";
            pBtn.onclick = () => magnetIndirBaslat(item.id, 'movie', null, null, item.baslik);
        }
        sekmeDegistir('detail');

        (async () => {
            try {
                let tamDetay = await pywebview.api.cevrimici_detay_getir(item.id, "movie");
                if (aktifDizi && aktifDizi.id === item.id) {
                    const birlesik = tamDetay ? {
                        ...tamDetay,
                        yerel: Boolean(item.yerel),
                        indirildi: Boolean(item.indirildi || tamDetay.indirildi),
                        tam_yol: item.tam_yol || tamDetay.tam_yol,
                        dosya_rel: item.dosya_rel || tamDetay.dosya_rel,
                        kaldigi: item.kaldigi ?? tamDetay.kaldigi,
                        toplam: item.toplam ?? tamDetay.toplam,
                        yuzde: item.yuzde ?? tamDetay.yuzde,
                    } : item;
                    aktifDizi = birlesik;
                    filmDetayAlaniDoldur(birlesik);
                    detayButonunuGuncelle();

                    const benzerler = await pywebview.api.benzer_filmleri_getir(birlesik.turler || [], birlesik.id || item.id);
                    if (aktifDizi && aktifDizi.id === birlesik.id && simRow) {
                        seritDoldur("rowSimilarMovies", benzerler || [], false);
                    }
                }
            } catch (e) {
                if (simRow) simRow.innerHTML = "<div class='empty-text'>Benzer filmler yüklenemedi.</div>";
            }
        })();
        return;
    }

    if (movieSec) movieSec.style.display = "none";
    pBtnText.innerText = "Hemen İzle";
    pBtn.onclick = ilkBolumuOynat;
    epSec.style.display = "block";

    if (item.sezonlar && Object.keys(item.sezonlar).length > 0) {
        epCountTag.innerText = `${item.toplam_sezon || Object.keys(item.sezonlar).length} Sezon`;
        sezonSekmeleriniOlustur(item.sezonlar);
        sekmeDegistir('detail');
        return;
    }

    try {
        let tamDetay = await pywebview.api.cevrimici_detay_getir(item.id, item.type || "series");
        
        if (!tamDetay || !tamDetay.sezonlar || Object.keys(tamDetay.sezonlar).length === 0) {
            const searchSonuc = await pywebview.api.evrensel_arama(item.baslik);
            if (searchSonuc && searchSonuc.length > 0) {
                const enIyiDizi = searchSonuc.find(x => x.type === "series") || searchSonuc[0];
                if (enIyiDizi && enIyiDizi.id !== item.id) {
                    tamDetay = await pywebview.api.cevrimici_detay_getir(enIyiDizi.id, "series");
                }
            }
        }

        if (tamDetay && tamDetay.sezonlar && Object.keys(tamDetay.sezonlar).length > 0) {
            aktifDizi = tamDetay;
            document.getElementById("dHeroBg").style.backgroundImage = `url('${tamDetay.arkaplan || tamDetay.afis}')`;
            document.getElementById("dSummary").innerText = tamDetay.ozet || item.ozet;
            document.getElementById("dYear").innerText = tamDetay.yil || item.yil;
            document.getElementById("dRuntime").innerText = tamDetay.sure || "25 dk";
            epCountTag.innerText = `${tamDetay.toplam_sezon || 1} Sezon`;

            if (tamDetay.oyuncular && tamDetay.oyuncular.length > 0) {
                castRow.innerHTML = "";
                tamDetay.oyuncular.slice(0, 6).forEach(c => {
                    castRow.innerHTML += `<span class="cast-pill-tag">${c}</span>`;
                });
            }

            detayButonunuGuncelle();
            sezonSekmeleriniOlustur(tamDetay.sezonlar);
        } else {
            grid.innerHTML = "<div class='empty-text'>Bölüm listesi bulunamadı.</div>";
        }
    } catch (e) {
        grid.innerHTML = "<div class='empty-text'>Bölüm bilgileri çekilemedi.</div>";
    }

    sekmeDegistir('detail');
}

function sezonSekmeleriniOlustur(sezonlarDict) {
    const sTabs = document.getElementById("seasonTabs");
    sTabs.innerHTML = "";
    
    const siraliKeys = Object.keys(sezonlarDict).sort((a, b) => {
        const numA = parseInt(a.replace(/\D/g, '')) || 0;
        const numB = parseInt(b.replace(/\D/g, '')) || 0;
        return numA - numB;
    });

    if (siraliKeys.length === 0) return;

    aktifSezonKey = siraliKeys[0];
    const sBtn = document.getElementById("btnDownloadSeason");
    if (sBtn) sBtn.innerText = `⬇ ${aktifSezonKey}'i İndir (1080p)`;

    siraliKeys.forEach(sKey => {
        let btn = document.createElement("button");
        btn.className = "season-tab-btn " + (sKey === aktifSezonKey ? "active" : "");
        btn.innerText = sKey;
        btn.onclick = () => {
            document.querySelectorAll(".season-tab-btn").forEach(b => b.classList.remove("active"));
            btn.classList.add("active");
            aktifSezonKey = sKey;
            if (sBtn) sBtn.innerText = `⬇ ${aktifSezonKey}'i İndir (1080p)`;
            sezonBolumleriniCiz();
        };
        sTabs.appendChild(btn);
    });
    sezonBolumleriniCiz();
}

function detaySayfasindanCik() {
    sekmeDegistir(oncekiSekme || 'home');
}

let bekleyenSilmeIslemi = null; // { tip: 'bolum' | 'sezon', yollar: [...], baslik: '...' }

function silmeOnayModaliAc(tip, yollar, baslikMetni, aciklamaMetni) {
    bekleyenSilmeIslemi = { tip, yollar, baslik: baslikMetni };
    document.getElementById("deleteConfirmTitle").innerText = baslikMetni;
    document.getElementById("deleteConfirmDesc").innerText = aciklamaMetni;
    const btn = document.getElementById("btnConfirmDeleteExec");
    btn.disabled = false;
    btn.innerText = "Kalıcı Olarak Sil";
    document.getElementById("deleteConfirmModal").style.display = "flex";
}

function silmeOnayModaliKapat() {
    bekleyenSilmeIslemi = null;
    const modal = document.getElementById("deleteConfirmModal");
    if (modal) modal.style.display = "none";
}

function aktifSezonuSilOnayAc() {
    if (!aktifDizi || !aktifDizi.sezonlar || !aktifSezonKey) return;
    const eps = aktifDizi.sezonlar[aktifSezonKey] || [];
    const indirilenYollar = eps.filter(e => e.indirildi && e.tam_yol).map(e => e.tam_yol);
    if (indirilenYollar.length === 0) return;

    silmeOnayModaliAc(
        "sezon",
        indirilenYollar,
        `${aktifDizi.baslik} • ${aktifSezonKey} Silinsin mi?`,
        `Bu sezona ait indirilmiş ${indirilenYollar.length} bölüm videosu ve tüm yan altyazı dosyaları (.srt, .vtt, .dubtitle.vtt) diskten kalıcı olarak silinecek.`
    );
}

function bolumSilOnayAc(ep, ev) {
    if (ev) ev.stopPropagation();
    if (!ep || !ep.tam_yol) return;
    const diziAdi = (aktifDizi ? aktifDizi.baslik : ep.dizi_adi) || "Yapım";
    silmeOnayModaliAc(
        "bolum",
        [ep.tam_yol],
        `${diziAdi} • ${ep.etiket} Silinsin mi?`,
        `"${ep.baslik}" bölüm videosu ve bu bölüme ait tüm yan altyazı dosyaları (.srt, .vtt, .dubtitle.vtt) diskten kalıcı olarak silinecek.`
    );
}

async function silmeIsleminiOnayla() {
    if (!bekleyenSilmeIslemi) return;
    const islem = bekleyenSilmeIslemi;
    const btn = document.getElementById("btnConfirmDeleteExec");
    btn.disabled = true;
    btn.innerText = "Siliniyor...";

    try {
        let res = null;
        if (islem.tip === "bolum") {
            res = await pywebview.api.bolum_sil(islem.yollar[0]);
        } else {
            res = await pywebview.api.sezon_sil(islem.yollar);
        }
        silmeOnayModaliKapat();

        if (res && res.durum === "basarili") {
            hudGoster(islem.tip === "sezon" ? "✓ Sezon ve bağlı altyazılar diskten silindi" : "✓ Bölüm ve bağlı altyazılar diskten silindi");
            if (res.veri) {
                const oncekiSezon = aktifSezonKey;
                const oncekiDiziId = aktifDizi ? aktifDizi.id : null;
                const oncekiDiziBaslik = aktifDizi ? aktifDizi.baslik : null;
                const oncekiYerelAd = aktifDizi ? aktifDizi.yerel_eslesme_adi : null;

                veriyiIsle(res.veri);

                if (aktifSekme === "detail" && oncekiDiziBaslik) {
                    const guncelDizi = (res.veri.diziler || []).find(
                        d => d.id === oncekiDiziId || d.baslik === oncekiDiziBaslik || (oncekiYerelAd && d.yerel_eslesme_adi === oncekiYerelAd)
                    );
                    if (guncelDizi && guncelDizi.sezonlar && Object.keys(guncelDizi.sezonlar).length > 0) {
                        aktifDizi = guncelDizi;
                        document.getElementById("dEpTotalTag").innerText = `${guncelDizi.toplam_sezon || Object.keys(guncelDizi.sezonlar).length} Sezon`;
                        sezonSekmeleriniOlustur(guncelDizi.sezonlar);
                        if (oncekiSezon && guncelDizi.sezonlar[oncekiSezon]) {
                            aktifSezonKey = oncekiSezon;
                            document.querySelectorAll(".season-tab-btn").forEach(b => {
                                b.classList.toggle("active", b.innerText === aktifSezonKey);
                            });
                            const sBtn = document.getElementById("btnDownloadSeason");
                            if (sBtn) sBtn.innerText = `⬇ ${aktifSezonKey}'i İndir (1080p)`;
                            sezonBolumleriniCiz();
                        }
                    } else if (aktifDizi && aktifDizi.sezonlar) {
                        // Eğer dizinin tüm yerel dosyaları silindiyse ilgili bölümleri indirildi=false olarak güncelle
                        const silinenSet = new Set(islem.yollar);
                        for (let sK of Object.keys(aktifDizi.sezonlar)) {
                            for (let eObj of aktifDizi.sezonlar[sK]) {
                                if (eObj.tam_yol && silinenSet.has(eObj.tam_yol)) {
                                    eObj.indirildi = false;
                                    eObj.tam_yol = null;
                                    eObj.yuzde = 0;
                                }
                            }
                        }
                        sezonBolumleriniCiz();
                    }
                }
            }
        } else {
            hudGoster((res && res.mesaj) || "Silme işlemi sırasında hata oluştu.");
        }
    } catch (e) {
        silmeOnayModaliKapat();
        hudGoster("Silme işlemi tamamlanamadı.");
    }
}

function sezonBolumleriniCiz() {
    const grid = document.getElementById("episodeRows");
    grid.innerHTML = "";
    const eps = (aktifDizi.sezonlar && aktifDizi.sezonlar[aktifSezonKey]) || [];
    const delSeasonBtn = document.getElementById("btnDeleteSeason");
    const indirilenSayisi = eps.filter(e => e.indirildi && e.tam_yol).length;
    if (delSeasonBtn) {
        if (indirilenSayisi > 0) {
            delSeasonBtn.style.display = "inline-flex";
            delSeasonBtn.innerText = `🗑 ${aktifSezonKey}'i Sil (${indirilenSayisi})`;
        } else {
            delSeasonBtn.style.display = "none";
        }
    }
    
    if (eps.length === 0) {
        grid.innerHTML = "<div class='empty-text'>Bu sezonda bölüm bulunamadı.</div>";
        return;
    }

    eps.forEach(ep => {
        let card = document.createElement("div");
        card.className = "episode-card";
        
        if (ep.indirildi && ep.tam_yol) {
            card.onclick = () => videoOynat(ep);
        } else {
            card.onclick = () => {
                magnetIndirBaslat(aktifDizi.id, 'series', ep.sezon, ep.bolum, `${aktifDizi.baslik} S${ep.sezon} ${ep.etiket}`);
            };
        }

        const fallbackImg = aktifDizi.arkaplan || aktifDizi.afis || 'https://images.unsplash.com/photo-1574375927938-d5a98e8ffe85?w=600&auto=format&fit=crop&q=60';
        const thumbSrc = (ep.afis && ep.afis.startsWith('http')) ? ep.afis : fallbackImg;

        let statusPill = ep.indirildi 
            ? `<span class="ep-downloaded-pill">İndirildi ✓</span>`
            : `<span class="ep-online-pill">1080p Magnet ⬇</span>`;

        let deleteBtnHtml = (ep.indirildi && ep.tam_yol)
            ? `<button class="btn-ep-delete" title="Bölümü ve altyazılarını diskten sil">🗑</button>`
            : ``;

        card.innerHTML = `
            <div class="ep-thumb-wrap">
                <img src="${thumbSrc}" onerror="this.onerror=null; this.src='${fallbackImg}';">
                <div class="ep-thumb-play">${ep.indirildi ? '▶' : '⬇'}</div>
            </div>
            <div class="ep-info-wrap">
                <div class="ep-meta-tag-line">
                    <span class="ep-number-tag">${ep.etiket}</span>
                    <div class="ep-meta-right">
                        ${statusPill}
                        ${deleteBtnHtml}
                    </div>
                </div>
                <div class="ep-card-title">${ep.baslik}</div>
                ${ep.yuzde > 0 ? `<div class="ep-card-prog"><div class="ep-card-prog-fill" style="width:${ep.yuzde}%"></div></div>` : ''}
            </div>
        `;
        const delBtn = card.querySelector(".btn-ep-delete");
        if (delBtn) {
            delBtn.onclick = (ev) => bolumSilOnayAc(ep, ev);
        }
        grid.appendChild(card);
    });
}

function ilkBolumuOynat() {
    if (aktifDizi && aktifDizi.sezonlar) {
        for (let sKey of Object.keys(aktifDizi.sezonlar)) {
            for (let ep of aktifDizi.sezonlar[sKey]) {
                if (ep.indirildi && ep.tam_yol) {
                    videoOynat(ep);
                    return;
                }
            }
        }
        
        const firstKey = Object.keys(aktifDizi.sezonlar)[0];
        if (firstKey && aktifDizi.sezonlar[firstKey].length > 0) {
            const firstEp = aktifDizi.sezonlar[firstKey][0];
            magnetIndirBaslat(aktifDizi.id, 'series', firstEp.sezon, firstEp.bolum, `${aktifDizi.baslik} S${firstEp.sezon} ${firstEp.etiket}`);
            return;
        }
    }
    
    if (aktifDizi && aktifDizi.type === "movie") {
        magnetIndirBaslat(aktifDizi.id, 'movie', null, null, aktifDizi.baslik);
    }
}

function ayarlarModaliAc() { document.getElementById("settingsModal").style.display = "flex"; }
function ayarlarModaliKapat() { document.getElementById("settingsModal").style.display = "none"; }

async function ayarlardanKlasorSec() {
    const res = await pywebview.api.klasor_sec();
    if (res && res.durum !== "iptal") {
        veriyiIsle(res);
        ayarlarModaliKapat();
    }
}

async function ayarlardanTorrentIstemciSec() {
    const res = await pywebview.api.torrent_istemci_sec();
    if (res && res.durum === "basarili") {
        document.getElementById("torrentClientPathText").innerText = res.yol;
        hudGoster("Torrent İstemcisi Başarıyla Kaydedildi ✓");
    }
}

function ayarGuncelle(key, val) {
    kullaniciAyarlar[key] = val;
    pywebview.api.ayar_kaydet(key, val);
    ayarlariUygula();
}

function renkSec(hex, el) {
    document.querySelectorAll(".color-opt").forEach(c => c.classList.remove("active"));
    el.classList.add("active");
    ayarGuncelle("sub_color", hex);
}

function ayarlariUygula() {
    const size = (kullaniciAyarlar.sub_size || "26") + "px";
    const color = kullaniciAyarlar.sub_color || "#ffffff";
    const bgOp = kullaniciAyarlar.sub_bg_opacity || "0.0";
    document.documentElement.style.setProperty('--sub-size', size);
    document.documentElement.style.setProperty('--sub-color', color);
    document.documentElement.style.setProperty('--sub-bg-op', bgOp);

    document.getElementById("setSubSize").value = parseInt(size);
    document.getElementById("labelSubSize").innerText = size;
    document.getElementById("setSubBg").value = parseFloat(bgOp);
    document.getElementById("labelSubBg").innerText = Math.round(parseFloat(bgOp) * 100);

    const prev = document.getElementById("subPreviewText");
    if (prev) {
        prev.style.fontSize = size;
        prev.style.color = color;
        if (prev.parentElement) prev.parentElement.style.backgroundColor = `rgba(0,0,0, ${bgOp})`;
    }
}

function guncellemeBildiriminiKapat() {
    const banner = document.getElementById("updateBanner");
    if (banner) banner.style.display = "none";
}

function guncellemeBildiriminiGoster(upRes) {
    if (!upRes || !upRes.var) return;
    bulunanGuncelleme = upRes;
    const navDot = document.getElementById("updateNavDot");
    if (navDot) navDot.style.display = "block";

    const txt = document.getElementById("updateStatusText");
    if (txt) {
        txt.innerHTML = `<b style="color:#00e699;">Yeni Sürüm Mevcut: ${upRes.yeni_surum}</b>`;
    }
    const modalBtn = document.getElementById("btnUpdateAction");
    if (modalBtn) modalBtn.innerText = "Güncellemeyi Kur";

    const banner = document.getElementById("updateBanner");
    const bTitle = document.getElementById("updateBannerTitle");
    const bNotes = document.getElementById("updateBannerNotes");
    if (bTitle) bTitle.innerText = `Noctis ${upRes.yeni_surum} yayınlandı!`;
    if (bNotes) bNotes.innerText = (upRes.notlar || "Yeni güncellemeler ve iyileştirmeler hazır.").replace(/\s+/g, " ").trim();
    if (banner) banner.style.display = "flex";
}

async function guncellemeyiKur() {
    if (!bulunanGuncelleme) return;
    const bannerBtn = document.getElementById("btnBannerInstall");
    const modalBtn = document.getElementById("btnUpdateAction");
    const txt = document.getElementById("updateStatusText");
    if (bannerBtn) {
        bannerBtn.disabled = true;
        bannerBtn.innerText = "İndiriliyor...";
    }
    if (modalBtn) {
        modalBtn.disabled = true;
        modalBtn.innerText = "İndiriliyor...";
    }
    if (txt) txt.innerText = "Güncelleme indiriliyor, Noctis hazırlanıyor...";

    try {
        const sonuc = await pywebview.api.guncellemeyi_baslat(
            bulunanGuncelleme.asset_url || "",
            bulunanGuncelleme.release_url || ""
        );
        if (sonuc && sonuc.durum === "tarayici_acildi") {
            if (txt) txt.innerText = sonuc.mesaj || "Sürüm sayfası tarayıcıda açıldı.";
            hudGoster("Sürüm sayfası tarayıcıda açıldı.");
            if (bannerBtn) {
                bannerBtn.disabled = false;
                bannerBtn.innerText = "Güncellemeyi Kur";
            }
            if (modalBtn) {
                modalBtn.disabled = false;
                modalBtn.innerText = "Güncellemeyi Kur";
            }
        } else if (sonuc && sonuc.durum === "baslatildi") {
            if (txt) txt.innerText = sonuc.mesaj || "Güncelleme kuruluyor, yeniden başlatılıyor...";
        } else {
            if (txt) txt.innerText = (sonuc && sonuc.mesaj) || "Güncelleme başlatılamadı.";
            if (bannerBtn) {
                bannerBtn.disabled = false;
                bannerBtn.innerText = "Güncellemeyi Kur";
            }
            if (modalBtn) {
                modalBtn.disabled = false;
                modalBtn.innerText = "Güncellemeyi Kur";
            }
        }
    } catch (e) {
        if (bannerBtn) {
            bannerBtn.disabled = false;
            bannerBtn.innerText = "Güncellemeyi Kur";
        }
        if (modalBtn) {
            modalBtn.disabled = false;
            modalBtn.innerText = "Güncellemeyi Kur";
        }
    }
}

async function manuelGuncellemeKontrol() {
    const btn = document.getElementById("btnUpdateAction");
    const txt = document.getElementById("updateStatusText");
    
    if (bulunanGuncelleme) {
        await guncellemeyiKur();
        return;
    }

    btn.innerText = "Denetleniyor...";
    btn.disabled = true;
    const res = await pywebview.api.guncelleme_denetle();
    btn.disabled = false;

    if (res && res.var) {
        guncellemeBildiriminiGoster(res);
    } else {
        txt.innerText = "Uygulamanız en güncel sürümde (v" + ((appVerisi && appVerisi.mevcut_surum) ? appVerisi.mevcut_surum.replace(/^v/i, "") : "2.2.0") + ").";
        btn.innerText = "Tekrar Denetle";
    }
}


function hudGoster(metin) {
    const hud = document.getElementById("hudToast");
    if (!hud) return;
    hud.innerText = metin;
    hud.style.opacity = "1";
    clearTimeout(hudTimer);
    hudTimer = setTimeout(() => { hud.style.opacity = "0"; }, 2400);
}

window.addEventListener('keydown', (e) => {
    if (e.code === "Escape") {
        silmeOnayModaliKapat();
        ayarlarModaliKapat();
        if (document.getElementById("view-detail").classList.contains("active")) {
            detaySayfasindanCik();
        } else if (document.getElementById("view-search").classList.contains("active")) {
            aramayiTemizle();
        }
    }
});

window.addEventListener('pywebviewready', async () => {
    const res = await pywebview.api.baslangic_kontrol();
    if (res && res.ayarlar) {
        kullaniciAyarlar = res.ayarlar;
        ayarlariUygula();
    }
    veriyiIsle(res);
    if (res && res.mevcut_surum) {
        const txt = document.getElementById("updateStatusText");
        if (txt && !bulunanGuncelleme) {
            txt.innerText = "Sürüm: v" + String(res.mevcut_surum).replace(/^v/i, "") + " (Güncel)";
        }
    }

    pywebview.api.guncelleme_denetle().then(upRes => {
        if (upRes && upRes.var) {
            guncellemeBildiriminiGoster(upRes);
        }
    }).catch(() => {});
});

window.arkaPlanKutuphaneYenile = async function() {
    if (kutuphaneYenileniyor) return;
    try {
        const res = await pywebview.api.kutuphane_yenile(false);
        if (res && res.durum !== "hata" && res.durum !== "klasor_yok") {
            veriyiIsle(res);
            if (aktifSekme === 'detail' && aktifDizi && aktifDizi.yerel) {
                const guncelDizi = (res.diziler || []).find(d => d.id === aktifDizi.id || d.baslik === aktifDizi.baslik || d.yerel_eslesme_adi === aktifDizi.yerel_eslesme_adi);
                if (guncelDizi) {
                    aktifDizi = guncelDizi;
                    if (guncelDizi.sezonlar && Object.keys(guncelDizi.sezonlar).length > 0) {
                        sezonSekmeleriniOlustur(guncelDizi.sezonlar);
                    }
                } else {
                    detaySayfasindanCik();
                }
            }
        }
    } catch (e) {}
};

function veriyiIsle(res) {
    if (!res || res.durum === "hata") return;
    appVerisi = res;
    netflixVitriniOlustur();
}

function nowPlayingBarGoster(baslik, baslangicSn, toplamSn) {
    const bar = document.getElementById("nowPlayingBar");
    if (!bar) return;
    document.getElementById("npTitle").innerText = baslik || "Oynatılıyor";
    const s = Number(baslangicSn || 0);
    const t = Number(toplamSn || 0);
    document.getElementById("npTime").innerText = `${formatTime(s)} / ${formatTime(t > 1 ? t : 0)}`;
    document.getElementById("npProgressFill").style.width = (t > 1 ? Math.min(100, (s / t) * 100) : 0) + "%";
    const introBtn = document.getElementById("npSkipIntroBtn");
    if (introBtn) introBtn.style.display = "none";
    const dot = document.getElementById("npLiveDot");
    if (dot) dot.classList.remove("paused");
    bar.style.display = "block";
}

function nowPlayingBarGizle() {
    const bar = document.getElementById("nowPlayingBar");
    if (bar) bar.style.display = "none";
    const introBtn = document.getElementById("npSkipIntroBtn");
    if (introBtn) introBtn.style.display = "none";
}

function mpvYoklamaDurdur() {
    if (mpvPollTimer) {
        clearInterval(mpvPollTimer);
        mpvPollTimer = null;
    }
}

async function mpvDurumYokla() {
    if (!window.pywebview || !pywebview.api || !pywebview.api.mpv_durum_getir) return;
    try {
        const st = await pywebview.api.mpv_durum_getir();
        if (!st || !st.aktif) {
            const oncedenAktifti = mpvOynatmaAktif;
            mpvOynatmaAktif = false;
            aktifBolum = null;
            mpvYoklamaDurdur();
            nowPlayingBarGizle();
            if (oncedenAktifti) {
                devamEdenlerSeridiniCiz();
                if (aktifSekme === 'detail' && aktifDizi && aktifDizi.sezonlar && Object.keys(aktifDizi.sezonlar).length > 0) {
                    sezonBolumleriniCiz();
                }
                pywebview.api.kutuphane_yenile(false).then(res => {
                    if (res && res.durum !== "hata" && res.durum !== "klasor_yok") {
                        veriyiIsle(res);
                        if (aktifSekme === 'detail' && aktifDizi) {
                            const guncelDizi = (res.diziler || []).find(d => d.id === aktifDizi.id || d.baslik === aktifDizi.baslik || d.yerel_eslesme_adi === aktifDizi.yerel_eslesme_adi);
                            if (guncelDizi) {
                                aktifDizi = guncelDizi;
                                if (guncelDizi.sezonlar && Object.keys(guncelDizi.sezonlar).length > 0) {
                                    sezonBolumleriniCiz();
                                }
                            }
                        }
                    }
                }).catch(() => {});
            }
            return;
        }

        mpvOynatmaAktif = true;
        const pos = Number(st.time_pos || 0);
        const dur = Number(st.duration || 0);
        document.getElementById("npTitle").innerText = st.baslik || "Oynatılıyor";
        document.getElementById("npTime").innerText = `${formatTime(pos)} / ${formatTime(dur > 1 ? dur : 0)}`;
        document.getElementById("npProgressFill").style.width = (dur > 1 ? Math.min(100, (pos / dur) * 100) : 0) + "%";

        const dot = document.getElementById("npLiveDot");
        if (dot) dot.classList.toggle("paused", Boolean(st.paused));

        const introBtn = document.getElementById("npSkipIntroBtn");
        if (introBtn) introBtn.style.display = st.in_intro ? "inline-flex" : "none";

        const syncBtn = document.getElementById("npSyncSubBtn");
        if (syncBtn && !syncBtn.dataset.manualBusy) {
            syncBtn.disabled = Boolean(st.sync_running);
            syncBtn.innerText = st.sync_running ? "Senkronlanıyor..." : "Altyazıyı Senkronla";
        }

        if (aktifBolum && st.tam_yol && aktifBolum.tam_yol === st.tam_yol && pos > 0) {
            yerelIlerlemeyiAnindaYansit(aktifBolum, pos, dur > 1 ? dur : aktifBolum.toplam);
        }
    } catch (e) {}
}

async function videoOynat(ep) {
    if (!ep || !ep.tam_yol) {
        hudGoster("Bu içerik henüz indirilmemiş.");
        return;
    }
    const diziBaslik = ep.dizi_adi || (aktifDizi ? aktifDizi.baslik : "");
    const titleHeader = diziBaslik
        ? (ep.etiket ? `${diziBaslik} • ${ep.etiket}${ep.baslik ? ' - ' + ep.baslik : ''}` : diziBaslik)
        : (ep.baslik || 'Film');

    const epImdbId = (ep && ep.stremio_id && String(ep.stremio_id).startsWith("tt"))
        ? String(ep.stremio_id).split(":")[0]
        : (aktifDizi && aktifDizi.id && String(aktifDizi.id).startsWith("tt") ? String(aktifDizi.id) : null);

    const payload = {
        tam_yol: ep.tam_yol,
        baslik: titleHeader,
        yapim_key: yapimAnahtariOlustur(ep),
        icerik_key: icerikAnahtariOlustur(ep),
        imdb_id: epImdbId,
        sezon: (ep && ep.sezon !== undefined && ep.sezon !== null) ? ep.sezon : null,
        bolum: (ep && ep.bolum !== undefined && ep.bolum !== null) ? ep.bolum : null,
        item_type: (ep && ep.type) ? ep.type : (aktifDizi && aktifDizi.type ? aktifDizi.type : "series"),
        kaldigi: Number(ep.kaldigi || 0),
        toplam: Number(ep.toplam || 0),
    };

    try {
        const res = await pywebview.api.mpv_oynat(payload);
        if (!res || res.durum !== "basarili") {
            hudGoster((res && res.mesaj) || "mpv oynatıcı başlatılamadı (brew install mpv).");
            return;
        }
        aktifBolum = ep;
        aktifYapimKey = payload.yapim_key;
        mpvOynatmaAktif = true;
        nowPlayingBarGoster(titleHeader, res.baslangic_sn || ep.kaldigi || 0, ep.toplam || 0);
        mpvYoklamaDurdur();
        mpvPollTimer = setInterval(mpvDurumYokla, 1000);
        setTimeout(mpvDurumYokla, 250);
    } catch (e) {
        hudGoster("mpv başlatılırken hata oluştu.");
    }
}

async function mpvIntroyuAtla() {
    try {
        const res = await pywebview.api.mpv_introyu_atla();
        if (res && res.durum === "tamam") {
            const introBtn = document.getElementById("npSkipIntroBtn");
            if (introBtn) introBtn.style.display = "none";
            hudGoster("İntro atlandı ⏭");
            mpvDurumYokla();
        } else if (res && res.mesaj) {
            hudGoster(res.mesaj);
        }
    } catch (e) {
        hudGoster("İntro atlanamadı.");
    }
}

async function mpvAltyaziSenkronla() {
    const btn = document.getElementById("npSyncSubBtn");
    const noSplitEl = document.getElementById("npNoSplitToggle");
    const noSplit = Boolean(noSplitEl && noSplitEl.checked);
    if (btn) {
        btn.dataset.manualBusy = "1";
        btn.disabled = true;
        btn.innerText = "Senkronlanıyor...";
    }
    hudGoster("Altyazı alass ile senkronlanıyor...");

    try {
        const res = await pywebview.api.mpv_altyazi_senkronla(noSplit);
        if (res && res.durum === "tamam") {
            const refEtiket = res.referans === "gomulu_srt" ? "gömülü altyazı referansıyla" : "ses iziyle";
            hudGoster(`✓ Altyazı ${refEtiket} senkronlandı (${res.motor || "alass"})`);
        } else {
            hudGoster((res && res.mesaj) || "Altyazı senkronlanamadı.");
        }
    } catch (e) {
        hudGoster("Altyazı senkronizasyonu sırasında hata oluştu.");
    } finally {
        if (btn) {
            delete btn.dataset.manualBusy;
            btn.disabled = false;
            btn.innerText = "Altyazıyı Senkronla";
        }
    }
}

async function mpvOynatmayiDurdur() {
    try {
        await pywebview.api.mpv_durdur();
    } catch (e) {}
    await mpvDurumYokla();
    if (mpvOynatmaAktif) {
        mpvOynatmaAktif = false;
        aktifBolum = null;
        mpvYoklamaDurdur();
        nowPlayingBarGizle();
        devamEdenlerSeridiniCiz();
        if (aktifSekme === 'detail' && aktifDizi && aktifDizi.sezonlar && Object.keys(aktifDizi.sezonlar).length > 0) {
            sezonBolumleriniCiz();
        }
    }
}
