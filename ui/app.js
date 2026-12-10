let appVerisi = null;
let aktifDizi = null;
let aktifBolum = null;
let aktifSezonKey = null;
let heroIcerik = null;
let oncekiSekme = 'home';
let aktifSekme = 'home';
let searchTimeout = null;
let saveTimer = null;
let mouseTimer = null;
let hudTimer = null;
let seekDebounceTimer = null;
let hizlar = [1.0, 1.25, 1.5, 2.0, 0.75];
let hizIndex = 0;
let altyaziAktif = true;
let aktifCues = [];
let aktifVideoCues = { intro_start: null, intro_end: null, credits_start: null };
let kullaniciAyarlar = {};
let izlemeListesiMap = new Set();

let aktifAudioTracks = [];
let aktifAudioIdx = 0;
let aktifSubtitleTracks = [];
let aktifSubtitleId = "off";
let subPollTimer = null;
let kullaniciAltyaziSecti = false;
let aktifYapimKey = null;
let aktifYapimAyarlari = {};
let kayitliAltyaziUygulandi = false;
let altyaziSenkronCalisiyor = false;
let sonPeriyodikKayitMs = 0;
let whisperUretimSuruyor = false;
let countdownRemaining = 10;
let countdownInterval = null;
let countdownCanceled = false;

let isTranscoding = true;
let transcodeOffset = 0;
let transcodeDuration = 0;
let isSeekingTranscode = false;
let hedefSarmaZamani = 0;
let aktifHlsSessionId = null;
let aktifHlsInstance = null;
let bekleyenBaslangicSeek = 0;
let seekStallTimer = null;
let seekStallVfcId = null;
let seekNudgeSayaci = 0;
let bulunanGuncelleme = null;

// WebGL Gerçek Zamanlı Görüntü İyileştirme (Anime4K & Sinema CAS) Durumu
let aktifUpscaleModu = "cas"; // "off" | "anime4k" | "cas"
let glCtx = null;
let glProgram = null;
let glTexture = null;
let glAnimFrameId = null;
let glVideoFrameId = null;
let glSonVideoW = 0;
let glSonVideoH = 0;
let glSonWinW = 0;
let glSonWinH = 0;
let glUniforms = {};

const playerView = document.getElementById("playerView");
const videoElement = document.getElementById("videoElement");
const upscaleCanvas = document.getElementById("webglUpscaleCanvas");
const subOverlay = document.getElementById("customSubtitleOverlay");

// HTML5 <video> hata dinleyicisi: hataları sessizce yutmak yerine Python terminaline loglar
videoElement.addEventListener('error', () => {
    const err = videoElement.error;
    const code = err ? err.code : -1;
    const msg = (err && err.message) ? err.message : "Bilinmeyen HTML5 video hatası";
    const currentSrc = videoElement.currentSrc || videoElement.getAttribute('src') || "";
    if (!currentSrc) return;
    if (window.pywebview && pywebview.api && pywebview.api.oynatici_hata_logla) {
        pywebview.api.oynatici_hata_logla(code, msg, currentSrc);
    }
});

function textTracksSenkronizeEt() {
    try {
        if (videoElement.textTracks && videoElement.textTracks.length > 0) {
            for (let i = 0; i < videoElement.textTracks.length; i++) {
                const tt = videoElement.textTracks[i];
                if (tt.mode === "showing") {
                    tt.mode = "hidden";
                    tt.mode = "showing";
                }
            }
        }
    } catch (e) {}
}

function altyaziVeZamanGuncelle() {
    if (!aktifBolum) return;
    const suan = getSuanZaman();
    const toplam = getToplamZaman();

    document.getElementById("timeCurrent").innerText = formatTime(suan);
    document.getElementById("timelineFill").style.width = (toplam > 0 ? Math.min(100, (suan / toplam * 100)) : 0) + "%";

    if (altyaziAktif && aktifCues.length > 0) {
        const aktifCue = aktifCues.find(c => suan >= c.start && suan <= c.end);
        if (aktifCue && aktifCue.text) {
            if (subOverlay.innerHTML !== aktifCue.text) {
                subOverlay.innerHTML = aktifCue.text;
            }
            subOverlay.style.display = "block";
        } else {
            subOverlay.style.display = "none";
        }
    } else {
        subOverlay.style.display = "none";
    }
}

function altyaziFarkiBicimle(ofsetSn) {
    const val = Math.round((Number(ofsetSn) || 0) * 10) / 10;
    if (Math.abs(val) < 0.05) return "0.0s";
    return (val > 0 ? "+" : "") + val.toFixed(1) + "s";
}

async function altyaziyiSeseSenkronla() {
    if (!aktifBolum || !aktifBolum.tam_yol || !altyaziAktif || !aktifSubtitleId || aktifSubtitleId === "off") {
        hudGoster("Önce bir altyazı izi seçin.");
        return;
    }
    if (altyaziSenkronCalisiyor) return;

    const epToken = aktifEpisodeToken;
    const hedefYol = aktifBolum.tam_yol;
    const hedefSubId = aktifSubtitleId;
    altyaziSenkronCalisiyor = true;
    const sMenu = document.getElementById("subPopupMenu");
    if (sMenu && sMenu.style.display === "flex") altyaziMenusunuCiz();
    hudGoster("Ses izi analiz edilip altyazı senkronlanıyor...");

    try {
        const res = await pywebview.api.altyazi_sese_senkronla(hedefYol, hedefSubId);
        if (epToken !== aktifEpisodeToken || !aktifBolum || aktifBolum.tam_yol !== hedefYol) return;

        if (res && res.durum === "tamam") {
            const st = (aktifSubtitleTracks || []).find(t => t.id === hedefSubId);
            if (st) {
                if (res.vtt_url) st.vtt_url = res.vtt_url;
                st.synced = true;
            }
            if (res.metin) {
                aktifCues = parseSubtitleToCues(res.metin);
            } else if (res.vtt_url) {
                const resp = await fetch(res.vtt_url);
                if (resp.ok) {
                    aktifCues = parseSubtitleToCues(await resp.text());
                }
            }
            videoTrackleriniSenkronizeEt(aktifSubtitleTracks);
            textTracksSenkronizeEt();
            altyaziVeZamanGuncelle();
            altyaziButonEtiketiniGuncelle();
            const farkMetin = altyaziFarkiBicimle(res.ofset || 0);
            hudGoster(`Altyazı sese oturtuldu: ${farkMetin}`);
        } else {
            hudGoster((res && res.mesaj) || "Altyazı sese oturtulamadı.");
        }
    } catch (e) {
        hudGoster("Ses senkronizasyonu sırasında hata oluştu.");
    } finally {
        altyaziSenkronCalisiyor = false;
        const m = document.getElementById("subPopupMenu");
        if (m && m.style.display === "flex") altyaziMenusunuCiz();
    }
}

