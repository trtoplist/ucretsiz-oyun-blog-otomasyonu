# Ücretsiz Oyun Blogger Taslak Otomasyonu

Bu paket, `freesteamkeyalma.blogspot.com` için günde iki kez resmî oyun mağazalarını kontrol eder ve doğruladığı yeni oyunlar için Blogger'da **taslak** oluşturur. Otomatik yayımlama yoktur. İlk denemeden önce bu klasördeki `config.json` değerlerini inceleyin.

## Şu an gerçekten desteklenen kaynaklar

- **Steam:** Türkiye Free-to-Play mağaza kataloğu ve Steam'in Türkçe oyun detay API'si. İlk çalıştırmada geçmiş kataloğu doldurmamak için yalnızca son 120 günde çıkmış oyunlar değerlendirilir. Prologue/oyun tanıtımı, masaüstü evcil hayvanı, idle/boyama uygulaması ve yardımcı yazılımlar elenir; ayrıca oyunun Steam'de en az `steam_min_reviews` (varsayılan 100) incelemesi olmalıdır. İnceleme sayısı yetmeyen yeni oyun kaydedilmez, eşiği geçtiğinde sonraki çalıştırmada taslak olur (`0` bu eşiği kapatır). Tür, açıklama, varsa Türkçe dil desteği ve resmî sistem gereksinimleri Steam ürün verisinden alınır.
- **Epic Games Store:** Resmî Türkiye ücretsiz oyun/promosyon servisi. Yalnızca tam oyun (DLC/demo/bundle değil), aktif ve bitiş tarihi olan, fiyatı gerçekten sıfır görünen oyunlar alınır.
- **GOG (`gog`):** İki resmî yol. (1) Asıl yol: gog.com ana sayfasının kullandığı bölüm servisi (`sections.gog.com`). GOG hediyeleri ana sayfada `GIVEAWAY_SECTION` bandı olarak çıkar; oyun mağaza kataloğunda normal fiyatında kalır, bu yüzden yalnızca kataloğa bakan eski kontrol hiçbir hediyeyi göremiyordu. Bu bölüm bitiş tarihini de verir; yazıda Türkiye saatiyle yazılır. (2) Yedek yol: katalogda (`catalog.gog.com`) gerçek orijinal fiyatı olup nihai fiyatı tam 0 olan (%100 indirimli) tam oyunlar. Açıklama ürün servisinden (`api.gog.com`) alınır. Bu API'ler resmî olarak belgelenmiş bir sözleşme değildir; GOG değiştirirse kaynak not düşer ve `dry_run` tanılaması hangi parçanın bozulduğunu söyler.

Mağaza açıklaması Türkçe değilse sistem mağazadaki tek bir kısa açıklama paragrafının (en çok 500 bayt) dilini otomatik algılar ve MyMemory ücretsiz çeviri servisiyle Türkçeye çevirir. Sadece herkese açık mağaza metni gönderilir; parola, OAuth bilgisi, Blogger verisi veya kullanıcı bilgisi gönderilmez. Anonim kullanım sınırı günde 5.000 karakterdir; sistem bu sınırı `data/seen.json` içinde takip eder ve sınır aşılırsa taslak üretmez. Tekrarlayan çeviri uyarıları blog yazısına eklenmez; otomatik çeviri kullanıldıysa GitHub Actions çalışma özetinde taslağı yayımlamadan önce kontrol edilmesi gerektiği işaretlenir. Steam mağazası dil bilgisi sunuyorsa Türkçe desteği ayrıca gösterilir.

Diğer istenen mağazalar (Prime Gaming, itch.io, Ubisoft Connect, EA app, Humble Bundle, Fanatical, Game Pass ve PlayStation Plus) bu sürümde taranmaz; GitHub çalışma özetinde eksik kaynaklar listelenir. Bunlar için kararlı, herkese açık ve resmî bir ücretsiz-teklif verisi doğrulanamadı ya da teklif üyelik/abonelik gerektiriyor. Aşağıdaki “Yeni mağaza ekleme” bölümündeki kurallar sağlanabildiğinde eklenebilirler.

## İçerik ve güvenlik davranışı

