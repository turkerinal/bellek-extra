# bellek-extra

**bellek** bellek motoru için isteğe bağlı ek paketler. **Yalnız `bellek-servis` kendiliğinden kurulur**
(bellek 0.133.0+ ile Linux'ta; sürümü ve özeti motorda sabittir; kapatmak: `./bellek extra kapat bellek-servis`).
Öteki her paket küçük ve kendi kendine yeten bir araçtır; yalnız kullanıcı istediğinde, paketin `AGENTS.md` dosyası
izlenerek kurulur. Bu istek onay sayılır, ajan ikinci kez sormaz.

## Paketler

| Paket | Ne yapar |
| --- | --- |
| [`openchamber-ayar`](paketler/openchamber-ayar) | Bellek ile gelen isteğe bağlı OpenChamber/OpenCode ayar eklentisini denetler ve etkinleştirir. |
| [`evren-kota`](paketler/evren-kota) | EvrenLLM hesaplarının günlük kotasını OpenChamber'ın Ayarlar → Kullanım sayfasında gösterir. |
| [`agy-kota`](paketler/agy-kota) | Antigravity CLI (`agy`) kotasını (Gemini ve Claude/GPT havuzları, 5 saatlik ve haftalık) Kullanım sayfasında gösterir. |
| [`guvenlik`](paketler/guvenlik) | Kendi uygulamalarınızın ve ev ağınızın güvenliği: siz isteyince çalışan kapsam bekçili taramalar (sırlar, bağımlılıklar, kod, web başlıkları/TLS, portlar, kayıtlı cihazlar, bu makine), aktif testler için bir kez verilen sahip onaylı yetkiler ve Cloudflare'in security-audit-skill'inden uyarlanan kaynak öncelikli ajan denetimi — kapsama defteri, bağımsız doğrulama ve bwrap kumu. Kurulacak yığın yok; bulgular düzeltme döngüsüne ve bellek görevlerine bağlanır. |
| [`telegram-yonlendirici`](paketler/telegram-yonlendirici) | Tek Telegram sohbetinde kişisel asistan: sürekli açık bir asistan oturumu sizin adınıza OpenCode/OpenChamber iş oturumları açar ya da süren oturumlara yazar. Bot işleri izler, izin isteklerini düğmeyle sorar ve asistanın kısa özetini geri getirir; bir işin iletisine yanıt olarak yazılan `"dur"` o işi doğrudan durdurur, diğer `"dur"` iletileri çalışan asistan turunu kesip bağlam notuyla asistana da iletilir. `/pano` model çağırmadan güncel bellek panosunu gösterir; `/kademe` hafif/orta/güçlü iş modellerini gösterir ve değiştirir. İsteğe bağlı olarak bellek'in uzak onay isteklerini yanıtlar (düğme, root eylemlerinde ek olarak 4 haneli kod; bellek 0.91.0+ gerekir). Sesli mesaj isteğe bağlı ve yereldir. Yalnız Python standart kütüphanesi; tek eşleştirilmiş hesabı dinler. |
| [`tarayici`](paketler/tarayici) | `bellek web` ve zamanlanmış görevlerin tarayıcısı (Linux). Ayrı bir profilde çalışır ve isterseniz açtığınız oturumu kullanır. Varsayılan olarak finans dışındaki genel web sitelerine erişir. `--site` ile erişimi sınırlayabilirsiniz. Motor sürücüyü onayınızla etkinleştirir. |
| [`bellek-servis`](paketler/bellek-servis) | bellek Linux'ta kendisi kurar: kasayı 15 dakikada bir denetleyen, güvenli onarım yapan ve doğrulanmış günlük yedek alan systemd kullanıcı zamanlayıcısı. Bot eşleşmişse Telegram bildirimi; yapay zekâ teşhisi varsayılan kapalı. |
| [`ses`](paketler/ses) | Türkçe metni yerelde EMA Lightning ile seslendirir (OpenChamber ve ajanlar için yalnız 127.0.0.1'de dinleyen OpenAI uyumlu sunucu) ve isteğe bağlı olarak TinyASR ile sesi yerelde metne çevirir (`ses stt`, kullanıcının makinesinde derlenir, arka plan servisi yok). Root ve bulut anahtarı gerekmez. |

Makine tarafından okunan dizin [`katalog.json`](katalog.json) dosyasıdır: her paket için sürüm, klasör, Türkçe ve
İngilizce kısa özet, tetikleyici ifadeler, gerekenler ve kurulum dosyası adı.

## Paket edinme

bellek ile:

```sh
bellek extra liste            # mevcut paketleri listeler
bellek extra goster <ad>      # bir paketin ayrıntısını gösterir
bellek extra kur <ad>         # paketi projeler klasörüne kopyalar
```

`bellek extra kur` bu depoyu klonlar, `katalog.json` okur, `paketler/<ad>` klasörünü projeler klasörüne kopyalar;
ardından ajan paketin `AGENTS.md` dosyasını okur ve uygular. Kurma isteğin onay sayılır, ikinci kez
sorulmaz. Kendi kararını isteyen adımlar yine sorulur: root komutu, jeton girme, uzak onayı ya da geniş yetkiyi açma,
dosyalarının üzerine yazma.

bellek olmadan: bu depoyu klonla ve bir LLM'e (OpenCode, OpenChamber, Claude Code, ...) `paketler/<ad>/AGENTS.md`
dosyasını göstererek "Bu klasördeki uzantıyı benim için kur" gibi bir istekte bulun.

## Paket ekleme

1. `paketler/` altında adı `^[a-z0-9][a-z0-9-]*$` kuralına uyan bir klasör aç.
2. LLM için yazılmış bir `AGENTS.md` ekle: paketin ne olduğu, önkoşulların nasıl kontrol edileceği, kurulum, test
   ve kesin kurallar (kimlik bilgisini yazdırma/kopyalama, kişisel veriye dokunma).
3. `katalog.json` dosyasına mevcutlarla aynı şemada bir kayıt ekle; tetikleyici ifadeleri bellek eşleştirebilsin
   diye küçük harf, Türkçe katlanmış ASCII yaz.
4. Testleri çalıştır: `python3 -m unittest discover -s tests -q`.
5. Kişisel veri yok: gerçek ad, e-posta adresi, mutlak ev yolu, API anahtarı yazma. `tests/test_katalog.py`
   içindeki gizlilik testi izlenen bütün metin dosyalarını tarar; mutlak kullanıcı ev yolu ya da yabancı bir
   e-posta adresi bulursa başarısız olur.

## Lisans

MIT — bkz. [LICENSE](LICENSE).