async function altyaziSenkronSifirla() {
    if (!aktifBolum || !aktifBolum.tam_yol || !altyaziAktif || !aktifSubtitleId || aktifSubtitleId === "off") {
        return;
    }
    if (altyaziSenkronCalisiyor) return;

    const epToken = aktifEpisodeToken;
    const hedefYol = aktifBolum.tam_yol;
    const hedefSubId = aktifSubtitleId;
    altyaziSenkronCalisiyor = true;
    const sMenu = document.getElementById("subPopupMenu");
    if (sMenu && sMenu.style.display === "flex") altyaziMenusunuCiz();

    try {
        const res = await pywebview.api.altyazi_senkron_sifirla(hedefYol, hedefSubId);
        if (epToken !== aktifEpisodeToken || !aktifBolum || aktifBolum.tam_yol !== hedefYol) return;

        if (res && res.durum === "tamam") {
            const st = (aktifSubtitleTracks || []).find(t => t.id === hedefSubId);
            if (st) {
                if (res.vtt_url) st.vtt_url = res.vtt_url;
                st.synced = false;
            }
            if (res.metin) {
                aktifCues = parseSubtitleToCues(res.metin);
            } else if (res.vtt_url) {
                const resp = await fetch(res.vtt_url);
                if (resp.ok) {
                    aktifCues = parseSubtitleToCues(await resp.text());
                }
            }
            videoTrackleriniSenkronizeEt(aktifSubtitleTracks);
            textTracksSenkronizeEt();
            altyaziVeZamanGuncelle();
            altyaziButonEtiketiniGuncelle();
            hudGoster("Altyazı orijinal zamana döndürüldü");
        } else {
            hudGoster((res && res.mesaj) || "Altyazı sıfırlanamadı.");
        }
    } catch (e) {
        hudGoster("Altyazı sıfırlama hatası.");
    } finally {
        altyaziSenkronCalisiyor = false;
        const m = document.getElementById("subPopupMenu");
        if (m && m.style.display === "flex") altyaziMenusunuCiz();
    }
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

function hlsOynaticiTemizle() {
    if (aktifHlsInstance) {
        try { aktifHlsInstance.destroy(); } catch (e) {}
        aktifHlsInstance = null;
    }
}

function hlsKaynaginiBagla(url) {
    hlsOynaticiTemizle();
    if (!url) return;
    // macOS WKWebView / Safari üzerinde yerleşik Apple HLS motorunu hls.js'e tercih et
    const nativeDestek = videoElement && typeof videoElement.canPlayType === "function"
        ? videoElement.canPlayType("application/vnd.apple.mpegurl")
        : "";
    if (nativeDestek) {
        videoElement.src = url;
        videoElement.load();
        return;
    }
    if (window.Hls && typeof window.Hls.isSupported === "function" && window.Hls.isSupported()) {
        aktifHlsInstance = new window.Hls({ enableWorker: true, lowLatencyMode: false });
        aktifHlsInstance.loadSource(url);
        aktifHlsInstance.attachMedia(videoElement);
        return;
    }
    videoElement.src = url;
    videoElement.load();
}

function seekKareKorumasiIptal() {
    if (seekStallTimer) {
        clearTimeout(seekStallTimer);
        seekStallTimer = null;
    }
    if (seekStallVfcId !== null && typeof videoElement.cancelVideoFrameCallback === "function") {
        try { videoElement.cancelVideoFrameCallback(seekStallVfcId); } catch (e) {}
    }
    seekStallVfcId = null;
}

function seekKareKorumasiBaslat() {
    seekKareKorumasiIptal();
    if (!videoElement || videoElement.paused || !aktifBolum || playerView.style.display !== "block") return;

    const basT = Number(videoElement.currentTime || 0);
    const basFrames = (typeof videoElement.getVideoPlaybackQuality === "function" && videoElement.getVideoPlaybackQuality())
        ? Number(videoElement.getVideoPlaybackQuality().totalVideoFrames || 0)
        : null;
    let kareGeldi = false;

    if (typeof videoElement.requestVideoFrameCallback === "function") {
        try {
            seekStallVfcId = videoElement.requestVideoFrameCallback(() => {
                seekStallVfcId = null;
                kareGeldi = true;
            });
        } catch (e) {}
    }

    seekStallTimer = setTimeout(() => {
        seekStallTimer = null;
        if (!videoElement || videoElement.paused || videoElement.readyState < 2 || !aktifBolum || playerView.style.display !== "block") {
            return;
        }
        const simdiFrames = (basFrames !== null && typeof videoElement.getVideoPlaybackQuality === "function" && videoElement.getVideoPlaybackQuality())
            ? Number(videoElement.getVideoPlaybackQuality().totalVideoFrames || 0)
            : null;
        const zamanIlerledi = Number(videoElement.currentTime || 0) > basT + 0.12;
        const kareTakildi = (basFrames !== null && simdiFrames !== null)
            ? (!kareGeldi && simdiFrames <= basFrames)
            : (!kareGeldi && typeof videoElement.requestVideoFrameCallback === "function");

        if (zamanIlerledi && kareTakildi && seekNudgeSayaci < 2) {
            seekNudgeSayaci += 1;
            const maksT = (videoElement.duration && isFinite(videoElement.duration))
                ? Math.max(0, videoElement.duration - 0.1)
                : (Number(videoElement.currentTime || 0) + 0.05);
            try {
                videoElement.currentTime = Math.min(maksT, Number(videoElement.currentTime || 0) + 0.05);
            } catch (e) {}
        }
    }, 350);
}

function gecerliOynatmaBilgisiAl() {
    if (!aktifBolum || !aktifBolum.tam_yol) return null;
    if (bekleyenBaslangicSeek > 1.0) return null;
    const rawCurrent = videoElement ? videoElement.currentTime : NaN;
    const suan = getSuanZaman();
    if (isNaN(suan) || !isFinite(suan) || suan <= 0) return null;
    if (!isSeekingTranscode && (isNaN(rawCurrent) || !isFinite(rawCurrent) || rawCurrent <= 0)) {
        return null;
    }
    const rawDur = videoElement ? videoElement.duration : NaN;
    const toplam = (isFinite(rawDur) && rawDur > 5) ? Math.max(rawDur, getToplamZaman()) : getToplamZaman();
    return {
        dosya_yolu: aktifBolum.tam_yol,
        suan: suan,
        toplam: (isFinite(toplam) && toplam > 0) ? toplam : 1,
        icerik_key: icerikAnahtariOlustur(aktifBolum)
    };
}

window.aktifIlerlemeyiOku = function() {
    return gecerliOynatmaBilgisiAl();
};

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

async function ilerlemeyiAnindaKaydet(senkronBekle = false) {
    const bilgi = gecerliOynatmaBilgisiAl();
    if (!bilgi) return false;
    yerelIlerlemeyiAnindaYansit(aktifBolum, bilgi.suan, bilgi.toplam);
    sonPeriyodikKayitMs = Date.now();
    try {
        if (window.pywebview && pywebview.api && pywebview.api.ilerleme_kaydet) {
            const p = pywebview.api.ilerleme_kaydet(bilgi.dosya_yolu, bilgi.suan, bilgi.toplam, bilgi.icerik_key || "");
            if (senkronBekle) await p;
        }
    } catch (e) {}
    return true;
}

videoElement.addEventListener('timeupdate', () => {
    if (!isSeekingTranscode) {
        altyaziVeZamanGuncelle();
    }
});

function bekleyenBaslangicSeekUygula() {
    if (!(bekleyenBaslangicSeek > 0.2) || !aktifBolum) return false;
    if (videoElement.readyState < 1) return false;
    let seekReady = false;
    if (videoElement.seekable && videoElement.seekable.length > 0) {
        const seekEnd = videoElement.seekable.end(videoElement.seekable.length - 1);
        if (seekEnd + 0.5 >= bekleyenBaslangicSeek) seekReady = true;
    } else if (videoElement.duration && isFinite(videoElement.duration) && videoElement.duration + 0.5 >= bekleyenBaslangicSeek) {
        seekReady = true;
    }
    if (seekReady) {
        const hedefT = bekleyenBaslangicSeek;
        bekleyenBaslangicSeek = 0;
        try {
            videoElement.currentTime = hedefT;
            return true;
        } catch (e) {}
    }
    return false;
}

videoElement.addEventListener('progress', bekleyenBaslangicSeekUygula);
videoElement.addEventListener('durationchange', bekleyenBaslangicSeekUygula);
videoElement.addEventListener('canplay', bekleyenBaslangicSeekUygula);

videoElement.addEventListener('pause', () => {
    seekKareKorumasiIptal();
    if (aktifBolum && playerView.style.display === "block") {
        ilerlemeyiAnindaKaydet(true);
    }
});

// Oynatıcıda seeked olayı tetiklendiğinde aktif altyazıyı senkronize et ve ilerlemeyi anında kaydet
videoElement.addEventListener('seeked', () => {
    isSeekingTranscode = false;
    textTracksSenkronizeEt();
    altyaziVeZamanGuncelle();
    if (aktifUpscaleModu !== "off" && videoElement.paused) {
        webglTekKareCiz();
    }
    seekKareKorumasiBaslat();
    if (aktifBolum && playerView.style.display === "block") {
        ilerlemeyiAnindaKaydet(true);
    }
});

window.addEventListener('beforeunload', () => {
    if (aktifBolum && aktifBolum.tam_yol) {
        ilerlemeyiAnindaKaydet(false);
    }
});

function oynaticiKontrolGizlemePlanla() {
    playerView.classList.remove('hide-ui');
    clearTimeout(mouseTimer);
    mouseTimer = setTimeout(() => {
        if (playerView.style.display === "block" && !videoElement.paused && document.getElementById("playerDrawer").style.display !== "flex") {
            playerView.classList.add('hide-ui');
        }
    }, 2400);
}

playerView.addEventListener('mousemove', oynaticiKontrolGizlemePlanla);

function getSuanZaman() {
    if (isTranscoding) {
        if (isSeekingTranscode) return hedefSarmaZamani;
        return transcodeOffset + (videoElement.currentTime || 0);
    }
    return videoElement.currentTime || 0;
}

function getToplamZaman() {
    if (isTranscoding) return transcodeDuration || (aktifBolum ? aktifBolum.toplam : 1) || 1;
    return videoElement.duration || (aktifBolum ? aktifBolum.toplam : 1) || 1;
}

function togglePlayPause() {
    if (videoElement.paused) {
        videoElement.play().catch((err) => {
            if (window.pywebview && pywebview.api && pywebview.api.oynatici_hata_logla) {
                pywebview.api.oynatici_hata_logla("PLAY_REJECTED", String(err), videoElement.currentSrc || "");
            }
        });
        document.getElementById("playIcon").style.display = "none";
        document.getElementById("pauseIcon").style.display = "block";
    } else {
        videoElement.pause();
        document.getElementById("playIcon").style.display = "block";
        document.getElementById("pauseIcon").style.display = "none";
        playerView.classList.remove('hide-ui');
        ilerlemeyiAnindaKaydet(false);
    }
}

videoElement.addEventListener('click', togglePlayPause);

function zamanaGit(hedefZaman, forceRestart = false) {
    const toplam = getToplamZaman();
    hedefZaman = Math.max(0, Math.min(toplam > 1 ? toplam - 0.5 : toplam, hedefZaman));
    bekleyenBaslangicSeek = 0;
    seekNudgeSayaci = 0;

    if (isTranscoding) {
        hedefSarmaZamani = hedefZaman;
        // Eğer hedef saniye mevcut aktif HLS oturumunun halihazırda tamponlanmış (buffered/seekable) aralığındaysa
        // FFmpeg'i yeniden başlatmadan doğrudan videoElement.currentTime ile anında sar:
        if (!forceRestart && hedefZaman >= transcodeOffset) {
            const localTarget = hedefZaman - transcodeOffset;
            let kapsaniyor = false;
            if (videoElement.seekable && videoElement.seekable.length > 0) {
                const seekEnd = videoElement.seekable.end(videoElement.seekable.length - 1);
                if (localTarget <= seekEnd - 0.5) kapsaniyor = true;
            } else if (videoElement.duration && !isNaN(videoElement.duration) && isFinite(videoElement.duration)) {
                if (localTarget <= videoElement.duration - 0.5) kapsaniyor = true;
            }
            if (kapsaniyor) {
                isSeekingTranscode = false;
                videoElement.currentTime = localTarget;
                textTracksSenkronizeEt();
                altyaziVeZamanGuncelle();
                if (aktifBolum && aktifBolum.tam_yol) {
                    pywebview.api.ilerleme_kaydet(aktifBolum.tam_yol, hedefZaman, toplam, icerikAnahtariOlustur(aktifBolum));
                }
                return;
            }
        }

        isSeekingTranscode = true;
        altyaziVeZamanGuncelle();
        clearTimeout(seekDebounceTimer);
        seekDebounceTimer = setTimeout(async () => {
            if (!aktifBolum) return;
            const istekToken = ++aktifOynatmaToken;
            const mevcutHiz = hizlar[hizIndex] || 1.0;
            try {
                const hlsRes = await pywebview.api.hls_baslat(aktifBolum.dosya_rel, hedefZaman, aktifAudioIdx);
                if (istekToken !== aktifOynatmaToken) return;
                if (hlsRes && hlsRes.durum === "basarili" && hlsRes.url) {
                    const yeniOffset = typeof hlsRes.session_start_t === "number" ? hlsRes.session_start_t : hedefZaman;
                    const localSeek = typeof hlsRes.local_seek === "number" ? hlsRes.local_seek : Math.max(0, hedefZaman - yeniOffset);
                    transcodeOffset = yeniOffset;

                    // Eğer önbellekten aynı HLS oturumu döndüyse FFmpeg yeniden başlatılmadı demektir
                    if (hlsRes.cached && aktifHlsSessionId === hlsRes.session_id) {
                        let seekReady = false;
                        if (videoElement.seekable && videoElement.seekable.length > 0) {
                            const seekEnd = videoElement.seekable.end(videoElement.seekable.length - 1);
                            if (localSeek <= seekEnd) seekReady = true;
                        } else if (videoElement.duration && !isNaN(videoElement.duration) && isFinite(videoElement.duration)) {
                            if (localSeek <= videoElement.duration) seekReady = true;
                        }
                        if (seekReady) {
                            videoElement.currentTime = localSeek;
                            isSeekingTranscode = false;
                            videoTrackleriniSenkronizeEt(aktifSubtitleTracks);
                            textTracksSenkronizeEt();
                            altyaziVeZamanGuncelle();
                            if (videoElement.paused) {
                                videoElement.play().catch(()=>{});
                            }
                            return;
                        }
                    }

                    aktifHlsSessionId = hlsRes.session_id;
                    videoElement.pause();
                    videoElement.onloadedmetadata = () => {
                        if (istekToken !== aktifOynatmaToken) return;
                        if (localSeek > 0.2) {
                            try { videoElement.currentTime = localSeek; } catch (e) {}
                        }
                        videoElement.playbackRate = mevcutHiz;
                        isSeekingTranscode = false;
                        videoTrackleriniSenkronizeEt(aktifSubtitleTracks);
                        textTracksSenkronizeEt();
                        altyaziVeZamanGuncelle();
                        videoElement.play().then(() => {
                            document.getElementById("playIcon").style.display = "none";
                            document.getElementById("pauseIcon").style.display = "block";
                        }).catch((err) => {
                            if (window.pywebview && pywebview.api && pywebview.api.oynatici_hata_logla) {
                                pywebview.api.oynatici_hata_logla("SEEK_PLAY_ERR", String(err), hlsRes.url);
                            }
                        });
                    };
                    hlsKaynaginiBagla(hlsRes.url);
                } else {
                    isSeekingTranscode = false;
                }
            } catch (err) {
                isSeekingTranscode = false;
                if (window.pywebview && pywebview.api && pywebview.api.oynatici_hata_logla) {
                    pywebview.api.oynatici_hata_logla("HLS_SEEK_ERR", String(err), aktifBolum.dosya_rel);
                }
            }
        }, 140);
    } else {
        videoElement.currentTime = hedefZaman;
        textTracksSenkronizeEt();
        altyaziVeZamanGuncelle();
    }

    if (aktifBolum && aktifBolum.tam_yol) {
        pywebview.api.ilerleme_kaydet(aktifBolum.tam_yol, hedefZaman, toplam, icerikAnahtariOlustur(aktifBolum));
    }
}

const timeline = document.getElementById("timelineContainer");
timeline.addEventListener('click', (e) => {
    const toplam = getToplamZaman();
    if (!toplam) return;
    const rect = timeline.getBoundingClientRect();
    const pos = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
    zamanaGit(pos * toplam);
});

function formatTime(sec) {
    if (isNaN(sec) || sec < 0) return "00:00";
    let m = Math.floor(sec / 60);
    let s = Math.floor(sec % 60);
    return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
}

function sesAyarla(val) {
    const vol = parseFloat(val);
    videoElement.volume = vol;
    kullaniciAyarlar.player_volume = String(vol);
    pywebview.api.ayar_kaydet("player_volume", String(vol));
    hudGoster("Ses: %" + Math.round(vol * 100));
}

function toggleMute() {
    videoElement.muted = !videoElement.muted;
    hudGoster(videoElement.muted ? "Sessiz" : "Ses Açık");
}

videoElement.addEventListener('wheel', (e) => {
    e.preventDefault();
    let val = Math.max(0, Math.min(1, videoElement.volume + (e.deltaY < 0 ? 0.05 : -0.05)));
    videoElement.volume = val;
    document.getElementById("volSlider").value = val;
    kullaniciAyarlar.player_volume = String(val);
    pywebview.api.ayar_kaydet("player_volume", String(val));
    hudGoster("Ses: %" + Math.round(val * 100));
});

function tamEkranYap() { pywebview.api.tam_ekran_degistir(); }
videoElement.addEventListener('dblclick', tamEkranYap);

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
    }

    window.scrollTo({ top: 0, behavior: 'smooth' });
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
    const savedVol = parseFloat(kullaniciAyarlar.player_volume || "0.8");

    document.documentElement.style.setProperty('--sub-size', size);
    document.documentElement.style.setProperty('--sub-color', color);
    document.documentElement.style.setProperty('--sub-bg-op', bgOp);

    document.getElementById("setSubSize").value = parseInt(size);
    document.getElementById("labelSubSize").innerText = size;
    document.getElementById("setSubBg").value = parseFloat(bgOp);
    document.getElementById("labelSubBg").innerText = Math.round(parseFloat(bgOp) * 100);

    const prev = document.getElementById("subPreviewText");
    prev.style.fontSize = size;
    prev.style.color = color;
    prev.parentElement.style.backgroundColor = `rgba(0,0,0, ${bgOp})`;

    videoElement.volume = savedVol;
    document.getElementById("volSlider").value = savedVol;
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
        txt.innerText = "Uygulamanız en güncel sürümde (v" + ((appVerisi && appVerisi.mevcut_surum) ? appVerisi.mevcut_surum.replace(/^v/i, "") : "2.1.0") + ").";
        btn.innerText = "Tekrar Denetle";
    }
}

