# telegram-yonlendirici — kurulum talimatı (LLM için)

Bu klasör, tek bir Telegram sohbetinden birçok OpenCode/OpenChamber oturumunu yöneten bir bottur. Kullanıcı
Telegram'a ne yazarsa yazsın, bir karar modeli mesajın süren sohbete mi, yarım kalmış taze bir sohbete mi, yoksa
yeni bir sohbete mi ait olduğuna karar verir. Mesaj o oturuma gider, oturumun yanıtı Telegram'a geri gelir.
Ayrıntılar `README.md` dosyasında.

Kullanıcı seni bu klasöre yönlendirdiyse görevin şu: önkoşulları denetle, testleri çalıştır, ayarı kullanıcıyla
birlikte yaz, botu systemd kullanıcı servisi olarak kur ve Telegram eşleştirmesini tamamlat. Kullanıcıyla Türkçe
konuş. Her adımı kullanıcının onayıyla yap.

## Kesin kurallar

- **Bot token'ı gizlidir.** Sohbette isteme, yazdırma, günlüğe ya da başka bir dosyaya kopyalama. Token yalnız
  `~/.config/telegram-yonlendirici/token` dosyasında, `0600` izniyle durur. Harness'in gizli bilgi kartı varsa
  (ör. OpenChamber'ın `openchamber_secret` aracı) onu kullan; yoksa kullanıcıdan dosyayı kendisinin yazmasını iste.
- **EvrenLLM ve OpenCode anahtarlarına dokunma.** Bot anahtarı OpenCode kimlik deposundan salt okunur okur;
  sen anahtarı okuma, yazdırma, ayar dosyasına koyma.
- Kullanıcıyı gizlilik konusunda uyar: bot sohbetleri uçtan uca şifreli değildir; mesajlar ve oturum yanıtları
  Telegram sunucularından geçer.
- Bot yalnız eşleştirilmiş tek Telegram hesabını dinler. Eşleştirme kodunu yalnız kullanıcıya göster.
- Kodda değişiklik yapma; yalnız `~/.config/telegram-yonlendirici/` altındaki ayar ve token dosyalarını yaz.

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

## 3. Karar modeli

Bot önce EvrenLLM `clef` karar modelini dener; ayarda hesap yazılmamışsa OpenCode ayarındaki EvrenLLM
sağlayıcılarını (adresi `evren-llmapi` içeren) sırayla kullanır. Evren yoksa ya da hepsi hata verirse OpenCode
Go karar modeline (`opencode-go/gpt-6-luna-decision`) düşer. Hiçbiri yoksa bot her mesajda kullanıcıya düğmeyle
sorar; bu çalışır ama yorucudur. Hangisinin erişilebilir olduğunu 4. adımdan sonra `sina` komutuyla göreceksin.

Maliyet: karar başına ~480 token. Bildirimler, düğmeler ve biçim çevirisi LLM kullanmaz. Asıl harcama mesajın
gittiği oturumun kendi modelidir.

## 4. Ayar

Kullanıcıya iki şey sor:

1. **Oturumların açılacağı proje dizini** (`dizinler`). OpenChamber kenar çubuğunda görünen bir proje dizini
   olmalı, yoksa bottan açılan sohbetler listede görünmez. bellek kullanıcısı için bu genellikle vault dizinidir.
2. **Yeni sohbetin modeli** (`yeni_model`). Seçenekleri `opencode api get '/api/model?location[directory]=<dizin>'`
   ile listele; boş bırakılırsa OpenCode varsayılanı kullanılır.

Sonra ayar dosyasını yaz (örnek; değerleri kullanıcının cevaplarıyla değiştir):

```sh
mkdir -p ~/.config/telegram-yonlendirici && chmod 700 ~/.config/telegram-yonlendirici
cat > ~/.config/telegram-yonlendirici/ayar.json <<'EOF'
{"dizinler": ["<proje dizini>"], "yeni_model": {"providerID": "<sağlayıcı>", "id": "<model>"}}
EOF
chmod 600 ~/.config/telegram-yonlendirici/ayar.json
python3 -m yonlendirici sina "deneme mesajı"
```

`sina` adayları ve kararı yazar, Telegram'a dokunmaz. `KARAR: ... clef@<hesap>` görürsen karar modeli çalışıyor.
`KararHatasi` görürsen hangi adımın neden düştüğünü kullanıcıya söyle. Diğer alanlar için `README.md` → Ayar.

## 5. Telegram botu

Kullanıcıya şunu söyle: Telegram'da **@BotFather** → `/newbot` → bota bir ad ve sonu `bot` ile biten bir
kullanıcı adı ver → BotFather'ın verdiği token'ı (`123456789:AA...`) kopyala. Token'ı gizli bilgi kartıyla al ve
dosyaya yaz; doğrula:

```sh
umask 077; printf %s "$TELEGRAM_BOT_TOKEN" | tr -d '[:space:]' > ~/.config/telegram-yonlendirici/token
python3 -c 'import json,os,urllib.request; t=open(os.path.expanduser("~/.config/telegram-yonlendirici/token")).read().strip(); print("bot:", json.load(urllib.request.urlopen("https://api.telegram.org/bot%s/getMe" % t, timeout=20))["result"]["username"])'
```

Komutun yalnız bot kullanıcı adını yazdığından emin ol; token çıktıya girmemeli.

## 6. Servis

```sh
python3 -m yonlendirici servis
systemctl --user daemon-reload && systemctl --user enable --now telegram-yonlendirici
systemctl --user is-active telegram-yonlendirici
```

`servis` komutu birim dosyasını bu klasörün yoluyla üretir. Kullanıcının `hata-bildir@.service` birimi varsa
çöküşte bildirim için `OnFailure` satırını da ekler. `opencode` PATH'te bulunamazsa
komut durur; o zaman önce OpenCode'un kurulu olduğu yeri kullanıcıyla bul. Klasör sonradan taşınırsa `servis` komutunu yeniden çalıştır.

## 7. Eşleştirme ve uçtan uca deneme

```sh
python3 -m yonlendirici eslestir
```

Çıkan 6 haneli kodu kullanıcıya göster: Telegram'da bota `/start <kod>` yazsın. Kod 15 dakika geçerlidir, tek
kullanımlıktır. Bir hesap en çok 5 kez yanlış dener; toplam 20 yanlışta kod iptal olur. Sonra kullanıcıdan `/yeni 2+2 kaç?` yazmasını iste ve günlüğe bak:

```sh
journalctl --user -u telegram-yonlendirici -n 20 --no-pager -o cat
```

"eşleşme tamam" görünmeli; kullanıcı Telegram'da yanıtı almalı. Komut listesi Telegram'ın "/" menüsünde görünür.

## Kaldırma

```sh
systemctl --user disable --now telegram-yonlendirici
rm ~/.config/systemd/user/telegram-yonlendirici.service && systemctl --user daemon-reload
rm -r ~/.config/telegram-yonlendirici ~/.local/state/telegram-yonlendirici
```

Kullanıcıya BotFather'dan `/deletebot` ile botu silebileceğini de söyle.