- Kaynak olarak GamerPower, çekiliş/anahtar siteleri veya mağaza dışı kampanya bağlantıları kullanılmaz.
- Tam oyun olmayan DLC, paket, demo, beta, içerik ödülü ve çekiliş ifadeleri reddedilir.
- Süreli Epic teklifi bitiş tarihini Türkiye saatinde yazar; bitmek üzere olan fırsat taslak yapılmaz. Bitiş tarihini vermeyen mağazada (GOG) yazı süreli kampanyayı açıkça belirtir, asla “süresiz” demez ve editörün yayımlamadan önce mağazada doğrulaması istenir. Süresiz Steam F2P oyunu açıkça “Süresiz ücretsiz (oynaması ücretsiz)” diye tanımlar.
- Üyelik şartı kaynaktan doğrulanamıyorsa üyelik gerektiren teklif otomatik yazılmaz. Bu nedenle Game Pass/Prime/PS Plus içeriği mevcut sürümde dâhil değildir.
- Mağaza görseli yalnızca resmî mağaza görsel hostundan alınır. Görsel yoksa görsel bölümü atlanır.
- Taslaklarda Türkçe tanıtım, mağaza bağlantısı, nasıl alınır, bilinen sistem gereksinimleri ve otomatik etiketler (mağaza, tür, ücretsiz oyun, kampanya türü) yer alır. Başlık ve kalıcı bağlantı başlığa göre hazırlanır. Mağaza görsellerine alt metin eklenir.
- Blogger API v3, yazı düzenleyicisindeki "Arama Açıklaması" alanını desteklemiyor; `customMetaData` API'de kullanılmıyor. Bu nedenle otomasyon API üzerinden bu alanı dolduramaz. Kısa SEO açıklaması taslak gövdesinin başında ve yeni taslak oluştuğunda Actions özetinde "Blogger arama açıklaması önerisi" olarak gösterilir. Arzu edersen bu metni Blogger'daki Arama Açıklaması alanına elle kopyalayabilirsin. Google, arama sonucunda bu açıklamayı kullanmayı garanti etmez.
- Tekilleştirme kampanya bazındadır: Epic için aynı oyunun aynı ücretsiz dönem başlangıç/bitiş tarihleri tekrar taslak olmaz; Epic oyunu daha sonra farklı tarihlerle yeniden ücretsiz verirse yeni kampanya olarak taslaklanabilir. Süresiz Steam F2P oyunları Steam App ID ile tekilleştirilir ve tekrar taslaklanmaz. Eski Epic oyun-kimliği kayıtları yeni kampanya anahtarına bir kez taşınır; geçiş sırasında mevcut kampanya tekrar yayımlanmaz.
- Blogger'a yayımlanmadan önce çeviri metnini, dil desteği bilgisini ve mağaza koşullarını taslakta kontrol edin.
- Her çalıştırmada en fazla 1 taslak oluşturulur; günde iki kontrol planlanır. Yeni kaynak metninde gerçek bilgi yoksa tahmin eklemeyin.

## İçerik kalitesi ve SEO davranışı

- Yazı gövdesi oyun adı, mağazanın doğruladığı teklif türü, varsa tür, kampanya bitişi, dil desteği ve kaynak açıklamasını kullanır. Bilinmeyen tür etiketi eklenmez; kaynakta olmayan sistem gereksinimi bölümü yazılmaz.
- Oyun açıklaması tek paragraf olarak resmî mağazadan alınır. Türkçe değilse en çok 500 baytlık bu açıklama MyMemory ile otomatik çevrilir; başarısız veya doğrulanamayan çeviride taslak oluşturulmaz. Otomatik çeviri uyarısı yazı gövdesinde tekrarlanmaz; editör uyarısı yalnızca Actions özetinde gösterilir. Dil desteği mağaza verisinden ayrıca belirtilir.
- Otomasyon her çalıştırmada en fazla bir taslak üretir ve hiçbir şeyi yayımlamaz. Taslakları insan incelemesinden geçirin; kısa veya tekrarlı mağaza metni, indeks garantisi vermez.
- Blogger API Arama Açıklaması alanını doldurmadığı için her taslakta 150 karakterlik arama açıklaması önerisi Actions özetinde sunulur; Blogger düzenleyicisindeki alana elle kopyalanmalıdır. Sitemap ve URL denetimi Search Console'da ayrıca izlenmelidir.

## SEO ve üretken arama (GEO)