function parseTimeToSeconds(timeStr) {
    if (!timeStr) return 0;
    let clean = timeStr.trim().split(/\s+/)[0].replace(',', '.');
    let parts = clean.split(':');
    if (parts.length === 3) return parseFloat(parts[0]) * 3600 + parseFloat(parts[1]) * 60 + parseFloat(parts[2]);
    if (parts.length === 2) return parseFloat(parts[0]) * 60 + parseFloat(parts[1]);
    return parseFloat(clean) || 0;
}

function parseSubtitleToCues(text) {
    if (!text) return [];
    const cues = [];
    const lines = text.replace(/\r\n/g, '\n').replace(/\r/g, '\n').split('\n');
    let currentCue = null;

    for (let line of lines) {
        line = line.trim();
        if (line.includes('-->')) {
            let parts = line.split('-->');
            if (parts.length === 2) {
                let start = parseTimeToSeconds(parts[0]);
                let end = parseTimeToSeconds(parts[1]);
                if (!isNaN(start) && !isNaN(end) && end > start) {
                    currentCue = { start, end, lines: [] };
                    cues.push(currentCue);
                } else { currentCue = null; }
            }
        } else if (currentCue) {
            if (line === '') { currentCue = null; }
            else if (!line.startsWith('WEBVTT') && !line.startsWith('NOTE') && !line.startsWith('STYLE')) {
                if (/^\d+$/.test(line) && currentCue.lines.length === 0) continue;
                let cleanLine = line.replace(/\{.*?\}/g, '').replace(/<[^>]+>/g, '').trim();
                if (cleanLine) currentCue.lines.push(cleanLine);
            }
        }
    }
    return cues.map(c => ({ start: c.start, end: c.end, text: c.lines.join('<br>') })).filter(c => c.text.length > 0);
}

function hudGoster(metin) {
    const hud = document.getElementById("hudToast");
    hud.innerText = metin;
    hud.style.opacity = "1";
    clearTimeout(hudTimer);
    hudTimer = setTimeout(() => { hud.style.opacity = "0"; }, 1800);
}

function acikMenuleriKapat() {
    const aMenu = document.getElementById("audioPopupMenu");
    const sMenu = document.getElementById("subPopupMenu");
    const uMenu = document.getElementById("upscalePopupMenu");
    if (aMenu) aMenu.style.display = "none";
    if (sMenu) sMenu.style.display = "none";
    if (uMenu) uMenu.style.display = "none";
}

document.addEventListener("click", (e) => {
    if (!e.target.closest(".track-menu-wrap")) {
        acikMenuleriKapat();
    }
});

// --- GERÇEK ZAMANLI WEBGL GPU GÖRÜNTÜ İYİLEŞTİRME (ANIME4K & SİNEMA CAS) ---
const WEBGL_VERT_SHADER = `
attribute vec2 a_pos;
attribute vec2 a_uv;
varying vec2 v_uv;
void main() {
    gl_Position = vec4(a_pos, 0.0, 1.0);
    v_uv = a_uv;
}
`;

// Mod 1: Anime4K (Luminance-guided Line Reconstruction & Edge Thinning + Anti-Ringing)
// Mod 2: Sinema Keskinleştirme (AMD FidelityFX Contrast Adaptive Sharpening - CAS)
const WEBGL_FRAG_SHADER = `
precision highp float;
varying vec2 v_uv;
uniform sampler2D u_tex;
uniform vec2 u_texSize;
uniform int u_mode;

float getLuma(vec3 c) {
    return dot(c, vec3(0.299, 0.587, 0.114));
}

void main() {
    vec2 px = 1.0 / u_texSize;
    vec3 c = texture2D(u_tex, v_uv).rgb;
    if (u_mode == 0) {
        gl_FragColor = vec4(c, 1.0);
        return;
    }

    vec3 n  = texture2D(u_tex, v_uv + vec2(0.0, -px.y)).rgb;
    vec3 s  = texture2D(u_tex, v_uv + vec2(0.0,  px.y)).rgb;
    vec3 w  = texture2D(u_tex, v_uv + vec2(-px.x, 0.0)).rgb;
    vec3 e  = texture2D(u_tex, v_uv + vec2( px.x, 0.0)).rgb;
    vec3 nw = texture2D(u_tex, v_uv + vec2(-px.x, -px.y)).rgb;
    vec3 ne = texture2D(u_tex, v_uv + vec2( px.x, -px.y)).rgb;
    vec3 sw = texture2D(u_tex, v_uv + vec2(-px.x,  px.y)).rgb;
    vec3 se = texture2D(u_tex, v_uv + vec2( px.x,  px.y)).rgb;

    if (u_mode == 1) {
        // Anime4K: Luminance Gradient Push & Adaptive Line Sharpening (Zero-Halo Clamped)
        float lc  = getLuma(c);
        float ln  = getLuma(n);
        float ls  = getLuma(s);
        float lw  = getLuma(w);
        float le  = getLuma(e);
        float lnw = getLuma(nw);
        float lne = getLuma(ne);
        float lsw = getLuma(sw);
        float lse = getLuma(se);

        vec3 minC = min(min(min(n, s), min(w, e)), c);
        vec3 maxC = max(max(max(n, s), max(w, e)), c);

        // Sobel gradient büyüklüğü (çizgi kenarı tespiti)
        float gx = (lne + 2.0 * le + lse) - (lnw + 2.0 * lw + lsw);
        float gy = (lsw + 2.0 * ls + lse) - (lnw + 2.0 * ln + lne);
        float edge = clamp(sqrt(gx * gx + gy * gy) * 1.35, 0.0, 1.0);

        // 9-komşulu Gaussian-benzeri ortalama ve yüksek frekanslı çizgi detayı
        vec3 blur = (c * 4.0 + (n + s + w + e) * 2.0 + (nw + ne + sw + se)) / 16.0;
        vec3 detail = c - blur;

        // Çizgi kenarlarında güçlü netleştirme, düz renk yüzeylerinde gürültüsüz geçiş
        float strength = mix(0.35, 1.25, edge);
        vec3 pushed = c + detail * strength;

        // Halo / hare oluşumunu önlemek için komşuluk sınırlarına yumuşak kırpma (Anti-Ringing)
        vec3 clamped = clamp(pushed, minC - 0.02, maxC + 0.02);
        gl_FragColor = vec4(clamp(clamped, 0.0, 1.0), 1.0);
    } else {
        // Sinema Keskinleştirme: Contrast Adaptive Sharpening (CAS)
        vec3 minRGB = min(min(min(n, s), min(w, e)), c);
        vec3 minRGB2 = min(min(min(nw, ne), min(sw, se)), minRGB);
        minRGB += minRGB2;

        vec3 maxRGB = max(max(max(n, s), max(w, e)), c);
        vec3 maxRGB2 = max(max(max(nw, ne), max(sw, se)), maxRGB);
        maxRGB += maxRGB2;

        vec3 rcpM = 1.0 / max(maxRGB, vec3(0.0001));
        vec3 amp = clamp(min(minRGB, 2.0 - maxRGB) * rcpM, 0.0, 1.0);
        amp = sqrt(amp);

        float sharpness = 0.85;
        vec3 wgt = -amp / mix(vec3(8.0), vec3(5.0), sharpness);
        vec3 rcpWeight = 1.0 / (1.0 + 4.0 * wgt);

        vec3 outColor = clamp((c + (n + s + w + e) * wgt) * rcpWeight, 0.0, 1.0);
        gl_FragColor = vec4(outColor, 1.0);
    }
}
`;

