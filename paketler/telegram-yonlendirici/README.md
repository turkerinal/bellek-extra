# telegram-yonlendirici

Tek Telegram sohbeti üzerinden birçok OpenCode/OpenChamber oturumu yönetir. Her mesajda karar modeli seçer:
süren sohbete devam mı, yarım kalmış taze bir sohbete dönüş mü, yoksa yeni sohbet mi? Mesaj seçilen oturuma
gider, oturumun yanıtı Telegram'a geri gelir.

Yalnız Python standart kütüphanesi kullanır. Gerekenler: Python 3.10+, OpenCode 2.x (`opencode api`),
bir Telegram botu (@BotFather) ve bir karar modeli (EvrenLLM `clef` ya da OpenCode Go karar modeli).

## Akış

1. Telegram mesajı gelir. Bot yalnız eşleştirilmiş hesabı dinler, başkalarına yanıt vermez.
2. Kurallar karar modelinden önce çalışır:
   - bot mesajına "Yanıtla" ile yazılırsa o oturuma gider,
   - `/kilit` açıksa aktif oturuma gider,
   - kısa onaylar (tamam, ok, devam, 1, 👍…) aktif oturuma gider,
   - aday yoksa yeni oturum açılır.
3. Adaylar: `dizinler` altındaki, arşivlenmemiş, kök (alt ajan olmayan), OpenChamber'da "Done" işaretlenmemiş
   ve son `taze_saat` içinde etkin oturumlar. Etkin zamanlanmış işlerin hedef oturumları ve `gizli_oturumlar`
   aday sayılmaz. Her aday karar modeline OpenChamber özetiyle (`assist.recap`) tanıtılır. Özet yoksa ilk ve
   son kullanıcı isteği kullanılır.
4. Karar modeli tek bir `choice` sorusu alır (s1..sN + yeni). Zincir: Evren `clef` (System One; hesaplar
   ayarda yazılı değilse OpenCode ayarındaki EvrenLLM sağlayıcıları sırayla), sonra OpenCode
   `generate/decisions` (opencode-go karar modeli). Olasılık `esik` altında kalırsa bot düğmelerle sorar.
5. Mesaj oturuma `POST /api/session/:id/prompt` ile gider; sonuna "Telegram'dan geldi, kısa yaz" notu eklenir
   (`telegram_notu`). Bot, mesajdan sonraki ilk `idle` kaydını bekler, son asistan metnini (düşünme ve araç
   parçaları olmadan) düz metne çevirip Telegram'a yollar. İzin istekleri düğmeyle sorulur (bir kez / her zaman
   / reddet). Formlar bildirilir; bunlar OpenChamber'dan yanıtlanır.

## Kota göstergesi (/kota)

`/kota` tek mesajda kullanılan kotaları gösterir: Claude (Claude Code girişi; 5 saat ve haftalık), OpenCode Go
(5 saat, hafta, ay), EvrenLLM hesapları (günlük token) ve Antigravity CLI (`agy /usage`). 🟢 %80 altı, 🟡 %80-94,
🔴 %95 ve üstü; yanında yenilenme süresi yazar. **🔄 Yenile** düğmesi mesajı yerinde günceller. LLM çağrısı yapmaz:
her kaynak kendi kullanım ucundan okunur. Kimlikler yalnız okunur, yenilenmez, günlüğe yazılmaz; kimliği olmayan kaynak
gösterilmez. Kaynakları ve sırayı `kota_kaynaklari` ayarı belirler.

## Komut çalıştırma (Çalıştır düğmesi)