Google, yapay zekâlı arama özellikleri için ayrı bir şema veya özel bir GEO işaretlemesi istemiyor; temel SEO, taranabilirlik ve insanlar için faydalı, doğru içerik geçerli olmaya devam ediyor. Bu otomasyon yazının başına teklifi ve bitiş tarihini doğrudan özetler; ardından doğrulanmış tür, dil desteği ve resmî mağaza kaynağını verir. Kaynakta olmayan SSS, sistem bilgisi veya oyun iddiası eklemez. Bu biçim görünürlük ya da dizine eklenme garantisi vermez. [Google’ın üretken yapay zekâ arama rehberi](https://developers.google.com/search/docs/fundamentals/ai-optimization-guide).

## Blogger tema ve reklam yerleşimi

`themes/gamer-seo-overrides.css` koyu oyun mağazası görünümünü, masaüstünde iki sütunlu yayın kartlarını ve mobil okunabilirliği sağlar. `scripts/build_blogger_theme.py`, Blogger XML'ine bu CSS'i ekler; mevcut `ContactForm1` gadget'ını yalnızca `/p/iletisim.html` sayfasında görünmek üzere ana içeriğe, `PageList2` ile `ReportAbuse1` gadget'larını altbilgiye taşır. Öne çıkan yayın ve popüler yayınlar ana sayfayla sınırlandırılır. Widget kimlikleri/içerikleri, AdSense kodları ve Gamekit yönlendirme gadget'ları korunur. Depoda kişiye özel tema yedeği veya oluşturulmuş tam tema XML'i tutulmaz.

Tema XML'i hazırlamak için Blogger Tema ekranından yeni bir yedek indirin ve betiğe kaynak gösterin:

```powershell
python scripts/build_blogger_theme.py `
  --source "C:\Users\<kullanıcı>\Downloads\theme-<blog-id>.xml" `
  --output "C:\Users\<kullanıcı>\Downloads\freesteamkey-gamer-theme-preview.xml"
```

Betik, güncel şablondaki AdSense yayıncı kodu, iki AdSense gadget kimliği ve Gamekit yönlendirme gadget'larını doğrular; gadget sayısı/kimlikleri, içerikleri veya reklam işaretleri değişirse çıktı üretmez. Bu görünüm ayarı gelir miktarını garanti etmez. Canlıya almadan önce Blogger tema önizlemesinde masaüstü/mobil görünümü, reklamların yüklenmesini, Gamekit yönlendirme görsellerini ve yazı sayfası metin düzenini kontrol edin. Tam yedeği depoya eklemeyin; doğrulanmış yedeği ve oluşturulan XML'i yerel olarak saklayın.

## İki dilli yazı ve Telegram paylaşımı

- Taslaklar tek yazıda iki dillidir: üstte İngilizce bölüm (`#en`), altında Türkçe bölüm (`#tr`), en üstte EN/TR geçiş bağlantıları. İngilizce açıklama mağazanın İngilizce metnidir; mağaza Türkçe verdiyse MyMemory ile İngilizceye çevrilir, çeviri doğrulanamazsa İngilizce bölüm açıklamasız kalır.
- `.github/workflows/telegram-share.yml` 15 dakikada bir Blogger'daki **yayındaki** yazıları okur ve henüz paylaşılmamış olanları `config.json` içindeki `telegram_chat_id` kanalına İngilizce olarak gönderir: kapak görseli, başlık, normal fiyat → FREE, platform, süre, kısa açıklama ve blog yazısına giden "🎁 Claim Free Game" butonu.
- Gönderilen yazılar `data/telegram_sent.json` ile tekilleştirilir. İlk çalıştırma mevcut yazıları yalnızca kaydeder, kanala eski yazı atmaz.
- Gerekli secret: `TELEGRAM_BOT_TOKEN` (BotFather). Bot, kanala "mesaj gönderme" yetkisiyle yönetici olarak eklenmelidir. Kapatmak için `telegram_enabled: false`.
- Elle kuru çalıştırma: Actions > "Blog yazılarını Telegram'da paylaş" > Run workflow > dry_run.

## Kuru çalıştırma (dry run) ve testler

> Not: Actions'taki `dry_run` düğmesi ve çalıştırma öncesi otomatik testler `.github/workflows/daily-check.yml` içinde etkindir.

Yeni bir kaynağı canlıya almadan denemek için Actions → `Ücretsiz oyunları kontrol et` → `Run workflow` ekranında **dry_run** seçeneğini işaretleyin. Bu çalıştırma Blogger'a yazmaz, çeviri servisini kullanmaz, `seen.json` dosyasını değiştirmez; bulunan teklifleri ve kaynak notlarını çalışma özetinde listeler. Yerelde: `python -m src.pipeline --dry-run`.

Her çalıştırmadan önce ağ gerektirmeyen birim testleri koşar (`python -m unittest discover -s tests -t .`). Testler mağaza yanıtlarının örnek verilerini kullanır; canlı uç noktaların değişmediğini kanıtlamaz, bunun için dry run kullanın.

## Yeni mağaza ekleme

1. `src/sources/<ad>.py` oluşturun, `fetch(seen, problems, config) -> list[Offer]` yazın ve dosyanın sonunda `register(Source(...))` çağırın (`src/sources/registry.py` başındaki kurallara bakın: yalnızca mağazanın kendi verisi, doğrulanmış sıfır fiyat, DLC/demo/paket yok, hata durumunda `problems`'e not düşüp boş liste döndürme).
2. Modülü `src/sources/__init__.py` içinde içe aktarın.
3. Ad değerini `config.json` içindeki `enabled_sources` listesine ekleyin.
4. `tests/test_sources.py` içine örnek yanıtlarla test ekleyin; kuru çalıştırmayla canlı davranışı doğrulayın.

`config.json` içindeki `publishing_enabled` yalnızca taslak üretimini açar/kapatır; gönderiler her zaman taslak olarak oluşturulur ve `draft_only` `true` değilse uygulama çalışmaz.

## Ücretsiz çalışma

GitHub Actions zamanlaması günde iki kez UTC 06:00 ve 18:00 olarak ayarlıdır (Türkiye saatiyle yaklaşık 09:00 ve 21:00). GitHub zamanlamaları gecikebilir. Herkese açık depoda kod herkese görünür; kod içinde parola veya OAuth değeri bulunmaz. Actions ücretsiz kullanımı GitHub planı ve güncel kullanım sınırlarına tabidir.

GitHub'da **Settings → Notifications → Actions** altında e-posta bildirimini açıp yalnızca başarısız çalışmalar seçeneğini kapatırsanız iş akışı tamamlandığında e-posta alabilirsiniz. Zamanlanmış çalışmaların bildirimi, iş akışını etkinleştiren GitHub kullanıcısına gönderilir. Her yeni taslak için ek bir e-posta servisi kullanılmaz.

## Kurulum

1. Depoda Actions sekmesinden `Ücretsiz oyunları kontrol et` iş akışını etkinleştirin. Sistem yalnızca taslak oluşturur; otomatik yayımlamaz.
2. `Settings → Secrets and variables → Actions` altında şu gizli değerleri tanımlayın:
   - `BLOGGER_BLOG_ID`
   - `GOOGLE_CLIENT_ID`
   - `GOOGLE_CLIENT_SECRET` (istemciniz veriyorsa)
   - `GOOGLE_REFRESH_TOKEN`
3. Google Cloud projesinde Blogger API v3'ü açın ve Desktop OAuth istemcisi oluşturun. `scripts/oauth_setup.py` bilgisayarınızda çalışır; Google izin sayfası açılır. Üretilen yenileme belirtecini yalnızca GitHub Secret alanına yapıştırın.
4. **Hiçbir şifre, OAuth sırrı veya belirteci repoya, issue'ya, sohbete ya da ekran görüntüsüne koymayın.** Kod herkese açık olabilir; secret değerleri Actions çalışma ortamına GitHub tarafından aktarılır.
5. Depo → Actions → `Ücretsiz oyunları kontrol et` → `Run workflow` ile ilk çalıştırmayı elle başlatın. Özet ve Blogger → Taslaklar alanından sonucu kontrol edin.

Google OAuth izin ekranı test modundaysa yenileme belirteci süre sınırına tabi olabilir. Google'ın güncel OAuth yayın ve doğrulama koşulları hesabınıza göre değişebilir. Google uygulamasını doğrulayacağınızı veya kullanıcı sayısını artıracağınızı varsaymayın.

## Güvenli yerel kaynak kontrolü

Blogger API erişimi olmadan kaynakları yerel olarak okuyup kontrol etmek için Python 3.11+ kurun, bağımlılıkları yükleyin ve aşağıdaki kısa betiği kullanın. Bu kontrol Blogger'a hiçbir şey yazmaz:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
@'
from src.pipeline import fetch_offers
offers, notes = fetch_offers({"enabled_sources": ["steam", "epic"], "steam_recent_release_days": 120}, {})
for offer in offers:
    print(offer.store, offer.title, offer.offer_type, offer.url)
print("Kaynak notları:", notes)
'@ | python -
```

## Sorun giderme

- Bir oyunun çevirisi üst üste 3 kez doğrulanamazsa `seen.json` içine `skipped` olarak yazılır ve bir daha denenmez; böylece sıradaki oyunları engellemez. Kalıcı atlanan oyun için taslağı elle oluşturabilirsiniz.
- “Yeni uygun oyun yok”: şu an etkin mağazalarda yeni, Türkçe metinli ve güvenlik filtrelerinden geçen teklif bulunmamış olabilir. Bu beklenen durumdur; filtreleri gevşetip doğrulanmamış teklif üretmeyin.
- Blogger `401/403`: Secret adlarını ve Google iznini kontrol edin. Belirteci yeniden üretmeniz gerekirse yerelde tekrar oluşturun; sohbete göndermeyin.
- `data/seen.json` kaydedilemiyor: GitHub Actions iş akışına `contents: write` izni verin veya `Settings → Actions → General → Workflow permissions` bölümündeki repo yazma iznini etkinleştirin.
- İş akışı çalışmıyorsa Actions sekmesinde manuel olarak devre dışı olup olmadığını kontrol edin.

## Lisans

Kod MIT Lisansı ile sunulur. Mağaza adları ve görselleri kendi hak sahiplerine aittir.