function webglShaderDerle(gl, type, src) {
    const sh = gl.createShader(type);
    gl.shaderSource(sh, src);
    gl.compileShader(sh);
    if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) {
        gl.deleteShader(sh);
        return null;
    }
    return sh;
}

function webglUpscalerHazirla() {
    if (glCtx) return true;
    if (!upscaleCanvas) return false;
    glCtx = upscaleCanvas.getContext("webgl", { alpha: false, antialias: false, depth: false, stencil: false, preserveDrawingBuffer: false });
    if (!glCtx) return false;

    const vs = webglShaderDerle(glCtx, glCtx.VERTEX_SHADER, WEBGL_VERT_SHADER);
    const fs = webglShaderDerle(glCtx, glCtx.FRAGMENT_SHADER, WEBGL_FRAG_SHADER);
    if (!vs || !fs) return false;

    glProgram = glCtx.createProgram();
    glCtx.attachShader(glProgram, vs);
    glCtx.attachShader(glProgram, fs);
    glCtx.linkProgram(glProgram);
    if (!glCtx.getProgramParameter(glProgram, glCtx.LINK_STATUS)) return false;

    glCtx.useProgram(glProgram);

    const verts = new Float32Array([
        -1, -1,  0, 1,
         1, -1,  1, 1,
        -1,  1,  0, 0,
         1,  1,  1, 0,
    ]);
    const buf = glCtx.createBuffer();
    glCtx.bindBuffer(glCtx.ARRAY_BUFFER, buf);
    glCtx.bufferData(glCtx.ARRAY_BUFFER, verts, glCtx.STATIC_DRAW);

    const aPos = glCtx.getAttribLocation(glProgram, "a_pos");
    const aUv = glCtx.getAttribLocation(glProgram, "a_uv");
    glCtx.enableVertexAttribArray(aPos);
    glCtx.vertexAttribPointer(aPos, 2, glCtx.FLOAT, false, 16, 0);
    glCtx.enableVertexAttribArray(aUv);
    glCtx.vertexAttribPointer(aUv, 2, glCtx.FLOAT, false, 16, 8);

    glTexture = glCtx.createTexture();
    glCtx.bindTexture(glCtx.TEXTURE_2D, glTexture);
    glCtx.texParameteri(glCtx.TEXTURE_2D, glCtx.TEXTURE_WRAP_S, glCtx.CLAMP_TO_EDGE);
    glCtx.texParameteri(glCtx.TEXTURE_2D, glCtx.TEXTURE_WRAP_T, glCtx.CLAMP_TO_EDGE);
    glCtx.texParameteri(glCtx.TEXTURE_2D, glCtx.TEXTURE_MIN_FILTER, glCtx.LINEAR);
    glCtx.texParameteri(glCtx.TEXTURE_2D, glCtx.TEXTURE_MAG_FILTER, glCtx.LINEAR);

    glUniforms.uTex = glCtx.getUniformLocation(glProgram, "u_tex");
    glUniforms.uTexSize = glCtx.getUniformLocation(glProgram, "u_texSize");
    glUniforms.uMode = glCtx.getUniformLocation(glProgram, "u_mode");
    return true;
}

function webglBoyutHesapla(zorla = false) {
    if (!upscaleCanvas || !videoElement.videoWidth || !videoElement.videoHeight) return;
    const vw = videoElement.videoWidth;
    const vh = videoElement.videoHeight;
    const cw = window.innerWidth;
    const ch = window.innerHeight;
    if (!zorla && vw === glSonVideoW && vh === glSonVideoH && cw === glSonWinW && ch === glSonWinH) {
        return;
    }
    glSonVideoW = vw;
    glSonVideoH = vh;
    glSonWinW = cw;
    glSonWinH = ch;

    const videoAspect = vw / vh;
    const winAspect = cw / ch;

    let cssW, cssH;
    if (winAspect > videoAspect) {
        cssH = ch;
        cssW = Math.round(ch * videoAspect);
    } else {
        cssW = cw;
        cssH = Math.round(cw / videoAspect);
    }
    upscaleCanvas.style.width = cssW + "px";
    upscaleCanvas.style.height = cssH + "px";

    // Retina DPR çarpımı yapma; iç piksel boyutunu videonun kendi çözünürlüğü (en fazla 1920x1080) ile sınırla
    const olcek = Math.min(1, 1920 / vw, 1080 / vh);
    const targetW = Math.max(1, Math.round(vw * olcek));
    const targetH = Math.max(1, Math.round(vh * olcek));
    if (upscaleCanvas.width !== targetW || upscaleCanvas.height !== targetH) {
        upscaleCanvas.width = targetW;
        upscaleCanvas.height = targetH;
        if (glCtx) glCtx.viewport(0, 0, targetW, targetH);
    }
}

window.addEventListener("resize", () => {
    if (playerView.style.display === "block") {
        oynaticiKontrolGizlemePlanla();
    }
    if (aktifUpscaleModu !== "off") {
        webglBoyutHesapla(true);
        if (videoElement.paused) webglTekKareCiz();
    }
});

function webglRenderDurdur() {
    if (glVideoFrameId !== null && typeof videoElement.cancelVideoFrameCallback === "function") {
        try { videoElement.cancelVideoFrameCallback(glVideoFrameId); } catch (e) {}
    }
    glVideoFrameId = null;
    if (glAnimFrameId !== null) {
        cancelAnimationFrame(glAnimFrameId);
        glAnimFrameId = null;
    }
}

function webglTekKareCiz() {
    if (aktifUpscaleModu === "off" || playerView.style.display !== "block" || !glCtx) return;
    if (videoElement.readyState >= 2 && videoElement.videoWidth > 0) {
        webglBoyutHesapla(false);
        try {
            glCtx.useProgram(glProgram);
            glCtx.activeTexture(glCtx.TEXTURE0);
            glCtx.bindTexture(glCtx.TEXTURE_2D, glTexture);
            glCtx.texImage2D(glCtx.TEXTURE_2D, 0, glCtx.RGBA, glCtx.RGBA, glCtx.UNSIGNED_BYTE, videoElement);
            glCtx.uniform1i(glUniforms.uTex, 0);
            glCtx.uniform2f(glUniforms.uTexSize, videoElement.videoWidth, videoElement.videoHeight);
            glCtx.uniform1i(glUniforms.uMode, aktifUpscaleModu === "anime4k" ? 1 : 2);
            glCtx.drawArrays(glCtx.TRIANGLE_STRIP, 0, 4);
        } catch (e) {}
    }
}

function webglRenderDongusu() {
    if (aktifUpscaleModu === "off" || playerView.style.display !== "block") {
        glAnimFrameId = null;
        return;
    }
    webglTekKareCiz();
    glAnimFrameId = requestAnimationFrame(webglRenderDongusu);
}

function webglRenderBaslat() {
    if (aktifUpscaleModu === "off" || playerView.style.display !== "block") {
        webglRenderDurdur();
        return;
    }
    if (glVideoFrameId !== null || glAnimFrameId !== null) return;

    if (typeof videoElement.requestVideoFrameCallback === "function") {
        webglTekKareCiz();
        const _vfc = () => {
            glVideoFrameId = null;
            if (aktifUpscaleModu === "off" || playerView.style.display !== "block") return;
            webglTekKareCiz();
            glVideoFrameId = videoElement.requestVideoFrameCallback(_vfc);
        };
        glVideoFrameId = videoElement.requestVideoFrameCallback(_vfc);
    } else {
        glAnimFrameId = requestAnimationFrame(webglRenderDongusu);
    }
}

function upscaleModuSec(mod, sessiz = false, kullaniciSecimi = false) {
    aktifUpscaleModu = mod;
    const btn = document.getElementById("btnUpscaleToggle");
    const etiketHaritasi = {
        "off": "Görüntü: Kapalı ▾",
        "anime4k": "Görüntü: Anime4K ▾",
        "cas": "Görüntü: Sinema Keskinleştirme ▾"
    };
    if (btn) btn.innerText = etiketHaritasi[mod] || "Görüntü: Kapalı ▾";

    if (kullaniciSecimi) {
        yapimAyariGuncelle({ keskinlestirme: mod });
    }

    if (mod === "off") {
        webglRenderDurdur();
        if (upscaleCanvas) upscaleCanvas.style.display = "none";
        videoElement.style.opacity = "1";
        if (!sessiz) hudGoster("Görüntü İyileştirme: Kapalı");
    } else {
        if (!webglUpscalerHazirla()) {
            if (!sessiz) hudGoster("WebGL GPU hızlandırma başlatılamadı.");
            return;
        }
        upscaleCanvas.style.display = "block";
        webglBoyutHesapla(true);
        webglTekKareCiz();
        webglRenderBaslat();
        if (!sessiz) {
            hudGoster(mod === "anime4k" ? "✦ Anime4K GPU Çizgi Netleştirme Aktif" : "✦ Sinema Keskinleştirme (CAS) Aktif");
        }
    }
}

function icerikTuruAnimeMi(analiz) {
    if (analiz && analiz.is_anime === true) return true;
    if (aktifDizi) {
        if (aktifDizi.asıl_yapim === true) return true;
        const turler = (aktifDizi.turler || []).map(x => String(x).toLowerCase());
        if (turler.some(t => t.includes("anime") || t.includes("animation") || t.includes("animasyon"))) {
            return true;
        }
    }
    if (analiz && analiz.audio_tracks) {
        if (analiz.audio_tracks.some(a => ["jpn", "ja"].includes(String(a.language || "").toLowerCase()) || String(a.label || "").toLowerCase().includes("japonca"))) {
            return true;
        }
    }
    if (analiz && analiz.subtitle_tracks) {
        if (analiz.subtitle_tracks.some(s => ["ass", "ssa"].includes(String(s.codec || "").toLowerCase()) || s.is_signs)) {
            return true;
        }
    }
    return false;
}

