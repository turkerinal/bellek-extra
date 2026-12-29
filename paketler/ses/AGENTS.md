# ses — kurulum talimatı (LLM için)

Bu paket Türkçe metni yerelde seslendirir: [EMA Lightning](https://huggingface.co/canberkkkkkk/ema-lightning) modeli
için OpenAI uyumlu bir sunucu (`POST /v1/audio/speech`, yalnız `127.0.0.1`) kurar. Bulut anahtarı gerekmez, metin
makineden çıkmaz. bellek 0.106.0'a kadar motorun yerleşik `bellek ses` komutuydu; yollar aynıdır, eski kurulum
yeniden kurulmadan tanınır.

Kullanıcı sizi bu klasöre yönlendirdiyse göreviniz: testleri çalıştırmak, `ses` sarmalayıcısını ve `seslendirme`
skill'ini kurmak, sunucuyu kurmak ve bir deneme sesiyle çalıştığını göstermek. Kullanıcıyla
Türkçe konuşun.

## Kesin kurallar

- **Root yok.** Paket `sudo` çalıştırmaz; servis `systemd --user`'dır, sanal ortam `~/.local/share/bellek/ses/` altındadır.
  Sistem Python'una paket kurulmaz.
- **İndirme.** `ses kur` yaklaşık 0,5 GB indirir (CPU torch + model) ve sunucu ~0,5 GB RAM tutar. Kurmadan önce
  bunu kullanıcıya söyleyin. Paketi kurmasını istemesi onay sayılır; yeniden sormayın.
- Sesi proje klasörüne kaydedin, bellek kasasına (vault) değil.

## 1. Önkoşullar

```sh
python3 --version     # 3.11 ya da üstü
```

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
ses durum      # kurulu mu, çalışıyor mu, model RAM'de mi, STT durumu ve OpenChamber'a girilecek 4 alan
```

Kurulu değilse:

```sh
ses kur        # varsayılan (1.2.0): yalnız TTS kurar (sanal ortam + CPU torch + ema-lightning + ema-tts.service)
```

`ses kur` varsayılanı şimdilik yalnız TTS'tir (`ses/stt.py` içindeki tek `VARSAYILAN_STT = None` sabitiyle değişir).
STT de kurulacaksa `ses kur --stt` (ya da `VARSAYILAN_STT` doluysa kapatmak için `ses kur --sttsiz`) kullanılır;
STT sırasında çıkan bir hata TTS kurulumunu bozmaz.

`kur` sonunda yazdığı dört alanı (Sağlayıcı, Sunucu URL, TTS modeli, Ses) kullanıcı OpenChamber → Ayarlar → Ses'e elle
girer; bu ayar arayüzün tarayıcı deposundadır, ajan yazamaz.

## 6. Deneme

```sh
curl -s http://127.0.0.1:8890/v1/audio/speech -H 'Content-Type: application/json' \
  -d '{"input":"Merhaba, seslendirme çalışıyor.","response_format":"wav"}' -o deneme.wav
```

Dosyanın oluştuğunu ve boş olmadığını denetleyin; ses üretildi demeden önce dosyaya bakın.

## Kaldırma

```sh
ses kaldir     # servisi, sanal ortamı ve ayarı siler (yalnız bu paketin kurduğu birim dosyası varsa servise dokunur; STT'ye dokunmaz)
ses stt kaldir # yalnız STT veri ve ayarını siler (TTS'e dokunmaz)
rm ~/.local/bin/ses; rm -r ~/.claude/skills/seslendirme ~/.config/opencode/skills/seslendirme
```

## İsteğe bağlı: Sesten metne (TinyASR STT)

Kullanıcı yerel sesten metne (STT / transkript) de isterse `ses stt` komutlarını kullanın (veya TTS ile birlikte
`ses kur --stt`; kapatmak için `ses kur --sttsiz`). Varsayılan henüz yalnız TTS'tir (`ses/stt.py` içindeki tek
`VARSAYILAN_STT` sabitiyle değiştirilir). TinyASR **GPL-3.0-or-later** lisanslıdır; kaynak kodu bu depoda tutulmaz, kullanıcının makinesinde
`cargo` (Rust 1.85+) ile derlenir ve bu paket MIT kalır. Arka plan servisi açmaz; `ses stt coz` kısa ömürlü alt
süreçte çalışıp RAM'i geri verir (~95–155 MB tepe RSS, ~32 MB dil paketi, `ffmpeg` gerekir).

```sh
cargo --version && ffmpeg -version | head -n 1   # STT önkoşulları (Rust 1.85+ ve ffmpeg)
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
