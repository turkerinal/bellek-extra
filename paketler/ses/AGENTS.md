# ses — kurulum talimatı (LLM için)

Bu paket Türkçe metni yerelde seslendirir ve sesi yerelde yazıya döker: [EMA Lightning](https://huggingface.co/canberkkkkkk/ema-lightning)
ve TinyASR Türkçe için OpenAI uyumlu bir sunucu (`POST /v1/audio/speech` ve `/v1/audio/transcriptions`, yalnız
`127.0.0.1`) kurar, OpenChamber'ın mikrofonla yazdırma ayarını ona bağlar. Bulut anahtarı gerekmez, metin ve ses
makineden çıkmaz. bellek 0.106.0'a kadar motorun yerleşik `bellek ses` komutuydu; yollar aynıdır, eski kurulum
yeniden kurulmadan tanınır.

Kullanıcı sizi bu klasöre yönlendirdiyse göreviniz: testleri çalıştırmak, `ses` sarmalayıcısını ve `seslendirme`
skill'ini kurmak, sunucuyu kurmak ve bir deneme sesiyle çalıştığını göstermek. Kullanıcıyla
Türkçe konuşun.

## Kesin kurallar

- **Root yok.** Paket `sudo` çalıştırmaz; servis `systemd --user`'dır, sanal ortam `~/.local/share/bellek/ses/` altındadır.
  Sistem Python'una paket kurulmaz.
- **İndirme.** `ses kur` yaklaşık 0,5 GB indirir (CPU torch + model), TinyASR'ı `cargo` ile derler (~32 MB dil paketi)
  ve sunucu ~0,5 GB RAM tutar. Kurmadan önce bunu kullanıcıya söyleyin. Paketi kurmasını istemesi onay sayılır; yeniden
  sormayın.
- **OpenChamber ayarı.** `ses kur` mikrofonla yazdırma ayarını değiştirirse eski değerleri yazar; bunları ve geri alma
  komutunu (`ses openchamber geri-al`) kullanıcıya iletin.
- Sesi proje klasörüne kaydedin, bellek kasasına (vault) değil.

## 1. Önkoşullar

```sh
python3 --version                                # 3.11 ya da üstü
cargo --version && ffmpeg -version | head -n 1   # sesten metne için (Rust 1.85+ ve ffmpeg)
```

`cargo` ya da `ffmpeg` yoksa kullanıcıya söyleyin: seslendirme yine kurulur, sesten metne kurulmaz. Yalnız seslendirme
isteniyorsa `ses kur --sttsiz` kullanın.

## 2. Testler

Bu klasörde çalıştırın; hepsi geçmeli (ağ ve torch gerekmez):

```sh
python3 -m unittest discover -s tests -q
```

Geçmezse hatayı kullanıcıya kısa bildirin ve kuruluma devam etmeyin.

## 3. Sarmalayıcı

```sh
SES_DIZIN="$(pwd)"
mkdir -p ~/.local/bin
sed "s|@SES_DIZIN@|$SES_DIZIN|" sablon/ses > ~/.local/bin/ses
chmod 755 ~/.local/bin/ses
ses --surum
```

`~/.local/bin` PATH'te değilse kullanıcıyla PATH'teki başka bir dizini seçin. Klasör sonradan taşınırsa sarmalayıcıyı
yeniden üretin (ya da ortamda `SES_DIZIN` verin).

## 4. Skill

Skill, ajana seslendirmenin ne zaman kullanılacağını söyler; bağlama yalnız tek satırlık açıklaması girer.

```sh
for d in ~/.claude/skills ~/.config/opencode/skills; do
  mkdir -p "$d/seslendirme" && cp sablon/skill/seslendirme/SKILL.md "$d/seslendirme/SKILL.md"
done
bellek ortak --uygula        # bellek varsa öteki CLI'lara da dağıtır; yoksa atlanır
```

Hedefte `SKILL.md` varsa önce kullanıcıya gösterin; kullanıcı düzenlemiş olabilir.

## 5. Sunucu

```sh
ses durum      # kurulu mu, çalışıyor mu, STT durumu, OpenChamber mikrofon bağlantısı ve okuma için girilecek 4 alan
```

Kurulu değilse ya da `ses durum` "sunucu eski sürüm" diyorsa (1.2.0 ve öncesinden geçiş; kurulu olan yeniden indirilmez):

```sh
ses kur        # TTS (sanal ortam + CPU torch + ema-lightning + ema-tts.service), TinyASR Türkçe, OpenChamber mikrofon ayarı
```

STT sırasında çıkan bir hata TTS kurulumunu bozmaz; `ses stt kur` ile yinelenir, ardından `ses openchamber uygula`
mikrofon ayarını bağlar.

Mikrofonla yazdırma ayarını `ses kur` kendisi yazar. Sesli okumanın dört alanını (Sağlayıcı, Sunucu URL, TTS modeli, Ses)
kullanıcı OpenChamber → Ayarlar → Ses'e elle girer; o ayar arayüzün tarayıcı deposundadır, ajan yazamaz.

## 6. Deneme

```sh
curl -s http://127.0.0.1:8890/v1/audio/speech -H 'Content-Type: application/json' \
  -d '{"input":"Merhaba, seslendirme çalışıyor.","response_format":"wav"}' -o deneme.wav
```

Dosyanın oluştuğunu ve boş olmadığını denetleyin; ses üretildi demeden önce dosyaya bakın. Aynı dosyayı yazıya dökerek
sesten metneyi de deneyin; yanıtta söylenen cümle görünmeli:

```sh
curl -s http://127.0.0.1:8890/v1/audio/transcriptions -F file=@deneme.wav -F model=tinyasr -F language=tr
```

## Kaldırma

```sh
ses kaldir     # servisi, sanal ortamı ve ayarı siler, OpenChamber mikrofon ayarını geri alır (yalnız bu paketin kurduğu birim dosyası varsa servise dokunur; STT'ye dokunmaz)
ses stt kaldir # yalnız STT veri ve ayarını siler (TTS'e dokunmaz)
rm ~/.local/bin/ses; rm -r ~/.claude/skills/seslendirme ~/.config/opencode/skills/seslendirme
```

## Sesten metne (TinyASR STT)

`ses kur` TinyASR Türkçeyi de kurar (`ses/stt.py` içindeki tek `VARSAYILAN_STT` sabiti). Dosya çözmek, dil eklemek ya da
yalnız sesten metneyi kurmak için `ses stt` komutlarını kullanın. TinyASR **GPL-3.0-or-later** lisanslıdır; kaynak kodu bu depoda tutulmaz, kullanıcının makinesinde
`cargo` (Rust 1.85+) ile derlenir ve bu paket MIT kalır. Model RAM'de tutulmaz; `ses stt coz` ve sunucunun
`/v1/audio/transcriptions` ucu kısa ömürlü alt süreçte çalışıp RAM'i geri verir (~95–155 MB tepe RSS, ~32 MB dil paketi, `ffmpeg` gerekir).

```sh
ses stt kur --dil tr                             # veya --dil tr,en; kurulu dili yeniden indirmez
ses stt durum                                    # kurulu modeller ve diller
ses stt coz kayit.wav --dil tr                   # metni stdout'a yazar (--json, --sozcukler)
```

- Yollar TTS'ten ayrıdır: `~/.local/share/bellek/ses-stt/` ve `~/.config/bellek/ses-stt.json`.
- Birden çok paketteki dillerde sabit öncelik: `en → en-ru-uk`, `fa → fa`, `bn → bn`.
- Ölçüm (Ryzen 5 5600H, gerçek Türkçe 270 kayıt FLEURS+Common Voice): WER %6,06 (whisper-large-v3-turbo %6,13),
  1 iş parçacığı RTF ~0,04, tepe RSS ~95–155 MB (~1650 MB). Sınırlar: özel adlarda whisper'dan 4–8 puan geride,
  çok gürültülü seste (0 dB) sözcük atlar, yalnız Türkçe ölçüldü.

Ayrıntılar: [README.tr.md](README.tr.md).