function upscaleMenusunuAcKapat(e) {
    if (e) e.stopPropagation();
    const uMenu = document.getElementById("upscalePopupMenu");
    const aMenu = document.getElementById("audioPopupMenu");
    const sMenu = document.getElementById("subPopupMenu");
    if (aMenu) aMenu.style.display = "none";
    if (sMenu) sMenu.style.display = "none";
    if (!uMenu) return;
    if (uMenu.style.display === "flex") {
        uMenu.style.display = "none";
    } else {
        upscaleMenusunuCiz();
        uMenu.style.display = "flex";
    }
}

function upscaleMenusunuCiz() {
    const uMenu = document.getElementById("upscalePopupMenu");
    if (!uMenu) return;
    uMenu.innerHTML = `<div class="track-menu-header">WebGL GPU Görüntü İyileştirme</div>`;
    const secenekler = [
        { id: "off", label: "Kapalı (Orijinal)", badge: "" },
        { id: "anime4k", label: "Anime4K (Çizgi Netleştirme)", badge: "GPU 4K" },
        { id: "cas", label: "Sinema Keskinleştirme (CAS)", badge: "RETINA" }
    ];
    secenekler.forEach(opt => {
        const btn = document.createElement("button");
        btn.className = "track-menu-item " + (aktifUpscaleModu === opt.id ? "active" : "");
        const bHtml = opt.badge ? `<span class="track-menu-item-badge">${opt.badge}</span>` : "";
        btn.innerHTML = `<span>${opt.label}</span>${bHtml}`;
        btn.onclick = (ev) => {
            ev.stopPropagation();
            acikMenuleriKapat();
            upscaleModuSec(opt.id, false, true);
        };
        uMenu.appendChild(btn);
    });
}

function sesMenusunuAcKapat(e) {
    if (e) e.stopPropagation();
    const aMenu = document.getElementById("audioPopupMenu");
    const sMenu = document.getElementById("subPopupMenu");
    const uMenu = document.getElementById("upscalePopupMenu");
    if (sMenu) sMenu.style.display = "none";
    if (uMenu) uMenu.style.display = "none";
    if (!aMenu) return;
    if (aMenu.style.display === "flex") {
        aMenu.style.display = "none";
    } else {
        sesMenusunuCiz();
        aMenu.style.display = "flex";
    }
}

function altyaziMenusunuAcKapat(e) {
    if (e) e.stopPropagation();
    const sMenu = document.getElementById("subPopupMenu");
    const aMenu = document.getElementById("audioPopupMenu");
    const uMenu = document.getElementById("upscalePopupMenu");
    if (aMenu) aMenu.style.display = "none";
    if (uMenu) uMenu.style.display = "none";
    if (!sMenu) return;
    if (sMenu.style.display === "flex") {
        sMenu.style.display = "none";
    } else {
        altyaziMenusunuCiz();
        sMenu.style.display = "flex";
    }
}

function sesMenusunuCiz() {
    const aMenu = document.getElementById("audioPopupMenu");
    if (!aMenu) return;
    aMenu.innerHTML = `<div class="track-menu-header">Ses İzi Seçimi</div>`;
    (aktifAudioTracks || []).forEach(tr => {
        const btn = document.createElement("button");
        btn.className = "track-menu-item " + (tr.index === aktifAudioIdx ? "active" : "");
        const badge = tr.is_english ? `<span class="track-menu-item-badge">DUB</span>` : "";
        btn.innerHTML = `<span>${tr.label}</span>${badge}`;
        btn.onclick = (ev) => {
            ev.stopPropagation();
            acikMenuleriKapat();
            sesIziniSec(tr.index);
        };
        aMenu.appendChild(btn);
    });
}

function altyaziButonEtiketiniGuncelle() {
    const btn = document.getElementById("btnSubToggle");
    if (!btn) return;
    if (!altyaziAktif || aktifSubtitleId === "off" || aktifCues.length === 0) {
        btn.innerText = (!aktifSubtitleTracks || aktifSubtitleTracks.length === 0) ? "Altyazı: Yok ▾" : "Altyazı: Kapalı ▾";
        return;
    }
    const secili = (aktifSubtitleTracks || []).find(t => t.id === aktifSubtitleId);
    if (secili) {
        const kisaEtiket = secili.label.length > 24 ? secili.label.slice(0, 22) + "…" : secili.label;
        btn.innerText = `Altyazı: ${kisaEtiket} ▾`;
    } else {
        btn.innerText = "Altyazı: Açık ▾";
    }
}

function videoTrackleriniTemizle() {
    try {
        videoElement.querySelectorAll('track').forEach(tr => tr.remove());
    } catch (e) {}
}

function videoTrackleriniSenkronizeEt(tracks) {
    try {
        const list = tracks || [];
        const mevcutMap = new Map();
        videoElement.querySelectorAll('track').forEach(el => {
            mevcutMap.set(el.getAttribute('data-sub-id'), el);
        });

        list.forEach(st => {
            if (!st || !st.id || !st.vtt_url) return;
            let trackEl = mevcutMap.get(st.id);
            if (trackEl && trackEl.getAttribute('src') !== st.vtt_url) {
                trackEl.remove();
                trackEl = null;
            }
            if (!trackEl) {
                trackEl = document.createElement('track');
                trackEl.kind = 'subtitles';
                trackEl.setAttribute('data-sub-id', st.id);
                trackEl.label = st.label || 'Altyazı';
                trackEl.srclang = st.srclang || 'en';
                trackEl.src = st.vtt_url;
                videoElement.appendChild(trackEl);
            }
            if (trackEl.track) {
                const aktifMi = Boolean(altyaziAktif && aktifSubtitleId === st.id);
                trackEl.default = aktifMi;
                trackEl.track.mode = aktifMi ? 'hidden' : 'disabled';
                if (!trackEl._cueListenerAttached) {
                    trackEl._cueListenerAttached = true;
                    trackEl.track.addEventListener('cuechange', () => {
                        if (!altyaziAktif || aktifSubtitleId !== st.id || aktifCues.length > 0) return;
                        const activeCues = trackEl.track.activeCues;
                        if (activeCues && activeCues.length > 0) {
                            const txt = Array.from(activeCues).map(c => c.text).join('<br>');
                            if (txt) {
                                subOverlay.innerHTML = txt;
                                subOverlay.style.display = 'block';
                                return;
                            }
                        }
                        subOverlay.style.display = 'none';
                    });
                }
            }
        });
    } catch (e) {}
}