Oturumun yanıtı tek bir ` ```bash ` bloğuyla biterse (OpenChamber'ın "kullanıcının çalıştıracağı komut" kalıbı,
ör. `git push`), Telegram'daki yanıtın altında **▶ Çalıştır** ve **✖ Vazgeç** düğmeleri çıkar. Dokununca komut
oturumun klasöründe, girdisiz ve `komut_azami_sn` (varsayılan 300) sınırıyla çalışır. Çıkış kodu ve çıktının sonu
Telegram'a gelir; aynı çıktı oturuma da gönderilir, ajan sonucu görüp devam eder. Düğmeler bir kez çalışır.
Komut düğme verisinde değil, bot durumunda saklanır; yalnız eşleştirilmiş hesap dokunabilir. Bu, Telegram hesabına
erişen birinin bu makinede komut çalıştırabilmesi demektir. Bot zaten oturumlara (kabuk erişimli ajanlara) mesaj
gönderebildiği için yeni bir yetki eklemez, ama hesabınızı iki adımlı doğrulamayla koruyun.

## Dayanıklılık

- Beklenen yanıtlar `durum.json` içindeki `izlenen` listesinde durur; servis yeniden başlarsa izleme kaldığı
  yerden sürer.
- Yanıt, mesajlar sayfa sayfa (en çok 2000 mesaj) bizim mesajımıza kadar okunarak bulunur; araç kullanan uzun
  turlarda da kaybolmaz. Mesajlar yalnız yeni bir `idle` görününce taranır; ilk dakikadan sonra yoklama seyrekleşir.
- OpenCode erişilemezse izleme `izleme_azami_sn` sonunda biter ve bildirilir.
- Aynı tura düşen iki mesaja tek yanıt gider.
- Eşleştirme kodu 15 dakika geçerlidir ve tek kullanımlıktır. Bir hesap en çok 5 kez yanlış dener, sonra yok
  sayılır (yabancı biri sahibin kodunu iptal ettiremez); toplam 20 yanlışta kod iptal olur.
- Mesaj oturuma ulaştıktan sonra Telegram iletisi gidemese de yanıt izlenir; çift gönderim olmaz.
- Beklenmedik ağ hatası (kopuk yanıt, araya giren HTML sayfası) ana döngüyü ve izlemeyi düşürmez.
- İzin istekleri oturum başına bir kez sorulur; ileti gidemezse sonraki yoklamada yeniden sorulur.
- `/kilit` açıkken "Yanıtla" ya da `/yeni` kilidi başka sohbete kaydırmaz.
- Bozuk `durum.json` kenara alınır (`durum.json.bozuk-<zaman>`); servis boş durumla açılır, yeniden eşleştirme
  gerekir.

## Ölçümler (2026-12-05)

- Evren `clef`: 16 mesajlık sınavda tek choice sorusuyla 16/16 doğru, medyan 0,82 sn. Aday başına ayrı soru
  15/16. Kısa onaylarda olasılık %50-57'de kaldığı için onlar kurala bağlandı.
- Karar başına maliyet: ~480 token (EvrenLLM günlük payından). Bildirimler, başlıklar, düğmeler ve Markdown →
  düz metin çevirisi kodla yapılır, LLM kullanmaz.
- Evren `laya`: aynı sınama sorusunda yanlış; zincirde yok.
- OpenCode Go karar modelleri (`jev-1.14`, `gpt-6-luna-decision`): haftalık pay dolu (402). `gemini-decision-1`
  bu kimlikle "Model not found" döndü. Pay sıfırlanınca sınanacak.
- Bilinen zayıflık: önceki yanıta "o zaman başla" gibi bağlama dayalı kısa cevaplar bazen belirsiz kalır
  (canlı örnek: %47); bot o zaman düğmeyle sorar. Kesin yönlendirme için bot mesajına "Yanıtla" ile yazın.

## Kurulum

```sh
mkdir -p ~/.config/telegram-yonlendirici && chmod 700 ~/.config/telegram-yonlendirici
# 1) token (0600) — @BotFather → /newbot
install -m 600 /dev/null ~/.config/telegram-yonlendirici/token   # sonra token'ı bu dosyaya yazın
# 2) ayar: en az oturumların açılacağı dizin
echo '{"dizinler": ["/yol/proje"]}' > ~/.config/telegram-yonlendirici/ayar.json
# 3) servis (Linux, systemd kullanıcı birimi; Python, bu klasör ve opencode'un yolu kurulumdan alınır)
python3 -m yonlendirici servis
systemctl --user daemon-reload && systemctl --user enable --now telegram-yonlendirici
# 4) eşleştirme: kodu Telegram'da /start <kod> olarak yazın
python3 -m yonlendirici eslestir
```

systemd olmayan sistemlerde `python3 -m yonlendirici calistir` ön planda çalışır.

Model ve efor: `/model` (sağlayıcı → model → efor düğmeleri ya da `/model claude-agent/opus high`), `/efor`
(modelin kendi efor seçenekleri). Aktif sohbete uygulanır; `/yeni`den sonra açılacak yeni sohbete.

Kuru çalıştırma (Telegram'sız, yalnız karar): `python3 -m yonlendirici sina "mesaj"`.

## Ayar (`~/.config/telegram-yonlendirici/ayar.json`)

| alan | anlam |
| --- | --- |
| `dizinler` | adayların arandığı proje dizinleri; yeni oturum ilkinde açılır (zorunlu) |
| `yeni_model`, `yeni_ajan` | yeni oturumun modeli (ör. `{"providerID": "claude-agent", "id": "sonnet"}`) ve ajanı |
| `taze_saat` | taze sayılan son etkinlik sınırı |
| `esik`, `belirsizde` | bu olasılığın altında `sor` (düğmeler) ya da `gonder` |
| `karar_zinciri` | karar modelleri sırası; Evren adımında `hesaplar` verilmezse kendiliğinden bulunur |
| `evren_base` | EvrenLLM adresi (kuruma özgü). Hesaplar yalnız bu sunucuyu gösteren sağlayıcılardan seçilir |
| `gizli_oturumlar` | aday dışı oturumlar (`/gizle` ekler) |
| `telegram_notu` | oturuma giden mesajın sonuna eklenen not; `""` kapatır |

## Gizlilik

Bot sohbetleri uçtan uca şifreli değildir. Mesajlar ve oturum yanıtları Telegram sunucularından geçer. Token
yalnız `token` dosyasında durur, günlüğe ve hata iletilerine yazılmaz (ağ hatalarında yalnız hata türü yazılır).
OpenCode hata iletileri Telegram'a gider; adreslerdeki `kullanıcı:parola@` kısmı maskelenir. EvrenLLM anahtarı OpenCode kimlik
deposundan salt okunur okunur, diske yazılmaz.

## Test

`python3 -m unittest discover -s tests`
