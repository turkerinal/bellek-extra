# evren-kota

EvrenLLM hesaplarının kotasını OpenChamber'ın **Kullanım** sayfasında gösteren OpenChamber uzantısı. Her hesap
için bir satır vardır: günlük kota (kullanılan yüzde, `%84`). Kısa hız sınırı satırı varsayılan olarak pasiftir (modeller yavaş yanıt verdiği için sınıra ulaşılmaz); göstermek için servis ortamında `EVREN_HIZ_SINIRI=1`.
Çubuk %80'de sarı, %95'te kırmızı olur.

## Kurulum

Bu klasörü indir, sonra kullandığın LLM'e (OpenCode, OpenChamber, Claude Code) şunu söyle:

> Bu klasördeki evren-kota uzantısını benim için kur.

LLM `AGENTS.md` dosyasındaki talimatı okur. EvrenLLM sağlayıcılarını bulur, eksik ya da hatalı ayarları
düzeltir, anahtarı göstermeden kotayı doğrular ve uzantıyı hazırlar. Sonunda OpenChamber'a nasıl
ekleyeceğini anlatır. EvrenLLM sağlayıcın hiç yoksa hazır şablondan (`sablon/opencode-saglayici.json`)
ekler; o durumda yalnız anahtarını OpenChamber'da girmen gerekir.

## Nasıl çalışır

- Hesap adları kodda yazılı değildir. `package.json` → `openchamber.contributes.quota.providers` listesindeki
  OpenCode sağlayıcıları hesaptır. OpenChamber bu listeyi kurulumda onayına sunar ve yalnız bu sağlayıcıların
  anahtarlarını servise verir.
- Servis her hesap için `GET https://evren-llmapi.ssyz.org.tr/v1/quota` okur. Anahtarı diske yazmaz,
  günlüğe basmaz. Bağımlılık ve derleme yoktur. Test: `node --test`.
- Renk notu: OpenChamber'ın renk eşikleri sabittir (50 sarı, 80 kırmızı) ve uzantı bunları değiştiremez.
  Bu yüzden servis gerçek yüzdeyi bu ölçeğe taşıyarak gönderir (0–80 → 0–50, 80–95 → 50–80,
  95–100 → 80–100). Çubuğun boyu bu ölçeğe göre çizilir; doğru yüzde satırdaki yazıdadır.