function altyaziMenusunuCiz() {
    const sMenu = document.getElementById("subPopupMenu");
    if (!sMenu) return;
    sMenu.innerHTML = `<div class="track-menu-header">Altyazı İzi Seçimi</div>`;

    const offBtn = document.createElement("button");
    offBtn.className = "track-menu-item " + ((!altyaziAktif || aktifSubtitleId === "off") ? "active" : "");
    offBtn.innerHTML = `<span>Kapalı</span>`;
    offBtn.onclick = (ev) => {
        ev.stopPropagation();
        acikMenuleriKapat();
        altyaziIziniSec("off", false, true);
    };
    sMenu.appendChild(offBtn);

    (aktifSubtitleTracks || []).forEach(st => {
        const btn = document.createElement("button");
        const isCurrent = altyaziAktif && aktifSubtitleId === st.id;
        btn.className = "track-menu-item " + (isCurrent ? "active" : "");
        let badge = "";
        if (st.is_cc) {
            badge = `<span class="track-menu-item-badge">CC/SDH</span>`;
        } else if (st.is_signs) {
            badge = `<span class="track-menu-item-badge" style="color:#ffd800;">SIGNS</span>`;
        } else if (st.source === "opensubtitles") {
            badge = `<span class="track-menu-item-badge">ONLINE</span>`;
        }
        btn.innerHTML = `<span>${st.label}</span>${badge}`;
        btn.onclick = (ev) => {
            ev.stopPropagation();
            acikMenuleriKapat();
            altyaziIziniSec(st.id, false, true);
        };
        sMenu.appendChild(btn);
    });

    const syncBox = document.createElement("div");
    syncBox.className = "sub-sync-box";
    syncBox.onclick = (ev) => ev.stopPropagation();
    const seciliAktif = Boolean(altyaziAktif && aktifSubtitleId && aktifSubtitleId !== "off");
    const disAttr = (!seciliAktif || altyaziSenkronCalisiyor) ? "disabled" : "";
    const senkronEtiketi = altyaziSenkronCalisiyor ? "Senkronlanıyor..." : "Sese Göre Senkronla";
    syncBox.innerHTML = `
        <div class="sub-sync-header">
            <span>Ses Senkronizasyonu</span>
        </div>
        <div class="sub-sync-actions">
            <button type="button" class="sub-sync-btn-primary" id="btnSubAudioSync" ${disAttr}>${senkronEtiketi}</button>
            <button type="button" class="sub-sync-btn-reset" id="btnSubSyncReset" ${disAttr} title="Orijinal zamana döndür">Sıfırla</button>
        </div>
    `;
    const btnSync = syncBox.querySelector("#btnSubAudioSync");
    if (btnSync) {
        btnSync.onclick = (ev) => {
            ev.stopPropagation();
            altyaziyiSeseSenkronla();
        };
    }
    const btnReset = syncBox.querySelector("#btnSubSyncReset");
    if (btnReset) {
        btnReset.onclick = (ev) => {
            ev.stopPropagation();
            altyaziSenkronSifirla();
        };
    }
    sMenu.appendChild(syncBox);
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

function yapimAyariGuncelle(kismiAyar) {
    if (!aktifYapimKey || !kismiAyar) return;
    aktifYapimAyarlari = Object.assign({}, aktifYapimAyarlari, kismiAyar);
    try {
        if (window.pywebview && pywebview.api && pywebview.api.yapim_ayari_kaydet) {
            pywebview.api.yapim_ayari_kaydet(aktifYapimKey, kismiAyar);
        }
    } catch (e) {}
}

function kayitliAltyaziTercihineUygunBul(tracks, tercih) {
    if (!tracks || tracks.length === 0 || !tercih || tercih === "off") return null;
    const tLow = String(tercih).trim().toLowerCase();
    const tamEslesen = tracks.find(s => String(s.label || "").trim().toLowerCase() === tLow);
    if (tamEslesen) return tamEslesen;

    const ccIstiyor = /\b(cc|sdh|dubtitle)\b/i.test(tLow);
    const signsIstiyor = /\b(signs?|forced)\b/i.test(tLow);
    const dilEslesmesi = (s) => {
        const lang = String(s.language || "").toLowerCase();
        const srclang = String(s.srclang || "").toLowerCase();
        const lbl = String(s.label || "").toLowerCase();
        if (lang && lang !== "und" && (tLow === lang || tLow.includes(lang))) return true;
        if (srclang && (tLow === srclang || tLow.split(/[\s\-_[\]()]+/).includes(srclang))) return true;
        if (lbl && (lbl.includes(tLow) || tLow.includes(lbl.split(/[\s(\[]+/)[0]))) return true;
        if (s.is_english && /\b(english|eng|ingilizce)\b/.test(tLow)) return true;
        if ((lang === "tur" || srclang === "tr") && /\b(turkish|turkce|türkçe|tur)\b/.test(tLow)) return true;
        return false;
    };

    if (ccIstiyor) {
        const ccEslesen = tracks.find(s => s.is_cc && dilEslesmesi(s));
        if (ccEslesen) return ccEslesen;
    }
    const normalEslesen = tracks.find(s => dilEslesmesi(s) && (!s.is_signs || signsIstiyor));
    if (normalEslesen) return normalEslesen;

    return tracks.find(s => dilEslesmesi(s)) || null;
}

function kayitliSesTercihineUygunBul(tracks, tercih) {
    if (!tracks || tracks.length === 0 || !tercih) return null;
    const tLow = String(tercih).trim().toLowerCase();
    return tracks.find(a => String(a.language || "").toLowerCase() === tLow && a.language !== "und")
        || tracks.find(a => String(a.label || "").trim().toLowerCase() === tLow)
        || tracks.find(a => String(a.label || "").toLowerCase().includes(tLow))
        || null;
}

async function altyaziIziniSec(subId, sessiz = false, kullaniciSecimi = false) {
    if (!aktifBolum) return;
    if (kullaniciSecimi) {
        kullaniciAltyaziSecti = true;
        kayitliAltyaziUygulandi = true;
    }
    if (!subId || subId === "off") {
        altyaziAktif = false;
        aktifSubtitleId = "off";
        aktifCues = [];
        subOverlay.innerHTML = "";
        subOverlay.style.display = "none";
        videoTrackleriniSenkronizeEt(aktifSubtitleTracks);
        altyaziButonEtiketiniGuncelle();
        if (kullaniciSecimi) {
            yapimAyariGuncelle({ altyazi_tercihi: "off" });
        }
        if (!sessiz) hudGoster("Altyazı Kapatıldı");
        return;
    }

    const seciliTrack = (aktifSubtitleTracks || []).find(t => t.id === subId);
    if (kullaniciSecimi) {
        yapimAyariGuncelle({
            altyazi_tercihi: (seciliTrack && (seciliTrack.label || seciliTrack.language)) || subId
        });
    }
    if (!sessiz) hudGoster(`Altyazı Yükleniyor: ${seciliTrack ? seciliTrack.label : ""}...`);

    try {
        let vttMetin = "";
        let kaynakAdi = seciliTrack ? seciliTrack.label : "Altyazı";
        const res = await pywebview.api.altyazi_izi_getir(aktifBolum.tam_yol, subId);
        if (res && res.durum === "tamam" && res.metin) {
            vttMetin = res.metin;
            kaynakAdi = seciliTrack ? seciliTrack.label : (res.kaynak || "Altyazı");
        } else if (seciliTrack && seciliTrack.vtt_url) {
            const resp = await fetch(seciliTrack.vtt_url);
            if (resp.ok) {
                vttMetin = await resp.text();
            }
        }

        if (vttMetin) {
            aktifCues = parseSubtitleToCues(vttMetin);
            aktifSubtitleId = subId;
            altyaziAktif = true;
            videoTrackleriniSenkronizeEt(aktifSubtitleTracks);
            textTracksSenkronizeEt();
            altyaziVeZamanGuncelle();
            altyaziButonEtiketiniGuncelle();
            if (!sessiz) hudGoster(`Altyazı Aktif: ${kaynakAdi}`);
        } else {
            if (!sessiz) hudGoster("Seçilen altyazı izi yüklenemedi.");
        }
    } catch (e) {
        if (!sessiz) hudGoster("Altyazı yükleme hatası.");
    }
}

function varsayilanAltyaziSecimiBul(tracks) {
    if (!tracks || tracks.length === 0) return null;
    const aktifSes = (aktifAudioTracks || []).find(a => a.index === aktifAudioIdx) || null;
    const sesIngilizce = aktifSes ? Boolean(aktifSes.is_english) : false;
    if (sesIngilizce) {
        const bestEng = ingilizceSesIcinEnIyiAltyaziyiBul();
        if (bestEng) return bestEng;
    }
    const fullEng = tracks.find(s => s.is_english && !s.is_signs);
    if (fullEng) return fullEng;
    const turSub = tracks.find(s => String(s.language || "").toLowerCase().startsWith("tr") || s.srclang === "tr");
    if (turSub) return turSub;
    const nonSigns = tracks.find(s => !s.is_signs);
    return nonSigns || tracks[0];
}

function altyaziPollingBaslat(tamYol, epToken) {
    if (subPollTimer) { clearInterval(subPollTimer); subPollTimer = null; }

    const kontrolEt = async () => {
        if (epToken !== aktifEpisodeToken || !aktifBolum || aktifBolum.tam_yol !== tamYol) {
            if (subPollTimer) { clearInterval(subPollTimer); subPollTimer = null; }
            return;
        }
        try {
            const st = await pywebview.api.altyazi_durumu_getir(tamYol);
            if (epToken !== aktifEpisodeToken || !aktifBolum) return;
            if (st) {
                const yeniTracks = st.tracks || [];
                aktifSubtitleTracks = yeniTracks;
                videoTrackleriniSenkronizeEt(yeniTracks);

                const sMenu = document.getElementById("subPopupMenu");
                if (sMenu && sMenu.style.display === "flex") {
                    altyaziMenusunuCiz();
                }

                const kayitliAltyazi = aktifYapimAyarlari ? aktifYapimAyarlari.altyazi_tercihi : null;
                if (kayitliAltyazi === "off") {
                    altyaziAktif = false;
                    aktifSubtitleId = "off";
                    if (st.durum === "tamamlandi" && yeniTracks.length === 0) {
                        const btn = document.getElementById("btnSubToggle");
                        if (btn) btn.innerText = "Altyazı: Yok ▾";
                    } else {
                        altyaziButonEtiketiniGuncelle();
                    }
                } else if (kayitliAltyazi && !kayitliAltyaziUygulandi && !kullaniciAltyaziSecti && yeniTracks.length > 0) {
                    const kayitliEslesen = kayitliAltyaziTercihineUygunBul(yeniTracks, kayitliAltyazi);
                    if (kayitliEslesen) {
                        kayitliAltyaziUygulandi = true;
                        await altyaziIziniSec(kayitliEslesen.id, true, false);
                        if (epToken === aktifEpisodeToken) {
                            hudGoster(`${kayitliEslesen.label} (Kayıtlı Tercih)`);
                        }
                    } else if (st.durum === "tamamlandi" && aktifSubtitleId === "off") {
                        const enUygun = varsayilanAltyaziSecimiBul(yeniTracks);
                        if (enUygun) {
                            await altyaziIziniSec(enUygun.id, true, false);
                            if (epToken === aktifEpisodeToken) {
                                hudGoster(`${enUygun.label} Bağlandı`);
                            }
                        }
                    }
                } else if (!kullaniciAltyaziSecti && aktifSubtitleId === "off" && yeniTracks.length > 0) {
                    const enUygun = varsayilanAltyaziSecimiBul(yeniTracks);
                    if (enUygun) {
                        await altyaziIziniSec(enUygun.id, true, false);
                        if (epToken === aktifEpisodeToken) {
                            hudGoster(`${enUygun.label} Bağlandı`);
                        }
                    }
                } else {
                    if (st.durum === "tamamlandi" && yeniTracks.length === 0) {
                        const btn = document.getElementById("btnSubToggle");
                        if (btn) btn.innerText = "Altyazı: Yok ▾";
                    } else if (yeniTracks.length > 0 && aktifSubtitleId !== "off") {
                        altyaziButonEtiketiniGuncelle();
                    }
                }

                if (st.durum === "tamamlandi") {
                    if (subPollTimer) { clearInterval(subPollTimer); subPollTimer = null; }
                }
            }
        } catch (e) {}
    };

    kontrolEt();
    subPollTimer = setInterval(kontrolEt, 700);
}

function ingilizceSesIcinEnIyiAltyaziyiBul() {
    if (!aktifSubtitleTracks || aktifSubtitleTracks.length === 0) return null;
    // 1. Öncelik: Başlığında CC / SDH / Dubtitle geçen İngilizce altyazı
    const ccSub = aktifSubtitleTracks.find(s => s.is_english && s.is_cc);
    if (ccSub) return ccSub;
    const anyCc = aktifSubtitleTracks.find(s => s.is_cc);
    if (anyCc) return anyCc;
    // 2. Öncelik: Signs & Songs OLMAYAN tam diyalog İngilizce altyazı
    const fullEng = aktifSubtitleTracks.find(s => s.is_english && !s.is_signs);
    if (fullEng) return fullEng;
    return null;
}

async function sesIziniSec(yeniAudioIdx, kullaniciSecimi = true) {
    if (!aktifAudioTracks || yeniAudioIdx === aktifAudioIdx) return;
    const selected = aktifAudioTracks.find(t => t.index === yeniAudioIdx);
    if (!selected) return;

    aktifAudioIdx = yeniAudioIdx;
    document.getElementById("btnAudioToggle").innerText = `Ses: ${selected.label} ▾`;
    if (kullaniciSecimi) {
        yapimAyariGuncelle({
            ses_tercihi: (selected.language && selected.language !== "und") ? selected.language : selected.label
        });
        hudGoster(`Ses İzi Değiştirildi: ${selected.label}`);
    }

    // Yapım için altyazı özellikle kapalı ("off") seçilmemişse İngilizce seste CC / SDH altyazıyı önceliklendir
    const kayitliAltyaziOff = aktifYapimAyarlari && aktifYapimAyarlari.altyazi_tercihi === "off";
    if (!kayitliAltyaziOff && selected.is_english && aktifSubtitleTracks && aktifSubtitleTracks.length > 0) {
        const mevcutSub = aktifSubtitleTracks.find(s => s.id === aktifSubtitleId);
        if (!mevcutSub || !mevcutSub.is_cc || mevcutSub.is_signs) {
            const enIyiEngSub = ingilizceSesIcinEnIyiAltyaziyiBul();
            if (enIyiEngSub && enIyiEngSub.id !== aktifSubtitleId) {
                await altyaziIziniSec(enIyiEngSub.id, true, false);
                hudGoster(`Ses: ${selected.label} • Altyazı: ${enIyiEngSub.label}`);
            }
        }
    }

    const suan = getSuanZaman();
    isTranscoding = true;
    zamanaGit(suan, true);
}

function altyaziDegistir() {
    altyaziMenusunuAcKapat();
}

function sesKanaliniDegistir() {
    sesMenusunuAcKapat();
}

function hizDegistir() {
    hizIndex = (hizIndex + 1) % hizlar.length;
    const hiz = hizlar[hizIndex];
    videoElement.playbackRate = hiz;
    document.getElementById("btnSpeed").innerText = hiz + "x";
    yapimAyariGuncelle({ oynatma_hizi: hiz });
    hudGoster("Hız: " + hiz + "x");
}

function bolumCekmecesiniAc() {
    const drawer = document.getElementById("playerDrawer");
    const list = document.getElementById("drawerEpList");
    list.innerHTML = "";
    if (aktifDizi && aktifDizi.sezonlar) {
        document.getElementById("drawerDiziBaslik").innerText = aktifDizi.baslik;
        const siraliSezonlar = Object.keys(aktifDizi.sezonlar).sort((a, b) => {
            return (parseInt(a.replace(/\D/g, '')) || 0) - (parseInt(b.replace(/\D/g, '')) || 0);
        });
        for (let sKey of siraliSezonlar) {
            for (let ep of aktifDizi.sezonlar[sKey]) {
                if (ep.indirildi && ep.tam_yol) {
                    let item = document.createElement("div");
                    item.className = "drawer-item " + (aktifBolum && aktifBolum.tam_yol === ep.tam_yol ? "active" : "");
                    item.onclick = () => { bolumCekmecesiniKapat(); bolumDegistirVeOynat(ep); };
                    const sEtiket = siraliSezonlar.length > 1 ? `S${ep.sezon} • ` : "";
                    item.innerHTML = `${sEtiket}${ep.etiket} - ${ep.baslik}`;
                    list.appendChild(item);
                }
            }
        }
    }
    drawer.style.display = "flex";
}
function bolumCekmecesiniKapat() { document.getElementById("playerDrawer").style.display = "none"; }

function geriSayimiIptalEt() {
    countdownCanceled = true;
    clearInterval(countdownInterval);
    document.getElementById("nextEpToast").style.display = "none";
    hudGoster("Otomatik geçiş iptal edildi");
}

window.addEventListener('keydown', (e) => {
    if (playerView.style.display === "block") {
        if (e.code === "Space" || e.code === "KeyK") { e.preventDefault(); togglePlayPause(); }
        else if (e.code === "ArrowRight" || e.code === "KeyL") { zamanaGit(getSuanZaman() + 10); }
        else if (e.code === "ArrowLeft" || e.code === "KeyJ") { zamanaGit(getSuanZaman() - 10); }
        else if (e.code === "KeyM") { toggleMute(); }
        else if (e.code === "KeyF") { tamEkranYap(); }
        else if (e.code === "Escape") {
            if (document.getElementById("playerDrawer").style.display === "flex") bolumCekmecesiniKapat();
            else oynaticiKapat();
        }
    } else {
        if (e.code === "Escape") {
            silmeOnayModaliKapat();
            ayarlarModaliKapat();
            if (document.getElementById("view-detail").classList.contains("active")) {
                detaySayfasindanCik();
            } else if (document.getElementById("view-search").classList.contains("active")) {
                aramayiTemizle();
            }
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
    if (playerView.style.display === "block") return;
    try {
        const res = await pywebview.api.kutuphane_senkronize_et();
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

function sonrakiBolumuBul() {
    if (!aktifDizi || !aktifBolum || !aktifDizi.sezonlar) return null;
    let tumIndirilenler = [];
    const siraliSezonlar = Object.keys(aktifDizi.sezonlar).sort((a, b) => {
        return (parseInt(a.replace(/\D/g, '')) || 0) - (parseInt(b.replace(/\D/g, '')) || 0);
    });
    for (let sKey of siraliSezonlar) {
        const sezonEps = [...(aktifDizi.sezonlar[sKey] || [])].sort((a, b) => (a.bolum || 0) - (b.bolum || 0));
        for (let ep of sezonEps) {
            if (ep.indirildi && ep.tam_yol) tumIndirilenler.push(ep);
        }
    }
    const mevcutIdx = tumIndirilenler.findIndex(b => b.tam_yol === aktifBolum.tam_yol);
    if (mevcutIdx === -1) return null;
    const idx = mevcutIdx + 1;
    return (idx > 0 && idx < tumIndirilenler.length) ? tumIndirilenler[idx] : null;
}

function introyuAtla() {
    if (aktifVideoCues && aktifVideoCues.intro_end) {
        zamanaGit(aktifVideoCues.intro_end + 0.5);
        hudGoster("Jenerik Atlandı ⏭");
    }
    document.getElementById("skipIntroBtn").style.display = "none";
}

async function bolumDegistirVeOynat(yeniEp, mevcutTamamlandi = false) {
    if (saveTimer) { clearInterval(saveTimer); saveTimer = null; }
    if (countdownInterval) { clearInterval(countdownInterval); countdownInterval = null; }
    clearTimeout(seekDebounceTimer);

    const oncekiBolum = aktifBolum;
    const suan = getSuanZaman();
    const toplam = getToplamZaman();

    videoElement.pause();

    if (oncekiBolum && oncekiBolum.tam_yol && toplam > 1) {
        const kaydedilecekSaniye = mevcutTamamlandi ? toplam : suan;
        if (kaydedilecekSaniye > 0.5) {
            oncekiBolum.kaldigi = kaydedilecekSaniye;
            oncekiBolum.toplam = toplam;
            oncekiBolum.yuzde = Math.min(100, Math.round((kaydedilecekSaniye / toplam) * 100));
            try {
                await pywebview.api.ilerleme_kaydet(oncekiBolum.tam_yol, kaydedilecekSaniye, toplam);
            } catch (e) {}
        }
    }

    await videoOynat(yeniEp);
}

function sonrakiBolumeGec() {
    clearInterval(countdownInterval);
    countdownInterval = null;
    document.getElementById("nextEpToast").style.display = "none";
    
    const sonraki = sonrakiBolumuBul();
    if (sonraki) {
        bolumDegistirVeOynat(sonraki, true);
    } else {
        oynaticiKapat();
    }
}

let aktifOynatmaToken = 0;
let aktifEpisodeToken = 0;

async function videoOynat(ep) {
    if (saveTimer) { clearInterval(saveTimer); saveTimer = null; }
    if (countdownInterval) { clearInterval(countdownInterval); countdownInterval = null; }
    if (subPollTimer) { clearInterval(subPollTimer); subPollTimer = null; }
    clearTimeout(seekDebounceTimer);

    const oynatmaToken = ++aktifOynatmaToken;
    const epToken = ++aktifEpisodeToken;

    // Önceki bölümden kalan tüm durumları sıfırla
    videoElement.pause();
    videoElement.onloadedmetadata = null;
    videoElement.onended = null;
    videoElement.onerror = null;
    seekKareKorumasiIptal();
    hlsOynaticiTemizle();
    videoTrackleriniTemizle();
    videoElement.removeAttribute('src');
    videoElement.load();

    aktifBolum = ep;
    aktifYapimKey = yapimAnahtariOlustur(ep);
    aktifYapimAyarlari = {};
    kayitliAltyaziUygulandi = false;
    altyaziSenkronCalisiyor = false;
    bekleyenBaslangicSeek = 0;
    seekNudgeSayaci = 0;
    sonPeriyodikKayitMs = Date.now();
    aktifAudioTracks = [];
    aktifAudioIdx = 0;
    aktifSubtitleTracks = [];
    aktifSubtitleId = "off";
    kullaniciAltyaziSecti = false;
    altyaziAktif = false;
    acikMenuleriKapat();
    aktifCues = [];
    aktifVideoCues = { intro_start: null, intro_end: null, credits_start: null };
    countdownCanceled = false;
    countdownRemaining = 10;
    isTranscoding = true;
    transcodeOffset = 0;
    transcodeDuration = (ep.toplam && ep.toplam > 1) ? ep.toplam : 0;
    isSeekingTranscode = false;
    hizIndex = 0;
    videoElement.playbackRate = 1.0;
    document.getElementById("btnSpeed").innerText = "1.0x";

    const diziBaslik = ep.dizi_adi || (aktifDizi ? aktifDizi.baslik : "");
    const titleHeader = diziBaslik ? `${diziBaslik} • ${ep.etiket || ''} - ${ep.baslik || ''}` : (ep.baslik || 'Film');
    document.getElementById("playerTitleInfo").innerText = titleHeader;
    document.getElementById("skipIntroBtn").style.display = "none";
    document.getElementById("nextEpToast").style.display = "none";
    document.getElementById("btnAudioToggle").style.display = "none";
    document.getElementById("btnSubToggle").innerText = "Altyazı: Aranıyor... ▾";
    document.getElementById("timeCurrent").innerText = "00:00";
    document.getElementById("timeDuration").innerText = formatTime(transcodeDuration || 0);
    document.getElementById("timelineFill").style.width = "0%";
    subOverlay.innerHTML = "";
    subOverlay.style.display = "none";
    bolumCekmecesiniKapat();

    const epIcerikKey = icerikAnahtariOlustur(ep);
    const [dbSaniye, kayitliAyar] = await Promise.all([
        pywebview.api.son_saniyeyi_getir(ep.tam_yol, epIcerikKey),
        (aktifYapimKey && pywebview.api.yapim_ayari_getir)
            ? pywebview.api.yapim_ayari_getir(aktifYapimKey).catch(() => ({}))
            : Promise.resolve({})
    ]);
    if (epToken !== aktifEpisodeToken) return;

    aktifYapimAyarlari = (kayitliAyar && typeof kayitliAyar === "object") ? kayitliAyar : {};
    if (typeof aktifYapimAyarlari.oynatma_hizi === "number" && aktifYapimAyarlari.oynatma_hizi > 0) {
        const eslesenHizIdx = hizlar.findIndex(h => Math.abs(h - aktifYapimAyarlari.oynatma_hizi) < 0.01);
        if (eslesenHizIdx !== -1) hizIndex = eslesenHizIdx;
        videoElement.playbackRate = aktifYapimAyarlari.oynatma_hizi;
        document.getElementById("btnSpeed").innerText = aktifYapimAyarlari.oynatma_hizi + "x";
    }
    if (aktifYapimAyarlari.altyazi_tercihi === "off") {
        kullaniciAltyaziSecti = true;
        kayitliAltyaziUygulandi = true;
        altyaziAktif = false;
        aktifSubtitleId = "off";
        document.getElementById("btnSubToggle").innerText = "Altyazı: Kapalı ▾";
    }

    let hamHedefSaniye = (typeof dbSaniye === 'number' && dbSaniye > 1) ? dbSaniye : (ep.kaldigi > 1 ? ep.kaldigi : 0);
    if (transcodeDuration > 5 && hamHedefSaniye >= transcodeDuration - 3) {
        hamHedefSaniye = 0;
    } else if (transcodeDuration > 0 && transcodeDuration <= 15 && hamHedefSaniye >= transcodeDuration - 1) {
        hamHedefSaniye = 0;
    }
    const hedefSaniye = hamHedefSaniye;

    const epImdbId = (ep && ep.stremio_id && String(ep.stremio_id).startsWith("tt"))
        ? String(ep.stremio_id).split(":")[0]
        : (aktifDizi && aktifDizi.id && String(aktifDizi.id).startsWith("tt") ? String(aktifDizi.id) : null);
    const epSezonNo = (ep && ep.sezon !== undefined && ep.sezon !== null) ? ep.sezon : null;
    const epBolumNo = (ep && ep.bolum !== undefined && ep.bolum !== null) ? ep.bolum : null;
    const epItemType = (ep && ep.type) ? ep.type : (aktifDizi && aktifDizi.type ? aktifDizi.type : "series");

    document.getElementById("timeCurrent").innerText = formatTime(hedefSaniye);
    document.getElementById("timelineFill").style.width = (transcodeDuration > 0 ? Math.min(100, (hedefSaniye / transcodeDuration * 100)) : 0) + "%";

    // Kayıtlı WebGL keskinleştirme ayarı varsa onu, yoksa içerik türüne göre varsayılanı aktif et
    const varsayilanUpscale = aktifYapimAyarlari.keskinlestirme || (icerikTuruAnimeMi(null) ? "anime4k" : "cas");
    document.body.classList.add('player-active');
    playerView.style.display = "block";
    oynaticiKontrolGizlemePlanla();
    upscaleModuSec(varsayilanUpscale, true, false);

    // 1. Altyazı ve video analizini BEKLEMEDEN doğrudan 0s HLS akışını başlat
    const hlsIstek = pywebview.api.hls_baslat(ep.dosya_rel, hedefSaniye, aktifAudioIdx, true);

    // 2. Arka planda asenkron altyazı çıkarma/indirme ve dinamik <track> yoklamasını başlat
    if (window.pywebview && pywebview.api && pywebview.api.altyazi_hazirla) {
        pywebview.api.altyazi_hazirla(ep.tam_yol, epImdbId, epSezonNo, epBolumNo, epItemType)
            .catch(() => {});
        altyaziPollingBaslat(ep.tam_yol, epToken);
    }

    // 3. Süre, ses izleri ve intro bilgisini arka planda asenkron al
    pywebview.api.video_analiz_et(ep.tam_yol, epImdbId, epSezonNo, epBolumNo).then((analiz) => {
        if (epToken !== aktifEpisodeToken || !analiz) return;
        if (analiz.duration && analiz.duration > 0.5) {
            transcodeDuration = analiz.duration;
            document.getElementById("timeDuration").innerText = formatTime(transcodeDuration);
        }
        if (analiz.cues) {
            aktifVideoCues = analiz.cues;
        }
        if (analiz.audio_tracks && analiz.audio_tracks.length > 0) {
            aktifAudioTracks = analiz.audio_tracks;
            const audioBtn = document.getElementById("btnAudioToggle");
            audioBtn.style.display = "inline-block";
            audioBtn.innerText = `Ses: ${aktifAudioTracks[0].label} ▾`;

            if (aktifYapimAyarlari.ses_tercihi && aktifAudioTracks.length > 1) {
                const eslesenSes = kayitliSesTercihineUygunBul(aktifAudioTracks, aktifYapimAyarlari.ses_tercihi);
                if (eslesenSes && eslesenSes.index !== aktifAudioIdx) {
                    sesIziniSec(eslesenSes.index, false);
                }
            }
        }
        if (!aktifYapimAyarlari.keskinlestirme && icerikTuruAnimeMi(analiz) && aktifUpscaleModu !== "anime4k") {
            upscaleModuSec("anime4k", true, false);
        }
    }).catch(() => {});

    let hlsRes = null;
    try {
        hlsRes = await hlsIstek;
    } catch (err) {
        if (window.pywebview && pywebview.api && pywebview.api.oynatici_hata_logla) {
            pywebview.api.oynatici_hata_logla("HLS_INIT_ERR", String(err), ep.dosya_rel);
        }
    }
    if (epToken !== aktifEpisodeToken || oynatmaToken !== aktifOynatmaToken) return;

    if (!hlsRes || hlsRes.durum !== "basarili" || !hlsRes.url) {
        hudGoster((hlsRes && hlsRes.mesaj) || "Video akışı başlatılamadı.");
        return;
    }

    transcodeOffset = 0;
    const localSeek = typeof hlsRes.local_seek === "number" ? hlsRes.local_seek : hedefSaniye;
    bekleyenBaslangicSeek = localSeek > 0.2 ? localSeek : 0;
    aktifHlsSessionId = hlsRes.session_id;

    const streamUrl = hlsRes.url;
    hlsKaynaginiBagla(streamUrl);

    videoElement.onloadedmetadata = () => {
        if (epToken !== aktifEpisodeToken || oynatmaToken !== aktifOynatmaToken) return;
        bekleyenBaslangicSeekUygula();
        const hedefHiz = (typeof aktifYapimAyarlari.oynatma_hizi === "number" && aktifYapimAyarlari.oynatma_hizi > 0)
            ? aktifYapimAyarlari.oynatma_hizi
            : (hizlar[hizIndex] || 1.0);
        videoElement.playbackRate = hedefHiz;
        isSeekingTranscode = false;
        const toplam = getToplamZaman();
        document.getElementById("timeDuration").innerText = formatTime(toplam);
        videoTrackleriniSenkronizeEt(aktifSubtitleTracks);
        textTracksSenkronizeEt();
        altyaziVeZamanGuncelle();
        if (aktifUpscaleModu !== "off") {
            webglBoyutHesapla(true);
            webglRenderBaslat();
        }

        const savedVol = parseFloat(kullaniciAyarlar.player_volume || "0.8");
        videoElement.volume = savedVol;
        document.getElementById("volSlider").value = savedVol;

        videoElement.play().then(() => {
            document.getElementById("playIcon").style.display = "none";
            document.getElementById("pauseIcon").style.display = "block";
            oynaticiKontrolGizlemePlanla();
        }).catch((err) => {
            if (window.pywebview && pywebview.api && pywebview.api.oynatici_hata_logla) {
                pywebview.api.oynatici_hata_logla("AUTOPLAY_ERR", String(err), streamUrl);
            }
        });
    };

    videoElement.onended = () => { 
        if (!countdownCanceled) sonrakiBolumeGec(); 
    };

    saveTimer = setInterval(() => {
        if (!videoElement.paused) {
            const suan = getSuanZaman();
            const toplam = getToplamZaman();

            document.getElementById("timeCurrent").innerText = formatTime(suan);
            document.getElementById("timelineFill").style.width = (toplam > 0 ? (suan / toplam * 100) : 0) + "%";

            if (Date.now() - sonPeriyodikKayitMs >= 2000) {
                ilerlemeyiAnindaKaydet(true);
            }

            if (altyaziAktif && aktifCues.length > 0) {
                const aktifCue = aktifCues.find(c => suan >= c.start && suan <= c.end);
                if (aktifCue && aktifCue.text) {
                    subOverlay.innerHTML = aktifCue.text;
                    subOverlay.style.display = "block";
                } else { subOverlay.style.display = "none"; }
            } else { subOverlay.style.display = "none"; }

            if (aktifVideoCues.intro_start !== null && aktifVideoCues.intro_end !== null) {
                if (suan >= aktifVideoCues.intro_start && suan < aktifVideoCues.intro_end) {
                    document.getElementById("skipIntroBtn").style.display = "block";
                } else {
                    document.getElementById("skipIntroBtn").style.display = "none";
                }
            } else {
                document.getElementById("skipIntroBtn").style.display = "none";
            }

            const sonraki = sonrakiBolumuBul();
            if (sonraki && !countdownCanceled) {
                let creditsGoster = false;
                if (aktifVideoCues.credits_start !== null) {
                    creditsGoster = suan >= aktifVideoCues.credits_start;
                } else {
                    creditsGoster = (toplam - suan <= 20) && toplam > 40;
                }

                if (creditsGoster) {
                    const toast = document.getElementById("nextEpToast");
                    if (toast.style.display !== "flex") {
                        toast.style.display = "flex";
                        document.getElementById("nextEpToastName").innerText = `${sonraki.etiket} - ${sonraki.baslik}`;
                        countdownRemaining = 10;
                        document.getElementById("nextEpCountdownSec").innerText = countdownRemaining;
                        document.getElementById("nextCountdownFill").style.width = "100%";

                        countdownInterval = setInterval(() => {
                            countdownRemaining -= 1;
                            if (countdownRemaining <= 0) {
                                clearInterval(countdownInterval);
                                sonrakiBolumeGec();
                            } else {
                                document.getElementById("nextEpCountdownSec").innerText = countdownRemaining;
                                document.getElementById("nextCountdownFill").style.width = (countdownRemaining * 10) + "%";
                            }
                        }, 1000);
                    }
                }
            }
        }
    }, 1000);
}

async function oynaticiKapat() {
    aktifOynatmaToken++;
    aktifEpisodeToken++;
    if (saveTimer) { clearInterval(saveTimer); saveTimer = null; }
    if (countdownInterval) { clearInterval(countdownInterval); countdownInterval = null; }
    if (subPollTimer) { clearInterval(subPollTimer); subPollTimer = null; }
    clearTimeout(seekDebounceTimer);

    // HLS ve <video> kaynağını sıfırlamadan hemen önce geçerli süreyi senkron kaydet
    await ilerlemeyiAnindaKaydet(true);
    aktifBolum = null;
    bekleyenBaslangicSeek = 0;
    seekKareKorumasiIptal();

    videoElement.pause();
    videoElement.onloadedmetadata = null;
    videoElement.onended = null;
    videoElement.onerror = null;

    hlsOynaticiTemizle();
    videoTrackleriniTemizle();
    videoElement.removeAttribute("src");
    videoElement.load();
    try {
        if (window.pywebview && pywebview.api && pywebview.api.oynatici_durdur) {
            pywebview.api.oynatici_durdur();
        }
    } catch (e) {}
    webglRenderDurdur();
    if (upscaleCanvas) upscaleCanvas.style.display = "none";
    subOverlay.innerHTML = "";
    subOverlay.style.display = "none";
    playerView.style.display = "none";
    document.body.classList.remove('player-active');
    acikMenuleriKapat();
    aktifYapimKey = null;
    aktifYapimAyarlari = {};
    kayitliAltyaziUygulandi = false;
    altyaziSenkronCalisiyor = false;
    aktifHlsSessionId = null;
    aktifCues = [];
    aktifAudioTracks = [];
    aktifAudioIdx = 0;
    aktifSubtitleTracks = [];
    aktifSubtitleId = "off";
    isTranscoding = false;
    isSeekingTranscode = false;
    transcodeOffset = 0;
    transcodeDuration = 0;

    // Arayüzdeki "İzlemeye Devam Et" şeridini ve bölüm listesini bekleme olmadan hemen güncelle
    devamEdenlerSeridiniCiz();
    if (aktifSekme === 'detail' && aktifDizi && aktifDizi.sezonlar && Object.keys(aktifDizi.sezonlar).length > 0) {
        sezonBolumleriniCiz();
    }

    pywebview.api.tam_ekrandan_cik();

    pywebview.api.kutuphane_senkronize_et().then(res => {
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