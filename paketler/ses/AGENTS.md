# ses — kurulum talimatı (LLM için)

Bu paket Türkçe metni yerelde seslendirir: [EMA Lightning](https://huggingface.co/canberkkkkkk/ema-lightning) modeli
için OpenAI uyumlu bir sunucu (`POST /v1/audio/speech`, yalnız `127.0.0.1`) kurar. Bulut anahtarı gerekmez, metin
makineden çıkmaz. bellek 0.106.0'a kadar motorun yerleşik `bellek ses` komutuydu; yollar aynıdır, eski kurulum
yeniden kurulmadan tanınır.

Kullanıcı sizi bu klasöre yönlendirdiyse göreviniz: testleri çalıştırmak, `ses` sarmalayıcısını ve `seslendirme`
skill'ini kurmak, sunucuyu kullanıcı onaylarsa kurmak ve bir deneme sesiyle çalıştığını göstermek. Kullanıcıyla
Türkçe konuşun.

## Kesin kurallar

- **Root yok.** Paket `sudo` çalıştırmaz; servis `systemd --user`'dır, sanal ortam `~/.local/share/bellek/ses/` altındadır.
  Sistem Python'una paket kurulmaz.
- **İndirme onayı.** `ses kur` yaklaşık 0,5 GB indirir (CPU torch + model) ve sunucu ~0,5 GB RAM tutar. Kurmadan önce
  bunu kullanıcıya söyleyin ve onay alın.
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
ses durum      # kurulu mu, çalışıyor mu, model RAM'de mi; OpenChamber'a girilecek 4 alan
```

Kurulu değilse ve kullanıcı onayladıysa:

```sh
ses kur        # sanal ortam + CPU torch + ema-lightning + ema-tts.service (systemd --user)
```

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
ses kaldir     # servisi, sanal ortamı ve ayarı siler (yalnız bu paketin kurduğu birim dosyası varsa servise dokunur)
rm ~/.local/bin/ses; rm -r ~/.claude/skills/seslendirme ~/.config/opencode/skills/seslendirme
```

Ayrıntılar: [README.tr.md](README.tr.md).
