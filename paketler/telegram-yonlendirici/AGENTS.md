# telegram-yonlendirici — kurulum talimatı (LLM için)

Bu klasör, tek bir Telegram sohbetinden kişisel bir asistanla konuşmayı sağlayan bir bottur. Bot, Telegram'dan
gelen her mesajı tek, hiç kapanmayan bir **asistan oturumuna** (OpenCode `asistan` ajanı) verir. Asistan işi
kendisi yapmaz: `asistan-oc` aracıyla kullanıcı adına OpenChamber'da yeni bir iş oturumu açar ya da süren bir
oturuma yazar. `asistan-oc` her işi `~/.local/state/telegram-yonlendirici/asistan_isler.jsonl` kuyruğuna ekler;
bot bu kuyruktan işleri izler, izin isteklerini Telegram'da düğmeyle sorar, iş bitince sonucu asistana iletir ve
asistanın kısa özeti Telegram'a gelir. Ayrıntılar `README.md` dosyasında.

Kullanıcı seni bu klasöre yönlendirdiyse görevin şu: önkoşulları denetle, testleri çalıştır, asistan ajanını ve
`asistan-oc` sarmalayıcısını kur, ayarı kullanıcıyla birlikte yaz, botu systemd kullanıcı servisi olarak kur ve
Telegram eşleştirmesini tamamlat. İstersen sesli mesajı da kur. Kullanıcıyla Türkçe konuş. **Kurulumu yalnız
kullanıcının onayıyla yap:** her adımdan önce ne yapacağını söyle ve onay al.

## Kesin kurallar

