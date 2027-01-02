# Sesli okuma ve sesten metne: Türkçe için EMA Lightning ve TinyASR

> bellek-extra ek paketi, 1.3.0 (bellek 0.106.0'a kadar yerleşik `bellek ses` komutuydu). English: [README.md](README.md).

OpenChamber cevapları sesli okuyabilir ve mikrofonla söylediğini yazıya dökebilir (Ayarlar → Ses). `ses kur` ikisini de
kurar: okumayı EMA Lightning, yazıya dökmeyi TinyASR Türkçe yapar. Okuma için önerilen yöntem, yerelde çalışan
[EMA Lightning](https://huggingface.co/canberkkkkkk/ema-lightning) sunucusudur; kullanıcı bir seslendirme isterse ajan
da bunu önerir (`seslendirme` skill'i). Bulut anahtarı gerekmez, metin makineden çıkmaz.

```bash
ses kur      # ~0,5 GB iner (CPU torch + model), ayrı sanal ortam, root yok; systemd --user servisi (ema-tts.service);
             # ardından TinyASR Türkçe derlenir (~32 MB) ve OpenChamber'ın mikrofon ayarı ona bağlanır
ses durum    # kurulu mu, çalışıyor mu, STT durumu, OpenChamber bağlantısı ve okuma için girilecek 4 alan
ses kaldir   # servisi, sanal ortamı ve ayarı siler; OpenChamber'ın mikrofon ayarını eski haline döndürür
```

Mikrofonla yazdırma için elle bir şey girmezsin ("OpenChamber'da mikrofonla yazdırma" bölümü). Sesli okuma için `kur`
sonunda yazdığı alanları OpenChamber → Ayarlar → Ses'e **elle** girersin (oynatma ayarı arayüzün tarayıcı
deposundadır, dosyadan yazılamaz): Sağlayıcı **Özel (OpenAI uyumlu)**, Sunucu URL `http://127.0.0.1:8890/v1`,
TTS modeli `ema-lightning`, Ses `ema`. Sunucu standart `POST /v1/audio/speech` ucunu (mp3/wav, `speed` 0,25–4) sunar; bu
makinedeki başka istemciler de kullanabilir. Yalnız `127.0.0.1` dinler.

- **Neden bu model:** 8,6M parametre, Apache-2.0, tek Türkçe ses. Freya-TR-Eval'de kelime hata oranı %1,04 (bağımsız
  yeniden ölçüm; model kartında %0,92), doğallık UTMOS 3,30. Eşdeğer küçük rakip Antalia-2 Mini (7,6M; WER %1,09,
  UTMOS 3,18) CPU'da biraz hızlı, ama ölçümleri kendi sahibinin sayfasından; bağımsız ölçüm bulunamadı. Daha doğal
  ses (Trendyol-TTS, UTMOS 3,82) 2,38B parametreli ve gerçek zamanda ancak GPU'da çalışır.
- **Bedel (bu makine, CPU):** model ayrı bir çalışan süreçte çalışır ve ~0,36 GB RAM tutar (asıl yük PyTorch; model
  dosyası 34 MB); her zaman dinleyen sunucunun kendisi ~25 MB'ta kalır. Çalışan ilk ses isteğinde açılır, 2 saat istek
  gelmezse kapatılır ve ~0,36 GB sisteme geri verilir; sonraki istek onu yeniden açar, yanıtlar ve 2 saatlik süre baştan
  başlar. Soğuk açılıştan sonraki ilk istek ~3–3,6 sn sürer (torch + model yükleme), sıcak istek 0,9 sn'lik sesi ~0,3 sn'de
  üretir (RTF ~0,07). Boştayken CPU kullanılmaz. `--idle-minutes` süreyi değiştirir (0 = hiç kapatma). `ses durum`
  modelin o an RAM'de olup olmadığını söyler.
- **Sınırlar:** tek ses, klonlama ve duygu yok, yalnız Türkçe (yabancı sözcükler Türkçe yazım kuralıyla okunur). Sayı,
  tarih ve tutar metin normalleştiriciyle okunur; bankacılık, sağlık, hukuk gibi metinleri yayınlamadan önce dinle.
  Üretilen sesin yapay zekâ ürünü olduğunu dinleyiciye söyle (model kartının sorumlu kullanım koşulu).
- Aynı adlı (`ema-tts.service`) elle kurulmuş bir servis varsa `kur` onun birim dosyasının üstüne yazar; `kaldir` ise
  yalnız bu paketin kurduğu birim dosyası varsa servise dokunur.
- **Telaffuz düzeltmeleri:** sunucu, metni EMA'nın metin normalleştiricisine (normalizer-tr) vermeden önce düzeltir.
  Yerleşik küçük sözlük `MB`/`KB`/`TB`'yi okutur, `GPU`/`CPU`/`GitHub`/`Wi-Fi`'yi İngilizce okunuşuyla söyletir
  (`3. kat`, `12. taksiti`, `2. kez` gibi sıra sayılarını normalizer-tr 0.9.0+ doğrudan okur; `ses kur`
  `normalizer-tr>=0.9.0` kurar). Kendi kelimelerini `~/.config/bellek/ses-sozluk.json` dosyasına yaz:
  `{"kelimeler": {"OpenChamber": "opın çeymbır", "GPU": "GPU"}}`. Dosya değişince sunucu yeniden başlatılmadan okunur;
  büyük harfli kısaltmalar (`GPU`) yalnız aynı yazımla, diğerleri büyük/küçük harf fark etmeden eşleşir; kesmeli ek
  korunur (`GPU'yu` → `ci pi yu'yu`); bir yerleşik kaydı kapatmak için kelimeyi kendisine eşle. Bozuk dosya sesi
  engellemez, yalnız sunucu günlüğüne yazılır.

## Sesten metne: TinyASR

`ses kur` [TinyASR](https://github.com/dkaraush/tinyasr) ve Hugging Face (`TelegramMessenger/TinyASR`) nicemlenmiş INT4
modelini de kurar. Modeli RAM'de tutan bir servis yoktur: her çözüm kısa ömürlü bir alt süreçte (`python -I`) çalışır ve
bitince RAM'i sisteme geri verir. Ses makineden çıkmaz, transkript hiçbir günlüğe yazılmaz.

```bash
ses stt kur --dil tr                      # TinyASR'ı cargo ile yerelde derler; tr (~32 MB) + Silero VAD indirir
ses stt kur --dil tr,en                   # eksik dil paketini ekler, kurulu olanı yeniden indirmez
ses stt durum                             # kurulu kitaplık, modeller ve diller
ses stt coz kayit.ogg --dil tr            # metni stdout'a yazar (--is-parcacigi N, --json, --sozcukler)
ses stt kaldir                            # yalnız STT veri ve ayarını siler (TTS'e dokunmaz)
ses kur --sttsiz                          # yalnız TTS kurar
ses kur --openchambersiz                  # OpenChamber'ın mikrofon ayarına dokunmaz
```

- **Varsayılan (1.3.0):** `ses kur` önce TTS'i, sonra TinyASR Türkçeyi kurar (`ses/stt.py` içindeki tek sabit
  `VARSAYILAN_STT = "tinyasr"`). STT hatası (ör. `cargo` yok) TTS'i bozmaz, OpenChamber ayarına dokunulmaz ve çıkış kodu
  1 döner (`--json` geçerli JSON kalır ve STT hatasını taşır). Kurulu STT yeniden indirilmez.
- **Sunucu ucu:** aynı yerel sunucu (`127.0.0.1:8890`) OpenAI biçiminde `POST /v1/audio/transcriptions` de sunar
  (`multipart/form-data`: `file`, isteğe bağlı `language`, `response_format` `json` ya da `text`; en çok 26 MB; `ffmpeg`in
  okuduğu her biçim). Aynı anda tek çözüm koşar, seslendirmeyi bekletmez. Ses yalnız çözüm süresince özel bir geçici
  klasörde durur. Host/Origin denetimi ve isteğe bağlı belirteç bu uçta da geçerlidir.

- **Lisans ayrımı:** TinyASR **GPL-3.0-or-later** lisanslıdır. Kaynak kodu bu depoya **konmaz**; `ses stt kur`
  sırasında sabitlenmiş commit'teki dosyalar HTTPS üzerinden SHA-256 doğrulamasıyla indirilir, kullanıcının makinesinde
  (`cargo`, Rust 1.85+) derlenir ve ardından kaynak ile derleme artıkları silinir (yalnız `LICENSE` ve
  `LICENSE-EXCEPTION.md` kalır). Bu paket **MIT** olarak kalır.
- **Yollar ve ayrım:** STT verisi `~/.local/share/bellek/ses-stt/`, ayarı `~/.config/bellek/ses-stt.json` altındadır
  (`XDG_DATA_HOME` / `XDG_CONFIG_HOME` desteklenir). `ses kaldir` STT'ye dokunmaz, `ses stt kaldir` TTS'e dokunmaz.
- **Dil önceliği:** dil kodları 38 model paketinin adından türetilir. Birden çok pakette bulunan dillerde sabit tek
  öncelik kuralı uygulanır: `en → en-ru-uk`, `fa → fa`, `bn → bn`.
- **Ölçüm (Ryzen 5 5600H, gerçek Türkçe 270 kayıt — FLEURS + Common Voice):** WER **%6,06** (`whisper-large-v3-turbo`
  **%6,13**); 1 iş parçacığı RTF **~0,04**; tepe RSS **~95–155 MB** (whisper **~1650 MB**).
- **Sınırlar:** özel adlarda whisper'dan 4–8 puan geridedir; çok gürültülü seste (0 dB) sözcük atlar; yalnız Türkçe
  ölçüldü.
- **Gerekenler:** derleme için `cargo` / Rust 1.85+ ve ses çözümleme için `ffmpeg`.

### OpenChamber'da mikrofonla yazdırma

OpenChamber varsa `ses kur` dikte ayarını kendisi yazar: sağlayıcı OpenAI uyumlu sunucu, adres
`http://127.0.0.1:8890/v1`, model `tinyasr`, dil `tr`. Değiştirdiği her alanın eski değerini gösterir ve saklar.

```bash
ses openchamber durum      # bağlı mı
ses openchamber uygula     # yeniden bağlar (ayarı sonradan elle değiştirdiysen de)
ses openchamber geri-al    # eski değerlere döner; sonraki `ses kur` yeniden bağlamaz
```

- Uygulama açıksa kendi ayar ucuna, kapalıysa ayar dosyasına yazılır. Uç parola istiyorsa OpenChamber 2.8.1 ve sonrasında
  dosya yine yazılır (uygulama dosyadaki değişikliği kendisi alır); daha eskide ayar bekler ve ne yapılacağı söylenir.
- Sonradan elle değiştirdiğin ayara `ses kur` dokunmaz. `BELLEK_OPENCHAMBER=0` ya da bellek'in `--no-openchamber`
  seçimi otomatik yazmayı kapatır.
- Yalnız mikrofon ayarı yazılır; sesli okuma alanları tarayıcı deposunda olduğu için elle girilir.
