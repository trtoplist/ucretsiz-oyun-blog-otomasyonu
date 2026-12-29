# Ücretsiz Oyun Blog ve Telegram Otomasyonu

🇹🇷 Türkçe · [🇬🇧 English](README.en.md)

Epic Games Store, Steam ve GOG'daki **ücretsiz oyunları** resmî mağaza verisinden bulur, bunlar için Blogger'da **iki dilli (İngilizce + Türkçe) taslak** yazı hazırlar ve siz yazıyı yayımladığınızda onu **Telegram kanalınızda İngilizce** olarak paylaşır. Her şey GitHub Actions üzerinde, sunucu gerektirmeden ve ücretsiz çalışır.

Canlı örnek: blog [freesteamkeyalma.blogspot.com](https://freesteamkeyalma.blogspot.com/) · Telegram [t.me/freegamedealsdaily](https://t.me/freegamedealsdaily)

## Nasıl çalışır?

```
 Epic / Steam / GOG          Blogger                     Telegram kanalı
 (resmî mağaza verisi)       (taslak → siz yayımlarsınız)  (İngilizce paylaşım)
        │                           │                              ▲
        ▼                           ▼                              │
 daily-check.yml ──taslak──▶  Taslaklar ──siz "Yayınla"──▶ telegram-share.yml
 (05:30, 11:30, 19:30)                                     (2 saatte bir)
```

1. **`Ücretsiz oyunları kontrol et`** (`.github/workflows/daily-check.yml`) her gün Türkiye saatiyle 05:30, 11:30 ve 19:30'da mağazaları tarar (bu saatlerde Telegram iş akışı tarafından başlatılır) ve yeni bir oyun bulursa Blogger'da **taslak** oluşturur. Hiçbir şeyi kendiliğinden yayımlamaz; Epic ve GOG'da bulunan her oyun için taslak açar; Steam'de çalışma başına en fazla `steam_max_drafts_per_run` taslak üretir, kalanlar sonraki çalışmalarda gelir.
2. Taslağı Blogger'da kontrol edip **siz yayımlarsınız**.
3. **`Blog yazılarını Telegram'da paylaş`** (`.github/workflows/telegram-share.yml`) 2 saatte bir (01:30, 03:30 … 23:30; cron-job.org tetikler, aşağıya bakın) blogdaki **yayındaki** yazıları okur; daha önce paylaşılmamış olanı kanala gönderir. Taslaklar asla paylaşılmaz. Süreli bir oyunun bitmesine 24 saatten az kaldığında kanala bir kez "son şans" hatırlatması atar (paylaşımın yanıtı olarak).

Bir iş akışı hata verirse bot, `TELEGRAM_ADMIN_CHAT_ID` secret'ındaki kişiye özelden çalıştırma bağlantısıyla haber verir (bu kişi bota bir kez `/start` yazmalıdır).

Tekrarları önlemek için iki kayıt dosyası tutulur ve iş akışları bunları depoya kendileri commit'ler:

- `data/seen.json`: taslağı oluşturulmuş teklifler, günlük çeviri kullanımı ve çeviri hataları.
- `data/telegram_sent.json`: Telegram'a gönderilmiş blog yazıları (ilk Telegram çalıştırmasında oluşur).

## Kaynaklar

Yalnızca mağazaların kendi verisi kullanılır; GamerPower gibi aracı siteler, çekiliş veya anahtar siteleri kullanılmaz.

| Kaynak | Ne alınır | Not |
| --- | --- | --- |
| **Epic Games Store** (`epic`) | Türkiye ücretsiz oyun/promosyon servisi | Yalnızca tam oyun (DLC/demo/paket değil), aktif, bitiş tarihi olan ve fiyatı gerçekten 0 olan teklifler. |
| **Steam** (`steam`) | Türkiye Free-to-Play kataloğu + oyun detay API'si | Son `steam_recent_release_days` (10) günde çıkmış ücretsiz oyunlar; arama bu tarihten eski sonuca gelince durur. İnceleme sayısı şartı yoktur. Prologue, masaüstü evcil hayvanı, idle/boyama ve yardımcı yazılımlar elenir. |
| **GOG** (`gog`) | gog.com ana sayfasındaki hediye bandı (`GIVEAWAY_SECTION`), yedek olarak %100 indirimli katalog oyunları | GOG hediyeleri katalogda normal fiyatta görünür, bu yüzden ana sayfa bölümü okunur. Bitiş tarihi bu bölümden alınır. |

Bu mağaza API'leri resmî olarak belgelenmiş sözleşmeler değildir. Bir mağaza yapısını değiştirirse o kaynak çalışma özetine not düşer, diğerleri çalışmaya devam eder; `dry_run` hangi parçanın bozulduğunu gösterir.

Prime Gaming, PlayStation, itch.io, Ubisoft, EA, Humble, Fanatical ve Game Pass bilerek eklenmedi: ya herkese açık resmî veri yok ya da teklif üyelik gerektiriyor.

## Blog yazısı

- Tek yazıda iki dil: en üstte **🇬🇧 English · 🇹🇷 Türkçe** geçiş bağlantıları, üstte İngilizce bölüm (`#en`), altında Türkçe bölüm (`#tr`).
- Kapak görseli yalnızca mağazanın kendi görsel sunucusundan alınır, alt metni eklenir.
- Teklif türü, bitiş tarihi (Türkiye saati), tür, dil desteği, sistem gereksinimleri (varsa), mağaza bağlantısı ve "nasıl alınır" adımları yazılır. Kaynakta olmayan bilgi eklenmez.
- Mağaza açıklaması Türkçe değilse kısa açıklama (en çok 500 bayt) ücretsiz **MyMemory** servisiyle Türkçeye çevrilir; mağaza yalnızca Türkçe verdiyse İngilizceye çevrilir. Yalnızca herkese açık mağaza metni gönderilir. Anonim sınır günde 5.000 karakterdir ve `data/seen.json` içinde izlenir. Çevirisi 3 kez doğrulanamayan oyun atlanır.
- Etiketler otomatik eklenir (mağaza, tür, "Ücretsiz Oyun", "Süreli Kampanya"/"Süresiz Ücretsiz").
- Yazının içine Telegram paylaşımı için gizli bir `.fgd-meta` bloğu konur (fiyat, mağaza, bitiş tarihi, İngilizce açıklama).
- Blogger API "Arama Açıklaması" alanını dolduramaz. 150 karakterlik öneri Actions çalışma özetinde gösterilir; isterseniz Blogger'da elle yapıştırın.

## Facebook sayfası (Türkçe)

`src/facebook_share.py`, Telegram ile aynı iş akışında (2 saatte bir) yeni yayımlanan yazıları **yalnızca** `config.json` içindeki `facebook_page_id` sayfasında Türkçe paylaşır: mağaza rozetli kapak görseli, fiyat, son gün, blog bağlantısı ve hashtag'ler (#BedavaOyun #ÜcretsizOyun #Steam …). Bitişe 24 saatten az kalan oyun için bir kez "son şans" gönderisi atılır.

- Secret `FACEBOOK_PAGE_TOKEN`: o sayfanın süresiz **Page access token**'ı (Meta geliştirici uygulaması, `pages_manage_posts` + `pages_read_engagement` izinleri).
- Güvenlik: her çalıştırmada belirtecin hangi sayfaya ait olduğu Facebook'a sorulur; `facebook_page_id` ile aynı değilse hiçbir şey paylaşılmaz. Başka sayfa veya gruba yazacak kod yoktur.
- Link ilk yorumda (`facebook_link_in_comment`, varsayılan `true`): gönderi metninde link olmaz, "link ilk yorumda" yazar; sayfa blog linkini ilk yorum olarak ekler (Facebook dış linkli gönderileri daha az kişiye gösterir). Bunun için token'da `pages_manage_engagement` izni de gerekir. Yorum eklenemezse sonraki çalışmalarda tekrar denenir.
- Hikâye (`facebook_story_enabled`, varsayılan `true`): her yeni oyun sayfanın hikâyesinde de paylaşılır. Graph API sayfa hikâyesinde yalnızca fotoğraf/video kabul ettiği için (link çıkartması yok) `src/facebook_story.py` dikey 1080x1920 bir görsel çizer: kapak, mağaza rozeti, oyun adı, "ÜCRETSİZ", son gün ve "LİNK SAYFADAKİ GÖNDERİDE" notu (yazı tipi: Inter, OFL, `assets/fonts`). Denemek için iş akışını **facebook_story_test** ile çalıştırın. Hikâye paylaşılamazsa gönderi yine kalır, hata bildirilir.
- Reels (`facebook_reel_enabled`, varsayılan `true`): her yeni oyun ayrıca 9 saniyelik dikey bir video olarak Reels'te paylaşılır. `src/facebook_reel.py` hikâye görselinin parçalarını hareketlendirir (kapak yakınlaşır, "ÜCRETSİZ" belirir, son gün ve "LİNK İLK YORUMDA" gelir); blog linki sayfa adına Reels'in ilk yorumuna eklenir ve videoyu iş akışında ffmpeg ile üretir; ses de kodla üretilir, müzik/telif yok. Reels API (`/video_reels`) kullanılır, ek izin gerekmez. Denemek için iş akışını **facebook_reel_test** ile çalıştırın. Reels paylaşılamazsa gönderi yine kalır, hata bildirilir.
- Secret `FACEBOOK_APP_SECRET` (önerilir): Meta uygulamasının App Secret'ı. Uygulamada **Require App Secret** açıkken her istek `appsecret_proof` taşır; token sızsa bile tek başına paylaşım yapılamaz.
- İş akışları yalnızca `workflow_dispatch` ile başlar (yazma yetkisi gerekir); fork PR'ları secret'lara ulaşamaz. Bir test bunu korur.
- Secret yoksa ya da `facebook_enabled` `false` ise adım sessizce atlanır; Telegram etkilenmez.
- İlk çalıştırma eski yazıları yalnızca `data/facebook_sent.json` dosyasına kaydeder. Biçimi görmek için iş akışını **facebook_test_latest** ile çalıştırın (en yeni yazı yalnızca Facebook'a bir kez gider).

## Telegram mesajı

Her yayımlanan yazı kanala **yalnızca İngilizce** olarak tek mesajla gider:

- Kapak görseli, üzerinde mağaza logolu rozet (Steam, Epic Games, GOG; logolar `assets/store-logos/`).
- Başlık ve mağaza, **Price:** ~~normal fiyat~~ ➔ FREE, **Platform**, **Availability** (bitiş tarihi veya "Free to play"), kısa İngilizce açıklama.
- Blog yazısına giden **🎁 Claim Free Game** butonu.

İlk çalıştırma blogdaki mevcut yazıları yalnızca "gönderilmiş" olarak kaydeder; kanala eski yazı yağdırmaz. Çalışma başına en fazla 5 mesaj gönderilir.

## Kurulum (kendi blogunuz ve kanalınız için)

Gerekenler: GitHub hesabı, bir Blogger blogu, bir Google Cloud projesi, bir Telegram kanalı ve bilgisayarınızda Python 3.11+ (yalnızca OAuth belirtecini bir kez üretmek için).

### 1. Depoyu kopyalayın

1. Bu depoyu **Fork**'layın (veya "Use this template" / kopyalayın). Herkese açık depoda GitHub Actions ücretsizdir.
2. Temiz başlangıç için `data/seen.json` içeriğini `{"seen": {}}` yapın ve varsa `data/telegram_sent.json` dosyasını silin. Aksi hâlde bu blogun daha önce işlediği oyunlar sizde de "görülmüş" sayılır.
3. `config.json` dosyasını düzenleyin (aşağıdaki [Ayarlar](#ayarlar-configjson) bölümüne bakın). En az `telegram_chat_id` değerini kendi kanalınızla değiştirin.

### 2. Blogger API ve OAuth

1. [Google Cloud Console](https://console.cloud.google.com/)'da bir proje açın, **APIs & Services → Library** bölümünden **Blogger API v3**'ü etkinleştirin.
2. **OAuth consent screen** ayarlayın (External; kendi Google hesabınızı test kullanıcısı olarak ekleyin).
3. **Credentials → Create credentials → OAuth client ID → Desktop app** ile bir istemci oluşturun. Client ID ve Client secret değerlerini not edin.
4. Bilgisayarınızda yenileme belirtecini (refresh token) üretin:

   ```bash
   python -m venv .venv
   source .venv/bin/activate          # Windows: .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   export GOOGLE_CLIENT_ID="..."       # Windows: $env:GOOGLE_CLIENT_ID="..."
   export GOOGLE_CLIENT_SECRET="..."
   python scripts/oauth_setup.py
   ```

   Tarayıcıda Google izin sayfası açılır; blogun sahibi olan hesapla izin verin. Ekrana yazılan değer `GOOGLE_REFRESH_TOKEN`'dır. Betik hiçbir şeyi diske yazmaz.
5. **Blog kimliği (Blog ID):** Blogger panelinde adres çubuğundaki `blogID=` sonrasındaki sayıdır (ör. `https://www.blogger.com/blog/posts/1234567890123456789`).

> OAuth izin ekranı "Testing" modundaysa Google yenileme belirtecini 7 gün sonra geçersiz kılabilir. Uzun süreli kullanım için izin ekranını "In production" yapın (kendi hesabınız için doğrulama gerekmez, yalnızca "doğrulanmamış uygulama" uyarısı çıkar).

### 3. Telegram botu ve kanal

1. Telegram'da [@BotFather](https://t.me/BotFather)'a `/newbot` yazın, ad ve kullanıcı adı verin. Verilen **bot token** `TELEGRAM_BOT_TOKEN` olacaktır.
2. Kanalınızı açın (herkese açık kanalda adres `@kanaladi` biçimindedir).
3. Kanal → **Yöneticiler → Yönetici ekle** → botu bulun ve en az **Mesaj gönderme** yetkisi verin (düzenleme/silme isteğe bağlı).
4. `config.json` içinde `telegram_chat_id` değerini `"@kanaladi"` yapın. Özel kanallarda `-100…` ile başlayan sayısal kimliği kullanın.

### 4. GitHub secret'ları

Depoda **Settings → Secrets and variables → Actions → New repository secret**:

| Secret | Nereden | Hangi iş akışı |
| --- | --- | --- |
| `BLOGGER_BLOG_ID` | Blogger panel adresi | ikisi de |
| `GOOGLE_CLIENT_ID` | Google Cloud OAuth istemcisi | ikisi de |
| `GOOGLE_CLIENT_SECRET` | Google Cloud OAuth istemcisi | ikisi de |
| `GOOGLE_REFRESH_TOKEN` | `scripts/oauth_setup.py` çıktısı | ikisi de |
| `TELEGRAM_BOT_TOKEN` | @BotFather | Telegram paylaşımı |
| `TELEGRAM_ADMIN_CHAT_ID` | Kendi Telegram kullanıcı kimliğiniz (sayı) | İsteğe bağlı: hata bildirimi |

**Hiçbir belirteci, şifreyi veya secret'ı repoya, issue'ya, sohbete ya da ekran görüntüsüne koymayın.** Kod herkese açıktır; değerleri yalnızca GitHub Secrets saklar.

### 5. İş akışlarını açın ve deneyin

1. **Settings → Actions → General → Workflow permissions** altında **Read and write permissions** seçin (kayıt dosyalarını commit'leyebilmek için).
2. **Actions** sekmesinde iş akışlarını etkinleştirin. Fork'larda zamanlanmış iş akışları varsayılan olarak kapalıdır.
3. **Actions → Ücretsiz oyunları kontrol et → Run workflow → dry_run** ile kuru çalıştırma yapın: bulunan teklifler özette listelenir, hiçbir şey yazılmaz.
4. Aynı iş akışını dry_run olmadan çalıştırın ve **Blogger → Taslaklar**'ı kontrol edin.
5. **Actions → Blog yazılarını Telegram'da paylaş → Run workflow** ile ilk çalıştırmayı yapın (mevcut yazıları kaydeder). Biçimi görmek için **test_latest** seçeneğiyle en yeni yazıyı kanala bir kez gönderin.

Bundan sonra yapmanız gereken tek şey Blogger'daki taslakları kontrol edip yayımlamak; en geç 2 saat içinde kanala düşer.

### Zamanlayıcı: cron-job.org

GitHub'ın kendi zamanlaması saatlerce gecikebiliyor ya da hiç çalışmıyor. Bu yüzden Telegram iş akışını ücretsiz [cron-job.org](https://cron-job.org) 2 saatte bir başlatır; 05:30, 11:30 ve 19:30'daki çağrılar mağaza taramasını da başlatır.

1. GitHub → Settings → Developer settings → **Fine-grained personal access tokens** → yeni token: yalnızca bu depo, izin **Actions: Read and write**.
2. cron-job.org'da yeni iş: her 2 saatte bir, tek saatlerin buçuğunda (`30 1,3,5,7,9,11,13,15,17,19,21,23 * * *`), saat dilimi Europe/Istanbul.
   - URL: `https://api.github.com/repos/<kullanıcı>/<depo>/actions/workflows/telegram-share.yml/dispatches`
   - Yöntem **POST**, gövde `{"ref":"main"}`
   - Başlıklar: `Accept: application/vnd.github+json`, `X-GitHub-Api-Version: 2022-11-28`, `Authorization: Bearer <token>`
3. Başarılı istek **204** döndürür; Actions sekmesinde `workflow_dispatch` çalıştırması görünür.

## Ayarlar (`config.json`)

| Alan | Varsayılan | Açıklama |
| --- | --- | --- |
| `enabled_sources` | `["epic", "gog", "steam"]` | Taranacak kaynaklar. |
| `publishing_enabled` | `true` | `false` olursa taslak üretimi kapanır (tarama yine çalışır). |
| `draft_only` | `true` | Güvenlik kilidi; `true` değilse program çalışmaz. Yazılar her zaman taslaktır. |
| `steam_max_drafts_per_run` | `5` | Bir çalıştırmada en fazla kaç Steam taslağı oluşturulacağı (Epic ve GOG için sınır yok). |
| `steam_fallback_enabled` | `true` | Tarama hiç yeni oyun bulamazsa yine de 1 Steam oyunu taslağa alınır: önce son 30 günde çıkmış ama inceleme eşiğine ulaşmamış en çok incelemeli F2P oyun, o yoksa daha önce paylaşılmamış popüler bir F2P oyun. F2P etiketi, Latin harfli ad ve çöp filtresi aynen geçerlidir. |
| `steam_fallback_min_reviews` | `10` | Yedek oyun yeni çıkanlardan seçilirken gereken en az inceleme sayısı. |
| `campaign_safety_hours` | `2` | Bitmesine bu kadar saatten az kalan teklif taslak yapılmaz. |
| `steam_recent_release_days` | `10` | Steam F2P oyunları için en fazla kaç gün önce çıkmış olmalı. |
| `timezone` | `Europe/Istanbul` | Blog yazısındaki tarihlerin saat dilimi. |
| `telegram_enabled` | `true` | `false` olursa Telegram iş akışı hiçbir şey göndermez. |
| `telegram_chat_id` | `@freegamedealsdaily` | Kanal adı (`@kanal`) veya sayısal kimlik. |

## Yönetim panelinden onay

Yönetim panelindeki **Blog** sekmesinde onaylanan oyunlar `.github/workflows/panel-publish.yml` ile yayımlanır (`src/panel_publish.py`). Botun bekleyen taslağı varsa o, yoksa panelden gelen bilgiyle yazılan yazı blogda yayımlanır ve Telegram/Facebook paylaşımı hemen başlatılır. Onaylarken Telegram, Türkçe Facebook ve İngilizce Facebook ayrı ayrı seçilebilir; seçim yazının gizli bilgi bloğuna (`data-channels`) yazılır. Yazısı zaten yayında olan oyun ikinci kez yayımlanmaz. Sonuçlar `data/panel_posts.json` dosyasına yazılır. Blogger'dan elle yayımlama eskisi gibi çalışır.

Aynı sekmedeki **Özel gönderi** bölümünde elle yazılan gönderiler (resim, Türkçe/İngilizce metin, isteğe bağlı anket) `.github/workflows/panel-post.yml` ile paylaşılır (`src/panel_post.py`). Bunlar bloga girmez. Telegram'da gerçek anket açılır; Facebook API'si sayfa gönderisinde anket sunmadığı için orada seçenekler numaralı liste olur ve oylar yorumlara yazılır. Aynı gönderi bir yere ikinci kez gönderilmez; sonuçlar `data/panel_custom.json` dosyasına yazılır.

## Elle çalıştırma seçenekleri

| İş akışı | Seçenek | Ne yapar |
| --- | --- | --- |
| Ücretsiz oyunları kontrol et | `dry_run` | Blogger'a yazmaz, çeviri yapmaz, `seen.json`'u değiştirmez; bulunan teklifleri listeler. |
| Blog yazılarını Telegram'da paylaş | `dry_run` | Telegram'a göndermez, kaydı değiştirmez; gidecek mesajları listeler. |
| Blog yazılarını Telegram'da paylaş | `test_latest` | En yeni yayındaki yazıyı kanala bir kez gönderir, kayda eklemez (biçim denemesi). |

Yerelde: `python -m src.pipeline --dry-run` ve `python -m src.telegram_share --dry-run` (ilgili ortam değişkenleri tanımlıyken).

## Testler

Her taslak çalışmasından önce ağ gerektirmeyen birim testleri koşar:

```bash
python -m unittest discover -s tests -t .
```

Testler örnek mağaza yanıtları kullanır; canlı uç noktaların değişmediğini kanıtlamaz, bunun için `dry_run` kullanın.

## Yeni mağaza ekleme

1. `src/sources/<ad>.py` oluşturun, `fetch(seen, problems, config) -> list[Offer]` yazın ve sonunda `register(Source(...))` çağırın. Kurallar `src/sources/registry.py` başında: yalnızca mağazanın kendi verisi, doğrulanmış sıfır fiyat, DLC/demo/paket yok, hata olursa `problems`'e not düşüp boş liste döndürmek.
2. Modülü `src/sources/__init__.py` içinde içe aktarın.
3. Anahtarı `config.json` → `enabled_sources` listesine ekleyin.
4. `tests/test_sources.py` içine örnek yanıtlarla test yazın; `dry_run` ile canlı davranışı doğrulayın.
5. Telegram rozeti için `src/store_badge.py` içine mağazayı ve `assets/store-logos/` içine logosunu ekleyin (isteğe bağlı).

## Proje yapısı

```
.github/workflows/daily-check.yml     05:30/11:30/19:30 (Telegram iş akışı başlatır): mağazaları tara, taslak oluştur
.github/workflows/telegram-share.yml  2 saatte bir: yayımlanan yazıları kanala gönder
src/pipeline.py                       Tarama, filtreler, çeviri, iki dilli yazı, Blogger taslağı
src/sources/                          Mağaza kaynakları (epic.py, steam.py, gog.py, registry.py)
src/telegram_share.py                 Blogger'dan yayındaki yazıları okuyup Telegram'a gönderme
src/store_badge.py                    Kapak görseline mağaza logolu rozet ekleme
assets/store-logos/                   Rozet logoları (kaynak ve lisans: KAYNAK.txt)
scripts/oauth_setup.py                Blogger yenileme belirtecini bir kez üretme
scripts/build_blogger_theme.py        Bu blogun temasına özel CSS ekleme aracı (isteğe bağlı)
themes/gamer-seo-overrides.css        Bu blogun koyu "oyun" teması CSS'i (isteğe bağlı)
data/                                 Tekrarı önleme kayıtları (iş akışları günceller)
tests/                                Birim testleri
requirements.txt / requirements.lock  Bağımlılıklar (Actions hash doğrulamalı lock dosyasını kurar)
```

### Blogger teması (isteğe bağlı)

`scripts/build_blogger_theme.py`, Blogger'dan indirilen tema XML'ine `themes/gamer-seo-overrides.css` dosyasını ekler ve bazı gadget'ları yeniden yerleştirir. Bu blogun AdSense ve gadget kimliklerini doğruladığı için **başka bir temada çıktı üretmez**; kendi blogunuzda kullanacaksanız betiğin başındaki `PUBLISHER` ve `REQUIRED_AD_MARKERS` değerlerini uyarlayın veya bu iki dosyayı yok sayın. Otomasyonun geri kalanı bunlara bağlı değildir.

```bash
python scripts/build_blogger_theme.py --source theme-<blog-id>.xml --output tema-onizleme.xml
```

## Sorun giderme

- **"Yeni uygun oyun yok":** O an filtrelerden geçen yeni teklif yok; bu normaldir.
- **Blogger 401/403 veya `invalid_grant`:** Secret adlarını kontrol edin; yenileme belirtecinin süresi dolmuş olabilir. `scripts/oauth_setup.py` ile yeniden üretip secret'ı güncelleyin.
- **Telegram "chat not found" / "not enough rights":** `telegram_chat_id` doğru mu, bot kanalda mesaj gönderme yetkili yönetici mi kontrol edin.
- **Yazı yayımlandı ama kanala gelmedi:** İş akışı 2 saatte bir çalışır; cron-job.org'daki işin son yanıtı 204 mü bakın. Telegram iş akışının **ilk** çalıştırması mevcut yazıları yalnızca kaydeder. Elle denemek için `test_latest` kullanın.
- **Kayıt dosyası commit'lenemiyor:** Workflow permissions'ı "Read and write" yapın.
- **İş akışları çalışmıyor:** cron-job.org'da işin geçmişine bakın. 401/403 token'ın süresi dolmuş ya da izni eksik demektir; yeni token oluşturup başlığı güncelleyin.
- **Bir oyunun çevirisi tutmuyor:** 3 denemeden sonra `seen.json`'da `skipped` olarak işaretlenir ve sırayı tıkamaz; isterseniz o yazıyı elle hazırlayın.

GitHub'da **Settings → Notifications → Actions** altından iş akışı e-posta bildirimlerini ayarlayabilirsiniz.

## Lisans

Kod [MIT Lisansı](LICENSE) ile sunulur. Mağaza adları, logoları ve oyun görselleri kendi hak sahiplerine aittir; logolar yalnızca oyunun hangi mağazada olduğunu belirtmek için kullanılır.
