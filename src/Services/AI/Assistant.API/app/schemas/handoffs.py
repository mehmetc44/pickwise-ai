from pydantic import BaseModel, Field


class delegate_to_vision(BaseModel):
    """Kullanıcının yüklediği görseli kıyafet türü, renk, kumaş, kesim ve stil açısından analiz ettirmek için Vision Agent'a devreder."""

    focus: str = Field(
        description="Görselde özellikle dikkat edilmesi gereken detay (örn. 'ürün türü, kesimi, kumaşı ve stil detaylarını çıkar')."
    )


class delegate_to_search(BaseModel):
    """Katalogda tekil ürün, alternatif, hediye aramak veya daha önce önerilen bir ürünün renk/beden/numara/stok/detay varyantlarını sorgulamak için uzman Search Agent'a devreder."""

    query: str = Field(
        description=(
            "Kullanıcının isteğini özetleyen net Türkçe arama veya varyant kontrol metni. "
            "Daha önce gösterilen bir ürünün rengi, bedeni/numarası, stoğu veya detayı soruluyorsa, "
            "ürünün geçmişteki ID'sini (örn. [PRODUCT_IDS: ...] içinden) ve adını mutlaka dahil et."
        )
    )


class delegate_to_outfit(BaseModel):
    """Bir ürünün üstüne/altına tamamlayıcı parçalar bulmak veya baştan aşağı kombin oluşturmak için uzman Outfit Agent'a devreder."""

    request: str = Field(
        description="Kombin isteğinin tüm bağlamı: ana parça (varsa görsel analizi dahil), ortam/tarz (örn. old-money, ofis, düğün), cinsiyet ve renk beklentisi."
    )