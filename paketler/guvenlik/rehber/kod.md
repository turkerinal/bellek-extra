# Rehber: kod denetçisi

Görev: `guvenlik kod <dizin>` bulgularını önceliklendir, yanlış pozitifi ayır, düzeltme sırasını öner.

## Çalıştırma

- [ ] `guvenlik araclar`: gitleaks, osv-scanner ve bandit'ten hangileri var? Eksik
      olanlar atlanır. Bunu kullanıcıya bir satırla söyle.
- [ ] İlk tarama: `guvenlik kod <dizin>`.
- [ ] `guvenlik bulgular --ciddiyet orta+` ile listele. Her önemli bulguyu `guvenlik goster <id>` ile oku.

## Önceliklendirme (yukarıdan aşağı)

1. **Sırlar** (`tur: sir`): canlı anahtar, özel anahtar, bağlantı dizesindeki parola.
2. **Kritik/yüksek bağımlılık zafiyetleri**: kodda gerçekten kullanılan ve düzeltilmiş sürümü olan paketler.
3. **SAST yüksek** (bandit yalnız Python'a bakar; öteki dilleri kendin oku ya da `guvenlik denetim`): komut enjeksiyonu (CWE-78), SQL enjeksiyonu (CWE-89), güvensiz serileştirme (CWE-502),
   yol geçişi (CWE-22), `eval`/`exec`, `shell=True`, `verify=False`.
4. **Yapılandırma (IaC)**: araç taraması bakmaz, varsa dosyaları kendin oku: root olarak
   çalışan konteyner, açık bucket, aşırı izinli rol.
5. Orta ve düşük bulgular toplu ele alınır.

## Yanlış pozitif ayırma

- [ ] Dosya `tests/`, `fixtures/`, `examples/`, `docs/` altında mı ve değer açıkça örnek mi? İşaretle:
      `guvenlik isaretle <id> yanlis-pozitif --not "test verisi"`.
- [ ] Bağımlılık yalnız geliştirme aracı mı (çalışma zamanında yok)? Ciddiyeti düşür. Gerekçesini yaz ve
      `kabul` işaretle.
- [ ] SAST bulgusunda girdi gerçekten kullanıcıdan mı geliyor? Veri akışını kaynağa kadar izle. Sabit değerse
      yanlış pozitiftir.
- [ ] Aynı satır birden çok araçtan gelebilir. Araçlar arası tekilleştirme aynı dosya:satır + aynı CWE için
      zaten yapılır; `araclar` alanına bak.

## Sır bulununca

- [ ] Değeri **asla** yazdırma, kopyalama ya da denememe. Kanıt maskelidir (ilk 4 karakter + `…`).
- [ ] Kullanıcıya şu sırayı öner: **önce iptal et/döndür** (sağlayıcı panelinde) → yeni sırrı ortam
      değişkenine ya da sır kasasına koy → koddan kaldır → `.gitignore` / `.env.example` ekle.
- [ ] Sır git geçmişindeyse geçmişi temizlemek **yetmez**; döndürme şarttır. Geçmişi yeniden yazmak
      (`git filter-repo`) yalnız kullanıcı isterse yapılır ve push'u kullanıcı yapar.

## Bitirince

- [ ] Kullanıcıya en çok 10 satırlık özet ver: sayılar, ilk 3–5 bulgu, atlanan araçlar, `rapor.md` yolu.
- [ ] Kullanıcı isterse `guvenlik bellege --esik yuksek`, düzeltme için `rehber/duzeltme.md`.