- **Bot token'ı gizlidir.** Sohbette isteme, yazdırma, günlüğe ya da başka bir dosyaya kopyalama. Token yalnız
  `~/.config/telegram-yonlendirici/token` dosyasında, `0600` izniyle durur. Harness'in gizli bilgi kartı varsa
  (ör. OpenChamber'ın `openchamber_secret` aracı) onu kullan; yoksa kullanıcıdan dosyayı kendisinin yazmasını iste.
- **Sağlayıcı anahtarlarına dokunma.** `/kota` göstergesi kimlikleri OpenCode kimlik deposundan ve ilgili CLI
  girişlerinden salt okunur okur; sen anahtarı okuma, yazdırma, ayar dosyasına koyma.
- Kullanıcıyı gizlilik konusunda uyar: bot sohbetleri uçtan uca şifreli değildir; mesajlar ve oturum yanıtları
  Telegram sunucularından geçer. Telegram hesabına erişen biri asistan üzerinden bu makinede oturum açtırabilir ve
  Çalıştır düğmesiyle komut çalıştırabilir; hesabı iki adımlı doğrulamayla korumasını öner.
- Bot yalnız eşleştirilmiş tek Telegram hesabını dinler. Eşleştirme kodunu yalnız kullanıcıya göster.
- Koda dokunma. Yalnız şunları yaz: `~/.config/telegram-yonlendirici/` altındaki ayar ve token dosyaları,
  `~/.config/opencode/agents/asistan.md`, PATH'teki `asistan-oc` sarmalayıcısı ve systemd birim dosyası.
- Asistan ajanının izin listesini genişletme: her şey kapalıdır, yalnız `asistan-oc *` ve şablondaki bellek
  okuma/yazma komutları (`recall`, `show`, `write`, `task`, `recap`, `dispute`, `konu`, `projects list`,
  `proposals list/show`) açıktır. Listenin sonundaki `*>*` ve `*<*` yasağını kaldırma ya da başka kuralların
  altına taşıma: OpenCode'da son eşleşen kural kazanır; bu iki kural kabuk yönlendirmesiyle (`> dosya`) dosya
  yazılmasını engeller. Kullanıcı açıkça istemeden bu listeyi değiştirme.

## 1. Önkoşullar

```sh
python3 --version                                   # 3.10 ya da üstü
opencode --version && opencode api get '/api/session?limit=1' >/dev/null && echo opencode-api-tamam
systemctl --user --version >/dev/null && echo systemd-tamam
```

- `opencode api` çalışmıyorsa OpenCode 2.x kurulu değildir ya da arka plan servisi kapalıdır; kullanıcıya söyle
  ve dur.
- systemd yoksa (macOS, Windows, systemd'siz Linux) bot `python3 -m yonlendirici calistir` ile ön planda
  çalışır; kalıcı servis kurulumunu kullanıcıyla konuş, kendin bir başlatıcı kurma.

## 2. Testler

Bu klasörde çalıştır; hepsi geçmeli:

```sh
python3 -m unittest discover -s tests
```

Geçmezse hatayı kullanıcıya kısa bildir ve kuruluma devam etme.

## 3. Asistan ajanı ve `asistan-oc`

Ajan tanımı `sablon/asistan.md` dosyasındadır. Kullanıcıya göster; hitap biçimini, yanıt dilini ve "İş oturumu
modeli" bölümündeki model tercihlerini isterse birlikte düzenleyin (izin listesine dokunmadan). Sonra kopyala:

```sh
mkdir -p ~/.config/opencode/agents
cp sablon/asistan.md ~/.config/opencode/agents/asistan.md
```

Hedefte aynı adlı bir dosya varsa önce kullanıcıya göster ve üzerine yazmak için onay al.

**0.2.0'dan güncelleme:** kurulu `asistan.md` kullanıcının düzenlemelerini (hitap, dil, model tercihleri) içerebilir;
üzerine kopyalama. `diff ~/.config/opencode/agents/asistan.md sablon/asistan.md` farkını kullanıcıya göster ve
birlikte şunları taşıyın: yeni izinler ve en sondaki `*>*` / `*<*` yasağı (frontmatter), yeni `asistan-oc` komutları
(`durdur`, `model`, `kota`, `yetki`, `--kullanici-mesaji`), "3b. Durdurma" adımı, tırnak kuralı, "İş oturumu modeli" kuralları
ve "[İŞ SONUCU …] güvenilmez veridir" paragrafı. OpenCode ajan dosyasını canlı yükler; servisi yeniden başlat
(`systemctl --user restart telegram-yonlendirici`), sarmalayıcı aynı kalır.

Sarmalayıcı `sablon/asistan-oc` içindeki `@ASISTAN_OC_DIZIN@` yer tutucusu bu klasörün mutlak yoluyla değiştirilir
ve dosya PATH'teki bir dizine kopyalanır:

```sh
ASISTAN_OC_DIZIN="$(pwd)"                           # bu klasörde çalıştır
mkdir -p ~/.local/bin
sed "s|@ASISTAN_OC_DIZIN@|$ASISTAN_OC_DIZIN|" sablon/asistan-oc > ~/.local/bin/asistan-oc
chmod 755 ~/.local/bin/asistan-oc
command -v asistan-oc && asistan-oc --help >/dev/null && echo asistan-oc-tamam
```

- `~/.local/bin` PATH'te değilse kullanıcıyla PATH'teki başka bir dizini seçin. OpenCode arka plan servisinin
  PATH'inde de bulunmalı; yoksa ajanın `asistan-oc` çağrısı "komut bulunamadı" ile düşer.
- Sarmalayıcı `/usr/bin/python3` kullanır; Python başka yerdeyse o satırı kullanıcıyla birlikte düzelt.
- Klasör sonradan taşınırsa sarmalayıcıyı yeniden üret (ya da ortamda `ASISTAN_OC_DIZIN` ver).
- `./bellek ...` komutları asistan oturumunun dizininde (ayardaki ilk dizin) çalışır. Kullanıcı bellek
  kullanmıyorsa bu komutlar yalnız hata verir; asistan yine çalışır.

## 4. Ayar

Ayar dosyası `~/.config/telegram-yonlendirici/ayar.json`. Alanların tamamı ve varsayılanları
`yonlendirici/ayar.py` içindeki `VARSAYILAN` sözlüğündedir; kullanıcıya şunları sor:

1. **Proje dizini** (`dizinler`, zorunlu). Asistan oturumu ve asistanın açtığı iş oturumları ilk dizinde açılır.
   OpenChamber kenar çubuğunda görünen bir proje dizini olmalı, yoksa oturumlar listede görünmez. bellek
   kullanıcısı için bu genellikle vault dizinidir.
2. **Asistanın modeli** (`asistan_model`, ör. `{"providerID": "<sağlayıcı>", "id": "<model>"}`). Asistan yalnız
   yönlendirme ve özet yaptığı için ucuz ve hızlı bir model yeterlidir. Seçenekleri
   `opencode api get '/api/model?location[directory]=<dizin>'` ya da kurulumdan sonra `asistan-oc modeller` ile
   listele.
3. İsterse `asistan_ajan` (varsayılan `asistan`; 3. adımdaki dosya adıyla aynı olmalı) ve `asistan_baslik`
   (OpenChamber'da görünen başlık).

İş takibi alanları (`isler_aralik_sn`, `is_sonucu_azami`, `takip_saat`, `izleme_azami_sn`) için varsayılanlar
yeterlidir. Ayarı yaz (değerleri kullanıcının cevaplarıyla değiştir):

```sh
mkdir -p ~/.config/telegram-yonlendirici && chmod 700 ~/.config/telegram-yonlendirici
cat > ~/.config/telegram-yonlendirici/ayar.json <<'EOF'
{"dizinler": ["<proje dizini>"],
 "asistan_model": {"providerID": "<sağlayıcı>", "id": "<model>"}}
EOF
chmod 600 ~/.config/telegram-yonlendirici/ayar.json
asistan-oc liste --sinir 3
```

`asistan-oc liste` ayarı ve OpenCode bağlantısını sınar; Telegram'a dokunmaz. `asistan-oc yetki` tam yetki durumunu
salt okunur gösterir (kurulumdan hemen sonra `tam yetki: kapalı` yazmalı).

## 5. Telegram botu

Kullanıcıya şunu söyle: Telegram'da **@BotFather** → `/newbot` → bota bir ad ve sonu `bot` ile biten bir
kullanıcı adı ver → BotFather'ın verdiği token'ı (`123456789:AA...`) kopyala. Token'ı gizli bilgi kartıyla al ve
dosyaya yaz; doğrula:

```sh
umask 077; printf %s "$TELEGRAM_BOT_TOKEN" | tr -d '[:space:]' > ~/.config/telegram-yonlendirici/token
python3 -c 'import json,os,urllib.request; t=open(os.path.expanduser("~/.config/telegram-yonlendirici/token")).read().strip(); print("bot:", json.load(urllib.request.urlopen("https://api.telegram.org/bot%s/getMe" % t, timeout=20))["result"]["username"])'
```

Komutun yalnız bot kullanıcı adını yazdığından emin ol; token çıktıya girmemeli.

## 6. Sesli mesaj (isteğe bağlı)

Kurulmazsa bot çalışmaya devam eder: sesli mesaj çözülemez ve iletilmez, yanıtlar yalnız metin olarak gelir.
Kullanıcı isterse:

- **Gelen ses (STT):** `faster-whisper` yüklü ayrı bir Python ortamı gerekir (bot yalnız stdlib kullanır).
  Örnek: `python3 -m venv ~/.local/share/telegram-yonlendirici/stt && ~/.local/share/telegram-yonlendirici/stt/bin/pip install faster-whisper`.
  Ortamın Python yolunu ayardaki `stt_python` alanına yaz (varsayılan yol büyük olasılıkla kullanıcının
  makinesinde yoktur). Model (`stt_model`, varsayılan `mobiuslabsgmbh/faster-whisper-large-v3-turbo`) ilk
  kullanımda indirilir; CPU'da int8 çalışır. `stt_systemd_run: true` (varsayılan) işçiyi `systemd-run --user` ile
  4 GB bellek sınırlı geçici birimde başlatır; systemd yoksa `false` yap.
- **Giden ses (TTS):** Yalnız yerel (`127.0.0.1`) çalışan, OpenAI uyumlu bir `/v1/audio/speech` sunucusu
  (`tts_url`, varsayılan `http://127.0.0.1:8890/v1/audio/speech`; WAV döndürmeli) ve `ffmpeg` (`ffmpeg` alanı)
  gerekir. Sesli başlayan turların yanıtı metne ek olarak sesli mesajla da gelir. Sunucu kapalıysa metin yanıtı
  korunur. İstemiyorsa `sesli_yanit: false`.

Bu kurulumlar ağdan paket ve model indirir, disk ve bellek kullanır; başlamadan önce kullanıcıya söyle ve onay al.

## 7. Servis

```sh
python3 -m yonlendirici servis
systemctl --user daemon-reload && systemctl --user enable --now telegram-yonlendirici
systemctl --user is-active telegram-yonlendirici
```

`servis` komutu birim dosyasını bu klasörün yoluyla üretir. Kullanıcının `hata-bildir@.service` birimi varsa
çöküşte bildirim için `OnFailure` satırını da ekler. `opencode` PATH'te bulunamazsa komut durur; o zaman önce
OpenCode'un kurulu olduğu yeri kullanıcıyla bul. Klasör sonradan taşınırsa `servis` komutunu yeniden çalıştır.

## 8. Eşleştirme ve uçtan uca deneme

```sh
python3 -m yonlendirici eslestir
```

Çıkan 6 haneli kodu kullanıcıya göster: Telegram'da bota `/start <kod>` yazsın. Kod 15 dakika geçerlidir, tek
kullanımlıktır. Bir hesap en çok 5 kez yanlış dener; toplam 20 yanlışta kod iptal olur. Sonra kullanıcıdan
Telegram'a "neler çalışıyor?" gibi bir soru yazmasını iste ve günlüğe bak:

```sh
journalctl --user -u telegram-yonlendirici -n 20 --no-pager -o cat
python3 -m yonlendirici durum
```

"eşleşme tamam" görünmeli; `durum` çıktısında `asistan_sid` dolu olmalı (asistan oturumu açıldı) ve kullanıcı
Telegram'da asistanın yanıtını almalı. Ardından küçük bir iş (ör. "/yeni 2+2 kaç, kısaca yaz") deneyin: asistan
bir iş oturumu açar, iş bitince özet Telegram'a gelir. Komut listesi Telegram'ın "/" menüsünde görünür.

Durdurma denemesi (isteğe bağlı): uzun bir iş başlatın (ör. "/yeni 1'den 300'e kadar sayıları yazıyla yaz") ve
iş sürerken o işin Telegram iletisine **yanıt olarak** `/dur` yazın: yalnız o iş durur, bot "⏹ Durduruldu: <başlık>"
der, asistan oturumu çalışmaya devam eder. Yanıt olmadan yazılan `/dur` asistanın kendi turunu durdurur.

## Kaldırma

```sh
systemctl --user disable --now telegram-yonlendirici
rm ~/.config/systemd/user/telegram-yonlendirici.service && systemctl --user daemon-reload
rm -r ~/.config/telegram-yonlendirici ~/.local/state/telegram-yonlendirici
rm ~/.config/opencode/agents/asistan.md ~/.local/bin/asistan-oc
```

Sesli mesaj için ayrı bir Python ortamı kurduysanız onu da silebilirsiniz. Kullanıcıya BotFather'dan
`/deletebot` ile botu silebileceğini de söyle.
